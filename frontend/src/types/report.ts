export type Unit = 'money' | 'count' | 'percent';
export type ChartType = 'line' | 'area' | 'column' | 'bar' | 'table';
export type Colour = 'blue' | 'green' | 'violet' | 'orange' | 'magenta';

export interface Suggestions {
  available: Array<{ id: string; title: string; why: string }>;
  unavailable: Array<{ title: string; reason: string }>;
}

/** What a person can change about a chart. */
export interface Look {
  id: string;
  title: string;
  comment: string;
  chart_type: ChartType;
  colour: Colour;
  sort: 'value' | 'name';
  hidden: boolean;
}

/** The numbers. These come from the backend and are never edited. */
export interface AnalysisResult {
  labels: string[];
  values: Array<number | null>;
  unit: Unit;
  metric: string;
  shape: 'time' | 'category' | 'ordered';
  summary: string;
  notes: string[];
  check_ok: boolean;
  check_detail: string;
  sql: string;
}

export interface ReportBlock {
  look: Look;
  result: AnalysisResult;
  chart_types: ChartType[];
}

export interface Report {
  id: string;
  run_id: string;
  created: string;
  title: string;
  intro: string;
  symbol: string;
  source_note: string;
  warnings: string[];
  headlines: Array<{ label: string; value: number | null; unit: Unit }>;
  blocks: ReportBlock[];
  /** Null on reports made before this check existed. */
  source_check: { status: 'matched' | 'different' | 'not_checked'; compared: number; detail: string; wrong: string[] } | null;
}

export interface ReportSummary {
  id: string;
  title: string;
  created: string;
}
