import React, { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import { AlertTriangle, CheckCircle2, Code2, Trash2 } from 'lucide-react';
import type { Look, Point, ReportView, Table } from './types';
import { count } from './types';
import { chartHeight, chartOption, figure, shape } from './chart';
import { COLOURS } from '../utils/reportChart';
import type { ChartType, Colour } from '../types/report';
import { message, request } from '../utils/api';
import { button, card, Dialog, field, Grid } from './ui';
import { RowTrace } from './RowTrace';
import { CodeDialog } from './LogTab';

const TYPES: Record<ChartType, string> = { bar: 'Bars', column: 'Columns', line: 'Line', area: 'Area', table: 'Table' };

const Chart: React.FC<{ view: ReportView; onPoint?: (index: number) => void }> = ({ view, onPoint }) => {
  const box = useRef<HTMLDivElement | null>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const latest = useRef({ view, onPoint });
  latest.current = { view, onPoint };
  const height = chartHeight(view);

  useEffect(() => {
    const instance = echarts.init(box.current!, null, { renderer: 'svg' });
    chart.current = instance;
    instance.on('click', (p) => {
      const { labels, series, index } = shape(latest.current.view);
      const at = index(labels[p.dataIndex], series[p.seriesIndex ?? 0]);
      if (at !== undefined) latest.current.onPoint?.(at);
    });
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(box.current!);
    return () => {
      observer.disconnect();
      instance.dispose();
    };
  }, []);
  const { result, look } = view.report;
  useEffect(() => {
    chart.current?.setOption(chartOption(latest.current.view), true);
    // Typing in the title or comment shouldn't redraw the chart.
  }, [result, look.chart_type, look.colour]);

  return <div ref={box} role="img" aria-label={`${look.title}. ${view.report.summary}`} style={{ height }} className="w-full" />;
};

export const Numbers: React.FC<{ view: ReportView; onPoint?: (index: number) => void }> = ({ view, onPoint }) => {
  const { points } = view.report.result;
  const many = points.some((p) => p.series !== null);
  const [all, setAll] = useState(false);
  const cell = 'border-b border-subtle/70 px-3 py-1.5';
  return (
    <div className="max-h-80 overflow-auto rounded-xl border border-subtle">
      <table className="w-full text-xs">
        <tbody>
          {points.slice(0, all ? undefined : 100).map((p, i) => (
            <tr key={i}>
              <td className={cell}>{view.labels[i]}</td>
              {many && <td className={cell}>{p.series}</td>}
              <td className={`${cell} text-right tabular-nums`}>
                {onPoint ? <button type="button" title="See the rows behind this figure" onClick={() => onPoint(i)} className="text-accent hover:underline">{figure(p.value, view)}</button> : figure(p.value, view)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!all && points.length > 100 && <button type="button" onClick={() => setAll(true)} className="w-full py-2 text-xs font-medium text-accent">Show all {count(points.length)}</button>}
    </div>
  );
};

const Behind: React.FC<{ view: ReportView; url: string; at: number; onClose: () => void }> = ({ view, url, at, onClose }) => {
  const point: Point = view.report.result.points[at];
  const [table, setTable] = useState<Table | null>(null);
  const [offset, setOffset] = useState(0);
  const [row, setRow] = useState<number | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const query = new URLSearchParams({ label: point.label, offset: String(offset) });
    if (point.series !== null) query.set('series', point.series);
    request<Table>(`${url}/reports/${view.report.id}/rows?${query}`, 'GET').then(setTable).catch((e) => setError(message(e)));
  }, [url, view.report.id, point, offset]);
  const name = [view.labels[at], point.series].filter(Boolean).join(', ');
  return (
    <>
      <Dialog title={`${name}: ${figure(point.value, view)}`} onClose={onClose}>
        {error && <p className="text-sm text-amber-ink">{error}</p>}
        {table && (
          <>
            <div className="mb-3 flex items-center justify-between gap-3 text-xs text-muted">
              <span>Worked out from {count(table.total)} rows. Click a row number to see it in your file.</span>
              <span className="flex gap-2">
                <button type="button" disabled={!offset} onClick={() => setOffset(offset - 50)} className={button}>Previous</button>
                <button type="button" disabled={offset + 50 >= table.total} onClick={() => setOffset(offset + 50)} className={button}>Next</button>
              </span>
            </div>
            <Grid columns={table.columns} rows={table.rows} onRow={setRow} />
          </>
        )}
      </Dialog>
      {row !== null && <RowTrace url={url} row={row} onClose={() => setRow(null)} />}
    </>
  );
};

interface Props {
  view: ReportView;
  url: string;
  onLook: (look: Look) => void;
  onDelete: () => void;
}

export const ReportCard: React.FC<Props> = ({ view, url, onLook, onDelete }) => {
  const { report } = view;
  const { look } = report;
  const [at, setAt] = useState<number | null>(null);
  const [code, setCode] = useState(false);
  const single = report.result.points.length === 1 && !report.query?.by.length;
  const many = report.result.points.some((p) => p.series !== null);
  const drill = report.query && !report.stale ? setAt : undefined;
  const text = (key: 'title' | 'comment') => (e: React.FocusEvent<HTMLInputElement | HTMLTextAreaElement>) => e.target.value !== look[key] && onLook({ ...look, [key]: e.target.value });

  return (
    <article className={`${card} p-5`} aria-label={look.title}>
      <div className="flex items-start gap-3">
        <input key={look.title} defaultValue={look.title} onBlur={text('title')} aria-label="Report title" className="min-w-0 flex-1 rounded-md bg-transparent text-base font-semibold text-ink hover:bg-ground focus:bg-ground focus:outline-none" />
        <button type="button" aria-label="See the code" title="See the code" onClick={() => setCode(true)} className="rounded p-1 text-muted hover:text-ink"><Code2 className="h-4 w-4" /></button>
        <button type="button" aria-label="Remove report" title="Remove report" onClick={onDelete} className="rounded p-1 text-muted hover:text-ink"><Trash2 className="h-4 w-4" /></button>
      </div>
      {report.summary && <p className="mt-1 text-sm text-ink">{report.summary}</p>}
      <p className="mt-0.5 text-xs text-muted">{report.reading}</p>
      {report.doubted && (
        <p className="mt-1.5 flex items-center gap-1.5 text-xs text-amber-ink"><AlertTriangle className="h-3.5 w-3.5 shrink-0" /> The figures are right, but this may not be what you asked for.</p>
      )}

      <div className="my-4">
        {!report.result.points.length ? (
          <p className="text-sm text-muted">No rows matched.</p>
        ) : single ? (
          <button type="button" disabled={!drill} onClick={() => drill?.(0)} className="text-4xl font-semibold tabular-nums text-ink">{figure(report.result.points[0].value, view)}</button>
        ) : look.chart_type === 'table' ? (
          <Numbers view={view} onPoint={drill} />
        ) : (
          <>
            <Chart view={view} onPoint={drill} />
            <details className="mt-2 text-xs text-muted"><summary className="cursor-pointer">See the numbers</summary><div className="mt-2 text-ink"><Numbers view={view} onPoint={drill} /></div></details>
          </>
        )}
      </div>

      <textarea key={look.comment} defaultValue={look.comment} onBlur={text('comment')} rows={look.comment ? 2 : 1} placeholder="Add a comment" aria-label="Comment" className="w-full resize-y rounded-md bg-transparent text-sm text-ink placeholder:text-muted hover:bg-ground focus:bg-ground focus:outline-none" />

      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-subtle pt-3">
        <span className={`flex items-center gap-1.5 text-xs ${report.status === 'matched' && !report.stale ? 'text-accent' : 'text-amber-ink'}`} title={report.detail}>
          {report.status === 'matched' && !report.stale ? <CheckCircle2 className="h-3.5 w-3.5" /> : <AlertTriangle className="h-3.5 w-3.5" />}
          {report.stale ? 'Made from an older clean table' : report.status === 'matched' ? 'Worked out twice, and matches' : 'Not checked'}
        </span>
        {!single && report.result.points.length > 0 && (
          <span className="ml-auto flex items-center gap-2">
            {!many && look.chart_type !== 'table' &&
              (Object.keys(COLOURS) as Colour[]).map((c) => (
                <button key={c} type="button" aria-label={`Colour ${c}`} aria-pressed={look.colour === c} onClick={() => onLook({ ...look, colour: c })} style={{ background: COLOURS[c] }} className={`h-4 w-4 rounded-full ${look.colour === c ? 'ring-2 ring-ink ring-offset-2' : ''}`} />
              ))}
            <select aria-label="Chart type" value={look.chart_type} onChange={(e) => onLook({ ...look, chart_type: e.target.value as ChartType })} className={field}>
              {view.chart_types.map((t) => <option key={t} value={t}>{TYPES[t]}</option>)}
            </select>
          </span>
        )}
      </div>
      {at !== null && <Behind view={view} url={url} at={at} onClose={() => setAt(null)} />}
      {code && <CodeDialog url={url} file={report.code} onClose={() => setCode(false)} />}
    </article>
  );
};
