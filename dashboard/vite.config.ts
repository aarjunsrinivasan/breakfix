import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// VITE_DEMO=1 builds a static replay of recorded runs (served from ../demo, no backend).
// VITE_BASE sets the public path, e.g. /breakfix/ for GitHub Pages.
const demo = process.env.VITE_DEMO === '1'

export default defineConfig({
  plugins: [react()],
  base: process.env.VITE_BASE ?? '/',
  publicDir: demo ? '../demo' : 'public',
  server: {
    port: 5174,
    proxy: {
      // The harness API already serves everything under /api, so no rewrite is needed.
      '/api': { target: process.env.BREAKFIX_API_URL ?? 'http://127.0.0.1:8300', changeOrigin: true },
    },
  },
})
