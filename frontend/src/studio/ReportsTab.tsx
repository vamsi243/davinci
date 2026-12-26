import React, { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import { Download, Loader2, MessageSquare, Plus } from 'lucide-react';
import type { CleanColumn, Look, Query, ReportView, WorkspaceView } from './types';
import { LIGHT } from './types';
import { message, request } from '../utils/api';
import { button, card, field, Notice } from './ui';
import { ReportCard } from './ReportCard';
import { studioHtml } from './html';

const StudioChat = lazy(() => import('./StudioChat'));

interface Suggested {
  title: string;
  reading: string;
  query: Query;
}

interface Props {
  view: WorkspaceView;
  url: string;
  onReload: () => Promise<void>;
}

export const ReportsTab: React.FC<Props> = ({ view, url, onReload }) => {
  const [suggested, setSuggested] = useState<Suggested[] | null>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [chat, setChat] = useState(view.ai);
  const total = view.reports.length;

  useEffect(() => {
    if (view.status === 'clean') request<Suggested[]>(`${url}/suggested`, 'GET').then(setSuggested).catch((e) => setError(message(e)));
  }, [url, total, view.status, view.check]);

  const act = async (key: string, work: () => Promise<unknown>) => {
    setBusy(key);
    setError('');
    try {
      await work();
      await onReload();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy('');
    }
  };
  const make = (query: Query) => act('make', () => request<ReportView>(`${url}/reports`, 'POST', query));
  const reload = useCallback(() => void onReload(), [onReload]);

  const download = () => {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([studioHtml(view)], { type: 'text/html' }));
    link.download = `${view.name} report.html`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };

  return (
    <div className="flex flex-col gap-6 xl:flex-row xl:items-start">
      <div className="min-w-0 flex-1 space-y-5">
        {error && <Notice>{error}</Notice>}
        <div className="flex flex-wrap items-center gap-2">
          <Builder columns={view.clean_columns} busy={Boolean(busy)} onMake={make} />
          <span className="ml-auto flex gap-2">
            {total > 0 && <button type="button" onClick={download} className={button}><Download className="h-3.5 w-3.5" /> Editable HTML</button>}
            {!LIGHT && <button type="button" aria-pressed={chat} onClick={() => setChat(!chat)} className={button}><MessageSquare className="h-3.5 w-3.5" /> {chat ? 'Hide chat' : 'Open chat'}</button>}
          </span>
        </div>
        {suggested && suggested.length > 0 && (
          <div className="flex flex-wrap gap-2" aria-label="Suggested reports">
            {suggested.slice(0, 8).map((s) => (
              <button key={s.title + s.reading} type="button" title={s.reading} disabled={Boolean(busy)} onClick={() => make(s.query)} className="rounded-full border border-subtle bg-surface px-3 py-1.5 text-xs text-ink hover:border-accent disabled:opacity-50">
                {s.title}
              </button>
            ))}
          </div>
        )}
        {busy === 'make' && <p className="flex items-center gap-2 text-xs text-muted"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Working it out twice</p>}
        {!total && <p className={`${card} p-8 text-center text-sm text-muted`}>Pick a suggestion, build a report{view.ai ? ' or ask in the chat' : ''}.</p>}
        {[...view.reports].reverse().map((r) => (
          <div key={r.report.id} id={`report-${r.report.id}`}>
            <ReportCard
              view={r}
              url={url}
              onLook={(look: Look) => act('look', () => request(`${url}/reports/${r.report.id}`, 'PATCH', look))}
              onDelete={() => act('delete', () => request(`${url}/reports/${r.report.id}`, 'DELETE'))}
            />
          </div>
        ))}
      </div>
      {chat && (
        <aside aria-label="Report chat" className={`${card} h-[70vh] w-full shrink-0 overflow-hidden xl:sticky xl:top-4 xl:w-[380px]`}>
          <Suspense fallback={<p className="p-5 text-sm text-muted">Opening the chat…</p>}>
            {suggested && <StudioChat workspaceId={view.id} suggestions={suggested.slice(0, 3).map((s) => s.title)} onReports={reload} />}
          </Suspense>
        </aside>
      )}
    </div>
  );
};

const OPS = [['sum', 'Total'], ['average', 'Average'], ['median', 'Median'], ['min', 'Lowest'], ['max', 'Highest'], ['count', 'Number of rows'], ['count_distinct', 'Number of different']];
const BUCKETS = ['day', 'week', 'month', 'quarter', 'year', 'weekday'];
const isNumber = (c?: CleanColumn) => c?.type === 'DOUBLE' || c?.type === 'BIGINT';
const isDate = (c?: CleanColumn) => c?.type === 'DATE' || c?.type === 'TIMESTAMP';

const Builder: React.FC<{ columns: CleanColumn[]; busy: boolean; onMake: (query: Query) => void }> = ({ columns, busy, onMake }) => {
  const [open, setOpen] = useState(false);
  const [op, setOp] = useState('sum');
  const [column, setColumn] = useState('');
  const [by, setBy] = useState('');
  const [split, setSplit] = useState('');
  const [bucket, setBucket] = useState('month');
  const measured = columns.filter((c) => op === 'count_distinct' || isNumber(c));
  const groups = columns.filter((c) => !isNumber(c) || c.distinct <= 50);
  const find = (name: string) => columns.find((c) => c.name === name);
  const group = (name: string) => ({ column: name, ...(isDate(find(name)) ? { bucket } : {}) });
  const select = (label: string, value: string, set: (v: string) => void, options: string[][]) => (
    <select aria-label={label} value={value} onChange={(e) => set(e.target.value)} className={field}>
      {options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
    </select>
  );

  if (!open) return <button type="button" onClick={() => setOpen(true)} className={button}><Plus className="h-3.5 w-3.5 text-accent" /> Build a report</button>;
  return (
    <div className={`${card} flex flex-wrap items-center gap-2 px-3 py-2.5 text-xs text-muted`}>
      {select('Measure', op, (v) => { setOp(v); setColumn(''); }, OPS)}
      {op !== 'count' && select('Column', column, setColumn, [['', 'Column…'], ...measured.map((c) => [c.name, c.name])])}
      by {select('Group by', by, (v) => { setBy(v); setSplit(''); }, [['', 'nothing'], ...groups.map((c) => [c.name, c.name])])}
      {by && <>split by {select('Split by', split, setSplit, [['', 'nothing'], ...groups.filter((c) => c.name !== by).map((c) => [c.name, c.name])])}</>}
      {(isDate(find(by)) || isDate(find(split))) && select('Period', bucket, setBucket, BUCKETS.map((b) => [b, `Each ${b}`]))}
      <button
        type="button"
        disabled={busy || (op !== 'count' && !column)}
        onClick={() => onMake({ measure: { op, column: op === 'count' ? null : column }, by: [by, split].filter(Boolean).map(group) })}
        className={button}
      >
        Make it
      </button>
    </div>
  );
};
