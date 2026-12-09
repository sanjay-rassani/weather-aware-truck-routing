import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  build: {
    chunkSizeWarningLimit: 1400, // maplibre-gl v6 is ~1.1 MB minified (~350 kB gzipped) and needed on first paint
  },
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})
