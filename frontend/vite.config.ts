import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import pkg from "./package.json" with { type: "json" };

// Dev: proxy keeps the browser Origin == Host, which backend CSRF check requires.
export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify(pkg.version) },
  plugins: [react(), tailwindcss()],
  server: { proxy: { "/api": "http://127.0.0.1:27246", "/health": "http://127.0.0.1:27246" } },
});
