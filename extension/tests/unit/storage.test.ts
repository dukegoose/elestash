import { beforeEach, describe, expect, it, vi } from "vitest";

const mem = vi.hoisted(() => new Map<string, unknown>());
vi.mock("../../src/browser.ts", () => ({
  storageGet: async (keys: string[]) => Object.fromEntries(keys.filter((k) => mem.has(k)).map((k) => [k, mem.get(k)])),
  storageSet: async (o: Record<string, unknown>) => void Object.entries(o).forEach(([k, v]) => mem.set(k, structuredClone(v))),
  storageRemove: async (keys: string[]) => void keys.forEach((k) => mem.delete(k)),
}));
import { checkServerInfo } from "../../src/api.ts";
import { clearConnectionData, commitConnection, getConnection, getHeaderRecord, replaceHeaders, saveHeaderRecord, type Connection } from "../../src/storage.ts";

const A = "https://a.example.com", B = "https://b.example.com";
const conn = (serverUrl: string): Connection => ({ serverUrl, token: "t", username: "u", userId: 1, scopes: [], expiresAt: null, serverInstanceId: "i", httpWarningAccepted: false, connectedAt: "" });
const rec = (origin: string, value = "v1") => ({ origin, headers: [{ name: "X-Gate", value }] });

beforeEach(() => mem.clear());

describe("header storage", () => {
  it("refuses http origins and invalid headers", async () => {
    await expect(saveHeaderRecord(rec("http://localhost:1"))).rejects.toThrow();
    await expect(saveHeaderRecord({ origin: A, headers: [{ name: "Cookie", value: "x" }] })).rejects.toThrow();
    expect(await getHeaderRecord()).toBeNull();
  });
  it("a successful connect saves headers; connecting elsewhere without headers does not inherit them", async () => {
    await commitConnection(conn(A), rec(A));
    expect(await getHeaderRecord()).toEqual(rec(A));
    await commitConnection(conn(B), null);
    expect(await getHeaderRecord()).toBeNull();
  });
  it("a failed pairing (never committed) leaves the existing connection and headers intact", async () => {
    await commitConnection(conn(A), rec(A));
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 302 })));
    await expect(checkServerInfo(B, rec(B, "new"))).rejects.toBeDefined();
    vi.unstubAllGlobals();
    expect((await getConnection())?.serverUrl).toBe(A);
    expect(await getHeaderRecord()).toEqual(rec(A));
  });
  it("disconnect removes headers", async () => {
    await commitConnection(conn(A), rec(A));
    await clearConnectionData();
    expect(await getHeaderRecord()).toBeNull();
    expect(await getConnection()).toBeNull();
  });
  it("disconnect clears drafts and lastCapture", async () => {
    mem.set("drafts", { a: 1 }); mem.set("lastCapture", { b: 2 });
    await clearConnectionData();
    expect(mem.has("drafts")).toBe(false);
    expect(mem.has("lastCapture")).toBe(false);
  });
  it("replace keeps old headers when the test or validation fails, and swaps them on success", async () => {
    await commitConnection(conn(A), rec(A));
    await expect(replaceHeaders(A, [{ name: "X-Gate", value: "v2" }], async () => { throw new Error("no"); })).rejects.toThrow();
    await expect(replaceHeaders(A, [{ name: "Host", value: "v2" }], async () => {})).rejects.toThrow();
    await expect(replaceHeaders("http://a.example.com", [{ name: "X-Gate", value: "v2" }], async () => {})).rejects.toThrow();
    expect(await getHeaderRecord()).toEqual(rec(A));
    const test = vi.fn(async () => {});
    await replaceHeaders(A, [{ name: "X-Gate", value: "v2" }], test);
    expect(test).toHaveBeenCalledWith(rec(A, "v2"));
    expect(await getHeaderRecord()).toEqual(rec(A, "v2"));
  });
  it("an existing connection without headers keeps working unchanged", async () => {
    mem.set("connection", conn(A));
    expect(await getHeaderRecord()).toBeNull();
    expect((await getConnection())?.serverUrl).toBe(A);
  });
});
