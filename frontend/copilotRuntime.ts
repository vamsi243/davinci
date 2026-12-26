import type { IncomingMessage, ServerResponse } from 'node:http';
import type { Connect, Plugin } from 'vite';

const PATH = '/api/copilotkit';

/**
 * CopilotKit's free runtime, running inside the web server. It only passes chat messages between
 * the page and the Python agent. All the logic lives in backend/app/report/chat.py and backend/app/studio.
 */
export function copilotRuntime(backend: string): Plugin {
  const attach = async (middlewares: Connect.Server) => {
    // Must be set before the runtime loads, or it reports usage to CopilotKit.
    process.env.COPILOTKIT_TELEMETRY_DISABLED = 'true';
    const [{ CopilotRuntime }, { createCopilotNodeListener }, { HttpAgent }] = await Promise.all([
      import('@copilotkit/runtime/v2'),
      import('@copilotkit/runtime/v2/node'),
      import('@ag-ui/client'),
    ]);
    const listener = createCopilotNodeListener({
      runtime: new CopilotRuntime({
        agents: {
          report: new HttpAgent({ url: `${backend}/api/report-chat` }),
          studio: new HttpAgent({ url: `${backend}/api/studio/chat` }),
        },
      }),
      basePath: PATH,
      cors: false,
    });
    middlewares.use((req: IncomingMessage, res: ServerResponse, next: Connect.NextFunction) => {
      if (req.url === PATH || req.url?.startsWith(`${PATH}/`) || req.url?.startsWith(`${PATH}?`)) void listener(req, res);
      else next();
    });
  };
  return {
    name: 'copilot-runtime',
    configureServer: (server) => attach(server.middlewares),
    configurePreviewServer: (server) => attach(server.middlewares),
  };
}
