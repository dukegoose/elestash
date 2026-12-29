export type ParsedServerUrl = { ok: true; url: string } | { ok: false; error: string };

const fail = (error: string): ParsedServerUrl => ({ ok: false, error });

/** Validate a user-typed server address. Returns a normalized `scheme://host[:port]` string. */
export function parseServerUrl(input: string): ParsedServerUrl {
  const s = input.trim();
  if (!s) return fail("Enter your Elestash server address.");
  if (!/^https?:\/\//i.test(s)) return fail("Start the address with https:// or http://.");
  if (/[?#]/.test(s)) return fail("Remove the query string or fragment from the address.");
  let u: URL;
  try {
    u = new URL(s);
  } catch {
    return fail("That does not look like a valid address.");
  }
  if (u.username || u.password) return fail("Remove the username or password from the address.");
  if (u.pathname !== "/" && u.pathname !== "") return fail("Use the server's root address, without a path.");
  if (!u.hostname) return fail("That does not look like a valid address.");
  return { ok: true, url: `${u.protocol}//${u.host}` };
}

export function isLoopbackHost(hostname: string): boolean {
  const h = hostname.toLowerCase().replace(/^\[|\]$/g, "");
  return h === "localhost" || h.endsWith(".localhost") || h === "::1" || /^127(\.\d{1,3}){3}$/.test(h);
}

/** Plain HTTP to a non-loopback host: needs the user's acknowledgement. */
export function isLanHttp(url: string): boolean {
  try {
    const u = new URL(url);
    return u.protocol === "http:" && !isLoopbackHost(u.hostname);
  } catch {
    return false;
  }
}

/** Match pattern for the single configured origin (port included; browser.ts falls back without it). */
export function toOriginPermissionPattern(url: string): string {
  const u = new URL(url);
  return `${u.protocol}//${u.host}/*`;
}

export function assertExactOrigin(requestUrl: string, configuredOrigin: string): void {
  const a = new URL(requestUrl);
  const b = new URL(configuredOrigin);
  if (a.origin !== b.origin) throw new Error(`Refusing request to ${a.origin}: not the configured server.`);
}

/** Only http(s) pages can be stashed. */
export function isCapturablePageUrl(url: string | undefined | null): boolean {
  if (!url) return false;
  try {
    return /^https?:$/.test(new URL(url).protocol);
  } catch {
    return false;
  }
}
