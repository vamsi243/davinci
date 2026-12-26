/** Runs the backend's own Python files inside the page. See backend/app/studio/browser.py. */

// Python and its packages come from Pyodide's official download site. The version is fixed so results don't change.
const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/';
const PACKAGES = ['duckdb', 'fastapi', 'pydantic', 'pyyaml', 'micropip'];
const MULTIPART = 'python-multipart==0.0.37'; // reads the uploaded file. The only package Pyodide doesn't have

const FILES = import.meta.glob(
  [
    '../../../backend/app/{__init__,config,system}.py',
    '../../../backend/app/intake/{__init__,profile,sample,source,transform_template}.py',
    '../../../backend/app/studio/*.py',
    '../../../backend/app/studio/templates/*.yaml',
    '!**/{agents,ai_api}.py',
  ],
  { query: '?raw', import: 'default', eager: true },
) as Record<string, string>;

export interface Ask { id: number; method: string; path: string; query: string; kind: string; body: Uint8Array }
export type Answer =
  | { type: 'progress'; text: string }
  | { type: 'ready' }
  | { type: 'failed'; text: string }
  | { type: 'answer'; id: number; status: number; headers: Record<string, string>; body: Uint8Array };

const page = self as unknown as { postMessage: (m: Answer, transfer?: Transferable[]) => void; onmessage: ((e: MessageEvent<Ask>) => void) | null };

async function start() {
  if (!Object.keys(FILES).some((f) => f.endsWith('/studio/browser.py'))) throw new Error('The Python files are missing from this build.');
  page.postMessage({ type: 'progress', text: 'Getting Python ready' });
  const { loadPyodide } = await import(/* @vite-ignore */ `${PYODIDE}pyodide.mjs`);
  const python = await loadPyodide({ indexURL: PYODIDE });
  page.postMessage({ type: 'progress', text: 'Getting the data tools ready' });
  await python.loadPackage(PACKAGES);
  await python.pyimport('micropip').install(MULTIPART);
  page.postMessage({ type: 'progress', text: 'Starting' });
  for (const [path, text] of Object.entries(FILES)) {
    const target = `/davinci/${path.split('/backend/')[1]}`;
    python.FS.mkdirTree(target.slice(0, target.lastIndexOf('/')));
    python.FS.writeFile(target, text);
  }
  python.runPython('import os, sys\nos.environ["DAVINCI_DATA_DIR"] = "/data"\nsys.path.insert(0, "/davinci")');
  return python.pyimport('app.studio.browser').handle;
}

const ready = start();
ready.then(
  () => page.postMessage({ type: 'ready' }),
  (e) => page.postMessage({ type: 'failed', text: String(e?.message ?? e) }),
);

page.onmessage = async ({ data }) => {
  try {
    const handle = await ready;
    const reply = await handle(data.method, data.path, data.query, data.kind, data.body);
    const [status, headers, body] = reply.toJs({ dict_converter: Object.fromEntries });
    reply.destroy();
    page.postMessage({ type: 'answer', id: data.id, status, headers, body }, [body.buffer]);
  } catch (e) {
    console.error(e);
    const body = new TextEncoder().encode(JSON.stringify({ detail: 'Something went wrong. The file may be too big for the browser version.' }));
    page.postMessage({ type: 'answer', id: data.id, status: 500, headers: { 'content-type': 'application/json' }, body });
  }
};
