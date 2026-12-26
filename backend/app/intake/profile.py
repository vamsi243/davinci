"""Profiles every row of every column, so rare problems are seen even if a sample misses them."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from app.intake.source import Source
from app.intake.transform_template import date_sql, number_sql

DATE_FORMATS = (
    "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%Y%m%d",
    "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y", "%d.%m.%Y",
    "%d-%b-%Y", "%d %b %Y", "%b %d, %Y",
)  # fmt: skip
# Formats that read the same text with day and month swapped.
SWAPPED = {"%d/%m/%Y": "%m/%d/%Y", "%d-%m-%Y": "%m-%d-%Y"}
EMAIL = r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}"
MAJORITY = 0.8


class Column(BaseModel):
    index: int
    header: str
    filled: int
    missing: int
    distinct: int
    kind: str  # empty | date | number | text
    numeric_share: float = 0.0
    integer_share: float = 0.0
    min: Optional[float] = None
    max: Optional[float] = None
    fraction_share: float = 0.0  # numbers between -1 and 1
    date_share: float = 0.0
    date_format: Optional[str] = None
    ambiguous_dates: bool = False
    digit_share: float = 0.0  # values containing a digit
    email_share: float = 0.0
    unparsed: int = 0  # filled values that do not fit the column's kind
    top_values: list[tuple[str, int]] = Field(default_factory=list)

    @property
    def distinct_ratio(self) -> float:
        return self.distinct / self.filled if self.filled else 0.0


class Profile(BaseModel):
    row_count: int
    columns: list[Column]


def _profile_column(src: Source, i: int) -> Column:
    c, num = f"c{i}", number_sql(f"c{i}")
    dates = ", ".join(f"count({date_sql(c, f)})" for f in DATE_FORMATS)
    row = src.con.execute(
        f"""SELECT count({c}), count(DISTINCT {c}), count(n), count(*) FILTER (WHERE n = floor(n)),
                   min(n), max(n), count(*) FILTER (WHERE abs(n) <= 1),
                   count(*) FILTER (WHERE regexp_matches({c}, '[0-9]')),
                   count(*) FILTER (WHERE regexp_full_match({c}, '{EMAIL}')), {dates}
            FROM (SELECT {c}, {num} AS n FROM src)"""
    ).fetchone()
    filled, distinct, n_num, n_int, lo, hi, n_frac, n_digit, n_email = row[:9]
    col = Column(
        index=i, header=src.headers[i], filled=filled, missing=src.row_count - filled, distinct=distinct, kind="empty"
    )
    if not filled:
        return col

    counts = dict(zip(DATE_FORMATS, row[9:]))
    best = max(counts, key=lambda f: counts[f])  # first format wins a tie
    col.date_share = counts[best] / filled
    col.numeric_share = n_num / filled
    col.digit_share = n_digit / filled
    col.email_share = n_email / filled
    if col.date_share >= MAJORITY:
        col.kind, col.date_format, col.unparsed = "date", best, filled - counts[best]
        swapped = SWAPPED.get(best)
        col.ambiguous_dates = bool(swapped) and counts[swapped] == counts[best]
    elif col.numeric_share >= MAJORITY:
        col.kind, col.unparsed = "number", filled - n_num
        col.min, col.max = lo, hi
        col.integer_share, col.fraction_share = n_int / n_num, n_frac / n_num
    else:
        col.kind = "text"
    col.top_values = src.con.execute(
        f"SELECT {c}, count(*) FROM src WHERE {c} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 50"
    ).fetchall()
    return col


def profile(src: Source) -> Profile:
    return Profile(row_count=src.row_count, columns=[_profile_column(src, i) for i in range(len(src.headers))])
