"""Suggests which uploaded column belongs to each target field, with a confidence.

Rules only (see ai_mapping.py for the AI step), so the same file always gives the same answer. Every suggestion
combines two kinds of evidence, the header's wording and the values in the full column.
"""

from __future__ import annotations

import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Literal, Optional

import numpy as np
from pydantic import BaseModel, Field
from scipy.optimize import linear_sum_assignment

from app.intake.profile import SWAPPED, Column, Profile
from app.intake.source import Source
from app.intake.target import TargetDataset, TargetField
from app.intake.transform_template import number_sql

HIGH, LOW = 0.85, 0.5  # at least HIGH: pre-selected. LOW to HIGH: ask. Below LOW: left unmapped.

EXPAND = {
    "dt": "date", "amt": "amount", "qty": "quantity", "no": "number", "num": "number", "nbr": "number",
    "cust": "customer", "ord": "order", "prod": "product", "pct": "percent", "perc": "percent",
    "disc": "discount", "rev": "revenue", "seg": "segment", "cat": "category", "inv": "invoice",
    "txn": "transaction", "trans": "transaction", "val": "value", "ttl": "total", "mgn": "margin",
    "reg": "region", "ln": "line",
}  # fmt: skip
NOISE = {"the", "of", "in", "a", "aud", "nzd", "usd", "gbp", "eur"}
# Words found in many headers say little about which one this is.
GENERIC = {"date", "total", "number", "amount", "value", "id", "name", "customer", "order", "percent", "type", "code"}


class Suggestion(BaseModel):
    field: str
    label: str
    description: str = ""
    required: bool
    column: Optional[str] = None
    confidence: float = 0.0
    status: Literal["high", "confirm", "unmapped"] = "unmapped"
    source: Literal["rules", "ai"] = "rules"
    reason: str = ""
    examples: list[str] = Field(default_factory=list)


class Option(BaseModel):
    id: str
    label: str


class Question(BaseModel):
    id: str
    column: str
    text: str
    options: list[Option]

    @property
    def key(self) -> str:
        return f"{self.id}|{self.column}"


class MappingResult(BaseModel):
    target: str
    suggestions: list[Suggestion]
    unused_columns: list[str]
    missing_required: list[str]
    questions: list[Question]


def tokens(text: str) -> tuple[str, ...]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text).replace("%", " percent ").replace("#", " number ")
    words = (EXPAND.get(w, w) for w in re.findall(r"[a-z]+|[0-9]+", text.lower()))
    return tuple(dict.fromkeys(w for w in words if w not in NOISE))


def _similar(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    """1.0 for the same words, otherwise a score below 0.9."""
    if not a or not b:
        return 0.0
    if set(a) == set(b):
        return 1.0

    def weight(words: set[str]) -> float:
        return sum(0.4 if w in GENERIC else 1.0 for w in words)

    shared = 2 * weight(set(a) & set(b)) / (weight(set(a)) + weight(set(b)))
    typo = SequenceMatcher(None, "".join(a), "".join(b)).ratio()
    return max(0.9 * shared, 0.9 * typo if typo >= 0.8 else 0.0)


def name_score(header: str, field: TargetField) -> float:
    head = tokens(header)
    names = [field.name, field.label, *field.aliases]
    if any(set(tokens(n)) and set(tokens(n)) <= set(head) for n in field.never_match):
        return -1.0
    return max(_similar(head, tokens(n)) for n in names)


def known_share(col: Column, field: TargetField) -> float:
    """Share of the column's rows holding one of the field's known values."""
    known = {v.lower() for k, alts in field.known_values.items() for v in (k, *alts)}
    total = sum(n for _, n in col.top_values)
    return sum(n for v, n in col.top_values if v.lower() in known) / total if total else 0.0


def value_score(col: Column, field: TargetField) -> float:
    """How well the values fit. 0 means they cannot belong to this field."""
    if col.kind == "empty":
        return 0.3  # nothing to go on, so the name has to decide
    if field.type == "date":
        return col.date_share if col.kind == "date" else 0.0
    if field.type in ("decimal", "integer"):
        if col.kind != "number":
            return 0.0
        if field.type == "integer" and col.integer_share < 0.9:
            return 0.0
        if field.unit == "percent" and (col.max or 0) > 100:
            return 0.0
        return 0.7
    if col.kind == "date" or col.email_share > 0.5:
        return 0.0
    if field.type == "category":
        if col.kind == "number" or (col.distinct > 50 and col.distinct_ratio > 0.5):
            return 0.0
        return max(0.6, known_share(col, field))
    # Identifiers: contain digits and mostly differ from row to row.
    if col.digit_share < 0.8 or (col.kind == "number" and col.integer_share < 1):
        return 0.0
    return 0.8 if col.distinct_ratio > 0.1 else 0.3


def score(col: Column, field: TargetField) -> tuple[float, str]:
    name, value = name_score(col.header, field), value_score(col, field)
    if name < 0:
        return 0.0, ""
    if value == 0:
        return 0.0, ""
    if field.unit == "percent" and name < 1 and not {"percent", "rate"} & set(tokens(col.header)):
        return 0.0, ""  # "Profit" is money, "Profit %" is a percentage
    if name == 1.0:
        own_name = 0.01 if set(tokens(col.header)) == set(tokens(field.name)) else 0.0  # beats an alias
        return round(0.89 + 0.1 * value + own_name, 3), "The column name matches"
    known = known_share(col, field) if field.known_values else 0.0
    if known >= 0.6:
        return round(0.75 + 0.2 * known, 3), f"{known:.0%} of its values are known {field.label.lower()} values"
    return round(0.75 * name + 0.2 * value, 3), "The column name is similar and the values fit"


def suggest_mapping(src: Source, prof: Profile, target: TargetDataset) -> MappingResult:
    scored = [[score(col, f) for col in prof.columns] for f in target.fields]
    matrix = np.array([[s for s, _ in row] for row in scored]).reshape(len(target.fields), len(prof.columns))
    # Best overall one-to-one assignment, ignoring pairs too weak to suggest.
    rows, cols = linear_sum_assignment(np.where(matrix >= LOW, matrix, 0.0), maximize=True)
    assigned = {r: c for r, c in zip(rows, cols) if matrix[r, c] >= LOW}

    # With exactly one date column in the file, it is worth asking about whatever it is called.
    date_cols = [c.index for c in prof.columns if c.kind == "date"]
    for r, field in enumerate(target.fields):
        if field.type == "date" and r not in assigned and len(date_cols) == 1:
            c = date_cols[0]
            if c not in assigned.values() and name_score(prof.columns[c].header, field) >= 0:
                assigned[r] = c
                scored[r][c] = (LOW, "It is the only date column in the file")

    suggestions = []
    for r, field in enumerate(target.fields):
        item = Suggestion(field=field.name, label=field.label, description=field.description, required=field.required)
        if r in assigned:
            c = assigned[r]
            confidence, reason = scored[r][c]
            # A close rival means the choice is less certain than its score suggests.
            rival = max((matrix[r, k] for k in range(len(prof.columns)) if k != c), default=0.0)
            if confidence >= HIGH and confidence - rival < 0.03:
                confidence, reason = HIGH - 0.01, "Another column fits almost equally well"
            col = prof.columns[c]
            item.column, item.confidence, item.reason = col.header, confidence, reason
            item.status = "high" if confidence >= HIGH else "confirm"
            item.examples = [v for v, _ in col.top_values[:3]]
        suggestions.append(item)

    used = {s.column for s in suggestions}
    return MappingResult(
        target=f"{target.name}_v{target.version}",
        suggestions=suggestions,
        unused_columns=[c.header for c in prof.columns if c.header not in used],
        missing_required=[s.label for s in suggestions if s.required and not s.column],
        questions=find_questions(src, prof, target, {s.field: s.column for s in suggestions if s.column}),
    )


def _parses(value: str, fmt: str) -> bool:
    try:
        datetime.strptime(value, fmt)
        datetime.strptime(value, SWAPPED[fmt])
        return True
    except ValueError:
        return False


def find_questions(src: Source, prof: Profile, target: TargetDataset, chosen: dict[str, str]) -> list[Question]:
    """Problems that would silently give wrong numbers, phrased for a non-technical user."""
    cols = {c.header: c for c in prof.columns}
    by_name = {field: cols[header] for field, header in chosen.items()}

    def ask(kind: str, col: Column, text: str, **options: str) -> None:
        choices = [Option(id=k, label=v) for k, v in options.items()]
        out.append(Question(id=kind, column=col.header, text=text, options=choices))

    out: list[Question] = []
    for field in target.fields:
        col = by_name.get(field.name)
        if col is None:
            continue
        if col.ambiguous_dates:
            # Show a date that actually reads differently each way (09/09 does not).
            both = [
                (v, datetime.strptime(v, col.date_format), datetime.strptime(v, SWAPPED[col.date_format]))
                for v, _ in col.top_values
                if _parses(v, col.date_format)
            ]
            example, day_first, month_first = next((b for b in both if b[1] != b[2]), (None, None, None))
            if example:
                text = f'Which date is "{example}" in "{col.header}"?'
                ask("ambiguous_dates", col, text, day_first=f"{day_first.day} {day_first:%B %Y}", month_first=f"{month_first.day} {month_first:%B %Y}")
        if field.on_missing == "ask" and col.missing and col.filled:
            text = f'{col.missing:,} rows have no value in "{col.header}". What should happen to them?'
            ask("missing_values", col, text, keep="Keep them, but leave them out of charts over time", reject="Move them to a separate file")
        if field.unit == "percent" and col.kind == "number" and col.fraction_share == 1 and col.max:
            text = f'What does {col.max:g} in "{col.header}" mean?'
            ask("percent_scale", col, text, fraction=f"{col.max * 100:g}%", percent=f"{col.max:g}%")
    order, revenue = by_name.get("order_id"), by_name.get("revenue")
    if order and revenue:
        value = number_sql(f"c{revenue.index}")
        share = src.con.execute(
            f"""SELECT avg(CASE WHEN lo = hi THEN 1.0 ELSE 0.0 END) FROM (
                  SELECT min({value}) lo, max({value}) hi FROM src
                  WHERE c{order.index} IS NOT NULL GROUP BY c{order.index} HAVING count(*) > 1)"""
        ).fetchone()[0]
        if share is not None and share >= 0.9:
            text = f'"{revenue.header}" is the same on every row of an order. Is it the total for the whole order?'
            ask("repeated_order_total", revenue, text, order_total="Yes, the whole order", line_total="No, each product")
    return out
