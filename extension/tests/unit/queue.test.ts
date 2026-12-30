import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type CapturePayload } from "../../src/api.ts";
import { MAX_ITEMS, REVOKE_WARNING, backoffMs, createQueue, memoryStore, type Deps } from "../../src/queue.ts";
import type { Connection } from "../../src/storage.ts";

const mkConn = (o: Partial<Connection> = {}): Connection => ({
  serverUrl: "https://stash.example.com", token: "t", username: "u", userId: 1, scopes: ["capture:write"], expiresAt: null,
  serverInstanceId: "inst", httpWarningAccepted: false, connectedAt: "", ...o,
});
const pl = (n = "a", note = ""): CapturePayload => ({ type: "page", url: `https://e.com/${n}`, title: n, note, tags: [], local_only: false });

let t: number, conn: Connection | null, meta: { authPaused: boolean; verified: string };
let send: ReturnType<typeof vi.fn>, info: ReturnType<typeof vi.fn>, revoke: ReturnType<typeof vi.fn>, badge: ReturnType<typeof vi.fn>, clearLocal: ReturnType<typeof vi.fn>;
let store: ReturnType<typeof memoryStore>, n: number, q: ReturnType<typeof createQueue>;

beforeEach(() => {
  t = 1_000_000; n = 0; conn = mkConn(); meta = { authPaused: false, verified: "" }; store = memoryStore();
  send = vi.fn(async () => ({ item_id: 9, processing_status: "pending", warnings: [], path: "" }));
  info = vi.fn(async () => ({ product: "elestash", api_version: 1, features: [] }));
  revoke = vi.fn(async () => ({ ok: true })); badge = vi.fn(async () => {}); clearLocal = vi.fn(async () => {});
  const d: Deps = {
    store, conn: async () => conn, send: send as any, info: info as any, revoke: revoke as any,
    getMeta: async () => ({ ...meta }), setMeta: async (m) => void Object.assign(meta, m),
    badge: badge as any, saved: async () => {}, clearLocal: clearLocal as any, now: () => t, uuid: () => `id-${++n}`,
  };
  q = createQueue(d);
});

const down = () => send.mockRejectedValue(new ApiError("network", "down"));
const ids = async () => (await store.all()).map((i) => i.title);

describe("write before send, idempotency", () => {
  it("persists the item before the network call and reuses its key on every retry", async () => {
    let seen: any[] = [];
    send.mockImplementation(async () => { seen = await store.all(); throw new ApiError("network", "down"); });
    expect(await q.stash(pl(), "a")).toEqual({ status: "queued" });
    expect(seen).toHaveLength(1);
    t += 60_000; await q.flush(); t += 120_000; await q.flush();
    const keys = send.mock.calls.map((c) => c[1]);
    expect(keys).toHaveLength(3);
    expect(new Set(keys).size).toBe(1);
    expect((await store.all())[0].attempts).toBe(3);
  });
  it("deletes the item on success and reports it sent", async () => {
    expect(await q.stash(pl(), "a")).toMatchObject({ status: "sent", result: { item_id: 9 } });
    expect(await store.all()).toEqual([]);
  });
  it("verifies /info once before the first send", async () => {
    await q.stash(pl("a"), "a"); await q.stash(pl("b"), "b");
    expect(info).toHaveBeenCalledTimes(1);
    expect(info.mock.invocationCallOrder[0]).toBeLessThan(send.mock.invocationCallOrder[0]);
  });
});

describe("limits", () => {
  it("rejects the 101st capture with queue_full and keeps the rest", async () => {
    down();
    for (let i = 0; i < MAX_ITEMS; i++) await q.stash(pl(String(i)), String(i));
    const o = await q.stash(pl("extra"), "extra");
    expect(o).toMatchObject({ status: "queue_full", message: expect.stringContaining("was not stashed") });
    const all = await store.all();
    expect(all).toHaveLength(MAX_ITEMS);
    expect(all.map((i) => i.title)).not.toContain("extra");
  });
  it("rejects once 50 MB would be exceeded", async () => {
    down();
    const big = "x".repeat(26 * 1024 * 1024);
    expect((await q.stash(pl("a", big), "a")).status).toBe("queued");
    expect((await q.stash(pl("b", big), "b")).status).toBe("queue_full");
    expect(await ids()).toEqual(["a"]);
  });
});

describe("ordering and backoff", () => {
  it("sends oldest first, one at a time", async () => {
    down();
    for (const x of ["a", "b", "c"]) { await q.stash(pl(x), x); t += 1000; }
    send.mockReset(); send.mockResolvedValue({ item_id: 1, processing_status: "", warnings: [], path: "" });
    await q.flush(true);
    expect(send.mock.calls.map((c) => c[2].title)).toEqual(["a", "b", "c"]);
  });
  it("does not run two flushes at once", async () => {
    down(); await q.stash(pl(), "a");
    send.mockReset(); send.mockResolvedValue({ item_id: 1, processing_status: "", warnings: [], path: "" });
    await Promise.all([q.flush(true), q.flush(true), q.flush(true)]);
    expect(send).toHaveBeenCalledTimes(1);
  });
  it("does not resurrect an item deleted while its send was in flight", async () => {
    down(); await q.stash(pl(), "a");
    const id = (await store.all())[0].id;
    send.mockReset(); send.mockImplementation(async () => { await store.remove(id); throw new ApiError("network", "down"); });
    await q.flush(true);
    expect(await store.all()).toEqual([]);
  });
  it("runs a forced follow-up when force arrives during an unforced flush", async () => {
    down(); await q.stash(pl(), "a"); // backed off: an unforced flush skips it
    let release!: () => void; const gate = new Promise<void>((r) => (release = r));
    const realAll = store.all; let first = true;
    store.all = async () => { if (first) { first = false; await gate; } return realAll(); };
    send.mockReset(); send.mockResolvedValue({ item_id: 1, processing_status: "", warnings: [], path: "" });
    const p1 = q.flush(), p2 = q.flush(true);
    release(); await Promise.all([p1, p2]);
    expect(send).toHaveBeenCalledTimes(1);
  });
  it("backs off 1,2,4,8,16 then caps at 30 minutes", () => {
    expect([1, 2, 3, 4, 5, 6, 9].map((a) => backoffMs(a) / 60_000)).toEqual([1, 2, 4, 8, 16, 30, 30]);
  });
  it("waits for nextAttemptAt before retrying, but Retry now ignores it", async () => {
    down(); await q.stash(pl(), "a");
    const item = (await store.all())[0];
    expect(item.nextAttemptAt).toBe(t + 60_000);
    await q.flush(); expect(send).toHaveBeenCalledTimes(1);
    await q.flush(true); expect(send).toHaveBeenCalledTimes(2);
    expect((await store.all())[0].nextAttemptAt).toBe(t + 120_000);
  });
  it.each([[408], [500], [502]])("keeps waiting on %i", async (status) => {
    send.mockRejectedValue(new ApiError("server", "x", status));
    expect((await q.stash(pl(), "a")).status).toBe("queued");
    expect((await store.all())[0]).toMatchObject({ status: "waiting", attempts: 1 });
  });
  it("honours Retry-After on 429 and clamps it", async () => {
    send.mockRejectedValue(new ApiError("rate_limited", "slow", 429, 90));
    await q.stash(pl(), "a");
    expect((await store.all())[0].nextAttemptAt).toBe(t + 90_000);
    send.mockRejectedValue(new ApiError("server", "busy", 503, 999_999));
    await q.flush(true);
    expect((await store.all())[0].nextAttemptAt).toBe(t + 30 * 60_000);
  });
});

describe("auth and permanent failures", () => {
  it.each([[401, "unauthorized"], [403, "forbidden"]] as const)("%i pauses the queue and keeps items", async (status, kind) => {
    down(); await q.stash(pl("a"), "a"); await q.stash(pl("b"), "b");
    send.mockReset(); send.mockRejectedValue(new ApiError(kind, "no", status));
    await q.flush(true);
    expect(meta.authPaused).toBe(true);
    expect(await ids()).toEqual(["a", "b"]);
    expect(send).toHaveBeenCalledTimes(1);
    send.mockClear(); await q.flush(true); expect(send).not.toHaveBeenCalled();
    expect(await q.stash(pl("c"), "c")).toEqual({ status: "paused" });
    expect(await ids()).toEqual(["a", "b", "c"]);
    await q.syncBadge();
    expect(badge).toHaveBeenLastCalledWith("!", "#B3261E");
  });
  it("reconnecting clears the pause and flushes", async () => {
    meta.authPaused = true; await store.put({ id: "x", idempotencyKey: "k", serverUrl: conn!.serverUrl, userId: 1, serverInstanceId: "inst", payload: pl(), title: "x", url: "u", bytes: 1, createdAt: 1, status: "waiting", attempts: 0, nextAttemptAt: 0 });
    await q.reconnected();
    expect(meta.authPaused).toBe(false);
    expect(send).toHaveBeenCalledWith(expect.anything(), "k", expect.anything());
    expect(await store.all()).toEqual([]);
  });
  it.each([[409, "conflict"], [413, "too_large"], [415, "validation"], [422, "validation"]] as const)("%i fails only that item and continues", async (status, kind) => {
    down(); await q.stash(pl("a"), "a"); await q.stash(pl("b"), "b");
    send.mockReset();
    send.mockRejectedValueOnce(new ApiError(kind, "bad", status)).mockResolvedValue({ item_id: 2, processing_status: "", warnings: [], path: "" });
    await q.flush(true);
    const [a] = await store.all();
    expect(await ids()).toEqual(["a"]);
    expect(a).toMatchObject({ status: "failed", errorMessage: expect.stringContaining(String(status)) });
    await q.syncBadge();
    expect(badge).toHaveBeenLastCalledWith("!", "#B3261E");
  });
});

describe("account binding", () => {
  const foreign = (o: object) => store.put({ id: "f", idempotencyKey: "kf", serverUrl: "https://stash.example.com", userId: 1, serverInstanceId: "inst", payload: pl("f"), title: "f", url: "u", bytes: 1, createdAt: 1, status: "waiting", attempts: 0, nextAttemptAt: 0, ...o });
  it("never sends items bound to another server or user", async () => {
    await foreign({ serverUrl: "https://other.example.com" });
    await store.put({ ...(await store.all())[0], id: "g", userId: 2, title: "g" });
    await q.flush(true);
    expect(send).not.toHaveBeenCalled();
    expect(await ids()).toEqual(["f", "g"]);
  });
  it("binds new items to the active connection", async () => {
    down(); await q.stash(pl(), "a");
    expect((await store.all())[0]).toMatchObject({ serverUrl: conn!.serverUrl, userId: 1, serverInstanceId: "inst" });
  });
});

describe("badge", () => {
  it("shows the waiting count, then clears", async () => {
    down(); await q.stash(pl("a"), "a"); await q.stash(pl("b"), "b");
    await q.syncBadge(); expect(badge).toHaveBeenLastCalledWith("2", "#596852");
    send.mockReset(); send.mockResolvedValue({ item_id: 1, processing_status: "", warnings: [], path: "" });
    await q.sync(true); expect(badge).toHaveBeenLastCalledWith("");
  });
});

describe("disconnect", () => {
  it("revokes online and wipes local data", async () => {
    expect(await q.disconnect(false)).toEqual({ status: "done", warning: "" });
    expect(revoke).toHaveBeenCalled(); expect(clearLocal).toHaveBeenCalled();
  });
  it("warns but still disconnects locally when the server is unreachable", async () => {
    revoke.mockRejectedValue(new ApiError("network", "down"));
    expect(await q.disconnect(false)).toEqual({ status: "done", warning: REVOKE_WARNING });
    expect(clearLocal).toHaveBeenCalled();
  });
  it("guards a non-empty queue until forced, then deletes it", async () => {
    down(); await q.stash(pl(), "a");
    expect(await q.disconnect(false)).toEqual({ status: "guard", waiting: 1, failed: 0 });
    expect(revoke).not.toHaveBeenCalled(); expect(await store.all()).toHaveLength(1);
    expect((await q.disconnect(true)).status).toBe("done");
    expect(await store.all()).toEqual([]);
  });
});

describe("remote access headers and the queue", () => {
  it("queued records hold no header secrets, and replaced headers let a gateway-blocked capture retry", async () => {
    const { sendCapture, setHeaderLoader } = await import("../../src/api.ts");
    let rec: { origin: string; headers: { name: string; value: string }[] } = { origin: "https://stash.example.com", headers: [{ name: "X-Gate", value: "EXPIRED" }] };
    setHeaderLoader(async () => rec);
    vi.stubGlobal("fetch", vi.fn(async (_u: string, init: any) => init.headers["X-Gate"] === "FRESH"
      ? new Response(JSON.stringify({ item_id: 1, processing_status: "done", warnings: [], path: "" }), { status: 201, headers: { "Content-Type": "application/json" } })
      : new Response(null, { status: 302 })));
    send.mockImplementation((c: Connection, key: string, p: CapturePayload) => sendCapture(c.serverUrl, c.token, key, p));
    expect(await q.stash(pl(), "a")).toEqual({ status: "queued" });
    expect(JSON.stringify(await store.all())).not.toMatch(/EXPIRED|X-Gate/);
    expect((await store.all())[0].errorMessage).toMatch(/remote access headers/);
    rec = { ...rec, headers: [{ name: "X-Gate", value: "FRESH" }] };
    await q.flush(true);
    expect(await store.all()).toHaveLength(0);
    expect(JSON.stringify(await store.all())).not.toContain("FRESH");
    vi.unstubAllGlobals(); setHeaderLoader(async () => null);
  });
});
