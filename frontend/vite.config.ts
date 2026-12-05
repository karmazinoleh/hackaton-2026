import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Проксі на бекенд: фронт ходить відносними /api і /ws.
// BACKEND_URL — оверайд (кілька worktree-бекендів одночасно; дефолт :8000)
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': process.env.BACKEND_URL ?? 'http://localhost:8000',
      '/ws': { target: (process.env.BACKEND_URL ?? 'http://localhost:8000').replace('http', 'ws'), ws: true },
    },
  },
})
