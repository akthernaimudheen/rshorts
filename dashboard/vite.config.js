import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Backend target for the dev proxy. Set VITE_PROXY_TARGET=http://localhost:8000
// to run the dev server on the host against a backend reachable at localhost.
const backend = process.env.VITE_PROXY_TARGET || 'http://localhost:8000'

// https://vitejs.dev/config/
export default defineConfig({
  // PHASE 2: the upstream seo() plugin is disabled. On build it emitted ~20
  // static marketing and LEGAL pages under upstream's identity - privacy.html,
  // terms.html, aviso-legal.html, competitor comparison pages, llms.txt -
  // which the static mount would then serve as though they were ours.
  // Upstream attribution belongs in the licence and notices, not in
  // customer-facing legal text. Re-enable only with pages written for the
  // real operating entity.
  plugins: [react()],
  server: {
    proxy: {
      // Only the beta API surface is proxied. The upstream /videos,
      // /thumbnails, /gallery, /video and /render proxies are gone: those
      // mounts and routes no longer exist, and forwarding them would imply
      // otherwise.
      '/api': { target: backend, changeOrigin: true },
    },
  },
})
