import React, { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, ArrowDown, ArrowUp, Download, EyeOff, Loader2, MessageSquare, X } from 'lucide-react';
import type { ChartType, Colour, Look, Report, ReportBlock } from '../types/report';
import { message, request } from '../utils/api';
import { COLOURS, exact, points, short } from '../utils/reportChart';
import { CHECK_TITLES, OLD_REPORT, reportHtml } from '../utils/reportHtml';
import { applyChanges, type ReportChanges } from '../utils/reportChanges';
import { ReportChart } from './ReportChart';

const ReportChat = lazy(() => import('./ReportChat'));

interface ReportViewProps {
  reportId: string;
  aiReady: boolean;
  onSaved: () => void;
}

const TYPE_NAMES: Record<ChartType, string> = { line: 'Line', area: 'Area', column: 'Columns', bar: 'Bars', table: 'Table' };
const SAVE_DELAY = 600;

const quiet = 'w-full resize-none overflow-hidden rounded-lg border border-transparent bg-transparent px-2 -mx-2 hover:border-subtle focus:border-accent focus:outline-none';
const grow = { fieldSizing: 'content' } as React.CSSProperties; // text boxes grow as you type
const control = 'rounded-lg border border-subtle bg-surface px-2 py-1 text-xs text-ink focus:border-accent focus:outline-none';
const icon = 'rounded-lg p-1.5 text-muted transition-colors hover:bg-subtle hover:text-ink disabled:opacity-30';

export const ReportView: React.FC<ReportViewProps> = ({ reportId, aiReady, onSaved }) => {
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<'saved' | 'saving' | 'failed'>('saved');
  const [chatOpen, setChatOpen] = useState(false);
  const [chatUsed, setChatUsed] = useState(false); // once opened it stays loaded, so closing it keeps the conversation
  const current = useRef<Report | null>(null);
  const unsaved = useRef<Report | null>(null);
  const timer = useRef<number>();
  const saving = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => {
    let live = true;
    request<Report>(`/api/reports/${reportId}`, 'GET')
      .then((r) => {
        if (!live) return;
        current.current = r;
        setReport(r);
      })
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
  }, [reportId]);

  // One save at a time, always with the newest version, so an older save can't land last.
  const save = useCallback(
    (leaving = false) => {
      window.clearTimeout(timer.current);
      saving.current = saving.current.then(async () => {
        const next = unsaved.current;
        if (!next) return;
        unsaved.current = null;
        try {
          const edit = { title: next.title, intro: next.intro, looks: next.blocks.map((b) => b.look) };
          await request(`/api/reports/${next.id}`, 'PUT', edit, leaving);
          if (!unsaved.current) setSaveState('saved');
          onSaved();
        } catch {
          unsaved.current = unsaved.current ?? next;
          setSaveState('failed');
        }
      });
    },
    [onSaved],
  );

  useEffect(() => {
    const leave = () => save(true);
    window.addEventListener('pagehide', leave);
    return () => {
      window.removeEventListener('pagehide', leave);
      leave();
    };
  }, [save]);

  if (error) return <p className="mx-auto max-w-3xl px-6 py-8 text-sm text-amber-ink">{error}</p>;
  if (!report) {
    return (
      <p className="mx-auto flex max-w-3xl items-center gap-2 px-6 py-8 text-sm text-muted">
        <Loader2 className="h-4 w-4 animate-spin" /> Opening the report…
      </p>
    );
  }

  const change = (next: Report) => {
    current.current = next;
    setReport(next);
    unsaved.current = next;
    setSaveState('saving');
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(save, SAVE_DELAY);
  };
  // The chat answers seconds later, so start from the report as it is then.
  const onChatChanges = (changes: ReportChanges, undo: boolean) => change(applyChanges(current.current!, changes, undo));
  const setLook = (id: string, look: Partial<Look>) =>
    change({ ...report, blocks: report.blocks.map((b) => (b.look.id === id ? { ...b, look: { ...b.look, ...look } } : b)) });

  const shown = report.blocks.filter((b) => !b.look.hidden);
  const hidden = report.blocks.filter((b) => b.look.hidden);

  const move = (at: number, by: number) => {
    const order = [...shown];
    [order[at], order[at + by]] = [order[at + by], order[at]];
    change({ ...report, blocks: [...order, ...hidden] });
  };

  const download = () => {
    const url = URL.createObjectURL(new Blob([reportHtml(report)], { type: 'text/html' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `${report.title.replace(/[^\p{L}\p{N} _-]/gu, '').trim() || 'report'}.html`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="flex h-full">
      <div className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl px-6 py-8">
          <div className="flex items-center gap-2">
            <p role="status" className={`mr-auto text-xs ${saveState === 'failed' ? 'text-amber-ink' : 'text-muted'}`}>
              {saveState === 'saved' && 'All changes saved'}
              {saveState === 'saving' && 'Saving…'}
              {saveState === 'failed' && (
                <>
                  Your last change wasn’t saved.{' '}
                  <button type="button" className="font-medium underline" onClick={() => save()}>
                    Try again
                  </button>
                </>
              )}
            </p>
            {!chatOpen && (
              <button
                type="button"
                onClick={() => {
                  setChatOpen(true);
                  setChatUsed(true);
                }}
                className="flex items-center gap-1.5 rounded-lg border border-subtle bg-surface px-3.5 py-2 text-xs font-medium text-ink transition-colors hover:border-ink/25"
              >
                <MessageSquare className="h-3.5 w-3.5 text-accent" /> Edit with chat
              </button>
            )}
            <button
              type="button"
              onClick={download}
              className="flex items-center gap-1.5 rounded-lg bg-accent px-3.5 py-2 text-xs font-medium text-white transition-colors hover:bg-accent-hover"
            >
              <Download className="h-3.5 w-3.5" /> Download report
            </button>
          </div>

          <textarea
            aria-label="Report title"
            rows={1}
            style={grow}
            maxLength={200}
            value={report.title}
            onChange={(e) => change({ ...report, title: e.target.value.replace(/\n/g, ' ') })}
            className={`${quiet} mt-4 font-serif text-4xl tracking-tight text-ink`}
          />
          <textarea
            aria-label="Introduction"
            rows={1}
            style={grow}
            maxLength={4000}
            placeholder="Add an introduction"
            value={report.intro}
            onChange={(e) => change({ ...report, intro: e.target.value })}
            className={`${quiet} mt-1 py-1 text-sm text-ink placeholder:text-muted`}
          />

          <p className="mt-3 text-xs text-muted">
            <span className={`font-medium ${report.source_check?.status === 'matched' ? 'text-accent' : 'text-amber-ink'}`}>
              {CHECK_TITLES[report.source_check?.status ?? 'not_checked']}
            </span>{' '}
            {report.source_check?.detail ?? OLD_REPORT}
          </p>

          {report.warnings.map((w) => (
            <p key={w} className="mt-3 flex items-start gap-2 rounded-xl bg-amber-soft px-4 py-3 text-sm text-amber-ink">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /> {w}
            </p>
          ))}

          <dl className="mt-5 grid grid-cols-[repeat(auto-fit,minmax(130px,1fr))] gap-3">
            {report.headlines.map((h) => (
              <div key={h.label} className="rounded-xl border border-subtle bg-surface px-4 py-3">
                <dt className="text-xs text-muted">{h.label}</dt>
                <dd className="mt-0.5 text-2xl font-semibold text-ink" title={exact(h.value, h.unit, report.symbol)}>
                  {short(h.value, h.unit, report.symbol)}
                </dd>
              </div>
            ))}
          </dl>

          {shown.map((block, i) => (
            <BlockCard
              key={block.look.id}
              block={block}
              symbol={report.symbol}
              onLook={(look) => setLook(block.look.id, look)}
              onUp={i > 0 ? () => move(i, -1) : undefined}
              onDown={i < shown.length - 1 ? () => move(i, 1) : undefined}
            />
          ))}

          {hidden.length > 0 && (
            <div className="mt-5 flex flex-wrap items-center gap-2 text-xs text-muted">
              Hidden:
              {hidden.map((b) => (
                <button key={b.look.id} type="button" onClick={() => setLook(b.look.id, { hidden: false })} className={`${control} hover:border-accent/50`}>
                  Show {b.look.title || 'untitled chart'}
                </button>
              ))}
            </div>
          )}
          <p className="mt-6 pb-6 text-xs text-muted">{report.source_note}</p>
        </div>
      </div>
      {chatUsed && (
        <aside aria-label="Report chat" className={`${chatOpen ? 'flex' : 'hidden'} w-[340px] shrink-0 flex-col border-l border-subtle bg-surface`}>
          <div className="flex items-center justify-between border-b border-subtle px-4 py-3">
            <h2 className="text-sm font-semibold text-ink">Edit with chat</h2>
            <button type="button" title="Close chat" aria-label="Close chat" onClick={() => setChatOpen(false)} className={icon}>
              <X className="h-4 w-4" />
            </button>
          </div>
          {aiReady ? (
            <div className="min-h-0 flex-1">
              <Suspense fallback={<p className="p-4 text-sm text-muted">Opening the chat…</p>}>
                <ReportChat report={report} onChanges={onChatChanges} />
              </Suspense>
            </div>
          ) : (
            <p className="p-4 text-sm text-muted">
              The chat needs an AI key. Add one to <code className="text-ink">backend/.env</code> and restart the backend. You can still edit
              everything with the buttons.
            </p>
          )}
        </aside>
      )}
    </div>
  );
};

interface BlockCardProps {
  block: ReportBlock;
  symbol: string;
  onLook: (look: Partial<Look>) => void;
  onUp?: () => void;
  onDown?: () => void;
}

const BlockCard: React.FC<BlockCardProps> = ({ block, symbol, onLook, onUp, onDown }) => {
  const { look, result } = block;
  const isTable = look.chart_type === 'table';
  const numbers = (
    <table className="mt-3 w-full text-sm">
      <thead>
        <tr className="border-b border-subtle text-xs text-muted">
          <th className="py-1.5 text-left font-medium">
            <span className="sr-only">Group</span>
          </th>
          <th className="py-1.5 text-right font-medium">{result.metric}</th>
        </tr>
      </thead>
      <tbody>
        {points(result, look).map((p) => (
          <tr key={p.label} className="border-b border-subtle last:border-0">
            <td className="py-1.5 text-ink">{p.label}</td>
            <td className="py-1.5 text-right tabular-nums text-ink">{exact(p.value, result.unit, symbol)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );

  return (
    <section aria-label={look.title} className="relative mt-5 rounded-2xl border border-subtle bg-surface p-5">
      <div className="flex items-start gap-2">
        <textarea
          aria-label="Chart title"
          rows={1}
          style={grow}
          maxLength={200}
          value={look.title}
          onChange={(e) => onLook({ title: e.target.value.replace(/\n/g, ' ') })}
          className={`${quiet} text-lg font-semibold text-ink`}
        />
        <button type="button" title="Move up" aria-label="Move up" disabled={!onUp} onClick={onUp} className={icon}>
          <ArrowUp className="h-4 w-4" />
        </button>
        <button type="button" title="Move down" aria-label="Move down" disabled={!onDown} onClick={onDown} className={icon}>
          <ArrowDown className="h-4 w-4" />
        </button>
        <button type="button" title="Hide" aria-label="Hide" onClick={() => onLook({ hidden: true })} className={icon}>
          <EyeOff className="h-4 w-4" />
        </button>
      </div>
      <p className="text-sm text-muted">{result.summary}</p>

      <div className="mt-3 flex flex-wrap items-center gap-3">
        <select aria-label="Chart type" value={look.chart_type} onChange={(e) => onLook({ chart_type: e.target.value as ChartType })} className={control}>
          {block.chart_types.map((t) => (
            <option key={t} value={t}>
              {TYPE_NAMES[t]}
            </option>
          ))}
        </select>
        {result.shape === 'category' && (
          <select aria-label="Order" value={look.sort} onChange={(e) => onLook({ sort: e.target.value as Look['sort'] })} className={control}>
            <option value="value">Largest first</option>
            <option value="name">A to Z</option>
          </select>
        )}
        {!isTable && (
          <div role="group" aria-label="Colour" className="flex items-center gap-1.5">
            {(Object.keys(COLOURS) as Colour[]).map((c) => (
              <button
                key={c}
                type="button"
                title={c}
                aria-label={c}
                aria-pressed={look.colour === c}
                onClick={() => onLook({ colour: c })}
                style={{ backgroundColor: COLOURS[c] }}
                className={`h-5 w-5 rounded-full ${look.colour === c ? 'ring-2 ring-ink ring-offset-2' : ''}`}
              />
            ))}
          </div>
        )}
      </div>

      {isTable ? numbers : <div className="mt-4"><ReportChart result={result} look={look} symbol={symbol} /></div>}

      {result.notes.map((n) => (
        <p key={n} className="mt-2 text-xs text-muted">
          {n}
        </p>
      ))}
      <textarea
        aria-label="Comment"
        rows={1}
        style={grow}
        maxLength={4000}
        placeholder="Add a comment"
        value={look.comment}
        onChange={(e) => onLook({ comment: e.target.value })}
        className={`${quiet} mt-2 py-1 text-sm text-ink placeholder:text-muted`}
      />
      <details className="mt-1 text-xs text-muted">
        <summary className="cursor-pointer">Numbers and how they were worked out</summary>
        {!isTable && numbers}
        <p className={`mt-3 ${result.check_ok ? '' : 'text-amber-ink'}`}>Check: {result.check_detail}.</p>
        <pre className="mt-2 overflow-x-auto rounded-lg bg-ground p-3 font-mono text-[11px] text-ink">{result.sql}</pre>
      </details>
    </section>
  );
};
