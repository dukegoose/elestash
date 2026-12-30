# Save to Elestash — browser extension

Manifest V3 extension (Chrome, Edge, Brave, Firefox) that stashes pages, selections, links and images to your own Elestash server. User guide: [`docs/BROWSER_EXTENSION.md`](../docs/BROWSER_EXTENSION.md). Privacy policy: [`docs/PRIVACY.md`](../docs/PRIVACY.md).

## Remote access headers

For servers behind an access gateway, the setup page has an optional, collapsed **Remote access headers** section (disabled unless used). Up to 5 headers; a **Cloudflare Access** preset fills in `CF-Access-Client-Id` and `CF-Access-Client-Secret`. Headers are HTTPS-only, bound to the exact server origin (never sent to other hosts or captured pages), and stored in `storage.local` with the token. On a connected extension, **Replace** or **Remove** them without pairing again. See [`docs/REMOTE_ACCESS.md`](../docs/REMOTE_ACCESS.md).

## Development

Requires Node 22+.

```bash
cd extension
npm ci
npm run typecheck          # tsc --noEmit
npm test                   # Vitest unit tests
npm run build              # dist/chromium and dist/firefox (unpacked)
npm run package            # dist/save-to-elestash-{chromium,firefox}-<version>.zip
npm run lint:firefox       # web-ext lint --source-dir dist/firefox
npm run dev                # rebuild on change (re-run build-manifest after the first build)
```

Production builds must not set `ELESTASH_E2E_ORIGIN` (it adds host permissions for tests only). Build and package last, after any E2E run.

## End-to-end tests (Playwright, Chromium)

`npm run test:e2e` builds an E2E copy of the extension, starts a disposable Elestash server with a fresh data directory, loads the extension in a persistent headless Chromium profile, and runs `tests/e2e/extension.spec.ts`. It also writes light and dark screenshots to `extension/e2e-shots/` (git-ignored).

- **Local mode (default):** runs `../.venv/bin/python -m backend.main` on a free localhost port with a temp `ELESTASH_DATA_DIR`. Needs the repo's Python venv (`uv sync`) and `frontend/dist` (`cd frontend && npm ci && npm run build`).
- **Docker mode:** `ELESTASH_E2E_USE_DOCKER=1 npm run test:e2e` builds the image from the repo root and runs a throwaway container with SQLite and a new volume. CI uses this mode.
- **Browser:** uses the newest Chromium in the Playwright cache (`~/.cache/ms-playwright`). Set `ELESTASH_E2E_CHROME=/path/to/chrome` to override. Install one with `npx playwright install chromium`.

The suite asserts that the extension never contacts any host except the configured Elestash server. Native context menus and permission prompts can't be automated; the menu handler is fired through the service worker and the E2E build pre-grants its test origins.

## Install a build manually

**Chrome, Edge, Brave:** unzip the Chromium ZIP, open `chrome://extensions`, turn on Developer mode, choose **Load unpacked**, and select the folder. Stable Chrome does not permanently install arbitrary CRX/ZIP files outside its store.

**Firefox:** standard Firefox only runs signed add-ons. Open `about:debugging#/runtime/this-firefox`, **Load Temporary Add-on**, and pick `manifest.json` from the Firefox build; it is removed when Firefox closes. Firefox Developer Edition, Nightly and ESR can keep unsigned add-ons if you set `xpinstall.signatures.required` to `false`. For everyday use install from AMO when listed. To try it live: `npx web-ext run --source-dir dist/firefox`.
