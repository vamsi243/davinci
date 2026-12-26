"""Scores the generated cleaning script against answers we know.

Each case starts from a correct table, writes it out as a messy file, and breaks chosen rows.
The generated script must rebuild the correct table exactly and leave out only the broken rows.

    python -m evals.transform_eval
"""

from __future__ import annotations

import argparse
import json
import random
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import pandas as pd

from app.intake.session import IntakeSession, MappingChoice
from app.intake.target import load_target
from app.intake.transform import transform

CLEAN = Path(__file__).resolve().parents[1] / "data" / "anz_enterprise_revenue_2026.csv"
FIELDS = [f.name for f in load_target("sales").fields]
FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%b-%Y", "%Y%m%d"]


def make_case(clean: pd.DataFrame, seed: int) -> tuple[pd.DataFrame, pd.DataFrame, set[int], MappingChoice]:
    """Returns (messy file, expected clean table, row numbers to leave out, the user's choices)."""
    rnd = random.Random(seed)
    df = clean.sample(1200, random_state=seed).reset_index(drop=True)
    order = pd.Series(range(len(df))) // rnd.choice([1, 2, 3])
    df["order_id"] = "S-" + (order + 1000).astype(str)
    df["line_number"] = df.groupby("order_id").cumcount() + 1
    dates = pd.to_datetime(df["order_date"]).fillna(pd.Timestamp("2026-05-20"))
    ambiguous = rnd.random() < 0.4
    if ambiguous:
        dates = dates.map(lambda d: d.replace(day=min(d.day, 12)))
    df["order_date"] = dates
    for col in ("order_date", "region", "segment"):
        df[col] = df.groupby("order_id")[col].transform("first")
    df.loc[df.sample(8, random_state=seed).index, "revenue"] *= -1  # refunds
    df["revenue"] = df["revenue"].round(2)

    messy, columns, answers = pd.DataFrame(index=df.index), {f: None for f in FIELDS}, {}

    def put(field: str, header: str, values: pd.Series) -> None:
        messy[header], columns[field] = values.astype(object), header

    fmt = rnd.choice(FORMATS[1:3] if ambiguous else FORMATS)
    put("order_id", "Order No", df["order_id"])
    put("order_date", "Date", df["order_date"].dt.strftime(fmt))
    if ambiguous:
        answers["ambiguous_dates|Date"] = "day_first" if fmt == "%d/%m/%Y" else "month_first"
    put("product_line", 'Item "name", full', df["product_line"].map(lambda v: f"  {v} "))
    names = {"NSW": "new south wales", "VIC": "Victoria", "QLD": "qld"}
    put("region", "State", df["region"].replace(names))
    put("segment", "Tier", df["segment"].replace({"SMB": "small business"}))
    put("units", "Qty", df["units"])

    order_total = bool((df["line_number"] > 1).any()) and rnd.random() < 0.4
    amounts = df["revenue"]
    if order_total:
        amounts = df.groupby("order_id")["revenue"].transform("sum").round(2)
        answers["repeated_order_total|Amount"] = "order_total"
    style = rnd.choice(["plain", "dollars", "brackets"])
    show = {
        "plain": str,
        "dollars": lambda v: f"${v:,.2f}".replace("$-", "-$"),
        "brackets": lambda v: f"({-v:,.2f})" if v < 0 else f"{v:,.2f}",
    }[style]
    put("revenue", "Amount", amounts.map(show))

    as_fraction = rnd.random() < 0.5
    for field, header in (("discount_pct", "Disc"), ("margin_pct", "Margin")):
        put(field, header, (df[field] / 100).round(6) if as_fraction else df[field].astype(str) + "%")
        if as_fraction:
            answers[f"percent_scale|{header}"] = "fraction"
    if rnd.random() < 0.5:
        put("line_number", "Line", df["line_number"])

    # Break rows. Which ones go depends only on what we did here.
    victims = rnd.sample(range(len(df)), 25)
    left_out: set[int] = set()
    breakages = [("Order No", None), ("Amount", None), ("Amount", "see note"), ("Amount", "1.234,56"), ("Date", "31/31/2026")]
    for i, row in enumerate(victims[:15]):
        header, value = breakages[i % len(breakages)]
        messy.loc[row, header] = value
        left_out.add(row)
    keep_undated = rnd.random() < 0.5
    for row in victims[15:20]:
        messy.loc[row, "Date"] = None
        df.loc[row, "order_date"] = pd.NaT
        if not keep_undated:
            left_out.add(row)
    answers["missing_values|Date"] = "keep" if keep_undated else "reject"
    for row in victims[20:]:
        messy.loc[row, "Qty"] = "two"  # optional field: keep the row, blank the value
        df["units"] = df["units"].astype(object)
        df.loc[row, "units"] = None

    if columns["line_number"] is None:
        # Numbered by the script, which cannot know which order a row with no order ID came from.
        df["line_number"] = messy.groupby("Order No").cumcount() + 1

    expected = df.drop(index=sorted(left_out))
    if order_total:
        first = ~expected.duplicated("order_id")
        expected["revenue"] = amounts[expected.index].where(first)
    return messy, expected[FIELDS], {r + 1 for r in left_out}, MappingChoice(columns=columns, answers=answers)


def _same(a: object, b: object) -> bool:
    if pd.isna(a) or pd.isna(b):
        return bool(pd.isna(a) and pd.isna(b))
    if isinstance(a, float) or isinstance(b, float):
        return abs(float(a) - float(b)) < 1e-6
    return a == b


def run_case(clean: pd.DataFrame, seed: int) -> dict:
    messy, expected, left_out, choice = make_case(clean, seed)
    with tempfile.TemporaryDirectory() as tmp:
        path, out = Path(tmp) / "messy.csv", Path(tmp) / "out"
        messy.to_csv(path, index=False)
        session = IntakeSession(path, load_target("sales"))
        try:
            needed = {q.key for q in session.check(choice).questions}
            report = transform(session, path, choice, out)
            first = (out / "clean.csv").read_bytes()
            transform(session, path, choice, out)
            repeatable = first == (out / "clean.csv").read_bytes()
        finally:
            session.src.close()
        got = duckdb.connect().execute(f"SELECT * FROM read_parquet('{out / 'clean.parquet'}')").df()
        bad = set(pd.read_csv(out / "bad_rows.csv")["Row (header not counted)"])
    wrong: Counter = Counter()
    if len(got) == len(expected):
        for field in FIELDS:
            wrong[field] += sum(not _same(a, b) for a, b in zip(got[field], expected[field]))
    return {
        "cells": expected.size,
        "wrong": +wrong,
        "rows_match": len(got) == len(expected),
        "right_rows_left_out": bad == left_out,
        "checks_pass": all(c["ok"] for c in report["checks"]),
        "questions_match": needed == set(choice.answers),
        "repeatable": repeatable,
    }


def evaluate(cases: int) -> dict:
    clean = pd.read_csv(CLEAN)
    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(lambda s: run_case(clean, s), range(cases)))
    wrong = sum((d["wrong"] for d in done), Counter())
    exact = [d["rows_match"] and not d["wrong"] and d["right_rows_left_out"] for d in done]
    return {
        "files": cases,
        "files rebuilt exactly": f"{sum(exact)}/{cases}",
        "values compared": sum(d["cells"] for d in done if d["rows_match"]),
        "wrong values": dict(wrong),
        "right rows left out": f"{sum(d['right_rows_left_out'] for d in done)}/{cases}",
        "script's own checks passed": f"{sum(d['checks_pass'] for d in done)}/{cases}",
        "asked exactly the needed questions": f"{sum(d['questions_match'] for d in done)}/{cases}",
        "same output on a second run": f"{sum(d['repeatable'] for d in done)}/{cases}",
        "problem seeds": [s for s, ok in enumerate(exact) if not ok],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=int, default=24)
    print(json.dumps(evaluate(parser.parse_args().cases), indent=2))
