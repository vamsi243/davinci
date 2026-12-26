import autoprefixer from 'autoprefixer';
import tailwindcss from 'tailwindcss';

// CopilotKit ships a finished stylesheet, built with a newer Tailwind than this app's, so ours must skip it.
const skipCopilotKit = (step) => (root, result) =>
  result.opts.from?.includes('/node_modules/@copilotkit/') ? undefined : step(root, result);

export default {
  plugins: [...tailwindcss().plugins.map(skipCopilotKit), autoprefixer()],
};
