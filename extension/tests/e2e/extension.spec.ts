// End-to-end: real Elestash server + the unpacked Chromium extension in a persistent profile. Tests run in order and share state.
process.env.PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS = "1"; // lets us see the service worker's own requests

import { chromium, expect, test, type BrowserContext, type Page, type Request, type Worker } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createTestServer, freePort, SETUP_CODE, type TestServer } from "./server.ts";

const ext = resolve(import.meta.dirname, "../..");
const SHOTS = join(ext, "e2e-shots");
const USER = { name: "e2e-user", password: "e2e-password-123" };

const FIXTURES: Record<string, string> = {
  "/article.html": `<!doctype html><title>Fixture article</title><meta name="description" content="A fixture page."><h1>Fixture article</h1><p id="sel">Selected sentence for the extension.</p><a id="lnk" href="/linked.html">Linked page</a><img id="img" alt="pic" src="/pic.png" width="40" height="40">`,
  "/offline.html": `<!doctype html><title>Offline fixture</title><p>Stashed while the server was down.</p>`,
  "/revoked.html": `<!doctype html><title>Revoked fixture</title><p>Stashed after revoke.</p>`,
  "/linked.html": `<!doctype html><title>Linked</title>`,
};
// 1x1 PNG
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");

let server: TestServer, fixtures: Server, fixtureOrigin: string, context: BrowserContext, sw: Worker, extId: string, userDir: string, buildDir: string;
let web: Page;
let settle = () => {};
const seen: { url: string; by: string }[] = []; // every http(s) request made by extension code

// A second name for the same server. A refused connect withdraws that origin's permission, so the admin-token check uses this alias and leaves the main origin granted.
const alias = () => server.origin.replace("127.0.0.1", "localhost");

const chromePath = () => {
  if (process.env.ELESTASH_E2E_CHROME) return process.env.ELESTASH_E2E_CHROME;
  const base = join(process.env.PLAYWRIGHT_BROWSERS_PATH ?? join(process.env.HOME ?? "", ".cache/ms-playwright"));
  const dir = existsSync(base) ? readdirSync(base).filter((d) => /^chromium-\d+$/.test(d)).sort().pop() : undefined;
  const p = dir && join(base, dir, "chrome-linux64/chrome");
  return p && existsSync(p) ? p : undefined; // else Playwright's own bundled Chromium
};

async function shoot(page: Page, name: string, target?: string) {
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.waitForTimeout(150);
    const path = join(SHOTS, `${name}-${scheme}.png`);
    if (target) await page.locator(target).first().screenshot({ path });
    else await page.screenshot({ path });
  }
  await page.emulateMedia({ colorScheme: null });
}

async function openExt(page: string, query = ""): Promise<Page> {
  const p = await context.newPage();
  await p.goto(`chrome-extension://${extId}/${page}${query}`);
  return p;
}

/** Popup as a tab. The popup reads the "active tab"; here that is the popup itself, so point it at the fixture tab instead. */
async function openPopup(fixture: Page): Promise<Page> {
  const tab = await sw.evaluate(async (url) => (await chrome.tabs.query({})).find((t) => t.url === url), fixture.url());
  expect(tab?.id, "fixture tab visible to the extension").toBeTruthy();
  const p = await context.newPage();
  await p.addInitScript((t) => { chrome.tabs.query = (async () => [t]) as never; }, { id: tab!.id, url: tab!.url, title: tab!.title });
  await p.setViewportSize({ width: 380, height: 760 });
  await p.goto(`chrome-extension://${extId}/popup.html`);
  return p;
}

const api = async (path: string, init?: { method?: string; data?: unknown }) => {
  const r = await context.request.fetch(server.origin + path, { method: init?.method ?? "GET", data: init?.data, headers: { Origin: server.origin } });
  expect(r.ok(), `${path} -> ${r.status()}`).toBeTruthy();
  return r.json();
};
type Item = { id: number; title: string; body: string; url?: string; source: string; meta: Record<string, any>; tags: any[] };
const items = async (): Promise<Item[]> => (await api("/api/v1/items?limit=100")).items;
const itemByUrl = async (frag: string, kind?: string) =>
  (await items()).filter((i) => JSON.stringify(i).includes(frag) && (!kind || i.meta?.browser?.type === kind));

async function pair(options: Page, serverUrl: string, code: string) {
  await options.getByLabel("Server URL").fill(serverUrl);
  await options.getByLabel("Pairing code").fill(code);
  await options.getByRole("button", { name: "Connect", exact: true }).click();
}

const stashFromPopup = async (popup: Page) => popup.getByRole("button", { name: /^Stash\s/ }).click();
const flush = (p: Page) => p.evaluate(() => chrome.runtime.sendMessage({ type: "queue-flush", force: true }));

test.beforeAll(async () => {
  // Docker mode builds the image inside start(); that took ~3 minutes on CI, well past the 90s default.
  test.setTimeout(300_000);
  const port = await freePort();
  server = createTestServer(port);
  const fport = await freePort();
  fixtureOrigin = `http://127.0.0.1:${fport}`;
  fixtures = createServer((req, res) => {
    const path = (req.url ?? "/").split("?")[0];
    if (path === "/pic.png") return void res.writeHead(200, { "Content-Type": "image/png" }).end(PNG);
    const html = FIXTURES[path];
    if (!html) return void res.writeHead(404).end();
    res.writeHead(200, { "Content-Type": "text/html" }).end(html);
  });
  await new Promise<void>((r) => fixtures.listen(fport, "127.0.0.1", r));

  // E2E build: pre-grants the test server and fixture origins. Copied out so the later production build in dist/ stays clean.
  execFileSync("npm", ["run", "build"], { cwd: ext, stdio: "inherit", env: { ...process.env, ELESTASH_E2E_ORIGIN: `${server.origin},${alias()},${fixtureOrigin}` } });
  buildDir = mkdtempSync(join(tmpdir(), "elestash-ext-"));
  cpSync(join(ext, "dist/chromium"), buildDir, { recursive: true });

  await server.start();
  userDir = mkdtempSync(join(tmpdir(), "elestash-profile-"));
  context = await chromium.launchPersistentContext(userDir, {
    executablePath: chromePath(), headless: false, viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2,
    args: ["--headless=new", `--disable-extensions-except=${buildDir}`, `--load-extension=${buildDir}`, "--no-sandbox"],
  });
  sw = context.serviceWorkers()[0] ?? (await context.waitForEvent("serviceworker"));
  extId = new URL(sw.url()).host;
  // On install the extension opens its options page itself. Let it finish loading so it cannot interrupt a later navigation.
  const autoOptions = () => context.pages().find((p) => p.url().startsWith(`chrome-extension://${extId}/options.html`));
  await expect.poll(autoOptions, { timeout: 30_000 }).toBeTruthy();
  await autoOptions()!.waitForLoadState("load");

  const track = (url: string, by: string) => { if (/^https?:/.test(url)) seen.push({ url, by }); };
  // A navigation request can be seen before its frame exists, and r.frame() then throws. Retry once the request has settled; if the frame is still gone, attribute it to the extension (conservative).
  const origin = `chrome-extension://${extId}`;
  const classify = (r: Request, final: boolean) => {
    let frameUrl: string | undefined;
    try { frameUrl = r.frame().url(); } catch { if (!final) return false; }
    if (frameUrl !== undefined) { if (frameUrl.startsWith(origin)) track(r.url(), "extension-page"); return true; }
    track(r.url(), "extension-page (frame unavailable)");
    return true;
  };
  const pending = new Set<Request>();
  settle = () => { for (const r of pending) if (classify(r, true)) pending.delete(r); };
  const retry = (r: Request) => { if (pending.has(r) && classify(r, false)) pending.delete(r); };
  context.on("request", (r) => {
    const w = r.serviceWorker();
    if (w?.url().startsWith(origin)) track(r.url(), "service-worker");
    else if (!classify(r, false)) pending.add(r);
  });
  context.on("requestfinished", retry);
  context.on("requestfailed", retry);
  mkdirSync(SHOTS, { recursive: true });
  for (const f of readdirSync(SHOTS)) rmSync(join(SHOTS, f));
});

test.afterAll(async () => {
  await context?.close().catch(() => {});
  await server?.dispose();
  await new Promise((r) => fixtures?.close(r));
  for (const d of [userDir, buildDir]) if (d) rmSync(d, { recursive: true, force: true });
});

test.describe.serial("Save to Elestash", () => {
  test("1. create user, pair with a pairing code from web settings", async () => {
    web = await context.newPage();
    await web.goto(server.origin);
    await web.getByLabel("Setup code").fill(SETUP_CODE);
    await web.getByLabel("Email or username").fill(USER.name);
    await web.getByLabel("Password", { exact: true }).fill(USER.password);
    await web.getByLabel("Confirm password").fill(USER.password);
    await web.getByRole("button", { name: "Create account" }).click();
    await web.getByRole("button", { name: "Close tour" }).click();
    await web.getByRole("button", { name: "Settings" }).first().click();
    await web.getByLabel("Device name").fill("E2E Chromium");
    await web.getByRole("button", { name: "Create pairing code" }).click();
    const code = (await web.getByLabel("Pairing code").textContent())!.trim();
    expect(code).toMatch(/^[A-Z0-9]{4}(-[A-Z0-9]{4})+$/);

    const options = await openExt("options.html");
    await expect(options.getByRole("heading", { name: "Connect Save to Elestash" })).toBeVisible();
    await shoot(options, "setup");
    await pair(options, server.origin, code);
    await expect(options.getByRole("heading", { name: "Connected" })).toBeVisible();
    await expect(options.getByText(USER.name)).toBeVisible();
    await expect(options.getByText("capture:write, tags:read")).toBeVisible();
    await shoot(options, "setup-connected");
    await options.close();

    await web.getByRole("button", { name: "Done" }).click();
    await expect(web.getByText("E2E Chromium").first()).toBeVisible();
    // A second, unused code so the screenshot shows a pairing code next to the connected browser.
    await web.getByLabel("Device name").fill("Spare browser");
    await web.getByRole("button", { name: "Create pairing code" }).click();
    await expect(web.getByLabel("Pairing code")).toBeVisible();
    await web.getByText("Connected browsers").scrollIntoViewIfNeeded();
    await shoot(web, "web-settings");
  });

  test("2. manual token: admin refused, limited token accepted", async () => {
    // Forget the pairing locally instead of clicking Disconnect: Disconnect also withdraws the pre-granted test host permission, and re-granting needs a native prompt.
    await sw.evaluate(() => chrome.storage.local.remove("connection"));
    const options = await openExt("options.html");
    await expect(options.getByRole("heading", { name: "Connect Save to Elestash" })).toBeVisible();

    const mk = (name: string, scopes: string[]) => api("/api/v1/auth/tokens", { method: "POST", data: { name, scopes } });
    const admin = await mk("e2e-admin", ["admin"]), limited = await mk("e2e-limited", ["capture:write", "tags:read"]);
    await options.getByText("Use a manual API token instead").click();

    await options.getByLabel("Server URL").fill(alias());
    await options.getByLabel("API token").fill(admin.token);
    await options.getByRole("button", { name: "Connect with token" }).click();
    await expect(options.getByRole("alert")).toContainText("admin access");
    await expect(options.getByRole("heading", { name: "Connected" })).toHaveCount(0);

    await options.getByLabel("Server URL").fill(server.origin);
    await options.getByLabel("API token").fill(limited.token);
    await options.getByRole("button", { name: "Connect with token" }).click();
    await expect(options.getByRole("heading", { name: "Connected" })).toBeVisible();
    await expect(options.getByText("capture:write, tags:read")).toBeVisible();
    await options.close();
  });

  test("3. stash a page with note and tags, open it in Elestash", async () => {
    const page = await context.newPage();
    await page.goto(`${fixtureOrigin}/article.html`);
    const popup = await openPopup(page);
    await expect(popup.getByLabel("Title")).toHaveValue("Fixture article");
    await popup.getByLabel("Note").fill("note from e2e");
    for (const t of ["e2e", "browser-test"]) { await popup.getByLabel("Tags").fill(t); await popup.getByLabel("Tags").press("Enter"); }
    await shoot(popup, "popup-page", ".popup");
    await stashFromPopup(popup);
    await expect(popup.getByRole("status")).toHaveText("Stashed to Elestash");
    await shoot(popup, "popup-stashed", ".popup");

    const [it] = await itemByUrl("article.html", "page");
    expect(it, "item stored").toBeTruthy();
    expect(it.source).toBe("browser");
    expect(it.meta.browser).toBeTruthy();
    expect(JSON.stringify(it)).toContain("note from e2e");
    expect(it.tags.map((t: any) => t.name ?? t)).toEqual(expect.arrayContaining(["e2e", "browser-test"]));

    await web.goto(`${server.origin}/?open=${it.id}`);
    await expect(web.getByRole("dialog", { name: "Item details" })).toBeVisible();
    await popup.close();
    await page.close();
  });

  test("4. stash a selection, a link and an image", async () => {
    const page = await context.newPage();
    await page.goto(`${fixtureOrigin}/article.html`);
    await page.evaluate(() => { const r = document.createRange(); r.selectNodeContents(document.getElementById("sel")!); const s = getSelection()!; s.removeAllRanges(); s.addRange(r); });
    const popup = await openPopup(page);
    await expect(popup.getByRole("radio", { name: "Stash selection" })).toHaveAttribute("aria-checked", "true");
    await stashFromPopup(popup);
    await expect(popup.getByRole("status")).toHaveText("Stashed to Elestash");
    await expect.poll(async () => (await itemByUrl("article.html", "selection")).length).toBe(1);
    expect(JSON.stringify((await itemByUrl("article.html", "selection"))[0])).toContain("Selected sentence for the extension.");
    await popup.close();

    // Native context menus can't be clicked; fire the same menu event the browser would.
    const tab = await sw.evaluate(async (url) => (await chrome.tabs.query({})).find((t) => t.url === url), page.url());
    const click = (info: object) => sw.evaluate(([i, t]) => (chrome.contextMenus.onClicked as any).dispatch(i, t), [{ ...info, pageUrl: page.url() }, tab] as const);
    await click({ menuItemId: "stash-link", linkUrl: `${fixtureOrigin}/linked.html`, linkText: "Linked page" });
    await click({ menuItemId: "stash-image", srcUrl: `${fixtureOrigin}/pic.png` });
    await expect.poll(async () => (await itemByUrl("linked.html", "link")).length).toBe(1);
    // Server SSRF protection refuses localhost, so the image arrives as a link with a needs-media tag; either way it is one browser item.
    await expect.poll(async () => (await itemByUrl("pic.png")).length).toBe(1);
    expect((await itemByUrl("pic.png"))[0].source).toBe("browser");
    await page.close();
  });

  test("5. offline queue: exactly one item after the server returns", async () => {
    const page = await context.newPage();
    await page.goto(`${fixtureOrigin}/offline.html`);
    await server.stop();
    const popup = await openPopup(page);
    await stashFromPopup(popup);
    await expect(popup.getByRole("status")).toHaveText("Stashed to Elestash");
    await expect(popup.getByText("Stashed on this device. Elestash will send it when your server is available.")).toBeVisible();
    await popup.close();

    const again = await openPopup(page);
    await expect(again.getByText("Waiting on this device (1)")).toBeVisible();
    await shoot(again, "popup-offline", ".popup");

    await server.start();
    await flush(again);
    await expect.poll(async () => (await itemByUrl("offline.html")).length, { timeout: 30_000 }).toBe(1);
    await flush(again); // a second retry must not duplicate
    await again.waitForTimeout(1000);
    expect(await itemByUrl("offline.html")).toHaveLength(1);
    await again.close();
    await page.close();
  });

  test("6. revoked token pauses the queue and shows Reconnect", async () => {
    const list = (await api("/api/v1/auth/tokens")).tokens as { id: number; name: string }[];
    await api(`/api/v1/auth/tokens/${list.find((t) => t.name === "e2e-limited")!.id}`, { method: "DELETE" });

    const page = await context.newPage();
    await page.goto(`${fixtureOrigin}/revoked.html`);
    const popup = await openPopup(page);
    await stashFromPopup(popup);
    await expect(popup.getByRole("heading", { name: "Reconnect to Elestash" })).toBeVisible();
    await shoot(popup, "popup-reconnect", ".popup");
    const state = await popup.evaluate(() => chrome.runtime.sendMessage({ type: "queue-state" }));
    expect(state.authPaused).toBe(true);
    expect(state.items).toHaveLength(1);
    expect(await itemByUrl("revoked.html")).toHaveLength(0);
    await popup.close();
    await page.close();
  });

  test("7. disconnect clears local storage", async () => {
    const options = await openExt("options.html");
    await options.getByRole("button", { name: "Disconnect" }).click();
    await options.getByRole("button", { name: "Delete queued items and disconnect" }).click();
    await expect(options.getByRole("heading", { name: "Connect Save to Elestash" })).toBeVisible();
    const local = await sw.evaluate(() => chrome.storage.local.get(null));
    for (const k of ["connection", "tags", "frequentTags", "recent", "queueMeta"]) expect(local, k).not.toHaveProperty(k);
    expect(JSON.stringify(local)).not.toContain("cap_");
    const queued = await sw.evaluate(() => new Promise<number>((res, rej) => {
      const r = indexedDB.open("elestash-queue", 1);
      r.onsuccess = () => { const q = r.result.transaction("captures").objectStore("captures").count(); q.onsuccess = () => res(q.result); q.onerror = () => rej(q.error); };
      r.onerror = () => rej(r.error);
    }));
    expect(queued).toBe(0);
    await options.close();
  });

  test("8. network privacy: the extension only ever contacts the Elestash server", async () => {
    settle();
    expect(seen.length, "extension requests were observed").toBeGreaterThan(0);
    expect(seen.some((s) => s.by === "service-worker"), "service worker requests were observed").toBeTruthy();
    const configured = new Set([server.origin, alias()]); // the two addresses the tests configured (test 2)
    const foreign = seen.filter((s) => !configured.has(new URL(s.url).origin));
    expect(foreign, `unexpected destinations: ${foreign.map((f) => f.url).join(", ")}`).toEqual([]);
  });
});
