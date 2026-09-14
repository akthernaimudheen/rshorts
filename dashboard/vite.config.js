import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

const backend = process.env.VITE_PROXY_TARGET || 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    proxy: {
      '/api': { target: backend, changeOrigin: true },
    },
  },
})
