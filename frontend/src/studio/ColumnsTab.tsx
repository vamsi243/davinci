import React, { useEffect, useRef, useState } from 'react';
import { Loader2, Lock, Play, Sparkles, X } from 'lucide-react';
import type { Column, ColumnChoice, Kind, Rule, TemplateCard, WorkspaceView } from './types';
import { count, LIGHT } from './types';
import { message, request } from '../utils/api';
import { button, card, field, Notice, primary } from './ui';

interface Props {
  view: WorkspaceView;
  url: string;
  onView: (view: WorkspaceView) => void;
  onStarted: () => void;
}

const KINDS: Record<Kind, string> = { empty: 'Empty', number: 'Number', date: 'Date', yes_no: 'Yes or no', category: 'Category', text: 'Text' };

const about = (c: Column) => {
  if (c.kind === 'empty') return 'No values';
  if (c.private) return `${count(c.distinct)} different values`;
  if (c.low !== null && c.high !== null) return `${c.low} to ${c.high}`.split(' 00:00:00').join('');
  return c.common.slice(0, 3).map(([v]) => v).join(', ') || `${count(c.distinct)} different values`;
};

export const ColumnsTab: React.FC<Props> = ({ view, url, onView, onStarted }) => {
  const [templates, setTemplates] = useState<TemplateCard[]>([]);
  const [error, setError] = useState('');
  const [working, setWorking] = useState('');
  const [reset, setReset] = useState(0); // redraws the boxes after a refused change
  // Changes are sent one after another, each built on the one before, so quick edits can't overwrite each other.
  const draft = useRef({ columns: view.columns, rules: view.rules.map((r) => r.rule), seed: view.seed });
  const queue = useRef<Promise<void>>(Promise.resolve());
  const waiting = useRef(0);
  const locked = view.status === 'cleaning' || Boolean(working);

  useEffect(() => {
    request<TemplateCard[]>('/api/studio/templates', 'GET').then(setTemplates).catch(() => undefined);
  }, []);
  useEffect(() => {
    if (waiting.current === 0) draft.current = { columns: view.columns, rules: view.rules.map((r) => r.rule), seed: view.seed };
  }, [view]);

  const save = (change: (d: typeof draft.current) => typeof draft.current) => {
    waiting.current += 1;
    queue.current = queue.current.then(async () => {
      const next = change(draft.current);
      try {
        const saved = await request<WorkspaceView>(url, 'PUT', next);
        draft.current = { columns: saved.columns, rules: saved.rules.map((r) => r.rule), seed: saved.seed };
        setError('');
        onView(saved);
      } catch (e) {
        setError(message(e));
        setReset((n) => n + 1);
      } finally {
        waiting.current -= 1;
      }
    });
  };

  const column = (key: string, change: Partial<ColumnChoice>) =>
    save((d) => ({ ...d, columns: d.columns.map((c) => (c.key === key ? { ...c, ...change } : c)) }));
  const rule = (id: string, change: Partial<Rule>) => save((d) => ({ ...d, rules: d.rules.map((r) => (r.id === id ? { ...r, ...change } : r)) }));

  const act = async (what: string, path: string) => {
    setWorking(what);
    setError('');
    await queue.current;
    try {
      onView(await request<WorkspaceView>(`${url}/${path}`, 'POST'));
      setReset((n) => n + 1);
      if (what === 'clean') onStarted();
    } catch (e) {
      setError(message(e));
    } finally {
      setWorking('');
    }
  };

  const details = new Map(view.description!.columns.map((c) => [c.key, c]));
  const kept = new Set(view.columns.filter((c) => c.keep).map((c) => c.key));

  return (
    <div className="space-y-8">
      {error && <Notice>{error}</Notice>}
      {view.edited && view.check && <Notice>You’ve changed names or rules since the last clean. Clean again to use them.</Notice>}

      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-xs text-muted">
          Template
          <select value={view.template} disabled={locked} onChange={(e) => act('template', `template/${e.target.value}`)} className={field}>
            {templates.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label}
                {t.id === view.suggested_template ? ' (suggested)' : ''}
              </option>
            ))}
          </select>
        </label>
        <span className="text-xs text-muted">Changing it resets the names and rules below.</span>
        <button type="button" disabled={!view.ai || locked} onClick={() => act('advice', 'advice')} className={`${button} ml-auto`}>
          {working === 'advice' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5 text-accent" />}
          {view.ai ? 'Ask AI for suggestions' : LIGHT ? 'No AI in the browser version' : 'AI suggestions need a key'}
        </button>
      </div>

      {view.notes.length > 0 && <ul className="list-disc space-y-1 pl-5 text-xs text-muted">{view.notes.map((n) => <li key={n}>{n}</li>)}</ul>}

      <section>
        <h2 className="mb-3 text-sm font-semibold text-ink">Columns</h2>
        <div className={`${card} max-h-[60vh] overflow-auto`}>
          <table className="min-w-full border-separate border-spacing-0 text-xs">
            <thead>
              <tr>
                {['Keep', 'In your file', 'Name to use', 'Kind', 'Values', 'Blank', 'Notes'].map((h) => (
                  <th key={h} className="sticky top-0 z-10 border-b border-subtle bg-rail px-3 py-2 text-left font-medium text-ink">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {view.columns.map((c) => {
                const d = details.get(c.key)!;
                return (
                  <tr key={c.key} className={c.keep ? '' : 'text-muted opacity-60'}>
                    <td className="border-b border-subtle/70 px-3 py-2">
                      <input type="checkbox" aria-label={`Keep ${c.header}`} checked={c.keep} disabled={locked} onChange={(e) => column(c.key, { keep: e.target.checked })} className="accent-accent" />
                    </td>
                    <td className="max-w-[180px] truncate border-b border-subtle/70 px-3 py-2" title={c.header}>{c.header}</td>
                    <td className="border-b border-subtle/70 px-3 py-2">
                      <input
                        key={`${c.name}/${reset}`}
                        defaultValue={c.name}
                        disabled={locked || !c.keep}
                        aria-label={`Name for ${c.header}`}
                        onBlur={(e) => e.target.value.trim() !== c.name && column(c.key, { name: e.target.value })}
                        onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
                        className={`${field} w-44`}
                      />
                    </td>
                    <td className="whitespace-nowrap border-b border-subtle/70 px-3 py-2">{KINDS[d.kind]}</td>
                    <td className="max-w-[240px] truncate border-b border-subtle/70 px-3 py-2" title={about(d)}>{about(d)}</td>
                    <td className="whitespace-nowrap border-b border-subtle/70 px-3 py-2">{d.missing ? count(d.missing) : 'None'}</td>
                    <td className="min-w-[200px] border-b border-subtle/70 px-3 py-2 text-muted">
                      {d.private && <span className="mr-1 inline-flex items-center gap-1"><Lock className="h-3 w-3" /> Hidden from AI.</span>}
                      {d.notes.join('. ')}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h2 className="text-sm font-semibold text-ink">Cleaning rules</h2>
        <p className="mb-3 mt-1 text-xs text-muted">Only ticked rules run. Your uploaded file is never changed.</p>
        <ul className={`${card} divide-y divide-subtle`}>
          {view.rules
            .filter(({ rule: r }) => !r.column || kept.has(r.column))
            .map(({ rule: r, text }) => (
              <li key={r.id} className="px-4 py-3">
                <div className="flex items-start gap-3">
                  <input type="checkbox" aria-label={text} checked={r.enabled} disabled={locked} onChange={(e) => rule(r.id, { enabled: e.target.checked })} className="mt-0.5 accent-accent" />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm text-ink">{text}</p>
                    {(r.reason || r.source === 'ai') && <p className="mt-0.5 text-xs text-muted">{r.source === 'ai' ? 'Suggested by AI. ' : ''}{r.reason}</p>}
                    {r.enabled && r.ask_order && (
                      <Ask name={r.id} question="Is 03/04/2026 the 3rd of April or the 4th of March?" value={r.answer} disabled={locked} onAnswer={(answer) => rule(r.id, { answer })}
                        options={[['day', 'Day first (3 April)'], ['month', 'Month first (March 4)']]} />
                    )}
                    {r.enabled && r.ask_decimal && (
                      <Ask name={r.id} question="What does 1.234 mean in this column?" value={r.answer} disabled={locked} onAnswer={(answer) => rule(r.id, { answer })}
                        options={[['point', 'A little over 1'], ['comma', '1,234']]} />
                    )}
                  </div>
                  {r.source !== 'python' && (
                    <button type="button" aria-label="Remove rule" disabled={locked} onClick={() => save((d) => ({ ...d, rules: d.rules.filter((x) => x.id !== r.id) }))} className="rounded p-1 text-muted hover:text-ink">
                      <X className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </li>
            ))}
        </ul>
        <AddRule view={view} disabled={locked} onAdd={(r) => save((d) => ({ ...d, rules: [...d.rules, r as Rule] }))} />
      </section>

      <div className="flex flex-wrap items-center gap-4 border-t border-subtle pt-5">
        <button type="button" disabled={locked || Boolean(view.blocked)} onClick={() => act('clean', 'clean')} className={primary}>
          {working === 'clean' ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
          {view.check ? 'Clean again' : 'Clean the data'}
        </button>
        <label className="flex items-center gap-2 text-xs text-muted" title="The same seed always picks the same 200 sample rows">
          Sample seed
          <input key={`${view.seed}/${reset}`} type="number" min={0} defaultValue={view.seed} disabled={locked} onBlur={(e) => Number(e.target.value) !== view.seed && save((d) => ({ ...d, seed: Number(e.target.value) }))} className={`${field} w-24`} />
        </label>
        {view.blocked && <span className="text-xs text-amber-ink">{view.blocked}</span>}
      </div>
    </div>
  );
};

interface AskProps {
  name: string;
  question: string;
  value: Rule['answer'];
  disabled: boolean;
  options: Array<[NonNullable<Rule['answer']>, string]>;
  onAnswer: (answer: NonNullable<Rule['answer']>) => void;
}

const Ask: React.FC<AskProps> = ({ name, question, value, disabled, options, onAnswer }) => (
  <fieldset className="mt-2 rounded-lg bg-amber-soft px-3 py-2 text-xs">
    <legend className="sr-only">{question}</legend>
    <span className="font-medium text-amber-ink">{question}</span>
    <div className="mt-1.5 flex flex-wrap gap-4 text-ink">
      {options.map(([key, label]) => (
        <label key={key} className="flex items-center gap-1.5">
          <input type="radio" name={name} checked={value === key} disabled={disabled} onChange={() => onAnswer(key)} className="accent-accent" /> {label}
        </label>
      ))}
    </div>
  </fieldset>
);

const AddRule: React.FC<{ view: WorkspaceView; disabled: boolean; onAdd: (rule: Partial<Rule>) => void }> = ({ view, disabled, onAdd }) => {
  const [kind, setKind] = useState('');
  const [column, setColumn] = useState('');
  const [a, setA] = useState('');
  const [b, setB] = useState('');
  const kinds = new Map(view.description!.columns.map((c) => [c.key, c.kind]));
  const columns = view.columns.filter((c) => c.keep && (kind !== 'range' || kinds.get(c.key) === 'number') && (kind !== 'fill' || !['date', 'yes_no'].includes(kinds.get(c.key)!)));
  const isNumber = kinds.get(column) === 'number';
  const ready =
    kind === 'custom' ? a.trim() && b.trim() : column && (kind === 'need' || (kind === 'range' ? a !== '' || b !== '' : a.trim() && (!isNumber || !Number.isNaN(Number(a)))));

  const add = () => {
    const base = { source: 'you' as const, enabled: true, reason: '' };
    if (kind === 'custom') onAdd({ ...base, kind, name: a.trim(), instruction: b.trim() });
    if (kind === 'need') onAdd({ ...base, kind, column });
    if (kind === 'range') onAdd({ ...base, kind, column, low: a === '' ? null : Number(a), high: b === '' ? null : Number(b) });
    if (kind === 'fill') onAdd({ ...base, kind, column, value: isNumber ? Number(a) : a.trim() });
    setKind('');
    setColumn('');
    setA('');
    setB('');
  };

  return (
    <div className="mt-3 flex flex-wrap items-center gap-2">
      <select aria-label="Add a rule" value={kind} disabled={disabled} onChange={(e) => { setKind(e.target.value); setColumn(''); setA(''); setB(''); }} className={field}>
        <option value="">Add a rule…</option>
        <option value="range">Blank out values outside a limit</option>
        <option value="fill">Fill blanks with a value</option>
        <option value="need">Leave out rows where a column is blank</option>
        <option value="custom" disabled={!view.ai}>New column written by AI{view.ai ? '' : LIGHT ? ' (not in the browser version)' : ' (needs a key)'}</option>
      </select>
      {kind && kind !== 'custom' && (
        <select aria-label="Column" value={column} onChange={(e) => setColumn(e.target.value)} className={field}>
          <option value="">Column…</option>
          {columns.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
        </select>
      )}
      {kind === 'range' && (
        <>
          <input type="number" aria-label="Lowest allowed" placeholder="Lowest" value={a} onChange={(e) => setA(e.target.value)} className={`${field} w-24`} />
          <input type="number" aria-label="Highest allowed" placeholder="Highest" value={b} onChange={(e) => setB(e.target.value)} className={`${field} w-24`} />
        </>
      )}
      {kind === 'fill' && <input aria-label="Value" placeholder="Value" value={a} onChange={(e) => setA(e.target.value)} className={field} />}
      {kind === 'custom' && (
        <>
          <input aria-label="New column name" placeholder="New column name" value={a} onChange={(e) => setA(e.target.value)} className={field} />
          <input aria-label="How to work it out" placeholder="How to work it out" value={b} onChange={(e) => setB(e.target.value)} className={`${field} w-72`} />
        </>
      )}
      {kind && <button type="button" disabled={!ready || disabled} onClick={add} className={button}>Add</button>}
      {kind === 'custom' && <span className="text-xs text-muted">New columns are marked “Not checked”.</span>}
    </div>
  );
};
