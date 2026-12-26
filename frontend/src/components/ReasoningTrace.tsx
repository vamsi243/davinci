import React, { useState } from 'react';
import { Check, ChevronDown, ChevronRight, Loader2, PauseCircle } from 'lucide-react';
import type { ReasoningStep } from '../types/agui';

interface ReasoningTraceProps {
  steps: ReasoningStep[];
  reasoningText: string;
  isReasoning: boolean;
  durationMs?: number;
}

export const ReasoningTrace: React.FC<ReasoningTraceProps> = ({
  steps,
  reasoningText,
  isReasoning,
  durationMs,
}) => {
  const [expanded, setExpanded] = useState(isReasoning);

  if (steps.length === 0 && !reasoningText) return null;

  const seconds = durationMs ? (durationMs / 1000).toFixed(1) : null;
  const headerLabel = isReasoning
    ? 'Reasoning through pointer…'
    : seconds
    ? `Thought for ${seconds}s`
    : 'Reasoning trace';

  return (
    <div className="mb-4 rounded-xl bg-rail/70 border border-subtle">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="flex w-full items-center justify-between px-3.5 py-2.5 text-left text-xs font-medium text-muted hover:text-ink transition-colors"
      >
        <div className="flex items-center gap-2">
          {isReasoning ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
          ) : expanded ? (
            <ChevronDown className="h-3.5 w-3.5" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" />
          )}
          <span>{headerLabel}</span>
        </div>
        <span className="text-[11px] text-muted">
          {steps.length} {steps.length === 1 ? 'step' : 'steps'}
        </span>
      </button>

      {expanded && (
        <div className="border-t border-subtle px-3.5 py-3 space-y-2">
          {steps.map((step) => (
            <div key={step.id} className="flex items-start gap-2.5 text-xs">
              {step.status === 'done' && (
                <Check className="h-3.5 w-3.5 shrink-0 text-accent mt-0.5" />
              )}
              {step.status === 'running' && (
                <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent mt-0.5" />
              )}
              {step.status === 'paused' && (
                <PauseCircle className="h-3.5 w-3.5 shrink-0 text-amber-ink mt-0.5" />
              )}
              <span className="text-ink/85 leading-relaxed">{step.label}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
