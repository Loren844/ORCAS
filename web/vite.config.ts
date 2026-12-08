import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// URL du serveur de parc (fog) vue depuis le serveur de développement.
const fogUrl = process.env.ORCA_FOG_URL ?? 'http://localhost:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // `/api/tanks` → `${fogUrl}/tanks` : le navigateur ne voit qu'une origine, pas de CORS.
    proxy: {
      '/api': {
        target: fogUrl,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
