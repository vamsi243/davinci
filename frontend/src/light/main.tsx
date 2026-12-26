import React, { useCallback, useEffect, useState } from 'react';
import ReactDOM from 'react-dom/client';
import { Loader2 } from 'lucide-react';
import '../index.css';
import { Studio } from '../studio/Studio';
import { StudioHome } from '../studio/StudioHome';
import type { WorkspaceSummary } from '../studio/types';
import { button, Notice } from '../studio/ui';
import { request } from '../utils/api';
import { BIGGEST_MB, startPython, type Progress } from './python';

let report: (p: Progress) => void = () => undefined;
let latest: Progress = { state: 'loading', text: 'Getting Python ready' };
startPython((p) => {
  latest = p;
  report(p);
});

const Light: React.FC = () => {
  const [progress, setProgress] = useState(latest);
  const [open, setOpen] = useState<string | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  useEffect(() => {
    report = setProgress;
    setProgress(latest);
  }, []);
  const refresh = useCallback(() => {
    request<WorkspaceSummary[]>('/api/studio/workspaces', 'GET').then(setWorkspaces).catch(() => undefined);
  }, []);
  const ready = progress.state === 'ready';
  useEffect(() => {
    if (ready) refresh();
  }, [ready, refresh]);
  // Everything lives in this tab, so warn before it's lost.
  const used = workspaces.length > 0;
  useEffect(() => {
    if (!used) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [used]);

  return (
    <div className="flex h-screen flex-col bg-ground text-ink">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-subtle px-6 py-3">
        <div className="flex items-baseline gap-3">
          <span className="font-serif text-xl">da’vinci</span>
          <span className="text-xs text-muted">Browser version. Files up to {BIGGEST_MB} MB stay in this tab. Closing it removes them.</span>
        </div>
        {open && <button type="button" onClick={() => { setOpen(null); refresh(); }} className={button}>All datasets</button>}
      </header>
      <main className="flex-1 overflow-y-auto">
        {progress.state === 'failed' ? (
          <div className="mx-auto max-w-xl p-10"><Notice>Python couldn’t start in this browser. Check your internet connection and reload the page. ({progress.text})</Notice></div>
        ) : !ready ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 text-sm text-muted" aria-live="polite">
            <Loader2 className="h-6 w-6 animate-spin text-accent" />
            {progress.text}…
            <span className="text-xs">The first visit takes longer. After that your browser remembers most of it.</span>
          </div>
        ) : open ? (
          <Studio key={open} id={open} onChanged={refresh} onDeleted={() => { setOpen(null); refresh(); }} />
        ) : (
          <StudioHome workspaces={workspaces} onOpen={setOpen} />
        )}
      </main>
    </div>
  );
};

ReactDOM.createRoot(document.getElementById('root')!).render(<Light />);
