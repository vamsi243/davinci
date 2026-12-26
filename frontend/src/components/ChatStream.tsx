import React, { useEffect, useRef } from 'react';
import { Filter } from 'lucide-react';
import type { ChartSpec, ChatTurn, ClickedFilter } from '../types/agui';
import { ReasoningTrace } from './ReasoningTrace';
import { InteractiveChart } from './InteractiveChart';
import { InterruptCard } from './InterruptCard';
import { FollowUpPills } from './FollowUpPills';

interface ChatStreamProps {
  turns: ChatTurn[];
  isRunning: boolean;
  onFollowUp: (prompt: string) => void;
  onClickToAsk: (prompt: string, filter: ClickedFilter) => void;
  onResolveInterrupt: (turnId: string, optionId: string, resumePrompt: string) => void;
  onPinToCanvas: (spec: ChartSpec) => void;
}

function renderFormattedText(text: string): React.ReactNode {
  const lines = text.split('\n');
  return lines.map((line, idx) => {
    const trimmed = line.trim();
    if (!trimmed) return <div key={idx} className="h-2" />;

    const isBullet = trimmed.startsWith('- ');
    const content = isBullet ? trimmed.slice(2) : trimmed;

    // Parse **bold**, `code`, and *italic*
    const parts = content.split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g);
    const rendered = parts.map((part, pIdx) => {
      if (part.startsWith('**') && part.endsWith('**')) {
        return (
          <strong key={pIdx} className="font-semibold text-ink">
            {part.slice(2, -2)}
          </strong>
        );
      }
      if (part.startsWith('`') && part.endsWith('`')) {
        return (
          <code
            key={pIdx}
            className="rounded bg-rail px-1.5 py-0.5 font-mono text-[12.5px] text-ink"
          >
            {part.slice(1, -1)}
          </code>
        );
      }
      if (part.startsWith('*') && part.endsWith('*')) {
        return (
          <em key={pIdx} className="text-muted">
            {part.slice(1, -1)}
          </em>
        );
      }
      return <React.Fragment key={pIdx}>{part}</React.Fragment>;
    });

    if (isBullet) {
      return (
        <div key={idx} className="flex items-start gap-2.5 pl-1 my-1">
          <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />
          <p className="text-[15px] leading-relaxed text-ink/90">{rendered}</p>
        </div>
      );
    }

    return (
      <p key={idx} className="text-[15px] leading-relaxed text-ink/90 my-1.5">
        {rendered}
      </p>
    );
  });
}

export const ChatStream: React.FC<ChatStreamProps> = ({
  turns,
  isRunning,
  onFollowUp,
  onClickToAsk,
  onResolveInterrupt,
  onPinToCanvas,
}) => {
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [turns]);

  return (
    <div className="mx-auto w-full max-w-3xl px-5 py-8 space-y-8">
      {turns.map((turn) => {
        if (turn.role === 'user') {
          return (
            <div key={turn.id} className="flex flex-col items-end gap-1.5">
              {turn.clickedFilterContext && (
                <div className="inline-flex items-center gap-1.5 rounded-lg bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent">
                  <Filter className="h-3 w-3" />
                  <span>
                    Clicked slice: {turn.clickedFilterContext.dimension} ={' '}
                    {turn.clickedFilterContext.value}
                  </span>
                </div>
              )}
              <div className="max-w-[85%] rounded-2xl bg-rail px-4 py-3 text-[15px] leading-relaxed text-ink">
                {turn.content}
              </div>
            </div>
          );
        }

        return (
          <article key={turn.id} className="flex flex-col">
            <div className="mb-2 flex items-center gap-2">
              <span className="font-serif text-lg leading-none text-ink">da’vinci</span>
              {turn.isStreaming && (
                <span className="text-xs text-muted">streaming via AG-UI…</span>
              )}
            </div>

            <ReasoningTrace
              steps={turn.reasoningSteps || []}
              reasoningText={turn.reasoningText || ''}
              isReasoning={Boolean(turn.isReasoning)}
              durationMs={turn.reasoningDurationMs}
            />

            {turn.interrupt && (
              <InterruptCard
                interrupt={turn.interrupt}
                resolvedOptionId={turn.interruptResolvedOption}
                disabled={isRunning}
                onSelectOption={(optId) =>
                  onResolveInterrupt(turn.id, optId, turn.interrupt!.resume_prompt)
                }
              />
            )}

            {turn.chart && (
              <InteractiveChart
                spec={turn.chart}
                onClickToAsk={onClickToAsk}
                onPinToCanvas={onPinToCanvas}
              />
            )}

            {turn.content && (
              <div className="mt-1">{renderFormattedText(turn.content)}</div>
            )}

            {turn.error && (
              <div className="mt-3 rounded-xl bg-amber-soft border border-amber-ink/25 px-4 py-3 text-sm text-amber-ink">
                {turn.error}
              </div>
            )}

            {turn.followUps && turn.followUps.length > 0 && !turn.isStreaming && (
              <FollowUpPills
                items={turn.followUps}
                onSelect={onFollowUp}
                disabled={isRunning}
              />
            )}
          </article>
        );
      })}
      <div ref={bottomRef} />
    </div>
  );
};
