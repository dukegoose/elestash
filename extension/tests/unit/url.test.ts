import { describe, expect, it } from "vitest";
import { assertExactOrigin, isCapturablePageUrl, isLanHttp, isLoopbackHost, parseServerUrl, toOriginPermissionPattern } from "../../src/url.ts";

describe("parseServerUrl", () => {
  it("accepts and normalizes", () => {
    expect(parseServerUrl("https://stash.example.com/")).toEqual({ ok: true, url: "https://stash.example.com" });
    expect(parseServerUrl(" http://192.168.1.10:27246 ")).toEqual({ ok: true, url: "http://192.168.1.10:27246" });
    expect(parseServerUrl("https://example.com:443")).toEqual({ ok: true, url: "https://example.com" });
  });
  it.each(["", "stash.example.com", "ftp://x.com", "https://u:p@x.com", "https://x.com/a", "https://x.com?a=1", "https://x.com/#f", "https://x.com?", "https://"])(
    "rejects %j", (input) => expect(parseServerUrl(input).ok).toBe(false));
});

describe("host helpers", () => {
  it("detects loopback", () => {
    for (const h of ["localhost", "127.0.0.1", "127.1.2.3", "[::1]", "app.localhost"]) expect(isLoopbackHost(h)).toBe(true);
    for (const h of ["192.168.1.1", "example.com", "127.0.0.1.evil.com"]) expect(isLoopbackHost(h)).toBe(false);
  });
  it("flags only non-loopback http", () => {
    expect(isLanHttp("http://192.168.1.10:27246")).toBe(true);
    expect(isLanHttp("http://nas.local")).toBe(true);
    expect(isLanHttp("http://localhost:27246")).toBe(false);
    expect(isLanHttp("http://[::1]:27246")).toBe(false);
    expect(isLanHttp("https://192.168.1.10")).toBe(false);
  });
  it("builds a single-origin permission pattern", () => {
    expect(toOriginPermissionPattern("http://192.168.1.10:27246")).toBe("http://192.168.1.10:27246/*");
    expect(toOriginPermissionPattern("https://stash.example.com")).toBe("https://stash.example.com/*");
  });
  it("only http(s) pages are capturable", () => {
    expect(isCapturablePageUrl("https://a.com/x")).toBe(true);
    for (const u of ["chrome://settings", "about:blank", "file:///etc/passwd", "moz-extension://x/y", "javascript:1", "", undefined]) expect(isCapturablePageUrl(u)).toBe(false);
  });
});

describe("assertExactOrigin", () => {
  const cfg = "https://stash.example.com";
  it("allows the same origin", () => expect(() => assertExactOrigin("https://stash.example.com/api/v1/x", cfg)).not.toThrow());
  it.each(["http://stash.example.com/x", "https://stash.example.com:8443/x", "https://evil.com/x", "https://stash.example.com.evil.com/x", "https://stash.example.com@evil.com/x"])(
    "blocks %s", (u) => expect(() => assertExactOrigin(u, cfg)).toThrow());
});
