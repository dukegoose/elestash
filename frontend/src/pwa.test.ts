import { test } from "node:test";
import assert from "node:assert/strict";
import { CHECK_EVERY, SHARE_MAX, capability, dueForCheck, isStandalone, readIntake } from "./pwa.ts";
import { themeColor } from "./themeColor.ts";

test("installed detection", () => {
  assert.ok(isStandalone({ matchMedia: () => ({ matches: true }) }));
  assert.ok(isStandalone({ navigator: { standalone: true } }));
  assert.ok(!isStandalone({ matchMedia: () => ({ matches: false }), navigator: {} }));
});
test("capability needs a secure context", () => {
  assert.ok(!capability({ isSecureContext: false, navigator: { serviceWorker: {} } }).canInstall);
  assert.ok(capability({ isSecureContext: true, navigator: { serviceWorker: {} } }).canInstall);
});
test("update checks are throttled to 15 minutes", () => {
  assert.ok(dueForCheck(0, 1000));
  assert.ok(!dueForCheck(1000, 1000 + CHECK_EVERY - 1));
  assert.ok(dueForCheck(1000, 1000 + CHECK_EVERY));
  assert.ok(dueForCheck(1000, 1001, true));
});
test("share params are joined, capped and stripped; other params stay", () => {
  const r = readIntake("?title=T&text=hello&url=https%3A%2F%2Fa.b&open=7");
  assert.equal(r.shared, "T\nhello\nhttps://a.b");
  assert.equal(r.rest, "?open=7");
  assert.ok(r.touched);
  assert.equal(readIntake("?text=" + "x".repeat(SHARE_MAX + 50)).shared.length, SHARE_MAX);
  assert.ok(!readIntake("?open=3").touched);
});
test("shortcut params", () => {
  const r = readIntake("?stash=note");
  assert.ok(r.stash && !r.find && r.rest === "" && r.shared === "");
  assert.ok(readIntake("?search=1").find);
  assert.ok(!readIntake("?stash=other").stash);
});
test("theme color follows palette, then dark, then light", () => {
  assert.equal(themeColor("", false), "#F3F1E8");
  assert.equal(themeColor("", true), "#262628");
  assert.equal(themeColor("navy", true), "#0B1426");
  assert.equal(themeColor("cream", false), "#F6F0E1");
});

import { updatePending, installKind, isGatewayResponse, pushKind } from "./pwa.ts";
const ios = { userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1" };
const mac = { userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X) Version/17 Safari/605.1.15" };
test("installKind", () => {
  const s = { installed: false, secure: true, installable: false };
  assert.equal(installKind({ ...s, installed: true }, {}), "installed");
  assert.equal(installKind({ ...s, secure: false }, ios), "http");
  assert.equal(installKind({ ...s, installable: true }, {}), "installable");
  assert.equal(installKind(s, ios), "ios");
  assert.equal(installKind(s, mac), "safari");
  assert.equal(installKind(s, { userAgent: "Firefox" }), "other");
});
test("pushKind", () => {
  const p = { secure: true, ios: false, standalone: false, supported: true, permission: "default", subscribed: false, wasOn: false };
  assert.equal(pushKind({ ...p, secure: false }), "http");
  assert.equal(pushKind({ ...p, ios: true }), "ios-tab");
  assert.equal(pushKind({ ...p, ios: true, standalone: true }), "ready");
  assert.equal(pushKind({ ...p, supported: false }), "unsupported");
  assert.equal(pushKind({ ...p, permission: "denied" }), "blocked");
  assert.equal(pushKind({ ...p, permission: "granted", wasOn: true }), "again");
  assert.equal(pushKind({ ...p, permission: "granted", wasOn: true, subscribed: true }), "ready");
});
test("isGatewayResponse", () => {
  assert.ok(isGatewayResponse({ type: "opaqueredirect", ok: false, status: 0, contentType: "" }));
  assert.ok(isGatewayResponse({ ok: true, status: 200, contentType: "text/html" }));
  assert.ok(isGatewayResponse({ ok: false, status: 403, contentType: "text/html" }));
  assert.ok(!isGatewayResponse({ ok: true, status: 200, contentType: "application/json" }));
  assert.ok(!isGatewayResponse({ ok: false, status: 401, contentType: "application/json" }));
  assert.ok(!isGatewayResponse({ ok: false, status: 500, contentType: "text/html" }));
});

test("update banner state", () => {
  assert.equal(updatePending(true, true, false), true);
  assert.equal(updatePending(true, false, false), false); // first install
  assert.equal(updatePending(false, true, false), false);
  assert.equal(updatePending(false, true, true), true); // activated by another tab
});

import { realUpdate, suppressedAfterReload } from "./pwa.ts";
test("a waiting worker with the active worker's build is not a new version", () => {
  assert.equal(realUpdate("abc123", "abc123"), false);
  assert.equal(realUpdate("new456", "abc123"), true);
  assert.equal(realUpdate(null, "abc123"), true); // waiting worker does not answer
  assert.equal(realUpdate("abc123", null), true); // active worker is older and does not answer
  assert.equal(realUpdate("__BUILD__", "__BUILD__"), true); // unstamped dev worker
});
test("after Reload, the same waiting build is not announced again", () => {
  assert.equal(suppressedAfterReload(null, "abc", true), false);
  assert.equal(suppressedAfterReload("abc", "abc", true), true);
  assert.equal(suppressedAfterReload("abc", "def", true), false);
  assert.equal(suppressedAfterReload("1", null, true), true);
  assert.equal(suppressedAfterReload("abc", "abc", false), false);
});
