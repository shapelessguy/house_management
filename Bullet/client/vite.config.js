import basicSsl from '@vitejs/plugin-basic-ssl';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// "lan" mode (npm run dev:lan) is reachable from other PCs, so it is HTTPS only.
export default defineConfig(({ command, mode }) => ({
  // Built for https://<CyanHouse>/bullet/; in development it is at the root.
  base: command === 'build' ? '/bullet/' : '/',
  plugins: [react(), mode === 'lan' && basicSsl({ name: 'Bullet' })],
  server: {
    host: mode === 'lan' ? '0.0.0.0' : 'localhost',
    port: 5173,
    strictPort: true,
    // Never serve anything outside the frontend: the repo root holds .env.
    fs: { strict: true, allow: ['.', '../node_modules'] },
    // xfwd tells the server whether the browser used HTTPS.
    proxy: { '/api': { target: 'http://127.0.0.1:3001', xfwd: true } },
  },
}));
