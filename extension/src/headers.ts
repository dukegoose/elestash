// Optional remote-access headers (e.g. Cloudflare Access). Bound to one exact HTTPS origin; never sent anywhere else.
export type Header = { name: string; value: string };
export type HeaderRecord = { origin: string; headers: Header[] };

export const MAX_HEADERS = 5, MAX_NAME = 64, MAX_VALUE = 2000;
export const HTTPS_ONLY = "Custom headers need an https:// server address.";
export const CLOUDFLARE_PRESET: Header[] = [{ name: "CF-Access-Client-Id", value: "" }, { name: "CF-Access-Client-Secret", value: "" }];

const BLOCKED = new Set([
  "authorization", "cookie", "host", "origin", "content-type", "content-length", "accept", "idempotency-key",
  "connection", "keep-alive", "te", "trailer", "transfer-encoding", "upgrade",
  "forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip",
]);
const TOKEN = /^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$/;
const VISIBLE = /^[\x20-\x7E]*$/; // no CR, LF, NUL or other control/non-ASCII characters

/** Returns an error message (never containing a value) or null when the list is valid. */
export function validateHeaders(headers: Header[]): string | null {
  if (headers.length > MAX_HEADERS) return `Use at most ${MAX_HEADERS} headers.`;
  const seen = new Set<string>();
  for (const { name, value } of headers) {
    if (!name || !value) return "Every header needs a name and a value.";
    if (name.length > MAX_NAME) return `Header names can be at most ${MAX_NAME} characters.`;
    if (value.length > MAX_VALUE) return `Header values can be at most ${MAX_VALUE} characters.`;
    if (!TOKEN.test(name)) return `"${name}" is not a valid header name.`;
    if (!VISIBLE.test(value)) return `The value of ${name} contains invalid characters (line breaks and control characters are not allowed).`;
    const k = name.toLowerCase();
    if (BLOCKED.has(k) || k.startsWith("sec-") || k.startsWith("proxy-")) return `${name} is set by the browser or Elestash and cannot be customized.`;
    if (seen.has(k)) return `${name} is listed twice.`;
    seen.add(k);
  }
  return null;
}

/** Record problems, including a non-HTTPS origin. */
export function validateRecord(r: HeaderRecord): string | null {
  let ok = false;
  try { const u = new URL(r.origin); ok = u.protocol === "https:" && u.origin === r.origin; } catch { /* invalid */ }
  return ok ? validateHeaders(r.headers) : HTTPS_ONLY;
}

/** Bind headers to a server address. Empty list means "no headers" (null record). */
export function buildRecord(serverUrl: string, headers: Header[]): { ok: true; record: HeaderRecord | null } | { ok: false; error: string } {
  if (!headers.length) return { ok: true, record: null };
  let origin: string;
  try { origin = new URL(serverUrl).origin; } catch { return { ok: false, error: HTTPS_ONLY }; }
  const record = { origin, headers: headers.map(({ name, value }) => ({ name, value })) };
  const error = validateRecord(record);
  return error ? { ok: false, error } : { ok: true, record };
}
