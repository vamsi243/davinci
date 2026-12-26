import React, { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import {
  ArrowUp,
  BarChart3,
  Code2,
  Download,
  Maximize2,
  Sparkles,
  Table2,
  X,
} from 'lucide-react';
import type { ChartSpec, ClickedFilter } from '../types/agui';

interface InteractiveChartProps {
  spec: ChartSpec;
  onClickToAsk: (prompt: string, filter: ClickedFilter) => void;
  onPinToCanvas?: (spec: ChartSpec) => void;
  height?: number;
  compact?: boolean;
}

function formatMetric(val: number, fmt: ChartSpec['y_format']): string {
  if (fmt === 'percent') return `${val.toFixed(1)}%`;
  if (fmt === 'number') return val.toLocaleString();
  if (Math.abs(val) >= 1_000_000) return `$${(val / 1_000_000).toFixed(2)}M`;
  if (Math.abs(val) >= 1_000) return `$${(val / 1_000).toFixed(1)}K`;
  return `$${val.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

export const InteractiveChart: React.FC<InteractiveChartProps> = ({
  spec,
  onClickToAsk,
  onPinToCanvas,
  height = 300,
  compact = false,
}) => {
  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const chartInstanceRef = useRef<echarts.ECharts | null>(null);
  const [view, setView] = useState<'chart' | 'table' | 'sql'>('chart');
  const [popover, setPopover] = useState<{
    x: number;
    y: number;
    label: string;
    value: number;
    seriesName: string;
  } | null>(null);
  const [customQuestion, setCustomQuestion] = useState('');

  useEffect(() => {
    if (view !== 'chart' || !chartContainerRef.current) return;

    const chart = echarts.init(chartContainerRef.current);
    chartInstanceRef.current = chart;

    const anomalySet = new Set(spec.anomaly_labels);
    const isHorizontal = spec.chart_type === 'horizontal_bar';
    const isLineOrArea = spec.chart_type === 'line' || spec.chart_type === 'area';

    const primarySeries = spec.series[0];
    const dataPoints = (primarySeries?.data || []).map((val, idx) => {
      const cat = spec.categories[idx];
      const isAnomaly = anomalySet.has(cat);
      return {
        value: val,
        itemStyle: {
          color: isAnomaly ? '#B45309' : '#0F766E',
          borderRadius: isHorizontal ? [0, 4, 4, 0] : [4, 4, 0, 0],
        },
      };
    });

    const option: echarts.EChartsOption = {
      animationDuration: 420,
      grid: {
        top: 24,
        right: 20,
        bottom: 36,
        left: isHorizontal ? 118 : 56,
        containLabel: false,
      },
      tooltip: {
        trigger: 'axis',
        backgroundColor: '#171717',
        borderWidth: 0,
        padding: [8, 12],
        textStyle: { color: '#FAF9F6', fontSize: 12, fontFamily: 'Inter, sans-serif' },
        formatter: (params: unknown) => {
          const arr = Array.isArray(params) ? params : [params];
          const item = arr[0] as { name?: string; value?: number | { value: number } };
          if (!item) return '';
          const rawVal = typeof item.value === 'object' && item.value !== null ? item.value.value : Number(item.value ?? 0);
          const isOutlier = anomalySet.has(String(item.name));
          return `
            <div style="font-weight:600;margin-bottom:2px">${item.name}${isOutlier ? ' · Outlier' : ''}</div>
            <div>${spec.y_metric.replace('_', ' ')}: <b>${formatMetric(rawVal, spec.y_format)}</b></div>
            <div style="font-size:11px;color:#A3A39E;margin-top:4px">Click point to ask da’vinci</div>
          `;
        },
      },
      xAxis: isHorizontal
        ? {
            type: 'value',
            axisLine: { show: false },
            axisTick: { show: false },
            splitLine: { lineStyle: { color: '#ECEAE4' } },
            axisLabel: {
              color: '#5C5C57',
              fontSize: 11,
              formatter: (v: number) => formatMetric(v, spec.y_format),
            },
          }
        : {
            type: 'category',
            data: spec.categories,
            axisLine: { lineStyle: { color: '#E2DFD7' } },
            axisTick: { show: false },
            axisLabel: { color: '#5C5C57', fontSize: 11 },
          },
      yAxis: isHorizontal
        ? {
            type: 'category',
            data: spec.categories,
            inverse: true,
            axisLine: { lineStyle: { color: '#E2DFD7' } },
            axisTick: { show: false },
            axisLabel: { color: '#171717', fontSize: 12, fontWeight: 500 },
          }
        : {
            type: 'value',
            axisLine: { show: false },
            axisTick: { show: false },
            splitLine: { lineStyle: { color: '#ECEAE4' } },
            axisLabel: {
              color: '#5C5C57',
              fontSize: 11,
              formatter: (v: number) => formatMetric(v, spec.y_format),
            },
          },
      series: [
        isLineOrArea
          ? {
              name: primarySeries?.name || spec.y_metric,
              type: 'line',
              smooth: 0.25,
              symbol: 'circle',
              symbolSize: (_val: unknown, params: { name: string }) =>
                anomalySet.has(params.name) ? 10 : 7,
              lineStyle: { color: '#0F766E', width: 2.5 },
              areaStyle:
                spec.chart_type === 'area'
                  ? {
                      color: 'rgba(15, 118, 110, 0.08)',
                    }
                  : undefined,
              data: dataPoints,
            }
          : {
              name: primarySeries?.name || spec.y_metric,
              type: 'bar',
              barMaxWidth: 38,
              data: dataPoints,
            },
      ],
    };

    chart.setOption(option);

    chart.on('click', (params) => {
      const label = String(params.name ?? '');
      const rawVal =
        typeof params.value === 'object' && params.value !== null && 'value' in params.value
          ? Number((params.value as { value: number }).value)
          : Number(params.value ?? 0);
      const evt = params.event?.event as MouseEvent | undefined;
      const rect = chartContainerRef.current?.getBoundingClientRect();
      const relX = evt && rect ? evt.clientX - rect.left : 140;
      const relY = evt && rect ? evt.clientY - rect.top : 100;

      setPopover({
        x: Math.max(12, Math.min(relX - 120, (rect?.width || 400) - 290)),
        y: Math.max(12, Math.min(relY + 10, height - 160)),
        label,
        value: rawVal,
        seriesName: String(params.seriesName || spec.y_metric),
      });
      setCustomQuestion('');
    });

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => {
      window.removeEventListener('resize', handleResize);
      chart.dispose();
    };
  }, [spec, view, height]);

  const triggerClickAction = (
    action: ClickedFilter['action'],
    prompt: string
  ) => {
    if (!popover) return;
    const filter: ClickedFilter = {
      active_chart_id: spec.chart_id,
      dimension: spec.x_dimension,
      value: popover.label,
      series: popover.seriesName,
      metric_name: spec.y_metric,
      metric_value: popover.value,
      action,
    };
    setPopover(null);
    onClickToAsk(prompt, filter);
  };

  const handleExportCsv = () => {
    const header = `${spec.x_dimension},${spec.y_metric},row_count`;
    const body = spec.rows
      .map((r) => `"${String(r.dimension).replace(/"/g, '""')}",${r.value},${r.row_count}`)
      .join('\n');
    const blob = new Blob([`${header}\n${body}`], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${spec.chart_id}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="my-4 rounded-2xl bg-surface border border-subtle overflow-hidden">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-4 pb-3 border-b border-subtle/80">
        <div className="min-w-0">
          <h3 className="text-[15px] font-semibold text-ink leading-snug">{spec.title}</h3>
          <p className="mt-0.5 text-xs text-muted">{spec.subtitle}</p>
        </div>

        <div className="flex items-center gap-1.5">
          <div className="flex items-center rounded-lg bg-rail p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setView('chart')}
              className={`flex items-center gap-1 rounded-md px-2 py-1 font-medium transition-colors ${
                view === 'chart' ? 'bg-surface text-ink' : 'text-muted hover:text-ink'
              }`}
            >
              <BarChart3 className="h-3.5 w-3.5" />
              {!compact && <span>Chart</span>}
            </button>
            <button
              type="button"
              onClick={() => setView('table')}
              className={`flex items-center gap-1 rounded-md px-2 py-1 font-medium transition-colors ${
                view === 'table' ? 'bg-surface text-ink' : 'text-muted hover:text-ink'
              }`}
            >
              <Table2 className="h-3.5 w-3.5" />
              {!compact && <span>Data</span>}
            </button>
            <button
              type="button"
              onClick={() => setView('sql')}
              className={`flex items-center gap-1 rounded-md px-2 py-1 font-medium transition-colors ${
                view === 'sql' ? 'bg-surface text-ink' : 'text-muted hover:text-ink'
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              {!compact && <span>SQL</span>}
            </button>
          </div>

          <button
            type="button"
            onClick={handleExportCsv}
            title="Export aggregated slice to CSV"
            className="rounded-lg p-1.5 text-muted hover:bg-rail hover:text-ink transition-colors"
          >
            <Download className="h-3.5 w-3.5" />
          </button>

          {onPinToCanvas && (
            <button
              type="button"
              onClick={() => onPinToCanvas(spec)}
              title="Inspect in da’vinci Canvas"
              className="rounded-lg p-1.5 text-muted hover:bg-rail hover:text-accent transition-colors"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Body */}
      <div className="relative px-3 py-3">
        {view === 'chart' && (
          <>
            <div ref={chartContainerRef} style={{ height }} className="w-full" />

            {/* Killer UX Pattern: Click-to-Ask inline popover */}
            {popover && (
              <div
                style={{ left: popover.x, top: popover.y }}
                className="absolute z-20 w-72 rounded-xl bg-surface border border-ink/15 shadow-lg p-3.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-ink">
                      <Sparkles className="h-3.5 w-3.5 text-accent" />
                      <span>
                        {spec.x_dimension}: {popover.label}
                      </span>
                    </div>
                    <div className="mt-0.5 text-xs text-muted">
                      {spec.y_metric.replace('_', ' ')}:{' '}
                      <span className="font-medium text-ink">
                        {formatMetric(popover.value, spec.y_format)}
                      </span>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setPopover(null)}
                    className="rounded p-0.5 text-muted hover:text-ink"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() =>
                      triggerClickAction(
                        'explain',
                        `Explain what drove ${spec.x_dimension} = ${popover.label} (${formatMetric(
                          popover.value,
                          spec.y_format
                        )})`
                      )
                    }
                    className="rounded-lg bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent hover:bg-accent hover:text-white transition-colors"
                  >
                    Explain point
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      triggerClickAction(
                        'drilldown',
                        `Drill down into ${spec.x_dimension} = ${popover.label}`
                      )
                    }
                    className="rounded-lg bg-rail px-2.5 py-1 text-xs font-medium text-ink hover:bg-subtle transition-colors"
                  >
                    Drill down
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      triggerClickAction(
                        'exclude',
                        `Exclude ${popover.label} and re-plot ${spec.y_metric}`
                      )
                    }
                    className="rounded-lg bg-rail px-2.5 py-1 text-xs font-medium text-muted hover:text-ink hover:bg-subtle transition-colors"
                  >
                    Exclude & re-plot
                  </button>
                </div>

                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!customQuestion.trim()) return;
                    triggerClickAction(
                      'custom',
                      `Regarding ${spec.x_dimension} = ${popover.label}: ${customQuestion.trim()}`
                    );
                  }}
                  className="mt-2.5 flex items-center gap-1.5 rounded-lg bg-ground border border-subtle px-2.5 py-1.5 focus-within:border-accent/60"
                >
                  <input
                    type="text"
                    value={customQuestion}
                    onChange={(e) => setCustomQuestion(e.target.value)}
                    placeholder="Ask da’vinci about this point…"
                    className="w-full bg-transparent text-xs text-ink placeholder:text-muted focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={!customQuestion.trim()}
                    className="rounded bg-accent p-1 text-white disabled:opacity-35"
                  >
                    <ArrowUp className="h-3 w-3" />
                  </button>
                </form>
              </div>
            )}
          </>
        )}

        {view === 'table' && (
          <div className="max-h-72 overflow-auto px-2">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-subtle text-muted">
                  <th className="py-2 font-medium">{spec.x_dimension}</th>
                  <th className="py-2 text-right font-medium">{spec.y_metric}</th>
                  <th className="py-2 text-right font-medium">Rows aggregated</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-subtle/60">
                {spec.rows.map((row) => (
                  <tr key={row.dimension} className="hover:bg-ground/80">
                    <td className="py-2 font-medium text-ink">{row.dimension}</td>
                    <td className="py-2 text-right font-mono text-ink">
                      {formatMetric(row.value, spec.y_format)}
                    </td>
                    <td className="py-2 text-right font-mono text-muted">
                      {row.row_count.toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {view === 'sql' && (
          <pre className="overflow-x-auto rounded-xl bg-rail/80 p-3.5 font-mono text-xs text-ink leading-relaxed">
            {spec.sql}
          </pre>
        )}
      </div>

      {/* Footer note */}
      <div className="flex items-center justify-between px-5 py-2 bg-ground/60 border-t border-subtle/60 text-[11px] text-muted">
        <span>
          {spec.factsheet.row_count_scanned.toLocaleString()} pointer rows →{' '}
          {spec.factsheet.aggregated_points} summary points
        </span>
        {spec.anomaly_labels.length > 0 && (
          <span className="font-medium text-amber-ink">
            {spec.anomaly_labels.length} outlier{spec.anomaly_labels.length > 1 ? 's' : ''} highlighted
          </span>
        )}
      </div>
    </div>
  );
};
