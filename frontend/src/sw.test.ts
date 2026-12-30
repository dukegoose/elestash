import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const SRC = readFileSync(new URL("../public/sw.js", import.meta.url), "utf8");
const HTML = '<html><meta name="elestash-app" content="1"><script src="/assets/a.js"></script></html>';
const resp = (body: string, ct: string, o: { status?: number; redirected?: boolean } = {}) => {
  const r = new Response(body, { status: o.status ?? 200, headers: { "content-type": ct } });
  Object.defineProperty(r, "type", { value: "basic" });
  if (o.redirected) Object.defineProperty(r, "redirected", { value: true });
  return r;
};
const GOOD: Record<string, () => Response> = {
  "/": () => resp(HTML, "text/html"), "/assets/a.js": () => resp("1", "text/javascript"),
  "/manifest.webmanifest": () => resp("{}", "application/manifest+json"), "/icon-192.png": () => resp("p", "image/png"),
};
function boot(build: string, net: Record<string, () => Response | Error>, store = new Map<string, Map<string, Response>>()) {
  const L: Record<string, (e: any) => void> = {};
  const caches = {
    store,
    keys: async () => [...store.keys()],
    open: async (n: string) => { if (!store.has(n)) store.set(n, new Map()); const m = store.get(n)!; return { put: async (k: string, r: Response) => { m.set(k, r); }, match: async (k: string) => m.get(k)?.clone() }; },
    delete: async (n: string) => store.delete(n),
  };
  const fetch = async (u: any) => { const p = typeof u === "string" ? u : new URL(u.url).pathname; const r = net[p]?.() ?? resp("", "text/plain", { status: 404 }); if (r instanceof Error) throw r; return r; };
  const code = SRC.replace('"__BUILD__"', JSON.stringify(build)).replace("null /*__SHELL__*/", '["/","/assets/a.js","/manifest.webmanifest","/icon-192.png"]');
  const state = { skipped: false };
  vm.runInNewContext(code, { self: { addEventListener: (t: string, f: any) => (L[t] = f), skipWaiting: () => { state.skipped = true; }, registration: {} }, caches, fetch, Response, URL, location: { origin: "http://x" }, Promise, Date, Number, Set, Error });
  const install = () => { let p: Promise<unknown> = Promise.resolve(); L.install({ waitUntil: (x: Promise<unknown>) => { p = x; } }); return p; };
  const activate = () => { let p: Promise<unknown> = Promise.resolve(); L.activate({ waitUntil: (x: Promise<unknown>) => { p = x; } }); return p; };
  const get = async (path: string, mode = "cors") => { let p: any; L.fetch({ request: { method: "GET", url: "http://x" + path, mode }, respondWith: (x: any) => { p = x; } }); return p && (await p); };
  return { L, caches, install, activate, get, state };
}
const net = (o: Record<string, () => Response | Error> = {}) => ({ ...GOOD, ...o });

test("install precaches the verified shell; first install does not skipWaiting", async () => {
  const w = boot("b1", net());
  await w.install();
  assert.deepEqual([...w.caches.store.get("elestash-shell-b1")!.keys()].sort(), ["/", "/__built", "/assets/a.js", "/icon-192.png", "/manifest.webmanifest"]);
  assert.ok(!w.state.skipped);
});
for (const [name, bad] of Object.entries({
  "non-OK asset": { "/assets/a.js": () => resp("", "text/javascript", { status: 500 }) },
  "HTML in place of a script": { "/assets/a.js": () => resp("<html>login</html>", "text/html") },
  "redirected icon": { "/icon-192.png": () => resp("p", "image/png", { redirected: true }) },
  "gateway login as entry page": { "/": () => resp("<html>Cloudflare Access</html>", "text/html") },
  "network failure": { "/manifest.webmanifest": () => new Error("offline") },
})) {
  test("install fails on " + name + " and keeps the previous cache", async () => {
    const store = new Map<string, Map<string, Response>>();
    await boot("old", net(), store).install();
    await assert.rejects(boot("new", net(bad as any), store).install());
    assert.ok(store.has("elestash-shell-old") && !store.has("elestash-shell-new"));
  });
}
test("activate keeps current + previous build, deletes older and spares foreign caches", async () => {
  const store = new Map<string, Map<string, Response>>();
  for (const b of ["b1", "b2"]) { await boot(b, net(), store).install(); await new Promise((r) => setTimeout(r, 5)); }
  store.set("other-app", new Map());
  const w = boot("b3", net(), store); await w.install(); await w.activate();
  assert.deepEqual([...store.keys()].sort(), ["elestash-shell-b2", "elestash-shell-b3", "other-app"]);
});
test("HTML for an /assets file is rejected, not cached or served", async () => {
  const w = boot("b1", net({ "/assets/new.js": () => resp(HTML, "text/html") }));
  const r = await w.get("/assets/new.js");
  assert.equal(r.status, 404);
  assert.ok(!w.caches.store.get("elestash-shell-b1")?.has("/assets/new.js"));
});
test("navigation: redirects and login pages pass through uncached; 502/503/504 and failures use the shell", async () => {
  const w = boot("b1", net()); await w.install();
  const login = resp("<html>Access</html>", "text/html", { redirected: true });
  const w2 = boot("b1", net({ "/": () => login }), w.caches.store);
  assert.equal(await w2.get("/", "navigate"), login);
  for (const status of [502, 503, 504]) {
    const w3 = boot("b1", net({ "/": () => resp("bad gateway", "text/html", { status }) }), w.caches.store);
    assert.match(await (await w3.get("/", "navigate")).text(), /elestash-app/);
  }
  const w4 = boot("b1", net({ "/x/y": () => new Error("offline") }), w.caches.store);
  assert.match(await (await w4.get("/x/y", "navigate")).text(), /elestash-app/);
  assert.equal(await w4.get("/api/v1/items", "cors"), undefined); // never touched
});
test("sign-out clears every shell cache, rebuilds when online, stays empty offline", async () => {
  const store = new Map<string, Map<string, Response>>();
  await boot("old", net(), store).install();
  const w = boot("b2", net(), store); await w.install();
  store.set("other-app", new Map());
  const done = async (w: ReturnType<typeof boot>) => { let p: any; w.L.message({ data: { type: "CLEAR_SHELL" }, ports: [{ postMessage() {} }], waitUntil: (x: any) => { p = x; } }); await p; };
  await done(w);
  assert.deepEqual([...store.keys()].sort(), ["elestash-shell-b2", "other-app"]);
  const off = boot("b2", { "/": () => new Error("offline") }, store);
  await done(off);
  assert.deepEqual([...store.keys()], ["other-app"]);
});
test("SKIP_WAITING only on the page's message", () => {
  const w = boot("b1", net());
  w.L.message({ data: { type: "SKIP_WAITING" }, waitUntil() {} });
  assert.ok(w.state.skipped);
});
