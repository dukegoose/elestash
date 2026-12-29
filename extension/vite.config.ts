import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Plain multi-entry build into dist/build; scripts/build-manifest.ts assembles the per-browser folders.
export default defineConfig({
  base: "./",
  plugins: [react(), tailwindcss()],
  publicDir: "public",
  build: {
    outDir: "dist/build",
    emptyOutDir: true,
    target: "es2022",
    modulePreload: false,
    rollupOptions: {
      input: { popup: "popup.html", options: "options.html", background: "src/background.ts" },
      output: { entryFileNames: "[name].js", chunkFileNames: "chunks/[name]-[hash].js", assetFileNames: "assets/[name]-[hash][extname]" },
    },
  },
  test: { include: ["tests/unit/**/*.test.ts"], environment: "jsdom" },
});
