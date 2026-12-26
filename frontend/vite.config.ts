import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { copilotRuntime } from './copilotRuntime';

const apiTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000';

/** `npm run build:light` makes only the browser version, in dist-light. Any web host can serve that folder. */
export default defineConfig(({ mode }) => ({
  build: mode === 'light' ? { outDir: 'dist-light', rollupOptions: { input: 'light.html' } } : { rollupOptions: { input: ['index.html', 'light.html'] } },
  resolve: { alias: mode === 'light' ? [{ find: /^\.\/StudioChat$/, replacement: fileURLToPath(new URL('./src/light/NoChat.tsx', import.meta.url)) }] : [] },
  worker: { format: 'es' as const },
  plugins: [react(), copilotRuntime(apiTarget)],
  server: {
    port: 5173,
    // The browser version carries the backend's Python files. Nothing else outside this folder is served.
    fs: { allow: ['.', '../backend/app'] },
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
}));
