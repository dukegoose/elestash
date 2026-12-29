import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, checkServerInfo, fetchTags, sendCapture, verifyConnection } from "../../src/api.ts";

const S = "https://stash.example.com";
const json = (body: unknown, init: ResponseInit = {}) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" }, ...init });
const mock = (r: Response | Error) => vi.stubGlobal("fetch", vi.fn(async () => { if (r instanceof Error) throw r; return r; }));
const kind = async (p: Promise<unknown>) => { try { await p; } catch (e) { return (e as ApiError).kind; } return "none"; };

afterEach(() => vi.unstubAllGlobals());

describe("request hygiene", () => {
  it("omits credentials, never follows redirects, sends bearer", async () => {
    mock(json({ tags: [] }));
    await fetchTags(S, "cap_x");
    const [url, init] = (fetch as any).mock.calls[0];
    expect(url).toBe(`${S}/api/v1/extension/tags`);
    expect(init).toMatchObject({ credentials: "omit", redirect: "manual" });
    expect(init.headers).toMatchObject({ Authorization: "Bearer cap_x", Accept: "application/json" });
    expect(init.signal).toBeInstanceOf(AbortSignal);
  });
  it("sends the idempotency key on capture", async () => {
    mock(json({ item_id: 1, processing_status: "pending", warnings: [], path: "/?open=1" }, { status: 201 }));
    await sendCapture(S, "t", "key-1", { type: "page", url: "https://a.com", title: "", note: "", tags: [], local_only: false });
    expect((fetch as any).mock.calls[0][1].headers["Idempotency-Key"]).toBe("key-1");
  });
  it("never leaves the configured origin", async () => {
    mock(json({ product: "elestash", api_version: 1, features: [] }));
    await expect(checkServerInfo("https://stash.example.com")).resolves.toBeDefined();
    expect(new URL((fetch as any).mock.calls[0][0]).origin).toBe(S);
  });
});

describe("error classification", () => {
  const cases: [string, Response | Error, string][] = [
    ["3xx", new Response(null, { status: 302 }), "redirect"],
    ["html gateway", new Response("<html>login</html>", { status: 200, headers: { "Content-Type": "text/html; charset=utf-8" } }), "gateway_html"],
    ["html 403", new Response("<html>", { status: 403, headers: { "Content-Type": "text/html" } }), "gateway_html"],
    ["404", new Response("{}", { status: 404 }), "old_server"],
    ["401", json({}, { status: 401 }), "unauthorized"],
    ["403", json({}, { status: 403 }), "forbidden"],
    ["409", json({}, { status: 409 }), "conflict"],
    ["413", json({}, { status: 413 }), "too_large"],
    ["422", json({}, { status: 422 }), "validation"],
    ["429", json({}, { status: 429, headers: { "Retry-After": "30" } }), "rate_limited"],
    ["500", json({}, { status: 500 }), "server"],
    ["network", new TypeError("fetch failed"), "network"],
  ];
  it.each(cases)("%s", async (_n, r, k) => {
    mock(r);
    expect(await kind(fetchTags(S, "t"))).toBe(k);
  });
  it("reads Retry-After", async () => {
    mock(json({}, { status: 429, headers: { "Retry-After": "30" } }));
    await fetchTags(S, "t").catch((e) => expect(e.retryAfter).toBe(30));
  });
  it("invalid info payload means old server", async () => {
    mock(json({ product: "other" }));
    expect(await kind(checkServerInfo(S))).toBe("old_server");
  });
  it("refuses admin tokens", async () => {
    mock(json({ username: "u", user_id: 1, scopes: ["capture:write", "admin"], expires_at: null, server_instance_id: "i", max_upload_mb: 100, link_previews: true }));
    expect(await kind(verifyConnection(S, "t"))).toBe("admin_token_refused");
  });
  it("accepts a limited token", async () => {
    mock(json({ username: "u", user_id: 1, scopes: ["capture:write", "tags:read"], expires_at: null, server_instance_id: "i", max_upload_mb: 100, link_previews: true }));
    await expect(verifyConnection(S, "t")).resolves.toMatchObject({ username: "u" });
  });
});
