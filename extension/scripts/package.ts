import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { zipSync } from "fflate";
import pkg from "../package.json" with { type: "json" };

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");

function files(dir: string, base = dir, out: Record<string, Uint8Array> = {}) {
  for (const n of readdirSync(dir).sort()) {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) files(p, base, out);
    else out[p.slice(base.length + 1).split("\\").join("/")] = readFileSync(p);
  }
  return out;
}

for (const t of ["chromium", "firefox"]) {
  const dir = resolve(root, "dist", t);
  const out = resolve(root, "dist", `save-to-elestash-${t}-${pkg.version}.zip`);
  // Fixed mtime keeps the archive reproducible.
  writeFileSync(out, zipSync(files(dir), { mtime: new Date("2026-01-01T00:00:00Z") }));
  console.log(`Wrote ${out}`);
}
