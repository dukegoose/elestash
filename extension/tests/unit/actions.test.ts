import { beforeEach, describe, expect, it, vi } from "vitest";

const store: Record<string, any> = {};
const b = vi.hoisted(() => ({
  setBadge: vi.fn(async (_t: string, _c?: string) => {}), openPopupWindow: vi.fn(async (_p: string) => {}), runInTab: vi.fn(async (): Promise<any> => null),
  hasHostPermission: vi.fn(async () => true),
}));
vi.mock("../../src/browser.ts", () => ({
  ...b,
  storageGet: async (keys: string[]) => Object.fromEntries(keys.filter((k) => k in store).map((k) => [k, store[k]])),
  storageSet: async (o: Record<string, unknown>) => void Object.assign(store, o),
  storageRemove: async () => {}, onMenuClick: vi.fn(), setContextMenus: vi.fn(),
}));
const send = vi.hoisted(() => vi.fn<(...a: any[]) => any>());
vi.mock("../../src/api.ts", async (orig) => ({ ...(await orig<typeof import("../../src/api.ts")>()), sendCapture: send, checkServerInfo: async () => ({ product: "elestash", api_version: 1, features: [] }) }));

import { ApiError } from "../../src/api.ts";
import { memoryStore, useStore } from "../../src/queue.ts";
import { MENU_ITEMS, handleMenuClick, handleShortcut, loadDraft } from "../../src/actions.ts";

const conn = { serverUrl: "https://stash.example.com", token: "cap_x", scopes: ["capture:write"], userId: 1, serverInstanceId: "i1" };
const tab = { id: 7, url: "https://example.com/a", title: "Tab title" };
const snap = (selection = "") => ({ title: "Snap title", url: tab.url, description: "d", author: "", site_name: "Ex", language: "", canonical_url: "", selection });
const badge = () => b.setBadge.mock.calls.map((c) => c[0]);
const sent = () => send.mock.calls[0][3];

beforeEach(() => {
  vi.clearAllMocks();
  useStore(memoryStore());
  for (const k in store) delete store[k];
  store.connection = conn;
  store.prefs = { defaultTags: ["inbox"], contextMenuMode: "immediate" };
  send.mockResolvedValue({ item_id: 5, processing_status: "pending", warnings: [], path: "/?open=5" });
  b.runInTab.mockResolvedValue(snap());
});

it("registers the four Stash menu items", () => {
  expect(MENU_ITEMS.map((i) => [i.id, i.title, i.contexts[0]])).toEqual([
    ["stash-selection", "Stash selection in Elestash", "selection"], ["stash-link", "Stash link in Elestash", "link"],
    ["stash-image", "Stash image in Elestash", "image"], ["stash-page", "Stash page in Elestash", "page"],
  ]);
});

describe("immediate mode", () => {
  it("stashes a selection with default tags and flashes ✓", async () => {
    await handleMenuClick({ menuItemId: "stash-selection", selectionText: "  quoted  ", pageUrl: tab.url }, tab);
    expect(sent()).toMatchObject({ type: "selection", selection: "quoted", url: tab.url, tags: ["inbox"], title: "Snap title", metadata: { description: "d", site_name: "Ex" } });
    expect(send.mock.calls[0][2]).toMatch(/[0-9a-f-]{36}/);
    expect(badge()).toEqual(["✓"]);
    expect(store.lastCapture).toMatchObject({ ok: true });
  });
  it("stashes a link", async () => {
    await handleMenuClick({ menuItemId: "stash-link", linkUrl: "https://l.example.com/x", linkText: "Link", pageUrl: tab.url }, tab);
    expect(sent()).toMatchObject({ type: "link", url: "https://l.example.com/x", title: "Link", tags: ["inbox"] });
  });
  it("stashes an image with its source page", async () => {
    await handleMenuClick({ menuItemId: "stash-image", srcUrl: "https://i.example.com/p.png", pageUrl: tab.url }, tab);
    expect(sent()).toMatchObject({ type: "image", url: tab.url, image_url: "https://i.example.com/p.png" });
  });
  it("stashes a page", async () => {
    await handleMenuClick({ menuItemId: "stash-page", pageUrl: tab.url }, tab);
    expect(sent()).toMatchObject({ type: "page", url: tab.url, title: "Snap title" });
  });
  it.each([
    ["stash-link", { linkUrl: "javascript:alert(1)" }], ["stash-link", { linkUrl: "data:text/html,x" }], ["stash-link", { linkUrl: "file:///etc/passwd" }],
    ["stash-link", { linkUrl: "https://u:p@example.com/" }], ["stash-image", { srcUrl: "data:image/png;base64,AA" }],
    ["stash-page", { pageUrl: "chrome://settings" }], ["stash-selection", { selectionText: "x", pageUrl: "about:blank" }],
  ])("rejects unsafe URL for %s %j", async (menuItemId, extra) => {
    await handleMenuClick({ menuItemId, pageUrl: tab.url, ...extra } as any, { ...tab, url: (extra as any).pageUrl ?? tab.url });
    expect(send).not.toHaveBeenCalled();
    expect(badge()).toEqual(["!"]);
    expect(store.lastCapture).toMatchObject({ ok: false });
  });
  it("flashes ! and records the error when the server rejects it for good", async () => {
    send.mockRejectedValue(new ApiError("validation", "The server rejected that content.", 422));
    await handleMenuClick({ menuItemId: "stash-page", pageUrl: tab.url }, tab);
    expect(badge()).toEqual(["!"]);
    expect(store.lastCapture).toMatchObject({ ok: false, error: expect.stringContaining("rejected") });
  });
  it("queues the capture and shows the waiting count when the server is unreachable", async () => {
    send.mockRejectedValue(new ApiError("network", "down"));
    await handleMenuClick({ menuItemId: "stash-page", pageUrl: tab.url }, tab);
    expect(badge()).toEqual(["1"]);
    expect(store.lastCapture).toMatchObject({ ok: true });
  });
  it("fails visibly when not connected", async () => {
    delete store.connection;
    await handleMenuClick({ menuItemId: "stash-page", pageUrl: tab.url }, tab);
    expect(send).not.toHaveBeenCalled();
    expect(badge()).toEqual(["!"]);
  });
  it("clears the badge after the flash", async () => {
    vi.useFakeTimers();
    await handleMenuClick({ menuItemId: "stash-page", pageUrl: tab.url }, tab);
    await vi.advanceTimersByTimeAsync(2600);
    vi.useRealTimers();
    expect(badge()).toEqual(["✓", ""]);
  });
});

describe("annotate mode", () => {
  it("saves a draft and opens a popup window instead of sending", async () => {
    store.prefs = { defaultTags: ["inbox"], contextMenuMode: "annotate" };
    await handleMenuClick({ menuItemId: "stash-image", srcUrl: "https://i.example.com/p.png", pageUrl: tab.url }, tab);
    expect(send).not.toHaveBeenCalled();
    const [page] = b.openPopupWindow.mock.calls[0];
    const id = new URLSearchParams(page.split("?")[1]).get("draft")!;
    expect(page.startsWith("popup.html?draft=")).toBe(true);
    expect(await loadDraft(id)).toMatchObject({ kind: "image", url: tab.url, image_url: "https://i.example.com/p.png" });
  });
  it("still rejects unsafe URLs", async () => {
    store.prefs = { defaultTags: [], contextMenuMode: "annotate" };
    await handleMenuClick({ menuItemId: "stash-link", linkUrl: "javascript:1", pageUrl: tab.url }, tab);
    expect(b.openPopupWindow).not.toHaveBeenCalled();
  });
});

describe("stash-immediately shortcut", () => {
  it("stashes the selection when there is one", async () => {
    b.runInTab.mockResolvedValue(snap("picked text"));
    await handleShortcut(tab);
    expect(sent()).toMatchObject({ type: "selection", selection: "picked text", tags: ["inbox"] });
    expect(badge()).toEqual(["✓"]);
  });
  it("stashes the page when nothing is selected, using the tab when injection fails", async () => {
    b.runInTab.mockResolvedValue(null);
    await handleShortcut(tab);
    expect(sent()).toMatchObject({ type: "page", url: tab.url, title: "Tab title" });
  });
  it("refuses restricted pages and never annotates", async () => {
    store.prefs = { defaultTags: [], contextMenuMode: "annotate" };
    await handleShortcut({ id: 1, url: "chrome://extensions", title: "x" });
    expect(send).not.toHaveBeenCalled();
    expect(badge()).toEqual(["!"]);
    await handleShortcut(tab);
    expect(b.openPopupWindow).not.toHaveBeenCalled();
    expect(send).toHaveBeenCalledTimes(1);
  });
});
