/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        ground: '#FAF9F6',
        rail: '#F3F2EE',
        surface: '#FFFFFF',
        subtle: '#ECEAE4',
        ink: '#171717',
        muted: '#5C5C57',
        accent: {
          DEFAULT: '#0F766E',
          hover: '#115E59',
          soft: '#F0FDFA',
        },
        amber: {
          ink: '#B45309',
          soft: '#FFFBEB',
        },
      },
      fontFamily: {
        serif: ['"Instrument Serif"', 'Georgia', 'serif'],
        sans: ['Inter', '-apple-system', 'BlinkMacSystemFont', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
    },
  },
  plugins: [],
};
