// Thin Promise adapter over chrome.* (Chromium) and browser.* (Firefox). Both are Promise-based in MV3.
/* eslint-disable @typescript-eslint/no-explicit-any */
const ext: any = (globalThis as any).browser ?? (globalThis as any).chrome;

export const isFirefox = typeof (globalThis as any).browser !== "undefined" && !!(globalThis as any).browser?.runtime?.getBrowserInfo;

export const storageGet = (keys: string[]): Promise<Record<string, unknown>> => ext.storage.local.get(keys);
export const storageSet = (items: Record<string, unknown>): Promise<void> => ext.storage.local.set(items);
export const storageRemove = (keys: string[]): Promise<void> => ext.storage.local.remove(keys);

/** Token must stay out of content scripts (Chromium only; no-op elsewhere). */
export async function lockStorage(): Promise<void> {
  try {
    await ext.storage.local.setAccessLevel?.({ accessLevel: "TRUSTED_CONTEXTS" });
  } catch {
    /* unsupported */
  }
}

function patterns(serverUrl: string): string[] {
  const u = new URL(serverUrl);
  return [`${u.protocol}//${u.host}/*`, `${u.protocol}//${u.hostname}/*`].filter((p, i, a) => a.indexOf(p) === i);
}

/** Must be called inside a user gesture. Asks for the exact host:port, falling back to the host if the browser rejects ports. */
export async function requestHostPermission(serverUrl: string): Promise<boolean> {
  const [exact, host] = patterns(serverUrl);
  try {
    return await ext.permissions.request({ origins: [exact] });
  } catch {
    if (!host || host === exact) return false;
    return ext.permissions.request({ origins: [host] });
  }
}

export async function hasHostPermission(serverUrl: string): Promise<boolean> {
  for (const p of patterns(serverUrl)) {
    try {
      if (await ext.permissions.contains({ origins: [p] })) return true;
    } catch {
      /* try next pattern */
    }
  }
  return false;
}

export async function removeHostPermission(serverUrl: string): Promise<void> {
  for (const p of patterns(serverUrl)) {
    try {
      await ext.permissions.remove({ origins: [p] });
    } catch {
      /* ignore */
    }
  }
}

export async function activeTab(): Promise<{ id?: number; url?: string; title?: string } | null> {
  const [tab] = await ext.tabs.query({ active: true, currentWindow: true });
  return tab ?? null;
}

/** Run a self-contained function in the tab; resolves null if injection is not allowed (restricted pages). */
export async function runInTab<T>(tabId: number, func: () => T): Promise<T | null> {
  try {
    const [r] = await ext.scripting.executeScript({ target: { tabId }, func });
    return (r?.result as T) ?? null;
  } catch {
    return null;
  }
}

export const openTab = (url: string): Promise<unknown> => ext.tabs.create({ url });
export const openOptionsPage = (): Promise<void> => ext.runtime.openOptionsPage();
export const extensionId = (): string => ext.runtime.id;
export const sendMessage = (msg: unknown): Promise<any> => ext.runtime.sendMessage(msg);
/** A returned Promise is sent back as the reply. */
export const onMessage = (fn: (msg: any, sender: any) => unknown): void =>
  ext.runtime.onMessage.addListener((msg: any, sender: any, reply: (r: unknown) => void) => {
    const r = fn(msg, sender);
    if (!(r instanceof Promise)) return false;
    r.then(reply, (e) => reply({ error: String(e?.message ?? e) }));
    return true;
  });
export const createAlarm = (name: string, periodInMinutes: number): void => void ext.alarms.create(name, { periodInMinutes });
export const onAlarm = (fn: (name: string) => void): void => ext.alarms.onAlarm.addListener((a: { name: string }) => fn(a.name));
export const onInstalled = (fn: (d: { reason: string }) => void): void => ext.runtime.onInstalled.addListener(fn);
export const onStartup = (fn: () => void): void => ext.runtime.onStartup.addListener(fn);
export const onCommand = (fn: (name: string, tab?: { id?: number; url?: string; title?: string }) => void): void => ext.commands.onCommand.addListener(fn);

export type MenuClick = { menuItemId: string | number; selectionText?: string; linkUrl?: string; linkText?: string; srcUrl?: string; pageUrl?: string };
export type MenuTab = { id?: number; url?: string; title?: string };
export const onMenuClick = (fn: (info: MenuClick, tab?: MenuTab) => void): void => ext.contextMenus.onClicked.addListener(fn);
/** Recreate the whole menu so reinstalls and updates never hit "duplicate id". */
export async function setContextMenus(items: { id: string; title: string; contexts: string[] }[]): Promise<void> {
  await ext.contextMenus.removeAll();
  for (const i of items) ext.contextMenus.create(i);
}
export const openPopupWindow = (page: string): Promise<unknown> =>
  ext.windows.create({ url: ext.runtime.getURL(page), type: "popup", width: 410, height: 640 });

export async function setBadge(text: string, color = "#6B7A64"): Promise<void> {
  await ext.action.setBadgeText({ text });
  if (text) await ext.action.setBadgeBackgroundColor({ color });
}
