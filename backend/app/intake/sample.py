"""Seeded sample that deliberately includes rare and broken rows, with private values masked.

This is the only row-level data meant to be shown to an AI model.
"""

from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel

from app.intake.profile import Column, Profile
from app.intake.source import Source
from app.intake.transform_template import date_sql, number_sql

PRIVATE_HEADER = re.compile(
    r"e-?mail|phone|mobile|address|passport|licen[cs]e|\bssn\b|\btfn\b|birth|\bdob\b|card.?n"
    r"|(customer|client|contact|first|last|full|sur|employee|staff|rep|person).?name"
    r"|(customer|client|employee|account).?(id|no|num)"
    r"|sales.?rep|^name$|notes?$|comments?$",
    re.I,
)
PER_REASON = 3  # rows taken per column for each kind of problem


class SampleRow(BaseModel):
    row_number: int  # 1-based, not counting the header
    reasons: list[str]
    values: dict[str, Optional[str]]


class Sample(BaseModel):
    seed: int
    masked_columns: list[str]
    rows: list[SampleRow]


def is_private(col: Column) -> bool:
    """Private by header, by containing emails, or as mostly-unique text (IDs, names, free text)."""
    if PRIVATE_HEADER.search(re.sub(r"[_\s]+", " ", col.header)):
        return True
    if col.kind == "number" and col.integer_share == 1 and col.distinct > 50 and col.distinct_ratio > 0.9:
        return True  # numeric IDs
    return col.email_share > 0 or (col.kind == "text" and col.distinct > 50 and col.distinct_ratio > 0.2)


def mask(value: Optional[str]) -> Optional[str]:
    """Keep the shape, hide the content: ORD-1042 -> AAA-9999."""
    if value is None:
        return None
    return "".join("9" if ch.isdigit() else "A" if ch.isalpha() else ch for ch in value)


def smart_sample(src: Source, prof: Profile, size: int = 200, seed: int = 42) -> Sample:
    """Random rows make up at least half of `size`; targeted rows fill up to the other half."""
    picks: list[tuple[int, str]] = []

    def pick(where: str, reason: str, order: str = "", limit: int = PER_REASON) -> None:
        order = order or f"hash(rowid, {int(seed)}), rowid"
        rows = src.con.execute(f"SELECT rowid FROM src WHERE {where} ORDER BY {order} LIMIT {limit}").fetchall()
        picks.extend((r[0], reason) for r in rows)

    # Most important reasons first, because the targeted half can fill up on wide files.
    for col in prof.columns:
        c = f"c{col.index}"
        if col.unparsed:
            parsed = date_sql(c, col.date_format) if col.date_format else number_sql(c)
            pick(f"{c} IS NOT NULL AND ({parsed}) IS NULL", f"unreadable {col.kind} in {col.header}")
    for col in prof.columns:
        if col.missing and col.filled:
            pick(f"c{col.index} IS NULL", f"missing {col.header}", limit=1)
    for col in prof.columns:
        c = f"c{col.index}"
        if col.kind == "number":
            pick(f"{number_sql(c)} IS NOT NULL", f"lowest {col.header}", f"{number_sql(c)}, rowid", 1)
            pick(f"{number_sql(c)} IS NOT NULL", f"highest {col.header}", f"{number_sql(c)} DESC, rowid", 1)
    for col in prof.columns:
        if col.kind == "text" and col.distinct <= 50:
            c = f"c{col.index}"
            rows = src.con.execute(
                f"SELECT min(rowid) FROM src WHERE {c} IS NOT NULL GROUP BY {c} ORDER BY count(*), {c}"
            ).fetchall()
            picks.extend((r[0], f"covers each {col.header}") for r in rows)

    chosen: dict[int, list[str]] = {}
    for rowid, reason in picks:
        if rowid in chosen or len(chosen) < size // 2:
            chosen.setdefault(rowid, []).append(reason)
    for (rowid,) in src.con.execute(
        f"SELECT rowid FROM src ORDER BY hash(rowid, {int(seed)}), rowid LIMIT {int(size)}"
    ).fetchall():
        if len(chosen) >= size:
            break
        chosen.setdefault(rowid, []).append("random")

    private = {c.index for c in prof.columns if is_private(c)}
    rows = []
    ids = ", ".join(str(int(r)) for r in chosen)
    if ids:
        for rowid, *values in src.con.execute(
            f"SELECT rowid, * FROM src WHERE rowid IN ({ids}) ORDER BY rowid"
        ).fetchall():
            shown = {h: mask(v) if i in private else v for i, (h, v) in enumerate(zip(src.headers, values))}
            rows.append(SampleRow(row_number=rowid + 1, reasons=chosen[rowid], values=shown))
    return Sample(seed=seed, masked_columns=[src.headers[i] for i in sorted(private)], rows=rows)
