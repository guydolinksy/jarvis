import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const host = process.env.VITE_ALLOWED_HOST
export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    port: 8080,
    strictPort: true,
    allowedHosts: ['fe', ...(host ? [host] : [])],
    watch: { usePolling: true, interval: 300 },
    // Let the browser supply the gateway's scheme, host and published port.
    hmr: { path: '/__vite_hmr' },
  },
})
