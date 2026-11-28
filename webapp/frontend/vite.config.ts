import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Le backend FastAPI (webapp/backend) tourne sur :8000 ; Vite lui relaie l'API et le WebSocket.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
    },
  },
})
