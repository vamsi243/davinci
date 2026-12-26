import type { ReportView, WorkspaceView } from './types';
import { count } from './types';
import { chartSvg, figure } from './chart';
import { escapeHtml as e } from '../utils/reportChart';
import { editable, SCRIPT, STYLE } from '../utils/reportHtml';

function section(view: ReportView): string {
  const { look, result, summary, reading, status, stale } = view.report;
  const rows = result.points.map((p, i) => `<tr><td>${e(view.labels[i])}</td>${p.series === null ? '' : `<td>${e(p.series)}</td>`}<td>${e(figure(p.value, view))}</td></tr>`).join('');
  const table = `<table><tbody>${rows}</tbody></table>`;
  const single = result.points.length === 1 && !view.report.query?.by.length;
  const body = !result.points.length
    ? '<p>No rows matched.</p>'
    : single
      ? `<p style="font-size:36px;font-weight:600">${e(figure(result.points[0].value, view))}</p>`
      : look.chart_type === 'table'
        ? table
        : `<div role="img" aria-label="${e(`${look.title}. ${summary}`)}">${chartSvg(view, 760)}</div><details><summary>See the numbers</summary>${table}</details>`;
  const good = status === 'matched' && !stale;
  return `<section>${editable('h2', look.title, 'Title')}${editable('p', summary)}<p class="muted">${e(reading)}</p>${body}
${editable('p', look.comment, 'Click to add a comment', 'text')}<div class="check${good ? '' : ' off'}"><b>${stale ? 'Made from an older clean table' : good ? '✓ Worked out twice, and matches' : 'Not checked'}</b></div></section>`;
}

/** One file with everything in it. Opens offline, and its text can be edited in the browser. */
export function studioHtml(view: WorkspaceView): string {
  return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${e(view.name)}</title><style>${STYLE}</style></head><body><main>
<div class="bar"><button id="save">Save my changes as a copy</button><button id="print">Print or save as PDF</button><span class="muted">Click any text to edit it.</span></div>
${editable('h1', view.name, 'Report title')}${editable('p', '', 'Click to add an introduction', 'text')}
${view.reports.map(section).join('\n')}
<p class="muted">From ${e(view.file)}: ${count(view.check?.rows_source)} rows uploaded, ${count(view.check?.rows_clean)} after cleaning.</p>
</main><script>${SCRIPT}</script></body></html>`;
}
