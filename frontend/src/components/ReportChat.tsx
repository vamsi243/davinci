import React, { useEffect, useMemo, useRef, useState } from 'react';
import { CopilotChat, CopilotKitProvider, useAgent, useConfigureSuggestions, useRenderTool } from '@copilotkit/react-core/v2';
import '@copilotkit/react-core/v2/styles.css';
import './reportChat.css';
import { AlertTriangle, CheckCircle2, Undo2 } from 'lucide-react';
import type { Report } from '../types/report';
import type { ReportChanges } from '../utils/reportChanges';

interface ReportChatProps {
  report: Report;
  onChanges: (changes: ReportChanges, undo: boolean) => void;
}

const AGENT = 'report';
const LABELS = {
  chatInputPlaceholder: 'Ask for a change…',
  welcomeMessageText: 'What would you like to change?',
  chatDisclaimerText: 'The chat changes how the report looks. It can’t change your numbers.',
};

const SUGGESTIONS = {
  available: 'before-first-message' as const,
  consumerAgentId: AGENT,
  suggestions: [
    { title: 'Make every chart green', message: 'Make every chart green' },
    { title: 'Move the region chart to the top', message: 'Move the region chart to the top' },
    { title: 'Write a short introduction', message: 'Write a short introduction for this report' },
  ],
};

/** Loaded only when it's opened, because CopilotKit is large. */
const ReportChat: React.FC<ReportChatProps> = ({ report, onChanges }) => {
  // Sent with every message, so the agent sees the report as it is on screen, saved or not.
  const properties = useMemo(
    () => ({ report_id: report.id, edit: { title: report.title, intro: report.intro, looks: report.blocks.map((b) => b.look) } }),
    [report],
  );
  return (
    <CopilotKitProvider runtimeUrl="/api/copilotkit" agentId={AGENT} properties={properties} showDevConsole={false} enableInspector={false}>
      <Chat onChanges={onChanges} />
    </CopilotKitProvider>
  );
};

const Chat: React.FC<Pick<ReportChatProps, 'onChanges'>> = ({ onChanges }) => {
  const { agent } = useAgent({ agentId: AGENT, updates: [] });
  const applied = useRef(new Set<string>());
  const latest = useRef(onChanges);
  latest.current = onChanges;

  useEffect(() => {
    const { unsubscribe } = agent.subscribe({
      onToolCallResultEvent: ({ event }) => {
        if (applied.current.has(event.toolCallId)) return; // a replay after reconnecting
        applied.current.add(event.toolCallId);
        latest.current(JSON.parse(String(event.content)), false);
      },
    });
    return unsubscribe;
  }, [agent]);

  useConfigureSuggestions(SUGGESTIONS);

  useRenderTool(
    {
      name: '*',
      render: ({ status, result }) =>
        status === 'complete' && result ? <ChangeCard changes={JSON.parse(result)} onUndo={(c) => latest.current(c, true)} /> : null,
    },
    [],
  );

  return <CopilotChat agentId={AGENT} labels={LABELS} className="h-full" />;
};

const ChangeCard: React.FC<{ changes: ReportChanges; onUndo: (changes: ReportChanges) => void }> = ({ changes, onUndo }) => {
  const [undone, setUndone] = useState(false);
  return (
    <div className="my-2 rounded-xl border border-subtle bg-surface p-3 text-xs text-ink">
      <ul className="space-y-1.5">
        {changes.lines.map((line) => (
          <li key={line} className={`flex gap-2 ${undone ? 'text-muted line-through' : ''}`}>
            <CheckCircle2 className="mt-px h-3.5 w-3.5 shrink-0 text-accent" /> {line}
          </li>
        ))}
        {changes.refused.map((line) => (
          <li key={line} className="flex gap-2 text-amber-ink">
            <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" /> {line}
          </li>
        ))}
      </ul>
      {changes.lines.length > 0 && (
        <button
          type="button"
          disabled={undone}
          onClick={() => {
            onUndo(changes);
            setUndone(true);
          }}
          className="mt-2.5 flex items-center gap-1.5 font-medium text-accent hover:text-accent-hover disabled:text-muted"
        >
          <Undo2 className="h-3.5 w-3.5" /> {undone ? 'Undone' : 'Undo'}
        </button>
      )}
    </div>
  );
};

export default ReportChat;
