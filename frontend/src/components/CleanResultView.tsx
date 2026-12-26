import React from 'react';
import { AlertTriangle, CheckCircle2, Download } from 'lucide-react';
import type { DatasetMetadata } from '../types/agui';
import type { CleanResult } from '../types/intake';

interface CleanResultViewProps {
  result: CleanResult;
  onBack: () => void;
  onAsk: (clean: DatasetMetadata) => void;
  onReport: (runId: string) => void;
}

const rows = (n: number) => `${n.toLocaleString()} ${n === 1 ? 'row' : 'rows'}`;

export const CleanResultView: React.FC<CleanResultViewProps> = ({ result, onBack, onAsk, onReport }) => {
  const { report, dataset, run_id } = result;
  const problems = report.checks.filter((c) => !c.ok).length;
  const downloads = [
    { file: 'clean.csv', label: 'Clean data', show: report.rows_clean > 0 },
    { file: 'bad_rows.csv', label: 'Rows left out', show: report.rows_left_out > 0 },
    { file: 'flags.csv', label: 'Rows to look at', show: report.flags.length > 0 },
    { file: 'transform.py', label: 'Python script', show: true },
  ].filter((d) => d.show);

  return (
    <div className="mx-auto w-full max-w-3xl px-6 py-8">
      <h1 className="font-serif text-4xl tracking-tight text-ink">
        {problems ? 'Your file is cleaned, but check this first' : 'Your file is clean'}
      </h1>
      <p className="mt-2 text-sm text-muted">
        {rows(report.rows_clean)} ready to use, {rows(report.rows_left_out)} left out. Tested on{' '}
        {rows(report.sample_rows_tested)} before running on the whole file.
      </p>

      <ul className="mt-6 divide-y divide-subtle rounded-2xl border border-subtle bg-surface">
        {report.checks.map((c) => (
          <li key={c.label} className="flex items-start gap-3 px-5 py-3.5">
            {c.ok ? (
              <CheckCircle2 aria-label="Passed" className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
            ) : (
              <AlertTriangle aria-label="Needs attention" className="mt-0.5 h-4 w-4 shrink-0 text-amber-ink" />
            )}
            <div>
              <p className="text-sm font-medium text-ink">{c.label}</p>
              <p className={`text-xs ${c.ok ? 'text-muted' : 'text-amber-ink'}`}>{c.detail}</p>
            </div>
          </li>
        ))}
      </ul>

      {report.left_out.length > 0 && (
        <section className="mt-6">
          <h2 className="text-sm font-semibold text-ink">Why rows were left out</h2>
          <ul className="mt-2 space-y-1 text-sm text-muted">
            {report.left_out.map((r) => (
              <li key={r.reason}>
                {r.reason}: {rows(r.rows)}
              </li>
            ))}
          </ul>
        </section>
      )}

      {report.flags.length > 0 && (
        <section className="mt-6">
          <h2 className="text-sm font-semibold text-ink">Kept, but worth a look</h2>
          <ul className="mt-2 space-y-1 text-sm text-muted">
            {report.flags.map((f) => (
              <li key={`${f.field}|${f.issue}`}>
                <span className="text-ink">{f.field}</span>: {f.issue} ({rows(f.rows)})
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="mt-6 flex flex-wrap gap-2">
        {downloads.map((d) => (
          <a
            key={d.file}
            href={`/api/runs/${run_id}/${d.file}`}
            download={d.file}
            className="flex items-center gap-1.5 rounded-lg border border-subtle bg-surface px-3 py-1.5 text-xs font-medium text-ink transition-colors hover:border-accent/50 hover:text-accent"
          >
            <Download className="h-3.5 w-3.5" /> {d.label}
          </a>
        ))}
      </div>

      <div className="mt-8 flex flex-wrap items-center gap-4 pb-6">
        {dataset && (
          <>
            <button
              type="button"
              onClick={() => onReport(run_id)}
              className="rounded-xl bg-accent px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-accent-hover"
            >
              Build a report
            </button>
            <button
              type="button"
              onClick={() => onAsk(dataset)}
              className="rounded-xl border border-subtle bg-surface px-5 py-2.5 text-sm font-medium text-ink transition-colors hover:border-ink/25"
            >
              Ask questions
            </button>
          </>
        )}
        <button type="button" onClick={onBack} className="text-sm font-medium text-accent hover:text-accent-hover">
          Change column matches
        </button>
      </div>
    </div>
  );
};
