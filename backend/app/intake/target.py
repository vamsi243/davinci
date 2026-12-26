"""Loads and validates target dataset definitions (app/targets/*.yaml)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

TARGETS_DIR = Path(__file__).resolve().parents[1] / "targets"


class TargetField(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in the YAML should fail loudly

    name: str
    label: str
    description: str
    type: Literal["string", "date", "category", "decimal", "integer"]
    required: bool
    format: Optional[str] = None
    unit: Optional[Literal["currency", "percent"]] = None
    on_missing: Literal["reject", "flag", "ask"] = "flag"
    on_invalid: Literal["reject", "flag"] = "flag"
    if_unmapped: Optional[Literal["generate"]] = None
    min: Optional[float] = None
    max: Optional[float] = None
    warn_below: Optional[float] = None
    aliases: list[str] = Field(default_factory=list)
    never_match: list[str] = Field(default_factory=list)
    known_values: dict[str, list[str]] = Field(default_factory=dict)
    aggregate: Optional[Literal["sum", "average", "weighted_average", "count_distinct"]] = None
    weight_by: Optional[str] = None


class TargetDataset(BaseModel):
    name: str
    version: int
    grain: str
    primary_key: list[str]
    fields: list[TargetField]
    dataset_checks: list[dict[str, Any]] = Field(default_factory=list)


def load_target(name: str) -> TargetDataset:
    """Load the highest version of a target, e.g. "sales" -> sales_v1.yaml."""
    versions = {
        int(p.stem.rsplit("_v", 1)[1]): p
        for p in TARGETS_DIR.glob("*_v*.yaml")
        if p.stem.rsplit("_v", 1)[0] == name and p.stem.rsplit("_v", 1)[1].isdigit()
    }
    if not versions:
        raise KeyError(f"Unknown target dataset: {name!r}")
    return TargetDataset.model_validate(yaml.safe_load(versions[max(versions)].read_text(encoding="utf-8")))
