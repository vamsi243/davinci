import React, { useEffect, useState } from 'react';
import { CheckCircle2, Download } from 'lucide-react';
import type { Table, WorkspaceView } from './types';
import { count } from './types';
import { message, request } from '../utils/api';
import { button, card, Grid, Notice } from './ui';
import { RowTrace } from './RowTrace';

interface Sample {
  seed: number;
  rows: Array<{ row: number; why: string; values: Record<string, string | null> }>;
}

const PAGE = 50;

export const DataTab: React.FC<{ view: WorkspaceView; url: string }> = ({ view, url }) => {
  const check = view.check;
  const [which, setWhich] = useState<'clean' | 'source' | 'sample'>(check ? 'clean' : 'source');
  const [offset, setOffset] = useState(0);
  const [table, setTable] = useState<Table | null>(null);
  const [row, setRow] = useState<number | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let live = true;
    setError('');
    const headers = view.description!.columns;
    const wanted =
      which === 'sample'
        ? request<Sample>(`${url}/sample`, 'GET').then((s) => ({
            columns: ['_row', 'Why it was picked', ...headers.map((c) => c.header)],
            rows: s.rows.map((r) => [String(r.row), r.why, ...headers.map((c) => r.values[c.key])]),
            total: s.rows.length,
          }))
        : request<Table>(`${url}/rows/${which}?offset=${offset}&limit=${PAGE}`, 'GET');
    wanted.then((t) => live && setTable(t)).catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
  }, [url, which, offset, view.description, view.seed, check]);

  const removed = check ? Object.entries(check.removed_blank) : [];
  const blanked = check?.columns.filter((c) => c.blanked > 0) ?? [];
  const unchecked = check?.columns.filter((c) => c.status === 'not_checked') ?? [];

  return (
    <div className="space-y-6">
      {error && <Notice>{error}</Notice>}
      {check && (
        <section className={`${card} p-5`}>
          <p className="flex items-center gap-2 text-sm font-semibold text-ink">
            <CheckCircle2 className="h-4 w-4 text-accent" /> {count(check.cells)} values were worked out twice, and all match
          </p>
          <ul className="mt-2 space-y-1 text-xs text-muted">
            <li>{count(check.rows_source)} rows in your file, {count(check.rows_clean)} in the clean table.</li>
            {check.removed_duplicates > 0 && <li>{count(check.removed_duplicates)} exact duplicate rows left out.</li>}
            {removed.map(([name, n]) => <li key={name}>{count(n)} rows left out because {name} was blank.</li>)}
            {blanked.map((c) => (
              <li key={c.key}>
                {c.name}: {count(c.blanked)} unreadable or out-of-range values became blank, such as{' '}
                {c.blanked_values.slice(0, 3).map(([v, , first], i) => (
                  <React.Fragment key={v}>
                    {i > 0 && ', '}
                    <button type="button" onClick={() => setRow(first)} className="font-medium text-accent hover:underline">“{v}” (row {count(first)})</button>
                  </React.Fragment>
                ))}
                .
              </li>
            ))}
            {unchecked.map((c) => <li key={c.key} className="text-amber-ink">{c.name}: written by AI, not checked.</li>)}
            {check.file_detail && <li>{check.file_detail}</li>}
            <li>The cleaning code was written by {view.clean_by === 'ai' ? 'AI' : 'da’vinci, without AI'}.</li>
          </ul>
          <div className="mt-4 flex flex-wrap gap-2">
            {[['clean.csv', 'Clean data (CSV)'], ['clean.parquet', 'Clean data (Parquet)'], ['left_out.csv', 'Rows left out']].map(([file, label]) => (
              <a key={file} href={`${url}/download/${file}`} className={button}><Download className="h-3.5 w-3.5" /> {label}</a>
            ))}
          </div>
        </section>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex gap-1.5">
          {(['clean', 'source', 'sample'] as const).filter((w) => w !== 'clean' || check).map((w) => (
            <button key={w} type="button" aria-pressed={which === w} onClick={() => { setWhich(w); setOffset(0); }} className={`${button} ${which === w ? '!border-accent bg-accent-soft' : ''}`}>
              {{ clean: 'Clean table', source: 'Your file', sample: 'Sample the AI may see' }[w]}
            </button>
          ))}
        </div>
        {table && which !== 'sample' && (
          <div className="flex items-center gap-2 text-xs text-muted">
            {count(table.total ? offset + 1 : 0)} to {count(Math.min(offset + PAGE, table.total))} of {count(table.total)}
            <button type="button" disabled={offset === 0} onClick={() => setOffset(offset - PAGE)} className={button}>Previous</button>
            <button type="button" disabled={offset + PAGE >= table.total} onClick={() => setOffset(offset + PAGE)} className={button}>Next</button>
          </div>
        )}
      </div>
      {check && <p className="-mt-3 text-xs text-muted">Click a row number to compare it with your file.</p>}
      {table && <Grid columns={table.columns} rows={table.rows} onRow={check ? setRow : undefined} />}
      {row !== null && <RowTrace url={url} row={row} onClose={() => setRow(null)} />}
    </div>
  );
};
