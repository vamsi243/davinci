"""Report requests: what can be asked, what it says in plain English, and the second calculation.

A Query fully decides the report table. The code that builds the table (by AI or by report_code
below) uses SQL. recalculate() works the same request out in plain Python, and the two are compared.
Titles, readings and summaries are written here, so no wording or figure comes from the AI.
"""

from __future__ import annotations

import bisect
import math
import re
import statistics
from collections import defaultdict
from datetime import date as Date
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Literal, Optional, Union

import duckdb
from pydantic import BaseModel, ConfigDict, Field

from app.studio.builtin import name as sql_name
from app.studio.builtin import quote

Op = Literal["count", "count_distinct", "sum", "average", "median", "min", "max", "percent_yes", "ratio"]
Bucket = Literal["day", "week", "month", "quarter", "year", "weekday", "hour"]
FilterOp = Literal["is", "is_not", "above", "at_least", "below", "at_most", "from", "until", "contains", "blank", "not_blank"]
ChartType = Literal["bar", "column", "line", "area", "table"]
Colour = Literal["blue", "green", "violet", "orange", "magenta"]

NOT_GIVEN = "Not given"
MAX_SERIES = 8
MAX_POINTS = 2000  # groups times series
NUMBERS = ("DOUBLE", "BIGINT")
DATES = ("DATE", "TIMESTAMP")
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class QueryError(ValueError):
    """The request can't be done as asked, and why."""


class Measure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Op
    column: Optional[str] = Field(None, description="Clean column name. Leave out only for count.")
    per: Optional[str] = Field(None, description="Only for ratio: total of `column` divided by total of `per`.")


class Group(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str
    bucket: Optional[Bucket] = Field(None, description="Only for dates. hour needs a time of day.")
    edges: list[float] = Field(default_factory=list, description="Only for numbers: where one band ends and the next begins, lowest first.")


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str
    op: FilterOp
    values: list[Union[float, str]] = Field(default_factory=list, description="Dates as YYYY-MM-DD, yes/no columns as Yes or No.")


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    measure: Measure
    by: list[Group] = Field(default_factory=list, max_length=2)
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    top: Optional[int] = Field(None, ge=1, le=50, description="Show only the first N groups.")
    order: Literal["largest", "smallest", "name"] = "largest"


class Look(BaseModel):
    title: str = Field("", max_length=200)
    comment: str = Field("", max_length=4000)
    chart_type: ChartType = "bar"
    colour: Colour = "blue"


class Point(BaseModel):
    label: str
    series: Optional[str] = None
    value: Optional[float]
    rows: Optional[int] = None


class Result(BaseModel):
    points: list[Point]
    total: Optional[float] = None
    groups: int = 0  # before "top" cut the list
    rows_used: Optional[int] = None
    rows_blank: int = 0  # matched the filters, but the measured column was blank


class StudioReport(BaseModel):
    id: str
    created: str
    query: Optional[Query] = None  # None when the request didn't fit a Query
    described: str = ""  # the AI's own description, only for reports without a Query
    reading: str
    measure: str
    symbol: str = ""
    percent: bool = False
    over_time: bool = False
    natural: bool = False  # the groups have a fixed order
    summary: str = ""
    result: Result
    status: Literal["matched", "not_checked"]
    detail: str
    code: str
    by: Literal["ai", "python"]
    stale: bool = False  # made from an earlier clean table
    doubted: bool = False  # the figures are right, but a second AI thinks they may not answer the question
    look: Look


class ColumnInfo(BaseModel):
    name: str
    type: str
    symbol: str = ""
    percent: bool = False
    private: bool = False
    distinct: int = 0
    low: Optional[str] = None
    high: Optional[str] = None
    common: list[str] = Field(default_factory=list)


Columns = dict[str, ColumnInfo]


# Checking and wording a request


def _find(columns: Columns, name: Optional[str]) -> ColumnInfo:
    if name in columns:
        return columns[name]
    close = next((c for c in columns.values() if name and c.name.lower() == name.lower()), None)
    if close:
        return close
    raise QueryError(f'There is no column "{name}". The columns are: {", ".join(columns)}.')


def check_query(query: Query, columns: Columns) -> Query:
    """The request with exact column names and any missing date bucket filled in, or a QueryError."""
    q = query.model_copy(deep=True)
    m = q.measure
    if m.op == "count":
        if m.column:
            raise QueryError("count counts rows and takes no column. Use a not_blank filter, or count_distinct.")
    else:
        col = _find(columns, m.column)
        m.column = col.name
        if m.op in ("sum", "average", "median", "min", "max", "ratio") and col.type not in NUMBERS:
            raise QueryError(f'"{col.name}" isn\'t a number column, so {m.op} doesn\'t work on it.')
        if m.op == "percent_yes" and col.type != "BOOLEAN":
            raise QueryError(f'"{col.name}" isn\'t a yes/no column.')
    if m.op == "ratio":
        per = _find(columns, m.per)
        m.per = per.name
        if per.type not in NUMBERS:
            raise QueryError(f'"{per.name}" isn\'t a number column.')
    elif m.per:
        raise QueryError("`per` only goes with ratio.")
    for g in q.by:
        col = _find(columns, g.column)
        g.column = col.name
        if g.bucket and col.type not in DATES:
            raise QueryError(f'"{col.name}" isn\'t a date column, so it can\'t be grouped by {g.bucket}.')
        if g.bucket == "hour" and col.type != "TIMESTAMP":
            raise QueryError(f'"{col.name}" has no time of day.')
        if g.edges and (col.type not in NUMBERS or g.edges != sorted(set(g.edges)) or not all(map(math.isfinite, g.edges))):
            raise QueryError("Bands need a number column and edges in rising order.")
        if col.type in DATES and not g.bucket:
            g.bucket = "month"
        if col.type in NUMBERS and not g.edges and col.distinct > 50:
            raise QueryError(f'"{col.name}" has {col.distinct:,} different values. Give edges to group it into bands.')
    if len(q.by) == 2 and (q.by[0].column, q.by[0].bucket) == (q.by[1].column, q.by[1].bucket):
        raise QueryError("The two groupings are the same.")
    if q.top and (not q.by or len(q.by) == 2):
        raise QueryError("top only works with exactly one grouping.")
    for f in q.filters:
        col = _find(columns, f.column)
        f.column = col.name
        count = {"blank": 0, "not_blank": 0, "is": None, "is_not": None}.get(f.op, 1)
        if (count is None and not f.values) or (count is not None and len(f.values) != count):
            raise QueryError(f"The filter {f.op} needs {'at least one value' if count is None else f'{count} value(s)'}.")
        if f.op in ("above", "at_least", "below", "at_most") and col.type not in NUMBERS:
            raise QueryError(f"{f.op} needs a number column.")
        if f.op in ("from", "until") and col.type not in DATES:
            raise QueryError(f"{f.op} needs a date column.")
        if f.op == "contains" and col.type != "VARCHAR":
            raise QueryError("contains needs a text column.")
        f.values = [_filter_value(v, col) for v in f.values]
        if f.op in ("is", "is_not") and col.type == "VARCHAR" and col.distinct <= len(col.common) and not col.private:
            exact = {c.lower(): c for c in col.common}
            unknown = [v for v in f.values if str(v).lower() not in exact]
            if unknown:
                raise QueryError(f'"{col.name}" never has the value "{unknown[0]}". Its values are: {", ".join(col.common[:30])}.')
            f.values = [exact[str(v).lower()] for v in f.values]
    return q


def _filter_value(value: Any, col: ColumnInfo) -> Union[float, str]:
    if col.type in NUMBERS:
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise QueryError(f'"{value}" isn\'t a number.') from exc
    if col.type in DATES:
        try:
            return Date.fromisoformat(str(value)).isoformat()
        except ValueError as exc:
            raise QueryError(f'"{value}" isn\'t a date. Write dates as YYYY-MM-DD.') from exc
    if col.type == "BOOLEAN":
        if str(value).lower() not in ("yes", "no"):
            raise QueryError("A yes/no column can only be Yes or No.")
        return str(value).capitalize()
    return f"{value:g}" if isinstance(value, float) else value


def _plain(v: Union[float, str]) -> str:
    return f"{v:,.10g}" if isinstance(v, float) else v


def measure_name(m: Measure) -> str:
    return {
        "count": "Number of rows",
        "count_distinct": f"Number of different {m.column}",
        "sum": f"Total {m.column}",
        "average": f"Average {m.column}",
        "median": f"Median {m.column}",
        "min": f"Lowest {m.column}",
        "max": f"Highest {m.column}",
        "percent_yes": f"{m.column}, % yes",
        "ratio": f"{m.column} per {m.per}",
    }[m.op]


def _group_name(g: Group) -> str:
    return f"{g.column} ({g.bucket})" if g.bucket else g.column


def _filter_words(f: Filter) -> str:
    listed = " or ".join(f'"{_plain(v)}"' for v in f.values)
    words = {"is": f"is {listed}", "is_not": f"is not {listed}", "contains": f"contains {listed}", "blank": "is blank", "not_blank": "is not blank"}
    if f.op in words:
        return f'"{f.column}" {words[f.op]}'
    link = {"above": "is above", "at_least": "is at least", "below": "is below", "at_most": "is at most", "from": "is on or after", "until": "is on or before"}[f.op]
    return f'"{f.column}" {link} {_plain(f.values[0])}'


def title(q: Query) -> str:
    text = measure_name(q.measure)
    if q.by:
        text += " by " + " and ".join(_group_name(g) for g in q.by)
    if q.top:
        text += f", {'top' if q.order == 'largest' else 'lowest' if q.order == 'smallest' else 'first'} {q.top}"
    return text


def reading(q: Query) -> str:
    """How the question was understood, so a person can spot a misunderstanding."""
    m = q.measure
    text = {
        "count": "Counts rows",
        "count_distinct": f'Counts how many different values "{m.column}" has',
        "sum": f'Adds up "{m.column}"',
        "average": f'Takes the average of "{m.column}"',
        "median": f'Takes the middle value (median) of "{m.column}"',
        "min": f'Finds the lowest "{m.column}"',
        "max": f'Finds the highest "{m.column}"',
        "percent_yes": f'Works out what share of "{m.column}" is yes, ignoring blanks',
        "ratio": f'Divides total "{m.column}" by total "{m.per}", using rows that have both',
    }[m.op]
    if q.by:
        text += " for each " + " and ".join(f'{g.bucket} of "{g.column}"' if g.bucket else f'{"band of " if g.edges else ""}"{g.column}"' for g in q.by)
    if q.filters:
        text += ", using only rows where " + " and ".join(_filter_words(f) for f in q.filters)
    if q.top:
        text += f". Shows the {q.top} {'highest' if q.order == 'largest' else 'lowest' if q.order == 'smallest' else 'first by name'}"
    return text + "."


# Building the table in SQL


def band_labels(edges: list[float]) -> list[str]:
    e = [f"{x:,.10g}" for x in edges]
    return [f"Under {e[0]}", *[f"{a} to under {b}" for a, b in zip(e, e[1:])], f"{e[-1]} or more"]


def group_sql(g: Group, sql_type: str) -> str:
    col = sql_name(g.column)
    if g.bucket == "weekday":
        text = f"dayname({col})"
    elif g.bucket == "hour":
        text = f"strftime({col}, '%H:00')"
    elif g.bucket:
        text = f"strftime(date_trunc('{g.bucket}', {col}), '%Y-%m-%d')"
    elif g.edges:
        labels = band_labels(g.edges)
        text = "CASE " + " ".join(f"WHEN {col} < {e!r} THEN {quote(t)}" for e, t in zip(g.edges, labels)) + f" WHEN {col} IS NOT NULL THEN {quote(labels[-1])} END"
    elif sql_type == "BOOLEAN":
        text = f"CASE WHEN {col} THEN 'Yes' WHEN NOT {col} THEN 'No' END"
    elif sql_type == "DOUBLE":
        text = f"CASE WHEN {col} = floor({col}) AND abs({col}) < 1e15 THEN CAST(CAST({col} AS BIGINT) AS VARCHAR) ELSE CAST({col} AS VARCHAR) END"
    else:
        text = f"CAST({col} AS VARCHAR)"
    return f"coalesce({text}, '{NOT_GIVEN}')"


def filter_sql(f: Filter, sql_type: str) -> str:
    col = sql_name(f.column)

    def value(v: Any) -> str:
        if sql_type == "BOOLEAN":
            return "TRUE" if v == "Yes" else "FALSE"
        return repr(v) if isinstance(v, float) else quote(v) if sql_type == "VARCHAR" else f"DATE {quote(v)}"

    if f.op in ("blank", "not_blank"):
        return f"{col} IS {'NOT ' if f.op == 'not_blank' else ''}NULL"
    day = f"CAST({col} AS DATE)" if sql_type == "TIMESTAMP" else col
    if f.op == "is":
        return f"{day} IN ({', '.join(map(value, f.values))})"
    if f.op == "is_not":
        return f"({col} IS NULL OR {day} NOT IN ({', '.join(map(value, f.values))}))"
    if f.op == "contains":
        return f"contains(lower({col}), lower({quote(f.values[0])}))"
    sign = {"above": ">", "at_least": ">=", "below": "<", "at_most": "<=", "from": ">=", "until": "<="}[f.op]
    return f"{day} {sign} {value(f.values[0])}"


def measure_sql(m: Measure) -> str:
    col, per = sql_name(m.column or ""), sql_name(m.per or "")
    both = f"FILTER (WHERE {col} IS NOT NULL AND {per} IS NOT NULL)"
    return {
        "count": "count(*)",
        "count_distinct": f"count(DISTINCT {col})",
        "sum": f"sum({col})",
        "average": f"avg({col})",
        "median": f"median({col})",
        "min": f"min({col})",
        "max": f"max({col})",
        "percent_yes": f"100.0 * count(*) FILTER (WHERE {col}) / nullif(count({col}), 0)",
        "ratio": f"sum({col}) {both} / nullif(sum({per}) {both}, 0)",
    }[m.op]


def where_sql(q: Query, columns: Columns) -> str:
    return " AND ".join(filter_sql(f, columns[f.column].type) for f in q.filters) or "TRUE"


def report_code(q: Query, columns: Columns) -> str:
    label = group_sql(q.by[0], columns[q.by[0].column].type) if q.by else "'All rows'"
    series = f"{group_sql(q.by[1], columns[q.by[1].column].type)} AS series,\n           " if len(q.by) > 1 else ""
    sql = f"""
    CREATE TABLE report AS
    SELECT {label} AS label,
           {series}CAST({measure_sql(q.measure)} AS DOUBLE) AS value
    FROM clean
    WHERE {where_sql(q, columns)}
    GROUP BY ALL
"""
    about = reading(q).replace("\\", " ").replace('"', "'")
    return f'"""{about}\n\nWritten by da\'vinci. No AI was used.\n"""\n\nSQL = {_block(sql)}\n\n\ndef report(con):\n    con.execute(SQL)\n'


def _block(sql: str) -> str:
    return repr(sql) if '"""' in sql or "\\" in sql or sql.rstrip().endswith('"') else f'"""{sql}"""'


# The second calculation, in plain Python


def _label(g: Group, value: Any) -> str:
    if value is None:
        return NOT_GIVEN
    if g.bucket:
        if g.bucket == "weekday":
            return WEEKDAYS[value.weekday()]
        if g.bucket == "hour":
            return f"{value.hour:02d}:00"
        day = value.date() if isinstance(value, datetime) else value
        start = {
            "day": day,
            "week": day - timedelta(days=day.weekday()),
            "month": day.replace(day=1),
            "quarter": day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1),
            "year": day.replace(month=1, day=1),
        }[g.bucket]
        return start.isoformat()
    if g.edges:
        return band_labels(g.edges)[bisect.bisect_right(g.edges, value)]
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return str(int(value)) if value == math.floor(value) and abs(value) < 1e15 else repr(value)
    return str(value)


def _passes(f: Filter, value: Any) -> bool:
    if f.op == "blank":
        return value is None
    if f.op == "not_blank":
        return value is not None
    if value is None:
        return f.op == "is_not"
    if isinstance(value, bool):
        value = "Yes" if value else "No"
    elif isinstance(value, (Date, datetime)):
        value = value.strftime("%Y-%m-%d")
    if f.op in ("is", "is_not"):
        return (value in f.values) == (f.op == "is")
    want: Any = f.values[0]
    if f.op == "contains":
        return str(want).lower() in value.lower()
    return {"above": value > want, "at_least": value >= want, "below": value < want, "at_most": value <= want, "from": value >= want, "until": value <= want}[f.op]


class _Tally:
    def __init__(self) -> None:
        self.rows = 0
        self.values: list[Any] = []
        self.per: list[Any] = []

    def result(self, op: str) -> Optional[float]:
        v = self.values
        if op == "count":
            return float(self.rows)
        if op == "count_distinct":
            return float(len(set(v)))
        if not v:
            return None
        if op == "ratio":
            below = math.fsum(self.per)
            return math.fsum(v) / below if below else None
        if op == "percent_yes":
            return 100.0 * sum(v) / len(v)
        if op == "average":
            return math.fsum(v) / len(v)
        return float({"sum": math.fsum, "median": statistics.median, "min": min, "max": max}[op](v))


def _stream(clean: Path, names: list[str]) -> Iterator[tuple]:
    con = duckdb.connect()
    try:
        cells = ", ".join(sql_name(n) for n in names) or "_row"
        cursor = con.execute(f"SELECT {cells} FROM read_parquet({quote(clean)})")
        while True:
            batch = cursor.fetchmany(50_000)
            if not batch:
                return
            yield from batch
    finally:
        con.close()


def recalculate(q: Query, clean: Path) -> tuple[dict[tuple[str, Optional[str]], tuple[Optional[float], int]], Optional[float], int, int]:
    """({(label, series): (value, rows)}, overall value, rows used, rows left out because the measure was blank)."""
    m = q.measure
    names = list(dict.fromkeys([*(g.column for g in q.by), *(f.column for f in q.filters), *([m.column] if m.column else []), *([m.per] if m.per else [])]))
    at = {n: i for i, n in enumerate(names)}
    tallies: dict[tuple[str, Optional[str]], _Tally] = defaultdict(_Tally)
    everything = _Tally()
    blank = 0
    cache: dict[Any, tuple[str, Optional[str]]] = {}
    keys = [at[g.column] for g in q.by]
    for row in _stream(clean, names):
        if not all(_passes(f, row[at[f.column]]) for f in q.filters):
            continue
        raw = tuple(row[i] for i in keys)
        key = cache.get(raw)
        if key is None:
            labels = [_label(g, v) for g, v in zip(q.by, raw)] or ["All rows"]
            key = (labels[0], labels[1] if len(labels) > 1 else None)
            if len(cache) < 200_000:
                cache[raw] = key
        for tally in (tallies[key], everything):
            tally.rows += 1
        if m.column:
            value, per = row[at[m.column]], row[at[m.per]] if m.per else 0
            if value is None or per is None:
                blank += 1
                continue
            for tally in (tallies[key], everything):
                tally.values.append(value)
                if m.per:
                    tally.per.append(per)
    out = {k: (t.result(m.op), t.rows) for k, t in tallies.items()}
    return out, everything.result(m.op), everything.rows, blank


def read_table(path: Path, limit: int = 1_000_000) -> dict[tuple[str, Optional[str]], Optional[float]]:
    """The report table the code left behind. Raises QueryError if it isn't in the agreed shape."""
    con = duckdb.connect()
    try:
        fields = {r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({quote(path)})").fetchall()}
        if set(fields) not in ({"label", "value"}, {"label", "series", "value"}):
            raise QueryError(f"The table must have the columns label, value and optionally series. It has: {', '.join(fields)}.")
        series = "CAST(series AS VARCHAR)" if "series" in fields else "NULL"
        try:
            rows = con.execute(f"SELECT CAST(label AS VARCHAR), {series}, CAST(value AS DOUBLE) FROM read_parquet({quote(path)}) LIMIT {limit + 1}").fetchall()
        except duckdb.Error as exc:
            raise QueryError("The value column must hold numbers.") from exc
    finally:
        con.close()
    if len(rows) > limit:
        raise QueryError("The report has too many groups.")
    out = {(NOT_GIVEN if a is None else a, b): None if v is None or not math.isfinite(v) else v for a, b, v in rows}
    if len(out) != len(rows):
        raise QueryError("Some groups appear more than once.")
    return out


def differences(got: dict[Any, Optional[float]], expected: dict[Any, tuple[Optional[float], int]]) -> list[str]:
    """Where the two calculations disagree. Names groups, not values, because the AI reads this."""

    def show(key: Any) -> str:
        return " / ".join(k for k in key if k is not None)

    out = []
    for key in expected.keys() - got.keys():
        out.append(f'The group "{show(key)}" is missing.')
    for key in got.keys() - expected.keys():
        out.append(f'The group "{show(key)}" shouldn\'t be there.')
    for key in expected.keys() & got.keys():
        a, b = got[key], expected[key][0]
        if (a is None) != (b is None) or (a is not None and not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)):
            out.append(f'The value for "{show(key)}" is wrong.')
    return sorted(out)


def natural_order(g: Optional[Group]) -> Any:
    """A sort key for groups with an order of their own, or None."""
    if g and g.bucket == "weekday":
        return lambda label: WEEKDAYS.index(label) if label in WEEKDAYS else 99
    if g and g.bucket:
        return lambda label: "~" if label == NOT_GIVEN else label
    if g and g.edges:
        labels = band_labels(g.edges)
        return lambda label: labels.index(label) if label in labels else 99
    return None


def arrange(q: Query, columns: Columns, found: dict[tuple[str, Optional[str]], tuple[Optional[float], int]], total: Optional[float], used: int, blank: int) -> Result:
    points = [Point(label=a, series=b, value=v, rows=n) for (a, b), (v, n) in found.items()]
    order = natural_order(q.by[0]) if q.by else None
    if order and not q.top:
        points.sort(key=lambda p: (order(p.label), p.series or ""))
    elif q.order == "name":
        points.sort(key=lambda p: (p.label == NOT_GIVEN, _natural(p.label), p.series or ""))
    else:
        sums: dict[str, float] = defaultdict(float)
        for p in points:
            sums[p.label] += p.value or 0
        sign = -1 if q.order == "largest" else 1
        points.sort(key=lambda p: (p.value is None and len(q.by) < 2, sign * sums[p.label], p.label, p.series or ""))
    groups = len({p.label for p in points})
    shown = points[: q.top] if q.top else points
    if len({p.series for p in points}) > MAX_SERIES:
        raise QueryError(f'"{q.by[1].column}" has more than {MAX_SERIES} values, which is too many for one chart. Filter it or group by something else.')
    if len(shown) > MAX_POINTS or (not order and len({p.label for p in shown}) > 50):
        raise QueryError(f"That gives {groups:,} groups, which is too many to read. Set top to 10, or group by something with fewer values.")
    return Result(points=shown, total=total, groups=groups, rows_used=used, rows_blank=blank)


def _natural(text: str) -> list[Any]:
    return [(0, float(p), "") if re.fullmatch(r"\d+", p) else (1, 0.0, p.lower()) for p in re.split(r"(\d+)", text) if p]


def nice_label(label: str, bucket: Optional[str]) -> str:
    if bucket in (None, "weekday", "hour") or not re.fullmatch(r"\d{4}-\d\d-\d\d", label):
        return label
    day = Date.fromisoformat(label)
    if bucket == "quarter":
        return f"Q{(day.month - 1) // 3 + 1} {day.year}"
    return {"year": str(day.year), "month": day.strftime("%b %Y")}.get(bucket, f"{day.day} {day.strftime('%b %Y')}")


def show(value: Optional[float], symbol: str = "", percent: bool = False) -> str:
    if value is None:
        return "no value"
    size, sign = abs(value), "-" if value < 0 else ""
    if percent:
        return f"{value:,.1f}%"
    if size >= 999_950:
        return f"{sign}{symbol}{size / 1e6:,.2f} million"
    if symbol:
        return f"{sign}{symbol}{size:,.0f}" if size >= 1000 else f"{sign}{symbol}{size:,.2f}"
    return f"{sign}{size:,.0f}" if size == int(size) or size >= 1000 else f"{sign}{size:,.4g}"


def unit(q: Query, columns: Columns) -> tuple[str, bool]:
    m = q.measure
    if m.op == "percent_yes":
        return "", True
    if m.op in ("count", "count_distinct"):
        return "", False
    col = columns[m.column]
    if m.op == "ratio":
        return ("" if columns[m.per].symbol else col.symbol), False
    return col.symbol, col.percent


def summarise(q: Query, result: Result, symbol: str, percent: bool) -> str:
    bucket = q.by[0].bucket if q.by else None
    named = [p for p in result.points if p.value is not None and p.label != NOT_GIVEN and p.series != NOT_GIVEN]
    if not named:
        return "No rows match."

    def figure(v: Optional[float]) -> str:
        return show(v, symbol, percent)

    def who(p: Point) -> str:
        return nice_label(p.label, bucket) + (f", {p.series}" if p.series else "")

    if not q.by:
        return f"{measure_name(q.measure)}: {figure(named[0].value)}."
    parts = []
    if q.measure.op in ("sum", "count", "average", "ratio", "percent_yes") and not q.top:
        parts.append(f"Overall: {figure(result.total)}.")
    if len(named) > 1:
        among = " of the groups shown" if q.top and result.groups > len(result.points) else ""
        for word, pick in (("Highest", max), ("Lowest", min)):
            if among and (word == "Lowest") == (q.order == "largest"):
                continue  # the real one may have been cut off
            best = pick(p.value for p in named)
            tied = [p for p in named if p.value == best]
            parts.append(f"{word}{among if q.order == 'name' else ''}: {who(tied[0]) if len(tied) == 1 else f'{len(tied)} groups tied'}, at {figure(best)}.")
    if q.top and result.groups > len(result.points):
        parts.append(f"Showing {len(result.points)} of {result.groups:,} groups.")
    if result.rows_blank:
        parts.append(f"{result.rows_blank:,} rows had no value to use.")
    return " ".join(parts)


def default_chart(q: Query) -> ChartType:
    if not q.by:
        return "table"
    if q.by[0].bucket in ("day", "week", "month", "quarter", "year") and not q.top:
        return "line"
    return "column" if natural_order(q.by[0]) and not q.top else "bar"


def allowed_charts(report: StudioReport) -> list[str]:
    return ["bar", "column", "line", "area", "table"] if report.over_time else ["bar", "column", "table"]


# The rows behind a figure


def rows_behind(q: Query, columns: Columns, clean: Path, label: str, series: Optional[str], offset: int, limit: int) -> dict[str, Any]:
    where = [where_sql(q, columns)]
    for g, wanted in zip(q.by, (label, series)):
        where.append(f"{group_sql(g, columns[g.column].type)} = {quote(wanted)}")
    if q.measure.column:
        where.append(f"{sql_name(q.measure.column)} IS NOT NULL")
    if q.measure.per:
        where.append(f"{sql_name(q.measure.per)} IS NOT NULL")
    condition = " AND ".join(f"({w})" for w in where)
    con = duckdb.connect()
    try:
        table = f"read_parquet({quote(clean)})"
        total = con.execute(f"SELECT count(*) FROM {table} WHERE {condition}").fetchone()[0]
        cursor = con.execute(f"SELECT * FROM {table} WHERE {condition} ORDER BY _row LIMIT {int(limit)} OFFSET {int(offset)}")
        return {"total": total, "columns": [d[0] for d in cursor.description], "rows": [[cell_text(v) for v in r] for r in cursor.fetchall()]}
    finally:
        con.close()


def cell_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return f"{value:.15g}"
    return str(value)


# Suggestions, from the template and from the data itself

AVERAGE_WORDS = re.compile(r"rate|ratio|percent|%|pct|average|avg|mean|score|rating|price|age\b|temp|height|weight per|duration|time|speed|level|index|salary|humidity|pressure|unit cost|distance|balance|\bbmi\b", re.I)
NOT_MEASURES = re.compile(r"\b(year|month|week|day|hour|latitude|longitude|lat|lng|lon|rank|row|line)\b", re.I)
SUM_WORDS = re.compile(r"revenue|sales|amount|total|cost|spend|quantity|qty|units|count|clicks|impressions|visits|profit|value|weight|hours|minutes|kwh|volume|population|deaths|cases", re.I)


def suggest(columns: Columns, template_reports: list[Any]) -> list[Query]:
    out: list[Query] = []

    def add(**raw: Any) -> None:
        try:
            q = check_query(Query.model_validate(raw), columns)
        except (QueryError, ValueError):
            return
        if q not in out:
            out.append(q)

    def by(name: str, bucket: Optional[str] = None) -> dict[str, Any]:
        col = columns[name]
        if col.type in DATES:
            return {"by": [{"column": name, "bucket": bucket or _span(col)}]}
        return {"by": [{"column": name}], **({"top": 10} if col.distinct > 12 else {})}

    for r in template_reports:
        if r.by in columns:
            add(measure={"op": r.op, "column": r.column, "per": r.per}, **by(r.by, None if columns[r.by].type in DATES and _span(columns[r.by]) in ("day", "week") else r.bucket))
    usable = [c for c in columns.values() if not c.private and c.distinct > 1]
    dates = [c.name for c in usable if c.type in DATES]
    groups = sorted((c for c in usable if c.type in ("VARCHAR", "BOOLEAN") and c.distinct <= 50), key=lambda c: abs(c.distinct - 6))
    numbers = [c for c in usable if c.type in NUMBERS and not NOT_MEASURES.search(c.name) and c.distinct > 5]
    numbers.sort(key=lambda c: (not SUM_WORDS.search(c.name), not c.symbol))

    def op(c: ColumnInfo) -> str:
        return "average" if c.percent or AVERAGE_WORDS.search(c.name) or not SUM_WORDS.search(c.name) else "sum"

    for g in groups[:2]:
        add(measure={"op": "count"}, **by(g.name))
    for c in numbers[:3]:
        if dates:
            add(measure={"op": op(c), "column": c.name}, **by(dates[0]))
        for g in groups[:2]:
            add(measure={"op": op(c), "column": c.name}, **by(g.name))
    if dates:
        add(measure={"op": "count"}, **by(dates[0]))
    for c in [c for c in usable if c.type == "BOOLEAN"][:2]:
        for g in [g for g in groups if g.name != c.name][:1]:
            add(measure={"op": "percent_yes", "column": c.name}, **by(g.name))
    if not out:
        add(measure={"op": "count"})
        for c in numbers[:3]:
            add(measure={"op": op(c), "column": c.name})
    return out[:10]


def _span(col: ColumnInfo) -> str:
    try:
        days = (Date.fromisoformat((col.high or "")[:10]) - Date.fromisoformat((col.low or "")[:10])).days
    except ValueError:
        return "month"
    return "day" if days <= 45 else "week" if days <= 200 else "month" if days <= 365 * 5 else "year"
