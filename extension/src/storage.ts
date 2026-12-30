import { buildRecord, validateRecord, type Header, type HeaderRecord } from "./headers.ts";
import { storageGet, storageSet, storageRemove } from "./browser.ts";

export type Connection = {
  serverUrl: string;
  token: string;
  username: string;
  userId: number;
  scopes: string[];
  expiresAt: string | null;
  serverInstanceId: string;
  httpWarningAccepted: boolean;
  connectedAt: string;
};
export type Tag = { name: string; color?: string | null; parent_id?: number | null; hidden?: boolean };
export type Theme = "system" | "light" | "dark";
export type Prefs = { theme: Theme; defaultTags: string[]; contextMenuMode: "immediate" | "annotate" };
export type RecentSave = { title: string; url: string; itemId: number | null; at: string };

export const DEFAULT_PREFS: Prefs = { theme: "system", defaultTags: [], contextMenuMode: "immediate" };
const MAX_RECENT = 10;

export type LastCapture = { ok: boolean; at: string; title: string; error?: string };
export const setLastCapture = (c: LastCapture) => storageSet({ lastCapture: c });
export async function getLastCapture(): Promise<LastCapture | null> {
  return ((await storageGet(["lastCapture"])).lastCapture as LastCapture | undefined) ?? null;
}

export async function getConnection(): Promise<Connection | null> {
  return ((await storageGet(["connection"])).connection as Connection | undefined) ?? null;
}
export const setConnection = (c: Connection) => storageSet({ connection: c });

export async function getPrefs(): Promise<Prefs> {
  return { ...DEFAULT_PREFS, ...((await storageGet(["prefs"])).prefs as Partial<Prefs> | undefined) };
}
export const setPrefs = (p: Prefs) => storageSet({ prefs: p });

export async function getCachedTags(): Promise<{ tags: Tag[]; frequent: string[] }> {
  const r = await storageGet(["tags", "frequentTags"]);
  return { tags: (r.tags as Tag[]) ?? [], frequent: (r.frequentTags as string[]) ?? [] };
}
export const setCachedTags = (tags: Tag[]) => storageSet({ tags });

/** Keep a small most-recently-used list for suggestions. */
export async function noteTagsUsed(used: string[]): Promise<void> {
  const { frequent } = await getCachedTags();
  const next = [...used, ...frequent.filter((t) => !used.includes(t))].slice(0, 12);
  await storageSet({ frequentTags: next });
}

export async function getRecent(): Promise<RecentSave[]> {
  return ((await storageGet(["recent"])).recent as RecentSave[]) ?? [];
}
export async function addRecent(s: RecentSave): Promise<void> {
  await storageSet({ recent: [s, ...(await getRecent())].slice(0, MAX_RECENT) });
}

/** Forget everything tied to the server (preferences stay). */
export const clearConnectionData = () => storageRemove(["connection", "remoteHeaders", "tags", "frequentTags", "recent", "queueMeta", "drafts", "lastCapture"]);

// Remote-access headers: one record bound to one HTTPS origin, in storage.local only (never sync, queue records, or logs).
export async function getHeaderRecord(): Promise<HeaderRecord | null> {
  return ((await storageGet(["remoteHeaders"])).remoteHeaders as HeaderRecord | undefined) ?? null;
}
export async function saveHeaderRecord(r: HeaderRecord): Promise<void> {
  const bad = validateRecord(r);
  if (bad) throw new Error(bad);
  await storageSet({ remoteHeaders: r });
}
export const clearHeaderRecord = () => storageRemove(["remoteHeaders"]);

/** Save a successful connection. Headers always belong to this server: a new server never inherits the old ones. */
export async function commitConnection(c: Connection, headers: HeaderRecord | null): Promise<void> {
  if (headers) await saveHeaderRecord(headers);
  else await clearHeaderRecord();
  await setConnection(c);
}

/** Replace headers on an existing connection; `test` runs with the new record first, and any failure keeps the old headers. */
export async function replaceHeaders(serverUrl: string, headers: Header[], test: (r: HeaderRecord | null) => Promise<unknown>): Promise<void> {
  const b = buildRecord(serverUrl, headers);
  if (!b.ok) throw new Error(b.error);
  await test(b.record);
  if (b.record) await saveHeaderRecord(b.record);
  else await clearHeaderRecord();
}
