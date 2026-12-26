import type { Report, ReportBlock } from '../types/report';
import { chartSvg, escapeHtml as e, exact, points, short } from './reportChart';

export const STYLE = `
body{margin:0;background:#FAF9F6;color:#171717;font:15px/1.55 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{max-width:820px;margin:0 auto;padding:48px 24px}
h1{font:400 40px/1.1 "Instrument Serif",Georgia,serif;margin:0 0 12px}
h2{font-size:18px;margin:0 0 4px}
p{margin:0 0 8px}.muted{color:#5C5C57;font-size:13px}.text{white-space:pre-wrap}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px;margin:24px 0}
.tile,section{background:#fff;border:1px solid #ECEAE4;border-radius:14px}
.tile{padding:14px 16px}.tile b{display:block;font-size:24px;font-weight:600}
section{padding:22px;margin:18px 0;break-inside:avoid}
svg{display:block;max-width:100%;height:auto;margin:12px 0}
table{border-collapse:collapse;width:100%;font-size:13px;margin:10px 0}
td,th{text-align:left;padding:6px 8px;border-bottom:1px solid #ECEAE4}
td:last-child,th:last-child{text-align:right;font-variant-numeric:tabular-nums}
.check{display:flex;gap:8px;color:#5C5C57;font-size:13px;margin:12px 0}.check b{color:#0F766E;white-space:nowrap}.check.off b{color:#B45309}
.warn{background:#FFFBEB;color:#B45309;border-radius:10px;padding:10px 14px;margin:12px 0}
summary{cursor:pointer;color:#5C5C57;font-size:13px}
[contenteditable]:hover{outline:1px dashed #A8A69F;outline-offset:4px}
[contenteditable]:focus{outline:2px solid #0F766E;outline-offset:4px}
[contenteditable]:empty::before{content:attr(data-hint);color:#5C5C57}
.bar{display:flex;gap:12px;align-items:center;margin-bottom:28px}
button{font:inherit;font-size:13px;padding:7px 14px;border-radius:9px;border:1px solid #D9D6CD;background:#fff;cursor:pointer}
@media print{.bar,details,[contenteditable]:empty{display:none}body{background:#fff}main{padding:0}}`;

// Saves whatever is on the page now, including text the reader has changed.
export const SCRIPT = `document.getElementById('save').onclick=function(){
var a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['<!DOCTYPE html>'+document.documentElement.outerHTML],{type:'text/html'}));
a.download='report-edited.html';a.click();setTimeout(function(){URL.revokeObjectURL(a.href)},1000)};
document.getElementById('print').onclick=function(){window.print()};`;

export const CHECK_TITLES = { matched: '✓ Matches your file', different: 'Doesn’t match your file', not_checked: 'Not checked against your file' };
export const OLD_REPORT = 'This report was made before figures were compared with the original file. Clean the file again to check it.';

export const editable = (tag: string, text: string, hint = 'Click to add text', cls = '') =>
  `<${tag} contenteditable="plaintext-only" class="${cls}" data-hint="${e(hint)}">${e(text)}</${tag}>`;

function table(block: ReportBlock, symbol: string): string {
  const { result, look } = block;
  const rows = points(result, look)
    .map((p) => `<tr><td>${e(p.label)}</td><td>${e(exact(p.value, result.unit, symbol))}</td></tr>`)
    .join('');
  return `<table><thead><tr><th></th><th>${e(result.metric)}</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function section(block: ReportBlock, symbol: string): string {
  const { result, look } = block;
  const numbers = table(block, symbol);
  const body =
    look.chart_type === 'table'
      ? numbers
      : `<div role="img" aria-label="${e(`${look.title}. ${result.summary}`)}">${chartSvg(result, look, symbol, 760)}</div>
<details><summary>See the numbers</summary>${numbers}</details>`;
  return `<section>${editable('h2', look.title, 'Chart title')}${editable('p', result.summary)}${body}
${result.notes.map((n) => `<p class="muted">${e(n)}</p>`).join('')}${editable('p', look.comment, 'Click to add a comment', 'text')}</section>`;
}

/** What the comparison with the original file found. Not editable, so it can't be changed by accident. */
function sourceCheck(report: Report): string {
  const check = report.source_check;
  const matched = check?.status === 'matched';
  return `<div class="check${matched ? '' : ' off'}"><b>${CHECK_TITLES[check?.status ?? 'not_checked']}</b><span>${e(check?.detail ?? OLD_REPORT)}</span></div>`;
}

/** One file with everything in it. Opens offline, and its text can be edited in the browser. */
export function reportHtml(report: Report): string {
  const tiles = report.headlines
    .map((h) => `<div class="tile"><span class="muted">${e(h.label)}</span><b>${e(short(h.value, h.unit, report.symbol))}</b></div>`)
    .join('');
  return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${e(report.title)}</title><style>${STYLE}</style></head><body><main>
<div class="bar"><button id="save">Save my changes as a copy</button><button id="print">Print or save as PDF</button><span class="muted">Click any text to edit it.</span></div>
${editable('h1', report.title, 'Report title')}${editable('p', report.intro, 'Click to add an introduction', 'text')}
${sourceCheck(report)}
${report.warnings.map((w) => `<div class="warn"><b>Check this:</b> ${e(w)}</div>`).join('')}
<div class="tiles">${tiles}</div>
${report.blocks.filter((b) => !b.look.hidden).map((b) => section(b, report.symbol)).join('\n')}
<p class="muted">${e(report.source_note)}</p>
</main><script>${SCRIPT}</script></body></html>`;
}
