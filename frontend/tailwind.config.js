/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Plus Jakarta Sans"', 'Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
      colors: {
        brand: {
          50: '#ecfdf5',
          100: '#d1fae5',
          200: '#a7f3d0',
          300: '#6ee7b7',
          400: '#34d399',
          500: '#10b981',
          600: '#0d7a54',
          700: '#0a5f42',
          800: '#084c35',
          900: '#063d2b',
          950: '#042419',
        },
        rail: {
          DEFAULT: '#0c1411',
          elevated: '#14201b',
          border: '#1f2f28',
        },
        canvas: {
          DEFAULT: '#f6f7f5',
          muted: '#eeefec',
        },
        ink: {
          900: '#101815',
          700: '#33413c',
          500: '#5b6862',
          400: '#85918b',
        },
      },
      boxShadow: {
        card: '0 1px 2px 0 rgb(16 24 21 / 0.04), 0 1px 3px 0 rgb(16 24 21 / 0.03)',
        'card-hover': '0 8px 20px -6px rgb(16 24 21 / 0.09), 0 2px 6px -2px rgb(16 24 21 / 0.04)',
        popover: '0 16px 36px -8px rgb(16 24 21 / 0.16), 0 4px 12px -2px rgb(16 24 21 / 0.06)',
      },
    },
  },
  plugins: [],
}
