"""FastAPI entry point for da'vinci — AG-UI 1.0 + Pointer Architecture backend."""

from __future__ import annotations

import io
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.agent.orchestrator import stream_ag_ui_run
from app.agent.pydantic_agent import describe_ai_error
from app.agent.schemas import AgUiRunInput, DatasetMetadata
from app.config import settings
from app.engine.pointer_store import HAS_DUCKDB, PointerStore
from app.intake.ai_mapping import suggest_with_ai
from app.intake.mapping import MappingResult, Suggestion
from app.intake.profile import Profile
from app.intake.sample import Sample
from app.intake.session import IntakeSession, MappingCheck, MappingChoice, SavedMappings, SessionCache
from app.intake.target import load_target
from app.intake.transform import FILES, TransformError, transform
from app.report.analyses import CleanData, Suggestions
from app.report.chat import ChatInput, stream_chat
from app.studio.ai_api import router as studio_ai_router
from app.studio.api import recover, router as studio_router
from app.report.report import Report, ReportEdit, ReportStore, ReportSummary, apply_edit, build_report

app = FastAPI(
    title="da'vinci AG-UI Backend",
    version=settings.version,
    description="Zero-raw-row pointer analytics backend implementing the AG-UI 1.0 SSE protocol.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins) + ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(studio_router)
app.include_router(studio_ai_router)
recover()

store = PointerStore(data_dir=settings.data_dir, sample_rows=settings.sample_row_count)


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.version,
        "engine": "duckdb" if HAS_DUCKDB else "pandas",
        "llm_mode": settings.llm_model if settings.has_llm_key else "local_deterministic",
        "protocol": "ag-ui/1.0",
    }


@app.get("/api/datasets", response_model=list[DatasetMetadata])
def list_datasets() -> list[DatasetMetadata]:
    return store.list_datasets()


@app.post("/api/datasets/upload", response_model=DatasetMetadata)
async def upload_dataset(file: UploadFile = File(...)) -> DatasetMetadata:
    filename = file.filename or "uploaded_dataset.csv"
    suffix = Path(filename).suffix.lower()
    if suffix not in (".csv", ".parquet"):
        raise HTTPException(status_code=400, detail="Only .csv and .parquet files are supported.")

    safe_name = Path(filename).name.replace(" ", "_")
    target_path = settings.data_dir / safe_name
    if target_path.exists():  # never overwrite a file an earlier upload still points to
        target_path = target_path.with_name(f"{target_path.stem}_{uuid4().hex[:6]}{suffix}")
    with target_path.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    try:
        return store.register_file(target_path, name=Path(filename).stem.replace("_", " ").title())
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not profile dataset: {exc}") from exc


sessions = SessionCache()
saved_mappings = SavedMappings(settings.data_dir / "mappings")


class IntakeResult(BaseModel):
    mapping: MappingResult
    sample: Sample
    profile: Profile
    ai_available: bool
    saved: Optional[MappingChoice] = None  # confirmed earlier for a file with the same columns


class AiSuggestions(BaseModel):
    suggestions: list[Suggestion]
    error: Optional[str] = None


def _open_session(dataset_id: str, target: str) -> IntakeSession:
    try:
        return sessions.get(dataset_id, store.get_path(dataset_id), load_target(target))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Not found: {exc.args[0]}") from exc


@app.post("/api/datasets/{dataset_id}/intake", response_model=IntakeResult)
def analyse_upload(dataset_id: str, target: str = "sales", seed: int = 42, sample_size: int = 200) -> IntakeResult:
    """Profile the whole file, take a seeded smart sample, and suggest a column mapping."""
    if not 10 <= sample_size <= 1000:
        raise HTTPException(status_code=400, detail="sample_size must be between 10 and 1000.")
    session = _open_session(dataset_id, target)
    result = IntakeResult(
        mapping=session.mapping.model_copy(deep=True),
        sample=session.sample(sample_size, seed),
        profile=session.profile.model_copy(deep=True),
        ai_available=settings.has_llm_key,
        saved=saved_mappings.load(session.target, session.src.headers),
    )
    # Private values appear only in masked form.
    masked = set(result.sample.masked_columns)
    for col in result.profile.columns:
        if col.header in masked:
            col.top_values = []
    for item in result.mapping.suggestions:
        if item.column in masked:
            item.examples = []
    return result


@app.post("/api/datasets/{dataset_id}/intake/ai", response_model=AiSuggestions)
async def ai_suggestions(dataset_id: str, target: str = "sales") -> AiSuggestions:
    """Ask the AI model about fields the rules left empty. Failure is reported, not hidden."""
    session = await run_in_threadpool(_open_session, dataset_id, target)
    if not settings.has_llm_key:
        return AiSuggestions(suggestions=[], error="no API key is set")
    sample = await run_in_threadpool(session.sample, 200, 42)
    try:
        found = await suggest_with_ai(session.profile, sample, session.target, session.mapping)
        return AiSuggestions(suggestions=found)
    except Exception as exc:
        return AiSuggestions(suggestions=[], error=describe_ai_error(exc))


@app.post("/api/datasets/{dataset_id}/mapping/check", response_model=MappingCheck)
def check_mapping(dataset_id: str, choice: MappingChoice, target: str = "sales") -> MappingCheck:
    return _open_session(dataset_id, target).check(choice)


@app.put("/api/datasets/{dataset_id}/mapping", response_model=MappingChoice)
def confirm_mapping(dataset_id: str, choice: MappingChoice, target: str = "sales") -> MappingChoice:
    """Save the mapping the user confirmed, for this file and later files with the same columns."""
    session = _open_session(dataset_id, target)
    clean = _validated(session, choice)
    saved_mappings.save(session.target, session.src.headers, clean)
    return clean


def _validated(session: IntakeSession, choice: MappingChoice) -> MappingChoice:
    """The choice with only relevant answers, or a 422 saying what is still missing."""
    checked = session.check(choice)
    errors = list(checked.errors)
    answers = {}
    for q in checked.questions:
        if choice.answers.get(q.key) in {o.id for o in q.options}:
            answers[q.key] = choice.answers[q.key]
        else:
            errors.append(f"Please answer: {q.text}")
    if errors:
        raise HTTPException(status_code=422, detail=". ".join(errors))
    return MappingChoice(columns={f.name: choice.columns.get(f.name) for f in session.target.fields}, answers=answers)


class CleanResult(BaseModel):
    run_id: str
    report: dict[str, Any]
    dataset: Optional[DatasetMetadata]  # the clean data, ready to ask questions about


@app.post("/api/datasets/{dataset_id}/clean", response_model=CleanResult)
def clean_dataset(dataset_id: str, target: str = "sales") -> CleanResult:
    """Generate the Python for the confirmed mapping, test it on the sample, and run it on the full file."""
    session = _open_session(dataset_id, target)
    saved = saved_mappings.load(session.target, session.src.headers)
    if saved is None:
        raise HTTPException(status_code=409, detail="Confirm the column matches first.")
    choice = _validated(session, saved)
    run_id = f"run_{uuid4().hex[:12]}"
    out = settings.data_dir / "runs" / run_id
    try:
        report = transform(session, store.get_path(dataset_id), choice, out)
    except TransformError as exc:
        shutil.rmtree(out, ignore_errors=True)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    dataset = None
    if report["rows_clean"]:
        original = store.get_metadata(dataset_id).name
        dataset = store.register_file(out / "clean.parquet", f"{original} (clean)", f"ds_clean_{dataset_id}")
    return CleanResult(run_id=run_id, report=report, dataset=dataset)


@app.get("/api/runs/{run_id}/{file_name}")
def download_run_file(run_id: str, file_name: str) -> FileResponse:
    path = settings.data_dir / "runs" / run_id / file_name
    if not re.fullmatch(r"run_[0-9a-f]{12}", run_id) or file_name not in FILES or not path.exists():
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(path, filename=file_name)


reports = ReportStore(settings.data_dir / "reports")


class NewReport(BaseModel):
    run_id: str
    title: str = Field(min_length=1, max_length=200)
    analyses: list[str] = Field(min_length=1)


def _run_folder(run_id: str) -> Path:
    folder = settings.data_dir / "runs" / run_id
    if not re.fullmatch(r"run_[0-9a-f]{12}", run_id) or not (folder / "clean.parquet").exists():
        raise HTTPException(status_code=404, detail="That cleaned file is no longer available. Clean it again.")
    return folder


@app.get("/api/runs/{run_id}/analyses/suggested", response_model=Suggestions)
def suggest_analyses(run_id: str) -> Suggestions:
    """What this clean data can support, and what it can't, with the reason."""
    with CleanData(_run_folder(run_id)) as data:
        return data.suggest()


@app.get("/api/reports", response_model=list[ReportSummary])
def list_reports() -> list[ReportSummary]:
    return reports.list()


@app.post("/api/reports", response_model=Report)
def create_report(new: NewReport) -> Report:
    try:
        report = build_report(new.run_id, _run_folder(new.run_id), new.title, new.analyses)
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=f"This data can't support the analysis {exc}.") from exc
    reports.save(report)
    return report


@app.get("/api/reports/{report_id}", response_model=Report)
def get_report(report_id: str) -> Report:
    try:
        return reports.load(report_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Report not found.") from exc


@app.put("/api/reports/{report_id}", response_model=Report)
def edit_report(report_id: str, edit: ReportEdit) -> Report:
    """Change titles, comments, chart types, colours and order. The numbers can't be changed here."""
    try:
        return reports.edit(report_id, edit)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Report not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/report-chat")
async def report_chat(chat: ChatInput) -> StreamingResponse:
    """The agent behind the report chat. CopilotKit's runtime calls this over AG-UI."""
    try:
        report = apply_edit(await run_in_threadpool(reports.load, chat.props.report_id), chat.props.edit)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Report not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return StreamingResponse(stream_chat(chat, report), media_type="text/event-stream")


@app.post("/api/ag-ui")
async def ag_ui_endpoint(run_input: AgUiRunInput) -> StreamingResponse:
    """Unified AG-UI 1.0 SSE endpoint compatible with CopilotKit and custom AG-UI clients."""
    return StreamingResponse(
        stream_ag_ui_run(run_input, store),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


_ZIP_EXCLUDED_DIRS = {
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".git",
    "dist",
    "dist-light",
    ".next",
    "data",
}


def _build_project_zip_bytes(project_root: Path) -> bytes:
    """Package the clean da'vinci source tree into an in-memory ZIP archive."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(project_root):
            dirnames[:] = sorted(d for d in dirnames if d not in _ZIP_EXCLUDED_DIRS)
            for fname in sorted(filenames):
                if fname.endswith((".zip", ".pyc", ".DS_Store")) or fname == ".env":
                    continue
                full_path = Path(dirpath) / fname
                rel_path = full_path.relative_to(project_root)
                zf.write(full_path, arcname=str(Path("da-vinci") / rel_path))
    return buf.getvalue()


@app.get("/api/download-zip")
def download_project_zip() -> Response:
    """Stream a clean, ready-to-run ZIP archive of the entire da'vinci web app."""
    candidate_root = Path(__file__).resolve().parents[2]
    if not (candidate_root / "frontend").exists() and not (candidate_root / "backend").exists():
        raise HTTPException(
            status_code=404,
            detail="Project source root is unavailable inside this container.",
        )
    archive = _build_project_zip_bytes(candidate_root)
    return Response(
        content=archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="da-vinci.zip"',
            "Content-Length": str(len(archive)),
        },
    )
