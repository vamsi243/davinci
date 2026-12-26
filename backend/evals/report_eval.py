"""Scores report numbers from start to finish against separate pandas calculations.

Each case makes a messy file from known-correct data, cleans it with the generated script, builds
the report, and compares every figure with one worked out from the correct data. The expected
figures never touch the report's SQL.

    python -m evals.report_eval
"""

from __future__ import annotations

import argparse
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import pandas as pd

from app.intake.session import IntakeSession
from app.intake.target import load_target
from app.intake.transform import transform
from app.report.analyses import CleanData
from app.report.source_check import check_report
from evals.transform_eval import CLEAN, make_case


def measure(df: pd.DataFrame, metric: str) -> Optional[float]:
    if metric == "revenue":
        return df["revenue"].sum()
    if metric == "units":
        return pd.to_numeric(df["units"]).sum()
    if metric == "order_value":
        return df["revenue"].sum() / df["order_id"].nunique()
    known = df.dropna(subset=["margin_pct"])
    return (known["margin_pct"] * known["revenue"]).sum() / known["revenue"].sum() if known["revenue"].sum() > 0 else None


def band(pct: float) -> str:
    if pd.isna(pct):
        return "Not given"
    for limit, name in ((0, "No discount"), (10, "Up to 10%"), (20, "10–20%"), (30, "20–30%")):
        if pct <= limit:
            return name
    return "Over 30%"


def expected_values(df: pd.DataFrame, id_: str) -> dict[str, Optional[float]]:
    metric, by = id_.split("_by_")
    if by == "date":
        dated = df.dropna(subset=["order_date"])
        dates = pd.to_datetime(dated["order_date"])
        days, months = (dates.max() - dates.min()).days, dates.dt.to_period("M").nunique()
        freq, style = ("D", "{d} %b %Y") if days <= 31 else ("W-SUN", "{d} %b %Y") if months < 4 else ("M", "%b %Y")
        periods = dates.dt.to_period(freq)
        every = pd.period_range(periods.min(), periods.max(), freq=freq)
        return {p.start_time.strftime(style.replace("{d}", str(p.start_time.day))): measure(dated[periods == p], metric) for p in every}
    key = df["discount_pct"].map(band) if by == "discount" else df[by].astype(object).where(df[by].notna(), "Not given")
    return {str(k): measure(g, metric) for k, g in df.groupby(key)}


def near(a: Optional[float], b: Optional[float]) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= max(1e-4, abs(b) * 1e-9)


def run_case(clean: pd.DataFrame, seed: int) -> dict:
    messy, expected, _, choice = make_case(clean, seed)
    with tempfile.TemporaryDirectory() as tmp:
        path, out = Path(tmp) / "messy.csv", Path(tmp) / "out"
        messy.to_csv(path, index=False)
        session = IntakeSession(path, load_target("sales"))
        try:
            transform(session, path, choice, out)
        finally:
            session.src.close()
        with CleanData(out) as data:
            suggested = data.suggest()
            results = {a.id: data.run_analysis(a.id) for a in suggested.available}
            again = {a.id: data.run_analysis(a.id) for a in suggested.available}
            headlines = {h.label: h.value for h in data.headlines()}
            source_check, _ = check_report(out, {i: (i, r) for i, r in results.items()}, data.headlines(), data.symbol)
    values, wrong = 0, []
    for id_, result in results.items():
        got, want = dict(zip(result.labels, result.values)), expected_values(expected, id_)
        values += len(want)
        wrong += [f"{id_}: {k}" for k in set(got) | set(want) if k not in got or k not in want or not near(got[k], want[k])]
    for label, metric in (("Revenue", "revenue"), ("Average order value", "order_value"), ("Units sold", "units"), ("Margin", "margin")):
        if label in headlines:
            values += 1
            if not near(headlines[label], measure(expected, metric)):
                wrong.append(f"headline: {label}")
    order_total = "order_total" in choice.answers.values()
    unsafe = {i for i in results if i.startswith("margin") or i in ("revenue_by_product_line", "revenue_by_discount")}
    return {
        "values": values,
        "wrong": wrong,
        "charts": len(results),
        "order_total": order_total,
        "misleading": len(unsafe) if order_total else 0,
        "checks": all(r.check_ok for r in results.values()),
        "repeatable": results == again,
        "source": source_check.status == "matched",
    }


def evaluate(cases: int) -> dict:
    clean = pd.read_csv(CLEAN)
    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(lambda s: run_case(clean, s), range(cases)))
    return {
        "files": cases,
        "charts": sum(d["charts"] for d in done),
        "numbers compared": sum(d["values"] for d in done),
        "wrong numbers": sum(len(d["wrong"]) for d in done),
        "examples": sorted({w for d in done for w in d["wrong"]})[:8],
        "files with only order totals": sum(d["order_total"] for d in done),
        "misleading charts offered for those": sum(d["misleading"] for d in done),
        "every chart adds up": f"{sum(d['checks'] for d in done)}/{cases}",
        "matched the original file": f"{sum(d['source'] for d in done)}/{cases}",
        "same report on a second run": f"{sum(d['repeatable'] for d in done)}/{cases}",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=int, default=40)
    print(json.dumps(evaluate(parser.parse_args().cases), indent=2, ensure_ascii=False))
