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
