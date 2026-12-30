import { describe, expect, it } from "vitest";
import { buildManifest } from "../../scripts/build-manifest.ts";

const FORBIDDEN = ["tabs", "cookies", "history", "webRequest", "downloads", "clipboardRead", "notifications", "unlimitedStorage"];

describe.each(["chromium", "firefox"] as const)("%s manifest", (target) => {
  const m: any = buildManifest(target, undefined);
  it("has exactly the approved permissions", () => {
    expect(m.permissions).toEqual(["activeTab", "scripting", "contextMenus", "storage", "alarms"]);
    for (const f of FORBIDDEN) expect(m.permissions).not.toContain(f);
    expect(m.optional_host_permissions).toEqual(["https://*/*", "http://*/*"]);
  });
  it("grants no host access, no private windows, no web-accessible resources", () => {
    expect(m.host_permissions).toBeUndefined();
    expect(m.incognito).toBe("not_allowed");
    expect(m.web_accessible_resources).toBeUndefined();
    expect(m.externally_connectable).toBeUndefined();
  });
  it("declares identity and commands", () => {
    expect(m).toMatchObject({ manifest_version: 3, name: "Save to Elestash", version: "0.10.1", version_name: "0.10.1" });
    expect(m.commands._execute_action.suggested_key.default).toBe("Alt+Shift+E");
    expect(m.commands["stash-immediately"].suggested_key).toBeUndefined();
  });
  it("stamps -dev only when ELESTASH_EXT_DEV=1", () => {
    process.env.ELESTASH_EXT_DEV = "1";
    try { expect((buildManifest(target, undefined) as any).version_name).toBe("0.10.1-dev"); } finally { delete process.env.ELESTASH_EXT_DEV; }
  });
  it("E2E origin is only added when explicitly set", () => {
    expect((buildManifest(target, "http://127.0.0.1:27246") as any).host_permissions).toEqual(["http://127.0.0.1:27246/*"]);
  });
});

it("chromium uses a service worker", () => {
  const m: any = buildManifest("chromium", undefined);
  expect(m.background.service_worker).toBe("background.js");
  expect(m.minimum_chrome_version).toBe("120");
  expect(m.browser_specific_settings).toBeUndefined();
});

it("firefox uses an event page and gecko settings", () => {
  const m: any = buildManifest("firefox", undefined);
  expect(m.background.scripts).toEqual(["background.js"]);
  expect(m.background.service_worker).toBeUndefined();
  expect(m.browser_specific_settings.gecko).toEqual({
    id: "save-to-elestash@elestash.org",
    strict_min_version: "140.0",
    data_collection_permissions: { required: ["authenticationInfo", "browsingActivity", "websiteContent"] },
  });
});
