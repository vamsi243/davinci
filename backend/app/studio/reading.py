"""Opens an uploaded file of any supported kind as a table of plain text.

Nothing is converted, because guessing types hides problems ("$1,200", 03/04/2026, 00123). The table
is saved as source.parquet with columns c0, c1... and `_row`, the row's position in the file.
"""

from __future__ import annotations

import codecs
import csv
import re
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional
from xml.etree import ElementTree

import duckdb
from pydantic import BaseModel, Field

from app.studio.values import DATE_FORMATS, SPACES, date, number

TEXT_KINDS = (".csv", ".tsv", ".txt")
KINDS = (*TEXT_KINDS, ".xlsx", ".json", ".jsonl", ".ndjson", ".parquet")
csv.field_size_limit(10_000_000)


class ReadingError(Exception):
    """Something the user can act on."""


class Reading(BaseModel):
    headers: list[str]
    row_count: int
    notes: list[str] = Field(default_factory=list)
    # How a text file was split, so the check can read it again in its own way.
    encoding: Optional[str] = None
    delimiter: Optional[str] = None
    skip: int = 0  # non-empty lines before the first row of data
    extra: bool = False  # the last column holds cells beyond the header


def sql_text(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def sql_name(value: object) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def unique_names(names: Iterable[str]) -> list[str]:
    """Fill blank names and number repeats. DuckDB ignores case, so "Date" and "date" clash."""
    out: list[str] = []
    used: set[str] = {"_row"}
    for i, raw in enumerate(names, 1):
        name = " ".join(str(raw or "").strip(SPACES).split())[:100] or f"Column {i}"
        candidate, n = name, 2
        while candidate.lower() in used:
            candidate, n = f"{name} {n}", n + 1
        used.add(candidate.lower())
        out.append(candidate)
    return out


def _encoding(path: Path) -> str:
    with path.open("rb") as f:
        start = f.read(4)
        if start.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return "utf-16"
        if b"\x00" in start:
            raise ReadingError("This doesn't look like a text file.")
        f.seek(0)
        decoder = codecs.getincrementaldecoder("utf-8")()
        try:
            while True:
                chunk = f.read(1 << 20)
                decoder.decode(chunk, final=not chunk)
                if not chunk:
                    return "utf-8-sig"
        except UnicodeDecodeError:
            return "cp1252"  # older Excel exports


def text_rows(path: Path, encoding: str, delimiter: str) -> Iterator[list[str]]:
    """Every non-empty row of a text file, split by Python's own reader."""
    with path.open(encoding=encoding, errors="replace", newline="") as f:
        for row in csv.reader(f, delimiter=delimiter):
            if any(cell.strip(SPACES) for cell in row):
                yield row


def _head(rows: Iterable[list[str]], n: int = 200) -> list[list[str]]:
    out = []
    for row in rows:
        out.append(row)
        if len(out) == n:
            break
    return out


def _delimiter(path: Path, encoding: str) -> str:
    """The separator that splits most lines into the same number of cells, preferring more cells."""

    def score(delimiter: str) -> tuple[float, int]:
        try:
            widths = [len(r) for r in _head(text_rows(path, encoding, delimiter))]
        except csv.Error:
            return (0, 0)
        usual = max(set(widths), key=lambda w: (widths.count(w), w)) if widths else 0
        return (widths.count(usual) / len(widths) if usual > 1 else 0, usual)

    best = max((",", ";", "\t", "|"), key=score)
    return best if score(best)[0] > 0.5 else ","


def _looks_like_data(cell: str) -> bool:
    if re.fullmatch(r"(19|20)\d\d", cell):  # a year is often a column heading
        return False
    return number(cell) is not None or date(cell, DATE_FORMATS) is not None


def find_header(rows: list[list[str]]) -> tuple[int, bool]:
    """(index of the first real row, whether that row holds the headings)."""
    if not rows:
        raise ReadingError("This file is empty.")
    filled = [sum(bool(c.strip(SPACES)) for c in r) for r in rows]
    usual = max(set(filled), key=lambda w: (filled.count(w), w))
    start = next(i for i, n in enumerate(filled) if n >= max(1, usual * 0.6))
    cells = [c.strip(SPACES) for c in rows[start] if c.strip(SPACES)]
    data_like = sum(_looks_like_data(c) for c in cells)
    return start, data_like == 0 or data_like < len(cells) * 0.3


def _copy(con: Any, reader: str, columns: list[str], out: Path) -> int:
    cells = ", ".join(f"nullif(CAST({c} AS VARCHAR), '') AS c{i}" for i, c in enumerate(columns))
    some = " OR ".join(f"trim(CAST({c} AS VARCHAR), {sql_text(SPACES)}) <> ''" for c in columns)  # completely blank rows don't count
    con.execute(f"COPY (SELECT row_number() OVER () AS _row, {cells} FROM (SELECT * FROM {reader}) WHERE {some}) TO {sql_text(out)} (FORMAT parquet)")
    return int(con.execute(f"SELECT count(*) FROM read_parquet({sql_text(out)})").fetchone()[0])


def _csv_reader(path: Path, delimiter: str, skip: int, width: int) -> str:
    columns = ", ".join(f"'c{i}': 'VARCHAR'" for i in range(width))
    return (
        f"read_csv({sql_text(path)}, columns={{{columns}}}, auto_detect=false, header=false, skip={skip}, "
        f"delim={sql_text(delimiter)}, quote='\"', escape='\"', max_line_size=10000000)"
    )


def _read_rows(con: Any, rows: Iterator[list[str]], out: Path, folder: Path, name: str) -> Reading:
    """The careful way: Python splits the file, so uneven rows are kept instead of refused."""
    head = _head(rows)
    start, has_header = find_header(head)
    width = max(len(r) for r in head[start:])
    header = head[start] if has_header else []
    while has_header and width > len(header) and sum(len(r) > len(header) for r in head) < len(head) / 2:
        width = len(header)
    headers = [*header, *[""] * (width - len(header))][:width]
    short = long = 0
    even = folder / "even.csv"
    with even.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, quoting=csv.QUOTE_ALL)

        def write(row: list[str]) -> None:
            nonlocal short, long
            extra = [c for c in row[width:] if c.strip(SPACES)]
            short += len(row) < width
            long += bool(extra)
            writer.writerow([*row[:width], *[""] * (width - len(row)), " | ".join(extra)])

        for row in head[start + has_header:]:
            write(row)
        for row in rows:
            write(row)
    count = _copy(con, _csv_reader(even, ",", 0, width + 1), [f"c{i}" for i in range(width + bool(long))], out)
    notes = _header_notes(start, has_header)
    if short:
        notes.append(f"{short:,} row{'s have' if short > 1 else ' has'} fewer cells than the header. The missing ones are blank.")
    if long:
        headers.append("Extra cells")
        notes.append(f"{long:,} row{'s have' if long > 1 else ' has'} more cells than the header. They are kept in \"Extra cells\".")
    return Reading(headers=unique_names(headers), row_count=count, notes=notes, skip=start + has_header, extra=bool(long))


def _header_notes(start: int, has_header: bool) -> list[str]:
    notes = []
    if start:
        notes.append(f"Skipped {start} line{'s' if start > 1 else ''} above the table.")
    if not has_header:
        notes.append("This file has no column headings, so the columns are numbered.")
    return notes


def _read_text(con: Any, path: Path, out: Path, folder: Path) -> Reading:
    encoding = _encoding(path)
    delimiter = _delimiter(path, encoding)
    head = _head(text_rows(path, encoding, delimiter))
    start, has_header = find_header(head)
    width = len(head[start])
    reading = None
    # The quick way only suits tidy files. DuckDB refuses uneven rows, and then Python takes over.
    if encoding == "utf-8-sig" and width > 1 and all(len(r) == width for r in head[start:]):
        with path.open("rb") as f:
            lines = 0
            seen = 0
            while seen < start + has_header:  # blank lines above the data also have to be skipped
                line = f.readline()
                lines += 1
                seen += bool(line.strip(b" \t\r\n,;|\xef\xbb\xbf"))
        tidy_top = not any("\n" in c for r in head[: start + has_header] for c in r)
        try:
            if tidy_top:
                count = _copy(con, _csv_reader(path, delimiter, lines, width), [f"c{i}" for i in range(width)], out)
                headers = unique_names(head[start] if has_header else [""] * width)
                reading = Reading(headers=headers, row_count=count, notes=_header_notes(start, has_header), skip=start + has_header)
        except duckdb.Error:
            pass
    if reading is None:
        reading = _read_rows(con, text_rows(path, encoding, delimiter), out, folder, path.name)
    reading.encoding, reading.delimiter = encoding, delimiter
    return reading


_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _xlsx_rows(path: Path, notes: list[str]) -> Iterator[list[str]]:
    """The first visible sheet of an Excel workbook, as it would be typed. Formulas give their saved results."""
    try:
        book = zipfile.ZipFile(path)
        tree = ElementTree.fromstring(book.read("xl/workbook.xml"))
        links = {r.get("Id"): r.get("Target", "") for r in ElementTree.fromstring(book.read("xl/_rels/workbook.xml.rels"))}
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise ReadingError("This Excel file couldn't be opened. Is it password-protected?") from exc
    sheets = [s for s in tree.iter(f"{_X}sheet") if s.get("state") in (None, "visible")]
    if not sheets:
        raise ReadingError("This Excel file has no visible sheets.")
    if len(sheets) > 1:
        notes.append(f"Only the first sheet, \"{sheets[0].get('name')}\", was read. This workbook has {len(sheets)}.")
    props = tree.find(f"{_X}workbookPr")
    epoch = datetime(1904, 1, 1) if props is not None and props.get("date1904") in ("1", "true") else datetime(1899, 12, 30)

    shared: list[str] = []
    if "xl/sharedStrings.xml" in book.namelist():
        for _, el in ElementTree.iterparse(book.open("xl/sharedStrings.xml")):
            if el.tag == f"{_X}si":
                runs = [t for t in el.findall(f"{_X}t")] + [t for r in el.findall(f"{_X}r") for t in r.findall(f"{_X}t")]
                shared.append("".join(t.text or "" for t in runs))
                el.clear()
    date_styles = set()
    if "xl/styles.xml" in book.namelist():
        styles = ElementTree.fromstring(book.read("xl/styles.xml"))
        custom = {n.get("numFmtId"): n.get("formatCode", "") for n in styles.iter(f"{_X}numFmt")}
        for i, xf in enumerate(styles.findall(f"{_X}cellXfs/{_X}xf")):
            id_ = xf.get("numFmtId", "0")
            code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", custom.get(id_, "")).lower()
            if id_ in {str(n) for n in (*range(14, 23), 45, 46, 47)} or re.search(r"[dy]|h+:|m+/", code):
                date_styles.add(i)

    def value(cell: Any) -> str:
        kind = cell.get("t")
        if kind == "inlineStr":
            return "".join(t.text or "" for t in cell.iter(f"{_X}t"))
        raw = cell.findtext(f"{_X}v")
        if raw is None or kind == "e":  # "e" is an error such as #N/A
            return ""
        if kind == "s":
            return shared[int(raw)]
        if kind == "b":
            return "TRUE" if raw == "1" else "FALSE"
        if kind in ("str", "d"):
            return raw
        n = float(raw)
        if int(cell.get("s", 0)) in date_styles and 1 <= n < 2_958_466:
            moment = epoch + timedelta(seconds=round(n * 86400))
            return moment.strftime("%Y-%m-%d" if n == int(n) else "%Y-%m-%d %H:%M:%S")
        return str(int(n)) if n == int(n) and abs(n) < 1e15 else repr(n)

    target = links.get(sheets[0].get(f"{_R}id"), "worksheets/sheet1.xml")
    for _, el in ElementTree.iterparse(book.open(target.lstrip("/") if target.startswith("/") else f"xl/{target}")):
        if el.tag != f"{_X}row":
            continue
        row: list[str] = []
        for cell in el.findall(f"{_X}c"):
            letters = re.match(r"[A-Z]+", cell.get("r", ""))
            at = len(row)
            if letters:
                at = 0
                for ch in letters.group():
                    at = at * 26 + ord(ch) - 64
                at -= 1
            row += [""] * (at - len(row))
            row.append(value(cell))
        el.clear()
        if any(c.strip(SPACES) for c in row):
            yield row


def read_file(path: Path, out: Path) -> Reading:
    """Save the file as text in `out` and say how it was read."""
    kind = path.suffix.lower()
    if kind == ".xls":
        raise ReadingError("This is an old Excel format. Open it in Excel and save it as .xlsx.")
    if kind not in KINDS:
        raise ReadingError(f"Files ending in {kind or 'nothing'} aren't supported. Use {', '.join(KINDS)}.")
    with tempfile.TemporaryDirectory(prefix="davinci_") as tmp:
        con = duckdb.connect()
        con.execute(f"SET temp_directory={sql_text(tmp)}")
        try:
            if kind in TEXT_KINDS:
                reading = _read_text(con, path, out, Path(tmp))
            elif kind == ".xlsx":
                notes: list[str] = []
                reading = _read_rows(con, _xlsx_rows(path, notes), out, Path(tmp), path.name)
                reading.notes = notes + reading.notes
            else:
                table = f"read_{'parquet' if kind == '.parquet' else 'json_auto'}({sql_text(path)})"
                headers = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {table}").fetchall()]
                count = _copy(con, table, [sql_name(h) for h in headers], out)
                reading = Reading(headers=unique_names(headers), row_count=count)
        except duckdb.Error as exc:
            raise ReadingError(f"This file couldn't be read: {str(exc).splitlines()[0][:200]}") from exc
        finally:
            con.close()
    if not reading.row_count:
        raise ReadingError("This file has headings but no rows.")
    return reading
