"""Does "Matches your original file" mean anything? Plants errors and counts how many are caught.

Each error is a realistic bug: in the cleaning script, in the report's queries, or in the clean
file itself. The check must flag every one that changes a figure, and stay quiet on awkward files
that were handled correctly.

    python -m evals.source_check_eval
"""

from __future__ import annotations

import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

import duckdb
import pandas as pd

from app.intake.session import IntakeSession, MappingChoice
from app.intake.target import load_target
from app.intake.transform import build_config, generate_script, run_script
from app.report.analyses import CleanData, Result
from app.report.source_check import check_clean, check_report, run_recount
from evals.transform_eval import CLEAN, FIELDS, make_case

# (what goes wrong, text in the cleaning script, what the bug turns it into)
SCRIPT_BUGS = [
    ("brackets no longer mean negative", "'-\\\\1')", "'\\\\1')"),
    ("rows with a bad amount are kept", 'if field["on_invalid"] == "reject":', "if False:"),
    ("percentages are never multiplied by 100", "* {field['multiply_by']}, 6)", "* 1, 6)"),
    ("region names aren't combined", "return f\"CASE lower({col}) {whens} ELSE {col} END\"", "return col"),
    ("amounts are rounded to whole dollars", "* {field['multiply_by']}, 6)", "* {field['multiply_by']}, 0)"),
    ("repeated rows are dropped", "WHERE len(reasons) = 0\")", "WHERE len(reasons) = 0 AND line_number = 1\")"),
    ("order totals are counted on every row", "UPDATE clean SET revenue = NULL WHERE", "UPDATE clean SET revenue = NULL WHERE false AND"),
    ("dates are a day late", "parsed = f\"TRY_STRPTIME({col}, {text(fmt)})\"", "parsed = f\"(TRY_STRPTIME({col}, {text(fmt)}) + INTERVAL 1 DAY)\""),
]


def _swap(folder: Path, sql: str) -> None:
    """Change the clean file, keeping its row count and total the same."""
    con, path = duckdb.connect(), folder / "clean.parquet"
    con.execute(f"CREATE TABLE d AS SELECT * FROM read_parquet('{path}')")
    con.execute(sql)
    con.execute(f"COPY d TO '{path}' (FORMAT parquet)")


FILE_BUGS = [
    ("two regions are swapped", "UPDATE d SET region = CASE region WHEN 'NSW' THEN 'VIC' WHEN 'VIC' THEN 'NSW' ELSE region END"),
    ("one row lands in the wrong product", "UPDATE d SET product_line = (SELECT max(product_line) FROM d) WHERE rowid = (SELECT min(rowid) FROM d WHERE revenue > 0 AND product_line <> (SELECT max(product_line) FROM d))"),
    ("one cent moves between two rows", "UPDATE d SET revenue = revenue + CASE rowid WHEN 0 THEN 0.01 ELSE -0.01 END WHERE rowid IN (0, (SELECT min(rowid) FROM d WHERE region <> (SELECT region FROM d WHERE rowid = 0)))"),
]


def _add_one(r: Result) -> None:
    i = next(i for i, v in enumerate(r.values) if v is not None)
    r.values[i] += 1


def _swap_labels(r: Result) -> None:
    r.labels[0], r.labels[1] = r.labels[1], r.labels[0]


RESULT_BUGS: list[tuple[str, Callable[[Result], None]]] = [
    ("a chart value is off by one", _add_one),
    ("two labels change places", _swap_labels),
    ("a group is missing", lambda r: (r.labels.pop(), r.values.pop()) and None),
]


def _check(path: Path, choice: MappingChoice, bug: Optional[tuple[str, str]] = None, sql: str = "", spoil: Optional[Callable[[Result], None]] = None) -> tuple[str, list[str]]:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        session = IntakeSession(path, load_target("sales"))
        try:
            config = build_config(session.profile, session.target, choice)
            code = generate_script(config)
            if bug:
                assert code.count(bug[0]) == 1, bug
                code = code.replace(*bug)
            (out / "transform.py").write_text(code, encoding="utf-8")
            run = run_script(out / "transform.py", path, out)
            answer = run_recount(config, session.src.headers, path, out)
        finally:
            session.src.close()
        if "problem" in answer:
            return "not_checked", [answer["problem"]]
        if sql:
            _swap(out, sql)
        cleaned = check_clean(run, answer)
        with CleanData(out) as data:
            results = {a.id: (a.title, data.run_analysis(a.id)) for a in data.suggest().available}
            if spoil:
                spoil(results["revenue_by_region"][1])
            found, warnings = check_report(out, results, data.headlines(), data.symbol)
        return ("matched" if cleaned["ok"] else "different") if found.status == "matched" else found.status, warnings or [cleaned["detail"]]


def bug_cases(clean: pd.DataFrame, folder: Path) -> list[tuple[str, str, list[str]]]:
    """Each bug on the first test file where it could matter."""

    def run(job: tuple[int, tuple]) -> tuple[str, str, list[str]]:
        n, (name, need, kwargs) = job
        for seed in range(60):
            messy, _, _, choice = make_case(clean, seed)
            if need(messy, choice):
                path = folder / f"bug{n}.csv"
                messy.to_csv(path, index=False)
                return (name, *_check(path, choice, **kwargs))
        raise AssertionError(f"No test file suits: {name}")

    split = lambda m, c: "order_total" not in c.answers.values()  # noqa: E731
    needs = {
        "brackets no longer mean negative": lambda m, c: m["Amount"].astype(str).str.startswith("(").any(),
        "percentages are never multiplied by 100": lambda m, c: split(m, c) and "fraction" in c.answers.values(),
        "order totals are counted on every row": lambda m, c: not split(m, c),
        "repeated rows are dropped": lambda m, c: m["Order No"].duplicated().any(),
    }
    jobs = [(name, needs.get(name, split), {"bug": (old, new)}) for name, old, new in SCRIPT_BUGS]
    jobs += [(name, split, {"sql": sql}) for name, sql in FILE_BUGS] + [(name, split, {"spoil": f}) for name, f in RESULT_BUGS]
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(run, enumerate(jobs)))


def _sales(n: int = 400, **columns: Callable[[int], str]) -> pd.DataFrame:
    base = {
        "Order": lambda i: f"A{i // 2}", "Date": lambda i: f"2026-{i % 12 + 1:02d}-{i % 28 + 1:02d}", "Product": lambda i: f"P{i % 4}",
        "Region": lambda i: ["NSW", "vic", "Queensland"][i % 3], "Amount": lambda i: f"{i * 1.37 + 5:.2f}", "Qty": lambda i: str(i % 9 + 1),
    }  # fmt: skip
    return pd.DataFrame({k: [f(i) for i in range(n)] for k, f in {**base, **columns}.items()})


def awkward_files(folder: Path) -> list[tuple[str, str, list[str]]]:
    """Unusual but valid files. None should raise a false alarm."""
    columns = {f: None for f in FIELDS} | {"order_id": "Order", "order_date": "Date", "product_line": "Product", "region": "Region", "revenue": "Amount", "units": "Qty"}
    pick = lambda *options: lambda i: options[i % len(options)]  # noqa: E731
    files: dict[str, tuple[pd.DataFrame, dict]] = {
        "semicolons": (_sales(), {"sep": ";"}),
        "tabs": (_sales(), {"sep": "\t"}),
        "windows line ends and a byte mark": (_sales(), {"lineterminator": "\r\n", "encoding": "utf-8-sig"}),
        "older Excel text": (_sales(Product=pick("Café", "Crème", "Thé")), {"encoding": "latin-1"}),
        "quotes, commas and line breaks in cells": (_sales(Product=pick('Big "A", red', "Two\nlines", "Plain")), {}),
        "tabs and hard spaces around values": (_sales(Product=pick("Tea\t", "Tea", " Tea\u00a0", "Milk"), Amount=lambda i: f"\u00a0{i + 1}.50 "), {}),
        "blanks in many spellings": (_sales(Region=pick("N/A", "null", "", "NSW", "-", "VIC", "none")), {}),
        "odd numbers": (_sales(Amount=pick("1,234.50", "$5", "-$7.25", "(8.10)", "AUD 40", "1.5e3", "+12", ".5", "12.", "1,23,456"), Qty=pick("1", "2.0", "2.5", "x")), {}),
        "infinity and other non-numbers": (_sales(Amount=lambda i: ["inf", "Infinity", "1_000", "0x10"][i // 40] if i % 40 == 0 and i < 160 else f"{i + 1}"), {}),
        "more than ten products": (_sales(Product=lambda i: f"P{i % 17:02d}"), {}),
        "one sale far in the past": (_sales(Date=lambda i: "2015-03-02" if i == 7 else f"2026-{i % 12 + 1:02d}-03"), {}),
        "a few weeks": (_sales(Date=lambda i: f"2026-0{i % 2 + 2}-{i % 27 + 1:02d}"), {}),
        "names that look like SQL": (_sales(Product=pick("x'); DROP TABLE raw;--", "'", '"')), {}),
        "refunds bigger than sales": (_sales(Amount=lambda i: f"{-900 if i % 4 == 0 else 100}"), {}),
        "accents and emoji in capitals": (_sales(Region=pick("ÉIRE", "NSW", "İzmir", "🌏")), {}),
    }

    def run(job: tuple[int, tuple[str, tuple[pd.DataFrame, dict]]]) -> tuple[str, str, list[str]]:
        n, (name, (frame, how)) = job
        path = folder / f"awkward{n}.csv"
        frame.to_csv(path, index=False, **how)
        return (name, *_check(path, MappingChoice(columns=columns, answers={})))

    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(run, enumerate(files.items())))


def evaluate() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        bugs, awkward = bug_cases(pd.read_csv(CLEAN), Path(tmp)), awkward_files(Path(tmp))
    return {
        "planted errors caught": f"{sum(s == 'different' for _, s, _ in bugs)}/{len(bugs)}",
        "missed": [name for name, s, _ in bugs if s != "different"],
        "example warnings": [w[0] for _, _, w in bugs[:3] + bugs[8:10]],
        "awkward files that matched": f"{sum(s == 'matched' for _, s, _ in awkward)}/{len(awkward)}",
        "didn't match": {name: [s, *w[:2]] for name, s, w in awkward if s != "matched"},
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2, ensure_ascii=False))
