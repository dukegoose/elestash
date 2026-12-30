import type { Usage } from "./usage";
import type { UpdateInfo } from "./updateNotice";
import { isGatewayResponse, probeGateway, setGateway } from "./pwa";
// Typed client for /api/v1. Same-origin cookie auth; browser adds the Origin header the backend CSRF check needs.
export type Tag = { name: string; color: string; auto: boolean };
export type Asset = { id: string; filename: string; mime: string; size: number; kind: string; url: string;
  has_preview?: boolean; preview_url?: string | null; ocr_status?: string | null; ocr_text?: string | null };
export type Check = { id: number; text: string; done: boolean; position: number; parent_id: number | null };
export type Item = {
  id: number; title: string; body: string; content: string; kind: string; url: string | null; source: string;
  pinned: boolean; done: boolean; archived: boolean; local_only: boolean; processing_status: string;
  meta: Record<string, any>; created_at: string; updated_at: string; deleted_at: string | null; position: number | null; color: string | null; color_target: string | null; expires_at: string | null;
  tags: Tag[]; assets: Asset[]; checklist: Check[]; pages: { id: number; name: string }[]; link_count?: number;
};
export type PageInfo = { id: number; name: string; color: string; count: number };
export type UndoRec = { id: number; archived: boolean; deleted_at: string | null; added_tags: string[] };
export type Suggestions = { tags: { name: string; reason: string }[]; pages: { id: number; name: string; reason: string }[]; reminder: { due_at: string; reason: string } | null };
export type TagInfo = { id: number; name: string; color: string; count: number; parent_id: number | null; hidden: number; trigger_keywords: string[] };
export type Reminder = { id: number; item_id: number | null; title: string; due_at: string; status: string; recurrence?: string | null; time_defaulted?: boolean };
export type TokenInfo = { id: number; name: string; scopes: string; created_at: string; last_used_at: string | null; revoked_at: string | null; expires_at?: string | null };
export type Mappings = { telegram: string[]; email: string[] };
export type Me = { id: number; username: string; is_admin: boolean; totp_enabled: boolean; mappings: Mappings; server_instance_id?: string | null; offline_capture?: boolean };
export type UserRow = { id: number; username: string; is_admin: boolean; totp_enabled: boolean; disabled: boolean; created_at: string; mappings: Mappings };
export type LinkedAccount = { kind: "telegram" | "slack"; external_id: string };
export type Settings = {
  theme: string; timezone: string; preferences: Record<string, any>; ai_enabled: boolean; chat_enabled: { telegram: boolean; slack: boolean };
  default_reminder_time: string; delivery_channels: string[] | null;
  digest_enabled: boolean; digest_hour: number; digest_channel: string; ocr_enabled?: boolean;
  connectors?: { imap: Record<string, any>; telegram: Record<string, any>; slack: Record<string, any>; ai: Record<string, any> }; // administrator only
};

export class ApiError extends Error {
  constructor(public status: number, msg: string) { super(msg); }
}

async function req<T>(method: string, path: string, body?: unknown, signal?: AbortSignal, headers?: Record<string, string>): Promise<T> {
  const isForm = body instanceof FormData;
  let r: Response;
  try {
    r = await fetch(path, {
      method, credentials: "same-origin", signal,
      headers: body !== undefined && !isForm ? { "Content-Type": "application/json", ...headers } : headers,
      body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
    });
  } catch (e) { if (e instanceof TypeError) probeGateway(); throw e; } // a blocked cross-origin login redirect also lands here
  if (isGatewayResponse({ type: r.type, ok: r.ok, status: r.status, contentType: r.headers.get("content-type") || "" })) {
    setGateway(true); throw new TypeError("Your gateway sign-in has expired"); // a TypeError counts as unreachable, so captures are queued, never lost
  }
  setGateway(false);
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const d = (await r.json()).detail;
      msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg).join("; ") : msg;
    } catch { /* non-JSON error */ }
    if (r.status === 401 && !path.startsWith("/api/v1/auth/login")) window.dispatchEvent(new Event("unauth"));
    throw new ApiError(r.status, msg);
  }
  return r.json();
}
const get = <T,>(p: string, signal?: AbortSignal) => req<T>("GET", p, undefined, signal);
const qs = (o: Record<string, any>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== "" && v !== null && v !== false) p.set(k, String(v));
  const s = p.toString();
  return s ? "?" + s : "";
};

export type Filter = { kind?: string; source?: string; tag?: string; tags?: string[]; match?: "any" | "all"; no_tag?: boolean; pinned?: boolean; archived?: boolean; trash?: boolean; page?: number; linked_to?: number; start?: string; end?: string };

export const api = {
  setupStatus: () => get<{ setup_required: boolean }>("/api/v1/auth/setup-status"),
  setup: (username: string, password: string, setup_code: string) => req("POST", "/api/v1/auth/setup", { username, password, setup_code }),
  login: (username: string, password: string) => req<{ totp_required?: boolean; challenge?: string }>("POST", "/api/v1/auth/login", { username, password }),
  loginTotp: (challenge: string, code: string) => req("POST", "/api/v1/auth/login/totp", { challenge, code }),
  totpSetup: (password: string) => req<{ secret: string; otpauth_url: string }>("POST", "/api/v1/auth/totp/setup", { password }),
  totpConfirm: (code: string) => req<{ recovery_codes: string[] }>("POST", "/api/v1/auth/totp/confirm", { code }),
  totpDisable: (password: string, code: string) => req("POST", "/api/v1/auth/totp/disable", { password, code }),
  totpRecovery: (password: string, code: string) => req<{ recovery_codes: string[] }>("POST", "/api/v1/auth/totp/recovery-codes", { password, code }),
  resetTotp: (id: number) => req("POST", `/api/v1/users/${id}/reset-totp`),
  logout: () => req("POST", "/api/v1/auth/logout"),
  me: () => get<Me>("/api/v1/auth/me"),
  updateStatus: () => get<UpdateInfo>("/api/v1/update"), // administrator only; cached server-side, never triggers a fetch
  exportLibrary: (password: string, include_trash: boolean, totp_code = "") => req<{ download_url: string; filename: string; missing_files: { filename: string }[] }>("POST", "/api/v1/export", { password, include_trash, totp_code }),
  deleteAccount: (password: string, username: string, totp_code = "") => req("DELETE", "/api/v1/auth/account", { password, username, totp_code }),
  logoutAll: (disconnect_integrations: boolean) => req("POST", "/api/v1/auth/logout-all", { disconnect_integrations }),
  changePassword: (current_password: string, new_password: string) => req("POST", "/api/v1/auth/password", { current_password, new_password }),
  users: () => get<{ users: UserRow[] }>("/api/v1/users").then((r) => r.users),
  createUser: (username: string, password: string) => req<UserRow>("POST", "/api/v1/users", { username, password }),
  userAction: (id: number, a: "disable" | "enable") => req<UserRow>("POST", `/api/v1/users/${id}/${a}`),
  resetPassword: (id: number, password: string) => req("POST", `/api/v1/users/${id}/password`, { password }),
  removeUser: (id: number) => req("DELETE", `/api/v1/users/${id}`),
  setMappings: (id: number, m: Mappings) => req<{ mappings: Mappings }>("PUT", `/api/v1/users/${id}/mappings`, m),
  linkedAccounts: () => get<{ accounts: LinkedAccount[] }>("/api/v1/settings/linked-accounts").then((r) => r.accounts),
  pairingCode: () => req<{ code: string; expires_at: string }>("POST", "/api/v1/settings/pairing-code"),
  unlinkAccount: (a: LinkedAccount) => req("DELETE", `/api/v1/settings/linked-accounts/${a.kind}/${encodeURIComponent(a.external_id)}`),
  tokens: () => get<{ tokens: TokenInfo[] }>("/api/v1/auth/tokens"),
  createToken: (name: string, scopes: string[]) =>
    req<{ id: number; name: string; scopes: string[]; token: string }>("POST", "/api/v1/auth/tokens", { name, scopes }),
  revokeToken: (id: number) => req("DELETE", `/api/v1/auth/tokens/${id}`),
  extensionCode: (name: string, scopes: string[]) =>
    req<{ code: string; expires_at: string }>("POST", "/api/v1/settings/extension-pairing-code", { name, scopes }),

  items: (f: Filter, q: string, limit = 50, offset = 0, signal?: AbortSignal) =>
    get<{ items: Item[] }>("/api/v1/items" + qs({ ...f, q, limit, offset }), signal).then((r) => r.items),
  item: (id: number) => get<Item>(`/api/v1/items/${id}`),
  capture: (fd: FormData, headers?: Record<string, string>) => req<Item>("POST", "/api/v1/capture", fd, undefined, headers),
  patch: (id: number, b: Partial<Pick<Item, "title" | "body" | "pinned" | "done" | "archived" | "local_only">> & { tags?: string[]; color?: string; color_target?: string; expires_at?: string | null }) =>
    req<Item>("PATCH", `/api/v1/items/${id}`, b),
  trash: (id: number) => req("DELETE", `/api/v1/items/${id}`),
  restore: (id: number) => req<Item>("POST", `/api/v1/items/${id}/restore`),
  purge: (id: number) => req("DELETE", `/api/v1/items/${id}/permanent`),
  toggleCheck: (id: number, cid: number) => req<Item>("POST", `/api/v1/items/${id}/checklist/${cid}/toggle`),
  addCheck: (id: number, text: string, parent_id?: number) => req<Item>("POST", `/api/v1/items/${id}/checklist`, { text, parent_id }),
  suggestions: (id: number) => get<Suggestions>(`/api/v1/items/${id}/suggestions`),
  ignoreSuggestion: (id: number, kind: "tag" | "page" | "reminder", name = "") => req("POST", `/api/v1/items/${id}/suggestions/ignore`, { kind, name }),
  editCheck: (id: number, cid: number, text: string) => req<Item>("PATCH", `/api/v1/items/${id}/checklist/${cid}`, { text }),
  deleteCheck: (id: number, cid: number) => req<Item>("DELETE", `/api/v1/items/${id}/checklist/${cid}`),
  convert: (id: number, to: "note" | "checklist") => req<Item>("POST", `/api/v1/items/${id}/convert`, { to }),

  pages: () => get<{ pages: PageInfo[] }>("/api/v1/pages").then((r) => r.pages),
  createPage: (name: string) => req<PageInfo>("POST", "/api/v1/pages", { name }),
  deletePage: (id: number) => req("DELETE", `/api/v1/pages/${id}`),
  pageItem: (pid: number, iid: number, on = true) => req(on ? "PUT" : "DELETE", `/api/v1/pages/${pid}/items/${iid}`),
  bulk: (ids: number[], action: "tag" | "archive" | "trash", tags: string[] = []) =>
    req<{ count: number; undo: UndoRec[] }>("POST", "/api/v1/items/bulk", { ids, action, tags }),
  reorder: (ids: number[]) => req("POST", "/api/v1/items/reorder", { ids }),
  bulkUndo: (undo: UndoRec[]) => req("POST", "/api/v1/items/bulk/undo", { undo }),
  link: (ids: number[]) => req("POST", "/api/v1/items/link", { ids }),
  unlink: (a: number, b: number) => req("DELETE", `/api/v1/items/${a}/related/${b}`),
  related: (id: number) => get<{ items: Item[] }>(`/api/v1/items/${id}/related`).then((r) => r.items),
  tags: () => get<{ tags: TagInfo[] }>("/api/v1/tags").then((r) => r.tags),
  createTag: (name: string, color?: string) => req<TagInfo>("POST", "/api/v1/tags", { name, color }),
  updateTag: (id: number, b: { name?: string; color?: string; hidden?: boolean; parent_id?: number | null; trigger_keywords?: string[] }) => req<TagInfo>("PATCH", `/api/v1/tags/${id}`, b),
  deleteTag: (id: number) => req("DELETE", `/api/v1/tags/${id}`),

  reminders: (when: "upcoming" | "past") => get<{ reminders: Reminder[] }>(`/api/v1/reminders?when=${when}`).then((r) => r.reminders),
  createReminder: (b: { title?: string; due_at: string; item_id?: number; recurrence?: { freq: string; days?: number[] } }) => req<Reminder>("POST", "/api/v1/reminders", b),
  reminderAction: (id: number, a: "complete" | "dismiss") => req<Reminder>("POST", `/api/v1/reminders/${id}/${a}`),
  deleteReminder: (id: number) => req("DELETE", `/api/v1/reminders/${id}`),

  pushKey: () => get<{ key: string }>("/api/v1/push/vapid").then((r) => r.key),
  pushDelete: (id: number) => req("DELETE", `/api/v1/push/subscriptions/${id}`),
  pushSubscribe: (b: PushSubscriptionJSON) => req<{ id: number }>("POST", "/api/v1/push/subscriptions", b),
  usage: () => get<Usage>("/api/v1/usage"),
  settings: () => get<Settings>("/api/v1/settings"),
  putSettings: (b: { theme?: string; timezone?: string; default_reminder_time?: string; delivery_channels?: string[]; digest_enabled?: boolean; digest_hour?: number; digest_channel?: string; ocr_enabled?: boolean; preferences?: Record<string, any> }) => req<Settings>("PUT", "/api/v1/settings", b),
  putConnector: (name: string, b: Record<string, any>) => req<Record<string, any>>("PUT", `/api/v1/settings/connectors/${name}`, b),
  testAI: () => req<{ ok: boolean }>("POST", "/api/v1/settings/test-ai"),
  ask: (question: string) => req<{ answer: string; cited_item_ids: number[]; context_item_ids: number[] }>("POST", "/api/v1/ai/ask", { question }),
  health: () => get<any>("/health"),
};
