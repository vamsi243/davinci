import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Loader2, Sparkles, X } from 'lucide-react';
import type { DatasetMetadata } from '../types/agui';
import { message, request } from '../utils/api';
import { CleanResultView } from './CleanResultView';
import type { CleanResult, IntakeResult, MappingCheck, MappingChoice, Suggestion } from '../types/intake';

interface MappingScreenProps {
  dataset: DatasetMetadata;
  onClose: () => void;
  onCleaned: (clean: DatasetMetadata) => void;
  onAsk: (clean: DatasetMetadata) => void;
  onReport: (runId: string) => void;
}

export const MappingScreen: React.FC<MappingScreenProps> = ({ dataset, onClose, onCleaned, onAsk, onReport }) => {
  const base = `/api/datasets/${dataset.dataset_id}`;
  const [intake, setIntake] = useState<IntakeResult | null>(null);
  const [columns, setColumns] = useState<MappingChoice['columns']>({});
  const [answers, setAnswers] = useState<MappingChoice['answers']>({});
  const [aiHints, setAiHints] = useState<Record<string, Suggestion>>({});
  const [aiState, setAiState] = useState<'idle' | 'running' | 'done'>('idle');
  const [aiError, setAiError] = useState<string | null>(null);
  const [check, setCheck] = useState<MappingCheck | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<CleanResult | null>(null);
  // Fields the user has changed. AI suggestions that arrive later must not overwrite them.
  const touched = useRef(new Set<string>());

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const result = await request<IntakeResult>(`${base}/intake`);
        if (!live) return;
        const suggested = Object.fromEntries(result.mapping.suggestions.map((s) => [s.field, s.column]));
        setIntake(result);
        setColumns(result.saved ? result.saved.columns : suggested);
        setAnswers(result.saved ? result.saved.answers : {});

        const gaps = result.mapping.suggestions.some((s) => !s.column) && result.mapping.unused_columns.length > 0;
        if (result.saved || !result.ai_available || !gaps) return;
        setAiState('running');
        const ai = await request<{ suggestions: Suggestion[]; error: string | null }>(`${base}/intake/ai`);
        if (!live) return;
        setAiError(ai.error);
        setAiHints(Object.fromEntries(ai.suggestions.map((s) => [s.field, s])));
        setColumns((prev) => {
          const next = { ...prev };
          for (const s of ai.suggestions) {
            const free = !Object.values(next).includes(s.column);
            if (!next[s.field] && free && !touched.current.has(s.field)) next[s.field] = s.column;
          }
          return next;
        });
        setAiState('done');
      } catch (e) {
        if (!live) return;
        setError(message(e));
        setAiState('done');
      }
    })();
    return () => {
      live = false;
    };
  }, [base]);

  // Re-check the data whenever a choice changes, so questions match what is on screen.
  useEffect(() => {
    if (!intake) return;
    let live = true;
    setCheck(null);
    request<MappingCheck>(`${base}/mapping/check`, 'POST', { columns, answers: {} })
      .then((c) => live && setCheck(c))
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
  }, [base, intake, columns]);

  const choose = (field: string, column: string | null) => {
    touched.current.add(field);
    setError(null);
    setColumns((prev) => {
      const next = { ...prev, [field]: column };
      for (const other of Object.keys(next)) {
        if (column && other !== field && next[other] === column) next[other] = null; // a column has one use
      }
      return next;
    });
  };

  const confirm = async () => {
    setSaving(true);
    setError(null);
    try {
      await request(`${base}/mapping`, 'PUT', { columns, answers });
      const cleaned = await request<CleanResult>(`${base}/clean`);
      setResult(cleaned);
      if (cleaned.dataset) onCleaned(cleaned.dataset);
    } catch (e) {
      setError(message(e));
    } finally {
      setSaving(false);
    }
  };

  if (!intake) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-sm text-muted" role="status">
        {error ? (
          <>
            <p className="text-amber-ink">{error}</p>
            <button type="button" onClick={onClose} className="font-medium text-accent hover:text-accent-hover">
              Go back
            </button>
          </>
        ) : (
          <>
            <Loader2 className="h-5 w-5 animate-spin text-accent" />
            Reading all {dataset.row_count.toLocaleString()} rows…
          </>
        )}
      </div>
    );
  }

  if (result) {
    return <CleanResultView result={result} onBack={() => setResult(null)} onAsk={onAsk} onReport={onReport} />;
  }

  const masked = new Set(intake.sample.masked_columns);
  const examplesFor = (header: string) =>
    masked.has(header)
      ? 'Private values, hidden'
      : intake.profile.columns
          .find((c) => c.header === header)
          ?.top_values.slice(0, 3)
          .map(([v]) => v)
          .join(', ');
  const used = new Set(Object.values(columns).filter(Boolean));
  const unused = intake.profile.columns.filter((c) => !used.has(c.header));
  const unanswered = check?.questions.filter((q) => !answers[`${q.id}|${q.column}`]).length ?? 0;
  const ready = check !== null && check.errors.length === 0 && unanswered === 0 && aiState !== 'running';

  const badge = (s: Suggestion) => {
    const column = columns[s.field];
    if (!column) return s.required ? { text: 'Needed', tone: 'text-amber-ink' } : { text: 'Not in this file', tone: 'text-muted' };
    if (intake.saved?.columns[s.field] === column) return { text: 'Same as last time', tone: 'text-accent' };
    const hint = aiHints[s.field];
    if (hint?.column === column) return { text: 'AI suggestion, please check', tone: 'text-amber-ink', reason: hint.reason };
    if (s.column === column) {
      return s.status === 'high'
        ? { text: 'Strong match', tone: 'text-accent', reason: s.reason }
        : { text: 'Please check', tone: 'text-amber-ink', reason: s.reason };
    }
    return { text: 'Your choice', tone: 'text-ink' };
  };

  return (
    <div className="mx-auto w-full max-w-3xl px-6 py-8">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="font-serif text-4xl tracking-tight text-ink">Match your columns</h1>
          <p className="mt-2 text-sm text-muted">
            Check that each item points to the right column in {dataset.name} ({dataset.row_count.toLocaleString()} rows).
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="rounded-lg p-2 text-muted hover:bg-subtle hover:text-ink transition-colors"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="mt-5 space-y-2 text-sm" aria-live="polite">
        {intake.saved && (
          <p className="rounded-xl bg-accent-soft px-4 py-3 text-ink">
            You confirmed a file with these columns before, so we filled in the same choices.
          </p>
        )}
        {aiState === 'running' && (
          <p className="flex items-center gap-2 rounded-xl bg-surface px-4 py-3 text-muted border border-subtle">
            <Loader2 className="h-4 w-4 animate-spin text-accent" /> AI is looking at the columns we couldn’t match…
          </p>
        )}
        {aiState === 'done' && aiError && (
          <p className="rounded-xl bg-amber-soft px-4 py-3 text-amber-ink">
            AI help failed: {aiError}. You can still choose the columns yourself.
          </p>
        )}
        {!intake.ai_available && !intake.saved && intake.mapping.suggestions.some((s) => !s.column) && (
          <p className="rounded-xl bg-surface px-4 py-3 text-muted border border-subtle">
            AI help is off because no API key is set. Choose any missing columns yourself.
          </p>
        )}
        {intake.ai_available && (
          <p className="flex items-center gap-2 px-1 text-xs text-muted">
            <Sparkles className="h-3.5 w-3.5" /> AI sees column names, statistics and a small sample with private values
            masked, not your file.
          </p>
        )}
      </div>

      <ul className="mt-5 divide-y divide-subtle rounded-2xl border border-subtle bg-surface">
        {intake.mapping.suggestions.map((s) => {
          const b = badge(s);
          const column = columns[s.field] ?? '';
          const warning = check?.warnings[s.field];
          return (
            <li key={s.field} className="grid grid-cols-1 gap-3 px-5 py-4 sm:grid-cols-2">
              <div>
                <label htmlFor={`map-${s.field}`} className="text-sm font-medium text-ink">
                  {s.label}
                  {s.required && <span className="font-normal text-muted"> (needed)</span>}
                </label>
                <p className="mt-0.5 text-xs text-muted">{s.description}</p>
              </div>
              <div className="min-w-0">
                <select
                  id={`map-${s.field}`}
                  value={column}
                  onChange={(e) => choose(s.field, e.target.value || null)}
                  className="w-full rounded-lg border border-subtle bg-ground px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent"
                >
                  <option value="">Not in this file</option>
                  {intake.profile.columns.map((c) => (
                    <option key={c.header} value={c.header}>
                      {c.header}
                    </option>
                  ))}
                </select>
                <p className="mt-1.5 text-xs text-muted">
                  <span className={`font-medium ${b.tone}`}>{b.text}</span>
                  {b.reason && <span> · {b.reason}</span>}
                </p>
                {column && <p className="mt-0.5 truncate text-xs text-muted">Examples: {examplesFor(column) || 'empty column'}</p>}
                {warning && (
                  <p className="mt-1 flex items-start gap-1.5 text-xs text-amber-ink">
                    <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" /> {warning}
                  </p>
                )}
              </div>
            </li>
          );
        })}
      </ul>

      {check && check.questions.length > 0 && (
        <section className="mt-6 space-y-3">
          <h2 className="text-sm font-semibold text-ink">A few questions about your data</h2>
          {check.questions.map((q) => {
            const key = `${q.id}|${q.column}`;
            return (
              <fieldset key={key} className="relative rounded-2xl border border-amber-ink/30 bg-surface px-5 py-4">
                <legend className="sr-only">{q.text}</legend>
                <p className="text-sm text-ink">{q.text}</p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {q.options.map((o) => (
                    <label
                      key={o.id}
                      className={`relative cursor-pointer rounded-lg border px-3 py-1.5 text-sm transition-colors focus-within:ring-1 focus-within:ring-accent ${
                        answers[key] === o.id ? 'border-accent bg-accent-soft text-ink' : 'border-subtle bg-ground text-muted hover:border-accent/60'
                      }`}
                    >
                      <input
                        type="radio"
                        name={key}
                        className="sr-only"
                        checked={answers[key] === o.id}
                        onChange={() => {
                          setAnswers((prev) => ({ ...prev, [key]: o.id }));
                        }}
                      />
                      {o.label}
                    </label>
                  ))}
                </div>
              </fieldset>
            );
          })}
        </section>
      )}

      {unused.length > 0 && (
        <p className="mt-5 text-xs text-muted">Columns not used: {unused.map((c) => c.header).join(', ')}</p>
      )}

      <div className="mt-6 flex flex-wrap items-center gap-4 pb-6">
        <button
          type="button"
          onClick={confirm}
          disabled={!ready || saving}
          className="rounded-xl bg-accent px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-40"
        >
          {saving ? 'Cleaning your file…' : 'Confirm and clean my file'}
        </button>
        <p className="text-sm" role="status">
          {error ? (
            <span className="text-amber-ink">{error}</span>
          ) : saving ? (
            <span className="text-muted">Testing on a sample first, then every row.</span>
          ) : check?.errors.length ? (
            <span className="text-amber-ink">{check.errors[0]}</span>
          ) : unanswered ? (
            <span className="text-muted">Answer the questions above to continue.</span>
          ) : null}
        </p>
      </div>
    </div>
  );
};
