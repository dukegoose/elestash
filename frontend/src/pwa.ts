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
export type PwaState = { updateReady: boolean; installed: boolean; installable: boolean; secure: boolean; checking: boolean };
let state: PwaState = { updateReady: false, installed: false, installable: false, secure: false, checking: false };
const subs = new Set<() => void>();
const set = (p: Partial<PwaState>) => { state = { ...state, ...p }; subs.forEach((f) => f()); };
export const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };
export const getSnapshot = () => state;

let reg: ServiceWorkerRegistration | undefined, lastCheck = 0, reloading = false, deferred: (Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: string }> }) | null = null;

export async function checkForUpdate(force = true) {
  if (!reg || !dueForCheck(lastCheck, Date.now(), force)) return false;
  lastCheck = Date.now(); set({ checking: true });
  try { await reg.update(); } catch { /* offline, or a proxy login page: keep the current version */ }
  set({ checking: false, updateReady: !!reg.waiting && !!navigator.serviceWorker.controller });
  return state.updateReady;
}
/** Only called when the user chose Reload: the waiting worker takes over, then this window reloads once. */
export function activateUpdate() {
  if (!reg?.waiting) return;
  navigator.serviceWorker.addEventListener("controllerchange", () => { if (!reloading) { reloading = true; location.reload(); } });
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
  navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).then((r) => {
    reg = r;
    const watch = (w: ServiceWorker | null) => w?.addEventListener("statechange", () => { // no controller yet = first install, not an update
      if (w.state === "installed" && navigator.serviceWorker.controller) set({ updateReady: true });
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
