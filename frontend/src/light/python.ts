import type { Answer, Ask } from './worker';

export const BIGGEST_MB = 50;
const API = '/api/studio/';

export type Progress = { state: 'loading' | 'ready' | 'failed'; text: string };

/** Starts Python in the background and answers the studio's requests with it, so nothing is sent anywhere. */
export function startPython(onProgress: (p: Progress) => void) {
  const worker = new Worker(new URL('./worker.ts', import.meta.url), { type: 'module' });
  const waiting = new Map<number, (r: Response) => void>();
  let next = 0;

  worker.onerror = (e) => onProgress({ state: 'failed', text: e.message || 'Python stopped working.' });
  worker.onmessage = ({ data }: MessageEvent<Answer>) => {
    if (data.type === 'progress') onProgress({ state: 'loading', text: data.text });
    else if (data.type === 'ready') onProgress({ state: 'ready', text: '' });
    else if (data.type === 'failed') onProgress({ state: 'failed', text: data.text });
    else {
      waiting.get(data.id)?.(new Response(data.body as BodyInit, { status: data.status, headers: data.headers }));
      waiting.delete(data.id);
    }
  };

  const network = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const request = new Request(input, init);
    const url = new URL(request.url);
    if (url.origin !== location.origin || !url.pathname.startsWith(API)) return network(input, init);
    const body = new Uint8Array(await request.arrayBuffer());
    if (body.length > BIGGEST_MB * 1e6) {
      return Response.json({ detail: `The browser version takes files up to ${BIGGEST_MB} MB. Use da’vinci on your computer for bigger ones.` }, { status: 413 });
    }
    const ask: Ask = { id: next++, method: request.method, path: decodeURIComponent(url.pathname), query: url.search.slice(1), kind: request.headers.get('content-type') ?? '', body };
    return new Promise((resolve) => {
      waiting.set(ask.id, resolve);
      worker.postMessage(ask, [body.buffer]);
    });
  };

  // Download links point at the same addresses, which only exist inside this page.
  document.addEventListener('click', async (e) => {
    const link = (e.target as Element | null)?.closest?.('a[href]');
    const path = link?.getAttribute('href');
    if (!path?.startsWith(API)) return;
    e.preventDefault();
    const reply = await window.fetch(path);
    if (!reply.ok) return;
    const name = reply.headers.get('content-disposition') ?? '';
    const save = document.createElement('a');
    save.href = URL.createObjectURL(await reply.blob());
    save.download = decodeURIComponent(name.match(/filename\*=utf-8''([^;]+)/i)?.[1] ?? name.match(/filename="([^"]+)"/)?.[1] ?? path.split('/').pop()!);
    save.click();
    setTimeout(() => URL.revokeObjectURL(save.href), 60_000);
  });
}
