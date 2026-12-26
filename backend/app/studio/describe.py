"""Describes every column of an uploaded file by reading all of its rows. No AI is involved."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Literal, Optional

import duckdb
from pydantic import BaseModel, Field

from app.intake.sample import PRIVATE_HEADER, mask
from app.studio.builtin import date_sql, number_sql, trimmed_sql
from app.studio.reading import sql_text
from app.studio.values import CODES, DATE_FORMATS, date, number, swapped

Kind = Literal["empty", "number", "date", "yes_no", "category", "text"]
MISSING = ("null", "n/a", "#n/a", "nan", "-", "--")  # never a real answer
UNCLEAR = ("na", "none", "unknown", "?", "nil", "tbc", "tba")  # only gaps in number and date columns
MOSTLY = 0.8
YES_NO = (("yes", "no"), ("y", "n"), ("true", "false"), ("t", "f"))
CODE_HEADER = re.compile(r"(^|[ _.#-])(id|ids|code|zip|post ?code|postal|phone|mobile|fax|account|acct|sku|barcode|ean|upc|iban|bsb|abn|ssn|tfn|number|no|ref|reference|serial)([ _.#-]|$)", re.I)
MORE_PRIVATE = re.compile(r"\b(patient|driver|assignee|candidate|manager|author|owner|respondent|student|member|user ?name|ip ?address|iban|bsb|account ?(number|no)|date of birth|signature|contact)\b", re.I)
MONEY = re.compile(r"revenue|sales|amount|price|cost|total|spend|budget|salary|wage|\bpay\b|fee|profit|income|expense|balance|debit|credit|tax|gst|vat|value|charge|refund|discount amount", re.I)
EMAIL = r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}"


class Column(BaseModel):
    key: str  # c0, c1...
    header: str  # as in the file
    kind: Kind
    filled: int
    missing: int
    distinct: int
    unreadable: int = 0  # filled values that don't fit the kind
    decimal: str = "."
    unsure_decimal: bool = False  # 1.234 could be 1234 or 1.234, and nothing in the column says which
    whole: bool = False
    percent: bool = False
    symbol: str = ""  # a currency symbol seen in the values
    formats: list[str] = Field(default_factory=list)
    ambiguous: bool = False  # every date also reads with day and month swapped
    low: Optional[str] = None
    high: Optional[str] = None
    average: Optional[float] = None
    negatives: int = 0
    common: list[tuple[str, int]] = Field(default_factory=list)
    private: bool = False
    code: bool = False  # digits that name something, such as a postcode
    notes: list[str] = Field(default_factory=list)


class Description(BaseModel):
    row_count: int
    duplicates: int
    columns: list[Column]


class SampleRow(BaseModel):
    row: int
    why: str
    values: dict[str, Optional[str]]  # column key -> text, masked where private


class Sample(BaseModel):
    seed: int
    rows: list[SampleRow]


def words(header: str) -> str:
    """orderDate and order_date both become "order date"."""
    return " ".join(re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", header).replace("_", " ").replace(".", " ").split())


def nice_name(header: str) -> str:
    text = words(header)
    if text.isupper() and len(text) > 4 or "_" in header and text.isupper():
        text = text.lower()
    return text[:1].upper() + text[1:] if text else header


def open_source(path: Path) -> Any:
    """`src`: the uploaded text with outer spaces removed and obvious gaps blank."""
    con = duckdb.connect()
    con.execute("SET memory_limit='4GB'")
    fields = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({sql_text(path)})").fetchall()]
    cells = ", ".join(f"{trimmed_sql(c, MISSING)} AS {c}" for c in fields if c != "_row")
    con.execute(f"CREATE VIEW raw AS SELECT * FROM read_parquet({sql_text(path)})")
    con.execute(f"CREATE VIEW src AS SELECT _row, {cells} FROM raw")
    return con


def _count_values(con: Any, key: str) -> None:
    """`vals`: each different value of one column (v) and how often it appears (n). Much smaller than the file."""
    con.execute(f"""CREATE OR REPLACE TEMP TABLE vals AS SELECT {trimmed_sql('u', MISSING)} AS v, CAST(sum(k) AS BIGINT) AS n
                    FROM (SELECT {key} AS u, count(*) AS k FROM raw GROUP BY 1) GROUP BY 1""")


def _best_formats(times: dict[str, int]) -> tuple[list[str], float]:
    """The date formats that together read the values, most useful first, and the share of rows they read."""
    reads = {f: {v for v in times if date(v, (f,))} for f in DATE_FORMATS}
    chosen: list[str] = []
    done: set[str] = set()
    while True:
        fits = [f for f in DATE_FORMATS if f not in chosen and swapped(f) not in chosen]
        best = max(fits, key=lambda f: len(reads[f] - done))
        if len(reads[best] - done) < max(1, 0.02 * len(times)):
            return chosen, sum(times[v] for v in done) / sum(times.values())
        chosen.append(best)
        done |= reads[best]


def _measure(con: Any, col: Column) -> None:
    good, whole, low, high, average, below = con.execute(
        f"""SELECT coalesce(sum(n), 0)::BIGINT, coalesce(sum(n) FILTER (WHERE x = floor(x)), 0)::BIGINT, min(x), max(x), sum(x * n) / sum(n),
                   coalesce(sum(n) FILTER (WHERE x < 0), 0)::BIGINT
            FROM (SELECT {number_sql('v', col.decimal)} AS x, n FROM vals) WHERE x IS NOT NULL"""
    ).fetchone()
    col.unreadable, col.negatives, col.average = col.filled - good, below, average
    col.low, col.high = f"{low:.15g}", f"{high:.15g}"
    col.whole = whole == good and abs(high) < 2**53 and abs(low) < 2**53


def _settle_decimals(con: Any, columns: list[Column], european: bool) -> None:
    """Read 1.234 the way the rest of the file writes numbers. Without a clue, the user is asked."""
    sure = {c.decimal for c in columns if c.kind == "number" and not c.unsure_decimal and (c.decimal == "," or not c.whole)}
    for col in columns:
        if col.kind != "number" or not col.unsure_decimal:
            continue
        if sure == {","} or (not sure and european):
            col.decimal, col.unsure_decimal = ",", False
            _count_values(con, col.key)
            _measure(con, col)
            col.notes.append("A point is read as a thousands mark, like in the rest of the file")
        elif sure == {"."}:
            col.unsure_decimal = False
        else:
            col.notes.append("A point could be a decimal point or a thousands mark")


def _column(con: Any, key: str, header: str, rows: int) -> Column:
    _count_values(con, key)
    filled, distinct, emails, zeros = con.execute(
        f"""SELECT coalesce(sum(n), 0)::BIGINT, count(*), count(*) FILTER (WHERE contains(v, '@') AND regexp_full_match(v, {sql_text(EMAIL)})),
                   count(*) FILTER (WHERE v[1] = '0' AND regexp_full_match(v, '0[0-9]+')) FROM vals WHERE v IS NOT NULL"""
    ).fetchone()
    col = Column(key=key, header=header, kind="empty", filled=filled, missing=rows - filled, distinct=distinct)
    if not filled:
        return col
    col.common = con.execute("SELECT v, n FROM vals WHERE v IS NOT NULL ORDER BY n DESC, v LIMIT 30").fetchall()
    # Each value counts as often as it appears, so a few odd entries can't outvote a column of ratings.
    counted = con.execute("SELECT v, n FROM vals WHERE v IS NOT NULL ORDER BY hash(v), v LIMIT 1500").fetchall()
    times = {v: n for v, n in counted if v.lower() not in UNCLEAR} or dict(counted)
    plain, weight = list(times), sum(times.values())
    title = words(header)
    numeric = {d: sum(n for v, n in times.items() if number(v, d) is not None) / weight for d in ".,"}
    # 1,234 and 1.234 read both ways, so only a clear win for the comma counts as European.
    col.decimal = "," if numeric[","] > numeric["."] else "."
    pointed = [v for v in plain if "." in v and number(v, ".") is not None]
    if pointed and col.decimal == "." and all(re.fullmatch(r"[^0-9]*[1-9][0-9]{0,2}(\.[0-9]{3})+[^0-9]*", v) for v in pointed):
        col.unsure_decimal = not any("," in v and number(v, ".") is not None for v in plain)
    formats, share = _best_formats(times)
    digits_only = sum(n for v, n in times.items() if v.isdigit()) > 0.97 * weight
    if digits_only and share and not re.search(r"date|day|\bdt\b|time", title, re.I):
        share = 0  # 20240131 is only a date if the heading says so
    longest_digits = max((len(re.sub(r"\D", "", v)) for v in plain if re.fullmatch(r"[0-9]+", v)), default=0)
    col.code = bool(zeros or longest_digits > 15 or CODE_HEADER.search(title) and (digits_only and distinct > 1))
    lower = {v.lower() for v in plain}

    if any(lower <= set(pair) and (len(lower) == 2 or filled > 3) for pair in YES_NO) or (
        lower == {"0", "1"} and re.search(r"^(is|has|was)\b|flag|\?$", title, re.I)
    ):
        col.kind = "yes_no"
    elif share >= MOSTLY:
        col.kind, col.formats = "date", formats
        parsed = date_sql("v", formats)
        good, low, high = con.execute(f"SELECT coalesce(sum(n), 0)::BIGINT, min(d)::VARCHAR, max(d)::VARCHAR FROM (SELECT {parsed} d, n FROM vals) WHERE d IS NOT NULL").fetchone()
        col.unreadable, col.low, col.high = filled - good, low, high
        other = swapped(formats[0])
        if other:
            both = con.execute(f"SELECT count({date_sql('v', [formats[0]])}), count({date_sql('v', [other])}) FROM vals").fetchone()
            col.ambiguous = both[0] == both[1]
            if not col.ambiguous and both[1] > both[0]:
                col.formats = [other if f == formats[0] else f for f in formats]
    elif numeric[col.decimal] >= MOSTLY and not col.code:
        col.kind = "number"
        _measure(con, col)
        col.percent = sum("%" in v for v in plain) > len(plain) / 2
        symbols = Counter(s for v in plain for s in "$€£¥₹" if s in v)
        col.symbol = symbols.most_common(1)[0][0] if symbols else ""
        codes = {c for v in plain for c in CODES if v.upper().startswith(c) or v.upper().endswith(c)}
        if len(set(symbols) | codes) > 1:
            col.notes.append(f"Mixes currencies ({', '.join(sorted(set(symbols) | codes))}), so totals would be wrong")
            col.symbol = ""
    else:
        col.kind = "category" if distinct <= 50 or (distinct <= 1000 and distinct < filled * 0.05) else "text"

    unique = distinct > 50 and distinct > filled * 0.2
    col.private = bool(
        PRIVATE_HEADER.search(title) or MORE_PRIVATE.search(title) or emails
        or (col.kind == "text" and unique) or (col.code and unique)
        or (col.kind == "number" and col.whole and distinct > 50 and distinct > filled * 0.98 and not MONEY.search(title))
    )
    if col.ambiguous:
        col.notes.append("Every date could be day first or month first")
    if col.missing:
        col.notes.append(f"{col.missing / rows:.1%} blank" if col.missing / rows >= 0.001 else f"{col.missing:,} blank")
    if distinct == 1 and not col.missing:
        col.notes.append("The same value in every row")
    if zeros:
        col.notes.append("Kept as text, because some values start with a zero")
    if col.kind == "number" and col.negatives and (col.average or 0) > 0 and col.negatives < filled * 0.05:
        col.notes.append(f"{col.negatives:,} negative value{'s' if col.negatives > 1 else ''}")
    return col


def describe(path: Path, headers: list[str], european: bool = False) -> Description:
    con = open_source(path)
    try:
        rows = int(con.execute("SELECT count(*) FROM src").fetchone()[0])
        columns = [_column(con, f"c{i}", h, rows) for i, h in enumerate(headers)]
        _settle_decimals(con, columns, european)
        for c in columns:
            if c.unreadable:
                c.notes.insert(0, f"{c.unreadable:,} value{'s' if c.unreadable > 1 else ''} can't be read as a {c.kind}")
        every = ", ".join(f"c{i}" for i in range(len(headers)))
        kept = con.execute(f"SELECT count(*) FROM (SELECT DISTINCT hash({every}) FROM src)").fetchone()[0]
        return Description(row_count=rows, duplicates=rows - kept, columns=columns)
    finally:
        con.close()


def take_sample(path: Path, columns: list[Column], seed: int, size: int = 200) -> Sample:
    """Rows picked by a random seed, plus up to half chosen because they show a problem or a rare value."""
    con = open_source(path)
    try:
        picks: dict[int, str] = {}

        def pick(where: str, why: str, limit: int, order: str = "") -> None:
            if len(picks) >= size // 2:
                return
            order = order or f"hash(_row, {int(seed)})"
            for (row,) in con.execute(f"SELECT _row FROM src WHERE {where} ORDER BY {order}, _row LIMIT {limit}").fetchall():
                if row in picks or len(picks) < size // 2:
                    picks.setdefault(row, why)

        for c in columns:
            if c.unreadable:
                parsed = date_sql(c.key, c.formats) if c.kind == "date" else number_sql(c.key, c.decimal)
                pick(f"{c.key} IS NOT NULL AND ({parsed}) IS NULL", f"unreadable {c.header}", 3)
        for c in columns:
            if c.missing and c.filled:
                pick(f"{c.key} IS NULL", f"blank {c.header}", 1)
        for c in columns:
            if c.kind == "category" and c.distinct <= 50 and len(picks) < size // 2:
                rows = con.execute(f"SELECT arg_min(_row, hash(_row, {int(seed)})) FROM raw WHERE {c.key} IS NOT NULL GROUP BY {c.key} ORDER BY count(*), 1 LIMIT 100").fetchall()
                for (row,) in rows:
                    if row in picks or len(picks) < size // 2:
                        picks.setdefault(row, f"covers each {c.header}")
        for (row,) in con.execute(f"SELECT _row FROM src ORDER BY hash(_row, {int(seed)}), _row LIMIT {int(size)}").fetchall():
            if len(picks) < size:
                picks.setdefault(row, "random")
        ids = ", ".join(str(int(r)) for r in picks)
        hidden = {c.key for c in columns if c.private}
        keys = [c.key for c in columns]
        out = []
        for row, *cells in con.execute(f"SELECT _row, {', '.join(keys)} FROM src WHERE _row IN ({ids}) ORDER BY _row").fetchall():
            out.append(SampleRow(row=row, why=picks[row], values={k: mask(v) if k in hidden else v for k, v in zip(keys, cells)}))
        return Sample(seed=seed, rows=out)
    finally:
        con.close()
