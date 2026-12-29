import { defineConfig } from "@playwright/test";

// One worker, one file: the tests share a server, a browser profile and the extension's state, in order.
export default defineConfig({
  testDir: "tests/e2e",
  testMatch: "*.spec.ts",
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 10_000 },
  reporter: [["list"], ["html", { open: "never" }]],
});
