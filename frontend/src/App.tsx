import React, { useCallback, useEffect, useState } from 'react';
import { PanelRightOpen } from 'lucide-react';
import { useAgUiAgent } from './hooks/useAgUiAgent';
import { Sidebar } from './components/Sidebar';
import { EmptyState } from './components/EmptyState';
import { ChatStream } from './components/ChatStream';
import { Composer } from './components/Composer';
import { WorkspaceCanvas } from './components/WorkspaceCanvas';
import { MappingScreen } from './components/MappingScreen';
import { ReportPicker } from './components/ReportPicker';
import { ReportView } from './components/ReportView';
import type { ReportSummary } from './types/report';
import { request } from './utils/api';
import { Studio } from './studio/Studio';
import { StudioHome } from './studio/StudioHome';
import type { WorkspaceSummary } from './studio/types';

export default function App() {
  const {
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
  } = useAgUiAgent();

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [canvasOpen, setCanvasOpen] = useState(true);

  const [mappingId, setMappingId] = useState<string | null>(null);

  const [reports, setReports] = useState<ReportSummary[]>([]);
  const [reportId, setReportId] = useState<string | null>(null);
  const [reportSource, setReportSource] = useState<{ runId: string; name: string } | null>(null);

  const refreshReports = useCallback(() => {
    request<ReportSummary[]>('/api/reports', 'GET').then(setReports).catch(() => undefined);
  }, []);
  useEffect(refreshReports, [refreshReports]);

  // The studio is where new work starts. The sales tools open from the sidebar.
  const [studio, setStudio] = useState<'home' | { id: string } | null>('home');
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const refreshWorkspaces = useCallback(() => {
    request<WorkspaceSummary[]>('/api/studio/workspaces', 'GET').then(setWorkspaces).catch(() => undefined);
  }, []);
  useEffect(refreshWorkspaces, [refreshWorkspaces]);
  const openStudio = (id?: string) => {
    setStudio(id ? { id } : 'home');
    refreshWorkspaces();
  };

  /** Back to the sales chat, whichever screen is open. */
  const closeScreens = () => {
    setStudio(null);
    setMappingId(null);
    setReportId(null);
    setReportSource(null);
  };

  const mappingDataset = datasets.find((d) => d.dataset_id === mappingId) ?? null;
  const screenOpen = Boolean(studio || mappingDataset || reportId || reportSource);
  const hasConversation = turns.length > 0;

  const uploadAndMatch = async (file: File) => {
    const meta = await uploadDataset(file);
    if (meta) {
      closeScreens();
      setMappingId(meta.dataset_id);
    }
  };

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-ground text-ink">
      {/* Left Collapsible Rail */}
      <Sidebar
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((prev) => !prev)}
        datasets={datasets}
        activeDatasetId={sharedState.active_dataset_id}
        onSelectDataset={(ds) => {
          closeScreens();
          selectDataset(ds);
        }}
        onUploadFile={uploadAndMatch}
        onMatchColumns={(ds) => {
          closeScreens();
          selectDataset(ds);
          setMappingId(ds.dataset_id);
        }}
        onNewThread={() => {
          closeScreens();
          resetThread();
        }}
        reports={reports}
        activeReportId={reportId}
        onOpenReport={(id) => {
          closeScreens();
          setReportId(id);
        }}
        engineHealth={engineHealth}
        uploadError={uploadError}
        workspaces={workspaces}
        activeWorkspaceId={studio && studio !== 'home' ? studio.id : null}
        onOpenStudio={openStudio}
      />

      {/* Main Column */}
      <main className="flex flex-1 min-w-0 flex-col h-full">
        {/* Top Minimal Utility Bar (shown once thread starts) */}
        {hasConversation && !screenOpen && (
          <header className="flex items-center justify-between px-6 py-3 border-b border-subtle bg-ground/90">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="text-xs font-medium text-muted truncate">
                {sharedState.metadata
                  ? `${sharedState.metadata.name} · ${sharedState.metadata.row_count.toLocaleString()} rows`
                  : 'Active thread'}
              </span>
            </div>

            {!canvasOpen && (
              <button
                type="button"
                onClick={() => setCanvasOpen(true)}
                className="flex items-center gap-1.5 rounded-lg bg-surface px-3 py-1.5 text-xs font-medium text-ink border border-subtle hover:border-ink/20 transition-colors"
              >
                <PanelRightOpen className="h-3.5 w-3.5 text-accent" />
                <span>Open Canvas</span>
              </button>
            )}
          </header>
        )}

        {/* Center Content */}
        <div className="flex-1 overflow-y-auto">
          {studio === 'home' ? (
            <StudioHome workspaces={workspaces} onOpen={openStudio} />
          ) : studio ? (
            <Studio key={studio.id} id={studio.id} onChanged={refreshWorkspaces} onDeleted={() => openStudio()} />
          ) : reportId ? (
            <ReportView key={reportId} reportId={reportId} aiReady={Boolean(engineHealth && engineHealth.llm_mode !== 'local_deterministic')} onSaved={refreshReports} />
          ) : reportSource ? (
            <ReportPicker
              {...reportSource}
              onClose={() => setReportSource(null)}
              onCreated={(report) => {
                closeScreens();
                setReportId(report.id);
                refreshReports();
              }}
            />
          ) : mappingDataset ? (
            <MappingScreen
              key={mappingDataset.dataset_id}
              dataset={mappingDataset}
              onClose={() => setMappingId(null)}
              onCleaned={addDataset}
              onAsk={(clean) => {
                resetThread();
                selectDataset(clean);
                setMappingId(null);
              }}
              onReport={(runId) => setReportSource({ runId, name: mappingDataset.name })}
            />
          ) : !hasConversation ? (
            <EmptyState
              activeDataset={sharedState.metadata}
              onSubmit={(prompt) => {
                setCanvasOpen(true);
                sendPrompt(prompt);
              }}
              onUploadFile={uploadAndMatch}
            />
          ) : (
            <ChatStream
              turns={turns}
              isRunning={isRunning}
              onFollowUp={(prompt) => sendPrompt(prompt)}
              onClickToAsk={(prompt, filter) => {
                setCanvasOpen(true);
                sendPrompt(prompt, { clickedFilter: filter });
              }}
              onResolveInterrupt={(turnId, optionId, resumePrompt) =>
                sendPrompt(resumePrompt, {
                  resumeInterrupt: { turnId, optionId, resumePrompt },
                })
              }
              onPinToCanvas={(spec) => {
                setActiveChart(spec);
                setCanvasOpen(true);
              }}
            />
          )}
        </div>

        {/* Sticky Bottom Composer (when conversation is active) */}
        {hasConversation && !screenOpen && (
          <div className="border-t border-subtle bg-ground px-5 py-4">
            <div className="mx-auto w-full max-w-3xl">
              <Composer
                activeDataset={sharedState.metadata}
                disabled={isRunning}
                onSubmit={(prompt) => sendPrompt(prompt)}
                onUploadFile={uploadAndMatch}
                placeholder="Ask a follow-up, compare segments, or click any chart point…"
              />
            </div>
          </div>
        )}
      </main>

      {/* Right Manus AI-style Split Canvas */}
      {hasConversation && canvasOpen && !screenOpen && (
        <WorkspaceCanvas
          activeChart={activeChart}
          sharedState={sharedState}
          wireEvents={wireEvents}
          onClose={() => setCanvasOpen(false)}
          onClickToAsk={(prompt, filter) => sendPrompt(prompt, { clickedFilter: filter })}
        />
      )}
    </div>
  );
}
