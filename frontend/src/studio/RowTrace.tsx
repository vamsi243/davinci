import React, { useEffect, useState } from 'react';
import { message, request } from '../utils/api';
import { Dialog } from './ui';

interface Trace {
  row: number;
  kept: boolean;
  cells: Array<{ header: string; name: string | null; source: string | null; clean: string | null }>;
}

/** One row as uploaded, next to what it became. */
export const RowTrace: React.FC<{ url: string; row: number; onClose: () => void }> = ({ url, row, onClose }) => {
  const [trace, setTrace] = useState<Trace | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    request<Trace>(`${url}/trace/${row}`, 'GET').then(setTrace).catch((e) => setError(message(e)));
  }, [url, row]);
  const cell = 'border-b border-subtle px-3 py-2 align-top';
  return (
    <Dialog title={`Source row ${row.toLocaleString('en-AU')}`} onClose={onClose}>
      {error && <p className="text-sm text-amber-ink">{error}</p>}
      {trace && !trace.kept && <p className="mb-3 text-sm text-amber-ink">This row was left out of the clean table.</p>}
      {trace && (
        <div className="max-h-[60vh] overflow-auto rounded-xl border border-subtle bg-surface">
          <table className="w-full text-left text-xs">
            <thead className="bg-rail">
              <tr><th className="px-3 py-2">Column</th><th className="px-3 py-2">In your file</th><th className="px-3 py-2">Clean value</th></tr>
            </thead>
            <tbody>
              {trace.cells.map((c, i) => (
                <tr key={i} className={trace.kept && c.name && c.source !== c.clean ? 'bg-accent-soft' : ''}>
                  <td className={`${cell} font-medium`}>{c.name ?? c.header}{c.name && c.header && c.name !== c.header && <span className="block font-normal text-muted">{c.header}</span>}</td>
                  <td className={`${cell} whitespace-pre-wrap break-words`}>{c.header ? c.source ?? 'blank' : 'New column'}</td>
                  <td className={`${cell} whitespace-pre-wrap break-words`}>{!trace.kept ? 'Left out' : c.name ? c.clean ?? 'blank' : 'Column not kept'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Dialog>
  );
};
