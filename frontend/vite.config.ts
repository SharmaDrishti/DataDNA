import {fileURLToPath} from 'node:url'
import tailwind from '@tailwindcss/vite'
import {defineConfig, loadEnv} from 'vite'

export default defineConfig(({mode}) => {
  const projectRoot = fileURLToPath(new URL('../', import.meta.url))
  const {DATADNA_API_PORT = '8000'} = loadEnv(mode, projectRoot, 'DATADNA_API_PORT')
  const apiTarget = `http://127.0.0.1:${DATADNA_API_PORT}`

  return {
    plugins: [tailwind()],
    build: {
      rollupOptions: {output: {manualChunks(id) {
        if (!id.includes('node_modules')) return
        if (/recharts|victory-vendor|d3-|redux|immer|tiny-invariant/.test(id)) return 'charts'
        if (/react-dom|node_modules\/react\//.test(id)) return 'react'
      }}},
    },
    server: {
      host: '127.0.0.1',
      proxy: {
        '/api': {target: apiTarget, ws: true},
        '/docs': apiTarget,
        '/openapi.json': apiTarget,
      },
    },
  }
})
