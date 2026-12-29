import { extensionId, lockStorage, onCommand, onInstalled, onStartup, onMessage, openOptionsPage, setBadge, activeTab } from "./browser.ts";
import { handleShortcut, registerActions, registerContextMenus } from "./actions.ts";

// Messages are accepted only from this extension's own pages.
export type BgMessage = { type: "badge"; text: string; color?: string; clearAfterMs?: number } | { type: "open-options" };

lockStorage();
registerActions();

onInstalled((d) => {
  void registerContextMenus();
  if (d.reason === "install") void openOptionsPage();
});

onStartup(() => void registerContextMenus());

onCommand((name, tab) => {
  if (name === "stash-immediately") void (async () => handleShortcut(tab ?? (await activeTab()) ?? undefined))();
});

onMessage((msg: BgMessage, sender) => {
  if (sender?.id !== extensionId()) return;
  if (msg.type === "open-options") void openOptionsPage();
  if (msg.type === "badge") {
    void setBadge(msg.text, msg.color);
    // Badge is cleared by a short alarm-free timeout; the worker may sleep, so a lost clear is harmless.
    if (msg.clearAfterMs) setTimeout(() => void setBadge(""), msg.clearAfterMs);
  }
});
