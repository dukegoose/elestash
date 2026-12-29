// Context-menu and keyboard-shortcut capture logic. Kept free of chrome.* calls (see browser.ts) so tests can drive it directly.
import type { CapturePayload } from "./api.ts";
import {
  hasHostPermission, onMenuClick, openPopupWindow, runInTab, setBadge, setContextMenus, storageGet, storageSet,
  type MenuClick, type MenuTab,
} from "./browser.ts";
import { extractPageSnapshot, type PageSnapshot } from "./capture.ts";
import { queue, type StashOutcome } from "./queue.ts";
import { getConnection, getPrefs, setLastCapture } from "./storage.ts";
import { isCapturablePageUrl } from "./url.ts";

export type Kind = "page" | "selection" | "link" | "image";
export type Draft = { id: string; kind: Kind; url: string; title: string; selection?: string; image_url?: string; snap: PageSnapshot | null; at: number };

export const MENU_ITEMS = [
  { id: "stash-selection", title: "Stash selection in Elestash", contexts: ["selection"] },
  { id: "stash-link", title: "Stash link in Elestash", contexts: ["link"] },
  { id: "stash-image", title: "Stash image in Elestash", contexts: ["image"] },
  { id: "stash-page", title: "Stash page in Elestash", contexts: ["page"] },
];
export const registerContextMenus = () => setContextMenus(MENU_ITEMS);

const GREEN = "#596852", RED = "#B3261E", FLASH_MS = 2500;
const MAX_SELECTION = 100_000;

/** http(s) only, no embedded credentials. */
export const safeUrl = (u: string | undefined | null): string | null => {
  if (!u || !isCapturablePageUrl(u)) return null;
  const p = new URL(u);
  return p.username || p.password ? null : u;
};

export const metadataOf = (s: PageSnapshot | null): NonNullable<CapturePayload["metadata"]> =>
  s ? {
    ...(s.description && { description: s.description }), ...(s.author && { author: s.author }),
    ...(s.site_name && { site_name: s.site_name }), ...(s.language && { language: s.language }),
    ...(s.canonical_url && { canonical_url: s.canonical_url }),
  } : {};

export function buildPayload(d: Pick<Draft, "kind" | "url" | "title" | "selection" | "image_url" | "snap">, o: { note?: string; tags: string[]; localOnly?: boolean; skipPreview?: boolean }): CapturePayload {
  return {
    type: d.kind, url: d.url, title: d.title.trim(), note: (o.note ?? "").trim(), tags: o.tags, local_only: !!o.localOnly,
    captured_at: new Date().toISOString(),
    ...(d.kind === "selection" ? { selection: d.selection } : {}),
    ...(d.kind === "image" ? { image_url: d.image_url } : {}),
    ...(o.skipPreview ? { fetch_preview: false } : {}),
    metadata: metadataOf(d.snap),
  };
}

export function flash(ok: boolean): void {
  void setBadge(ok ? "✓" : "!", ok ? GREEN : RED);
  // Restore the queue badge afterwards. A sleeping worker may drop this timer; the 1-minute queue alarm re-syncs it.
  setTimeout(() => void queue.syncBadge(), FLASH_MS);
}

async function fail(title: string, error: string): Promise<void> {
  await setLastCapture({ ok: false, at: new Date().toISOString(), title, error });
  flash(false);
}

/** Queue first, then send. Never throws. Badge/last-capture bookkeeping is shared by popup, menu and shortcut. */
export async function stashPayload(payload: CapturePayload, title: string, replaceId?: string): Promise<StashOutcome> {
  try {
    const conn = await getConnection();
    if (!conn) return { status: "failed", message: "Not connected. Open Save to Elestash settings to connect." };
    if (!(await hasHostPermission(conn.serverUrl))) {
      return { status: "failed", reconnect: true, message: "Elestash no longer has permission to reach your server. Reconnect to grant it again." };
    }
    const o = await queue.stash(payload, title, replaceId);
    const at = new Date().toISOString(), t = title || payload.url;
    if (o.status === "sent") flash(true);
    else if (o.status === "queued") { await setLastCapture({ ok: true, at, title: t }); await queue.syncBadge(); }
    else if (o.status === "paused") await fail(t, "Your connection needs to be renewed. The capture is kept on this device; reconnect in Save to Elestash settings.");
    else await fail(t, o.message);
    return o;
  } catch {
    return { status: "failed", message: "Something went wrong." };
  }
}

/** Send now, with default tags. Failures show as a red badge and are stored for the popup; offline captures wait in the queue. */
export async function stashNow(d: Draft): Promise<StashOutcome> {
  const [conn, prefs] = await Promise.all([getConnection(), getPrefs()]);
  const o = await stashPayload(buildPayload(d, { tags: prefs.defaultTags }), d.title, undefined);
  if (!conn && o.status === "failed") await fail(d.title, o.message);
  else if (o.status === "failed" && o.reconnect) await fail(d.title, o.message);
  return o;
}

/** Keep a few drafts for annotate windows; old ones are dropped. */
async function saveDraft(d: Draft): Promise<void> {
  const all = ((await storageGet(["drafts"])).drafts as Record<string, Draft> | undefined) ?? {};
  const fresh = Object.values(all).filter((x) => Date.now() - x.at < 3_600_000).slice(-4);
  await storageSet({ drafts: Object.fromEntries([...fresh, d].map((x) => [x.id, x])) });
}
export async function loadDraft(id: string): Promise<Draft | null> {
  return (((await storageGet(["drafts"])).drafts as Record<string, Draft> | undefined) ?? {})[id] ?? null;
}
export async function removeDraft(id: string): Promise<void> {
  const all = ((await storageGet(["drafts"])).drafts as Record<string, Draft> | undefined) ?? {};
  delete all[id];
  await storageSet({ drafts: all });
}

async function dispatch(d: Draft): Promise<void> {
  if ((await getPrefs()).contextMenuMode === "annotate") {
    await saveDraft(d);
    await openPopupWindow(`popup.html?draft=${encodeURIComponent(d.id)}`);
  } else {
    await stashNow(d);
  }
}

const snapshot = (tab?: MenuTab) => (tab?.id === undefined ? Promise.resolve(null) : runInTab(tab.id, extractPageSnapshot));

export async function handleMenuClick(info: MenuClick, tab?: MenuTab): Promise<void> {
  const id = String(info.menuItemId);
  const pageUrl = info.pageUrl || tab?.url;
  const title = tab?.title ?? "";
  const base = { id: crypto.randomUUID(), at: Date.now() };
  const reject = () => fail(title || pageUrl || "", "Only http:// and https:// addresses can be stashed.");
  let d: Draft;
  if (id === "stash-link") {
    const url = safeUrl(info.linkUrl);
    if (!url) return reject();
    d = { ...base, kind: "link", url, title: info.linkText?.trim() || url, snap: null };
  } else if (id === "stash-image") {
    const url = safeUrl(pageUrl), image_url = safeUrl(info.srcUrl);
    if (!url || !image_url) return reject();
    d = { ...base, kind: "image", url, image_url, title, snap: await snapshot(tab) };
  } else if (id === "stash-selection" || id === "stash-page") {
    const url = safeUrl(pageUrl);
    if (!url) return reject();
    const snap = await snapshot(tab);
    const selection = id === "stash-selection" ? (info.selectionText ?? "").trim().slice(0, MAX_SELECTION) : "";
    if (id === "stash-selection" && !selection) return;
    d = { ...base, kind: selection ? "selection" : "page", url, title: snap?.title || title, selection, snap };
  } else return;
  await dispatch(d);
}

/** `stash-immediately`: the selection if there is one, otherwise the page. Always immediate, never annotates. */
export async function handleShortcut(tab?: MenuTab): Promise<void> {
  const url = safeUrl(tab?.url);
  if (!tab || !url) return fail(tab?.title ?? "", "This page can't be stashed. Open a regular http:// or https:// page.");
  const snap = await snapshot(tab);
  const selection = (snap?.selection ?? "").slice(0, MAX_SELECTION);
  await stashNow({
    id: crypto.randomUUID(), at: Date.now(), kind: selection ? "selection" : "page", url, selection,
    title: snap?.title || tab.title || "", snap,
  });
}

export function registerActions(): void {
  onMenuClick((info, tab) => void handleMenuClick(info, tab));
}
