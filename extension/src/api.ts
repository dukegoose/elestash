// The ONLY module that calls fetch(). Every request is pinned to the configured server's exact origin.
import { validateRecord, type HeaderRecord } from "./headers.ts";
import { getHeaderRecord } from "./storage.ts";
import { assertExactOrigin, parseServerUrl } from "./url.ts";

export type ErrorKind =
  | "redirect" | "gateway_html" | "old_server" | "unauthorized" | "forbidden" | "admin_token_refused"
  | "too_large" | "rate_limited" | "validation" | "conflict" | "network" | "server";

export class ApiError extends Error {
  constructor(public kind: ErrorKind, message: string, public status?: number, public retryAfter?: number) {
    super(message);
  }
}

const MESSAGES: Record<ErrorKind, string> = {
  redirect: "The server redirected the request. Enter its final address (for example the https:// one). If you use a remote access gateway, check your remote access headers.",
  gateway_html: "A login page or proxy answered instead of Elestash. Extensions cannot sign in to access gateways; allow this device through, check your remote access headers, or use a direct address.",
  old_server: "This server does not support the browser extension yet. Update Elestash and try again.",
  unauthorized: "This connection is no longer valid. Reconnect to continue.",
  forbidden: "This connection is not allowed to do that. Check its permissions in Elestash.",
  admin_token_refused: "That token has admin access. Create a limited token with capture:write and tags:read instead.",
  too_large: "That is too large for your server to accept.",
  rate_limited: "Too many requests. Please wait a moment and try again.",
  validation: "The server rejected that content.",
  conflict: "This request conflicts with one already stashed.",
  network: "Could not reach your server. Check the address and your connection.",
  server: "Your server reported an error. Try again shortly.",
};
export const describeError = (e: unknown): string =>
  e instanceof ApiError ? MESSAGES[e.kind] : e instanceof Error ? e.message : "Something went wrong.";

export type Info = { product: string; api_version: number; features: string[] };
export type Paired = { token: string; scopes: string[]; expires_at: string | null; username: string; user_id: number; server_instance_id: string };
export type ConnectionInfo = { username: string; user_id: number; scopes: string[]; expires_at: string | null; server_instance_id: string; max_upload_mb: number; link_previews: boolean };
export type TagInfo = { name: string; color: string | null; parent_id: number | null; hidden: boolean };
export type CapturePayload = {
  type: "page" | "selection" | "link" | "image";
  url: string; title: string; note: string; tags: string[]; local_only: boolean;
  selection?: string; image_url?: string; fetch_preview?: boolean; captured_at?: string;
  metadata?: { description?: string; author?: string; site_name?: string; language?: string; canonical_url?: string };
};
export type CaptureResult = { item_id: number; processing_status: string; warnings: string[]; path: string };

/** Tests swap this; production reads the single stored record at send time (queued captures never carry secrets). */
let loadStored: () => Promise<HeaderRecord | null> = getHeaderRecord;
export const setHeaderLoader = (f: () => Promise<HeaderRecord | null>) => { loadStored = f; };

// `custom`: undefined = use the stored headers, null = none, record = unsaved headers being tested.
type Opts = { custom?: HeaderRecord | null; method?: string; token?: string; body?: unknown; headers?: Record<string, string>; timeoutMs?: number };

async function request<T>(serverUrl: string, path: string, o: Opts = {}): Promise<T> {
  const parsed = parseServerUrl(serverUrl);
  if (!parsed.ok) throw new Error(parsed.error);
  const url = new URL(path, parsed.url).href;
  assertExactOrigin(url, parsed.url);

  const rec = o.custom === undefined ? await loadStored() : o.custom;
  const extra: Record<string, string> = {};
  if (rec) {
    const bad = validateRecord(rec);
    if (bad) throw new Error(bad);
    // Only the exact HTTPS origin the headers were saved for ever receives them.
    if (new URL(url).protocol === "https:" && new URL(url).origin === rec.origin) for (const h of rec.headers) extra[h.name] = h.value;
  }
  const headers: Record<string, string> = { ...extra, Accept: "application/json", ...o.headers };
  if (o.body !== undefined) headers["Content-Type"] = "application/json";
  if (o.token) headers.Authorization = `Bearer ${o.token}`;

  let res: Response;
  try {
    res = await fetch(url, {
      method: o.method ?? "GET", headers, credentials: "omit", redirect: "manual",
      body: o.body === undefined ? undefined : JSON.stringify(o.body),
      signal: AbortSignal.timeout(o.timeoutMs ?? 15000),
    });
  } catch {
    throw new ApiError("network", MESSAGES.network);
  }
  const s = res.status;
  const err = (k: ErrorKind) => new ApiError(k, MESSAGES[k], s, s === 429 || s === 503 ? Number(res.headers.get("Retry-After")) || undefined : undefined);

  if (res.type === "opaqueredirect" || (s >= 300 && s < 400)) throw err("redirect");
  if (s === 404) throw err("old_server");
  if ((res.headers.get("Content-Type") ?? "").toLowerCase().includes("text/html")) throw err("gateway_html");
  if (s === 401) throw err("unauthorized");
  if (s === 403) throw err("forbidden");
  if (s === 409) throw err("conflict");
  if (s === 413) throw err("too_large");
  if (s === 415) throw err("validation");
  if (s === 422) throw err("validation");
  if (s === 429) throw err("rate_limited");
  if (s >= 500 || !res.ok) throw err("server");
  try {
    return (await res.json()) as T;
  } catch {
    throw err("server");
  }
}

export async function checkServerInfo(serverUrl: string, custom?: HeaderRecord | null): Promise<Info> {
  const info = await request<Info>(serverUrl, "/api/v1/extension/info", { custom });
  if (info?.product !== "elestash" || typeof info.api_version !== "number") throw new ApiError("old_server", MESSAGES.old_server);
  return info;
}

export const pairWithCode = (serverUrl: string, code: string, custom?: HeaderRecord | null) =>
  request<Paired>(serverUrl, "/api/v1/extension/pair", { method: "POST", body: { code: code.trim() }, custom });

/** Validates a token; refuses admin-scoped tokens. */
export async function verifyConnection(serverUrl: string, token: string, custom?: HeaderRecord | null): Promise<ConnectionInfo> {
  const c = await request<ConnectionInfo>(serverUrl, "/api/v1/extension/connection", { token, custom });
  if (c.scopes?.includes("admin")) throw new ApiError("admin_token_refused", MESSAGES.admin_token_refused);
  return c;
}

export async function fetchTags(serverUrl: string, token: string, custom?: HeaderRecord | null): Promise<TagInfo[]> {
  return (await request<{ tags: TagInfo[] }>(serverUrl, "/api/v1/extension/tags", { token, custom })).tags;
}

export const disconnectServer = (serverUrl: string, token: string) =>
  request<{ ok: boolean }>(serverUrl, "/api/v1/extension/connection", { method: "DELETE", token });

export const sendCapture = (serverUrl: string, token: string, idempotencyKey: string, payload: CapturePayload) =>
  request<CaptureResult>(serverUrl, "/api/v1/extension/capture", {
    method: "POST", token, body: payload, headers: { "Idempotency-Key": idempotencyKey }, timeoutMs: 30000,
  });
