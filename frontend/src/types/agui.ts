export interface ColumnProfile {
  name: string;
  dtype: string;
  semantic_type: 'date' | 'numeric' | 'categorical' | 'id';
  null_count: number;
  null_pct: number;
  distinct_count: number;
  min_value: string | number | null;
  max_value: string | number | null;
  sample_values: string[];
}

export interface DatasetMetadata {
  dataset_id: string;
  name: string;
  source_format: 'parquet' | 'csv';
  row_count: number;
  column_count: number;
  size_bytes: number;
  created_at: string;
  columns: ColumnProfile[];
  quality_alerts: Array<{
    type: string;
    column: string;
    affected_rows: number;
    affected_pct: number;
    message: string;
  }>;
}

export interface TransformationSpec {
  null_date_strategy: 'unresolved' | 'drop' | 'impute' | 'unknown_bucket';
  excluded_values: Record<string, string[]>;
  active_filters: Record<string, string>;
}

export interface ClickedFilter {
  active_chart_id: string;
  dimension: string;
  value: string;
  series?: string | null;
  metric_name?: string | null;
  metric_value?: number | null;
  action: 'explain' | 'drilldown' | 'exclude' | 'custom';
  secondary_filter?: Record<string, string>;
}

export interface SharedState {
  active_dataset_id: string | null;
  metadata: DatasetMetadata | null;
  transformation_spec: TransformationSpec;
  active_chart_id: string | null;
  clicked_filter: ClickedFilter | null;
}

export interface TrendDelta {
  metric: string;
  first_label: string;
  last_label: string;
  first_value: number;
  last_value: number;
  overall_change_pct: number;
  peak_label: string;
  peak_value: number;
  trough_label: string;
  trough_value: number;
  largest_drop_period: string | null;
  largest_drop_pct: number | null;
  largest_gain_period: string | null;
  largest_gain_pct: number | null;
}

export interface ParetoItem {
  label: string;
  value: number;
  share_pct: number;
}

export interface ParetoConcentration {
  dimension: string;
  metric: string;
  total: number;
  top_3: ParetoItem[];
  bottom_3: ParetoItem[];
  top_3_share_pct: number;
}

export interface AnomalyFlag {
  label: string;
  metric: string;
  value: number;
  mean: number;
  std_dev: number;
  z_score: number;
  method: 'z_score' | 'iqr';
  direction: 'spike' | 'drop';
}

export interface CorrelationItem {
  col_a: string;
  col_b: string;
  pearson_r: number;
  strength: 'strong' | 'moderate' | 'weak';
  direction: 'positive' | 'negative';
}

export interface StatisticalFactsheet {
  row_count_scanned: number;
  aggregated_points: number;
  total_metric_value: number | null;
  mean_metric_value: number | null;
  trend: TrendDelta | null;
  pareto: ParetoConcentration | null;
  anomalies: AnomalyFlag[];
  correlations: CorrelationItem[];
}

export interface ChartSpec {
  chart_id: string;
  title: string;
  subtitle: string;
  chart_type: 'bar' | 'line' | 'area' | 'horizontal_bar' | 'scatter';
  x_dimension: string;
  y_metric: string;
  y_format: 'currency' | 'number' | 'percent';
  categories: string[];
  series: Array<{
    name: string;
    type: 'bar' | 'line' | 'area' | 'scatter';
    data: Array<number | null>;
  }>;
  anomaly_labels: string[];
  rows: Array<{ dimension: string; value: number; row_count: number }>;
  sql: string;
  factsheet: StatisticalFactsheet;
}

export interface FollowUpPrompt {
  label: string;
  prompt: string;
  intent: 'breakdown' | 'filter' | 'anomaly' | 'correlation' | 'export';
}

export interface InterruptOption {
  id: string;
  label: string;
  description: string;
  recommended: boolean;
}

export interface InterruptPayload {
  interrupt_id: string;
  title: string;
  description: string;
  column: string;
  affected_rows: number;
  affected_pct: number;
  options: InterruptOption[];
  resume_prompt: string;
}

export interface ReasoningStep {
  id: string;
  label: string;
  status: 'running' | 'done' | 'paused';
}

export interface ChatTurn {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  createdAt: number;
  clickedFilterContext?: ClickedFilter | null;
  reasoningText?: string;
  reasoningSteps?: ReasoningStep[];
  reasoningDurationMs?: number;
  isReasoning?: boolean;
  chart?: ChartSpec | null;
  interrupt?: InterruptPayload | null;
  interruptResolvedOption?: string | null;
  followUps?: FollowUpPrompt[];
  isStreaming?: boolean;
  error?: string | null;
}

export interface WireEvent {
  id: string;
  timestamp: number;
  type: string;
  name?: string;
  summary: string;
  raw: Record<string, unknown>;
}
