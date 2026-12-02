import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// `npm run dev:mock` runs Vite in "mock" mode, which sets VITE_USE_MSW=true:
// the app then starts the MSW browser worker and needs no backend.
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss()],
  define:
    mode === 'mock' ? { 'import.meta.env.VITE_USE_MSW': JSON.stringify('true') } : undefined,
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
}));
