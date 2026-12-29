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
export const onMessage = (fn: (msg: any, sender: any) => void): void => ext.runtime.onMessage.addListener(fn);
export const onInstalled = (fn: (d: { reason: string }) => void): void => ext.runtime.onInstalled.addListener(fn);
export const onCommand = (fn: (name: string) => void): void => ext.commands.onCommand.addListener(fn);

export async function setBadge(text: string, color = "#6B7A64"): Promise<void> {
  await ext.action.setBadgeText({ text });
  if (text) await ext.action.setBadgeBackgroundColor({ color });
}
