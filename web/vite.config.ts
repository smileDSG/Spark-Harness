import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// /api 默认指向本地 API；不同端口运行时可用 SPARK_API_TARGET 覆盖。
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "SPARK_");
  return {
    plugins: [react()],
    server: {
      host: "0.0.0.0",
      port: 5173,
      proxy: {
        "/api": {
          target: env.SPARK_API_TARGET || "http://127.0.0.1:8000",
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ""),
        },
        "/preview": {
          target: env.SPARK_API_TARGET || "http://127.0.0.1:8000",
          changeOrigin: true,
        },
      },
    },
  };
});
