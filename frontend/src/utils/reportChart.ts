import * as echarts from 'echarts';
import type { AnalysisResult, Colour, Look, Unit } from '../types/report';

/** Each one passes the contrast and colour-strength checks on white. */
export const COLOURS: Record<Colour, string> = {
  blue: '#257de0',
  green: '#008a17',
  violet: '#6a4ce2',
  orange: '#c2410c',
  magenta: '#be185d',
};
const INK = '#171717';
const MUTED = '#5C5C57';
const GRID = '#ECEAE4';
const CONTEXT = '#A8A69F'; // for "Not given" and "All others", which aren't real groups
const FONT = 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';

export const escapeHtml = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);

/** The exact figure, for tables and tooltips. */
export function exact(value: number | null, unit: Unit, symbol: string): string {
  if (value === null) return '–';
  if (unit === 'percent') return `${value.toFixed(1)}%`;
  const digits = unit === 'money' ? 2 : 0;
  const size = Math.abs(value).toLocaleString('en-AU', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return `${value < 0 ? '-' : ''}${unit === 'money' ? symbol : ''}${size}`;
}

/** A short figure, for axes, bar labels and headline tiles. */
export function short(value: number | null, unit: Unit, symbol: string): string {
  if (value === null) return '–';
  if (unit === 'percent') return `${Number(value.toFixed(1))}%`;
  const size = Math.abs(value);
  const [divide, suffix] = size >= 999_500_000 ? [1e9, 'B'] : size >= 999_500 ? [1e6, 'M'] : size >= 10_000 ? [1e3, 'K'] : [1, ''];
  const text = (size / divide).toLocaleString('en-AU', { maximumFractionDigits: divide === 1 ? (size < 100 ? 2 : 0) : divide === 1e3 ? 1 : 2 });
  return `${value < 0 ? '-' : ''}${unit === 'money' ? symbol : ''}${text}${suffix}`;
}

const isLeftover = (label: string) => label === 'Not given' || label.startsWith('All others (');

export interface Point {
  label: string;
  value: number | null;
}

/** The result in display order. Time and discount bands always keep their natural order. */
export function points(result: AnalysisResult, look: Look): Point[] {
  const all = result.labels.map((label, i) => ({ label, value: result.values[i] }));
  if (result.shape !== 'category' || look.sort === 'value') return all;
  return all.sort(
    (a, b) => Number(isLeftover(a.label)) - Number(isLeftover(b.label)) || a.label.localeCompare(b.label, 'en', { numeric: true }),
  );
}

export function chartHeight(result: AnalysisResult, look: Look): number {
  return look.chart_type === 'bar' ? Math.max(120, result.labels.length * 34 + 16) : 280;
}

export function chartOption(result: AnalysisResult, look: Look, symbol: string): echarts.EChartsOption {
  const data = points(result, look);
  const colour = COLOURS[look.colour];
  const horizontal = look.chart_type === 'bar';
  const isLine = look.chart_type === 'line' || look.chart_type === 'area';
  const known = data.map((d) => d.value).filter((v): v is number => v !== null);
  const peak = Math.max(...known);
  const peakAt = data.findIndex((d) => d.value === peak);
  const fewColumns = data.length <= 6;

  const labelStyle = { color: INK, fontSize: 12, fontFamily: FONT };
  const names = {
    type: 'category' as const,
    data: data.map((d) => d.label),
    axisTick: { show: false },
    axisLine: { lineStyle: { color: GRID } },
  };
  const amounts = {
    type: 'value' as const,
    axisLine: { show: false },
    axisTick: { show: false },
    splitLine: { lineStyle: { color: GRID, width: 1 } },
    axisLabel: { color: MUTED, fontSize: 11, fontFamily: FONT, formatter: (v: number) => short(v, result.unit, symbol) },
  };

  const items = data.map((d, i) => {
    const negative = (d.value ?? 0) < 0;
    const radius = horizontal ? (negative ? [4, 0, 0, 4] : [0, 4, 4, 0]) : negative ? [0, 0, 4, 4] : [4, 4, 0, 0];
    // Bars have room for every value. Lines and crowded columns only label the highest.
    const labelled = horizontal || (!isLine && fewColumns) || i === peakAt;
    return {
      value: d.value ?? undefined,
      itemStyle: isLine
        ? { color: colour, borderColor: '#FFFFFF', borderWidth: 2 }
        : { color: isLeftover(d.label) ? CONTEXT : colour, borderRadius: radius },
      symbolSize: isLine && i === peakAt ? 10 : 8,
      label: {
        ...labelStyle,
        show: labelled && d.value !== null,
        position: (horizontal ? (negative ? 'left' : 'right') : negative ? 'bottom' : 'top') as 'right',
        formatter: () => short(d.value, result.unit, symbol),
      },
    };
  });

  const series: echarts.SeriesOption = isLine
    ? {
        type: 'line',
        data: items,
        symbol: 'circle',
        showAllSymbol: data.length <= 31,
        showSymbol: data.length <= 31,
        lineStyle: { color: colour, width: 2, cap: 'round', join: 'round' },
        areaStyle: look.chart_type === 'area' ? { color: colour, opacity: 0.1 } : undefined,
      }
    : { type: 'bar', data: items, barMaxWidth: horizontal ? 20 : 24, barCategoryGap: '30%' };

  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    grid: { top: horizontal ? 4 : 28, right: horizontal ? 72 : 28, bottom: 4, left: 4, containLabel: true },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: isLine ? 'line' : 'shadow', lineStyle: { color: MUTED, type: 'solid' }, shadowStyle: { color: 'rgba(23,23,23,0.04)' } },
      backgroundColor: INK,
      borderWidth: 0,
      padding: [8, 12],
      confine: true,
      textStyle: { color: '#FAF9F6', fontSize: 12, fontFamily: FONT },
      formatter: (params: unknown) => {
        const first = (Array.isArray(params) ? params[0] : params) as { dataIndex: number };
        const point = data[first.dataIndex];
        return `<b>${escapeHtml(exact(point.value, result.unit, symbol))}</b><br>${escapeHtml(point.label)}`;
      },
    },
    xAxis: horizontal
      ? { ...amounts, axisLabel: { show: false }, splitLine: { show: false } }
      : { ...names, boundaryGap: !isLine, axisLabel: { color: MUTED, fontSize: 11, fontFamily: FONT, hideOverlap: true } },
    yAxis: horizontal
      ? { ...names, inverse: true, axisLabel: { ...labelStyle, width: 170, overflow: 'truncate' as const } }
      : amounts,
    series: [series],
  };
}

/** The same chart as a picture, for the downloaded report. */
export function chartSvg(result: AnalysisResult, look: Look, symbol: string, width: number): string {
  const chart = echarts.init(null, null, { renderer: 'svg', ssr: true, width, height: chartHeight(result, look) });
  chart.setOption(chartOption(result, look, symbol));
  const svg = chart.renderToSVGString();
  chart.dispose();
  return svg;
}
