import React from 'react';
import { AlertTriangle, CheckCircle2 } from 'lucide-react';
import type { InterruptPayload } from '../types/agui';

interface InterruptCardProps {
  interrupt: InterruptPayload;
  resolvedOptionId?: string | null;
  onSelectOption: (optionId: string) => void;
  disabled?: boolean;
}

export const InterruptCard: React.FC<InterruptCardProps> = ({
  interrupt,
  resolvedOptionId,
  onSelectOption,
  disabled = false,
}) => {
  const isResolved = Boolean(resolvedOptionId);

  return (
    <div className="my-4 rounded-2xl bg-surface border border-amber-ink/30 p-5">
      <div className="flex items-start gap-3">
        <div className="rounded-lg bg-amber-soft p-2 text-amber-ink shrink-0">
          <AlertTriangle className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-ink">{interrupt.title}</h3>
            <span className="font-mono text-xs text-amber-ink">
              {interrupt.affected_rows.toLocaleString()} rows ({interrupt.affected_pct}%)
            </span>
          </div>
          <p className="mt-1.5 text-sm text-muted leading-relaxed">
            {interrupt.description}
          </p>

          <div className="mt-4 grid grid-cols-1 gap-2">
            {interrupt.options.map((opt) => {
              const selected = resolvedOptionId === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  disabled={disabled || isResolved}
                  onClick={() => onSelectOption(opt.id)}
                  className={`flex items-start justify-between gap-3 rounded-xl px-4 py-3 text-left border transition-colors ${
                    selected
                      ? 'bg-accent-soft border-accent text-ink'
                      : isResolved
                      ? 'bg-rail/40 border-subtle text-muted opacity-60 cursor-default'
                      : 'bg-ground border-subtle hover:bg-surface hover:border-accent/60 cursor-pointer'
                  }`}
                >
                  <div>
                    <div className="flex items-center gap-2 text-sm font-medium text-ink">
                      <span>{opt.label}</span>
                      {opt.recommended && !isResolved && (
                        <span className="text-xs font-medium text-accent">Recommended</span>
                      )}
                    </div>
                    <p className="mt-0.5 text-xs text-muted">{opt.description}</p>
                  </div>
                  {selected && (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-accent mt-0.5" />
                  )}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};
