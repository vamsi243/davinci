"""Scores column mapping on deliberately messed-up copies of clean data.

We start from data whose correct mapping is known, damage it, and check whether the mapper
recovers the mapping. The answer key comes from the damage we did, never from the mapper.

    python -m evals.mapping_eval                 # dev names: tune against these
    python -m evals.mapping_eval --split heldout # do NOT tune against these
    python -m evals.mapping_eval --split heldout --ai --cases 10  # uses your API key, 2 calls a file
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from app.config import settings
from app.intake.ai_mapping import suggest_with_ai
from app.intake.mapping import find_questions, suggest_mapping
from app.intake.profile import profile
from app.intake.sample import smart_sample
from app.intake.source import Source
from app.intake.target import load_target

CLEAN = Path(__file__).resolve().parents[1] / "data" / "anz_enterprise_revenue_2026.csv"

# Headers people might plausibly use. "heldout" names were fixed before the first run.
NAMES = {
    "dev": {
        "order_id": ["Order Number", "ORDER NO", "OrderID", "Invoice No.", "ord_id", "Sales Order #"],
        "line_number": ["Line No", "Line Item", "order_line"],
        "order_date": ["Date", "Order Dt", "Purchase Date", "InvoiceDate", "Date of Order"],
        "region": ["State", "Sales Region", "TERRITORY", "Region Name"],
        "product_line": ["Product", "Item", "ProductCategory", "Prod Line", "Product Name"],
        "segment": ["Customer Type", "Cust Segment", "Account Type"],
        "revenue": ["Sales", "Net Sales (AUD)", "Line Total", "Rev", "Sales Amt", "Revenue $"],
        "units": ["Qty", "Quantity", "Units Sold", "Order Quantity"],
        "discount_pct": ["Discount", "Disc %", "Discount Rate"],
        "margin_pct": ["Margin", "Gross Margin %", "GM%"],
    },
    "heldout": {
        "order_id": ["Receipt No", "SO Number", "Document Number", "Purchase Ref", "Txn ID"],
        "line_number": ["Pos", "Seq No", "Line Seq"],
        "order_date": ["Booked On", "Sold Date", "Trans Dt", "Day"],
        "region": ["Province", "Branch State", "Sales Area", "Geo"],
        "product_line": ["Item Description", "Goods", "Product Group", "Merchandise"],
        "segment": ["Client Tier", "Business Size", "Customer Class"],
        "revenue": ["Net Amount", "Ext Price", "Sales Value", "Income", "Net Rev AUD"],
        "units": ["Pieces", "Qty Ordered", "No of Units", "Count"],
        "discount_pct": ["Markdown %", "Rebate Pct", "Disc Rate"],
        "margin_pct": ["Profit %", "GP Pct", "Margin Rate"],
    },
}
OPTIONAL = ["line_number", "region", "segment", "units", "discount_pct", "margin_pct"]


def make_case(clean: pd.DataFrame, split: str, seed: int) -> tuple[pd.DataFrame, dict[str, str], set[str]]:
    """Returns (messy table, correct field -> header, questions that must be asked)."""
    rnd = random.Random(f"{split}-{seed}")
    df = clean.sample(1500, random_state=seed).reset_index(drop=True)
    # Several products per order; order-level fields are shared within an order.
    order = pd.Series(range(len(df))) // rnd.choice([1, 2, 3])
    df["order_id"] = rnd.choice(["ORD-", "", "INV"]) + (order + 10000).astype(str)
    df["line_number"] = df.groupby("order_id").cumcount() + 1
    for col in ("order_date", "region", "segment"):
        df[col] = df.groupby("order_id")[col].transform("first")
    several = bool((df["line_number"] > 1).any())
    asks: set[str] = set()

    dates = pd.to_datetime(df["order_date"])
    fmt = rnd.choice(["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%b-%Y"])
    if fmt in ("%d/%m/%Y", "%m/%d/%Y") and rnd.random() < 0.3:
        dates = dates.map(lambda d: d.replace(day=min(d.day, 12)) if pd.notna(d) else d)
        asks.add("ambiguous_dates")
    df["order_date"] = dates.dt.strftime(fmt)
    if df["order_date"].isna().any():
        asks.add("missing_values")
    unit_price = df["revenue"] / df["units"]
    if several and rnd.random() < 0.3:
        df["revenue"] = df.groupby("order_id")["revenue"].transform("sum").round(2)
        asks.add("repeated_order_total")
    if rnd.random() < 0.4:
        df["revenue"] = df["revenue"].map("${:,.2f}".format)
    pct_as_fraction = rnd.random() < 0.3
    for col in ("discount_pct", "margin_pct"):
        if pct_as_fraction:
            df[col] = (df[col] / 100).round(4)
        elif rnd.random() < 0.3:
            df[col] = df[col].astype(str) + "%"
    if rnd.random() < 0.4:
        names = {"NSW": "New South Wales", "VIC": "Victoria", "QLD": "Queensland"}
        df["region"] = df["region"].replace(names)
    if rnd.random() < 0.3:  # another company: none of the listed values
        df["segment"] = df["segment"].map({"Enterprise": "Consumer", "Mid-Market": "Corporate", "SMB": "Home Office"})
    for col in ("region", "revenue", "units"):
        df[col] = df[col].astype(object).where(pd.Series([rnd.random() > 0.03 for _ in df.index]), None)

    truth = {f: rnd.choice(NAMES[split][f]) for f in NAMES[split]}
    for field in OPTIONAL:
        if rnd.random() < 0.25:
            del truth[field]
    if pct_as_fraction and {"discount_pct", "margin_pct"} & set(truth):
        asks.add("percent_scale")
    out = pd.DataFrame({header: df[field] for field, header in truth.items()})

    # Extra columns that must stay unmapped.
    extras = {
        "Ship Date": (dates + pd.to_timedelta(3, unit="D")).dt.strftime(fmt),
        "Unit Price": unit_price.round(2),
        "Cost": (unit_price * 0.4).round(2),
        "Order Total": unit_price.round(2) * 3,
        "Customer Email": [f"user{i}@example.com" for i in df.index],
        "Sales Rep": [rnd.choice(["Ana Li", "Bo Chen", "Cy Diaz"]) for _ in df.index],
        "Postal Code": [rnd.randint(2000, 6999) for _ in df.index],
        "Payment Method": [rnd.choice(["Card", "Cash", "Invoice"]) for _ in df.index],
        "Row ID": range(1, len(df) + 1),
    }
    for header in rnd.sample(sorted(extras), rnd.randint(2, 6)):
        out[header] = extras[header]
    headers = list(out.columns)
    rnd.shuffle(headers)
    return out[headers], truth, asks


def run_case(clean: pd.DataFrame, split: str, seed: int, ai: bool = False) -> dict:
    messy, truth, asks = make_case(clean, split, seed)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "messy.csv"
        messy.to_csv(path, index=False)
        results = []
        for _ in range(2):  # the second run checks repeatability
            with Source(path) as src:
                prof, target = profile(src), load_target("sales")
                result = suggest_mapping(src, prof, target)
                if ai:
                    extra = {s.field: s for s in asyncio.run(suggest_with_ai(prof, smart_sample(src, prof), target, result))}
                    result.suggestions = [extra.get(s.field, s) for s in result.suggestions]
                    chosen = {s.field: s.column for s in result.suggestions if s.column}
                    result.questions = find_questions(src, prof, target, chosen)
                    for s in result.suggestions:  # wording may vary between runs; the match may not
                        s.reason = ""
                results.append(result)
    result = results[0]
    rows = [
        {"field": s.field, "got": s.column, "want": truth.get(s.field), "status": s.status, "confidence": s.confidence}
        for s in result.suggestions
    ]
    mapped = {s.column: s.field for s in result.suggestions if s.column}
    # A question can only be asked about a column that was found.
    needs = {"repeated_order_total": ["order_id", "revenue"], "ambiguous_dates": ["order_date"], "missing_values": ["order_date"]}
    askable = {q for q in asks if all(mapped.get(truth[f]) == f for f in needs.get(q, []))}
    if "percent_scale" in askable and not any(mapped.get(truth.get(f)) == f for f in ("discount_pct", "margin_pct")):
        askable.discard("percent_scale")
    return {
        "rows": rows,
        "repeatable": results[0] == results[1],
        "questions_missed": sorted(askable - {q.id for q in result.questions}),
        "questions_false": sorted({q.id for q in result.questions} - asks),
        "questions_expected": len(askable),
    }


def evaluate(split: str, cases: int, ai: bool = False) -> dict:
    clean = pd.read_csv(CLEAN)
    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(lambda s: run_case(clean, split, s, ai), range(cases)))
    rows = [r for d in done for r in d["rows"]]
    present = [r for r in rows if r["want"]]
    absent = [r for r in rows if not r["want"]]
    high = [r for r in rows if r["status"] == "high"]
    confirm = [r for r in rows if r["status"] == "confirm"]

    def pct(hits: int, total: int) -> str:
        return f"{hits}/{total} ({hits / total:.0%})" if total else "n/a"

    return {
        "split": split,
        "files": cases,
        "ai": settings.llm_model if ai else "off",
        "columns found correctly": pct(sum(r["got"] == r["want"] for r in present), len(present)),
        "mapped to the WRONG column": pct(sum(bool(r["got"]) and r["got"] != r["want"] for r in rows), len(rows)),
        "absent fields left empty": pct(sum(not r["got"] for r in absent), len(absent)),
        "'high' suggestions that are right": pct(sum(r["got"] == r["want"] for r in high), len(high)),
        "'confirm' suggestions that are right": pct(sum(r["got"] == r["want"] for r in confirm), len(confirm)),
        "files needing no correction": pct(sum(all(r["got"] == r["want"] for r in d["rows"]) for d in done), cases),
        "same answer on a second run": pct(sum(d["repeatable"] for d in done), cases),
        "needed questions asked": pct(
            sum(d["questions_expected"] - len(d["questions_missed"]) for d in done),
            sum(d["questions_expected"] for d in done),
        ),
        "needless questions": sum(len(d["questions_false"]) for d in done),
        "mistakes": Counter(
            f"{r['field']}: wanted {r['want']}, got {r['got']} [{r['status']}]" for r in rows if r["got"] != r["want"]
        ).most_common(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=list(NAMES), default="dev")
    parser.add_argument("--cases", type=int, default=40)
    parser.add_argument("--ai", action="store_true", help="let the AI model fill the gaps (needs an API key)")
    args = parser.parse_args()
    if args.ai and not settings.has_llm_key:
        parser.error("--ai needs an API key in backend/.env")
    print(json.dumps(evaluate(args.split, args.cases, args.ai), indent=2))
