import * as echarts from 'echarts';
import type { ReportView } from './types';
import { COLOURS, escapeHtml } from '../utils/reportChart';

/** The approved order for telling groups apart. Neighbours stay distinct for colour-blind readers. */
const SERIES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'];
const INK = '#171717';
const MUTED = '#5C5C57';
const GRID = '#ECEAE4';
const REST = '#A8A69F'; // "Not given" isn't a real group
const FONT = 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
const NOT_GIVEN = 'Not given';

export function figure(value: number | null, view: ReportView, brief = false): string {
  if (value === null) return '–';
  const { symbol, percent } = view.report;
  const size = Math.abs(value);
  const sign = value < 0 ? '-' : '';
  if (percent) return `${sign}${size.toLocaleString('en-AU', { maximumFractionDigits: 1 })}%`;
  if (brief && size >= 10_000) {
    const [divide, suffix] = size >= 999_500_000 ? [1e9, 'B'] : size >= 999_500 ? [1e6, 'M'] : [1e3, 'K'];
    return `${sign}${symbol}${(size / divide).toLocaleString('en-AU', { maximumFractionDigits: divide === 1e3 ? 1 : 2 })}${suffix}`;
  }
  const digits = Number.isInteger(value) && !symbol ? 0 : brief && size >= 100 ? 0 : 2;
  return `${sign}${symbol}${size.toLocaleString('en-AU', { minimumFractionDigits: symbol && !brief ? 2 : 0, maximumFractionDigits: size < 1 && !symbol ? 4 : digits })}`;
}

export function shape(view: ReportView) {
  const { points } = view.report.result;
  const labels = [...new Set(view.labels)];
  const series = [...new Set(points.map((p) => p.series))].sort((a, b) => Number(a === NOT_GIVEN) - Number(b === NOT_GIVEN) || String(a).localeCompare(String(b), 'en', { numeric: true }));
  const at = new Map(points.map((p, i) => [`${view.labels[i]}\u0000${p.series ?? ''}`, i]));
  return { labels, series, index: (label: string, s: string | null) => at.get(`${label}\u0000${s ?? ''}`) };
}

export function chartHeight(view: ReportView): number {
  const { labels, series } = shape(view);
  if (view.report.look.chart_type !== 'bar') return 300;
  return Math.max(120, labels.length * (series.length > 1 ? series.length * 14 + 14 : 32) + (series.length > 1 ? 56 : 16));
}

export function chartOption(view: ReportView): echarts.EChartsOption {
  const { look, result } = view.report;
  const { labels, series, index } = shape(view);
  const many = series.length > 1;
  const horizontal = look.chart_type === 'bar';
  const line = look.chart_type === 'line' || look.chart_type === 'area';
  const value = (label: string, s: string | null) => {
    const i = index(label, s);
    return i === undefined ? null : result.points[i].value;
  };
  const peak = Math.max(...result.points.map((p) => p.value ?? -Infinity));

  const names = { type: 'category' as const, data: labels, axisTick: { show: false }, axisLine: { lineStyle: { color: GRID } } };
  const amounts = {
    type: 'value' as const,
    axisLine: { show: false },
    axisTick: { show: false },
    splitLine: { lineStyle: { color: GRID, width: 1 } },
    axisLabel: { color: MUTED, fontSize: 11, fontFamily: FONT, formatter: (v: number) => figure(v, view, true) },
  };

  const plots = series.map((s, n) => {
    const colour = many ? (s === NOT_GIVEN ? REST : SERIES[n % SERIES.length]) : COLOURS[look.colour];
    const data = labels.map((label) => {
      const v = value(label, s);
      const negative = (v ?? 0) < 0;
      const radius = horizontal ? (negative ? [4, 0, 0, 4] : [0, 4, 4, 0]) : negative ? [0, 0, 4, 4] : [4, 4, 0, 0];
      return {
        value: v ?? undefined,
        itemStyle: line ? { color: colour, borderColor: '#FFFFFF', borderWidth: 2 } : { color: !many && label === NOT_GIVEN ? REST : colour, borderRadius: radius },
        label: {
          show: v !== null && !many && (horizontal || (!line && labels.length <= 6) || v === peak),
          position: (horizontal ? (negative ? 'left' : 'right') : negative ? 'bottom' : 'top') as 'right',
          color: INK,
          fontSize: 12,
          fontFamily: FONT,
          formatter: () => figure(v, view, true),
        },
      };
    });
    const name = s ?? view.report.measure;
    const few = labels.length <= 31;
    return line
      ? {
          type: 'line' as const, name, data, symbol: 'circle', symbolSize: 8, showSymbol: few, showAllSymbol: few, triggerLineEvent: false,
          lineStyle: { color: colour, width: 2 }, itemStyle: { color: colour },
          areaStyle: look.chart_type === 'area' && !many ? { color: colour, opacity: 0.1 } : undefined,
        }
      : { type: 'bar' as const, name, data, itemStyle: { color: colour }, barMaxWidth: many ? 14 : 24, barGap: '15%', barCategoryGap: '30%' };
  });

  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    legend: many ? { top: 0, left: 0, icon: 'roundRect', itemWidth: 12, itemHeight: 12, textStyle: { color: INK, fontSize: 12, fontFamily: FONT } } : undefined,
    grid: { top: many ? 44 : horizontal ? 4 : 28, right: horizontal ? 76 : 28, bottom: 4, left: 4, containLabel: true },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: line ? 'line' : 'shadow', lineStyle: { color: MUTED, type: 'solid' }, shadowStyle: { color: 'rgba(23,23,23,0.04)' } },
      backgroundColor: INK, borderWidth: 0, padding: [8, 12], confine: true,
      textStyle: { color: '#FAF9F6', fontSize: 12, fontFamily: FONT },
      formatter: (raw: unknown) => {
        const items = (Array.isArray(raw) ? raw : [raw]) as Array<{ dataIndex: number; seriesIndex: number; marker: string }>;
        const label = labels[items[0].dataIndex];
        if (!many) return `<b>${escapeHtml(figure(value(label, series[0]), view))}</b><br>${escapeHtml(label)}`;
        return `${escapeHtml(label)}<br>` + items.map((t) => `${t.marker}${escapeHtml(series[t.seriesIndex] ?? '')} <b>${escapeHtml(figure(value(label, series[t.seriesIndex]), view))}</b>`).join('<br>');
      },
    },
    xAxis: horizontal
      ? { ...amounts, axisLabel: { show: false }, splitLine: { show: false } }
      : { ...names, boundaryGap: !line, axisLabel: { color: MUTED, fontSize: 11, fontFamily: FONT, hideOverlap: true } },
    yAxis: horizontal ? { ...names, inverse: true, axisLabel: { color: INK, fontSize: 12, fontFamily: FONT, width: 170, overflow: 'truncate' as const } } : amounts,
    series: plots,
  };
}

export function chartSvg(view: ReportView, width: number): string {
  const chart = echarts.init(null, null, { renderer: 'svg', ssr: true, width, height: chartHeight(view) });
  chart.setOption(chartOption(view));
  const svg = chart.renderToSVGString();
  chart.dispose();
  return svg;
}
