import React, { useEffect, useRef, useState } from 'react';
import { FileUp, Loader2 } from 'lucide-react';
import type { TemplateCard, WorkspaceSummary, WorkspaceView } from './types';
import { count, LIGHT } from './types';
import { message, request } from '../utils/api';
import { card, Notice, primary } from './ui';

const KINDS = '.csv,.tsv,.txt,.xlsx,.json,.jsonl,.ndjson,.parquet';

interface Props {
  workspaces: WorkspaceSummary[];
  onOpen: (id: string) => void;
}

export const StudioHome: React.FC<Props> = ({ workspaces, onOpen }) => {
  const [templates, setTemplates] = useState<TemplateCard[]>([]);
  const [template, setTemplate] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    request<TemplateCard[]>('/api/studio/templates', 'GET').then(setTemplates).catch((e) => setError(message(e)));
  }, []);

  const upload = async (file: File) => {
    setBusy(file.name);
    setError('');
    try {
      const body = new FormData();
      body.append('file', file);
      const res = await fetch(`/api/studio/workspaces?template=${template}`, { method: 'POST', body });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(data?.detail ?? 'The file couldn’t be uploaded.');
      onOpen((data as WorkspaceView).id);
    } catch (e) {
      setError(message(e));
      setBusy('');
    }
  };

  const choice = (id: string, label: string, about: string) => (
    <label
      key={id}
      className={`cursor-pointer rounded-xl border px-3.5 py-3 transition-colors focus-within:ring-2 focus-within:ring-accent ${
        template === id ? 'border-accent bg-accent-soft' : 'border-subtle bg-surface hover:border-ink/20'
      }`}
    >
      <input type="radio" name="template" checked={template === id} onChange={() => setTemplate(id)} className="sr-only" />
      <span className="block text-sm font-medium text-ink">{label}</span>
      <span className="mt-0.5 block text-xs leading-snug text-muted">{about}</span>
    </label>
  );

  return (
    <div className="mx-auto w-full max-w-4xl px-6 py-12">
      <h1 className="font-serif text-4xl tracking-tight text-ink sm:text-5xl">Start with any dataset</h1>
      <p className="mt-3 max-w-2xl text-sm text-muted">
        {LIGHT
          ? 'Python reads every row inside this page. Your file isn’t sent anywhere, and there is no AI.'
          : 'Python reads every row on this computer. If you add an AI key, the AI only sees column details and a small sample with private values hidden.'}
      </p>

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          const file = e.dataTransfer.files[0];
          if (file && !busy) void upload(file);
        }}
        className={`mt-8 flex flex-col items-center rounded-2xl border-2 border-dashed px-6 py-10 text-center ${over ? 'border-accent bg-accent-soft' : 'border-[#D9D6CD] bg-surface'}`}
      >
        <FileUp className="h-7 w-7 text-accent" />
        <button type="button" disabled={Boolean(busy)} onClick={() => input.current?.click()} className={`${primary} mt-4`}>
          {busy && <Loader2 className="h-4 w-4 animate-spin" />}
          {busy ? `Uploading ${busy}` : 'Choose a file'}
        </button>
        <p className="mt-3 text-xs text-muted">Or drop it here. CSV, TSV, Excel (.xlsx), JSON or Parquet.</p>
        <input
          ref={input}
          type="file"
          accept={KINDS}
          aria-label="Dataset file"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) void upload(file);
          }}
        />
      </div>
      {error && <div className="mt-4"><Notice>{error}</Notice></div>}

      <fieldset className="mt-8">
        <legend className="mb-3 text-sm font-medium text-ink">What kind of data is it?</legend>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
          {choice('', 'Suggest one for me', 'Picks the closest match after reading your columns')}
          {templates.map((t) => choice(t.id, t.label, t.description))}
        </div>
      </fieldset>

      {workspaces.length > 0 && (
        <section className="mt-10">
          <h2 className="mb-3 text-sm font-medium text-ink">Your datasets</h2>
          <div className={`${card} divide-y divide-subtle`}>
            {workspaces.map((w) => (
              <button key={w.id} type="button" onClick={() => onOpen(w.id)} className="flex w-full items-center justify-between gap-4 px-4 py-3 text-left hover:bg-ground">
                <span className="truncate text-sm font-medium text-ink">{w.name}</span>
                <span className="shrink-0 text-xs text-muted">{w.rows === null ? '' : `${count(w.rows)} rows · `}{STATUS[w.status]}</span>
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  );
};

export const STATUS = { reading: 'Reading', ready: 'Ready to clean', cleaning: 'Cleaning', clean: 'Clean', failed: 'Couldn’t be read' };
