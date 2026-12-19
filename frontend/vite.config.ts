import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const hub = { target: "http://127.0.0.1:4242", changeOrigin: false };

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      // Keep the browser's Host header so links in the guides point back through Vite.
      "/api": hub,
      "/guides": hub,
      "/llms.txt": hub,
      "/docs": hub,
      "/openapi.json": hub,
    },
  },
});
