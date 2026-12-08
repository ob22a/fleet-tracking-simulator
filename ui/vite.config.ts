import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const target = process.env.SIM_URL ?? "http://127.0.0.1:8099";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": target,
      "/ws": { target: target.replace(/^http/, "ws"), ws: true },
    },
  },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 1500 },
  test: { environment: "node" },
});
