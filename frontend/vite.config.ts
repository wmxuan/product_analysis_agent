import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// dev 联调：/api → 后端 uvicorn（默认 8000）；前端全部用相对路径。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
