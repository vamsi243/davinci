"""Deterministic Insight Engine.

Computes verified statistical factsheets in Python/NumPy so the LLM (or local
narrative synthesizer) never eyeballs charts or hallucinates numbers:
- Trend & Delta (period-over-period growth/drop, peak, trough)
- Concentration / Pareto (Top 3 & Bottom 3 contributors and % share)
- Anomalies & Outliers (Z-score and IQR flags pinpointing exact spikes/drops)
- Correlations (top correlated numeric columns)
"""

from __future__ import annotations

import numpy as np

from app.agent.schemas import (
    AnomalyFlag,
    CorrelationItem,
    ParetoConcentration,
    ParetoItem,
    StatisticalFactsheet,
    TrendDelta,
)


def compute_trend_delta(
    categories: list[str], values: list[float], metric: str
) -> TrendDelta | None:
    filtered = [(c, v) for c, v in zip(categories, values) if c != "Unknown"]
    if len(filtered) < 2:
        return None

    labels = [c for c, _ in filtered]
    vals = [float(v) for _, v in filtered]

    first_val, last_val = vals[0], vals[-1]
    overall_pct = round(((last_val - first_val) / first_val) * 100.0, 2) if first_val else 0.0

    peak_idx = int(np.argmax(vals))
    trough_idx = int(np.argmin(vals))

    largest_drop_period: str | None = None
    largest_drop_pct: float | None = None
    largest_gain_period: str | None = None
    largest_gain_pct: float | None = None

    for i in range(1, len(vals)):
        prev = vals[i - 1]
        if prev == 0:
            continue
        pct = round(((vals[i] - prev) / prev) * 100.0, 2)
        if largest_drop_pct is None or pct < largest_drop_pct:
            largest_drop_pct = pct
            largest_drop_period = f"{labels[i - 1]} → {labels[i]}"
        if largest_gain_pct is None or pct > largest_gain_pct:
            largest_gain_pct = pct
            largest_gain_period = f"{labels[i - 1]} → {labels[i]}"

    return TrendDelta(
        metric=metric,
        first_label=labels[0],
        last_label=labels[-1],
        first_value=round(first_val, 2),
        last_value=round(last_val, 2),
        overall_change_pct=overall_pct,
        peak_label=labels[peak_idx],
        peak_value=round(vals[peak_idx], 2),
        trough_label=labels[trough_idx],
        trough_value=round(vals[trough_idx], 2),
        largest_drop_period=largest_drop_period,
        largest_drop_pct=largest_drop_pct,
        largest_gain_period=largest_gain_period,
        largest_gain_pct=largest_gain_pct,
    )


def compute_pareto(
    categories: list[str], values: list[float], dimension: str, metric: str
) -> ParetoConcentration | None:
    pairs = [(c, float(v)) for c, v in zip(categories, values) if c != "Unknown"]
    if not pairs:
        return None
    total = float(sum(v for _, v in pairs))
    if total == 0:
        return None

    sorted_desc = sorted(pairs, key=lambda x: x[1], reverse=True)
    top_3 = [
        ParetoItem(label=c, value=round(v, 2), share_pct=round((v / total) * 100.0, 1))
        for c, v in sorted_desc[:3]
    ]
    bottom_3 = [
        ParetoItem(label=c, value=round(v, 2), share_pct=round((v / total) * 100.0, 1))
        for c, v in sorted_desc[-3:][::-1]
    ]
    top_3_share = round(sum(item.share_pct for item in top_3), 1)

    return ParetoConcentration(
        dimension=dimension,
        metric=metric,
        total=round(total, 2),
        top_3=top_3,
        bottom_3=bottom_3,
        top_3_share_pct=min(top_3_share, 100.0),
    )


def compute_anomalies(
    categories: list[str], values: list[float], metric: str, z_threshold: float = 1.65
) -> list[AnomalyFlag]:
    pairs = [(c, float(v)) for c, v in zip(categories, values) if c != "Unknown"]
    if len(pairs) < 4:
        return []

    arr = np.array([v for _, v in pairs], dtype=float)
    mean = float(np.mean(arr))
    std = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
    q1, q3 = float(np.percentile(arr, 25)), float(np.percentile(arr, 75))
    iqr = q3 - q1
    lower_iqr = q1 - 1.5 * iqr
    upper_iqr = q3 + 1.5 * iqr

    flags: list[AnomalyFlag] = []
    for label, val in pairs:
        z = round((val - mean) / std, 2) if std > 1e-9 else 0.0
        if abs(z) >= z_threshold:
            flags.append(
                AnomalyFlag(
                    label=label,
                    metric=metric,
                    value=round(val, 2),
                    mean=round(mean, 2),
                    std_dev=round(std, 2),
                    z_score=z,
                    method="z_score",
                    direction="spike" if z > 0 else "drop",
                )
            )
        elif iqr > 0 and (val < lower_iqr or val > upper_iqr):
            flags.append(
                AnomalyFlag(
                    label=label,
                    metric=metric,
                    value=round(val, 2),
                    mean=round(mean, 2),
                    std_dev=round(std, 2),
                    z_score=z,
                    method="iqr",
                    direction="spike" if val > upper_iqr else "drop",
                )
            )

    flags.sort(key=lambda f: abs(f.z_score), reverse=True)
    return flags


def format_correlations(raw_corrs: list[tuple[str, str, float]]) -> list[CorrelationItem]:
    items: list[CorrelationItem] = []
    for col_a, col_b, r in raw_corrs[:5]:
        abs_r = abs(r)
        strength = "strong" if abs_r >= 0.6 else ("moderate" if abs_r >= 0.3 else "weak")
        items.append(
            CorrelationItem(
                col_a=col_a,
                col_b=col_b,
                pearson_r=r,
                strength=strength,  # type: ignore[arg-type]
                direction="positive" if r >= 0 else "negative",
            )
        )
    return items


def build_factsheet(
    rows: list[dict],
    scanned_rows: int,
    dimension: str,
    metric: str,
    is_time_series: bool,
    raw_corrs: list[tuple[str, str, float]] | None = None,
) -> StatisticalFactsheet:
    categories = [str(r["dimension"]) for r in rows]
    values = [float(r["value"]) for r in rows]
    non_unknown_vals = [v for c, v in zip(categories, values) if c != "Unknown"]

    total_val = round(sum(non_unknown_vals), 2) if non_unknown_vals else None
    mean_val = round(float(np.mean(non_unknown_vals)), 2) if non_unknown_vals else None

    trend = compute_trend_delta(categories, values, metric) if is_time_series else None
    pareto = compute_pareto(categories, values, dimension, metric) if not is_time_series else None
    anomalies = compute_anomalies(categories, values, metric)
    correlations = format_correlations(raw_corrs or [])

    return StatisticalFactsheet(
        row_count_scanned=scanned_rows,
        aggregated_points=len(rows),
        total_metric_value=total_val,
        mean_metric_value=mean_val,
        trend=trend,
        pareto=pareto,
        anomalies=anomalies,
        correlations=correlations,
    )
