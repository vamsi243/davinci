import type { ChartType, Colour } from '../types/report';

export interface TemplateCard {
  id: string;
  label: string;
  description: string;
}

export interface WorkspaceSummary {
  id: string;
  name: string;
  status: Status;
  rows: number | null;
  created: string;
}

export type Status = 'reading' | 'ready' | 'cleaning' | 'clean' | 'failed';
export type Kind = 'empty' | 'number' | 'date' | 'yes_no' | 'category' | 'text';

export interface Column {
  key: string;
  header: string;
  kind: Kind;
  filled: number;
  missing: number;
  distinct: number;
  unreadable: number;
  low: string | null;
  high: string | null;
  common: Array<[string, number]>;
  private: boolean;
  notes: string[];
}

export interface ColumnChoice {
  key: string;
  header: string;
  name: string;
  keep: boolean;
}

/** Only the parts the page changes are spelled out. The rest is sent back untouched. */
export interface Rule {
  id: string;
  kind: 'missing' | 'number' | 'date' | 'yes_no' | 'merge' | 'range' | 'fill' | 'need' | 'duplicates' | 'custom';
  column: string | null;
  enabled: boolean;
  source: 'python' | 'ai' | 'you';
  reason: string;
  ask_order?: boolean;
  ask_decimal?: boolean;
  answer?: 'day' | 'month' | 'point' | 'comma' | null;
  low?: number | null;
  high?: number | null;
  value?: number | string | null;
  name?: string;
  instruction?: string;
  [other: string]: unknown;
}

export interface ColumnCheck {
  key: string;
  name: string;
  status: 'matched' | 'different' | 'not_checked';
  blanked: number;
  blanked_values: Array<[string, number, number]>;
  changed: number;
}

export interface Check {
  status: 'matched' | 'different';
  cells: number;
  rows_source: number;
  rows_clean: number;
  removed_duplicates: number;
  removed_blank: Record<string, number>;
  columns: ColumnCheck[];
  file_status: 'matched' | 'different' | 'not_checked';
  file_detail: string;
  seconds: number;
}

export interface CleanColumn {
  name: string;
  type: string;
  distinct: number;
  private: boolean;
}

export interface Query {
  measure: { op: string; column?: string | null; per?: string | null };
  by: Array<{ column: string; bucket?: string | null; edges?: number[] }>;
  filters?: unknown[];
  top?: number | null;
  order?: string;
}

export interface Look {
  title: string;
  comment: string;
  chart_type: ChartType;
  colour: Colour;
}

export interface Point {
  label: string;
  series: string | null;
  value: number | null;
  rows: number | null;
}

export interface StudioReport {
  id: string;
  query: Query | null;
  reading: string;
  measure: string;
  symbol: string;
  percent: boolean;
  over_time: boolean;
  summary: string;
  result: { points: Point[]; total: number | null; groups: number; rows_used: number | null };
  status: 'matched' | 'not_checked';
  detail: string;
  code: string;
  by: 'ai' | 'python';
  stale: boolean;
  doubted: boolean;
  look: Look;
}

export interface ReportView {
  report: StudioReport;
  labels: string[];
  chart_types: ChartType[];
}

export interface WorkspaceView {
  id: string;
  name: string;
  file: string;
  size: number;
  status: Status;
  error: string;
  template: string;
  suggested_template: string;
  seed: number;
  notes: string[];
  description: { row_count: number; duplicates: number; columns: Column[] } | null;
  columns: ColumnChoice[];
  rules: Array<{ rule: Rule; text: string }>;
  blocked: string;
  edited: boolean;
  check: Check | null;
  clean_columns: CleanColumn[];
  clean_by: '' | 'ai' | 'python';
  clean_code: string;
  reports: ReportView[];
  ai: boolean;
  sandboxed: boolean;
}

export interface Table {
  columns: string[];
  rows: Array<Array<string | null>>;
  total: number;
}

export interface LogEntry {
  time: string;
  who: 'python' | 'ai' | 'you';
  step: string;
  what: string;
  detail: Record<string, unknown>;
}

export const count = (n: number | null | undefined) => (n ?? 0).toLocaleString('en-AU');

/** The browser version has no AI, so it shouldn't offer it. */
export const LIGHT = document.documentElement.dataset.light === 'true';
