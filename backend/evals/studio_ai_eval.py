"""Scores the studio's agents with your real AI model. Needs an API key, and makes real calls.

Each answer is judged by comparing the figures with ones worked out here from undamaged rows, never by
what the AI says. Questions that can't be answered must be turned down, not guessed at.

    python -m evals.studio_ai_eval              # every question once, cleaning code for four datasets
    python -m evals.studio_ai_eval --runs 2     # twice, to see whether answers repeat
    python -m evals.studio_ai_eval --models google-gla:gemini-3.8-flash,google-gla:gemini-3.5-flash-lite
                                                # the same test for each model, side by side, without the backup
"""

from __future__ import annotations

import argparse
import asyncio
import random
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Optional

from app.agent.pydantic_agent import describe_ai_error
from app.config import settings
from app.studio import agents, pipeline
from app.studio.workspace import Workspace, Workspaces
from evals.studio_eval import KINDS, STYLES, damaged, same

Row = dict[str, Any]
Answer = dict[tuple[str, Optional[str]], float]


def group(rows: list[Row], key: Callable[[Row], Any], value: Callable[[Row], Any], how: str = "sum", split: Optional[Callable[[Row], Any]] = None) -> Answer:
    found: dict[tuple[str, Optional[str]], list[float]] = defaultdict(list)
    for r in rows:
        if key(r) is not None and value(r) is not None and (split is None or split(r) is not None):
            found[(str(key(r)), str(split(r)) if split else None)].append(value(r))
    return {k: len(v) if how == "count" else sum(v) / len(v) if how == "average" else sum(v) for k, v in found.items()}


def month(name: str) -> Callable[[Row], Any]:
    return lambda r: r[name] and r[name].replace(day=1).isoformat()


# Dataset, question, and the right answer worked out from the rows. None: it can't be answered.
QUESTIONS: list[tuple[str, str, Optional[Callable[[list[Row]], Answer]]]] = [
    ("sales", "Show me total sales by state", lambda d: group(d, lambda r: r["state"], lambda r: r["sales_amount"])),
    ("sales", "How have sales moved month to month?", lambda d: group(d, month("sale_date"), lambda r: r["sales_amount"])),
    ("sales", "avg qty per product pls", lambda d: group(d, lambda r: r["product_name"], lambda r: r["qty"], "average")),
    ("sales", "Total sales by product, split by state", lambda d: group(d, lambda r: r["product_name"], lambda r: r["sales_amount"], split=lambda r: r["state"])),
    ("sales", "Total sales by product, only for VIC", lambda d: group([r for r in d if r["state"] == "VIC"], lambda r: r["product_name"], lambda r: r["sales_amount"])),
    ("sales", "What was the profit margin by state?", None),
    ("logistics", "Average weight for each courier", lambda d: group(d, lambda r: r["Courier"], lambda r: r["Weight kg"], "average")),
    ("logistics", "How many shipments went to each city?", lambda d: group(d, lambda r: r["Delivery City"], lambda r: 1, "count")),
    ("logistics", "What did shipping cost us by courier in total?", lambda d: group(d, lambda r: r["Courier"], lambda r: r["Shipping Cost"])),
    ("logistics", "Which drivers were late most often?", None),
    ("clinic", "Average BMI by ward", lambda d: group(d, lambda r: r["ward"], lambda r: r["bmi"], "average")),
    ("clinic", "Count visits by ward for smokers only", lambda d: group([r for r in d if r["smoker"] is True], lambda r: r["ward"], lambda r: 1, "count")),
    ("clinic", "Forecast next year's visits", None),
    ("energy", "Total kwh by tariff", lambda d: group(d, lambda r: r["tariff"], lambda r: r["kwh"])),
    ("energy", "Monthly kwh as a trend", lambda d: group(d, month("read_date"), lambda r: r["kwh"])),
    ("energy", "Compare average kwh with and without solar", lambda d: group(d, lambda r: {True: "Yes", False: "No"}.get(r["solar"]), lambda r: r["kwh"], "average")),
]


def prepare(folder: Path, kind: str, style: int) -> tuple[Workspace, list[Row]]:
    r = random.Random(f"ai/{kind}")
    content, truth = damaged([KINDS[kind][1](r, i) for i in range(1, 801)], STYLES[style], r)
    ws = Workspaces(folder).create(f"{kind}.csv")
    (ws.folder / "original.csv").write_bytes(content)
    pipeline.ingest(ws)
    return ws, [t for t in truth if t is not None]


def judge(turn: Any, expected: Optional[Answer]) -> str:
    """Empty when right, otherwise what was wrong."""
    if expected is None:
        return "made a report for something it can't know" if turn.made else ""
    if not turn.made:
        return "made no report"
    problems = []
    for report in turn.made:
        if report.status != "matched":
            problems.append("report not checked")
            continue
        got = {(p.label, p.series): p.value for p in report.result.points if p.value is not None and "Not given" not in (p.label, p.series)}
        if got.keys() == expected.keys() and all(same(float(expected[k]), float(got[k])) for k in got):
            return ""
        problems.append(f"different figures: {report.reading}")
    return "; ".join(problems)


# US dollars per million tokens read and written, from https://aistudio.google.com/docs/pricing on
# 25 December 2026. The Flash price is the one that starts on 1 January 2027; until then it's half that.
PRICES = {"gemini-3.8-flash": (1.50, 7.50), "gemini-3.5-flash-lite": (0.30, 2.50), "gemini-4-carbon": (4.00, 20.00)}


def used(ws: Workspace) -> tuple[int, int, Optional[float]]:
    """Tokens read, tokens written and the cost, from the log. The cost is None if a price isn't known."""
    lines = [e["detail"] for e in ws.entries() if "tokens_in" in e["detail"]]
    read, written = sum(d["tokens_in"] for d in lines), sum(d["tokens_out"] for d in lines)
    prices = [PRICES.get(str(d["model"]).rpartition(":")[2]) for d in lines]
    cost = None if None in prices else sum((d["tokens_in"] * p[0] + d["tokens_out"] * p[1]) / 1e6 for d, p in zip(lines, prices))
    return read, written, cost


async def score(runs: int, model: Any = None) -> dict[str, Any]:
    """Counts, so a stand-in model can test the scoring itself."""
    totals: dict[str, Any] = defaultdict(int)
    with tempfile.TemporaryDirectory(prefix="studio_ai_") as tmp:
        ready: dict[str, tuple[Workspace, list[Row]]] = {}
        for style, kind in enumerate(dict.fromkeys(k for k, _, _ in QUESTIONS)):
            ws, rows = prepare(Path(tmp), kind, style % 3)
            pipeline.begin_clean(ws, True)
            await asyncio.to_thread(pipeline.clean, ws, model)
            state = ws.load()
            totals["cleans"] += 1
            totals["cleans_by_ai"] += state.clean_by == "ai"
            print(f"clean {kind}: {'AI code passed every check' if state.clean_by == 'ai' else 'built-in code had to step in. ' + state.error}", flush=True)
            ready[kind] = (ws, rows)
        for kind, question, truth in QUESTIONS:
            ws, rows = ready[kind]
            outcomes = []
            for _ in range(runs):
                started = time.time()
                try:
                    _, turn = await agents.answer(ws, [("user", question)], model)
                except Exception as exc:  # one failed call shouldn't end the test
                    print(f"FAILED {kind}: {question}  -> {describe_ai_error(exc)}", flush=True)
                    totals["asked"] += 1
                    outcomes.append(False)
                    continue
                totals["seconds"] += time.time() - started
                totals["flagged"] += any(r.doubted for r in ws.load().reports)
                wrong = judge(turn, truth(rows) if truth else None)
                totals["asked"] += 1
                totals["right"] += not wrong
                totals["code_by_ai"] += any(r.by == "ai" for r in turn.made)
                outcomes.append(not wrong)
                print(f"{'ok   ' if not wrong else 'WRONG'} {kind}: {question}{'  -> ' + wrong if wrong else ''}", flush=True)
                for r in turn.made:
                    pipeline.remove_report(ws, r.id)
            totals["questions"] += 1
            totals["same_each_time"] += len(set(outcomes)) == 1
        each = [used(ws) for ws, _ in ready.values()]
        totals["tokens_in"], totals["tokens_out"] = sum(e[0] for e in each), sum(e[1] for e in each)
        totals["cost"] = None if any(e[2] is None for e in each) else sum(e[2] for e in each)
    return totals


def show(name: str, t: dict[str, Any]) -> None:
    cost = "" if t["cost"] is None else f", about ${t['cost']:.3f}"
    print(f"\n{name}")
    print(f"  Right answers {t['right']}/{t['asked']}. Same outcome every run {t['same_each_time']}/{t['questions']}. Jev flagged {t['flagged']}.")
    print(f"  Cleaning code passed on {t['cleans_by_ai']}/{t['cleans']} datasets. Otherwise built-in code was used.")
    print(f"  {t['seconds'] / max(1, t['asked']):.1f} seconds per question. {t['tokens_in']:,} tokens read, {t['tokens_out']:,} written{cost}.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--models", default="", help="provider:name, separated by commas. Leave out to test your settings as they are.")
    args = parser.parse_args()
    if not settings.has_llm_key:
        raise SystemExit("This eval needs an AI key in backend/.env.")
    results = []
    for name in args.models.split(",") if args.models else [None]:
        print(f"\n== {name or 'Your settings'}", flush=True)
        results.append((name or "Your settings", asyncio.run(score(args.runs, name))))
    for name, totals in results:
        show(name, totals)


if __name__ == "__main__":
    main()
