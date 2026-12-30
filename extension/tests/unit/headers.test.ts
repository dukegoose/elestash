import { describe, expect, it } from "vitest";
import { buildRecord, validateHeaders } from "../../src/headers.ts";

const h = (name: string, value = "v") => [{ name, value }];

describe("validateHeaders", () => {
  it("accepts valid headers and the Cloudflare names", () => {
    expect(validateHeaders([...h("CF-Access-Client-Id", "abc.access"), ...h("CF-Access-Client-Secret", "s3cret")])).toBeNull();
    expect(validateHeaders([])).toBeNull();
  });
  it.each(["bad name", "bad:name", "näme", "a\nb", "x(y)"])("rejects invalid name %j", (n) => expect(validateHeaders(h(n))).not.toBeNull());
  it.each(["a\r\nX: y", "a\nb", "a\rb", "a\0b", "a\tb", "a\x7fb", "é"])("rejects invalid value %j", (v) => expect(validateHeaders(h("X-Ok", v))).not.toBeNull());
  it("rejects empty name or value", () => {
    expect(validateHeaders(h("", "v"))).not.toBeNull();
    expect(validateHeaders(h("X-A", ""))).not.toBeNull();
  });
  it("enforces limits", () => {
    const five = Array.from({ length: 5 }, (_, i) => ({ name: `X-${i}`, value: "v" }));
    expect(validateHeaders(five)).toBeNull();
    expect(validateHeaders([...five, { name: "X-6", value: "v" }])).not.toBeNull();
    expect(validateHeaders(h("a".repeat(64)))).toBeNull();
    expect(validateHeaders(h("a".repeat(65)))).not.toBeNull();
    expect(validateHeaders(h("X-A", "v".repeat(2000)))).toBeNull();
    expect(validateHeaders(h("X-A", "v".repeat(2001)))).not.toBeNull();
  });
  it("rejects duplicates case-insensitively", () => {
    expect(validateHeaders([...h("X-A"), ...h("x-a")])).not.toBeNull();
  });
  it.each([
    "Authorization", "cookie", "HOST", "Origin", "Content-Type", "Content-Length", "Accept", "Idempotency-Key", "Connection", "Keep-Alive",
    "TE", "Trailer", "Transfer-Encoding", "Upgrade", "Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-IP",
    "Sec-Fetch-Mode", "sec-anything", "Proxy-Authorization", "PROXY-X",
  ])("blocks %s", (n) => expect(validateHeaders(h(n))).toMatch(/cannot be customized/));
  it("never puts the value in an error", () => {
    expect(validateHeaders(h("Cookie", "TOPSECRET"))).not.toContain("TOPSECRET");
    expect(validateHeaders(h("X-A", "TOPSECRET\n"))).not.toContain("TOPSECRET");
  });
});

describe("buildRecord", () => {
  it("binds to the exact https origin", () => {
    expect(buildRecord("https://stash.example.com:8443", h("X-A"))).toEqual({ ok: true, record: { origin: "https://stash.example.com:8443", headers: h("X-A") } });
  });
  it("no headers means no record", () => expect(buildRecord("http://lan.local", [])).toEqual({ ok: true, record: null }));
  it.each(["http://stash.example.com", "http://localhost:8080", "http://127.0.0.1"])("rejects http %s", (u) => expect(buildRecord(u, h("X-A")).ok).toBe(false));
});
