import React, { useEffect, useMemo, useRef } from 'react';
import { CopilotChat, CopilotKitProvider, useAgent, useConfigureSuggestions, useRenderTool } from '@copilotkit/react-core/v2';
import '@copilotkit/react-core/v2/styles.css';
import '../components/reportChat.css';
import { AlertTriangle, CheckCircle2 } from 'lucide-react';

const AGENT = 'studio';
const LABELS = {
  chatInputPlaceholder: 'Ask for a report…',
  welcomeMessageText: 'What would you like to see?',
  chatDisclaimerText: 'The AI writes the code. Python runs it, checks the figures and marks any it can’t check.',
};

interface Props {
  workspaceId: string;
  suggestions: string[];
  onReports: () => void;
}

/** Loaded only when it's opened, because CopilotKit is large. */
const StudioChat: React.FC<Props> = ({ workspaceId, suggestions, onReports }) => {
  const properties = useMemo(() => ({ workspace_id: workspaceId }), [workspaceId]);
  return (
    <CopilotKitProvider runtimeUrl="/api/copilotkit" agentId={AGENT} properties={properties} showDevConsole={false} enableInspector={false}>
      <Chat suggestions={suggestions} onReports={onReports} />
    </CopilotKitProvider>
  );
};

const Chat: React.FC<Omit<Props, 'workspaceId'>> = ({ suggestions, onReports }) => {
  const { agent } = useAgent({ agentId: AGENT, updates: [] });
  const latest = useRef(onReports);
  latest.current = onReports;
  useEffect(() => agent.subscribe({ onToolCallResultEvent: () => latest.current() }).unsubscribe, [agent]);
  const first = useRef(suggestions).current;
  useConfigureSuggestions({ available: 'before-first-message', consumerAgentId: AGENT, suggestions: first.map((s) => ({ title: s, message: s })) });
  useRenderTool({ name: '*', render: ({ status, result }) => (status === 'complete' && result ? <Made result={result} /> : null) }, []);
  return <CopilotChat agentId={AGENT} labels={LABELS} className="h-full" />;
};

const Made: React.FC<{ result: string }> = ({ result }) => {
  const { made } = JSON.parse(result) as { made: Array<{ id: string; title: string; status: string }> };
  if (!made.length) return null;
  return (
    <ul className="my-2 space-y-1.5 rounded-xl border border-subtle bg-surface p-3 text-xs text-ink">
      {made.map((m) => (
        <li key={m.id} className="flex gap-2">
          {m.status === 'matched' ? <CheckCircle2 className="mt-px h-3.5 w-3.5 shrink-0 text-accent" /> : <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0 text-amber-ink" />}
          <button type="button" onClick={() => document.getElementById(`report-${m.id}`)?.scrollIntoView({ behavior: 'smooth' })} className="text-left hover:underline">
            {m.title}{m.status === 'matched' ? '' : ' (not checked)'}
          </button>
        </li>
      ))}
    </ul>
  );
};

export default StudioChat;
