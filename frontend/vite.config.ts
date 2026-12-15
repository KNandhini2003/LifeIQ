import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "API_");
  return {
    plugins: [react()],
    server: {
      proxy: {
        "/api": { target: env.API_TARGET, changeOrigin: true, timeout: 0 },
      },
      watch: { usePolling: true },
    },
  };
});
