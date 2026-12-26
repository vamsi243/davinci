"""AG-UI 1.0 Streaming Orchestrator for da'vinci.

Streams the complete pointer-architecture lifecycle over SSE:
1. Shared State sync (STATE_SNAPSHOT / STATE_DELTA) — zero raw rows sent
2. Data-quality Human-in-the-Loop Interrupt when null dates are unresolved
3. Live Reasoning trace (REASONING_START -> audit steps -> REASONING_END)
4. Generative UI chart tool call (TOOL_CALL_* with ECharts ChartSpec + Factsheet)
5. Grounded Insight streaming (TEXT_MESSAGE_*)
6. Clickable Follow-Up pills (CUSTOM: FOLLOW_UP_SUGGESTIONS)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import AsyncGenerator

from app.agent.pydantic_agent import describe_ai_error, synthesize_with_pydantic_ai
from app.agent.schemas import (
    AgUiRunInput,
    ChartSeries,
    ChartSpec,
    ClickedFilter,
    DatasetMetadata,
    FollowUpPrompt,
    InterruptOption,
    InterruptPayload,
    TransformationSpec,
)
from app.engine.insights import build_factsheet
from app.engine.pointer_store import PointerStore
from app.protocol import ag_ui

logger = logging.getLogger(__name__)


def _fmt_value(val: float, fmt: str) -> str:
    if fmt == "percent":
        return f"{val:.1f}%"
    if fmt == "number":
        return f"{val:,.0f}"
    if abs(val) >= 1_000_000:
        return f"${val / 1_000_000:.2f}M"
    if abs(val) >= 1_000:
        return f"${val / 1_000:.1f}K"
    return f"${val:,.2f}"


def _mentioned(prompt_low: str, names: list[str]) -> str | None:
    """The longest column name that appears in the question, ignoring case and separators."""

    def words(text: str) -> str:
        return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "

    hits = [n for n in names if words(n).strip() and words(n) in words(prompt_low)]
    return max(hits, key=len) if hits else None


def _pick_metric_and_format(prompt_low: str, meta: DatasetMetadata) -> tuple[str, str, str]:
    num_cols = [c.name for c in meta.columns if c.semantic_type == "numeric"]
    named = _mentioned(prompt_low, num_cols)
    if named:
        low_name = named.lower()
        is_pct = any(k in low_name for k in ("pct", "percent", "%", "rate"))
        is_money = any(k in low_name for k in ("revenue", "sales", "profit", "amount", "salary", "price", "cost"))
        wants_avg = any(k in prompt_low for k in ("average", "avg", "mean "))
        fmt = "percent" if is_pct else "currency" if is_money else "number"
        return named, "AVG" if wants_avg or is_pct else "SUM", fmt
    # Codes are numbers that make no sense to add up. Keep them only if nothing else exists.
    num_cols = [n for n in num_cols if not re.search(r"code|zip|postal|phone|year", n, re.I)] or num_cols
    if not num_cols:
        return meta.columns[0].name, "COUNT", "number"

    if "margin" in prompt_low and "margin_pct" in num_cols:
        return "margin_pct", "AVG", "percent"
    if "discount" in prompt_low and "discount_pct" in num_cols:
        return "discount_pct", "AVG", "percent"
    if "unit" in prompt_low and "units" in num_cols:
        return "units", "SUM", "number"
    if "revenue" in num_cols:
        return "revenue", "SUM", "currency"
    first = num_cols[0]
    fmt = "percent" if "pct" in first.lower() or "rate" in first.lower() else "number"
    return first, "SUM", fmt


def _pick_query_plan(
    prompt: str, meta: DatasetMetadata, clicked: ClickedFilter | None
) -> dict:
    low = prompt.lower()
    metric, agg_fn, y_format = _pick_metric_and_format(low, meta)
    date_col = next((c.name for c in meta.columns if c.semantic_type == "date"), None)
    cat_cols = [c.name for c in meta.columns if c.semantic_type == "categorical"]

    # 1. Click-to-Ask targeted slice
    if clicked is not None:
        dim = clicked.dimension
        val = clicked.value
        filters: dict[str, str] = {}

        if clicked.action == "exclude":
            # Re-plot the same dimension with the clicked value excluded
            is_time = dim in ("month", "quarter") or (date_col is not None and dim == date_col)
            return {
                "mode": "click_exclude",
                "group_by": dim,
                "metric": metric,
                "agg_fn": agg_fn,
                "y_format": y_format,
                "time_grain": "quarter" if dim == "quarter" else ("month" if is_time else None),
                "chart_type": "line" if is_time else "bar",
                "filters": {},
                "exclude_patch": (dim, val),
                "title": f"{metric.replace('_', ' ').title()} (Excluding {val})",
                "subtitle": f"Re-computed from {meta.row_count:,}-row pointer with {dim} ≠ {val}",
            }

        # Filter to the clicked slice and drill into the most informative complementary dimension
        filters[dim] = val
        if dim in ("month", "quarter") or (date_col and dim == date_col):
            next_dim = "region" if "region" in cat_cols else (cat_cols[0] if cat_cols else dim)
            return {
                "mode": "click_drilldown",
                "group_by": next_dim,
                "metric": metric,
                "agg_fn": agg_fn,
                "y_format": y_format,
                "time_grain": None,
                "chart_type": "horizontal_bar",
                "filters": filters,
                "title": f"{val} Breakdown by {next_dim.replace('_', ' ').title()}",
                "subtitle": f"Targeted Click-to-Ask slice · {dim} = {val}",
            }
        else:
            # Clicked a category (e.g., NSW) -> show monthly trend or product breakdown
            if clicked.action == "drilldown" and len(cat_cols) > 1:
                next_dim = next((c for c in cat_cols if c != dim), dim)
                return {
                    "mode": "click_drilldown",
                    "group_by": next_dim,
                    "metric": metric,
                    "agg_fn": agg_fn,
                    "y_format": y_format,
                    "time_grain": None,
                    "chart_type": "horizontal_bar",
                    "filters": filters,
                    "title": f"{val} Drill-Down by {next_dim.replace('_', ' ').title()}",
                    "subtitle": f"Targeted Click-to-Ask slice · {dim} = {val}",
                }
            return {
                "mode": "click_explain",
                "group_by": "month",
                "metric": metric,
                "agg_fn": agg_fn,
                "y_format": y_format,
                "time_grain": "month" if date_col else None,
                "chart_type": "area" if date_col else "bar",
                "filters": filters,
                "title": f"{val} Monthly {metric.replace('_', ' ').title()} Trajectory",
                "subtitle": f"Targeted Click-to-Ask slice · {dim} = {val}",
            }

    # 2. "... by <column>" with a real column name beats the keyword rules below
    by_part = low.rsplit(" by ", 1)[1] if " by " in low else ""
    named_dim = _mentioned(by_part, cat_cols)
    if named_dim:
        verb = "Average" if agg_fn == "AVG" else "Total"
        return {
            "mode": "categorical",
            "group_by": named_dim,
            "metric": metric,
            "agg_fn": agg_fn,
            "y_format": y_format,
            "time_grain": None,
            "chart_type": "bar",
            "filters": {},
            "title": f"{verb} {metric.replace('_', ' ').title()} by {named_dim.replace('_', ' ').title()}",
            "subtitle": f"Aggregated across {meta.row_count:,} pointer rows",
        }

    # 3. Natural-language intent routing
    if any(k in low for k in ("q3", "drop", "dip", "decline")):
        if "region" in low or "why" in low and "q3" in low and "region" in cat_cols:
            if "break" in low or "product" in low:
                dim = "product_line" if "product_line" in cat_cols else cat_cols[0]
                return {
                    "mode": "q3_product",
                    "group_by": dim,
                    "metric": metric,
                    "agg_fn": agg_fn,
                    "y_format": y_format,
                    "time_grain": None,
                    "chart_type": "horizontal_bar",
                    "filters": {"quarter": "2026-Q3"} if date_col else {},
                    "title": f"Q3 2026 {metric.replace('_', ' ').title()} by {dim.replace('_', ' ').title()}",
                    "subtitle": "Isolated Q3 slice across full dataset pointer",
                }
            return {
                "mode": "q3_trend",
                "group_by": "month",
                "metric": metric,
                "agg_fn": agg_fn,
                "y_format": y_format,
                "time_grain": "month" if date_col else None,
                "chart_type": "area" if date_col else "bar",
                "filters": {},
                "title": f"Monthly {metric.replace('_', ' ').title()} & Q3 Contraction Audit",
                "subtitle": "Full-year trajectory with Z-score anomaly markers",
            }

    if any(k in low for k in ("pareto", "top", "product", "concentration")):
        dim = "product_line" if "product_line" in cat_cols else (cat_cols[0] if cat_cols else meta.columns[0].name)
        return {
            "mode": "pareto",
            "group_by": dim,
            "metric": metric,
            "agg_fn": agg_fn,
            "y_format": y_format,
            "time_grain": None,
            "chart_type": "horizontal_bar",
            "filters": {},
            "title": f"Pareto Concentration by {dim.replace('_', ' ').title()}",
            "subtitle": f"Top contributors ranked by {agg_fn}({metric})",
        }

    if any(k in low for k in ("region", "state", "geography", "market")):
        dim = "region" if "region" in cat_cols else (cat_cols[0] if cat_cols else meta.columns[0].name)
        return {
            "mode": "region",
            "group_by": dim,
            "metric": metric,
            "agg_fn": agg_fn,
            "y_format": y_format,
            "time_grain": None,
            "chart_type": "bar",
            "filters": {},
            "title": f"{metric.replace('_', ' ').title()} by {dim.replace('_', ' ').title()}",
            "subtitle": f"Aggregated across {meta.row_count:,} pointer rows",
        }

    if any(k in low for k in ("segment", "tier", "customer")):
        dim = "segment" if "segment" in cat_cols else (cat_cols[0] if cat_cols else meta.columns[0].name)
        return {
            "mode": "segment",
            "group_by": dim,
            "metric": metric,
            "agg_fn": agg_fn,
            "y_format": y_format,
            "time_grain": None,
            "chart_type": "bar",
            "filters": {},
            "title": f"{metric.replace('_', ' ').title()} by {dim.replace('_', ' ').title()}",
            "subtitle": "Customer tier comparison",
        }

    if any(k in low for k in ("correlat", "driver", "margin", "discount")):
        dim = "product_line" if "product_line" in cat_cols else (cat_cols[0] if cat_cols else meta.columns[0].name)
        return {
            "mode": "correlation",
            "group_by": dim,
            "metric": "margin_pct" if "margin_pct" in [c.name for c in meta.columns] else metric,
            "agg_fn": "AVG" if "margin_pct" in [c.name for c in meta.columns] else agg_fn,
            "y_format": "percent" if "margin_pct" in [c.name for c in meta.columns] else y_format,
            "time_grain": None,
            "chart_type": "bar",
            "filters": {},
            "title": "Margin Profile & Numeric Driver Correlations",
            "subtitle": "Pairwise Pearson correlation audit across numeric columns",
        }

    if any(k in low for k in ("quarter", "quarterly")):
        return {
            "mode": "quarterly",
            "group_by": "quarter",
            "metric": metric,
            "agg_fn": agg_fn,
            "y_format": y_format,
            "time_grain": "quarter" if date_col else None,
            "chart_type": "bar",
            "filters": {},
            "title": f"Quarterly {metric.replace('_', ' ').title()} Performance",
            "subtitle": "Period-over-period quarterly summary",
        }

    # Default: Monthly time series if a date column exists, else top categorical breakdown
    if date_col:
        return {
            "mode": "trend",
            "group_by": "month",
            "metric": metric,
            "agg_fn": agg_fn,
            "y_format": y_format,
            "time_grain": "month",
            "chart_type": "area",
            "filters": {},
            "title": f"Monthly {metric.replace('_', ' ').title()} Overview",
            "subtitle": f"Interactive time series · click any data point to drill down",
        }

    fallback_dim = cat_cols[0] if cat_cols else meta.columns[0].name
    return {
        "mode": "categorical",
        "group_by": fallback_dim,
        "metric": metric,
        "agg_fn": agg_fn,
        "y_format": y_format,
        "time_grain": None,
        "chart_type": "bar",
        "filters": {},
        "title": f"{metric.replace('_', ' ').title()} by {fallback_dim.replace('_', ' ').title()}",
        "subtitle": f"Aggregated across {meta.row_count:,} pointer rows",
    }


def _synthesize_deterministic_narrative(
    plan: dict, chart: ChartSpec, spec: TransformationSpec
) -> tuple[str, list[FollowUpPrompt]]:
    fs = chart.factsheet
    fmt = chart.y_format
    lines: list[str] = []

    if fs.trend:
        t = fs.trend
        direction = "grew" if t.overall_change_pct >= 0 else "declined"
        lines.append(
            f"Across **{fs.row_count_scanned:,} scanned rows**, **{chart.y_metric.replace('_', ' ')}** "
            f"{direction} **{abs(t.overall_change_pct):.1f}%** from `{t.first_label}` ({_fmt_value(t.first_value, fmt)}) "
            f"to `{t.last_label}` ({_fmt_value(t.last_value, fmt)}). "
            f"Performance peaked in **{t.peak_label}** at **{_fmt_value(t.peak_value, fmt)}** "
            f"and hit its trough in **{t.trough_label}** at **{_fmt_value(t.trough_value, fmt)}**."
        )
        if t.largest_drop_period and t.largest_drop_pct is not None and t.largest_drop_pct < 0:
            lines.append(
                f"\n- **Sharpest contraction:** `{t.largest_drop_period}` fell **{abs(t.largest_drop_pct):.1f}%** period-over-period."
            )
        if t.largest_gain_period and t.largest_gain_pct is not None and t.largest_gain_pct > 0:
            lines.append(
                f"- **Strongest rebound:** `{t.largest_gain_period}` expanded **+{t.largest_gain_pct:.1f}%**."
            )

    if fs.pareto:
        p = fs.pareto
        top1 = p.top_3[0]
        top_names = ", ".join(f"**{item.label}** ({item.share_pct}%)" for item in p.top_3)
        lines.append(
            f"Across **{fs.row_count_scanned:,} scanned rows** (total **{_fmt_value(p.total, fmt)}**), "
            f"**{top1.label}** leads `{p.dimension}` at **{_fmt_value(top1.value, fmt)}** (**{top1.share_pct}%** share). "
            f"The top 3 contributors — {top_names} — account for **{p.top_3_share_pct:.1f}%** of total {p.metric.replace('_', ' ')}."
        )

    if fs.anomalies:
        top_a = fs.anomalies[0]
        lines.append(
            f"\n- **Statistical outlier ({top_a.method.upper()}):** `{top_a.label}` registered a **{top_a.direction}** "
            f"at **{_fmt_value(top_a.value, fmt)}** (`z = {top_a.z_score:+.2f}` vs. mean {_fmt_value(top_a.mean, fmt)})."
        )

    if plan["mode"] == "correlation" and fs.correlations:
        top_c = fs.correlations[0]
        lines.append(
            f"\n- **Primary numeric driver:** `{top_c.col_a}` and `{top_c.col_b}` show a **{top_c.strength} {top_c.direction}** "
            f"correlation (`r = {top_c.pearson_r:+.3f}`)."
        )

    if spec.null_date_strategy != "unresolved":
        strategy_labels = {
            "drop": "dropped null-date rows",
            "impute": "imputed null dates to mid-year baseline",
            "unknown_bucket": "grouped null dates into an 'Unknown' bucket",
        }
        lines.append(
            f"\n*Transformation rule active: {strategy_labels.get(spec.null_date_strategy, spec.null_date_strategy)}.*"
        )

    lines.append(
        "\nClick any bar or data point in the chart above to open **Click-to-Ask** and drill directly into that slice."
    )

    follow_ups = [
        FollowUpPrompt(
            label="Break down by Region",
            prompt="Break this down by region and show top contributors",
            intent="breakdown",
        ),
        FollowUpPrompt(
            label="Product Pareto share",
            prompt="Show product line Pareto concentration",
            intent="breakdown",
        ),
        FollowUpPrompt(
            label="What's driving margin?",
            prompt="What numeric columns correlate most strongly with margin_pct?",
            intent="correlation",
        ),
    ]
    if plan["mode"] == "region":
        follow_ups[0] = FollowUpPrompt(
            label="Monthly trend & Q3 dip",
            prompt="Why did Q3 revenue drop? Show the monthly trajectory",
            intent="anomaly",
        )
    elif plan["mode"] == "pareto":
        follow_ups[1] = FollowUpPrompt(
            label="Compare quarterly performance",
            prompt="Compare quarterly revenue performance across 2026",
            intent="breakdown",
        )

    return "\n".join(lines), follow_ups


async def stream_ag_ui_run(
    run_input: AgUiRunInput, store: PointerStore
) -> AsyncGenerator[str, None]:
    """Yield AG-UI 1.0 SSE frames for a single agent run."""
    thread_id = run_input.threadId or "thread_default"
    run_id = run_input.runId or ag_ui.new_id("run")

    yield ag_ui.encode_sse(ag_ui.run_started(thread_id, run_id))

    try:
        meta = store.get_metadata(run_input.state.active_dataset_id)
        spec = run_input.state.transformation_spec.model_copy(deep=True)
        clicked = run_input.state.clicked_filter

        # Apply HITL Interrupt decision if resuming
        if run_input.resumeInterrupt:
            choice = str(run_input.resumeInterrupt.get("optionId", "drop"))
            if choice in ("drop", "impute", "unknown_bucket"):
                spec.null_date_strategy = choice  # type: ignore[assignment]

        # Extract latest user prompt
        user_prompt = ""
        for msg in reversed(run_input.messages):
            if msg.role == "user" and msg.content.strip():
                user_prompt = msg.content.strip()
                break
        if not user_prompt and run_input.resumeInterrupt:
            user_prompt = str(run_input.resumeInterrupt.get("resumePrompt", "Show monthly revenue overview"))

        # Emit initial Shared State snapshot (Pointer + Metadata only — zero raw rows)
        yield ag_ui.encode_sse(
            ag_ui.state_snapshot(
                {
                    "active_dataset_id": meta.dataset_id,
                    "metadata": meta.model_dump(),
                    "transformation_spec": spec.model_dump(),
                    "active_chart_id": run_input.state.active_chart_id,
                    "clicked_filter": clicked.model_dump() if clicked else None,
                }
            )
        )

        # Check for Data Quality Ambiguity -> Human-in-the-Loop Interrupt
        null_date_alert = next(
            (a for a in meta.quality_alerts if a.get("type") == "null_dates"), None
        )
        plan = _pick_query_plan(user_prompt, meta, clicked)
        asks_quality = any(k in user_prompt.lower() for k in ("null", "quality", "audit", "clean", "missing"))
        needs_date_resolution = (
            null_date_alert is not None
            and spec.null_date_strategy == "unresolved"
            and (plan["time_grain"] is not None or asks_quality)
            and run_input.resumeInterrupt is None
        )

        if needs_date_resolution:
            r_id = ag_ui.new_id("rsn")
            yield ag_ui.encode_sse(ag_ui.reasoning_start(r_id))
            yield ag_ui.encode_sse(ag_ui.reasoning_message_start(r_id))
            yield ag_ui.encode_sse(
                ag_ui.custom_event(
                    "REASONING_STEP",
                    {
                        "id": "step_schema",
                        "label": f"Inspecting pointer schema ({meta.row_count:,} rows)",
                        "status": "done",
                    },
                )
            )
            yield ag_ui.encode_sse(
                ag_ui.reasoning_message_content(
                    r_id,
                    f"Inspected pointer `{meta.dataset_id}` ({meta.row_count:,} rows). "
                    f"Detected {null_date_alert['affected_rows']:,} null dates ({null_date_alert['affected_pct']}%) "
                    f"in `{null_date_alert['column']}`. Pausing execution for human-in-the-loop approval before aggregating.",
                )
            )
            yield ag_ui.encode_sse(
                ag_ui.custom_event(
                    "REASONING_STEP",
                    {
                        "id": "step_interrupt",
                        "label": f"Paused: {null_date_alert['affected_rows']:,} null dates require policy",
                        "status": "paused",
                    },
                )
            )
            yield ag_ui.encode_sse(ag_ui.reasoning_message_end(r_id))
            yield ag_ui.encode_sse(ag_ui.reasoning_end(r_id))

            interrupt = InterruptPayload(
                interrupt_id=ag_ui.new_id("int"),
                title="Data Quality Check: Null Dates Detected",
                description=(
                    f"Found {null_date_alert['affected_rows']:,} rows ({null_date_alert['affected_pct']}%) "
                    f"with missing values in `{null_date_alert['column']}`. Choose how da'vinci should "
                    "handle these rows in your TransformationSpec before running the aggregation:"
                ),
                column=str(null_date_alert["column"]),
                affected_rows=int(null_date_alert["affected_rows"]),
                affected_pct=float(null_date_alert["affected_pct"]),
                options=[
                    InterruptOption(
                        id="drop",
                        label="Drop null-date rows",
                        description="Exclude incomplete records from time-series aggregations for cleaner trend accuracy.",
                        recommended=True,
                    ),
                    InterruptOption(
                        id="impute",
                        label="Impute with baseline date",
                        description="Retain revenue totals by filling missing dates with the mid-period baseline.",
                    ),
                    InterruptOption(
                        id="unknown_bucket",
                        label="Keep as 'Unknown' bucket",
                        description="Isolate missing-date records into an explicit 'Unknown' category on the chart.",
                    ),
                ],
                resume_prompt=user_prompt,
            )
            yield ag_ui.encode_sse(ag_ui.custom_event("INTERRUPT", interrupt.model_dump()))
            yield ag_ui.encode_sse(
                ag_ui.run_finished(thread_id, run_id, {"status": "interrupted"})
            )
            return

        # Apply exclusion patch if Click-to-Ask action was "exclude"
        if "exclude_patch" in plan:
            ex_dim, ex_val = plan["exclude_patch"]
            existing = list(spec.excluded_values.get(ex_dim, []))
            if ex_val not in existing:
                existing.append(ex_val)
            spec.excluded_values[ex_dim] = existing
            yield ag_ui.encode_sse(
                ag_ui.state_delta(
                    [
                        {
                            "op": "replace",
                            "path": "/transformation_spec",
                            "value": spec.model_dump(),
                        }
                    ]
                )
            )

        # 1. Stream Live Reasoning Trace
        reasoning_id = ag_ui.new_id("rsn")
        yield ag_ui.encode_sse(ag_ui.reasoning_start(reasoning_id))
        yield ag_ui.encode_sse(ag_ui.reasoning_message_start(reasoning_id))

        steps = [
            ("step_1", f"Inspecting pointer `{meta.dataset_id}` ({meta.row_count:,} rows, zero raw rows sent)"),
            ("step_2", f"Executing DuckDB aggregation on `{plan['group_by']}` × `{plan['agg_fn']}({plan['metric']})`"),
            ("step_3", "Running Deterministic Insight Engine (Trend, Pareto, Z-score/IQR, Correlations)"),
        ]
        for idx, (sid, label) in enumerate(steps):
            yield ag_ui.encode_sse(
                ag_ui.custom_event("REASONING_STEP", {"id": sid, "label": label, "status": "running"})
            )
            yield ag_ui.encode_sse(ag_ui.reasoning_message_content(reasoning_id, f"{label}.\n"))
            await asyncio.sleep(0.08)
            yield ag_ui.encode_sse(
                ag_ui.custom_event("REASONING_STEP", {"id": sid, "label": label, "status": "done"})
            )

        # 2. Execute Local DuckDB Aggregation + Deterministic Factsheet
        rows, sql, scanned = store.execute_aggregation(
            dataset_id=meta.dataset_id,
            group_by=plan["group_by"],
            metric=plan["metric"],
            agg_fn=plan["agg_fn"],
            spec=spec,
            filters=plan["filters"],
            time_grain=plan["time_grain"],
        )
        raw_corrs = store.compute_numeric_correlations(meta.dataset_id, spec)
        factsheet = build_factsheet(
            rows=rows,
            scanned_rows=scanned,
            dimension=plan["group_by"],
            metric=plan["metric"],
            is_time_series=plan["time_grain"] is not None,
            raw_corrs=raw_corrs,
        )

        if factsheet.anomalies:
            anomaly_note = f"Detected {len(factsheet.anomalies)} statistical outlier(s): " + ", ".join(
                f"{a.label} (z={a.z_score:+.2f})" for a in factsheet.anomalies[:2]
            )
            yield ag_ui.encode_sse(
                ag_ui.custom_event(
                    "REASONING_STEP",
                    {"id": "step_4", "label": anomaly_note, "status": "done"},
                )
            )
            yield ag_ui.encode_sse(ag_ui.reasoning_message_content(reasoning_id, f"{anomaly_note}.\n"))

        yield ag_ui.encode_sse(ag_ui.reasoning_message_end(reasoning_id))
        yield ag_ui.encode_sse(ag_ui.reasoning_end(reasoning_id))

        # 3. Emit Generative UI Chart via AG-UI TOOL_CALL_*
        chart_id = ag_ui.new_id("chart")
        categories = [r["dimension"] for r in rows]
        values = [r["value"] for r in rows]
        series_type = "line" if plan["chart_type"] in ("line", "area") else "bar"

        chart_spec = ChartSpec(
            chart_id=chart_id,
            title=plan["title"],
            subtitle=plan["subtitle"],
            chart_type=plan["chart_type"],
            x_dimension=plan["group_by"],
            y_metric=plan["metric"],
            y_format=plan["y_format"],
            categories=categories,
            series=[
                ChartSeries(
                    name=plan["metric"].replace("_", " ").title(),
                    type=series_type,  # type: ignore[arg-type]
                    data=values,
                )
            ],
            anomaly_labels=[a.label for a in factsheet.anomalies],
            rows=rows,
            sql=sql,
            factsheet=factsheet,
        )

        tool_call_id = ag_ui.new_id("tc")
        yield ag_ui.encode_sse(ag_ui.tool_call_start(tool_call_id, "render_interactive_chart"))
        yield ag_ui.encode_sse(ag_ui.tool_call_args(tool_call_id, chart_spec.model_dump_json()))
        yield ag_ui.encode_sse(ag_ui.tool_call_end(tool_call_id))
        yield ag_ui.encode_sse(ag_ui.tool_call_result(tool_call_id, chart_spec.model_dump()))

        # Update Shared State with active_chart_id and clear consumed clicked_filter
        yield ag_ui.encode_sse(
            ag_ui.state_delta(
                [
                    {"op": "replace", "path": "/active_chart_id", "value": chart_id},
                    {"op": "replace", "path": "/clicked_filter", "value": None},
                    {"op": "replace", "path": "/transformation_spec", "value": spec.model_dump()},
                ]
            )
        )

        # 4. Synthesize Grounded Insights (Pydantic AI if key set, else Deterministic Narrator)
        ai_out = None
        try:
            ai_out = await synthesize_with_pydantic_ai(user_prompt, meta, chart_spec)
        except Exception as exc:
            logger.warning("AI summary failed: %s", type(exc).__name__)
            yield ag_ui.encode_sse(
                ag_ui.custom_event(
                    "REASONING_STEP",
                    {"id": "step_ai", "label": f"AI summary failed ({describe_ai_error(exc)}). Using the built-in summary.", "status": "done"},
                )
            )
        if ai_out is not None:
            narrative_text = ai_out.markdown_insight
            follow_ups = ai_out.follow_ups
        else:
            narrative_text, follow_ups = _synthesize_deterministic_narrative(plan, chart_spec, spec)

        # Stream TEXT_MESSAGE_* in smooth chunks
        msg_id = ag_ui.new_id("msg")
        yield ag_ui.encode_sse(ag_ui.text_message_start(msg_id))
        tokens = re.findall(r"\S+\s*", narrative_text)
        chunk_size = 6
        for i in range(0, len(tokens), chunk_size):
            chunk = "".join(tokens[i : i + chunk_size])
            yield ag_ui.encode_sse(ag_ui.text_message_content(msg_id, chunk))
            await asyncio.sleep(0.015)
        yield ag_ui.encode_sse(ag_ui.text_message_end(msg_id))

        # 5. Emit Clickable Follow-Up Pills
        yield ag_ui.encode_sse(
            ag_ui.custom_event(
                "FOLLOW_UP_SUGGESTIONS",
                {"items": [f.model_dump() for f in follow_ups]},
            )
        )

        yield ag_ui.encode_sse(
            ag_ui.run_finished(thread_id, run_id, {"status": "completed", "chartId": chart_id})
        )

    except Exception as exc:
        yield ag_ui.encode_sse(ag_ui.run_error(str(exc)))
        yield ag_ui.encode_sse(ag_ui.run_finished(thread_id, run_id, {"status": "error"}))
