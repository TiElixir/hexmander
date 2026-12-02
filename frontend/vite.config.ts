import os from 'node:os'
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Keep the dependency cache out of the bind-mounted source tree.
  cacheDir: path.join(os.tmpdir(), 'vite-cache'),
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    // node_modules lives one level above the project (see Dockerfile).
    fs: { allow: ['..'] },
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET ?? 'http://api:8000',
        ws: true,
        rewrite: (p) => p.replace(/^\/api/, ''),
      },
    },
  },
})
