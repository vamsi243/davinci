"""Works out the clean table a second time, in plain Python, and compares every value.

Shares no value-reading code with the cleaning code. DuckDB is only used here to fetch columns.
Runs as its own process, one task per column:  python -m app.studio.check JOB_FILE RESULT_FILE
"""

from __future__ import annotations

import json
import math
import multiprocessing
import os
import subprocess
import sys
import time
from datetime import date as Date
from datetime import datetime
from hashlib import blake2b
from pathlib import Path
from typing import Any, Callable, Iterator, Literal, Optional

import duckdb
from pydantic import BaseModel, Field

from app.studio import values
from app.studio.reading import Reading, sql_name, sql_text, text_rows
from app.system import IN_BROWSER, child_env
from app.studio.rules import ColumnChoice, Rule, active, date_formats, decimal_mark, final_types, is_whole

BATCH = 50_000
PROCESSES = max(2, min(6, (os.cpu_count() or 2) - 2))


class Wrong(BaseModel):
    row: int
    source: Optional[str]
    expected: Optional[str]
    got: Optional[str]


class ColumnCheck(BaseModel):
    key: str
    name: str
    status: Literal["matched", "different", "not_checked"]
    wrong: int = 0
    examples: list[Wrong] = Field(default_factory=list)
    blanked: int = 0  # filled in the file, blank after cleaning because it couldn't be used
    blanked_values: list[tuple[str, int, int]] = Field(default_factory=list)  # value, times, first row
    changed: int = 0  # text values that read differently now


class Check(BaseModel):
    status: Literal["matched", "different"]
    problems: list[str] = Field(default_factory=list)
    cells: int = 0
    rows_source: int = 0
    rows_clean: int = 0
    removed_duplicates: int = 0
    removed_blank: dict[str, int] = Field(default_factory=dict)  # column name -> rows
    columns: list[ColumnCheck] = Field(default_factory=list)
    file_status: Literal["matched", "different", "not_checked"] = "not_checked"
    file_detail: str = ""
    seconds: float = 0


def _expect(rules: list[Rule], missing: frozenset[str]) -> Callable[[Optional[str]], Any]:
    """The rules for one column as a plain function from the text in the file to the clean value."""
    by_kind = {r.kind: r for r in rules}
    merge = by_kind["merge"].merge if "merge" in by_kind else {}
    number, when, yes_no = by_kind.get("number"), by_kind.get("date"), by_kind.get("yes_no")
    formats = date_formats(when) if when else []
    timed = any(values.has_time(f) for f in formats)
    yes = {w.lower() for w in yes_no.yes} if yes_no else set()
    no = {w.lower() for w in yes_no.no} if yes_no else set()
    limits, fill = by_kind.get("range"), by_kind.get("fill")

    def expected(text: Optional[str]) -> Any:
        value: Any = values.base(text, missing)
        if value is not None:
            value = merge.get(value, value)
            if number:
                value = values.number(value, decimal_mark(number))
                if value is not None and is_whole(number):
                    value = int(value) if value == math.floor(value) else None
            elif when:
                value = values.date(value, formats)
                if value is not None and not timed:
                    value = value.date()
            elif yes_no:
                value = True if value.lower() in yes else False if value.lower() in no else None
        if limits and value is not None:
            if (limits.low is not None and value < limits.low) or (limits.high is not None and value > limits.high):
                value = None
        return fill.value if fill and value is None else value

    return expected


def same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and math.isclose(a, b, rel_tol=1e-12, abs_tol=0)
    if isinstance(a, datetime) != isinstance(b, datetime):
        return False
    return type(a) is type(b) and a == b


def _fetch(con: Any, sql: str) -> Iterator[tuple]:
    cursor = con.execute(sql)
    while True:
        batch = cursor.fetchmany(BATCH)
        if not batch:
            return
        yield from batch


def _connect() -> Any:
    con = duckdb.connect()
    con.execute("SET threads=2")
    con.execute("SET memory_limit='1500MB'")
    return con


def _parquet(path: str) -> str:
    return f"read_parquet({sql_text(path)})"


def _job(raw: dict[str, Any]) -> tuple[list[ColumnChoice], list[Rule], frozenset[str]]:
    columns = [ColumnChoice.model_validate(c) for c in raw["columns"]]
    rules = active([Rule.model_validate(r) for r in raw["rules"]], columns)
    missing = next((frozenset(w.lower() for w in r.words) for r in rules if r.kind == "missing"), frozenset())
    return columns, rules, missing


def _check_column(raw: dict[str, Any], key: str) -> dict[str, Any]:
    columns, rules, missing = _job(raw)
    choice = next(c for c in columns if c.key == key)
    mine = [r for r in rules if r.column == key]
    expected = _expect(mine, missing)
    typed = any(r.kind in ("number", "date", "yes_no") for r in mine)
    con = _connect()
    out = ColumnCheck(key=key, name=choice.name, status="matched")
    blanked: list[tuple[str, int, int]] = []
    pairs = f"""SELECT s.{key}, k.{sql_name(choice.name)}, count(*), min(s._row) FROM {_parquet(raw['source'])} s
                JOIN {_parquet(raw['clean'])} k ON s._row = k._row GROUP BY 1, 2"""
    for text, got, times, row in _fetch(con, pairs):
        want = expected(text)
        if not same(want, got):
            out.wrong += times
            if len(out.examples) < 5:
                out.examples.append(Wrong(row=row, source=text, expected=None if want is None else str(want), got=None if got is None else str(got)))
        if got is None and values.base(text, missing) is not None:
            out.blanked += times
            blanked.append((text, times, row))
        elif not typed and text != got:
            out.changed += times
    out.blanked_values = sorted(blanked, key=lambda b: (-b[1], b[2]))[:20]
    out.status = "different" if out.wrong else "matched"
    return out.model_dump()


def _blank_rows(raw: dict[str, Any], key: str) -> list[int]:
    _, rules, missing = _job(raw)
    expected = _expect([r for r in rules if r.column == key], missing)
    seen: dict[Optional[str], bool] = {}
    out = []
    for row, text in _fetch(_connect(), f"SELECT _row, {key} FROM {_parquet(raw['source'])}"):
        blank = seen.get(text)
        if blank is None:
            blank = expected(text) is None
            if len(seen) < 100_000:
                seen[text] = blank
        if blank:
            out.append(row)
    return out


def _duplicate_rows(raw: dict[str, Any]) -> list[int]:
    columns, _, missing = _job(raw)
    keys = ", ".join(c.key for c in columns)
    first: set[bytes] = set()
    out = []
    for row, *cells in _fetch(_connect(), f"SELECT _row, {keys} FROM {_parquet(raw['source'])} ORDER BY _row"):
        # Python's own hash() has only 32 bits in the browser version, where different rows would look the same.
        mark = blake2b(repr([values.base(c, missing) for c in cells]).encode("utf-8", "surrogatepass"), digest_size=16).digest()
        if mark in first:
            out.append(row)
        else:
            first.add(mark)
    return out


def _check_file(raw: dict[str, Any]) -> tuple[str, str]:
    """Read the original file again with Python's own reader and compare it with the source table."""
    reading = Reading.model_validate(raw["reading"])
    if not reading.delimiter or not reading.encoding:
        return "not_checked", "This kind of file has one reader, so the reading step can't be compared with a second one."
    width = len(reading.headers) - reading.extra
    rows = text_rows(Path(raw["original"]), reading.encoding, reading.delimiter)
    for _ in range(reading.skip):
        next(rows)
    count = 0
    cells = ", ".join(f"c{i}" for i in range(width))
    for count, (row, *stored) in enumerate(_fetch(_connect(), f"SELECT _row, {cells} FROM {_parquet(raw['source'])} ORDER BY _row"), 1):
        original = next(rows, None)
        if original is None or row != count:
            return "different", f"The file has fewer rows than the source table, which has row {count:,}."
        original = original[:width]
        if [c or None for c in original] + [None] * (width - len(original)) != stored:
            return "different", f"Row {count:,} of the file was read differently the second time."
    if next(rows, None) is not None:
        return "different", f"The file has more rows than the {count:,} in the source table."
    return "matched", f"All {count:,} rows were read twice, by two different readers, with the same result."


def check(raw: dict[str, Any]) -> Check:
    started = time.time()
    columns, rules, _ = _job(raw)
    con = _connect()
    kept = [c for c in columns if c.keep]
    types = final_types(rules, columns)
    custom = [r for r in rules if r.kind == "custom"]
    actual = {r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM {_parquet(raw['clean'])}").fetchall()}
    out = Check(status="matched")
    for want, sql_type in [("_row", "BIGINT"), *((c.name, types[c.key]) for c in kept)]:
        if want not in actual:
            out.problems.append(f'The column "{want}" is missing.')
        elif actual[want] != sql_type:
            out.problems.append(f'The column "{want}" is {actual[want]} but should be {sql_type}.')
    out.problems += [f'The new column "{r.name}" is missing.' for r in custom if r.name not in actual]
    extra = set(actual) - {"_row", *(c.name for c in kept), *(r.name for r in custom)}
    out.problems += [f'There is an unexpected column "{n}".' for n in sorted(extra)]
    if out.problems:
        out.status, out.seconds = "different", round(time.time() - started, 1)
        return out

    needed = [r.column for r in rules if r.kind == "need"]
    small = IN_BROWSER or os.path.getsize(raw["source"]) < 3_000_000
    pool = None if small else multiprocessing.get_context("spawn").Pool(PROCESSES)
    try:
        run = pool.apply_async if pool else lambda f, a: _Done(f(*a))
        file_job = run(_check_file, (raw,)) if raw.get("original") else None
        copies = run(_duplicate_rows, (raw,)) if any(r.kind == "duplicates" for r in rules) else None
        blanks = {key: run(_blank_rows, (raw, key)) for key in needed}
        checks = [run(_check_column, (raw, c.key)) for c in kept]

        expected = {r[0] for r in con.execute(f"SELECT _row FROM {_parquet(raw['source'])}").fetchall()}
        rows = len(expected)
        if copies:
            removed = copies.get()
            out.removed_duplicates = len(removed)
            expected.difference_update(removed)
        for key, job in blanks.items():
            gone = expected.intersection(job.get())
            out.removed_blank[next(c.name for c in kept if c.key == key)] = len(gone)
            expected -= gone
        got = [r[0] for r in con.execute(f"SELECT _row FROM {_parquet(raw['clean'])}").fetchall()]
        out.rows_source, out.rows_clean = rows, len(got)
        if len(set(got)) != len(got):
            out.problems.append("Some source rows appear more than once.")
        if set(got) != expected:
            lost, extra_rows = sorted(expected - set(got)), sorted(set(got) - expected)
            if lost:
                out.problems.append(f"{len(lost):,} rows are missing that should be there, such as row {lost[0]:,}.")
            if extra_rows:
                out.problems.append(f"{len(extra_rows):,} rows should have been left out, such as row {extra_rows[0]:,}.")
        out.columns = [ColumnCheck.model_validate(c.get()) for c in checks]
        if file_job:
            out.file_status, out.file_detail = file_job.get()
    finally:
        if pool:
            pool.terminate()
    out.columns += [ColumnCheck(key="", name=r.name, status="not_checked") for r in custom]
    out.problems += [f'"{c.name}" has {c.wrong:,} wrong value{"s" if c.wrong > 1 else ""}.' for c in out.columns if c.wrong]
    if out.file_status == "different":
        out.problems.append(out.file_detail)
    out.cells = len(got) * len(kept)
    out.status = "different" if out.problems else "matched"
    out.seconds = round(time.time() - started, 1)
    return out


class _Done:
    def __init__(self, value: Any) -> None:
        self.value = value

    def get(self) -> Any:
        return self.value


def run_check(raw: dict[str, Any], folder: Path) -> Check:
    """Run the check as a separate process, so a big file doesn't freeze the app."""
    if IN_BROWSER:
        return check(raw)
    folder.mkdir(parents=True, exist_ok=True)
    job, result = folder / "check_job.json", folder / "check.json"
    result.unlink(missing_ok=True)
    job.write_text(json.dumps(raw), encoding="utf-8")
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-m", "app.studio.check", str(job), str(result)], cwd=root, env=child_env(), capture_output=True, text=True, timeout=1800)
    if done.returncode or not result.exists():
        raise RuntimeError("The check stopped: " + (done.stderr.strip().splitlines() or ["unknown error"])[-1][:300])
    return Check.model_validate_json(result.read_text(encoding="utf-8"))


if __name__ == "__main__":
    Path(sys.argv[2]).write_text(check(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))).model_dump_json(), encoding="utf-8")
