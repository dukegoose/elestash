import { test } from "node:test";
import assert from "node:assert/strict";
import { CHANGELOG_URL, openChangelog, pending, pollUpdate, updateLabel, updateLines, type UpdateInfo } from "./updateNotice.ts";

const info = (o: Partial<UpdateInfo> = {}): UpdateInfo => ({ available: true, latest: "0.3.2", current: "0.3.1", ...o });

test("notice shows only for an available newer version", () => {
  assert.ok(pending(info()));
  assert.ok(!pending(info({ available: false })));
  assert.ok(!pending(info({ latest: null })));
  assert.ok(!pending(null));
});
test("label and tooltip lines", () => {
  assert.equal(updateLabel({ latest: "0.3.2", current: "0.3.1" }), "Update available: v0.3.2 (you have v0.3.1)");
  assert.deepEqual([...updateLines({ latest: "0.3.2", current: "0.3.1" })], ["Update available: v0.3.2", "(you have v0.3.1)"]);
});
test("click opens the changelog in a new tab without opener", () => {
  const calls: unknown[][] = [];
  (globalThis as any).window = { open: (...a: unknown[]) => calls.push(a) };
  openChangelog();
  delete (globalThis as any).window;
  assert.deepEqual(calls, [[CHANGELOG_URL, "_blank", "noopener,noreferrer"]]);
});
test("poll reads now, after startup, hourly; ignores errors; cleanup stops everything", async () => {
  let n = 0, fail = true;
  const got: (UpdateInfo | null)[] = [];
  const stop = pollUpdate(async () => { n++; if (fail) throw new Error("x"); return info(); }, (u) => got.push(u), [0, 20], 40);
  await new Promise((r) => setTimeout(r, 5));
  assert.equal(n, 1); assert.deepEqual(got, []); // error swallowed
  fail = false;
  await new Promise((r) => setTimeout(r, 70));
  assert.ok(n >= 3 && got.length >= 2);
  stop();
  const seen = n;
  await new Promise((r) => setTimeout(r, 90));
  assert.equal(n, seen);
});
test("results arriving after cleanup are dropped", async () => {
  const got: unknown[] = [];
  const stop = pollUpdate(() => new Promise<UpdateInfo>((r) => setTimeout(() => r(info()), 20)), (u) => got.push(u), [0], 1e9);
  await new Promise((r) => setTimeout(r, 5));
  stop();
  await new Promise((r) => setTimeout(r, 40));
  assert.deepEqual(got, []);
});
