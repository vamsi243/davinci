"""Strict Pydantic schemas for da'vinci's pointer architecture and AG-UI outputs."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class ColumnProfile(BaseModel):
    name: str
    dtype: str
    semantic_type: Literal["date", "numeric", "categorical", "id"]
    null_count: int = 0
    null_pct: float = 0.0
    distinct_count: int = 0
    min_value: str | float | None = None
    max_value: str | float | None = None
    sample_values: list[str] = Field(default_factory=list)


class DatasetMetadata(BaseModel):
    """Metadata JSON synced via Shared State — zero raw rows ever leave the pointer store."""

    dataset_id: str
    name: str
    source_format: Literal["parquet", "csv"]
    row_count: int
    column_count: int
    size_bytes: int
    created_at: str
    columns: list[ColumnProfile]
    quality_alerts: list[dict[str, Any]] = Field(default_factory=list)


class TransformationSpec(BaseModel):
    """Mapper/cleaning choices synced between user approvals and DuckDB execution."""

    null_date_strategy: Literal["unresolved", "drop", "impute", "unknown_bucket"] = "unresolved"
    excluded_values: dict[str, list[str]] = Field(default_factory=dict)
    active_filters: dict[str, str] = Field(default_factory=dict)


class ClickedFilter(BaseModel):
    """Payload pushed into Shared State when the user clicks a bar, point, or spike."""

    active_chart_id: str
    dimension: str
    value: str
    series: str | None = None
    metric_name: str | None = None
    metric_value: float | None = None
    action: Literal["explain", "drilldown", "exclude", "custom"] = "explain"
    secondary_filter: dict[str, str] = Field(default_factory=dict)


class SharedState(BaseModel):
    active_dataset_id: str | None = None
    metadata: DatasetMetadata | None = None
    transformation_spec: TransformationSpec = Field(default_factory=TransformationSpec)
    active_chart_id: str | None = None
    clicked_filter: ClickedFilter | None = None


class TrendDelta(BaseModel):
    metric: str
    first_label: str
    last_label: str
    first_value: float
    last_value: float
    overall_change_pct: float
    peak_label: str
    peak_value: float
    trough_label: str
    trough_value: float
    largest_drop_period: str | None = None
    largest_drop_pct: float | None = None
    largest_gain_period: str | None = None
    largest_gain_pct: float | None = None


class ParetoItem(BaseModel):
    label: str
    value: float
    share_pct: float


class ParetoConcentration(BaseModel):
    dimension: str
    metric: str
    total: float
    top_3: list[ParetoItem]
    bottom_3: list[ParetoItem]
    top_3_share_pct: float


class AnomalyFlag(BaseModel):
    label: str
    metric: str
    value: float
    mean: float
    std_dev: float
    z_score: float
    method: Literal["z_score", "iqr"]
    direction: Literal["spike", "drop"]


class CorrelationItem(BaseModel):
    col_a: str
    col_b: str
    pearson_r: float
    strength: Literal["strong", "moderate", "weak"]
    direction: Literal["positive", "negative"]


class StatisticalFactsheet(BaseModel):
    """Verified Python-computed factsheet preventing LLM hallucinated insights."""

    row_count_scanned: int
    aggregated_points: int
    total_metric_value: float | None = None
    mean_metric_value: float | None = None
    trend: TrendDelta | None = None
    pareto: ParetoConcentration | None = None
    anomalies: list[AnomalyFlag] = Field(default_factory=list)
    correlations: list[CorrelationItem] = Field(default_factory=list)


class ChartSeries(BaseModel):
    name: str
    type: Literal["bar", "line", "area", "scatter"] = "bar"
    data: list[float | None]


class ChartSpec(BaseModel):
    """Declarative chart specification rendered live by Apache ECharts in the UI."""

    chart_id: str
    title: str
    subtitle: str
    chart_type: Literal["bar", "line", "area", "horizontal_bar", "scatter"]
    x_dimension: str
    y_metric: str
    y_format: Literal["currency", "number", "percent"] = "currency"
    categories: list[str]
    series: list[ChartSeries]
    anomaly_labels: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    sql: str = ""
    factsheet: StatisticalFactsheet


class FollowUpPrompt(BaseModel):
    label: str
    prompt: str
    intent: Literal["breakdown", "filter", "anomaly", "correlation", "export"] = "breakdown"


class InterruptOption(BaseModel):
    id: str
    label: str
    description: str
    recommended: bool = False


class InterruptPayload(BaseModel):
    interrupt_id: str
    title: str
    description: str
    column: str
    affected_rows: int
    affected_pct: float
    options: list[InterruptOption]
    resume_prompt: str


class AgUiMessage(BaseModel):
    id: str | None = None
    role: Literal["user", "assistant", "system", "tool"]
    content: str


class AgUiRunInput(BaseModel):
    threadId: str = "thread_default"
    runId: str | None = None
    messages: list[AgUiMessage] = Field(default_factory=list)
    state: SharedState = Field(default_factory=SharedState)
    resumeInterrupt: dict[str, Any] | None = None
