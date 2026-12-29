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
export const clearConnectionData = () => storageRemove(["connection", "tags", "frequentTags", "recent", "queueMeta"]);
