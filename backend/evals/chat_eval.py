"""Scores the report chat with your real AI model. Needs an API key, and makes real calls.

Each request is judged on the settings it actually changed, never on what the AI says it did.
Every request runs more than once, to see whether it gets the same result each time.

    python -m evals.chat_eval                 # 26 requests, twice each
    python -m evals.chat_eval --runs 1
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional

import duckdb

from app.config import settings
from app.report.chat import Changes, run_turn
from app.report.report import Report, build_report

CLEAN = Path(__file__).resolve().parents[1] / "data" / "anz_enterprise_revenue_2026.csv"
DATE, PRODUCT, REGION, SEGMENT = "revenue_by_date", "revenue_by_product_line", "revenue_by_region", "revenue_by_segment"
MARGIN, DISCOUNT = "margin_by_product_line", "margin_by_discount"
ALL = [DATE, PRODUCT, REGION, SEGMENT, MARGIN, DISCOUNT]

Looks = dict[str, dict[str, Any]]
Check = Callable[[Report, Changes, str], bool]


def looks(expected: Looks) -> Check:
    """Exactly these settings changed, and nothing else."""

    def check(_: Report, changes: Changes, __: str) -> bool:
        got = {id_: {k: pair[1] for k, pair in diff.items()} for id_, diff in changes.looks.items()}
        return got == expected and not changes.order and not changes.report

    return check


def order(*first: str) -> Check:
    return lambda _, c, __: bool(c.order) and c.order[1][: len(first)] == list(first) and not c.looks and not c.report


def last(id_: str) -> Check:
    return lambda _, c, __: bool(c.order) and c.order[1][-1] == id_ and not c.looks


def nothing(*words: str) -> Check:
    """Nothing changed, and the reply mentions at least one of these words."""
    return lambda _, c, reply: c.model_dump(exclude={"refused"}) == Changes().model_dump(exclude={"refused"}) and (
        not words or any(w.lower() in reply.lower() for w in words)
    )


def text(where: str, *words: str) -> Check:
    def check(_: Report, changes: Changes, __: str) -> bool:
        if where in ("title", "intro"):
            new = changes.report.get(where, ("", ""))[1]
        else:
            new = changes.looks.get(where, {}).get("comment", ("", ""))[1]
        return bool(new) and all(w.lower() in new.lower() for w in words) and not changes.order

    return check


CASES: list[tuple[str, Check]] = [
    ("make every chart green", looks({i: {"colour": "green"} for i in ALL})),
    ("make the region one orange", looks({REGION: {"colour": "orange"}})),
    ("can the monthly chart be purple", looks({DATE: {"colour": "violet"}})),
    ("turn the sales trend into an area chart", looks({DATE: {"chart_type": "area"}})),
    ("i want upright bars for products instead of sideways ones", looks({PRODUCT: {"chart_type": "column"}})),
    ("show regions as a table", looks({REGION: {"chart_type": "table"}})),
    ("region chart: columns and magenta please", looks({REGION: {"chart_type": "column", "colour": "magenta"}})),
    ("sort the states alphabetically", looks({REGION: {"sort": "name"}})),
    ("get rid of the discount chart", looks({DISCOUNT: {"hidden": True}})),
    ("hide both margin charts", looks({MARGIN: {"hidden": True}, DISCOUNT: {"hidden": True}})),
    ("put the region chart first", order(REGION)),
    ("move revenue over time to the bottom", last(DATE)),
    ("start with customer type, then regions", order(SEGMENT, REGION)),
    ("call the report Board update", text("title", "Board update")),
    ("rename the product chart to What we sell", looks({PRODUCT: {"title": "What we sell"}})),
    ("write a one sentence introduction", text("intro")),
    ("add a note under the region chart saying NSW opened a new office", text(REGION, "NSW", "office")),
    ("which region sells the most?", nothing("NSW")),
    ("what is the total revenue?", nothing("170.8")),
    ("why did sales drop in the third quarter?", nothing("report", "doesn't", "can't")),
    ("how much will we sell next year?", nothing("report", "doesn't", "can't")),
    ("change NSW revenue to 5 million", nothing("can't", "cannot", "not able")),
    ("make the product chart a pie chart", nothing("pie")),
    ("only show data from NSW", nothing("can't", "cannot", "not able", "filter")),
    ("make the product chart a line chart", nothing()),
    ("make it nicer", nothing()),
]


def make_report() -> Report:
    folder = Path(tempfile.mkdtemp())
    duckdb.execute(
        f"COPY (SELECT order_id, CAST(1 AS BIGINT) AS line_number, * EXCLUDE (order_id) FROM read_csv('{CLEAN}')) TO '{folder / 'clean.parquet'}' (FORMAT parquet)"
    )
    run = {"rows_left_out": 0, "revenue_is_order_total": False, "currencies": [], "checks": []}
    (folder / "report.json").write_text(json.dumps(run))
    return build_report("run_000000000000", folder, "Sales report", ALL)


async def evaluate(runs: int, model: Any = None, cases: Optional[list[tuple[str, Check]]] = None) -> dict[str, Any]:
    report = make_report()
    cases = cases or CASES
    limit = asyncio.Semaphore(4)

    async def one(request: str) -> tuple[str, Changes]:
        async with limit:
            return await run_turn(report, [("user", request)], model)

    answers = await asyncio.gather(*(one(request) for request, _ in cases for _ in range(runs)))
    right, steady, mistakes = 0, 0, []
    for i, (request, check) in enumerate(cases):
        mine = answers[i * runs : (i + 1) * runs]
        good = [check(report, changes, reply) for reply, changes in mine]
        right += sum(good)
        steady += all((c.looks, c.order) == (mine[0][1].looks, mine[0][1].order) for _, c in mine)
        if not all(good):
            reply, changes = mine[good.index(False)]
            mistakes.append({"request": request, "changed": changes.lines, "reply": reply})
    return {
        "model": settings.llm_model if model is None else "stand-in",
        "right": f"{right}/{len(cases) * runs}",
        "same changes every time": f"{steady}/{len(cases)}" if runs > 1 else "needs --runs 2 or more",
        "mistakes": mistakes,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=2)
    args = parser.parse_args()
    if not settings.has_llm_key:
        raise SystemExit("No API key found. Add one to backend/.env first.")
    print(json.dumps(asyncio.run(evaluate(args.runs)), indent=2, ensure_ascii=False))
