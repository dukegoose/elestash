import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync, statSync } from "node:fs";
import { join } from "node:path";
import pkg from "./package.json" with { type: "json" };

// Production only: stamps dist/sw.js with a per-build id and the files the offline shell must contain.
const swBuild = (): Plugin => {
  let out = "dist";
  const walk = (d: string, base = ""): string[] => readdirSync(d).flatMap((n) => (statSync(join(d, n)).isDirectory() ? walk(join(d, n), base + n + "/") : [base + n]));
  return {
    name: "elestash-sw-build", apply: "build",
    configResolved: (c) => { out = join(c.root, c.build.outDir); },
    closeBundle() {
      const files = walk(out).filter((f) => f !== "sw.js" && f !== "index.html").sort();
      const h = createHash("sha256");
      for (const f of ["index.html", ...files]) h.update(f).update(readFileSync(join(out, f)));
      const shell = ["/", ...files.filter((f) => f.startsWith("assets/") || /^(manifest\.webmanifest|theme\.js|favicon[\w.-]*|icon-[\w.-]+\.png|apple-touch-icon\.png|logo-[\w-]+\.svg|mark-[\w-]+\.svg)$/.test(f)).map((f) => "/" + f)];
      const p = join(out, "sw.js");
      writeFileSync(p, readFileSync(p, "utf8").replace('"__BUILD__"', JSON.stringify(h.digest("hex").slice(0, 12))).replace("null /*__SHELL__*/", JSON.stringify(shell)));
    },
  };
};

// Dev: proxy keeps the browser Origin == Host, which backend CSRF check requires.
export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify(pkg.version) },
  plugins: [react(), tailwindcss(), swBuild()],
  server: { proxy: { "/api": "http://127.0.0.1:27246", "/health": "http://127.0.0.1:27246" } },
});
