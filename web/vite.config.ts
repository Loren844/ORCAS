import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // URL du serveur de parc (fog) vue depuis le serveur de développement. En mode `mock`
  // (`npm run dev:mock`), le faux fog de `scripts/mock-fog.mjs`.
  const fogUrl =
    process.env.ORCA_FOG_URL ?? (mode === 'mock' ? 'http://localhost:8001' : 'http://localhost:8000')
  // API d'incidents du simulateur, appelée par la console (docs/contracts/chaos-api.md).
  const simUrl = process.env.ORCA_SIM_URL ?? 'http://localhost:8100'

  return {
    plugins: [react()],
    server: {
      // `/api/tanks` → `${fogUrl}/tanks`, `/api/ws` → `${fogUrl}/ws` (WebSocket) : le navigateur
      // ne voit qu'une origine, pas de CORS.
      proxy: {
        '/api': {
          target: fogUrl,
          changeOrigin: true,
          ws: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
        },
        '/sim': {
          target: simUrl,
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/sim/, ''),
        },
      },
    },
  }
})
