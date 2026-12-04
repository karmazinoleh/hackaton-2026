import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Проксі на бекенд: фронт ходить відносними /api і /ws
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8000',
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
})
