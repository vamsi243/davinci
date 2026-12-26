import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  ChartSpec,
  ChatTurn,
  ClickedFilter,
  DatasetMetadata,
  FollowUpPrompt,
  InterruptPayload,
  ReasoningStep,
  SharedState,
  WireEvent,
} from '../types/agui';

const INITIAL_SHARED_STATE: SharedState = {
  active_dataset_id: null,
  metadata: null,
  transformation_spec: {
    null_date_strategy: 'unresolved',
    excluded_values: {},
    active_filters: {},
  },
  active_chart_id: null,
  clicked_filter: null,
};

function applyStateDelta(prev: SharedState, patches: Array<{ op: string; path: string; value: unknown }>): SharedState {
  const next: Record<string, unknown> = { ...prev };
  for (const patch of patches) {
    const key = patch.path.replace(/^\//, '');
    if (patch.op === 'replace' || patch.op === 'add') {
      next[key] = patch.value;
    } else if (patch.op === 'remove') {
      next[key] = null;
    }
  }
  return next as unknown as SharedState;
}

export function useAgUiAgent() {
  const [datasets, setDatasets] = useState<DatasetMetadata[]>([]);
  const [sharedState, setSharedState] = useState<SharedState>(INITIAL_SHARED_STATE);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [activeChart, setActiveChart] = useState<ChartSpec | null>(null);
  const [wireEvents, setWireEvents] = useState<WireEvent[]>([]);
  const [isRunning, setIsRunning] = useState(false);
  const [engineHealth, setEngineHealth] = useState<{ engine: string; llm_mode: string; protocol: string } | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadDatasets = useCallback(async () => {
    try {
      const [dsRes, healthRes] = await Promise.all([
        fetch('/api/datasets'),
        fetch('/api/health'),
      ]);
      if (dsRes.ok) {
        const list: DatasetMetadata[] = await dsRes.json();
        setDatasets(list);
        if (list.length > 0) {
          setSharedState((prev) =>
            prev.active_dataset_id
              ? prev
              : {
                  ...prev,
                  active_dataset_id: list[0].dataset_id,
                  metadata: list[0],
                }
          );
        }
      }
      if (healthRes.ok) {
        const h = await healthRes.json();
        setEngineHealth({ engine: h.engine, llm_mode: h.llm_mode, protocol: h.protocol });
      }
    } catch {
      // Backend may still be booting
    }
  }, []);

  useEffect(() => {
    loadDatasets();
  }, [loadDatasets]);

  const selectDataset = useCallback((dataset: DatasetMetadata) => {
    setSharedState({
      active_dataset_id: dataset.dataset_id,
      metadata: dataset,
      transformation_spec: {
        null_date_strategy: 'unresolved',
        excluded_values: {},
        active_filters: {},
      },
      active_chart_id: null,
      clicked_filter: null,
    });
  }, []);

  const addDataset = useCallback((meta: DatasetMetadata) => {
    setDatasets((prev) => [meta, ...prev.filter((d) => d.dataset_id !== meta.dataset_id)]);
  }, []);

  const uploadDataset = useCallback(async (file: File) => {
    setUploadError(null);
    const form = new FormData();
    form.append('file', file);
    try {
      const res = await fetch('/api/datasets/upload', { method: 'POST', body: form });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: 'Upload failed' }));
        setUploadError(err.detail || 'Upload failed');
        return null;
      }
      const meta: DatasetMetadata = await res.json();
      addDataset(meta);
      selectDataset(meta);
      return meta;
    } catch (e) {
      setUploadError(e instanceof Error ? e.message : 'Network error uploading file');
      return null;
    }
  }, [addDataset, selectDataset]);

  const resetThread = useCallback(() => {
    abortRef.current?.abort();
    setTurns([]);
    setActiveChart(null);
    setWireEvents([]);
    setIsRunning(false);
    setSharedState((prev) => ({
      ...prev,
      active_chart_id: null,
      clicked_filter: null,
      transformation_spec: {
        null_date_strategy: 'unresolved',
        excluded_values: {},
        active_filters: {},
      },
    }));
  }, []);

  const sendPrompt = useCallback(
    async (
      promptText: string,
      options?: {
        clickedFilter?: ClickedFilter | null;
        resumeInterrupt?: { optionId: string; resumePrompt: string; turnId: string } | null;
      }
    ) => {
      const cleanPrompt = promptText.trim();
      if (!cleanPrompt && !options?.resumeInterrupt) return;

      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      const effectiveClicked = options?.clickedFilter ?? null;
      const requestState: SharedState = {
        ...sharedState,
        clicked_filter: effectiveClicked,
      };
      if (effectiveClicked) {
        setSharedState(requestState);
      }

      // Mark previous interrupt card resolved if resuming
      if (options?.resumeInterrupt) {
        const { turnId, optionId } = options.resumeInterrupt;
        setTurns((prev) =>
          prev.map((t) =>
            t.id === turnId ? { ...t, interruptResolvedOption: optionId } : t
          )
        );
      }

      const assistantTurnId = `asst_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
      const reasoningStartAt = Date.now();

      if (!options?.resumeInterrupt) {
        const userTurn: ChatTurn = {
          id: `usr_${Date.now()}`,
          role: 'user',
          content: cleanPrompt,
          createdAt: Date.now(),
          clickedFilterContext: effectiveClicked,
        };
        setTurns((prev) => [
          ...prev,
          userTurn,
          {
            id: assistantTurnId,
            role: 'assistant',
            content: '',
            createdAt: Date.now(),
            reasoningText: '',
            reasoningSteps: [],
            isReasoning: true,
            isStreaming: true,
          },
        ]);
      } else {
        setTurns((prev) => [
          ...prev,
          {
            id: assistantTurnId,
            role: 'assistant',
            content: '',
            createdAt: Date.now(),
            reasoningText: '',
            reasoningSteps: [],
            isReasoning: true,
            isStreaming: true,
          },
        ]);
      }

      setIsRunning(true);

      const historyMessages = turns
        .filter((t) => t.content.trim().length > 0)
        .slice(-6)
        .map((t) => ({ id: t.id, role: t.role, content: t.content }));

      if (cleanPrompt) {
        historyMessages.push({ id: `u_${Date.now()}`, role: 'user', content: cleanPrompt });
      }

      try {
        const response = await fetch('/api/ag-ui', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: controller.signal,
          body: JSON.stringify({
            threadId: 'davinci_main',
            messages: historyMessages,
            state: requestState,
            resumeInterrupt: options?.resumeInterrupt
              ? {
                  optionId: options.resumeInterrupt.optionId,
                  resumePrompt: options.resumeInterrupt.resumePrompt,
                }
              : null,
          }),
        });

        if (!response.ok || !response.body) {
          throw new Error(`AG-UI endpoint returned ${response.status}`);
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });

          const frames = buffer.split('\n\n');
          buffer = frames.pop() ?? '';

          for (const frame of frames) {
            const line = frame.trim();
            if (!line.startsWith('data:')) continue;
            const jsonStr = line.slice(5).trim();
            if (!jsonStr) continue;

            const ev = JSON.parse(jsonStr) as Record<string, unknown>;
            const evType = String(ev.type || 'UNKNOWN');
            const evName = ev.name ? String(ev.name) : undefined;

            // Append to live AG-UI wire log
            setWireEvents((prev) => [
              ...prev.slice(-80),
              {
                id: `${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
                timestamp: Number(ev.timestamp || Date.now()),
                type: evType,
                name: evName,
                summary:
                  evType === 'CUSTOM'
                    ? `CUSTOM:${evName}`
                    : evType === 'TOOL_CALL_START'
                    ? `TOOL_CALL:${String(ev.toolCallName || '')}`
                    : evType,
                raw: ev,
              },
            ]);

            if (evType === 'STATE_SNAPSHOT' && ev.snapshot) {
              setSharedState(ev.snapshot as SharedState);
            } else if (evType === 'STATE_DELTA' && Array.isArray(ev.delta)) {
              setSharedState((prev) =>
                applyStateDelta(
                  prev,
                  ev.delta as Array<{ op: string; path: string; value: unknown }>
                )
              );
            } else if (evType === 'REASONING_MESSAGE_CONTENT') {
              const delta = String(ev.delta || '');
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantTurnId
                    ? { ...t, reasoningText: (t.reasoningText || '') + delta }
                    : t
                )
              );
            } else if (evType === 'REASONING_END') {
              const elapsed = Math.max(120, Date.now() - reasoningStartAt);
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantTurnId
                    ? { ...t, isReasoning: false, reasoningDurationMs: elapsed }
                    : t
                )
              );
            } else if (evType === 'CUSTOM' && evName === 'REASONING_STEP' && ev.value) {
              const step = ev.value as ReasoningStep;
              setTurns((prev) =>
                prev.map((t) => {
                  if (t.id !== assistantTurnId) return t;
                  const existing = t.reasoningSteps || [];
                  const idx = existing.findIndex((s) => s.id === step.id);
                  const updated =
                    idx >= 0
                      ? existing.map((s, i) => (i === idx ? step : s))
                      : [...existing, step];
                  return { ...t, reasoningSteps: updated };
                })
              );
            } else if (evType === 'TOOL_CALL_RESULT' && typeof ev.content === 'string') {
              const chartSpec = JSON.parse(ev.content) as ChartSpec;
              setActiveChart(chartSpec);
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantTurnId ? { ...t, chart: chartSpec } : t
                )
              );
            } else if (evType === 'TEXT_MESSAGE_CONTENT') {
              const delta = String(ev.delta || '');
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantTurnId ? { ...t, content: t.content + delta } : t
                )
              );
            } else if (evType === 'CUSTOM' && evName === 'FOLLOW_UP_SUGGESTIONS' && ev.value) {
              const items = ((ev.value as { items?: FollowUpPrompt[] }).items || []);
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantTurnId ? { ...t, followUps: items } : t
                )
              );
            } else if (evType === 'CUSTOM' && evName === 'INTERRUPT' && ev.value) {
              const interrupt = ev.value as InterruptPayload;
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantTurnId
                    ? { ...t, interrupt, isReasoning: false, isStreaming: false }
                    : t
                )
              );
            } else if (evType === 'RUN_ERROR') {
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantTurnId
                    ? { ...t, error: String(ev.message || 'Execution failed'), isStreaming: false }
                    : t
                )
              );
            } else if (evType === 'RUN_FINISHED') {
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantTurnId
                    ? { ...t, isStreaming: false, isReasoning: false }
                    : t
                )
              );
            }
          }
        }
      } catch (err) {
        if ((err as Error).name !== 'AbortError') {
          setTurns((prev) =>
            prev.map((t) =>
              t.id === assistantTurnId
                ? {
                    ...t,
                    error:
                      'Could not reach the da’vinci FastAPI backend at /api/ag-ui. Make sure uvicorn is running on port 8000.',
                    isStreaming: false,
                    isReasoning: false,
                  }
                : t
            )
          );
        }
      } finally {
        setIsRunning(false);
      }
    },
    [sharedState, turns]
  );

  return {
    datasets,
    sharedState,
    turns,
    activeChart,
    setActiveChart,
    wireEvents,
    isRunning,
    engineHealth,
    uploadError,
    selectDataset,
    uploadDataset,
    addDataset,
    sendPrompt,
    resetThread,
  };
}
