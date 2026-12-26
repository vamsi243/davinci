"""Saved reports. Numbers are written once by the queries; people can only change how they look."""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.report.analyses import CleanData, Headline, Result
from app.report.source_check import LABEL, SourceCheck, check_report

ChartType = Literal["line", "area", "column", "bar", "table"]
# Each one passes the contrast and colour-strength checks on a white background.
Colour = Literal["blue", "green", "violet", "orange", "magenta"]

ALLOWED: dict[str, tuple[str, ...]] = {
    "time": ("line", "area", "column", "table"),
    "category": ("bar", "column", "table"),
    "ordered": ("column", "bar", "table"),
}


class Look(BaseModel):
    """Everything about a chart that a person, or later the chat, may change."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str = Field(max_length=200)
    comment: str = Field(default="", max_length=4000)
    chart_type: ChartType
    colour: Colour = "blue"
    sort: Literal["value", "name"] = "value"
    hidden: bool = False


class Block(BaseModel):
    look: Look
    result: Result
    chart_types: list[ChartType]


class ReportEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=200)
    intro: str = Field(max_length=4000)
    looks: list[Look]  # in display order


class Report(BaseModel):
    id: str
    run_id: str
    created: str
    title: str
    intro: str
    symbol: str
    source_note: str
    warnings: list[str]
    headlines: list[Headline]
    blocks: list[Block]
    source_check: Optional[SourceCheck] = None  # None on reports made before this check existed


class ReportSummary(BaseModel):
    id: str
    title: str
    created: str


def build_report(run_id: str, run_folder: Path, title: str, analysis_ids: list[str]) -> Report:
    with CleanData(run_folder) as data:
        blocks = []
        titles = {a.id: a.title for a in data.suggest().available}
        for id_ in dict.fromkeys(analysis_ids):
            result = data.run_analysis(id_)
            types = ALLOWED[result.shape]
            blocks.append(
                Block(look=Look(id=id_, title=titles[id_], chart_type=types[0]), result=result, chart_types=list(types))
            )
        left = data.run["rows_left_out"]
        note = f"Based on {data.rows:,} clean rows. "
        note += f"{left:,} {'row was' if left == 1 else 'rows were'} left out during cleaning." if left else "No rows were left out."
        warnings = [f"{c['label']}: {c['detail']}" for c in data.run["checks"] if not c["ok"] and c["label"] != LABEL]
        warnings += [f"{b.look.title}: {b.result.check_detail}" for b in blocks if not b.result.check_ok]
        headlines = data.headlines()
        results = {b.look.id: (b.look.title, b.result) for b in blocks}
        source_check, differences = check_report(run_folder, results, headlines, data.symbol)
        return Report(
            id=f"rep_{uuid4().hex[:12]}",
            run_id=run_id,
            created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            title=title,
            intro="",
            symbol=data.symbol,
            source_note=note,
            warnings=differences + warnings,
            headlines=headlines,
            blocks=blocks,
            source_check=source_check,
        )


def apply_edit(report: Report, edit: ReportEdit) -> Report:
    """Give the report a new look and order. ValueError when the edit doesn't fit it."""
    blocks = {b.look.id: b for b in report.blocks}
    if sorted(blocks) != sorted(look.id for look in edit.looks):
        raise ValueError("The edit must list every chart in the report once.")
    for look in edit.looks:
        if look.chart_type not in blocks[look.id].chart_types:
            raise ValueError(f'"{look.title}" can\'t be shown as a {look.chart_type} chart.')
        blocks[look.id].look = look
    report.title, report.intro = edit.title, edit.intro
    report.blocks = [blocks[look.id] for look in edit.looks]
    return report


class ReportStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = Lock()

    def _path(self, report_id: str) -> Path:
        if not re.fullmatch(r"rep_[0-9a-f]{12}", report_id):
            raise KeyError(report_id)
        return self.folder / f"{report_id}.json"

    def save(self, report: Report) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(report.id)
        part = path.with_suffix(".part")
        part.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        os.replace(part, path)  # a crash mid-write can't leave half a report

    def load(self, report_id: str) -> Report:
        path = self._path(report_id)
        if not path.exists():
            raise KeyError(report_id)
        return Report.model_validate_json(path.read_text(encoding="utf-8"))

    def list(self) -> list[ReportSummary]:
        reports = [self.load(p.stem) for p in self.folder.glob("rep_*.json")]
        reports.sort(key=lambda r: r.created, reverse=True)
        return [ReportSummary(id=r.id, title=r.title, created=r.created) for r in reports]

    def edit(self, report_id: str, edit: ReportEdit) -> Report:
        """Change the look and order. ValueError when the edit doesn't fit the report."""
        with self._lock:
            report = apply_edit(self.load(report_id), edit)
            self.save(report)
            return report
