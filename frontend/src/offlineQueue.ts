// Offline capture queue (notes and photos only), adapted from extension/src/queue.ts.
// Stored unencrypted in this browser's IndexedDB until the server confirms receipt. See docs/PRIVACY.md.
import { ApiError } from "./api";

export type Reason = "expired" | "rejected" | "stale" | "mismatch";
export type Photo = { name: string; type: string; blob: Blob };
export type Acct = { id: number; username: string; server_instance_id: string | null; offline_capture: boolean };
export type Queued = {
  id: string; captureKey: string; userId: number; username: string; serverInstanceId: string | null;
  title: string; body: string; tags: string[]; localOnly: boolean; checklist: boolean; expiresAt: string | null; // absolute ISO
  photos: Photo[]; capturedAt: string; status: "waiting" | "not_sent"; reason?: Reason; error?: string; attempts: number; nextAttemptAt: number;
};
export type NewCapture = { body: string; photos: Photo[]; localOnly: boolean; checklist: boolean; expiresAt: string | null };

export const MAX_CAPTURES = 100, MAX_BYTES = 50 * 1024 * 1024;
const DB = "elestash-offline", STORE = "captures", ACCT = "elestash.lastUser";

export class QueueError extends Error {}

// Plain-HTTP safe: crypto.randomUUID needs a secure context, getRandomValues does not.
export const newKey = () => [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");

/** No answer from the server (offline, refused, proxy 502-504): safe to queue, because the same key is reused. */
export const unreachable = (e: unknown) => !(e instanceof ApiError) ? (e as Error)?.name !== "AbortError" : [502, 503, 504].includes(e.status);

// ---------- IndexedDB ----------
const open = () => new Promise<IDBDatabase>((res, rej) => {
  const r = indexedDB.open(DB, 1);
  r.onupgradeneeded = () => r.result.createObjectStore(STORE, { keyPath: "id" });
  r.onsuccess = () => res(r.result);
  r.onerror = () => rej(r.error ?? new Error("IndexedDB unavailable"));
});
const run = async <T,>(mode: IDBTransactionMode, f: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> => {
  const db = await open();
  try {
    return await new Promise<T>((res, rej) => {
      const t = db.transaction(STORE, mode), q = f(t.objectStore(STORE));
      t.oncomplete = () => res(q.result);
      t.onerror = t.onabort = () => rej(t.error ?? new Error("IndexedDB write failed"));
    });
  } finally { db.close(); }
};
const all = () => run<Queued[]>("readonly", (s) => s.getAll());
const sizeOf = (c: Queued) => c.body.length * 2 + c.photos.reduce((n, p) => n + p.blob.size, 0);
const mine = (a: Acct) => (c: Queued) => c.userId === a.id && c.serverInstanceId === a.server_instance_id;

/** Another user's (or another server's) captures are never returned. */
export const listFor = async (a: Acct) => (await run<number>("readonly", (s) => s.count()) === 0 ? [] : (await all())).filter(mine(a)).sort((x, y) => x.capturedAt.localeCompare(y.capturedAt));
export const getOne = (id: string) => run<Queued | undefined>("readonly", (s) => s.get(id));
export const put = async (c: Queued) => { await run("readwrite", (s) => s.put(c)); notify("count"); };
/** Atomic read-modify-write; a no-op if the row was deleted meanwhile, so a delete during a send is never undone. */
export const update = async (id: string, patch: Partial<Queued> | ((c: Queued) => Partial<Queued>)) => {
  const db = await open();
  try {
    await new Promise<void>((res, rej) => {
      const t = db.transaction(STORE, "readwrite"), s = t.objectStore(STORE), g = s.get(id);
      g.onsuccess = () => { const c = g.result as Queued | undefined; if (c) s.put({ ...c, ...(typeof patch === "function" ? patch(c) : patch) }); };
      t.oncomplete = () => res();
      t.onerror = t.onabort = () => rej(t.error ?? new Error("IndexedDB write failed"));
    });
  } finally { db.close(); }
  notify("count");
};
export const remove = async (id: string) => { await run("readwrite", (s) => s.delete(id)); notify("count"); };
export const removeAllFor = async (a: Acct) => { for (const c of await listFor(a)) await run("readwrite", (s) => s.delete(c.id)); notify("count"); };

/** Writes to IndexedDB (throws QueueError if full or storage fails). Callers clear the composer only after this resolves. */
export async function enqueue(a: Acct, n: NewCapture, captureKey: string): Promise<Queued> {
  const rec: Queued = {
    id: captureKey, captureKey, userId: a.id, username: a.username, serverInstanceId: a.server_instance_id, title: "", body: n.body, tags: [],
    localOnly: n.localOnly, checklist: n.checklist, expiresAt: n.expiresAt, photos: n.photos, capturedAt: new Date().toISOString(),
    status: "waiting", attempts: 0, nextAttemptAt: 0,
  };
  let cur: Queued[];
  try { cur = await all(); } catch { throw new QueueError("This browser could not save the capture on this device. Your text is still here."); }
  if (cur.some((c) => c.id === rec.id)) return rec; // same Stash press retried: already saved
  if (cur.length >= MAX_CAPTURES) throw new QueueError(`${MAX_CAPTURES} captures are already waiting on this device. Nothing was removed; wait for them to send, then try again.`);
  if (cur.reduce((s, c) => s + sizeOf(c), 0) + sizeOf(rec) > MAX_BYTES) throw new QueueError("Waiting captures on this device would exceed 50 MB. Nothing was removed; wait for them to send, then try again.");
  try { await put(rec); } catch { throw new QueueError("This browser could not save the capture on this device. Your text is still here."); }
  navigator.storage?.persist?.().catch(() => {}); // best effort: asks the browser not to evict the queue
  return rec;
}

// ---------- cross-tab notifications ----------
export type Ping = "count" | "signout";
const CH = "elestash-offline-queue", LS = "elestash.offline.ping";
const bc = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(CH) : null;
const local = new Set<(p: Ping) => void>();
export function notify(p: Ping) {
  local.forEach((f) => f(p));
  if (bc) bc.postMessage(p); else try { localStorage.setItem(LS, p + ":" + Date.now()); } catch { /* storage full or blocked */ }
}
export function onPing(f: (p: Ping) => void) {
  local.add(f);
  const msg = (e: MessageEvent) => { if (e.data === "signout") gen++; f(e.data); };
  const st = (e: StorageEvent) => { if (e.key === LS && e.newValue) { const p = e.newValue.split(":")[0] as Ping; if (p === "signout") gen++; f(p); } };
  bc?.addEventListener("message", msg); window.addEventListener("storage", st);
  return () => { local.delete(f); bc?.removeEventListener("message", msg); window.removeEventListener("storage", st); };
}

// ---------- locks ----------
let held = false;
/** Runs f unless another tab/sync already holds the lock (then returns undefined). Server idempotency is the final guard. */
export async function withLock<T>(name: string, f: () => Promise<T>): Promise<T | undefined> {
  if (navigator.locks) return navigator.locks.request(name, { ifAvailable: true }, (l) => (l ? f() : undefined));
  // shortcut: lease in localStorage, not atomic across tabs; fine because the server dedupes by key
  const k = "elestash.lock." + name, now = Date.now();
  if (held || +(localStorage.getItem(k) ?? 0) > now) return undefined;
  held = true; localStorage.setItem(k, String(now + 60000));
  try { return await f(); } finally { held = false; localStorage.removeItem(k); }
}

// ---------- last signed-in account (minimum needed to open offline) ----------
let gen = 0; // bumped on sign-out (in any tab) so slower requests cannot restore state afterwards
export const signOutGen = () => gen;
export function loadAccount(): Acct | null {
  try { const a = JSON.parse(localStorage.getItem(ACCT) ?? "null"); return a && typeof a.id === "number" ? a : null; } catch { return null; }
}
export function rememberAccount(m: { id: number; username: string; server_instance_id?: string | null; offline_capture?: boolean }, startGen: number): Acct {
  const a: Acct = { id: m.id, username: m.username, server_instance_id: m.server_instance_id ?? null, offline_capture: !!m.offline_capture };
  if (startGen === gen) try { localStorage.setItem(ACCT, JSON.stringify(a)); } catch { /* private mode */ }
  return a;
}
/** Explicit sign-out or account deletion. Queued captures are left alone (the caller deletes or keeps them). */
export function clearAccount() { gen++; localStorage.removeItem(ACCT); notify("signout"); }
