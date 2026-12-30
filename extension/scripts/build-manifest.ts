// Assembles dist/chromium and dist/firefox from dist/build. Run after `vite build`.
import { cpSync, mkdirSync, rmSync, writeFileSync, copyFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import pkg from "../package.json" with { type: "json" };

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const dist = resolve(root, "dist");

export function buildManifest(target: "chromium" | "firefox", e2eOrigin = process.env.ELESTASH_E2E_ORIGIN) {
  const common: Record<string, unknown> = {
    manifest_version: 3,
    name: "Save to Elestash",
    description: "Stash pages, selections, links and images to your own Elestash server.",
    version: pkg.version,
    version_name: process.env.ELESTASH_EXT_DEV === "1" ? `${pkg.version}-dev` : pkg.version,
    icons: { 16: "icons/icon-16.png", 32: "icons/icon-32.png", 48: "icons/icon-48.png", 128: "icons/icon-128.png" },
    action: {
      default_title: "Save to Elestash",
      default_popup: "popup.html",
      default_icon: { 16: "icons/icon-16.png", 32: "icons/icon-32.png" },
    },
    options_ui: { page: "options.html", open_in_tab: true },
    permissions: ["activeTab", "scripting", "contextMenus", "storage", "alarms"],
    optional_host_permissions: ["https://*/*", "http://*/*"],
    incognito: "not_allowed",
    commands: {
      _execute_action: { suggested_key: { default: "Alt+Shift+E" }, description: "Open Save to Elestash" },
      "stash-immediately": { description: "Stash the current page or selection immediately" },
    },
    content_security_policy: {
      extension_pages:
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self' http: https:; object-src 'none'; base-uri 'none'; form-action 'none'",
    },
  };
  // E2E only: pre-grant test origins (comma separated: the test server, then the fixture pages) so Playwright needs no native permission dialog. Never set in production builds.
  if (e2eOrigin) common.host_permissions = e2eOrigin.split(",").map((o) => `${new URL(o.trim()).origin}/*`);

  if (target === "chromium") {
    return { ...common, minimum_chrome_version: "120", background: { service_worker: "background.js", type: "module" } };
  }
  return {
    ...common,
    background: { scripts: ["background.js"], type: "module" },
    browser_specific_settings: {
      gecko: {
        id: "save-to-elestash@elestash.org",
        strict_min_version: "140.0",
        data_collection_permissions: { required: ["authenticationInfo", "browsingActivity", "websiteContent"] },
      },
    },
  };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  for (const target of ["chromium", "firefox"] as const) {
    const out = resolve(dist, target);
    rmSync(out, { recursive: true, force: true });
    mkdirSync(out, { recursive: true });
    cpSync(resolve(dist, "build"), out, { recursive: true });
    writeFileSync(resolve(out, "manifest.json"), JSON.stringify(buildManifest(target), null, 2) + "\n");
    copyFileSync(resolve(root, "../LICENSE"), resolve(out, "LICENSE"));
  }
  console.log(`Built dist/chromium and dist/firefox${process.env.ELESTASH_E2E_ORIGIN ? " (E2E host permission included)" : ""}`);
}
