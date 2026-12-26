import React, { useState } from 'react';
import {
  Activity,
  Database,
  Layers,
  PanelRightClose,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import type { ChartSpec, ClickedFilter, SharedState, WireEvent } from '../types/agui';
import { InteractiveChart } from './InteractiveChart';

interface WorkspaceCanvasProps {
  activeChart: ChartSpec | null;
  sharedState: SharedState;
  wireEvents: WireEvent[];
  onClose: () => void;
  onClickToAsk: (prompt: string, filter: ClickedFilter) => void;
}

function fmtNum(val: number, fmt: ChartSpec['y_format'] = 'currency'): string {
  if (fmt === 'percent') return `${val.toFixed(1)}%`;
  if (fmt === 'number') return val.toLocaleString();
  if (Math.abs(val) >= 1_000_000) return `$${(val / 1_000_000).toFixed(2)}M`;
  if (Math.abs(val) >= 1_000) return `$${(val / 1_000).toFixed(1)}K`;
  return `$${val.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

export const WorkspaceCanvas: React.FC<WorkspaceCanvasProps> = ({
  activeChart,
  sharedState,
  wireEvents,
  onClose,
  onClickToAsk,
}) => {
  const [tab, setTab] = useState<'canvas' | 'state' | 'wire'>('canvas');

  return (
    <aside className="flex h-full w-full lg:w-[460px] xl:w-[520px] shrink-0 flex-col bg-surface border-l border-subtle">
      {/* Top Bar */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-subtle">
        <div className="flex items-center gap-1 rounded-lg bg-rail p-0.5 text-xs">
          <button
            type="button"
            onClick={() => setTab('canvas')}
            className={`flex items-center gap-1.5 rounded-md px-2.5 py-1.5 font-medium transition-colors ${
              tab === 'canvas' ? 'bg-surface text-ink' : 'text-muted hover:text-ink'
            }`}
          >
            <Layers className="h-3.5 w-3.5" />
            <span>Canvas</span>
          </button>
          <button
            type="button"
            onClick={() => setTab('state')}
            className={`flex items-center gap-1.5 rounded-md px-2.5 py-1.5 font-medium transition-colors ${
              tab === 'state' ? 'bg-surface text-ink' : 'text-muted hover:text-ink'
            }`}
          >
            <Database className="h-3.5 w-3.5" />
            <span>Shared State</span>
          </button>
          <button
            type="button"
            onClick={() => setTab('wire')}
            className={`flex items-center gap-1.5 rounded-md px-2.5 py-1.5 font-medium transition-colors ${
              tab === 'wire' ? 'bg-surface text-ink' : 'text-muted hover:text-ink'
            }`}
          >
            <Activity className="h-3.5 w-3.5" />
            <span>AG-UI ({wireEvents.length})</span>
          </button>
        </div>

        <button
          type="button"
          onClick={onClose}
          title="Close Canvas panel"
          className="rounded-lg p-1.5 text-muted hover:bg-rail hover:text-ink transition-colors"
        >
          <PanelRightClose className="h-4 w-4" />
        </button>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto p-4">
        {tab === 'canvas' && (
          <>
            {!activeChart ? (
              <div className="flex h-full flex-col items-center justify-center text-center px-6 py-16">
                <Layers className="h-7 w-7 text-muted/60 mb-3" />
                <p className="text-sm font-medium text-ink">No active visual yet</p>
                <p className="mt-1 text-xs text-muted leading-relaxed">
                  Charts and verified statistical factsheets stream here automatically as da’vinci runs.
                </p>
              </div>
            ) : (
              <div className="space-y-5">
                <InteractiveChart
                  spec={activeChart}
                  onClickToAsk={onClickToAsk}
                  height={250}
                  compact
                />

                {/* Deterministic Insight Factsheet */}
                <div>
                  <h4 className="text-xs font-semibold text-muted mb-2.5">
                    Verified statistical factsheet (Python / DuckDB)
                  </h4>

                  <div className="grid grid-cols-2 gap-2.5">
                    <div className="rounded-xl bg-ground p-3 border border-subtle">
                      <div className="text-[11px] text-muted">Rows scanned</div>
                      <div className="mt-1 font-mono text-sm font-semibold text-ink">
                        {activeChart.factsheet.row_count_scanned.toLocaleString()}
                      </div>
                    </div>
                    <div className="rounded-xl bg-ground p-3 border border-subtle">
                      <div className="text-[11px] text-muted">Mean per bucket</div>
                      <div className="mt-1 font-mono text-sm font-semibold text-ink">
                        {activeChart.factsheet.mean_metric_value !== null
                          ? fmtNum(activeChart.factsheet.mean_metric_value, activeChart.y_format)
                          : '—'}
                      </div>
                    </div>
                  </div>

                  {/* Trend & Delta */}
                  {activeChart.factsheet.trend && (
                    <div className="mt-3 rounded-xl bg-ground p-3.5 border border-subtle space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium text-ink">Trend & Delta</span>
                        <span
                          className={`inline-flex items-center gap-1 font-mono font-medium ${
                            activeChart.factsheet.trend.overall_change_pct >= 0
                              ? 'text-accent'
                              : 'text-amber-ink'
                          }`}
                        >
                          {activeChart.factsheet.trend.overall_change_pct >= 0 ? (
                            <TrendingUp className="h-3.5 w-3.5" />
                          ) : (
                            <TrendingDown className="h-3.5 w-3.5" />
                          )}
                          {activeChart.factsheet.trend.overall_change_pct >= 0 ? '+' : ''}
                          {activeChart.factsheet.trend.overall_change_pct}%
                        </span>
                      </div>
                      <div className="grid grid-cols-2 gap-2 text-xs text-muted">
                        <div>
                          Peak:{' '}
                          <span className="font-medium text-ink">
                            {activeChart.factsheet.trend.peak_label} (
                            {fmtNum(activeChart.factsheet.trend.peak_value, activeChart.y_format)})
                          </span>
                        </div>
                        <div>
                          Trough:{' '}
                          <span className="font-medium text-ink">
                            {activeChart.factsheet.trend.trough_label} (
                            {fmtNum(activeChart.factsheet.trend.trough_value, activeChart.y_format)})
                          </span>
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Pareto Concentration */}
                  {activeChart.factsheet.pareto && (
                    <div className="mt-3 rounded-xl bg-ground p-3.5 border border-subtle">
                      <div className="flex items-center justify-between text-xs mb-2">
                        <span className="font-medium text-ink">Pareto concentration</span>
                        <span className="font-mono text-accent font-medium">
                          Top 3 = {activeChart.factsheet.pareto.top_3_share_pct}%
                        </span>
                      </div>
                      <div className="space-y-1.5">
                        {activeChart.factsheet.pareto.top_3.map((item) => (
                          <div key={item.label} className="flex items-center justify-between text-xs">
                            <span className="text-ink">{item.label}</span>
                            <span className="font-mono text-muted">
                              {fmtNum(item.value, activeChart.y_format)} ({item.share_pct}%)
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Anomalies */}
                  {activeChart.factsheet.anomalies.length > 0 && (
                    <div className="mt-3 rounded-xl bg-amber-soft/70 p-3.5 border border-amber-ink/20">
                      <div className="text-xs font-medium text-amber-ink mb-2">
                        Detected outliers (Z-score / IQR)
                      </div>
                      <div className="space-y-1.5">
                        {activeChart.factsheet.anomalies.map((a) => (
                          <div key={a.label} className="flex items-center justify-between text-xs">
                            <span className="font-medium text-ink">
                              {a.label} ({a.direction})
                            </span>
                            <span className="font-mono text-amber-ink">
                              z = {a.z_score > 0 ? `+${a.z_score}` : a.z_score}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Correlations */}
                  {activeChart.factsheet.correlations.length > 0 && (
                    <div className="mt-3 rounded-xl bg-ground p-3.5 border border-subtle">
                      <div className="text-xs font-medium text-ink mb-2">
                        Top numeric correlations
                      </div>
                      <div className="space-y-1.5">
                        {activeChart.factsheet.correlations.slice(0, 3).map((c) => (
                          <div
                            key={`${c.col_a}_${c.col_b}`}
                            className="flex items-center justify-between text-xs"
                          >
                            <span className="font-mono text-[11px] text-ink">
                              {c.col_a} ↔ {c.col_b}
                            </span>
                            <span className="font-mono text-muted">
                              r = {c.pearson_r > 0 ? `+${c.pearson_r}` : c.pearson_r}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}
          </>
        )}

        {tab === 'state' && (
          <div className="space-y-4">
            <div className="rounded-xl bg-ground p-3.5 border border-subtle">
              <div className="text-xs font-semibold text-ink">Zero-Raw-Row Pointer State</div>
              <p className="mt-1 text-xs text-muted leading-relaxed">
                Synced continuously via AG-UI <code className="font-mono">STATE_SNAPSHOT</code> and{' '}
                <code className="font-mono">STATE_DELTA</code>. Only pointers, metadata, and
                transformation specs cross the wire.
              </p>
            </div>

            <pre className="overflow-x-auto rounded-xl bg-rail/80 p-3.5 font-mono text-[11px] text-ink leading-relaxed">
              {JSON.stringify(
                {
                  active_dataset_id: sharedState.active_dataset_id,
                  active_chart_id: sharedState.active_chart_id,
                  transformation_spec: sharedState.transformation_spec,
                  clicked_filter: sharedState.clicked_filter,
                  row_count_in_pointer: sharedState.metadata?.row_count ?? 0,
                  raw_rows_transmitted: 0,
                },
                null,
                2
              )}
            </pre>

            {sharedState.metadata && (
              <div>
                <h4 className="text-xs font-semibold text-muted mb-2">
                  Dataset schema ({sharedState.metadata.column_count} columns)
                </h4>
                <div className="divide-y divide-subtle rounded-xl border border-subtle overflow-hidden">
                  {sharedState.metadata.columns.map((col) => (
                    <div
                      key={col.name}
                      className="flex items-center justify-between bg-ground/50 px-3 py-2 text-xs"
                    >
                      <div>
                        <span className="font-mono font-medium text-ink">{col.name}</span>
                        <span className="ml-2 text-[11px] text-muted">{col.semantic_type}</span>
                      </div>
                      <span className="font-mono text-[11px] text-muted">
                        {col.null_count > 0 ? `${col.null_pct}% null` : '0% null'}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {tab === 'wire' && (
          <div className="space-y-2">
            {wireEvents.length === 0 ? (
              <p className="text-xs text-muted text-center py-12">
                No AG-UI events streamed yet. Ask a question to inspect live SSE frames.
              </p>
            ) : (
              [...wireEvents].reverse().map((ev) => (
                <div
                  key={ev.id}
                  className="rounded-xl bg-ground px-3 py-2 border border-subtle font-mono text-[11px]"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-accent">{ev.summary}</span>
                    <span className="text-muted">
                      {new Date(ev.timestamp).toLocaleTimeString()}
                    </span>
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </div>
    </aside>
  );
};
