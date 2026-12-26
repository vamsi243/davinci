"""Cleaning rules: what they are, how they read in plain English, and which ones to propose.

The rules decide every value in the clean table, in this order for each value: outer spaces are
removed, missing words become blank, spellings are merged, the value is read as its type, values
outside the valid range become blank, and blanks are filled. Then exact duplicate rows are left out
(the first stays), and rows with a blank in a chosen column are left out.
A "custom" rule adds a column that only AI-written code can fill, so it can't be double-checked.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field

from app.studio.describe import MISSING, Column, Description, words

RuleKind = Literal["missing", "number", "date", "yes_no", "merge", "range", "fill", "need", "duplicates", "custom"]
TYPES = ("number", "date", "yes_no")
YES = ["yes", "y", "true", "t", "1"]
NO = ["no", "n", "false", "f", "0"]


class RuleError(ValueError):
    """Something the user or the AI can put right."""


class ColumnChoice(BaseModel):
    key: str
    header: str
    name: str  # what the user wants to call it
    keep: bool = True


class Rule(BaseModel):
    id: str = ""
    kind: RuleKind
    column: Optional[str] = None  # column key, such as c3
    enabled: bool = True
    source: Literal["python", "ai", "you"] = "python"
    reason: str = ""
    words: list[str] = Field(default_factory=list)
    decimal: Literal[".", ","] = "."
    whole: bool = False
    formats: list[str] = Field(default_factory=list)
    ask_order: bool = False  # the dates read both ways, so the user has to say which
    ask_decimal: bool = False  # 1.234 reads both ways, so the user has to say which
    answer: Optional[Literal["day", "month", "point", "comma"]] = None
    yes: list[str] = Field(default_factory=list)
    no: list[str] = Field(default_factory=list)
    merge: dict[str, str] = Field(default_factory=dict)
    low: Optional[float] = None
    high: Optional[float] = None
    value: Optional[Union[float, str]] = None
    name: str = ""
    instruction: str = ""


def date_example(fmt: str) -> str:
    from datetime import datetime

    return datetime(2026, 1, 31, 14, 5).strftime(fmt)


def text(rule: Rule, names: dict[str, str]) -> str:
    """The rule in plain English. Always written here, so it says exactly what will happen."""
    col = f'"{names.get(rule.column or "", rule.column)}"'
    if rule.kind == "missing":
        return "Treat these as blank everywhere: " + ", ".join(rule.words) + ". Remove spaces around every value."
    if rule.kind == "number":
        style = " where 1.234 means 1234" if decimal_mark(rule) == "," else ""
        return f"Read {col} as a {'whole ' if is_whole(rule) else ''}number{style}. Anything unreadable becomes blank."
    if rule.kind == "date":
        shown = " or ".join(date_example(f) for f in rule.formats[:3])
        return f"Read {col} as a date written like {shown}. Anything unreadable becomes blank."
    if rule.kind == "yes_no":
        return f"Read {col} as yes or no. Anything else becomes blank."
    if rule.kind == "merge":
        groups = defaultdict(list)
        for old, new in rule.merge.items():
            groups[new].append(f'"{old}"')
        shown = "; ".join(f'{", ".join(v[:6])}{" and others" if len(v) > 6 else ""} {"becomes" if len(v) == 1 else "become"} "{k}"' for k, v in list(groups.items())[:6])
        return f"In {col}, use one spelling: {shown}{'; and more' if len(groups) > 6 else ''}."
    if rule.kind == "range":
        low, high = (None if v is None else f"{v:g}" for v in (rule.low, rule.high))
        limits = f"below {low} or above {high}" if low and high else f"below {low}" if low else f"above {high}"
        return f"In {col}, blank out values {limits}."
    if rule.kind == "fill":
        return f'In {col}, replace blanks with "{rule.value}".'
    if rule.kind == "need":
        return f"Leave out rows where {col} is blank or unreadable."
    if rule.kind == "duplicates":
        return "Leave out rows that are exact copies of an earlier row."
    return f'Add a new column "{rule.name}": {rule.instruction}'


def decimal_mark(rule: Rule) -> str:
    return {"point": ".", "comma": ","}.get(rule.answer or "", rule.decimal) if rule.ask_decimal else rule.decimal


def is_whole(rule: Rule) -> bool:
    return rule.whole and not rule.ask_decimal


def date_formats(rule: Rule) -> list[str]:
    from app.studio.values import swapped

    first = rule.formats[0]
    if rule.ask_order and rule.answer and first.startswith("%d") != (rule.answer == "day"):
        return [swapped(f) or f for f in rule.formats]
    return rule.formats


def same_spelling(value: str) -> str:
    """Values that differ only in case, spacing or full stops in initials."""
    key = " ".join(re.sub(r"[_\s]+", " ", value).split()).casefold()
    return key.replace(".", "") if re.fullmatch(r"(?:[^\W\d]\.?){2,6}", key) else key


def merges(col: Column) -> dict[str, str]:
    groups: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for value, count in col.common:
        groups[same_spelling(value)].append((count, value))
    out = {}
    for group in groups.values():
        best = max(group, key=lambda g: (g[0], g[1]))[1]
        out.update({v: best for _, v in group if v != best})
    return out


def type_rule(col: Column) -> Optional[Rule]:
    if col.kind == "number":
        reason = "Values like 1.234 can mean 1234 or a little over 1, so please choose." if col.unsure_decimal else ""
        reason = reason or (f"{col.unreadable:,} values will become blank." if col.unreadable else "")
        return Rule(kind="number", column=col.key, decimal=col.decimal, whole=col.whole, ask_decimal=col.unsure_decimal, reason=reason)
    if col.kind == "date":
        reason = "Every date in this column can be read both ways, so please choose." if col.ambiguous else ""
        reason = reason or (f"{col.unreadable:,} values will become blank." if col.unreadable else "")
        return Rule(kind="date", column=col.key, formats=col.formats, ask_order=col.ambiguous, reason=reason)
    if col.kind == "yes_no":
        return Rule(kind="yes_no", column=col.key, yes=YES, no=NO)
    return None


def propose(description: Description, limits: Optional[dict[str, tuple[Optional[float], Optional[float]]]] = None) -> list[Rule]:
    """The rules the data itself supports. `limits` are valid ranges from the template, by column key."""
    rules = [Rule(kind="missing", words=list(MISSING))]
    for col in description.columns:
        typed = type_rule(col)
        if typed:
            rules.append(typed)
        if col.kind == "category":
            merge = merges(col)
            if merge:
                rules.append(Rule(kind="merge", column=col.key, merge=merge, reason="These differ only in capitals, spaces or full stops."))
        low, high = (limits or {}).get(col.key, (None, None))
        if col.kind == "number" and (low is not None and float(col.low or 0) < low or high is not None and float(col.high or 0) > high):
            rules.append(Rule(kind="range", column=col.key, low=low, high=high, enabled=False, reason="Some values are outside what this kind of data normally holds."))
    if description.duplicates:
        has_id = any((c.code or c.kind in ("text", "category")) and c.distinct > description.row_count * 0.5 for c in description.columns)
        why = f"{description.duplicates:,} rows are exact copies."
        if not has_id:
            why += " This is off because nothing identifies each row, so the copies may be real."
        rules.append(Rule(kind="duplicates", enabled=has_id, reason=why))
    return numbered(rules)


def numbered(rules: list[Rule]) -> list[Rule]:
    return [r.model_copy(update={"id": f"r{i}"}) for i, r in enumerate(rules, 1)]


def active(rules: list[Rule], columns: list[ColumnChoice]) -> list[Rule]:
    kept = {c.key for c in columns if c.keep}
    return [r for r in rules if r.enabled and (r.column is None or r.column in kept)]


def check_columns(columns: list[ColumnChoice], description: Description) -> None:
    if [c.key for c in columns] != [c.key for c in description.columns]:
        raise RuleError("The column list doesn't match this file.")
    names = [c.name.strip() for c in columns if c.keep]
    if not names:
        raise RuleError("Keep at least one column.")
    lower = [n.lower() for n in names]
    for n in names:
        if not n or len(n) > 100 or any(ord(ch) < 32 for ch in n):
            raise RuleError("Every column needs a name of 1 to 100 characters.")
        if lower.count(n.lower()) > 1:
            raise RuleError(f'Two columns are called "{n}". Each name can be used once.')
        if n.lower() == "_row":
            raise RuleError('"_row" is used for the source row number. Choose another name.')


def check_rule(rule: Rule, description: Description, columns: list[ColumnChoice]) -> None:
    """Refuse a rule that can't work, whoever wrote it."""
    known = {c.key: c for c in description.columns}
    if rule.kind in ("missing", "duplicates", "custom"):
        if rule.kind == "custom":
            taken = {c.name.lower() for c in columns if c.keep} | {"_row"}
            if not rule.name.strip() or len(rule.name) > 100 or rule.name.lower() in taken:
                raise RuleError(f'A new column needs a name that isn\'t taken: "{rule.name}".')
            if not rule.instruction.strip() or len(rule.instruction) > 1000:
                raise RuleError("Describe the new column in 1 to 1000 characters.")
        return
    if rule.column not in known:
        raise RuleError(f"There is no column {rule.column!r}.")
    if rule.kind == "date":
        from app.studio.values import DATE_FORMATS

        if not rule.formats or any(f not in DATE_FORMATS for f in rule.formats):
            raise RuleError("That date format isn't supported.")
    if rule.kind == "merge" and (not rule.merge or any(not v.strip() for v in rule.merge.values())):
        raise RuleError("Merging needs at least one spelling and what it becomes.")
    if rule.kind == "merge" and set(rule.merge) & set(rule.merge.values()):
        raise RuleError("A spelling can't be both replaced and kept.")
    if rule.kind == "range" and (rule.low is None and rule.high is None or rule.low is not None and rule.high is not None and rule.low > rule.high):
        raise RuleError("A range needs a lowest or highest value, in the right order.")
    if rule.kind == "fill" and (rule.value is None or rule.value == ""):
        raise RuleError("Choose what to fill the blanks with.")


def check_rules(rules: list[Rule], description: Description, columns: list[ColumnChoice]) -> None:
    """Everything that must hold before cleaning starts."""
    names = {c.key: c.name for c in columns}
    on = active(rules, columns)
    types = {}
    seen = set()
    for rule in on:
        check_rule(rule, description, columns)
        slot = ("type", rule.column) if rule.kind in TYPES else (rule.kind, rule.column, rule.name.lower())
        if slot in seen:
            raise RuleError(f"There are two rules doing the same job for \"{names.get(rule.column or '', rule.name)}\". Turn one off.")
        seen.add(slot)
        if rule.kind in TYPES:
            types[rule.column] = rule.kind
        if rule.kind == "number" and rule.ask_decimal and rule.answer not in ("point", "comma"):
            raise RuleError(f'Say what a point means in "{names[rule.column]}": a decimal point or a thousands mark.')
        if rule.kind == "date" and rule.ask_order and rule.answer not in ("day", "month"):
            raise RuleError(f'Say whether the dates in "{names[rule.column]}" are day first or month first.')
    for rule in on:
        kind = types.get(rule.column)
        if rule.kind == "range" and kind != "number":
            raise RuleError(f'A range only works on a number column. "{names[rule.column]}" isn\'t one.')
        if rule.kind == "merge" and kind:
            raise RuleError(f'Spellings can only be merged in a text column. "{names[rule.column]}" isn\'t one.')
        if rule.kind == "fill":
            if kind in ("date", "yes_no") or (kind == "number") != isinstance(rule.value, float):
                raise RuleError(f'"{rule.value}" can\'t fill the blanks in "{names[rule.column]}".')


def final_types(rules: list[Rule], columns: list[ColumnChoice]) -> dict[str, str]:
    """Column key -> the SQL type its clean column must have."""
    from app.studio.values import has_time

    out = {c.key: "VARCHAR" for c in columns if c.keep}
    for r in active(rules, columns):
        if r.kind == "number":
            out[r.column] = "BIGINT" if is_whole(r) else "DOUBLE"
        elif r.kind == "date":
            out[r.column] = "TIMESTAMP" if any(has_time(f) for f in r.formats) else "DATE"
        elif r.kind == "yes_no":
            out[r.column] = "BOOLEAN"
    return out
