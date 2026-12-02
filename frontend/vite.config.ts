import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false },
  server: {
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", ws: true },
      "/mcp": "http://127.0.0.1:8000",
      "/manifest.webmanifest": "http://127.0.0.1:8000",
    },
  },
});
