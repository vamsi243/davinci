"""Measures how well Jev spots a report that answers a different question. Needs a Jev key, and makes real calls.

Each question comes with the right report and wrong ones made from it: another measure, another split, or a
lost filter. Every figure in the wrong ones would be correct, so only a judge of meaning can catch them.

    python -m evals.judge_eval
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Optional

from app.agent import judge
from app.studio.reports import Query, reading, title

Wrong = tuple[str, str, dict[str, Any]]
AMOUNT, QTY = {"op": "sum", "column": "Sales Amount"}, {"op": "sum", "column": "Quantity"}
STATE, PRODUCT, MONTH = {"column": "State"}, {"column": "Product"}, {"column": "Sale Date", "bucket": "month"}


def only(column: str, value: str) -> dict[str, Any]:
    return {"column": column, "op": "is", "values": [value]}


# Question, the right request, and the same request made wrong.
CASES: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = [
    ("Show me total sales by state", {"measure": AMOUNT, "by": [STATE]}, [{"measure": QTY}, {"by": [PRODUCT]}, {"measure": {"op": "count"}}]),
    ("How have sales moved month to month?", {"measure": AMOUNT, "by": [MONTH]}, [{"by": [STATE]}, {"measure": QTY}]),
    ("avg qty per product pls", {"measure": {"op": "average", "column": "Quantity"}, "by": [PRODUCT]}, [{"measure": QTY}, {"by": [STATE]}]),
    ("Revenue by product in Victoria only", {"measure": AMOUNT, "by": [PRODUCT], "filters": [only("State", "VIC")]}, [{"filters": []}, {"filters": [only("State", "NSW")]}]),
    ("How many orders did each state place?", {"measure": {"op": "count"}, "by": [STATE]}, [{"measure": AMOUNT}, {"by": [PRODUCT]}]),
    ("Which product sells the most units?", {"measure": QTY, "by": [PRODUCT]}, [{"measure": AMOUNT}, {"by": [STATE]}]),
    ("What did we make in total?", {"measure": AMOUNT, "by": []}, [{"measure": QTY}, {"filters": [only("State", "NSW")]}]),
    ("Median order value by state", {"measure": {"op": "median", "column": "Sales Amount"}, "by": [STATE]}, [{"measure": AMOUNT}, {"by": [MONTH]}]),
]  # fmt: skip
# Column, two spellings, and whether they mean the same.
MERGES = [
    ("State", "New South Wales", "NSW", True), ("State", "Vic.", "VIC", True), ("Status", "Canceled", "Cancelled", True), ("Country", "U.S.A.", "United States", True),
    ("Payment", "Credit Crd", "Credit Card", True), ("Channel", "E-mail", "Email", True), ("Region", "North East", "North", False), ("State", "WA", "SA", False),
    ("Status", "Unpaid", "Paid", False), ("Plan", "Pro Plus", "Pro", False), ("Country", "Niger", "Nigeria", False), ("Size", "XL", "L", False),
]  # fmt: skip


async def score(ask: Optional[Callable[..., Any]] = None) -> dict[str, list[float]]:
    """How sure Jev was, for right and wrong pairs. A stand-in for `ask` tests the scoring."""
    judged = ask or judge.answers_question
    found: dict[str, list[float]] = {"right": [], "wrong": []}
    for asked, right, changes in CASES:
        for kind, raw in [("right", right), *(("wrong", {**right, **c}) for c in changes)]:
            query = Query.model_validate(raw)
            found[kind].append(await judged(asked, title(query), reading(query)))
            if ask is None and (found[kind][-1] < judge.DOUBT) != (kind == "wrong"):
                print(f"{'missed' if kind == 'wrong' else 'false alarm'}: {asked} -> {reading(query)} ({found[kind][-1]:.2f})")
    return found


async def main() -> None:
    if not judge.available():
        raise SystemExit("This eval needs a Jev key (TYPESAFE_API_KEY) in backend/.env.")
    found = await score()
    print("\nReports: a line below which a report is flagged")
    for line in sorted({0.1, judge.DOUBT, 0.5, 0.7}):
        caught, alarms = sum(p < line for p in found["wrong"]), sum(p < line for p in found["right"])
        print(f"  {line}{' (in use)' if line == judge.DOUBT else ''}: caught {caught}/{len(found['wrong'])} wrong, false alarms {alarms}/{len(found['right'])}")
    right = 0
    for column, a, b, same in MERGES:
        sure = (await judge.same_meaning(column, [(a, b)]))[0]
        right += (sure >= judge.SAME) == same
        if (sure >= judge.SAME) != same:
            print(f"merge judged wrongly: {a} and {b} ({sure:.2f})")
    print(f"Merged spellings: right on {right}/{len(MERGES)}")


if __name__ == "__main__":
    asyncio.run(main())
