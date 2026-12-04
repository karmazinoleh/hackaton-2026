import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Проксі на бекенд: фронт ходить відносними /api і /ws.
// BACKEND=http://localhost:8010 npm run dev — щоб не конфліктувати з
// чужим дев-сервером на 8000 (дефолт 8000 не змінюється).
const backend = process.env.BACKEND ?? 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': backend,
      '/ws': { target: backend.replace(/^http/, 'ws'), ws: true },
    },
  },
})
