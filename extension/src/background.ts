import { activeTab, createAlarm, extensionId, lockStorage, onAlarm, onCommand, onInstalled, onMessage, onStartup, openOptionsPage, setBadge } from "./browser.ts";
import { handleShortcut, registerActions, registerContextMenus, stashPayload } from "./actions.ts";
import type { CapturePayload } from "./api.ts";
import { queue } from "./queue.ts";

// Messages are accepted only from this extension's own pages.
export type BgMessage =
  | { type: "badge"; text: string; color?: string; clearAfterMs?: number } | { type: "open-options" }
  | { type: "stash"; payload: CapturePayload; title: string; replaceId?: string }
  | { type: "queue-state" } | { type: "queue-item"; id: string } | { type: "queue-flush"; force?: boolean }
  | { type: "queue-delete"; id: string } | { type: "reconnected" } | { type: "disconnect"; force: boolean };

lockStorage();
registerActions();
createAlarm("elestash-queue-retry", 1);
const retry = () => void queue.sync().catch(() => {});
retry(); // every service-worker wake

onInstalled((d) => {
  void registerContextMenus();
  if (d.reason === "install") void openOptionsPage();
});

onStartup(() => { void registerContextMenus(); retry(); });
onAlarm((name) => { if (name === "elestash-queue-retry") retry(); });

onCommand((name, tab) => {
  if (name === "stash-immediately") void (async () => handleShortcut(tab ?? (await activeTab()) ?? undefined))();
});

onMessage((msg: BgMessage, sender) => {
  if (sender?.id !== extensionId()) return;
  switch (msg.type) {
    case "open-options": return void openOptionsPage();
    case "badge":
      void setBadge(msg.text, msg.color);
      if (msg.clearAfterMs) setTimeout(() => void queue.syncBadge(), msg.clearAfterMs);
      return;
    case "stash": return stashPayload(msg.payload, msg.title, msg.replaceId);
    case "queue-state": return queue.state();
    case "queue-item": return queue.get(msg.id);
    case "queue-flush": return queue.sync(!!msg.force).then(() => queue.state());
    case "queue-delete": return queue.remove(msg.id).then(() => queue.state());
    case "reconnected": return queue.reconnected();
    case "disconnect": return queue.disconnect(msg.force);
  }
});
