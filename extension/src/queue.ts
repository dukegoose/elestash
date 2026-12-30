// Offline capture queue. Every capture is written here BEFORE it is sent, with one idempotency key reused on every retry.
// createQueue() takes its collaborators as Deps so tests can drive it without a browser; `queue` below wires the real ones.
import { ApiError, checkServerInfo, describeError, disconnectServer, sendCapture, type CapturePayload, type CaptureResult, type Info } from "./api.ts";
import { removeHostPermission, setBadge, storageGet, storageSet } from "./browser.ts";
import { addRecent, clearConnectionData, getConnection, noteTagsUsed, setLastCapture, type Connection } from "./storage.ts";

export const MAX_ITEMS = 100, MAX_BYTES = 50 * 1024 * 1024, MAX_BACKOFF_MIN = 30;
const GREEN = "#596852", RED = "#B3261E";
const PERMANENT = new Set([409, 413, 415, 422]);
export const FULL_MESSAGE = "The offline queue is full (100 captures or 50 MB). This capture was not stashed; the captures already waiting were kept.";
export const REVOKE_WARNING = "Your server could not be reached. Revoke this browser's token in Elestash Settings → Browser extension.";

export type QueueItem = {
  id: string; idempotencyKey: string; serverUrl: string; userId: number; serverInstanceId: string;
  payload: CapturePayload; title: string; url: string; bytes: number; createdAt: number;
  status: "waiting" | "failed"; attempts: number; nextAttemptAt: number; errorMessage?: string;
};
export type QueueItemView = Omit<QueueItem, "payload" | "idempotencyKey">;
export type QueueState = { items: QueueItemView[]; authPaused: boolean };
export type StashOutcome =
  | { status: "sent"; result: CaptureResult | null } | { status: "queued" } | { status: "paused" }
  | { status: "failed"; message: string; reconnect?: boolean } | { status: "queue_full"; message: string };
export type DisconnectOutcome = { status: "guard"; waiting: number; failed: number } | { status: "done"; warning: string };

export interface Store { all(): Promise<QueueItem[]>; put(i: QueueItem): Promise<void>; /** atomic read-modify-write; no-op if the row is gone */ update(id: string, f: (i: QueueItem) => QueueItem): Promise<void>; remove(id: string): Promise<void>; clear(): Promise<void> }
export type Meta = { authPaused: boolean; verified: string };
export type Deps = {
  store: Store; conn: () => Promise<Connection | null>;
  send: (c: Connection, key: string, p: CapturePayload) => Promise<CaptureResult>;
  info: (serverUrl: string) => Promise<Info>; revoke: (c: Connection) => Promise<unknown>;
  getMeta: () => Promise<Meta>; setMeta: (m: Partial<Meta>) => Promise<void>;
  badge: (text: string, color?: string) => Promise<void>;
  saved: (i: QueueItem, r: CaptureResult) => Promise<void>; clearLocal: (c: Connection) => Promise<void>;
  now: () => number; uuid: () => string;
};

export const backoffMs = (attempts: number) => Math.min(2 ** (attempts - 1), MAX_BACKOFF_MIN) * 60_000;
const retryAfterMs = (s: number) => Math.min(Math.max(s, 1), MAX_BACKOFF_MIN * 60) * 1000;
const sizeOf = (p: CapturePayload) => new TextEncoder().encode(JSON.stringify(p)).length;
const view = ({ payload: _p, idempotencyKey: _k, ...rest }: QueueItem): QueueItemView => rest;

export function createQueue(d: Deps) {
  let inflight: Promise<Map<string, CaptureResult>> | null = null;

  async function syncBadge(): Promise<void> {
    const [items, m] = await Promise.all([d.store.all(), d.getMeta()]);
    const waiting = items.filter((i) => i.status === "waiting").length;
    if (m.authPaused || items.some((i) => i.status === "failed")) await d.badge("!", RED);
    else if (waiting) await d.badge(String(waiting), GREEN);
    else await d.badge("");
  }

  /** Returns true when the pass should stop (server unavailable or auth lost). */
  async function handleFailure(item: QueueItem, e: unknown): Promise<boolean> {
    const status = e instanceof ApiError ? e.status : undefined;
    if (e instanceof ApiError && (e.kind === "unauthorized" || e.kind === "forbidden")) {
      await d.setMeta({ authPaused: true });
      return true;
    }
    const attempts = item.attempts + 1;
    if (status && PERMANENT.has(status)) {
      await d.store.update(item.id, (i) => ({ ...i, attempts, status: "failed", errorMessage: `${describeError(e)} (${status})` }));
      return false;
    }
    const wait = e instanceof ApiError && e.retryAfter ? retryAfterMs(e.retryAfter) : backoffMs(attempts);
    await d.store.update(item.id, (i) => ({ ...i, attempts, nextAttemptAt: d.now() + wait, errorMessage: describeError(e) }));
    return true;
  }

  async function run(force: boolean): Promise<Map<string, CaptureResult>> {
    const results = new Map<string, CaptureResult>();
    const c = await d.conn();
    if (!c || (await d.getMeta()).authPaused) return results;
    const tried = new Set<string>();
    for (;;) {
      const item = (await d.store.all())
        .filter((i) => i.status === "waiting" && !tried.has(i.id) && i.serverUrl === c.serverUrl && i.userId === c.userId && (force || i.nextAttemptAt <= d.now()))
        .sort((a, b) => a.createdAt - b.createdAt)[0];
      if (!item) break;
      tried.add(item.id);
      try {
        const verified = `${c.serverUrl}|${c.serverInstanceId}`;
        if ((await d.getMeta()).verified !== verified) {
          await d.info(c.serverUrl);
          await d.setMeta({ verified });
        }
        const r = await d.send(c, item.idempotencyKey, item.payload);
        await d.store.remove(item.id);
        results.set(item.id, r);
        await d.saved(item, r).catch(() => {}); // bookkeeping must not undo a delivered capture
      } catch (e) {
        if (await handleFailure(item, e)) break;
      }
    }
    return results;
  }

  /** One flush at a time; callers arriving mid-flush share it. `force` ignores backoff (Retry now). */
  let forced: Promise<Map<string, CaptureResult>> | null = null, unforced = false;
  const flush = (force = false): Promise<Map<string, CaptureResult>> => {
    if (inflight && force && unforced) { // an unforced run is active: chain one forced follow-up instead of dropping `force`
      return (forced ??= inflight.catch(() => {}).then(() => { forced = null; return flush(true); }));
    }
    if (inflight) return inflight;
    unforced = !force;
    return (inflight = run(force).finally(() => { inflight = null; unforced = false; }));
  };
  /** Flush then refresh the badge. Used by every background trigger. */
  const sync = async (force = false) => { await flush(force); await syncBadge(); };

  async function stash(payload: CapturePayload, title: string, replaceId?: string): Promise<StashOutcome> {
    const c = await d.conn();
    if (!c) return { status: "failed", message: "Not connected. Open Save to Elestash settings to connect." };
    const others = (await d.store.all()).filter((i) => i.id !== replaceId);
    const bytes = sizeOf(payload);
    if (others.length >= MAX_ITEMS || others.reduce((n, i) => n + i.bytes, bytes) > MAX_BYTES) return { status: "queue_full", message: FULL_MESSAGE };
    const item: QueueItem = {
      id: d.uuid(), idempotencyKey: d.uuid(), serverUrl: c.serverUrl, userId: c.userId, serverInstanceId: c.serverInstanceId,
      payload, title, url: payload.url, bytes, createdAt: d.now(), status: "waiting", attempts: 0, nextAttemptAt: 0,
    };
    await d.store.put(item); // durable before any network call
    if (replaceId) await d.store.remove(replaceId);
    if ((await d.getMeta()).authPaused) return { status: "paused" };
    const results = await flush();
    const left = (await d.store.all()).find((i) => i.id === item.id);
    if (!left) return { status: "sent", result: results.get(item.id) ?? null };
    if (left.status === "failed") return { status: "failed", message: left.errorMessage ?? "The server rejected that content." };
    return (await d.getMeta()).authPaused ? { status: "paused" } : { status: "queued" };
  }

  return {
    stash, flush, sync, syncBadge,
    async state(): Promise<QueueState> {
      return { items: (await d.store.all()).sort((a, b) => a.createdAt - b.createdAt).map(view), authPaused: (await d.getMeta()).authPaused };
    },
    async get(id: string) { return (await d.store.all()).find((i) => i.id === id) ?? null; },
    async remove(id: string) { await d.store.remove(id); await syncBadge(); },
    /** Same server and account came back: keep the queue, resume sending. */
    async reconnected() { await d.setMeta({ authPaused: false, verified: "" }); await sync(true); },
    async disconnect(force: boolean): Promise<DisconnectOutcome> {
      const c = await d.conn();
      const items = await d.store.all();
      if (!force && items.length) return { status: "guard", waiting: items.filter((i) => i.status === "waiting").length, failed: items.filter((i) => i.status === "failed").length };
      let warning = "";
      if (c) {
        try { await d.revoke(c); } catch (e) { if (!(e instanceof ApiError && e.kind === "unauthorized")) warning = REVOKE_WARNING; }
      }
      await d.store.clear();
      if (c) await d.clearLocal(c);
      await d.badge("");
      return { status: "done", warning };
    },
  };
}

export function memoryStore(): Store {
  const m = new Map<string, QueueItem>();
  return {
    all: async () => [...m.values()].map((i) => structuredClone(i)),
    put: async (i) => void m.set(i.id, structuredClone(i)),
    update: async (id, f) => { const c = m.get(id); if (c) m.set(id, structuredClone(f(c))); },
    remove: async (id) => void m.delete(id), clear: async () => m.clear(),
  };
}

export function idbStore(): Store {
  let db: Promise<IDBDatabase> | null = null;
  const open = () => (db ??= new Promise((res, rej) => {
    const r = indexedDB.open("elestash-queue", 1);
    r.onupgradeneeded = () => void r.result.createObjectStore("captures", { keyPath: "id" });
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  }));
  const run = async <T>(mode: IDBTransactionMode, f: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> => {
    const t = (await open()).transaction("captures", mode);
    const r = f(t.objectStore("captures"));
    return new Promise((res, rej) => { t.oncomplete = () => res(r.result); t.onerror = t.onabort = () => rej(t.error); });
  };
  return {
    all: () => run("readonly", (s) => s.getAll() as IDBRequest<QueueItem[]>),
    put: async (i) => void (await run("readwrite", (s) => s.put(i))),
    update: async (id, f) => {
      const t = (await open()).transaction("captures", "readwrite"), s = t.objectStore("captures"), g = s.get(id);
      g.onsuccess = () => { if (g.result) s.put(f(g.result as QueueItem)); };
      await new Promise<void>((res, rej) => { t.oncomplete = () => res(); t.onerror = t.onabort = () => rej(t.error); });
    },
    remove: async (id) => void (await run("readwrite", (s) => s.delete(id))),
    clear: async () => void (await run("readwrite", (s) => s.clear())),
  };
}

let current: Store = idbStore();
/** Tests swap in memoryStore() because jsdom has no IndexedDB. */
export const useStore = (s: Store) => { current = s; };

export const queue = createQueue({
  store: { all: () => current.all(), put: (i) => current.put(i), update: (id, f) => current.update(id, f), remove: (id) => current.remove(id), clear: () => current.clear() },
  conn: getConnection,
  send: (c, key, p) => sendCapture(c.serverUrl, c.token, key, p),
  info: checkServerInfo,
  revoke: (c) => disconnectServer(c.serverUrl, c.token),
  getMeta: async () => ({ authPaused: false, verified: "", ...((await storageGet(["queueMeta"])).queueMeta as Partial<Meta> | undefined) }),
  setMeta: async (m) => storageSet({ queueMeta: { ...((await storageGet(["queueMeta"])).queueMeta as object | undefined), ...m } }),
  badge: setBadge,
  saved: async (i, r) => {
    const at = new Date().toISOString();
    await Promise.all([noteTagsUsed(i.payload.tags), addRecent({ title: i.payload.title || i.url, url: i.url, itemId: r.item_id, at }), setLastCapture({ ok: true, at, title: i.payload.title || i.url })]);
  },
  clearLocal: async (c) => { await clearConnectionData(); await removeHostPermission(c.serverUrl); },
  now: Date.now, uuid: () => crypto.randomUUID(),
});
