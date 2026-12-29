import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Dev: proxy keeps the browser Origin == Host, which backend CSRF check requires.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy: { "/api": "http://127.0.0.1:27246", "/health": "http://127.0.0.1:27246" } },
});
