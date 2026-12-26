"""The steps from upload to report. Every step writes to the workspace's log."""

from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

import duckdb

from app.config import settings
from app.studio import sandbox
from app.studio.builtin import clean_code, name, quote, source_name
from app.studio.check import Check, run_check
from app.studio.describe import Sample, describe, take_sample
from app.studio.reading import ReadingError, read_file
from app.studio.reports import (
    ColumnInfo, Columns, Look, Query, QueryError, Result, StudioReport, allowed_charts, arrange, check_query, default_chart,
    differences, measure_name, natural_order, read_table, reading, recalculate, report_code, summarise, title, unit,
)  # fmt: skip
from app.studio.rules import ColumnChoice, Rule, RuleError, active, check_columns, check_rules, final_types, numbered, propose
from app.studio.templates import best_template, limits, suggest_columns, templates
from app.studio.workspace import State, Workspace, fingerprint
from app.system import replace

SAMPLE_SIZE = 200


class CodeFailed(Exception):
    """Generated code that didn't run or gave a wrong table."""


# Upload


def ingest(ws: Workspace) -> None:
    """Read and describe the upload, then suggest a template, names and rules."""
    try:
        original = ws.original
        ws.log("python", "read", "Received the file", bytes=original.stat().st_size, sha256=fingerprint(original))
        reading_ = read_file(original, ws.source)
        ws.log("python", "read", f"Read {reading_.row_count:,} rows and {len(reading_.headers)} columns as plain text", notes=reading_.notes)
        description = describe(ws.source, reading_.headers, european=reading_.delimiter == ";")
        ws.log("python", "describe", "Described every column using all rows", duplicates=description.duplicates)
        chosen = best_template(description.columns)
        ws.change(reading=reading_, description=description, suggested_template=chosen)
        asked = ws.load().asked_template
        use_template(ws, asked or chosen, suggested=not asked)
        ws.change(status="ready")
    except ReadingError as exc:
        _fail(ws, str(exc))
    except Exception as exc:  # the user must see that it stopped, whatever went wrong
        _fail(ws, f"Something went wrong while reading this file ({type(exc).__name__}).")
        raise


def _fail(ws: Workspace, why: str) -> None:
    ws.log("python", "read", why)
    ws.change(status="failed", error=why)


def use_template(ws: Workspace, id_: str, suggested: bool = False) -> State:
    if id_ not in templates():
        raise KeyError(id_)
    template, state = templates()[id_], ws.load()
    ws.log("python" if suggested else "you", "template", f"{'Suggested' if suggested else 'Chose'} the template \"{template.label}\"")
    return ws.change(
        template=id_, columns=suggest_columns(template, state.description), rules=propose(state.description, limits(template, state.description))
    )


def edit(ws: Workspace, columns: list[ColumnChoice], rules: list[Rule], seed: int) -> State:
    """Save the user's names and rules. Only a finished set is needed when cleaning starts."""
    state = ws.load()
    check_columns(columns, state.description)
    headers = {c.key: c.header for c in state.description.columns}
    columns = [c.model_copy(update={"header": headers[c.key], "name": c.name.strip()}) for c in columns]
    return ws.change(columns=columns, rules=numbered(rules), seed=seed)


def sample(ws: Workspace) -> Sample:
    state = ws.load()
    return take_sample(ws.source, state.description.columns, state.seed, SAMPLE_SIZE)


# Cleaning


def _source_job(columns: list[ColumnChoice]) -> dict[str, Any]:
    pairs = [["_row", "_row"], *([c.key, source_name(c)] for c in columns)]
    return {"view": "source", "columns": pairs, "function": "clean", "table": "clean", "order": "_row"}


def check_job(ws: Workspace, columns: list[ColumnChoice], rules: list[Rule], source: Path, clean: Path, full: bool) -> dict[str, Any]:
    state = ws.load()
    return {
        "columns": [c.model_dump() for c in columns],
        "rules": [r.model_dump() for r in rules],
        "source": str(source),
        "clean": str(clean),
        "original": str(ws.original) if full else None,
        "reading": state.reading.model_dump(),
    }


class Trial:
    """Runs cleaning code on the sample's real rows, then on the whole file."""

    def __init__(self, ws: Workspace, columns: list[ColumnChoice], rules: list[Rule]) -> None:
        self.ws, self.columns, self.rules = ws, columns, rules
        self.folder = ws.run_folder()
        self.folder.mkdir(parents=True)
        self.sample = sample(ws)
        self.sample_file = self.folder / "sample.parquet"
        ids = ", ".join(str(r.row) for r in self.sample.rows)
        con = duckdb.connect()
        con.execute(f"COPY (SELECT * FROM read_parquet({quote(ws.source)}) WHERE _row IN ({ids}) ORDER BY _row) TO {quote(self.sample_file)} (FORMAT parquet)")
        con.close()

    def run(self, code: str, by: str, full: bool) -> tuple[sandbox.Outcome, Optional[Check]]:
        where = "the whole file" if full else f"the {len(self.sample.rows)}-row sample"
        file = self.ws.save_code(code, f"clean_{by}")
        out = self.folder / ("full" if full else "try")
        source = self.ws.source if full else self.sample_file
        outcome = sandbox.run(code, _source_job(self.columns), source, out, seconds=900 if full else 60, ours=by == "python")
        facts = dict(code=file, sandboxed=sandbox.available(), seconds=outcome.seconds, peak_mb=outcome.peak_mb)
        if not outcome.ok:
            self.ws.log(by, "clean", f"The code stopped on {where}", error=outcome.error, line=outcome.line, **facts)
            return outcome, None
        self.ws.log(by, "clean", f"Ran the code on {where}: {outcome.rows:,} clean rows", **facts)
        check = run_check(check_job(self.ws, self.columns, self.rules, source, out / "out.parquet", full), self.folder)
        if check.status == "matched":
            self.ws.log("python", "check", f"Worked out {check.cells:,} values again from {where}. All of them match", seconds=check.seconds)
        else:
            self.ws.log("python", "check", f"The second calculation on {where} doesn't match", problems=check.problems[:10], seconds=check.seconds)
        return outcome, check

    def close(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)


def begin_clean(ws: Workspace, ai: bool) -> None:
    """Check that cleaning can start, and mark it as started. Raises RuleError."""
    with ws.lock:
        state = ws.load()
        if state.status not in ("ready", "clean"):
            raise RuleError("This file is busy. Wait for it to finish.")
        check_columns(state.columns, state.description)
        check_rules(state.rules, state.description, state.columns)
        if any(r.kind == "custom" for r in active(state.rules, state.columns)) and not ai:
            raise RuleError("Rules that add a new column need an AI key. Turn them off or add a key.")
        ws.change(status="cleaning", error="")


def clean(ws: Workspace, model: Any = None) -> None:
    """Write the cleaning code, prove it on the sample, run it on everything, and check every value."""
    before = "clean" if ws.clean.exists() else "ready"
    trial = None
    try:
        state = ws.load()
        columns, rules = state.columns, active(state.rules, state.columns)
        ws.log("you", "rules", f"Approved {len(rules)} cleaning rules", rules=[r.model_dump(exclude_defaults=True) for r in rules])
        trial = Trial(ws, columns, rules)
        ws.log("python", "sample", f"Took a sample of {len(trial.sample.rows)} rows with random seed {state.seed}", rows=[r.row for r in trial.sample.rows])
        code, check, by = None, None, "ai"
        if model is not None or (settings.has_llm_key and sandbox.available()):
            from app.studio.agents import write_clean_code  # not in the browser version

            code = asyncio.run(write_clean_code(ws, trial, state, model))
            if code:
                outcome, check = trial.run(code, "ai", full=True)
                if check is None or check.status != "matched":
                    code = None
            if code is None:
                ws.log("python", "clean", "The AI's code wasn't used, because it didn't pass every check. Using built-in code instead")
        if code is None:
            by = "python"
            dropped = [r for r in rules if r.kind == "custom"]
            if dropped:
                rules = trial.rules = [r for r in rules if r.kind != "custom"]
                ws.log("python", "clean", "Left out new columns, because only the AI's code can make them", columns=[r.name for r in dropped])
            code = clean_code(rules, columns)
            for full in (False, True):
                outcome, check = trial.run(code, "python", full)
                if check is None or check.status != "matched":
                    why = check.problems[0] if check else outcome.message[:300]
                    raise CodeFailed(f"The clean table didn't pass its check, so it wasn't saved. {why}")
        kept = [c.name for c in columns if c.keep] + [r.name for r in rules if r.kind == "custom"]
        _publish(trial.folder / "full" / "out.parquet", kept, ws.clean)
        info = describe_clean(ws.clean, state, columns)
        ws.log("python", "clean", f"Saved the clean table: {check.rows_clean:,} rows, {len(kept)} columns", sha256=fingerprint(ws.clean), code_by=by)
        ws.change(
            status="clean", check=check, clean_columns=columns, clean_rules=rules, clean_info=info, clean_by=by,
            clean_code=sorted(p.name for p in (ws.folder / "code").glob(f"*clean_{by}.py"))[-1],
        )  # fmt: skip
        _refresh_reports(ws)
    except (CodeFailed, RuleError) as exc:
        ws.change(status=before, error=str(exc))
    except Exception as exc:
        ws.log("python", "clean", f"Cleaning stopped unexpectedly ({type(exc).__name__})")
        ws.change(status=before, error=f"Cleaning stopped unexpectedly ({type(exc).__name__}). Your file is unchanged.")
        raise
    finally:
        if trial:
            trial.close()


def _publish(table: Path, columns: list[str], out: Path) -> None:
    con = duckdb.connect()
    try:
        cells = ", ".join(name(c) for c in ["_row", *columns])
        tmp = out.with_suffix(".tmp")
        con.execute(f"COPY (SELECT {cells} FROM read_parquet({quote(table)}) ORDER BY _row) TO {quote(tmp)} (FORMAT parquet)")
        replace(tmp, out)
    finally:
        con.close()


def describe_clean(clean: Path, state: State, columns: list[ColumnChoice]) -> list[ColumnInfo]:
    source = {c.name: next(d for d in state.description.columns if d.key == c.key) for c in columns if c.keep}
    con = duckdb.connect()
    try:
        table = f"read_parquet({quote(clean)})"
        out = []
        for column, sql_type, *_ in con.execute(f"DESCRIBE SELECT * FROM {table}").fetchall():
            if column == "_row":
                continue
            c = name(column)
            sql_type = "DOUBLE" if sql_type.startswith("DECIMAL") or sql_type in ("FLOAT", "HUGEINT") else "BIGINT" if sql_type in ("INTEGER", "SMALLINT") else sql_type
            filled, distinct, low, high = con.execute(f"SELECT count({c}), count(DISTINCT {c}), min({c})::VARCHAR, max({c})::VARCHAR FROM {table}").fetchone()
            was = source.get(column)
            unique = sql_type == "VARCHAR" and distinct > 50 and distinct > filled * 0.2
            info = ColumnInfo(name=column, type=sql_type, distinct=distinct, private=was.private if was else unique)
            if was:
                info.symbol, info.percent = was.symbol, was.percent
            if sql_type != "VARCHAR":
                info.low, info.high = low, high
            else:
                rows = con.execute(f"SELECT {c} FROM {table} WHERE {c} IS NOT NULL GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 50").fetchall()
                info.common = [r[0] for r in rows]
            out.append(info)
        return out
    finally:
        con.close()


# Reports


def columns_of(state: State) -> Columns:
    return {c.name: c for c in state.clean_info}


def _report_job(state: State) -> dict[str, Any]:
    names = ["_row", *(c.name for c in state.clean_info)]
    return {"view": "clean", "columns": [[n, n] for n in names], "function": "report", "table": "report", "order": None}


def _run_report(ws: Workspace, state: State, code: str, by: str) -> tuple[str, Path, Path]:
    file = ws.save_code(code, f"report_{by}")
    folder = ws.run_folder()
    outcome = sandbox.run(code, _report_job(state), ws.clean, folder, seconds=120, ours=by == "python")
    if not outcome.ok:
        ws.log(by, "report", "The report code stopped", code=file, error=outcome.error, line=outcome.line)
        shutil.rmtree(folder, ignore_errors=True)
        raise CodeFailed(json.dumps({"error": outcome.error, "message": outcome.message, "line": outcome.line}))
    ws.log(by, "report", f"Ran the report code: {outcome.rows:,} groups", code=file, sandboxed=sandbox.available(), seconds=outcome.seconds)
    return file, folder / "out.parquet", folder


def make_report(ws: Workspace, query: Query, code: Optional[str] = None, look: Optional[Look] = None, id_: str = "") -> StudioReport:
    """Build a report table, work it out a second time, and refuse it unless both agree."""
    state = ws.load()
    columns = columns_of(state)
    query = check_query(query, columns)
    by = "ai" if code else "python"
    found, total, used, blank = recalculate(query, ws.clean)
    result = arrange(query, columns, found, total, used, blank)  # refuses unreadable charts before any code runs
    file, table, folder = _run_report(ws, state, code or report_code(query, columns), by)
    try:
        got = read_table(table)
        if not query.by and len(got) == 1:  # the name of the only row doesn't matter
            got = {("All rows", None): next(iter(got.values()))}
            found = found or {("All rows", None): (0.0 if query.measure.op.startswith("count") else None, 0)}
        wrong = differences(got, found)
        if wrong:
            ws.log("python", "check", "The second calculation doesn't match, so the report was refused", code=file, groups=len(wrong))
            secret = any(columns[g.column].private for g in query.by)  # the AI reads this message
            message = f"{len(wrong)} groups are wrong, missing or extra." if secret else " ".join(wrong[:8])
            raise CodeFailed(json.dumps({"error": "WrongResult", "message": message}))
        report_id = id_ or f"rep_{uuid4().hex[:10]}"
        shutil.copyfile(table, ws.folder / "reports" / f"{report_id}.parquet")
    except QueryError as exc:
        raise CodeFailed(json.dumps({"error": "WrongShape", "message": str(exc)})) from exc
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    result.points = result.points or [*arrange(query, columns, found, total, used, blank).points]
    ws.log("python", "check", f"Worked out all {len(found):,} groups again from {used:,} rows. All of them match", report=report_id)
    symbol, percent = unit(query, columns)
    natural = bool(query.by and natural_order(query.by[0]) and not query.top)
    report = StudioReport(
        id=report_id,
        created=datetime.now().isoformat(timespec="seconds"),
        query=query,
        reading=reading(query),
        measure=measure_name(query.measure),
        symbol=symbol,
        percent=percent,
        over_time=default_chart(query) == "line",
        natural=natural,
        summary=summarise(query, result, symbol, percent),
        result=result,
        status="matched",
        detail=f"Worked out twice from {used:,} clean rows, by separate code. Every figure agrees.",
        code=file,
        by=by,
        look=look or Look(title=title(query), chart_type=default_chart(query)),
    )
    _keep(ws, report)
    return report


def make_custom_report(ws: Workspace, heading: str, described: str, code: str, chart_type: str) -> StudioReport:
    """A report that doesn't fit a Query. It runs in the sandbox, but nothing can confirm its figures."""
    state = ws.load()
    file, table, folder = _run_report(ws, state, code, "ai")
    try:
        got = read_table(table)
        if not got or len(got) > 200 or len({s for _, s in got}) > 8:
            raise CodeFailed(json.dumps({"error": "WrongShape", "message": "Return between 1 and 200 rows, with at most 8 series."}))
        report_id = f"rep_{uuid4().hex[:10]}"
        shutil.copyfile(table, ws.folder / "reports" / f"{report_id}.parquet")
    except QueryError as exc:
        raise CodeFailed(json.dumps({"error": "WrongShape", "message": str(exc)})) from exc
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    from app.studio.reports import Point

    points = [Point(label=a, series=b, value=v) for (a, b), v in got.items()]
    ws.log("python", "check", "This report couldn't be worked out a second time, so it's marked as not checked", report=report_id)
    report = StudioReport(
        id=report_id, created=datetime.now().isoformat(timespec="seconds"), described=described, reading=described, measure="Value",
        result=Result(points=points, groups=len({p.label for p in points})), status="not_checked",
        detail="Only the AI's code worked this out. Check it before you rely on it.", code=file, by="ai", look=Look(title=heading, chart_type=chart_type),
    )  # fmt: skip
    _keep(ws, report)
    return report


def _keep(ws: Workspace, report: StudioReport) -> None:
    with ws.lock:
        reports = ws.load().reports
        at = next((i for i, r in enumerate(reports) if r.id == report.id), None)
        if at is None:
            reports.append(report)
        else:
            reports[at] = report
        ws.change(reports=reports)


def _refresh_reports(ws: Workspace) -> None:
    """The clean table changed, so rebuild the reports that can be, and mark the rest."""
    for report in ws.load().reports:
        try:
            if report.query is None:
                raise QueryError("needs the AI")
            make_report(ws, report.query, None, report.look, report.id)
            if report.doubted:
                mark_doubted(ws, report.id)
        except (QueryError, CodeFailed):
            _keep(ws, report.model_copy(update={"stale": True}))
            ws.log("python", "report", "A report couldn't be rebuilt from the new clean table", report=report.id)


def change_look(ws: Workspace, report_id: str, look: Look) -> StudioReport:
    with ws.lock:
        report = next((r for r in ws.load().reports if r.id == report_id), None)
        if report is None:
            raise KeyError(report_id)
        if look.chart_type not in allowed_charts(report):
            raise QueryError("Only charts over time can be lines or areas.")
        report = report.model_copy(update={"look": look})
        _keep(ws, report)
        return report


def mark_doubted(ws: Workspace, report_id: str) -> None:
    with ws.lock:
        report = next((r for r in ws.load().reports if r.id == report_id), None)
        if report:
            _keep(ws, report.model_copy(update={"doubted": True}))


def remove_report(ws: Workspace, report_id: str) -> None:
    with ws.lock:
        reports = ws.load().reports
        if report_id not in {r.id for r in reports}:
            raise KeyError(report_id)
        ws.change(reports=[r for r in reports if r.id != report_id])
        (ws.folder / "reports" / f"{report_id}.parquet").unlink(missing_ok=True)
        ws.log("you", "report", "Removed a report", report=report_id)
