import type { DatasetMetadata } from './agui';

export interface Suggestion {
  field: string;
  label: string;
  description: string;
  required: boolean;
  column: string | null;
  confidence: number;
  status: 'high' | 'confirm' | 'unmapped';
  source: 'rules' | 'ai';
  reason: string;
  examples: string[];
}

export interface Question {
  id: string;
  column: string;
  text: string;
  options: Array<{ id: string; label: string }>;
}

export interface MappingChoice {
  columns: Record<string, string | null>;
  answers: Record<string, string>;
}

export interface MappingCheck {
  errors: string[];
  warnings: Record<string, string>;
  questions: Question[];
}

export interface CleanResult {
  run_id: string;
  report: {
    rows_in_file: number;
    rows_clean: number;
    rows_left_out: number;
    sample_rows_tested: number;
    checks: Array<{ label: string; ok: boolean; detail: string }>;
    left_out: Array<{ reason: string; rows: number }>;
    flags: Array<{ field: string; issue: string; rows: number }>;
  };
  dataset: DatasetMetadata | null;
}

export interface IntakeResult {
  mapping: { suggestions: Suggestion[]; unused_columns: string[] };
  sample: { masked_columns: string[] };
  profile: {
    row_count: number;
    columns: Array<{ header: string; top_values: Array<[string, number]> }>;
  };
  ai_available: boolean;
  saved: MappingChoice | null;
}
