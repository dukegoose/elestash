// Web Push plus the verified public app shell (entry page, /assets bundles, manifest, icons) so Elestash can reopen offline.
// Never caches /api, media, or any library data. vite.config.ts fills BUILD and SHELL for production builds; in dev the shell is read from "/".
const PREFIX = "elestash-shell-", BUILD = "__BUILD__", SHELL = null /*__SHELL__*/, CACHE = PREFIX + BUILD, STAMP = "/__built";
const STATIC = /^\/(manifest\.webmanifest|favicon[\w.-]*|icon-[\w.-]+\.png|apple-touch-icon\.png|logo-[\w-]+\.svg|mark-[\w-]+\.svg|theme\.js)$/;
const TYPES = { js: /javascript/, css: /text\/css/, png: /image\/png/, svg: /image\/svg/, ico: /image\/(x-icon|vnd\.microsoft\.icon)/, webmanifest: /json/, jpg: /image\/jpeg/, woff2: /font\/woff2|application\/font-woff2/, map: /json/ };
const MARK = /<meta\s+name="elestash-app"/;

// A response is cacheable only if it is a plain same-origin success with the type its path promises (never a proxy login page).
const typeOk = (path, r) => {
  const ct = r.headers.get("content-type") || "";
  if (path === "/") return /text\/html/.test(ct);
  const re = TYPES[(path.split(".").pop() || "").toLowerCase()];
  return !/text\/html/.test(ct) && (!re || re.test(ct));
};
const clean = (r) => r.ok && r.type === "basic" && !r.redirected;

async function fetchChecked(path) {
  const r = await fetch(path, { cache: "reload", redirect: "manual" });
  if (!clean(r) || !typeOk(path, r)) throw new Error("bad response for " + path);
  if (path === "/" && !MARK.test(await r.clone().text())) throw new Error("not the Elestash entry page");
  return r;
}

// Downloads the whole shell into this build's cache. Any failure deletes the half-built cache and throws.
async function precache() {
  try {
    const home = await fetchChecked("/"), html = await home.clone().text();
    const urls = SHELL || [...new Set([...(html.match(/\/assets\/[^"'\s)]+/g) || []), "/manifest.webmanifest", "/theme.js", "/icon-192.png"])];
    const c = await caches.open(CACHE);
    await c.put("/", home);
    await Promise.all(urls.filter((u) => u !== "/").map(async (u) => c.put(u, await fetchChecked(u))));
    await c.put(STAMP, new Response(String(Date.now())));
  } catch (e) { await caches.delete(CACHE); throw e; }
}

// No skipWaiting on its own: the page asks for it (SKIP_WAITING) after the user chose Reload.
self.addEventListener("install", (e) => e.waitUntil(precache()));

// Keep the current and the newest other build; delete older elestash-shell-* caches (other cache names are not ours).
self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    const mine = [];
    for (const k of (await caches.keys()).filter((k) => k.startsWith(PREFIX) && k !== CACHE)) {
      const s = await (await caches.open(k)).match(STAMP);
      mine.push([k, s ? Number(await s.text()) || 0 : 0]);
    }
    mine.sort((a, b) => b[1] - a[1]);
    await Promise.all(mine.slice(1).map(([k]) => caches.delete(k)));
  })());
});

self.addEventListener("message", (e) => {
  const t = e.data && e.data.type, reply = () => e.ports && e.ports[0] && e.ports[0].postMessage("done");
  if (t === "SKIP_WAITING") self.skipWaiting();
  else if (t === "GET_BUILD") { // the page compares build ids: a waiting worker with the active worker's build is not a new version
    const port = e.ports && e.ports[0];
    if (port) port.postMessage({ build: BUILD });
  }
  else if (t === "CLEAR_SHELL") { // sign-out: drop every cached app file, then rebuild only the public shell if the server answers
    e.waitUntil((async () => {
      await Promise.all((await caches.keys()).filter((k) => k.startsWith(PREFIX)).map((k) => caches.delete(k)));
      try { await precache(); } catch (_) { /* offline: stays empty until the next online visit */ }
      reply();
    })());
  }
});

async function fromShell(path) {
  const own = await caches.open(CACHE), hit = await own.match(path);
  if (hit) return hit;
  for (const k of await caches.keys()) if (k.startsWith(PREFIX)) { const r = await (await caches.open(k)).match(path); if (r) return r; }
}

self.addEventListener("fetch", (e) => {
  const req = e.request, u = new URL(req.url), p = u.pathname;
  if (req.method !== "GET" || u.origin !== location.origin || p.startsWith("/api/") || p === "/health") return;
  if (req.mode === "navigate") {
    e.respondWith((async () => {
      try {
        const r = await fetch(req);
        if (![502, 503, 504].includes(r.status)) {
          // After a sign-out cleared the shell (possibly offline), the next online visit to the real Elestash page rebuilds the public shell.
          if (clean(r) && typeOk("/", r) && !(await fromShell("/")) && MARK.test(await r.clone().text())) e.waitUntil(precache().catch(() => {})); // not awaited: the page responds now
          return r; // redirects, login pages and other HTML pass through untouched and uncached
        }
        return (await fromShell("/")) || r;
      } catch (_) { return (await fromShell("/")) || Response.error(); }
    })());
  } else if (p.startsWith("/assets/")) { // hashed file names: any generation's copy is right
    e.respondWith((async () => {
      const hit = await fromShell(p);
      if (hit) return hit;
      const r = await fetch(req);
      if (clean(r) && typeOk(p, r)) { const c = r.clone(); e.waitUntil(caches.open(CACHE).then((k) => k.put(p, c)).catch(() => {})); return r; }
      return r.ok && !typeOk(p, r) ? new Response("Not found", { status: 404 }) : r; // HTML is never an asset
    })());
  } else if (STATIC.test(p)) {
    e.respondWith((async () => {
      try { const r = await fetch(req); if (clean(r) && typeOk(p, r)) return r; } catch (_) { /* fall through to the cached copy */ }
      return (await fromShell(p)) || Response.error();
    })());
  }
});

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) {}
  e.waitUntil(self.registration.showNotification(String(d.title || "Elestash"), { body: String(d.body || "You have a reminder"), icon: "/icon-192.png", tag: "elestash-reminder" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((cs) => (cs[0] ? cs[0].focus().then((c) => c.postMessage({ type: "OPEN_REMINDERS" })) : self.clients.openWindow("/?view=reminders"))));
});
