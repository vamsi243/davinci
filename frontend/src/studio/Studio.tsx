import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2, Trash2 } from 'lucide-react';
import type { LogEntry, WorkspaceView } from './types';
import { count } from './types';
import { message, request } from '../utils/api';
import { button, Notice } from './ui';
import { ColumnsTab } from './ColumnsTab';
import { DataTab } from './DataTab';
import { ReportsTab } from './ReportsTab';
import { LogTab } from './LogTab';

type Tab = 'columns' | 'data' | 'reports' | 'log';

interface Props {
  id: string;
  onChanged: () => void;
  onDeleted: () => void;
}

const megabytes = (n: number) => (n < 1e6 ? `${Math.max(1, Math.round(n / 1e3))} KB` : `${(n / 1e6).toFixed(1)} MB`);

export const Studio: React.FC<Props> = ({ id, onChanged, onDeleted }) => {
  const url = `/api/studio/workspaces/${id}`;
  const [view, setView] = useState<WorkspaceView | null>(null);
  const [log, setLog] = useState<LogEntry[]>([]);
  const [tab, setTab] = useState<Tab | null>(null);
  const [error, setError] = useState('');
  const [deleting, setDeleting] = useState(false);
  const status = view?.status;
  const busy = status === 'reading' || status === 'cleaning';
  const last = useRef(status);

  const load = useCallback(async () => {
    try {
      const [v, l] = await Promise.all([request<WorkspaceView>(url, 'GET'), request<LogEntry[]>(`${url}/log`, 'GET')]);
      setView(v);
      setLog(l);
    } catch (e) {
      setError(message(e));
    }
  }, [url]);

  useEffect(() => void load(), [load]);

  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(load, 1000);
    return () => clearInterval(timer);
  }, [busy, load]);

  useEffect(() => {
    if (last.current === 'cleaning' && status === 'clean' && !view?.error) setTab('data');
    if (last.current !== status) onChanged();
    last.current = status;
  }, [status, view?.error, onChanged]);

  if (!view) return <div className="p-10 text-sm text-muted">{error || 'Opening…'}</div>;

  const cleaned = view.check !== null;
  const current: Tab = tab ?? (cleaned ? 'reports' : 'columns');
  const tabs: Array<[Tab, string, boolean]> = [
    ['columns', 'Columns and rules', view.description !== null],
    ['data', 'Data', view.description !== null],
    ['reports', 'Reports', cleaned],
    ['log', 'Log', true],
  ];

  const remove = async () => {
    try {
      await request(url, 'DELETE');
      onDeleted();
    } catch (e) {
      setError(message(e));
      setDeleting(false);
    }
  };

  return (
    <div className="mx-auto w-full max-w-7xl px-6 py-8">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h1 className="truncate font-serif text-3xl tracking-tight text-ink">{view.name}</h1>
          <p className="mt-1 text-xs text-muted">
            {view.description ? `${count(view.description.row_count)} rows · ${view.columns.length} columns · ` : ''}
            {megabytes(view.size)}
          </p>
        </div>
        {!busy &&
          (deleting ? (
            <div className="flex items-center gap-2 text-xs text-ink">
              Delete this dataset, its clean table and its reports? This can’t be undone.
              <button type="button" onClick={remove} className={`${button} text-amber-ink`}>Delete</button>
              <button type="button" onClick={() => setDeleting(false)} className={button}>Keep</button>
            </div>
          ) : (
            <button type="button" onClick={() => setDeleting(true)} className={button}><Trash2 className="h-3.5 w-3.5" /> Delete</button>
          ))}
      </header>

      {(error || view.error) && <div className="mt-4"><Notice>{error || view.error}</Notice></div>}

      {busy && (
        <div className="mt-6 rounded-2xl border border-subtle bg-surface p-5" aria-live="polite">
          <p className="flex items-center gap-2 text-sm font-medium text-ink">
            <Loader2 className="h-4 w-4 animate-spin text-accent" />
            {status === 'reading' ? 'Reading every row' : 'Cleaning and checking'}
          </p>
          <ul className="mt-3 space-y-1 text-xs text-muted">
            {log.slice(-5).map((l, i) => <li key={i}>{l.what}</li>)}
          </ul>
        </div>
      )}

      {status !== 'reading' && (
        <>
          <nav className="mt-6 flex gap-1 border-b border-subtle" aria-label="Dataset sections">
            {tabs.map(([key, label, on]) => (
              <button
                key={key}
                type="button"
                disabled={!on}
                aria-current={current === key ? 'page' : undefined}
                onClick={() => setTab(key)}
                className={`-mb-px border-b-2 px-3.5 py-2.5 text-sm font-medium transition-colors disabled:opacity-40 ${
                  current === key ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
                }`}
              >
                {label}
              </button>
            ))}
          </nav>
          <div className="pt-6">
            {current === 'columns' && view.description && <ColumnsTab view={view} url={url} onView={setView} onStarted={load} />}
            {current === 'data' && view.description && <DataTab key={String(cleaned)} view={view} url={url} />}
            {current === 'reports' && cleaned && <ReportsTab view={view} url={url} onReload={load} />}
            {current === 'log' && <LogTab log={log} url={url} />}
          </div>
        </>
      )}
    </div>
  );
};
