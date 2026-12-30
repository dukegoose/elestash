// PWA logic with no UI: registration, update checks, install prompt, share/shortcut intake, sign-out cleanup.
// Phase 2 UI reads it through subscribe/getSnapshot (useSyncExternalStore) and calls activateUpdate/promptInstall/checkForUpdate.
export const CHECK_EVERY = 15 * 60e3, SHARE_MAX = 20000, PREFIX = "elestash-shell-";

// ---- pure helpers (unit tested) ----
export const dueForCheck = (last: number, now: number, force = false) => force || !last || now - last >= CHECK_EVERY;
export const isStandalone = (w: { matchMedia?: (q: string) => { matches: boolean }; navigator?: object }) =>
  !!w.matchMedia?.("(display-mode: standalone)").matches || (w.navigator as { standalone?: boolean } | undefined)?.standalone === true;
export const capability = (w: { isSecureContext?: boolean; navigator?: object }) => {
  const secure = !!w.isSecureContext;
  return { secure, canInstall: secure && !!w.navigator && "serviceWorker" in w.navigator, canPush: secure && !!w.navigator && "serviceWorker" in w.navigator };
};

/** Pulls title/text/url (share target) and stash/search (shortcuts) out of a query string; `rest` keeps every other param (e.g. open). */
export function readIntake(search: string) {
  const p = new URLSearchParams(search), g = (k: string) => p.get(k) || "";
  const shared = [g("title"), g("text"), g("url")].filter(Boolean).join("\n").slice(0, SHARE_MAX);
  const stash = p.get("stash") === "note", find = p.get("search") === "1";
  const touched = ["title", "text", "url", "stash", "search"].filter((k) => p.has(k));
  touched.forEach((k) => p.delete(k));
  const q = p.toString();
  return { shared, stash, find, touched: touched.length > 0, rest: q ? "?" + q : "" };
}

export type Env = { userAgent?: string; platform?: string; maxTouchPoints?: number };
/** iPhone, iPad, iPod, and iPadOS in its desktop (Macintosh) mode. */
export const isIOS = (n: Env) => /iPhone|iPad|iPod/.test(n.userAgent ?? "") || (n.platform === "MacIntel" && (n.maxTouchPoints ?? 0) > 1);
export const isMacSafari = (n: Env) => !isIOS(n) && /Macintosh/.test(n.userAgent ?? "") && /Safari\//.test(n.userAgent ?? "") && !/Chrome|Chromium|Edg|Firefox|FxiOS/.test(n.userAgent ?? "");
export type InstallKind = "installed" | "http" | "installable" | "ios" | "safari" | "other";
export const installKind = (s: { installed: boolean; secure: boolean; installable: boolean }, n: Env): InstallKind =>
  s.installed ? "installed" : !s.secure ? "http" : s.installable ? "installable" : isIOS(n) ? "ios" : isMacSafari(n) ? "safari" : "other";

export type PushKind = "http" | "ios-tab" | "unsupported" | "blocked" | "again" | "ready";
export const PUSH_FLAG = "elestash-push-on"; // set while this device has push on; kept after sign-out so we can say "enable again"
export const pushKind = (p: { secure: boolean; ios: boolean; standalone: boolean; supported: boolean; permission: string; subscribed: boolean; wasOn: boolean }): PushKind =>
  !p.secure ? "http" : p.ios && !p.standalone ? "ios-tab" : !p.supported ? "unsupported" : p.permission === "denied" ? "blocked"
  : !p.subscribed && p.wasOn && p.permission === "granted" ? "again" : "ready";

/** An expired gateway (e.g. Cloudflare Access) answers with a redirect or an HTML page; Elestash always answers the API with JSON. */
export const isGatewayResponse = (r: { type?: string; ok: boolean; status: number; contentType: string }) =>
  r.type === "opaqueredirect" || ((r.ok || r.status === 401 || r.status === 403) && !/json/i.test(r.contentType));

/** Banner state: a worker waits for this page, or another tab already activated it under us (this page's code may be older; Reload just reloads). */
export const updatePending = (waiting: boolean, controller: boolean, swapped: boolean) => swapped || (waiting && controller);

// ---- in-memory intake (never localStorage/IndexedDB), survives sign-in in the same window ----
let sharedText = "", wantStash = false, wantSearch = false;
export function takeIntakeFromUrl() {
  const r = readIntake(location.search);
  if (!r.touched) return;
  history.replaceState(history.state, "", location.pathname + r.rest + location.hash);
  if (r.shared) sharedText = r.shared;
  wantStash ||= r.stash; wantSearch ||= r.find;
}
export const peekShared = () => sharedText;
export const clearShared = () => { sharedText = ""; wantStash = wantSearch = false; };
export const consumeShared = () => { sharedText = ""; };
export const consumeShortcut = (k: "stash" | "search") => { const v = k === "stash" ? wantStash : wantSearch; if (k === "stash") wantStash = false; else wantSearch = false; return v; };

// ---- state for React ----
export type PwaState = { updateReady: boolean; installed: boolean; installable: boolean; secure: boolean; checking: boolean; dismissed: boolean; gateway: boolean };
let state: PwaState = { updateReady: false, installed: false, installable: false, secure: false, checking: false, dismissed: false, gateway: false };
const subs = new Set<() => void>();
const set = (p: Partial<PwaState>) => { state = { ...state, ...p }; subs.forEach((f) => f()); };
export const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };
export const getSnapshot = () => state;
export const dismissUpdate = () => set({ dismissed: true });
export const setGateway = (gateway: boolean) => { if (state.gateway !== gateway) set({ gateway }); };
let probing = false;
/** Called when a request failed while the browser says it is online: a manual-redirect probe tells a gateway login redirect from a real outage. */
export async function probeGateway() {
  if (probing || !navigator.onLine) return;
  probing = true;
  try { const r = await fetch("/api/v1/auth/setup-status", { redirect: "manual", cache: "no-store", credentials: "same-origin" }); if (isGatewayResponse({ type: r.type, ok: r.ok, status: r.status, contentType: r.headers.get("content-type") || "" })) setGateway(true); }
  catch { /* really offline */ }
  probing = false;
}

let reg: ServiceWorkerRegistration | undefined, lastCheck = 0, reloading = false, asked = false, swapped = false, deferred: (Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: string }> }) | null = null;

export type UpdateResult = "ready" | "current" | "failed" | "unavailable";
export async function checkForUpdate(force = true): Promise<UpdateResult> {
  if (!reg) return "unavailable";
  if (!dueForCheck(lastCheck, Date.now(), force)) return reg.waiting && navigator.serviceWorker.controller ? "ready" : "current";
  lastCheck = Date.now(); set({ checking: true });
  let failed = false;
  try { await reg.update(); } catch { failed = true; probeGateway(); } // offline, or a proxy login page: keep the current version
  const ready = !!reg.waiting && !!navigator.serviceWorker.controller;
  set({ checking: false, updateReady: updatePending(!!reg.waiting, !!navigator.serviceWorker.controller, swapped) });
  return failed ? "failed" : ready ? "ready" : "current";
}
/** Only called when the user chose Reload: the waiting worker takes over (controllerchange reloads once). Nothing waiting means another tab already activated it, so just reload. A timeout covers browsers that never fire controllerchange. */
export function activateUpdate() {
  const reload = () => { if (!reloading) { reloading = true; location.reload(); } };
  if (!reg?.waiting) return reload();
  asked = true; setTimeout(reload, 2500);
  reg.waiting.postMessage({ type: "SKIP_WAITING" });
}
export async function promptInstall() {
  if (!deferred) return "unavailable";
  const e = deferred; deferred = null; set({ installable: false });
  await e.prompt();
  return (await e.userChoice).outcome;
}
/** Active worker plus the verified shell in Cache Storage. */
export async function shellStatus() {
  const r = await navigator.serviceWorker?.getRegistration("/sw.js");
  if (!r?.active) return { active: false, complete: false };
  const names = (await caches.keys()).filter((k) => k.startsWith(PREFIX));
  for (const n of names) { const c = await caches.open(n); if ((await c.match("/")) && (await c.match("/manifest.webmanifest"))) return { active: true, complete: true }; }
  return { active: true, complete: false };
}

export function initPwa() {
  const cap = capability(window);
  set({ secure: cap.secure, installed: isStandalone(window) });
  matchMedia("(display-mode: standalone)").addEventListener?.("change", () => set({ installed: isStandalone(window) }));
  addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); deferred = e as never; set({ installable: true }); });
  addEventListener("appinstalled", () => { deferred = null; set({ installed: true, installable: false }); });
  if (!cap.canInstall) return;
  const had = !!navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (asked) { if (!reloading) { reloading = true; location.reload(); } } // we asked for it
    else if (had) { swapped = true; set({ updateReady: true, dismissed: false }); } // another tab did: keep a banner whose Reload works
  });
  navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).then((r) => {
    reg = r;
    const watch = (w: ServiceWorker | null) => w?.addEventListener("statechange", () => { // no controller yet = first install, not an update
      if (w.state === "installed" && navigator.serviceWorker.controller) set({ updateReady: true, dismissed: false });
    });
    watch(r.installing); r.addEventListener("updatefound", () => watch(r.installing));
    if (r.waiting && navigator.serviceWorker.controller) set({ updateReady: true });
    checkForUpdate(false);
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") checkForUpdate(false); });
    addEventListener("online", () => checkForUpdate(false));
  }).catch(() => {});
}

// ---- privacy ----
/** Explicit sign-out: close reminder notifications and have the worker drop and rebuild the public shell (never unregisters it). */
export async function clearAppData() {
  clearShared();
  try { (await navigator.serviceWorker?.getRegistration("/sw.js"))?.getNotifications().then((ns) => ns.forEach((n) => n.close())); } catch { /* none */ }
  const w = (await navigator.serviceWorker?.getRegistration("/sw.js"))?.active;
  if (w) {
    const ch = new MessageChannel();
    await new Promise<void>((done) => { ch.port1.onmessage = () => done(); setTimeout(done, 8000); w.postMessage({ type: "CLEAR_SHELL" }, [ch.port2]); });
  } else if (typeof caches !== "undefined") await Promise.all((await caches.keys()).filter((k) => k.startsWith(PREFIX)).map((k) => caches.delete(k)));
}
/** Remove THIS device's push subscription on the server (while still signed in), then in the browser. Server lists only ids, so a re-subscribe with the same endpoint returns this device's id. */
export async function disconnectPush(subscribe: (b: PushSubscriptionJSON) => Promise<{ id: number }>, del: (id: number) => Promise<unknown>) {
  let sub: PushSubscription | null | undefined;
  try { sub = await (await navigator.serviceWorker?.getRegistration("/sw.js"))?.pushManager.getSubscription(); } catch { return; }
  if (!sub) return;
  try { await Promise.race([subscribe(sub.toJSON()).then((r) => del(r.id)), new Promise((_, no) => setTimeout(no, 5000))]); } catch { /* offline: still unsubscribe locally */ }
  await sub.unsubscribe().catch(() => {});
}

// ---- layout ----
/** Keeps --vvh at the visible height so the capture sheet scrolls above the on-screen keyboard. */
export function trackViewport() {
  const v = window.visualViewport; if (!v) return;
  const f = () => document.documentElement.style.setProperty("--vvh", v.height + "px");
  f(); v.addEventListener("resize", f);
}
