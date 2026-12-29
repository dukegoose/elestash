import { test } from "node:test";
import assert from "node:assert/strict";
import { fetchAll } from "./fetchAll.ts";

const src = (n: number, calls: number[][] = []) => async (limit: number, off: number) => {
  calls.push([limit, off]);
  assert.ok(limit <= 200);
  return Array.from({ length: Math.max(0, Math.min(limit, n - off)) }, (_, i) => off + i);
};

test("small list uses one request", async () => {
  const calls: number[][] = [];
  assert.equal((await fetchAll(src(100, calls), 50)).length, 50);
  assert.deepEqual(calls, [[50, 0]]);
});
test("450 items are fetched in pages of 200", async () => {
  const calls: number[][] = [];
  const r = await fetchAll(src(1000, calls), 450);
  assert.equal(r.length, 450);
  assert.deepEqual(calls, [[200, 0], [200, 200], [50, 400]]);
});
test("stops on a short page", async () => assert.equal((await fetchAll(src(230), 600)).length, 230));
test("a failing page rejects the whole refresh", async () => {
  let n = 0;
  await assert.rejects(fetchAll(async (l) => { if (n++) throw new Error("boom"); return Array(l).fill(0); }, 400));
});
test("abort between pages", async () => {
  const c = new AbortController();
  await assert.rejects(fetchAll(async (l) => { c.abort(); return Array(l).fill(0); }, 400, c.signal), { name: "AbortError" });
});
