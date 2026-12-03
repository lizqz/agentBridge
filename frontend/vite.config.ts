import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: {
    // 支持基线：Chrome/Edge 93+（现网 Edge 108 已验证）。
    // 这里写 chrome90 而不是 chrome93：esbuild 认为 Chrome 91+ 原生支持 class static block，
    // 实际要到 Chrome 94 才支持，而 Monaco 产物大量使用它；chrome90 只会把这一个特性降级，
    // 不会额外降级 optional chaining / 逻辑赋值等。运行时 API 缺口见 src/polyfills.ts。
    target: ['chrome90', 'edge108'],
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/brand-assets': 'http://127.0.0.1:8000',
    },
  },
})
