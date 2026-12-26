"""Reads one text value in plain Python. Used to describe files and to double-check the clean table.

The cleaning code does the same job in SQL (see builtin.py) and must not import this file: if both
used the same code, comparing them would prove nothing.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Optional, Sequence

SPACES = " \t\r\n\u00a0\u202f\ufeff"
SYMBOLS = "$€£¥₹%"
CODES = ("AUD", "NZD", "USD", "GBP", "EUR", "CAD", "INR", "JPY", "CNY", "SGD", "HKD", "CHF", "ZAR", "AED", "RS.")

DATE_FORMATS = (
    "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%d %H:%M:%S+00:00",
    "%Y/%m/%d", "%Y/%m/%d %H:%M:%S", "%Y%m%d",
    "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y", "%d.%m.%Y", "%d/%m/%y", "%m/%d/%y",
    "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S",
    "%d/%m/%Y %I:%M %p", "%m/%d/%Y %I:%M %p", "%d.%m.%Y %H:%M",
    "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y",
)  # fmt: skip


def swapped(fmt: str) -> Optional[str]:
    """The format that reads the same text with day and month the other way round."""
    for a, b in (("%d/%m/", "%m/%d/"), ("%d-%m-", "%m-%d-")):
        if fmt.startswith(a):
            return b + fmt[len(a):]
        if fmt.startswith(b):
            return a + fmt[len(b):]
    return None


def has_time(fmt: str) -> bool:
    return "%H" in fmt or "%I" in fmt


def base(text: Optional[str], missing: frozenset[str]) -> Optional[str]:
    """The value with outer spaces removed, or None if it stands for "missing"."""
    if text is None:
        return None
    text = text.strip(SPACES)
    return None if not text or text.lower() in missing else text


_PLAIN = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:E[+-]?[0-9]+)?")
_GROUPED = re.compile(r"[+-]?[0-9]{1,3}(?:(?:,[0-9]{3})+|(?: [0-9]{3})+|(?:,[0-9]{2})+,[0-9]{3})(?:\.[0-9]+)?")
_GROUPED_EU = re.compile(r"[+-]?[0-9]{1,3}(?:(?:\.[0-9]{3})+|(?: [0-9]{3})+)(?:,[0-9]+)?")
_PLAIN_EU = re.compile(r"[+-]?[0-9]+(?:,[0-9]+)?")


def number(text: str, decimal: str = ".") -> Optional[float]:
    """1200, "$1,200.50", "12.5%", "AUD 40", "(35.00)". Anything unclear is None, never a guess."""
    s = text.upper().replace("\u00a0", " ").replace("\u202f", " ")
    for symbol in SYMBOLS:
        s = s.replace(symbol, "")
    s = s.strip()
    for code in CODES:
        if s.startswith(code):
            s = s[len(code):].strip()
            break
        if s.endswith(code):
            s = s[: -len(code)].strip()
            break
    negative = len(s) > 2 and s[0] == "(" and s[-1] == ")"
    if negative:
        s = s[1:-1].strip()
        if s[:1] in "+-":
            return None
    if decimal == ",":
        if not (_GROUPED_EU.fullmatch(s) or _PLAIN_EU.fullmatch(s)):
            return None
        s = s.replace(".", "").replace(" ", "").replace(",", ".")
    elif _GROUPED.fullmatch(s):
        s = s.replace(",", "").replace(" ", "")
    elif not _PLAIN.fullmatch(s):
        return None
    value = float(s)
    if value in (float("inf"), float("-inf")):
        return None
    return -value if negative else value


def date(text: str, formats: Sequence[str]) -> Optional[datetime]:
    """The first format that fits. Years outside 1900 to 2100 are treated as unreadable."""
    for fmt in formats:
        try:
            value = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if 1900 <= value.year <= 2100:
            return value
    return None
