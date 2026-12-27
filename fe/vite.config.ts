import { createReadStream } from 'node:fs'
import { realpath, stat } from 'node:fs/promises'
import { resolve, sep } from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const host = process.env.VITE_ALLOWED_HOST
export default defineConfig({
  plugins: [react(), {
    name: 'mounted-downloads',
    configureServer(server) {
      const root=resolve(server.config.publicDir,'static')
      // Resolve on each request so a newly published relative symlink works without restarting Vite.
      server.middlewares.use(async (request,response,next)=>{
        const path=request.url?.split('?')[0]
        if (!path?.startsWith('/static/')) return next()
        if (request.method!=='GET' && request.method!=='HEAD') {
          response.statusCode=405
          response.setHeader('Allow','GET, HEAD')
          response.end()
          return
        }
        try {
          const parts=decodeURIComponent(path.slice('/static/'.length)).split('/')
          if (parts.some(part=>!part || part.startsWith('.') || part.includes('\\'))) throw new Error()
          const file=await realpath(resolve(root,...parts))
          if (!file.startsWith(root+sep)) throw new Error()
          const info=await stat(file)
          if (!info.isFile()) throw new Error()
          response.setHeader('Content-Disposition','attachment')
          response.setHeader('Content-Type','application/octet-stream')
          response.setHeader('Content-Length',info.size)
          response.setHeader('Cache-Control','no-store')
          response.setHeader('X-Content-Type-Options','nosniff')
          if (request.method==='HEAD') {response.end(); return}
          const stream=createReadStream(file)
          response.on('close',()=>stream.destroy())
          stream.on('error',()=>response.destroy()).pipe(response)
        } catch {
          response.statusCode=404
          response.end()
        }
      })
    },
  }],
  server: {
    headers: {'Referrer-Policy':'no-referrer'},
    host: '0.0.0.0',
    port: 8080,
    strictPort: true,
    allowedHosts: ['fe', ...(host ? [host] : [])],
    watch: { usePolling: true, interval: 300 },
    // Let the browser supply the gateway's scheme, host and published port.
    hmr: { path: '/__vite_hmr' },
  },
})
