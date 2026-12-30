import { test } from "node:test";
import assert from "node:assert/strict";
import { addDays, addMonth, dayIn, expiresSoon, expiryPresets, lastDay } from "./expiry.ts";

test("month presets clamp to the last day of the month", () => {
  assert.equal(addMonth("2030-01-31"), "2030-02-28");
  assert.equal(addMonth("2032-01-31"), "2032-02-29");
  assert.equal(addMonth("2030-03-31"), "2030-04-30");
  assert.equal(addMonth("2030-12-15"), "2031-01-15");
  assert.equal(addDays("2030-12-28", 7), "2031-01-04");
});

test("today is computed in the account timezone, not the browser's", () => {
  const t = new Date("2030-06-15T02:00:00Z"); // still the 14th in New York, already the 15th in Tokyo
  assert.equal(dayIn(t, "America/New_York"), "2030-06-14");
  assert.equal(dayIn(t, "Asia/Tokyo"), "2030-06-15");
  assert.deepEqual(expiryPresets("America/New_York", t).map((p) => p.day), ["2030-06-15", "2030-06-21", "2030-07-14"]);
});

test("a stored expiry shows the last available day", () => {
  assert.equal(lastDay("2030-06-16T04:00:00+00:00", "America/New_York"), "2030-06-15");
  assert.equal(lastDay("2030-03-11T04:00:00+00:00", "America/New_York"), "2030-03-10");
});

test("final 24 hours", () => {
  const now = Date.parse("2030-01-01T00:00:00Z");
  assert.ok(expiresSoon("2030-01-01T23:00:00+00:00", now));
  assert.ok(!expiresSoon("2030-01-02T01:00:00+00:00", now));
});

test("dayEnd is the start of the next day in the zone", async () => {
  const { dayEnd } = await import("./expiry.ts");
  assert.equal(dayEnd("2030-01-10", "UTC"), "2030-01-11T00:00:00.000Z");
  assert.equal(dayEnd("2030-01-10", "America/New_York"), "2030-01-11T05:00:00.000Z");
  assert.equal(dayEnd("2030-07-10", "Europe/Paris"), "2030-07-10T22:00:00.000Z");
});
