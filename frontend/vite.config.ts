import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'
import { existsSync } from 'fs'

export default defineConfig(({ mode }) => {
  const rootEnvDir = resolve(__dirname, '..')
  const envDir = existsSync(resolve(rootEnvDir, '.env')) ? rootEnvDir : __dirname
  const env = loadEnv(mode, envDir, '')

  return {
    envDir,
    plugins: [vue()],
    resolve: {
      alias: {
        '@': resolve(__dirname, 'src'),
      },
    },
    server: {
      host: '0.0.0.0',
      port: 5173,
      allowedHosts: true,
      proxy: {
        '/api/v1': {
          target: env.VITE_API_BASE_URL || process.env.VITE_API_BASE_URL || 'http://localhost:8000',
          changeOrigin: true,
        },
        '/api': {
          target: env.VITE_API_BASE_URL || process.env.VITE_API_BASE_URL || 'http://localhost:8000',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
        },
      },
    },
    optimizeDeps: {
      include: ['maplibre-gl'],
    },
  }
})
