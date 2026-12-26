import React, { useEffect, useRef } from 'react';
import { X } from 'lucide-react';

export const button = 'inline-flex items-center gap-1.5 rounded-lg border border-subtle bg-surface px-3 py-1.5 text-xs font-medium text-ink hover:border-ink/25 disabled:opacity-50 transition-colors';
export const primary = 'inline-flex items-center gap-1.5 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-50 transition-colors';
export const field = 'rounded-lg border border-subtle bg-surface px-2.5 py-1.5 text-xs text-ink focus:border-accent focus:outline-none';
export const card = 'rounded-2xl border border-subtle bg-surface';

export const Notice: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div role="alert" className="rounded-xl bg-amber-soft px-4 py-3 text-sm text-amber-ink">
    {children}
  </div>
);

export const Grid: React.FC<{ columns: string[]; rows: Array<Array<string | null>>; onRow?: (row: number) => void }> = ({ columns, rows, onRow }) => (
  <div className="max-h-[60vh] overflow-auto rounded-xl border border-subtle bg-surface">
    <table className="min-w-full border-separate border-spacing-0 text-xs">
      <thead>
        <tr>
          {columns.map((c, i) => (
            <th key={i} className="sticky top-0 whitespace-nowrap border-b border-subtle bg-rail px-3 py-2 text-left font-medium text-ink">
              {c === '_row' ? 'Source row' : c}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i} className="hover:bg-ground">
            {row.map((v, j) => (
              <td key={j} className="max-w-[260px] truncate whitespace-nowrap border-b border-subtle/70 px-3 py-1.5 text-ink" title={v ?? ''}>
                {j === 0 && columns[0] === '_row' && onRow ? (
                  <button type="button" onClick={() => onRow(Number(v))} className="font-medium text-accent underline-offset-2 hover:underline">
                    {v}
                  </button>
                ) : v === null ? (
                  <span className="text-muted">blank</span>
                ) : (
                  v
                )}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

export const Dialog: React.FC<{ title: string; onClose: () => void; children: React.ReactNode }> = ({ title, onClose, children }) => {
  const box = useRef<HTMLDialogElement | null>(null);
  useEffect(() => box.current?.showModal(), []);
  return (
    <dialog
      ref={box}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => e.target === box.current && onClose()}
      className="w-[min(960px,92vw)] rounded-2xl border border-subtle bg-ground p-0 text-ink backdrop:bg-ink/30"
    >
      <div className="p-5">
        <div className="mb-4 flex items-start justify-between gap-4">
          <h2 className="text-base font-semibold">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="rounded-lg p-1.5 text-muted hover:bg-subtle hover:text-ink">
            <X className="h-4 w-4" />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  );
};
