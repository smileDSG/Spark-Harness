import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 说明：
// 1. host 用 0.0.0.0（本机 vite 默认只绑 IPv6 [::1]，浏览器访问 127.0.0.1 会连不上）
// 2. /api 前缀统一转发到后端 8000 端口，前端就不用关心跨域
export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
