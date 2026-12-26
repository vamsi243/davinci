import React from 'react';
import { ArrowUpRight } from 'lucide-react';
import type { DatasetMetadata } from '../types/agui';
import { Composer } from './Composer';

interface EmptyStateProps {
  activeDataset: DatasetMetadata | null;
  onSubmit: (prompt: string) => void;
  onUploadFile: (file: File) => void;
}

const STARTER_PROMPTS = [
  {
    title: 'Why did Q3 revenue drop?',
    subtitle: 'Triggers null-date approval, monthly trend & Z-score audit',
    prompt: 'Why did Q3 revenue drop? Show the monthly trajectory and anomalies.',
  },
  {
    title: 'Product line Pareto concentration',
    subtitle: 'Computes top 3 share of total revenue across all rows',
    prompt: 'Show product line Pareto concentration by revenue.',
  },
  {
    title: 'Regional revenue breakdown',
    subtitle: 'Compare ANZ regions and click any bar to drill down',
    prompt: 'Break down total revenue by region.',
  },
  {
    title: 'What is driving margin?',
    subtitle: 'Runs pairwise Pearson correlations across numeric metrics',
    prompt: 'What numeric columns correlate most strongly with margin_pct?',
  },
];

export const EmptyState: React.FC<EmptyStateProps> = ({
  activeDataset,
  onSubmit,
  onUploadFile,
}) => {
  return (
    <div className="flex h-full flex-col items-center justify-center px-6 py-12">
      <div className="w-full max-w-2xl">
        <div className="mb-8 text-center">
          <h1 className="font-serif text-4xl sm:text-5xl tracking-tight text-ink">
            What would you like to uncover?
          </h1>
          <p className="mt-3 text-sm text-muted">
            Ask a question against your local dataset pointer — zero raw rows ever leave DuckDB.
          </p>
        </div>

        <Composer
          size="large"
          activeDataset={activeDataset}
          onSubmit={onSubmit}
          onUploadFile={onUploadFile}
          placeholder="Ask da’vinci to chart, audit anomalies, or drill into a segment…"
        />

        <div className="mt-6 grid grid-cols-1 sm:grid-cols-2 gap-3">
          {STARTER_PROMPTS.map((item) => (
            <button
              key={item.title}
              onClick={() => onSubmit(item.prompt)}
              className="group flex items-start justify-between gap-3 rounded-xl bg-surface/75 px-4 py-3.5 text-left border border-subtle hover:bg-surface hover:border-ink/20 transition-colors"
            >
              <div className="min-w-0">
                <div className="text-sm font-medium text-ink">{item.title}</div>
                <div className="mt-0.5 text-xs text-muted leading-snug">
                  {item.subtitle}
                </div>
              </div>
              <ArrowUpRight className="h-4 w-4 shrink-0 text-muted group-hover:text-accent transition-colors mt-0.5" />
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};
