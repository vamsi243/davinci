"""Scores the studio on many kinds of dataset, without AI. Needs no key.

Each dataset is generated clean, so the right answer is known. Then it is damaged the way real files
are, and the studio has to get the right answer back. The answers never come from the studio itself.

    python -m evals.studio_eval               # every kind of data
    python -m evals.studio_eval --part 1/3    # a third of them, to run parts side by side
"""

from __future__ import annotations

import argparse
import csv
import io
import random
import shutil
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

import duckdb

from app.studio import pipeline
from app.studio.reports import Query, suggest
from app.studio.templates import templates
from app.studio.workspace import Workspaces, fingerprint

ROWS = 1500
Maker = Callable[[random.Random, int], dict[str, Any]]


def day(r: random.Random, start: date = date(2024, 1, 1), days: int = 700) -> date:
    return start + timedelta(days=r.randrange(days))


def money(r: random.Random, top: float) -> float:
    return round(r.uniform(-top / 20, top), 2)


# Kind of data -> (expected template, how one clean row is made)
KINDS: dict[str, tuple[str, Maker]] = {
    "sales": ("sales", lambda r, i: {"order_no": f"SO{i:05d}", "sale_date": day(r), "state": r.choice(["NSW", "VIC", "QLD"]), "product_name": r.choice(["Tea", "Coffee", "Cocoa"]), "qty": r.randint(1, 40), "sales_amount": money(r, 9000)}),
    "marketing": ("marketing", lambda r, i: {"Campaign Name": r.choice(["Spring Launch", "Brand", "Retargeting"]), "Day": day(r), "Platform": r.choice(["Google", "Meta", "TikTok"]), "Impr": r.randint(100, 90000), "Clicks": r.randint(0, 900), "Amount Spent": round(r.uniform(1, 900), 2), "Conv": r.randint(0, 40)}),
    "invoices": ("invoices", lambda r, i: {"InvoiceNo": f"{i:06d}", "BillTo": r.choice(["Acme Pty Ltd", "Bright & Co", "O'Neil, Sons"]), "IssueDate": day(r), "PaymentDue": day(r), "GST": round(r.uniform(1, 300), 2), "InvoiceTotal": money(r, 4000), "PaymentStatus": r.choice(["Paid", "Unpaid", "Part paid"])}),
    "bank": ("transactions", lambda r, i: {"Posting Date": day(r), "Narrative": f"Card {r.randrange(10**6)}", "Withdrawal": round(r.uniform(1, 500), 2), "Deposit": round(r.uniform(1, 500), 2), "Running Balance": money(r, 90000), "Expense Category": r.choice(["Rent", "Food", "Travel"])}),
    "logistics": ("logistics", lambda r, i: {"Consignment No": f"C{i:07d}", "Dispatch Date": day(r), "Delivered": day(r), "Courier": r.choice(["DHL", "UPS", "StarTrack"]), "Weight kg": round(r.uniform(0.1, 90), 3), "Shipping Cost": round(r.uniform(4, 400), 2), "Delivery City": r.choice(["Perth", "Hobart", "Darwin"])}),
    "hr": ("hr", lambda r, i: {"Emp ID": f"E{i:04d}", "Division": r.choice(["Ops", "Sales", "Legal"]), "Position": r.choice(["Lead", "Analyst"]), "Hire Date": day(r, date(2005, 1, 1), 7000), "Annual Salary": r.randint(50, 190) * 1000, "Contract Type": r.choice(["Full time", "Casual"])}),
    "support": ("support", lambda r, i: {"Ticket Number": f"T-{i}", "Date Created": day(r), "Severity": r.choice(["Low", "High", "Urgent"]), "Issue Type": r.choice(["Billing", "Login"]), "CSAT": r.randint(1, 5), "FRT": r.randint(1, 900)}),
    "shop": ("ecommerce", lambda r, i: {"Order Number": f"#{1000 + i}", "Purchase Date": day(r), "Lineitem name": r.choice(["Mug", "Cap", "Pen"]), "Lineitem quantity": r.randint(1, 9), "Lineitem price": round(r.uniform(2, 60), 2), "Subtotal": round(r.uniform(2, 500), 2), "Shipping Country": r.choice(["AU", "NZ", "NA"])}),
    "stock": ("inventory", lambda r, i: {"Item Code": f"{i:05d}", "Item Name": r.choice(["Bolt", "Nut"]), "Site": r.choice(["A1", "B2"]), "On Hand": r.randint(-5, 500), "Reorder Point": r.randint(5, 50), "Cost Price": round(r.uniform(0.1, 90), 2), "Vendor": r.choice(["Zed", "Yak"])}),
    "survey": ("survey", lambda r, i: {"Respondent ID": f"P{i}", "Submitted At": day(r), "Overall Rating": r.randint(1, 10), "Age Range": r.choice(["18-24", "25-34", "35+"]), "Which pet?": r.choice(["None", "Cat", "Dog"]), "Country": r.choice(["AU", "NZ"])}),
    "sensors": ("other", lambda r, i: {"probe": r.choice(["p1", "p2", "p3"]), "reading_day": day(r), "temp_c": round(r.uniform(-20, 45), 2), "humidity": round(r.uniform(5, 99), 1), "alarm": r.choice([True, False])}),
    "clinic": ("other", lambda r, i: {"visit_ref": f"V{i:05d}", "seen_on": day(r), "ward": r.choice(["North", "South"]), "systolic": r.randint(90, 180), "bmi": round(r.uniform(16, 45), 1), "smoker": r.choice([True, False])}),
    "football": ("other", lambda r, i: {"match_day": day(r), "home": r.choice(["Reds", "Blues", "Greens"]), "goals_home": r.randint(0, 6), "goals_away": r.randint(0, 6), "attendance": r.randint(500, 60000)}),
    "property": ("other", lambda r, i: {"listing": f"L{i}", "suburb": r.choice(["Kew", "Bondi", "Glebe"]), "bedrooms": r.randint(1, 6), "land_m2": round(r.uniform(80, 900), 1), "asking_price": r.randint(300, 4000) * 1000, "listed": day(r)}),
    "energy": ("other", lambda r, i: {"meter": f"{i % 40:08d}", "read_date": day(r), "kwh": round(r.uniform(0, 80), 3), "tariff": r.choice(["Peak", "Off-peak"]), "solar": r.choice([True, False])}),
}

STYLES = [  # date format, thousands and decimal marks, currency, separator, encoding
    ("%Y-%m-%d", "", ".", "", ",", "utf-8"),
    ("%d/%m/%Y", ",", ".", "$", ",", "utf-8"),
    ("%d.%m.%Y", ".", ",", "", ";", "cp1252"),
    ("%m/%d/%Y", ",", ".", "", "\t", "utf-16"),
]


def damaged(rows: list[dict[str, Any]], style: tuple, r: random.Random) -> tuple[bytes, list[Optional[dict[str, Any]]]]:
    """The file a person might upload, and the clean rows that should come back (None = left out)."""
    when, group, point, symbol, separator, encoding = style
    headers = list(rows[0])
    truth: list[Optional[dict[str, Any]]] = []
    out: list[list[str]] = []
    has_id = isinstance(rows[0][headers[0]], str) and len({x[headers[0]] for x in rows}) == len(rows)
    numbers = [h for h in headers if isinstance(rows[0][h], (int, float)) and not isinstance(rows[0][h], bool)]
    counts = {h: len({x[h] for x in rows}) for h in headers}

    def write(h: str, v: Any) -> str:
        if isinstance(v, bool):
            return r.choice(["Yes", "yes", "YES "]) if v else r.choice(["No", "no"])
        if isinstance(v, date):
            return v.strftime(when)
        if isinstance(v, (int, float)):
            text = f"{abs(v):,}" if isinstance(v, int) else f"{abs(v):,.{3 if round(v, 2) != v else 2}f}"
            text = symbol + text.replace(",", "\0").replace(".", point).replace("\0", group)
            return (f"({text})" if r.random() < 0.5 and symbol else f"-{text}") if v < 0 else text
        if counts[h] <= 5 and r.random() < 0.15:  # capitals and spaces vary, but the usual spelling stays most common
            return r.choice([v.upper(), v.lower(), f"  {v} "])
        return v

    for row in rows:
        clean = dict(row)
        cells = {h: write(h, v) for h, v in row.items()}
        roll = r.random()
        if roll < 0.04:
            h = r.choice(headers[1:])
            cells[h], clean[h] = r.choice(["", "N/A", "null", "-"]), None
        elif roll < 0.06:
            h = r.choice(numbers)
            cells[h], clean[h] = r.choice(["abc", "see notes", "12..5", "TBC"]), None
        out.append(list(cells.values()))
        truth.append(clean)
        if has_id and roll > 0.98:
            out.append(list(cells.values()))
            truth.append(None)
    text = io.StringIO()
    writer = csv.writer(text, delimiter=separator, lineterminator="\r\n")
    if r.random() < 0.5:
        writer.writerow(["Exported by the system"])
        text.write("\r\n")
    writer.writerow(headers)
    writer.writerows(out)
    return text.getvalue().encode(encoding), truth


def same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool) or a is None or b is None:
        return a is b
    return abs(a - b) < 1e-9 * max(1, abs(a)) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else a == b


def truth_report(rows: list[dict[str, Any]], q: Query, header_of: dict[str, str]) -> Optional[dict[str, float]]:
    """The report worked out from the undamaged rows. None for request kinds this doesn't cover."""
    m = q.measure
    if q.filters or len(q.by) != 1 or q.top or q.by[0].edges or m.op not in ("sum", "average", "count") or q.by[0].bucket not in (None, "month", "year"):
        return None
    groups: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        key = row[header_of[q.by[0].column]]
        value = 1 if m.op == "count" else row[header_of[m.column]]
        if isinstance(key, date):
            key = key.replace(day=1, month=1 if q.by[0].bucket == "year" else key.month).isoformat()
        elif isinstance(key, bool):
            key = "Yes" if key else "No"
        groups["Not given" if key is None else str(key)] += [] if value is None else [value]
    return {k: (sum(v) / len(v) if m.op == "average" else sum(v)) if v else None for k, v in groups.items()}


def run(kind: str, style_at: int, seed: int, workspaces: Workspaces) -> dict[str, Any]:
    r = random.Random(f"{kind}/{style_at}/{seed}")
    template, make = KINDS[kind]
    style = STYLES[style_at]
    content, truth = damaged([make(r, i) for i in range(1, ROWS + 1)], style, r)
    ws = workspaces.create(f"{kind}.csv")
    (ws.folder / "original.csv").write_bytes(content)
    pipeline.ingest(ws)
    state = ws.load()
    score: dict[str, Any] = {"cells": 0, "wrong": 0, "figures": 0, "wrong_figures": 0, "problems": [], "template": state.template == template}
    if state.status != "ready":
        return {**score, "problems": [state.error]}
    answer = "day" if style[0].startswith("%d") else "month"
    rules = [x.model_copy(update={"answer": answer}) if x.ask_order else x for x in state.rules]
    asked = sum(x.ask_order for x in state.rules)
    if asked:
        score["problems"].append(f"asked about {asked} date columns that can only be read one way")
    pipeline.edit(ws, state.columns, rules, 42)
    marks = set()
    for _ in range(2):
        pipeline.begin_clean(ws, False)
        pipeline.clean(ws)
        marks.add(str(duckdb.connect().execute(f"SELECT * FROM read_parquet('{ws.clean}')").fetchall()))
    state = ws.load()
    if state.error or state.check is None:
        return {**score, "problems": [state.error]}
    score["repeatable"] = len(marks) == 1
    score["checked"] = state.check.status == "matched" and state.check.file_status == "matched"
    con = duckdb.connect()
    names = [c.name for c in state.clean_columns]
    headers = [c.header for c in state.clean_columns]
    got = {row[0]: row[1:] for row in con.execute(f"SELECT * FROM read_parquet('{ws.clean}')").fetchall()}
    for n, want in enumerate(truth, 1):
        if (want is None) != (n not in got):
            score["wrong"] += 1
            score["problems"].append(f"row {n} should be {'left out' if want is None else 'kept'}")
        elif want is not None:
            for h, name, value in zip(headers, names, got[n]):
                score["cells"] += 1
                if not same(want[h], value):
                    score["wrong"] += 1
                    score["problems"].append(f"row {n} {h}: {want[h]!r} came back as {value!r}")
    rows = [t for t in truth if t is not None]
    for q in suggest(pipeline.columns_of(state), templates()[state.template].reports):
        report = pipeline.make_report(ws, q)
        expected = truth_report(rows, report.query, dict(zip(names, headers)))
        if expected is not None:
            score["figures"] += len(expected)
            points = {p.label: p.value for p in report.result.points}
            bad = [k for k in expected.keys() | points.keys() if k not in points or k not in expected or not same(expected[k], points[k])]
            score["wrong_figures"] += len(bad)
            score["problems"] += [f"{report.look.title}: {k}" for k in bad]
    return score


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--part", default="1/1")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    part, parts = map(int, args.part.split("/"))
    folder = Path(tempfile.mkdtemp(prefix="studio_eval_"))
    totals: dict[str, int] = defaultdict(int)
    try:
        work = [(k, s) for i, k in enumerate(KINDS) for s in (i % 4, (i + 1) % 4)]
        for kind, style in work[part - 1 :: parts]:
            s = run(kind, style, args.seed, Workspaces(folder))
            for key in ("cells", "wrong", "figures", "wrong_figures"):
                totals[key] += s[key]
            for key in ("template", "repeatable", "checked"):
                totals[key] += bool(s.get(key))
            totals["files"] += 1
            print(f"{kind:10} style {style}: {s['cells']:>6,} values, {s['wrong']} wrong; {s['figures']:>3} figures, {s['wrong_figures']} wrong"
                  f"{'' if s['template'] else '; WRONG TEMPLATE'}{'; ' + '; '.join(s['problems'][:3]) if s['problems'] else ''}", flush=True)  # fmt: skip
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    n = totals["files"]
    print(f"\nFiles {n}. Values {totals['cells']:,}, wrong {totals['wrong']}. Figures {totals['figures']:,}, wrong {totals['wrong_figures']}.")
    print(f"Right template {totals['template']}/{n}. Checks passed {totals['checked']}/{n}. Same result twice {totals['repeatable']}/{n}.")


if __name__ == "__main__":
    main()
