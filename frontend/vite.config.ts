/// <reference types="vitest" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { viteStaticCopy } from 'vite-plugin-static-copy';

// Cesium ships prebuilt workers/assets; copy them next to the bundle and point
// CESIUM_BASE_URL at them. No ion token is used anywhere.
const cesiumSource = 'node_modules/cesium/Build/Cesium';
const cesiumBaseUrl = 'cesium';

export default defineConfig(({ mode }) => ({
  base: '/',
  define: {
    CESIUM_BASE_URL: JSON.stringify(`/${cesiumBaseUrl}/`),
    __USE_MOCKS__: JSON.stringify(mode === 'mock'),
  },
  plugins: [
    react(),
    viteStaticCopy({
      targets: ['Workers', 'ThirdParty', 'Assets', 'Widgets'].map((dir) => ({
        src: `${cesiumSource}/${dir}`,
        dest: cesiumBaseUrl,
      })),
    }),
  ],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      // Cold /behaviour can take ~2 min on the backend: no proxy timeout below 10 min.
      // SENSORSENSE_API overrides the gateway (e.g. http://localhost:8010).
      '/api': {
        target: process.env.SENSORSENSE_API ?? 'http://localhost:8000',
        changeOrigin: true,
        timeout: 600_000,
        proxyTimeout: 600_000,
      },
      // The gateway's API reference, linked from the landing page.
      '^/(docs|openapi\\.json)$': {
        target: process.env.SENSORSENSE_API ?? 'http://localhost:8000',
        changeOrigin: true,
      },
      // Library models placed on an asset are served by the gateway (relative URLs).
      '/static': {
        target: process.env.SENSORSENSE_API ?? 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 6000,
    rollupOptions: {
      output: {
        manualChunks: { cesium: ['cesium'] },
      },
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['src/test/setup.ts'],
    css: false,
    include: ['src/**/*.test.{ts,tsx}'],
    // The machine is shared with backend/ML jobs; slow-but-correct UI flows need headroom.
    testTimeout: 15000,
  },
}));
