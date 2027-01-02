import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the API is the nginx gateway of `docker compose up` (port 80).
// In production the page and the API share one address, so no proxy is needed.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:80" },
  },
  test: { environment: "node" },
});
