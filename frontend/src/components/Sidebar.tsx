import React, { useRef } from 'react';
import {
  Database,
  Download,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Upload,
  CheckCircle2,
  AlertTriangle,
  FileText,
} from 'lucide-react';
import type { DatasetMetadata } from '../types/agui';
import type { ReportSummary } from '../types/report';
import type { WorkspaceSummary } from '../studio/types';

interface SidebarProps {
  collapsed: boolean;
  onToggleCollapse: () => void;
  datasets: DatasetMetadata[];
  activeDatasetId: string | null;
  onSelectDataset: (ds: DatasetMetadata) => void;
  onUploadFile: (file: File) => void;
  onMatchColumns: (ds: DatasetMetadata) => void;
  onNewThread: () => void;
  reports: ReportSummary[];
  activeReportId: string | null;
  onOpenReport: (id: string) => void;
  engineHealth: { engine: string; llm_mode: string; protocol: string } | null;
  uploadError: string | null;
  workspaces: WorkspaceSummary[];
  activeWorkspaceId: string | null;
  onOpenStudio: (id?: string) => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  collapsed,
  onToggleCollapse,
  datasets,
  activeDatasetId,
  onSelectDataset,
  onUploadFile,
  onMatchColumns,
  onNewThread,
  reports,
  activeReportId,
  onOpenReport,
  engineHealth,
  uploadError,
  workspaces,
  activeWorkspaceId,
  onOpenStudio,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      onUploadFile(file);
      e.target.value = '';
    }
  };

  if (collapsed) {
    return (
      <aside className="flex h-full w-14 flex-col items-center justify-between bg-rail py-4 border-r border-subtle">
        <div className="flex flex-col items-center gap-3">
          <button
            onClick={onToggleCollapse}
            title="Expand sidebar"
            className="rounded-lg p-2 text-muted hover:bg-subtle hover:text-ink transition-colors"
          >
            <PanelLeftOpen className="h-4 w-4" />
          </button>
          <button
            onClick={() => onOpenStudio()}
            title="New dataset"
            className="rounded-lg bg-surface p-2 text-ink border border-subtle hover:border-ink/25 transition-colors"
          >
            <Plus className="h-4 w-4" />
          </button>
        </div>
        <div className="flex flex-col items-center gap-2">
          <button
            onClick={() => fileInputRef.current?.click()}
            title="Upload CSV or Parquet"
            className="rounded-lg p-2 text-muted hover:bg-subtle hover:text-ink transition-colors"
          >
            <Upload className="h-4 w-4" />
          </button>
          <a
            href="/api/download-zip"
            download="da-vinci.zip"
            title="Download da’vinci app (.zip)"
            className="rounded-lg p-2 text-muted hover:bg-subtle hover:text-accent transition-colors"
          >
            <Download className="h-4 w-4" />
          </a>
        </div>
        <input
          ref={fileInputRef}
          type="file"
          accept=".csv,.parquet"
          className="hidden"
          onChange={handleFileChange}
        />
      </aside>
    );
  }

  return (
    <aside className="flex h-full w-64 shrink-0 flex-col justify-between bg-rail border-r border-subtle select-none">
      <div className="flex flex-col p-4 gap-5 overflow-y-auto">
        {/* Wordmark Header */}
        <div className="flex items-center justify-between">
          <button
            onClick={() => onOpenStudio()}
            className="font-serif text-[26px] leading-none tracking-tight text-ink hover:opacity-80 transition-opacity"
          >
            da’vinci
          </button>
          <button
            onClick={onToggleCollapse}
            title="Collapse sidebar"
            className="rounded-lg p-1.5 text-muted hover:bg-subtle hover:text-ink transition-colors"
          >
            <PanelLeftClose className="h-4 w-4" />
          </button>
        </div>

        {/* New Thread */}
        <button
          onClick={() => onOpenStudio()}
          className="flex items-center justify-center gap-2 rounded-xl bg-surface px-3.5 py-2.5 text-sm font-medium text-ink border border-subtle hover:border-ink/25 transition-colors"
        >
          <Plus className="h-4 w-4 text-accent" />
          New dataset
        </button>

        {workspaces.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <span className="px-1 text-xs font-medium text-muted">Datasets</span>
            {workspaces.map((w) => (
              <button
                key={w.id}
                type="button"
                onClick={() => onOpenStudio(w.id)}
                className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-left text-xs font-medium text-ink transition-colors ${
                  w.id === activeWorkspaceId ? 'border-ink/15 bg-surface' : 'border-transparent hover:bg-subtle/70'
                }`}
              >
                <Database className="h-3.5 w-3.5 shrink-0 text-muted" />
                <span className="truncate">{w.name}</span>
              </button>
            ))}
          </div>
        )}

        {/* Dataset Pointers */}
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between px-1">
            <span className="text-xs font-medium text-muted">Sales tools</span>
            <button
              onClick={() => fileInputRef.current?.click()}
              className="flex items-center gap-1 text-xs font-medium text-accent hover:text-accent-hover transition-colors"
            >
              <Upload className="h-3.5 w-3.5" />
              Add CSV
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,.parquet"
              className="hidden"
              onChange={handleFileChange}
            />
          </div>

          {uploadError && (
            <div className="rounded-lg bg-amber-soft px-2.5 py-2 text-xs text-amber-ink">
              {uploadError}
            </div>
          )}

          <div className="flex flex-col gap-1.5">
            {datasets.map((ds) => {
              const isActive = ds.dataset_id === activeDatasetId;
              const hasAlerts = ds.quality_alerts.length > 0;
              return (
                <div key={ds.dataset_id} className="flex flex-col">
                <button
                  onClick={() => onSelectDataset(ds)}
                  className={`flex flex-col items-start gap-1 rounded-xl px-3 py-2.5 text-left transition-colors ${
                    isActive
                      ? 'bg-surface text-ink border border-ink/15'
                      : 'text-muted hover:bg-subtle/70 hover:text-ink border border-transparent'
                  }`}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <Database
                        className={`h-3.5 w-3.5 shrink-0 ${
                          isActive ? 'text-accent' : 'text-muted'
                        }`}
                      />
                      <span className="truncate text-xs font-medium text-ink">
                        {ds.name}
                      </span>
                    </div>
                    {hasAlerts ? (
                      <span className="shrink-0" title={ds.quality_alerts[0].message}>
                        <AlertTriangle className="h-3.5 w-3.5 text-amber-ink" />
                      </span>
                    ) : (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-accent" />
                    )}
                  </div>
                  <div className="flex items-center gap-2 pl-5 text-[11px] text-muted">
                    <span>{ds.row_count.toLocaleString()} rows</span>
                    <span>·</span>
                    <span>{ds.column_count} cols</span>
                    <span>·</span>
                    <span className="uppercase">{ds.source_format}</span>
                  </div>
                </button>
                {isActive && (
                  <button
                    type="button"
                    onClick={() => onMatchColumns(ds)}
                    className="self-start px-3 pt-1.5 text-xs font-medium text-accent hover:text-accent-hover transition-colors"
                  >
                    Match columns
                  </button>
                )}
                </div>
              );
            })}
          </div>
        </div>

        <button type="button" onClick={onNewThread} className="-mt-3 self-start px-3 text-xs font-medium text-accent hover:text-accent-hover">
          New sales chat
        </button>

        {reports.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <span className="px-1 text-xs font-medium text-muted">Sales reports</span>
            {reports.map((r) => (
              <button
                key={r.id}
                type="button"
                onClick={() => onOpenReport(r.id)}
                className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-left text-xs font-medium text-ink transition-colors ${
                  r.id === activeReportId ? 'border-ink/15 bg-surface' : 'border-transparent hover:bg-subtle/70'
                }`}
              >
                <FileText className="h-3.5 w-3.5 shrink-0 text-muted" />
                <span className="truncate">{r.title || 'Untitled report'}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Footer Download & Protocol Status */}
      <div className="border-t border-subtle px-4 py-3 text-xs text-muted space-y-2.5">
        <a
          href="/api/download-zip"
          download="da-vinci.zip"
          className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-surface px-3 py-1.5 text-xs font-medium text-ink border border-subtle hover:border-accent/50 hover:text-accent transition-colors"
        >
          <Download className="h-3.5 w-3.5" />
          <span>Download app (.zip)</span>
        </a>
        <div>
          <div className="flex items-center justify-between">
            <span className="font-medium text-ink">Zero-row pointer</span>
            <span className="inline-block h-2 w-2 rounded-full bg-accent" />
          </div>
          <p className="mt-0.5 text-[11px] text-muted">
            {engineHealth
              ? `${engineHealth.protocol.toUpperCase()} · ${engineHealth.engine.toUpperCase()}`
              : 'AG-UI 1.0 · Local Pointer'}
          </p>
        </div>
      </div>
    </aside>
  );
};
