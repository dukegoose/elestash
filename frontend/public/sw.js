// Web Push plus the public app shell (entry page, /assets bundles, manifest, icons) so Elestash can reopen offline.
// Never caches /api, media, or any library data: only the exact paths below are ever answered from a cache.
const PREFIX = "elestash-shell-", CACHE = PREFIX + "v1"; // shortcut: bump v1 by hand if the worker's own caching rules change; builds need no bump
const STATIC = /^\/(manifest\.webmanifest|favicon[\w.-]*|icon-[\w.-]+\.png|apple-touch-icon\.png|logo-[\w-]+\.svg|mark-[\w-]+\.svg|theme\.js)$/;

self.addEventListener("install", (e) => {
  // No skipWaiting: a new worker waits until old tabs close, so open tabs never mix old pages with new rules.
  e.waitUntil((async () => {
    const c = await caches.open(CACHE), r = await fetch("/", { cache: "reload" });
    if (!r.ok || !(r.headers.get("content-type") || "").includes("text/html")) return;
    const html = await r.clone().text();
    await c.put("/", r);
    const urls = [...new Set(html.match(/\/assets\/[^"'\s)]+/g) || [])];
    await Promise.all(urls.map((u) => c.add(u).catch(() => {})));
  })().catch(() => {}));
});

// Keep the current and the previous generation; older ones go. No clients.claim(): pages keep the worker they loaded with.
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then(async (ks) => {
    const mine = ks.filter((k) => k.startsWith(PREFIX)).sort(), keep = new Set([CACHE, ...mine.filter((k) => k !== CACHE).slice(-1)]);
    await Promise.all(mine.filter((k) => !keep.has(k)).map((k) => caches.delete(k)));
  }));
});

const ok = (r) => r.ok && r.type === "basic";
self.addEventListener("fetch", (e) => {
  const req = e.request, u = new URL(req.url);
  if (req.method !== "GET" || u.origin !== location.origin) return;
  const p = u.pathname;
  if (req.mode === "navigate" && (p === "/" || p === "/index.html")) {
    e.respondWith(fetch(req).then(async (r) => {
      if (ok(r) && (r.headers.get("content-type") || "").includes("text/html")) (await caches.open(CACHE)).put("/", r.clone());
      return r;
    }).catch(async () => (await caches.match("/")) || Response.error()));
  } else if (p.startsWith("/assets/")) { // hashed file names: any generation's copy is right
    e.respondWith(caches.match(req).then(async (hit) => {
      if (hit) return hit;
      const r = await fetch(req);
      if (ok(r)) (await caches.open(CACHE)).put(req, r.clone());
      return r;
    }));
  } else if (STATIC.test(p)) {
    e.respondWith(fetch(req).then(async (r) => { if (ok(r)) (await caches.open(CACHE)).put(req, r.clone()); return r; })
      .catch(async () => (await caches.match(req)) || Response.error()));
  }
});

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) {}
  e.waitUntil(self.registration.showNotification(String(d.title || "Elestash"), { body: String(d.body || "You have a reminder"), icon: "/icon-192.png", tag: "elestash-reminder" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window" }).then((cs) => (cs[0] ? cs[0].focus() : self.clients.openWindow("/"))));
});
