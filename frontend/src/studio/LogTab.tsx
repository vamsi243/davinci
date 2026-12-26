import React, { useState } from 'react';
import { Download } from 'lucide-react';
import type { LogEntry } from './types';
import { message, request } from '../utils/api';
import { button, card, Dialog } from './ui';

const WHO = { python: 'Python', ai: 'AI', you: 'You' };

export const CodeDialog: React.FC<{ url: string; file: string; onClose: () => void }> = ({ url, file, onClose }) => {
  const [code, setCode] = useState('Loading…');
  React.useEffect(() => {
    request<{ code: string }>(`${url}/code/${file}`, 'GET').then((r) => setCode(r.code)).catch((e) => setCode(message(e)));
  }, [url, file]);
  return (
    <Dialog title={file} onClose={onClose}>
      <pre className="max-h-[65vh] overflow-auto rounded-xl border border-subtle bg-surface p-4 font-mono text-xs leading-relaxed">{code}</pre>
    </Dialog>
  );
};

export const LogTab: React.FC<{ log: LogEntry[]; url: string }> = ({ log, url }) => {
  const [file, setFile] = useState<string | null>(null);
  return (
    <div>
      <div className="mb-3 flex items-center justify-between gap-4">
        <p className="text-xs text-muted">Every step in order, with the exact code that ran.</p>
        <a href={`${url}/download/log.jsonl`} className={button}><Download className="h-3.5 w-3.5" /> Full log</a>
      </div>
      <ol className={`${card} divide-y divide-subtle`}>
        {log.map((l, i) => (
          <li key={i} className="flex items-start gap-4 px-4 py-2.5 text-xs">
            <time className="w-16 shrink-0 text-muted">{l.time.slice(11, 19)}</time>
            <span className={`w-14 shrink-0 font-medium ${l.who === 'ai' ? 'text-accent' : 'text-ink'}`}>{WHO[l.who]}</span>
            <span className="flex-1 text-ink">{l.what}</span>
            {typeof l.detail.code === 'string' && l.detail.code.endsWith('.py') && (
              <button type="button" onClick={() => setFile(String(l.detail.code))} className="shrink-0 font-medium text-accent hover:underline">See code</button>
            )}
          </li>
        ))}
      </ol>
      {file && <CodeDialog url={url} file={file} onClose={() => setFile(null)} />}
    </div>
  );
};
