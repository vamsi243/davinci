"""Templates: what a kind of data usually holds, and how the AI should treat it.

A template only suggests. Columns that don't fit it are kept, and any file works with "Other".
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.studio.describe import Column, Description, nice_name, words
from app.studio.reading import unique_names
from app.studio.rules import ColumnChoice

FOLDER = Path(__file__).with_name("templates")
OTHER = "other"


class TemplateField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: Literal["number", "date", "yes_no", "category", "text"]
    aliases: list[str] = Field(default_factory=list)
    total: Optional[Literal["sum", "average"]] = None
    low: Optional[float] = None
    high: Optional[float] = None


class TemplateReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: str
    column: Optional[str] = None
    per: Optional[str] = None
    by: Optional[str] = None
    bucket: Optional[str] = None


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    order: int
    label: str
    description: str
    instructions: str
    fields: list[TemplateField]
    reports: list[TemplateReport]


@lru_cache(maxsize=1)
def templates() -> dict[str, Template]:
    found = [Template(id=p.stem, **yaml.safe_load(p.read_text(encoding="utf-8"))) for p in FOLDER.glob("*.yaml")]
    return {t.id: t for t in sorted(found, key=lambda t: t.order)}


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9%]+", " ", words(text).lower().replace("%", " pct ")).strip().replace("percent", "pct")


def _fits(col: Column, field: TemplateField) -> bool:
    if col.kind == "empty":
        return False
    if field.kind in ("number", "date", "yes_no"):
        return col.kind == field.kind
    return col.kind in ("category", "text") or col.code


def match(template: Template, columns: list[Column]) -> dict[str, TemplateField]:
    """Column key -> field. Exact names win over aliases, and values must fit the field's kind."""
    out: dict[str, TemplateField] = {}
    used: set[str] = set()
    for rank in range(max((len(f.aliases) for f in template.fields), default=0) + 1):
        for field in template.fields:
            names = [field.name, *field.aliases]
            if field.name in used or rank >= len(names):
                continue
            for col in columns:
                if col.key not in out and _key(col.header) == _key(names[rank]) and _fits(col, field):
                    out[col.key] = field
                    used.add(field.name)
                    break
    return out


def best_template(columns: list[Column]) -> str:
    """The template that explains the most columns, or "other" if none explains enough."""
    scores = {t.id: len(match(t, columns)) for t in templates().values() if t.fields}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] >= 3 and scores[best] >= 0.3 * min(len(columns), 10) else OTHER


def suggest_columns(template: Template, description: Description) -> list[ColumnChoice]:
    matched = match(template, description.columns)
    taken = {f.name.lower() for f in matched.values()}
    wanted = []
    for col in description.columns:
        name = matched[col.key].name if col.key in matched else nice_name(col.header)
        if col.key not in matched and name.lower() in taken:
            name = f"{name} (original)"
        wanted.append(name)
    names = unique_names(wanted)
    return [ColumnChoice(key=c.key, header=c.header, name=n) for c, n in zip(description.columns, names)]


def limits(template: Template, description: Description) -> dict[str, tuple[Optional[float], Optional[float]]]:
    return {k: (f.low, f.high) for k, f in match(template, description.columns).items() if f.low is not None or f.high is not None}
