"""The analyses a clean sales dataset can support, and the queries behind them.

Every number comes from SQL written here, never from AI. Each breakdown is compared with a total
worked out separately, so a chart that doesn't add up is reported instead of shown as fact.
"""

from __future__ import annotations

import calendar
import json
from datetime import date
from pathlib import Path
from typing import Any, Literal, Optional

import duckdb
from pydantic import BaseModel

from app.intake.transform_template import text

Unit = Literal["money", "count", "percent"]
Shape = Literal["time", "category", "ordered"]

TOP = 10  # longer lists are cut here, with the rest grouped into one bar
MAX_SUGGESTIONS = 8
NOT_GIVEN = "Not given"

METRICS = {
    "revenue": ("Revenue", "money", "sum(revenue)"),
    "units": ("Units sold", "count", "sum(units)"),
    "order_value": ("Average order value", "money", "sum(revenue) / nullif(count(DISTINCT order_id), 0)"),
    "margin": (
        "Margin",
        "percent",
        "CASE WHEN sum(revenue) FILTER (WHERE margin_pct IS NOT NULL) > 0 "
        "THEN sum(margin_pct * revenue) / sum(revenue) FILTER (WHERE margin_pct IS NOT NULL) END",
    ),
}
DIMENSIONS = {"product_line": "product line", "region": "region", "segment": "customer segment"}
DISCOUNT_BANDS = [
    ("No discount", "discount_pct <= 0"),
    ("Up to 10%", "discount_pct <= 10"),
    ("10–20%", "discount_pct <= 20"),
    ("20–30%", "discount_pct <= 30"),
    ("Over 30%", "discount_pct > 30"),
]


class Headline(BaseModel):
    label: str
    value: Optional[float]
    unit: Unit


class Result(BaseModel):
    labels: list[str]
    values: list[Optional[float]]
    unit: Unit
    metric: str
    shape: Shape
    summary: str
    notes: list[str]
    check_ok: bool
    check_detail: str
    sql: str


class Analysis(BaseModel):
    id: str
    title: str
    why: str


class Unavailable(BaseModel):
    title: str
    reason: str


class Suggestions(BaseModel):
    available: list[Analysis]
    unavailable: list[Unavailable]


def show(value: Optional[float], unit: Unit, symbol: str) -> str:
    """A number as a person would write it in a sentence."""
    if value is None:
        return "no value"
    if unit == "percent":
        return f"{value:.1f}%"
    sign, size = "-" if value < 0 else "", abs(value)
    mark = symbol if unit == "money" else ""
    if size >= 999_950:
        return f"{sign}{mark}{size / 1e6:,.2f} million"
    if unit == "money" and size < 1_000:
        return f"{sign}{mark}{size:,.2f}"
    return f"{sign}{mark}{size:,.0f}"


class CleanData:
    """One cleaned file, opened for analysis. Use as a context manager."""

    def __init__(self, run_folder: Path) -> None:
        self.run = json.loads((run_folder / "report.json").read_text(encoding="utf-8"))
        self.order_totals: bool = self.run["revenue_is_order_total"]
        currencies = self.run["currencies"]
        self.symbol = {"EUR": "€", "GBP": "£"}.get(currencies[0], "$") if len(currencies) == 1 else "" if currencies else "$"
        self.con = duckdb.connect()
        self.con.execute(f"CREATE VIEW d AS SELECT * FROM read_parquet({text(run_folder / 'clean.parquet')})")
        fields = [r[0] for r in self.con.execute("DESCRIBE d").fetchall()]
        counts = self.con.execute(
            "SELECT count(*), " + ", ".join(f"count(DISTINCT {f}), count({f})" for f in fields) + " FROM d"
        ).fetchone()
        self.rows = int(counts[0])
        self.distinct = dict(zip(fields, counts[1::2]))
        self.filled = dict(zip(fields, counts[2::2]))

    def __enter__(self) -> "CleanData":
        return self

    def __exit__(self, *_: object) -> None:
        self.con.close()

    def value(self, metric: str, where: str = "true") -> Optional[float]:
        found = self.con.execute(f"SELECT {METRICS[metric][2]} FROM d WHERE {where}").fetchone()[0]
        return None if found is None else round(float(found), 6)

    # What this data can and can't support

    def _problem(self, metric: str, by: str) -> Optional[str]:
        """Why this analysis would be empty or misleading. None when it's fine."""
        if metric == "margin" and not self.filled["margin_pct"]:
            return "Your file has no margin column."
        if metric == "units" and not self.filled["units"]:
            return "Your file has no units column."
        if by in ("product_line", "discount") and metric in ("revenue", "margin") and self.order_totals:
            return "Your file only has order totals, so revenue can't be split between the items in an order."
        if metric == "margin" and self.order_totals:
            return "Your file only has order totals, so margin can't be weighted correctly."
        if by == "date":
            return None if self.distinct["order_date"] > 1 else "There are fewer than two dates to compare."
        if by == "discount":
            if not self.filled["discount_pct"]:
                return "Your file has no discount column."
            return None if self.distinct["discount_pct"] > 1 else "Every row has the same discount."
        if not self.filled[by]:
            return f"Your file has no {DIMENSIONS[by]} column."
        return None if self.distinct[by] > 1 else f"There is only one {DIMENSIONS[by]}, so there is nothing to compare."

    def suggest(self) -> Suggestions:
        found, missing = [], []
        for id_, title, why in CATALOGUE:
            problem = self._problem(*id_.split("_by_"))
            if problem:
                missing.append(Unavailable(title=title, reason=problem))
            else:
                found.append(Analysis(id=id_, title=title, why=why))
        return Suggestions(available=found[:MAX_SUGGESTIONS], unavailable=missing)

    def headlines(self) -> list[Headline]:
        out = [
            Headline(label="Revenue", value=self.value("revenue"), unit="money"),
            Headline(label="Orders", value=self.distinct["order_id"], unit="count"),
            Headline(label="Average order value", value=self.value("order_value"), unit="money"),
        ]
        if self.filled["units"]:
            out.append(Headline(label="Units sold", value=self.value("units"), unit="count"))
        if self.filled["margin_pct"] and not self.order_totals:
            out.append(Headline(label="Margin", value=self.value("margin"), unit="percent"))
        return out

    # Running one analysis

    def run_analysis(self, id_: str) -> Result:
        if id_ not in {a.id for a in self.suggest().available}:
            raise KeyError(id_)
        metric, by = id_.split("_by_")
        return self._by_date(metric) if by == "date" else self._by_group(metric, by)

    def _check(self, metric: str, pairs: list[tuple[float, float]], left_out: float, why: str) -> tuple[bool, str]:
        """Do the parts add back up to the whole? `pairs` are (metric total, order or weight total)."""
        whole = self.value(metric) or 0
        if metric in ("revenue", "units"):
            total = sum(p[0] for p in pairs) + left_out
            detail = f"The parts add up to {show(total, METRICS[metric][1], self.symbol)}"
            if left_out:
                detail += f", including {show(left_out, METRICS[metric][1], self.symbol)} {why}"
        else:  # averages don't add up, but their weighted average must equal the overall figure
            weight = sum(p[1] for p in pairs)
            total = sum(p[0] for p in pairs) / weight if weight else 0
            detail = f"Averages back to the overall {show(total, METRICS[metric][1], self.symbol)}"
        ok = abs(total - whole) <= max(0.01, abs(whole) * 1e-6)
        return ok, detail if ok else f"{detail}, but the overall figure is {show(whole, METRICS[metric][1], self.symbol)}"

    def _by_date(self, metric: str) -> Result:
        first, last, months = self.con.execute(
            "SELECT min(order_date), max(order_date), count(DISTINCT date_trunc('month', order_date)) FROM d"
        ).fetchone()
        days = (last - first).days
        grain = "day" if days <= 31 else "week" if months < 4 else "month" if days <= 366 * 5 else "year"
        label, unit, formula = METRICS[metric]
        # Every period gets a point, so a gap in sales shows as zero and not as a straight line.
        sql = f"""WITH periods AS (
  SELECT CAST(unnest(generate_series(date_trunc('{grain}', DATE '{first}'), date_trunc('{grain}', DATE '{last}'), INTERVAL 1 {grain})) AS DATE) AS period
), found AS (
  SELECT CAST(date_trunc('{grain}', order_date) AS DATE) AS period, {formula} AS value FROM d WHERE order_date IS NOT NULL GROUP BY 1
)
SELECT period, coalesce(value, 0) AS value FROM periods LEFT JOIN found USING (period) ORDER BY period"""
        rows = self.con.execute(sql).fetchall()
        styles = {"month": "%b %Y", "year": "%Y"}
        labels = [p.strftime(styles[grain]) if grain in styles else f"{p.day} {p:%b %Y}" for p, _ in rows]
        values = [round(float(v), 6) for _, v in rows]

        notes = []
        undated = self.rows - self.filled["order_date"]
        left_out = self.value(metric, "order_date IS NULL") or 0
        if undated:
            row = "row has" if undated == 1 else "rows have"
            notes.append(f"{undated:,} {row} no date, worth {show(left_out, unit, self.symbol)}. They aren't on this chart.")
        if grain == "week":
            notes.append("Each point is a week, labelled with its Monday.")
        part = self._part_periods(first, last, grain)
        if part:
            notes.append(part)
        best = max(range(len(values)), key=values.__getitem__)
        when = {"day": "on", "week": "in the week of"}.get(grain, "in")
        summary = f"{label} was highest {when} {labels[best]}, at {show(values[best], unit, self.symbol)}."
        ok, detail = self._check(metric, [(v, 0) for v in values], left_out, "with no date")
        return Result(
            labels=labels, values=values, unit=unit, metric=label, shape="time", summary=summary,
            notes=notes, check_ok=ok, check_detail=detail, sql=sql,
        )

    @staticmethod
    def _part_periods(first: date, last: date, grain: str) -> Optional[str]:
        """A half-finished month looks like a drop in sales, so say so."""
        if grain == "month":
            starts, ends = first.day == 1, last.day == calendar.monthrange(last.year, last.month)[1]
        elif grain == "week":
            starts, ends = first.weekday() == 0, last.weekday() == 6
        elif grain == "year":
            starts, ends = (first.month, first.day) == (1, 1), (last.month, last.day) == (12, 31)
        else:
            return None
        if starts and ends:
            return None
        which = " and ".join(w for w, whole in (("first", starts), ("last", ends)) if not whole)
        verb = f"{grain}s may be" if " and " in which else f"{grain} may be"
        return f"The data runs from {first.day} {first:%b %Y} to {last.day} {last:%b %Y}, so the {which} {verb} incomplete."

    def _by_group(self, metric: str, by: str) -> Result:
        label, unit, formula = METRICS[metric]
        adds_up = metric in ("revenue", "units")
        notes = []
        rest = ""
        if by == "discount":
            whens = " ".join(f"WHEN {test} THEN {i}" for i, (_, test) in enumerate(DISCOUNT_BANDS))
            group = f"CASE WHEN discount_pct IS NULL THEN {len(DISCOUNT_BANDS)} {whens} END"
        else:
            group = f"coalesce({by}, {text(NOT_GIVEN)})"
            total = self.con.execute(f"SELECT count(DISTINCT {group}) FROM d").fetchone()[0]
            if total > TOP + 1:  # one leftover would just be shown by name
                size = formula if adds_up else "sum(revenue)"
                top = [
                    r[0]
                    for r in self.con.execute(
                        f"SELECT {group} AS name FROM d GROUP BY 1 ORDER BY {size} DESC NULLS LAST, 1 LIMIT {TOP}"
                    ).fetchall()
                ]
                rest = f"All others ({total - TOP:,})"
                named = ", ".join(text(t) for t in top)
                group = f"CASE WHEN {group} IN ({named}) THEN {group} ELSE {text(rest)} END"
                ranked = label.lower() if adds_up else "revenue"
                notes.append(f"Shows the {TOP} largest by {ranked}. The other {total - TOP:,} are grouped together.")
        weight = {
            "order_value": "count(DISTINCT order_id)",
            "margin": "sum(revenue) FILTER (WHERE margin_pct IS NOT NULL)",
        }.get(metric, "0")
        parts = {"order_value": "sum(revenue)", "margin": "sum(margin_pct * revenue)"}.get(metric, formula)
        order = "name" if by == "discount" else f"name = {text(rest)}, value DESC NULLS LAST, name"
        sql = f"""SELECT {group} AS name, {formula} AS value, {parts} AS part, {weight} AS weight
FROM d GROUP BY 1 ORDER BY {order}"""
        rows = self.con.execute(sql).fetchall()
        names = [b for b, _ in DISCOUNT_BANDS] + [NOT_GIVEN]
        labels = [names[r[0]] if by == "discount" else r[0] for r in rows]
        values = [None if r[1] is None else round(float(r[1]), 6) for r in rows]

        if metric == "order_value":
            shared = self.con.execute(
                f"SELECT count(*) FROM (SELECT order_id FROM d GROUP BY 1 HAVING count(DISTINCT {group}) > 1)"
            ).fetchone()[0]
            if shared:
                notes.append(f"{shared:,} orders appear under more than one {DIMENSIONS[by]}, so each part counts as its own order.")
        if None in values:
            notes.append(f"{label} can't be worked out for groups whose revenue isn't above zero.")

        summary = self._group_summary(metric, by, labels, values, rest)
        if metric == "order_value" and shared:
            ok, detail = self._check("revenue", [(float(r[2] or 0), 0) for r in rows], 0, "")
        else:
            ok, detail = self._check(metric, [(float(r[2] or 0), float(r[3] or 0)) for r in rows], 0, "")
        return Result(
            labels=labels, values=values, unit=unit, metric=label,
            shape="ordered" if by == "discount" else "category",
            summary=summary, notes=notes, check_ok=ok, check_detail=detail, sql=sql,
        )

    def _group_summary(self, metric: str, by: str, labels: list[str], values: list[Optional[float]], rest: str) -> str:
        label, unit, _ = METRICS[metric]
        named = [(n, v) for n, v in zip(labels, values) if v is not None and n not in (rest, NOT_GIVEN)]
        if not named:
            return f"{label} couldn't be worked out for any group."
        name, best = max(named, key=lambda p: p[1])
        low_name, low = min(named, key=lambda p: p[1])
        figure = show(best, unit, self.symbol)
        if metric in ("revenue", "units"):
            known = [v for v in values if v is not None]
            total = sum(known)
            # With refunds in the mix, shares can pass 100% and mean nothing.
            share = f", {best / total:.0%} of the total" if total > 0 and min(known) >= 0 else ""
            things = " units" if metric == "units" else ""
            return f"{name} is highest at {figure}{things}{share}."
        if best == low:
            return f"{label} is the same for every group, at {figure}."
        if by == "discount":
            name, low_name = (f"with {n[0].lower()}{n[1:]}{'' if n == DISCOUNT_BANDS[0][0] else ' off'}" for n in (name, low_name))
        else:
            name, low_name = f"for {name}", f"for {low_name}"
        among = "Among the groups shown, " if rest else ""  # the hidden ones could be higher or lower
        return f"{among}{label.lower() if among else label} is highest {name} ({figure}) and lowest {low_name} ({show(low, unit, self.symbol)})."


# In the order they're suggested. The id says what is measured, and by what.
CATALOGUE = [
    ("revenue_by_date", "Revenue over time", "Shows growth, dips and busy periods."),
    ("revenue_by_product_line", "Revenue by product line", "Shows what earns the most."),
    ("revenue_by_region", "Revenue by region", "Shows where sales come from."),
    ("revenue_by_segment", "Revenue by customer segment", "Shows which kind of customer brings in the most."),
    ("margin_by_product_line", "Margin by product line", "Shows which products keep the most profit from each sale."),
    ("margin_by_discount", "Margin by discount level", "Shows how margin differs between discounted and full-price sales."),
    ("order_value_by_segment", "Average order value by customer segment", "Shows who places the biggest orders."),
    ("units_by_product_line", "Units sold by product line", "Shows what sells most often, whatever the price."),
    ("order_value_by_region", "Average order value by region", "Shows where the biggest orders come from."),
    ("revenue_by_discount", "Revenue by discount level", "Shows how much you sell at each discount."),
]
