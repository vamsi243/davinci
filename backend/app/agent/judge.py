"""Jev, TypeSafe's decision model: yes/no questions answered with a probability.

It can't write code or chat. It judges what the figure check can't see: whether a report answers the
question that was asked, and whether two spellings mean the same thing. It never sees rows or figures.
https://docs.typesafe.ai/primitives/noul
"""

from __future__ import annotations

from typing import Any, Optional

from app.config import settings

URL = "https://api.typesafe.ai/v1/systemone"
DOUBT = 0.3  # TypeSafe's suggested line for a clear no. evals/judge_eval.py measures it
SAME = 0.5
TIMEOUT = 15

ANSWERS = "The report shows what the person asked for, or one part of it: the same measure, split the same way, with the same filters."
MEANS_SAME = "In this column, both spellings mean the same thing, so replacing one with the other loses nothing."


def available() -> bool:
    return bool(settings.jev_api_key)


async def ask(state: Any, questions: dict[str, str], client: Any = None) -> dict[str, float]:
    """The probability of yes for each question. Raises if Jev can't be reached or answers oddly."""
    import httpx

    body = {"model": settings.jev_model, "state": state, "questions": {k: {"type": "noul", "instructions": q} for k, q in questions.items()}}
    async with client or httpx.AsyncClient(timeout=TIMEOUT) as http:
        reply = await http.post(URL, json=body, headers={"Authorization": f"Bearer {settings.jev_api_key}"})
    if reply.status_code != 200:
        error = RuntimeError("Jev refused the request")
        error.status_code = reply.status_code  # type: ignore[attr-defined]
        raise error
    found = {k: float(reply.json()["answers"][k]["noul"]) for k in questions}
    if not all(0 <= v <= 1 for v in found.values()):
        raise ValueError("Jev gave a probability outside 0 to 1")
    return found


async def answers_question(asked: str, title: str, shows: str, before: Optional[list[str]] = None) -> float:
    state = {"earlier_messages": before or [], "person_asked": asked, "report_title": title, "report_shows": shows}
    return (await ask(state, {"q": ANSWERS}))["q"]


async def same_meaning(column: str, pairs: list[tuple[str, str]]) -> list[float]:
    """For each (spelling, replacement), how likely it is that they mean the same."""
    found = await ask({"column": column}, {f"p{i}": f'{MEANS_SAME} First: "{a}". Second: "{b}".' for i, (a, b) in enumerate(pairs)})
    return [found[f"p{i}"] for i in range(len(pairs))]
