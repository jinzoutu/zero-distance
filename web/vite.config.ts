import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 开发时：npm run dev 起在 5173 端口，/api 转发给 Python 后端（默认 8080）。
// 构建时：产物直接输出到 ../monitor/static，Python 后端原样托管，部署方式不变。
const backend = process.env.MONITOR_BACKEND ?? 'http://localhost:8080';

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': { target: backend, changeOrigin: true },
    },
  },
  build: {
    outDir: '../monitor/static',
    emptyOutDir: true,
  },
});
