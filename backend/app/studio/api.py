"""Web routes for the studio, under /api/studio."""

from __future__ import annotations

import asyncio
import shutil
import threading
from pathlib import Path
from typing import Any, Callable, Literal, Optional

import duckdb
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.studio import pipeline, sandbox
from app.studio.builtin import name, quote
from app.studio.check import Check
from app.studio.describe import Description, Sample
from app.studio.reading import KINDS
from app.studio.reports import ColumnInfo, Look, Query, QueryError, StudioReport, allowed_charts, cell_text, nice_label, reading, rows_behind, suggest, title
from app.studio.rules import ColumnChoice, Rule, RuleError, active, check_rules, text
from app.studio.templates import templates
from app.studio.workspace import State, Workspace, Workspaces
from app.system import IN_BROWSER

router = APIRouter(prefix="/api/studio")
workspaces = Workspaces(settings.data_dir / "workspaces")


def recover() -> None:
    """After a restart nothing is running any more, so unfinished work can be started again."""
    threading.Thread(target=sandbox.available, daemon=True).start()  # trying out Docker takes a few seconds
    for ws in workspaces.all():
        state = ws.load()
        shutil.rmtree(ws.folder / "runs", ignore_errors=True)
        if state.status == "cleaning":
            ws.change(status="clean" if ws.clean.exists() else "ready", error="Cleaning was interrupted. Please start it again.")
        elif state.status == "reading":
            ws.change(status="failed", error="Reading was interrupted. Please upload the file again.")


def open_workspace(id_: str) -> Workspace:
    try:
        return workspaces.get(id_)
    except KeyError as exc:
        raise HTTPException(404, "This dataset no longer exists.") from exc


def _background(work: Callable[..., None], *args: Any) -> None:
    if IN_BROWSER:  # there are no threads, so start once the page has its answer
        asyncio.get_running_loop().call_later(0.05, work, *args)
        return
    threading.Thread(target=work, args=args, daemon=True).start()


# What the page shows


class TemplateCard(BaseModel):
    id: str
    label: str
    description: str


class RuleView(BaseModel):
    rule: Rule
    text: str


class ReportView(BaseModel):
    report: StudioReport
    labels: list[str]  # readable group names, in the same order as the points
    chart_types: list[str]


class Summary(BaseModel):
    id: str
    name: str
    status: str
    rows: Optional[int]
    created: str


class View(BaseModel):
    id: str
    name: str
    file: str
    size: int
    status: str
    error: str
    template: str
    suggested_template: str
    seed: int
    notes: list[str]
    description: Optional[Description]
    columns: list[ColumnChoice]
    rules: list[RuleView]
    blocked: str  # why cleaning can't start yet
    edited: bool  # names or rules changed since the clean table was made
    check: Optional[Check]
    clean_columns: list[ColumnInfo]
    clean_by: str
    clean_code: str
    reports: list[ReportView]
    ai: bool
    sandboxed: bool


def _report_view(r: StudioReport) -> ReportView:
    bucket = r.query.by[0].bucket if r.query and r.query.by else None
    return ReportView(report=r, labels=[nice_label(p.label, bucket) for p in r.result.points], chart_types=allowed_charts(r))


def view(state: State) -> View:
    names = {c.key: c.name for c in state.columns}
    blocked = ""
    if state.description:
        try:
            check_rules(state.rules, state.description, state.columns)
            if not settings.has_llm_key and any(r.kind == "custom" for r in active(state.rules, state.columns)):
                blocked = "Rules that add a new column need an AI key. Turn them off or add a key."
        except RuleError as exc:
            blocked = str(exc)
    done = state.check is not None
    before = [r.model_dump(exclude={"id"}) for r in state.clean_rules]
    now = [r.model_dump(exclude={"id"}) for r in active(state.rules, state.columns)]
    return View(
        **state.model_dump(include={"id", "name", "file", "size", "status", "error", "template", "suggested_template", "seed", "clean_by", "clean_code"}),
        notes=state.reading.notes if state.reading else [],
        description=state.description,
        columns=state.columns,
        rules=[RuleView(rule=r, text=text(r, names)) for r in state.rules],
        blocked=blocked,
        edited=done and (before != now or state.clean_columns != state.columns),
        check=state.check,
        clean_columns=state.clean_info,
        reports=[_report_view(r) for r in state.reports],
        ai=settings.has_llm_key,
        sandboxed=sandbox.available(),
    )


@router.get("/templates", response_model=list[TemplateCard])
def list_templates() -> list[TemplateCard]:
    return [TemplateCard(id=t.id, label=t.label, description=t.description) for t in templates().values()]


@router.get("/workspaces", response_model=list[Summary])
def list_workspaces() -> list[Summary]:
    states = [w.load() for w in workspaces.all()]
    return [Summary(id=s.id, name=s.name, status=s.status, rows=s.reading.row_count if s.reading else None, created=s.created) for s in states]


@router.post("/workspaces", response_model=View)
def upload(file: UploadFile = File(...), template: str = "") -> View:
    if template and template not in templates():
        raise HTTPException(404, "There is no such template.")
    file_name = file.filename or "data.csv"
    kind = Path(file_name).suffix.lower()
    if kind not in (*KINDS, ".xls"):
        raise HTTPException(400, f"Files ending in {kind or 'nothing'} aren't supported. Use {', '.join(KINDS)}.")
    ws = workspaces.create(file_name)
    target = ws.folder / f"original{kind}"
    with target.open("wb") as out:
        shutil.copyfileobj(file.file, out, 1 << 20)
    target.chmod(0o444)  # the upload is never changed
    state = ws.change(size=target.stat().st_size, asked_template=template)
    _background(pipeline.ingest, ws)
    return view(state)


@router.get("/workspaces/{id_}", response_model=View)
def get_workspace(id_: str) -> View:
    return view(open_workspace(id_).load())


@router.delete("/workspaces/{id_}")
def delete_workspace(id_: str) -> dict[str, bool]:
    ws = open_workspace(id_)
    if ws.load().status in ("reading", "cleaning"):
        raise HTTPException(409, "This dataset is busy. Wait for it to finish.")
    workspaces.delete(id_)
    return {"deleted": True}


# Columns and rules


def idle(ws: Workspace) -> None:
    if ws.load().status not in ("ready", "clean"):
        raise HTTPException(409, "This dataset is busy. Wait for it to finish.")


class Edit(BaseModel):
    columns: list[ColumnChoice]
    rules: list[Rule]
    seed: int = Field(42, ge=0, le=2**31)


@router.put("/workspaces/{id_}", response_model=View)
def edit(id_: str, change: Edit) -> View:
    ws = open_workspace(id_)
    idle(ws)
    try:
        return view(pipeline.edit(ws, change.columns, change.rules, change.seed))
    except RuleError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/workspaces/{id_}/template/{template}", response_model=View)
def choose_template(id_: str, template: str) -> View:
    ws = open_workspace(id_)
    idle(ws)
    try:
        return view(pipeline.use_template(ws, template))
    except KeyError as exc:
        raise HTTPException(404, "There is no such template.") from exc


@router.post("/workspaces/{id_}/clean", response_model=View)
def start_cleaning(id_: str) -> View:
    ws = open_workspace(id_)
    try:
        pipeline.begin_clean(ws, settings.has_llm_key)
    except RuleError as exc:
        raise HTTPException(422, str(exc)) from exc
    _background(pipeline.clean, ws)
    return view(ws.load())


# Looking at the tables


class Table(BaseModel):
    columns: list[str]
    rows: list[list[Optional[str]]]
    total: int


def _page(path: Path, cells: str, offset: int, limit: int) -> Table:
    con = duckdb.connect()
    try:
        source = f"read_parquet({quote(path)})"
        cursor = con.execute(f"SELECT {cells} FROM {source} ORDER BY _row LIMIT {int(limit)} OFFSET {int(offset)}")
        columns = [d[0] for d in cursor.description]
        rows = [[cell_text(v) for v in r] for r in cursor.fetchall()]
        return Table(columns=columns, rows=rows, total=con.execute(f"SELECT count(*) FROM {source}").fetchone()[0])
    finally:
        con.close()


@router.get("/workspaces/{id_}/sample", response_model=Sample)
def get_sample(id_: str) -> Sample:
    """Exactly the rows the AI may see, masked the way it sees them."""
    ws = open_workspace(id_)
    if ws.load().description is None:
        raise HTTPException(409, "This file hasn't been read yet.")
    return pipeline.sample(ws)


@router.get("/workspaces/{id_}/rows/{table}", response_model=Table)
def preview(id_: str, table: Literal["source", "clean"], offset: int = 0, limit: int = 50) -> Table:
    ws = open_workspace(id_)
    state, path = ws.load(), ws.source if table == "source" else ws.clean
    if not path.exists() or state.description is None:
        raise HTTPException(409, "That table isn't ready yet.")
    headers = [("_row", "_row"), *((c.key, c.header) for c in state.description.columns)]
    cells = ", ".join(f"{name(a)} AS {name(b)}" for a, b in headers) if table == "source" else "*"
    return _page(path, cells, max(0, offset), max(1, min(limit, 200)))


class Cell(BaseModel):
    header: str
    name: Optional[str]
    source: Optional[str]
    clean: Optional[str]


class RowTrace(BaseModel):
    row: int
    kept: bool
    cells: list[Cell]


@router.get("/workspaces/{id_}/trace/{row}", response_model=RowTrace)
def trace_row(id_: str, row: int) -> RowTrace:
    """One row as it was uploaded, next to what it became."""
    ws = open_workspace(id_)
    state = ws.load()
    if not state.clean_columns:
        raise HTTPException(409, "Clean the data first.")
    con = duckdb.connect()
    try:
        keys = ", ".join(c.key for c in state.clean_columns)
        was = con.execute(f"SELECT {keys} FROM read_parquet({quote(ws.source)}) WHERE _row = ?", [row]).fetchone()
        if was is None:
            raise HTTPException(404, "There is no such row.")
        cursor = con.execute(f"SELECT * FROM read_parquet({quote(ws.clean)}) WHERE _row = ?", [row])
        now = cursor.fetchone()
        clean = dict(zip([d[0] for d in cursor.description], now or []))
    finally:
        con.close()
    cells = [Cell(header=c.header, name=c.name if c.keep else None, source=v, clean=cell_text(clean.pop(c.name, None)) if c.keep else None) for c, v in zip(state.clean_columns, was)]
    clean.pop("_row", None)
    cells += [Cell(header="", name=n, source=None, clean=cell_text(v)) for n, v in clean.items()]
    return RowTrace(row=row, kept=now is not None, cells=cells)


@router.get("/workspaces/{id_}/log")
def get_log(id_: str) -> list[dict[str, Any]]:
    return open_workspace(id_).entries()


@router.get("/workspaces/{id_}/code/{file}")
def get_code(id_: str, file: str) -> dict[str, str]:
    path = open_workspace(id_).folder / "code" / Path(file).name
    if path.suffix != ".py" or not path.is_file():
        raise HTTPException(404, "That code no longer exists.")
    return {"file": path.name, "code": path.read_text(encoding="utf-8")}


@router.get("/workspaces/{id_}/download/{what}")
def download(id_: str, what: Literal["clean.csv", "clean.parquet", "left_out.csv", "log.jsonl"]) -> FileResponse:
    ws = open_workspace(id_)
    state = ws.load()
    if what == "log.jsonl":
        return FileResponse(ws.folder / "log.jsonl", filename=f"{state.name} log.jsonl")
    if not ws.clean.exists():
        raise HTTPException(409, "Clean the data first.")
    if what == "clean.parquet":
        return FileResponse(ws.clean, filename=f"{state.name} clean.parquet")
    out = ws.folder / what
    con = duckdb.connect()
    try:
        if what == "clean.csv":
            query = f"SELECT * FROM read_parquet({quote(ws.clean)}) ORDER BY _row"
        else:
            cells = ", ".join(f"{name(c.key)} AS {name(c.header)}" for c in state.clean_columns)
            query = f"SELECT _row, {cells} FROM read_parquet({quote(ws.source)}) WHERE _row NOT IN (SELECT _row FROM read_parquet({quote(ws.clean)})) ORDER BY _row"
        con.execute(f"COPY ({query}) TO {quote(out)} (HEADER)")
    finally:
        con.close()
    return FileResponse(out, filename=f"{state.name} {what.replace('_', ' ')}")


# Reports


class Suggested(BaseModel):
    title: str
    reading: str
    query: Query


def cleaned(id_: str) -> tuple[Workspace, State]:
    ws = open_workspace(id_)
    state = ws.load()
    if not state.clean_info or state.status == "cleaning":
        raise HTTPException(409, "Clean the data first.")
    return ws, state


@router.get("/workspaces/{id_}/suggested", response_model=list[Suggested])
def suggested(id_: str) -> list[Suggested]:
    _, state = cleaned(id_)
    made = [r.query for r in state.reports]
    found = suggest(pipeline.columns_of(state), templates()[state.template].reports)
    return [Suggested(title=title(q), reading=reading(q), query=q) for q in found if q not in made]


@router.post("/workspaces/{id_}/reports", response_model=ReportView)
def new_report(id_: str, query: Query) -> ReportView:
    ws, _ = cleaned(id_)
    try:
        return _report_view(pipeline.make_report(ws, query))
    except QueryError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.patch("/workspaces/{id_}/reports/{report_id}", response_model=ReportView)
def restyle(id_: str, report_id: str, look: Look) -> ReportView:
    try:
        return _report_view(pipeline.change_look(open_workspace(id_), report_id, look))
    except KeyError as exc:
        raise HTTPException(404, "That report no longer exists.") from exc
    except QueryError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/workspaces/{id_}/reports/{report_id}")
def delete_report(id_: str, report_id: str) -> dict[str, bool]:
    try:
        pipeline.remove_report(open_workspace(id_), report_id)
    except KeyError as exc:
        raise HTTPException(404, "That report no longer exists.") from exc
    return {"deleted": True}


@router.get("/workspaces/{id_}/reports/{report_id}/rows", response_model=Table)
def report_rows(id_: str, report_id: str, label: str, series: Optional[str] = None, offset: int = 0, limit: int = 50) -> Table:
    """The clean rows a figure was worked out from."""
    ws, state = cleaned(id_)
    report = next((r for r in state.reports if r.id == report_id), None)
    if report is None:
        raise HTTPException(404, "That report no longer exists.")
    if report.query is None or report.stale:
        raise HTTPException(409, "The rows behind this report can't be worked out.")
    return Table(**rows_behind(report.query, pipeline.columns_of(state), ws.clean, label, series, max(0, offset), max(1, min(limit, 200))))
