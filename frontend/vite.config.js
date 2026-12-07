import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // Part 14: frontend unit tests (npm test). Vitest + React Testing Library in jsdom.
  // Vitest 3 runs on its own bundled Vite (6/7), which compiles JSX with esbuild,
  // not the Vite 8 React plugin: use the automatic runtime there too.
  esbuild: { jsx: 'automatic' },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{js,jsx}'],
    setupFiles: ['src/test-setup.js'],
    restoreMocks: true,
  },
})
