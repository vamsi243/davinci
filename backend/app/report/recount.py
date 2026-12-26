"""Works out every report figure a second time, straight from the original upload.

This is a check on the cleaning script and the report queries, so it deliberately shares no code
with them: it reads the file with Python's csv module and adds up exact decimals. If you change a
rule in transform_template.py or analyses.py, change it here by hand too. Don't import it.

Usage:  python recount.py CONFIG.json INPUT_FILE OUTPUT.json
"""

import csv
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

BLANK = {"", "null", "na", "n/a", "none", "nan", "-"}
SPACE = " \t\r\n\u00a0"
PLAIN = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?", re.I)
WITH_COMMAS = re.compile(r"-?\d{1,3}(,\d{2,3})*,\d{3}(\.\d+)?")
CURRENCY = re.compile(r"[$€£%\s]|AUD|NZD|USD|GBP|EUR", re.I)
SHOWN = 10  # longer lists keep this many groups and put the rest together


class CantRead(Exception):
    """This checker can't read the file, which says nothing about whether the report is right."""


def rows_of(path, width):
    """Every data row as a list of text. `width` is how many columns the file should have."""
    if path.suffix.lower() == ".parquet":  # the only reader here for this format; everything after it is separate
        import duckdb

        cursor = duckdb.connect().execute("SELECT CAST(COLUMNS(*) AS VARCHAR) FROM read_parquet(?)", [str(path)])
        while batch := cursor.fetchmany(50_000):
            yield from batch
        return
    csv.field_size_limit(1 << 30)
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            with path.open(encoding=encoding, newline="") as f:
                while f.read(1 << 20):
                    pass
            break
        except UnicodeDecodeError:
            continue
    with path.open(encoding=encoding, newline="") as f:
        for mark in ",;\t|":
            f.seek(0)
            if len(next(csv.reader(f, delimiter=mark), [])) == width:
                break
        else:
            raise CantRead("its layout couldn't be recognised")
        f.seek(0)
        reader = csv.reader(f, delimiter=mark)
        next(reader)
        for row in reader:
            if not row:
                continue
            if len(row) != width:
                raise CantRead(f"line {reader.line_num:,} has {len(row)} columns, not {width}")
            yield row


def number(raw):
    s = CURRENCY.sub("", raw)
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    if "," in s:
        if not WITH_COMMAS.fullmatch(s):
            return None
        s = s.replace(",", "")
    return Decimal(s) if PLAIN.fullmatch(s) else None


def reader_for(field):
    """A function from the cell's text to its value. None means it can't be read."""
    kind, known = field["type"], field["known_values"]
    if kind == "date":

        def read(raw):
            try:
                day = datetime.strptime(raw, field["date_format"]).date()
            except ValueError:
                return None
            return day if 1900 <= day.year <= 2100 else None

    elif kind == "decimal":

        def read(raw):
            n = number(raw)
            return None if n is None else round(n * field["multiply_by"], 6)

    elif kind == "integer":

        def read(raw):
            n = number(raw)
            return int(n) if n is not None and n == n.to_integral_value() else None

    else:

        def read(raw):
            return known.get(raw.lower(), raw)

    memory = {}

    def remembered(raw):
        if raw not in memory:
            if len(memory) > 200_000:
                memory.clear()
            memory[raw] = read(raw)
        return memory[raw]

    return remembered


class Sums:
    """Running totals for one group of rows."""

    __slots__ = ("revenue", "units", "units_known", "orders", "margin", "margin_base")

    def __init__(self):
        self.revenue, self.units, self.units_known, self.orders = Decimal(0), 0, False, set()
        self.margin, self.margin_base = Decimal(0), Decimal(0)

    def add(self, order, revenue, units, margin):
        self.orders.add(order)
        self.revenue += revenue
        if units is not None:
            self.units += units
            self.units_known = True
        if margin is not None:
            self.margin += margin * revenue
            self.margin_base += revenue

    def merge(self, other):
        self.revenue += other.revenue
        self.units += other.units
        self.units_known |= other.units_known
        self.orders |= other.orders
        self.margin += other.margin
        self.margin_base += other.margin_base

    def get(self, metric):
        if metric == "revenue":
            return float(self.revenue)
        if metric == "units":
            return float(self.units) if self.units_known else None  # unknown isn't zero
        if metric == "order_value":
            return float(self.revenue / len(self.orders)) if self.orders else None
        return float(self.margin / self.margin_base) if self.margin_base > 0 else None


def discount_band(pct):
    if pct is None:
        return "Not given"
    if pct <= 0:
        return "No discount"
    for limit, label in ((10, "Up to 10%"), (20, "10–20%"), (30, "20–30%")):
        if pct <= limit:
            return label
    return "Over 30%"


def over_time(days):
    """{label: revenue} for every day, week, month or year from the first sale to the last."""
    if not days:
        return {}
    first, last = min(days), max(days)
    span = (last - first).days
    if span <= 31:
        start, style = (lambda d: d), "{d.day} %b %Y"
    elif len({(d.year, d.month) for d in days}) < 4:
        start, style = (lambda d: d - timedelta(days=d.weekday())), "{d.day} %b %Y"
    elif span <= 366 * 5:
        start, style = (lambda d: d.replace(day=1)), "%b %Y"
    else:
        start, style = (lambda d: date(d.year, 1, 1)), "%Y"
    totals = defaultdict(Decimal)
    for offset in range(span + 1):  # so a period without sales is a zero, not a gap
        totals[start(first + timedelta(days=offset))] += 0
    for day, revenue in days.items():
        totals[start(day)] += revenue
    return {day.strftime(style.replace("{d.day}", str(day.day))): float(total) for day, total in totals.items()}


def by_group(groups, metric):
    """{label: value}, with everything past the largest ten added together."""
    if len(groups) <= SHOWN + 1:
        return {label: sums.get(metric) for label, sums in groups.items()}
    size = (lambda s: s.units if s.units_known else float("-inf")) if metric == "units" else (lambda s: s.revenue)
    ranked = sorted(groups, key=lambda label: (-size(groups[label]), label))
    rest = Sums()
    for label in ranked[SHOWN:]:
        rest.merge(groups[label])
    out = {label: groups[label].get(metric) for label in ranked[:SHOWN]}
    out[f"All others ({len(groups) - SHOWN:,})"] = rest.get(metric)
    return out


def recount(config, path):
    fields = {f["name"]: f for f in config["fields"] if f["index"] is not None}
    readers = {name: reader_for(f) for name, f in fields.items()}
    plan = [(name, f["index"], readers[name], f["on_missing"] == "reject", f["on_invalid"] == "reject") for name, f in fields.items()]

    total, kept = 0, []
    for row in rows_of(path, config["width"]):
        total += 1
        got, keep = {}, True
        for name, index, read, need, need_valid in plan:
            raw = (row[index] or "").strip(SPACE)
            if raw.lower() in BLANK:
                got[name] = None
                keep = keep and not need
            else:
                got[name] = value = read(raw)
                keep = keep and not (value is None and need_valid)
        if keep:
            kept.append(tuple(got.get(k) for k in ("order_id", "order_date", "product_line", "region", "segment", "revenue", "units", "discount_pct", "margin_pct")))

    count_once = set()
    if config["revenue_is_order_total"]:  # the same amount on every row of an order is one total, repeated
        amounts = defaultdict(set)
        for row in kept:
            amounts[row[0]].add(row[5])
        count_once = {order for order, seen in amounts.items() if len(seen) == 1}

    whole, days, counted = Sums(), defaultdict(Decimal), set()
    groups = {by: defaultdict(Sums) for by in ("product_line", "region", "segment", "discount")}
    for order, day, product, region, segment, revenue, units, discount, margin in kept:
        if order in count_once:
            if order in counted:
                revenue = Decimal(0)
            counted.add(order)
        keys = (("product_line", product), ("region", region), ("segment", segment))
        for by, label in keys:
            groups[by]["Not given" if label is None else label].add(order, revenue, units, margin)
        groups["discount"][discount_band(discount)].add(order, revenue, units, margin)
        whole.add(order, revenue, units, margin)
        if day is not None:
            days[day] += revenue

    charts = {"revenue_by_date": over_time(days)}
    for by, found in groups.items():
        for metric in ("revenue", "units", "order_value", "margin"):
            charts[f"{metric}_by_{by}"] = by_group(found, metric)
    return {
        "rows_in_file": total,
        "rows_clean": len(kept),
        "headlines": {
            "Revenue": whole.get("revenue"),
            "Orders": len(whole.orders),
            "Average order value": whole.get("order_value"),
            "Units sold": whole.get("units"),
            "Margin": whole.get("margin"),
        },
        "charts": charts,
    }


if __name__ == "__main__":
    settings = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    try:
        answer = recount(settings, Path(sys.argv[2]))
    except CantRead as problem:
        answer = {"problem": str(problem)}
    Path(sys.argv[3]).write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
