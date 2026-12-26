import React, { useEffect, useState } from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';
import type { Report, Suggestions } from '../types/report';
import { message, request } from '../utils/api';

interface ReportPickerProps {
  runId: string;
  name: string;
  onCreated: (report: Report) => void;
  onClose: () => void;
}

export const ReportPicker: React.FC<ReportPickerProps> = ({ runId, name, onCreated, onClose }) => {
  const [suggestions, setSuggestions] = useState<Suggestions | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [title, setTitle] = useState(`${name} report`);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    request<Suggestions>(`/api/runs/${runId}/analyses/suggested`, 'GET')
      .then((found) => {
        if (!live) return;
        setSuggestions(found);
        setPicked(new Set(found.available.map((a) => a.id)));
      })
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
  }, [runId]);

  const toggle = (id: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  const create = async () => {
    setCreating(true);
    setError(null);
    try {
      const analyses = suggestions!.available.filter((a) => picked.has(a.id)).map((a) => a.id);
      onCreated(await request<Report>('/api/reports', 'POST', { run_id: runId, title: title.trim(), analyses }));
    } catch (e) {
      setError(message(e));
      setCreating(false);
    }
  };

  return (
    <div className="mx-auto w-full max-w-3xl px-6 py-8">
      <h1 className="font-serif text-4xl tracking-tight text-ink">What should the report show?</h1>
      <p className="mt-2 text-sm text-muted">These are the analyses your data can support. Untick any you don’t need.</p>

      {error && (
        <p role="alert" className="mt-4 flex items-center gap-2 rounded-xl bg-amber-soft px-4 py-3 text-sm text-amber-ink">
          <AlertTriangle className="h-4 w-4 shrink-0" /> {error}
        </p>
      )}

      {!suggestions && !error && (
        <p className="mt-6 flex items-center gap-2 text-sm text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> Looking at your data…
        </p>
      )}

      {suggestions && (
        <>
          <label className="mt-6 block text-sm font-medium text-ink">
            Report title
            <input
              value={title}
              maxLength={200}
              onChange={(e) => setTitle(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-subtle bg-surface px-3.5 py-2.5 text-sm font-normal text-ink focus:border-accent focus:outline-none"
            />
          </label>

          <ul className="mt-5 divide-y divide-subtle rounded-2xl border border-subtle bg-surface">
            {suggestions.available.map((a) => (
              <li key={a.id}>
                <label className="flex cursor-pointer items-start gap-3 px-5 py-3.5">
                  <input type="checkbox" checked={picked.has(a.id)} onChange={() => toggle(a.id)} className="mt-1 h-4 w-4 accent-accent" />
                  <span>
                    <span className="block text-sm font-medium text-ink">{a.title}</span>
                    <span className="block text-xs text-muted">{a.why}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>

          {suggestions.unavailable.length > 0 && (
            <details className="mt-5 text-sm">
              <summary className="cursor-pointer font-medium text-muted">
                Not possible with this file ({suggestions.unavailable.length})
              </summary>
              <ul className="mt-2 space-y-1 text-muted">
                {suggestions.unavailable.map((u) => (
                  <li key={u.title}>
                    <span className="text-ink">{u.title}</span>: {u.reason}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}

      <div className="mt-8 flex items-center gap-4 pb-6">
        {suggestions && (
          <button
            type="button"
            disabled={creating || !picked.size || !title.trim()}
            onClick={create}
            className="rounded-xl bg-accent px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-50"
          >
            {creating ? 'Building your report…' : 'Create report'}
          </button>
        )}
        <button type="button" onClick={onClose} className="text-sm font-medium text-accent hover:text-accent-hover">
          Cancel
        </button>
      </div>
    </div>
  );
};
