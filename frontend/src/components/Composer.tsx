import React, { useRef, useState } from 'react';
import { ArrowUp, Database, Paperclip } from 'lucide-react';
import type { DatasetMetadata } from '../types/agui';

interface ComposerProps {
  onSubmit: (text: string) => void;
  onUploadFile: (file: File) => void;
  activeDataset: DatasetMetadata | null;
  disabled?: boolean;
  placeholder?: string;
  size?: 'large' | 'compact';
}

export const Composer: React.FC<ComposerProps> = ({
  onSubmit,
  onUploadFile,
  activeDataset,
  disabled = false,
  placeholder = 'Ask anything about your dataset…',
  size = 'compact',
}) => {
  const [value, setValue] = useState('');
  const fileRef = useRef<HTMLInputElement | null>(null);

  const handleSend = () => {
    const trimmed = value.trim();
    if (!trimmed || disabled) return;
    onSubmit(trimmed);
    setValue('');
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div
      className={`w-full rounded-2xl bg-surface border border-ink/12 focus-within:border-accent/60 transition-colors ${
        size === 'large' ? 'p-4' : 'p-3'
      }`}
    >
      <textarea
        rows={size === 'large' ? 3 : 2}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={handleKeyDown}
        disabled={disabled}
        placeholder={placeholder}
        className="w-full resize-none bg-transparent text-[15px] leading-relaxed text-ink placeholder:text-muted/70 focus:outline-none"
      />

      <div className="mt-2 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            className="flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium text-muted hover:bg-rail hover:text-ink transition-colors"
            title="Attach CSV or Parquet dataset"
          >
            <Paperclip className="h-3.5 w-3.5" />
            <span>Attach file</span>
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".csv,.parquet"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) {
                onUploadFile(f);
                e.target.value = '';
              }
            }}
          />

          {activeDataset && (
            <div className="hidden sm:flex items-center gap-1.5 rounded-lg bg-rail px-2.5 py-1.5 text-xs text-muted truncate">
              <Database className="h-3 w-3 text-accent shrink-0" />
              <span className="truncate font-medium text-ink">{activeDataset.name}</span>
              <span className="shrink-0">({activeDataset.row_count.toLocaleString()} rows)</span>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={handleSend}
          disabled={disabled || !value.trim()}
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent text-white hover:bg-accent-hover disabled:opacity-35 disabled:cursor-not-allowed transition-colors"
          aria-label="Send query"
        >
          <ArrowUp className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
};
