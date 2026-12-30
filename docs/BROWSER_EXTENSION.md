# Save to Elestash browser extension

Stash the page you are on, selected text, a link or an image to your own Elestash server. It runs only when you ask, and sends data only to your server. Needs an Elestash version with the browser extension API (Settings → Browser extension is present).

## Install

[Download the browser extension](https://github.com/dukegoose/elestash/releases) from GitHub Releases and unzip the ZIP for your browser. You can verify downloads against `SHA256SUMS.txt` on the same release.

**Chrome, Edge, Brave:**
1. Download `save-to-elestash-chromium-<version>.zip` and unzip it to a folder.
2. Open `chrome://extensions` and turn on **Developer mode**.
3. Choose **Load unpacked** and select the unzipped folder containing `manifest.json`.

Stable Chrome does not permanently install arbitrary CRX/ZIP files outside its store.

**Firefox:**
1. Download `save-to-elestash-firefox-<version>.zip` and unzip it to a folder.
2. Open `about:debugging#/runtime/this-firefox` and choose **Load Temporary Add-on**.
3. Select `manifest.json` from the unzipped Firefox build.

The temporary Firefox add-on is removed when Firefox closes. Standard Firefox only runs signed add-ons permanently. Firefox Developer Edition, Nightly and ESR can keep unsigned add-ons if you set `xpinstall.signatures.required` to `false`. For everyday use install from AMO when listed.

To build the extension yourself, see [extension/README.md](../extension/README.md).

## Connect

**Pairing code (recommended).**
1. Install the extension; the setup page opens.
2. In Elestash, sign in, go to **Settings → Browser extension**, name the device (for example "Work laptop Firefox") and click **Create pairing code**. Default permissions are `capture:write` and `tags:read`.
3. In the extension setup page enter your server address (for example `https://stash.example.com` or `http://192.168.1.10:27246`) and the code, then **Connect**. The browser asks permission to reach that one server.

Codes work once and expire after 10 minutes. The token the extension receives expires after 365 days. Each browser has its own token, listed under **Connected browsers**.

**Manual API token.** In Settings → API Tokens create a token with only `capture:write` and `tags:read`, then paste it under *Use a manual API token instead*. Tokens with `admin` access are refused. A token with only `capture:write` can stash but cannot load tag suggestions.

### HTTPS and LAN HTTP
Use HTTPS when you can. Plain `http://` to a LAN address is allowed after you tick an acknowledgement: anyone on that network can read your token and what you stash. `http://localhost` and loopback addresses need no warning. Include `https://` or `http://`; the extension never guesses, never falls back from HTTPS to HTTP, never follows redirects, and never bypasses certificate errors (for a private CA, install the CA on the device).

### Reverse proxies and access gateways
A normal reverse proxy that forwards to Elestash works. The extension sends a Bearer token and no cookies, so an interactive gateway (such as a Cloudflare Access login page) answers with a login page or redirect and the extension reports that a gateway answered. Options: reach the server over Tailscale or another private network, or give the extension's requests a dedicated gateway policy (for example a service-token or path-bypass rule for `/api/v1/extension/*`). Enter the final server address, not one that redirects.

For gateways that accept a header-based credential (such as a Cloudflare Access service token), open **Remote access headers (optional)** on the setup page, add the headers (the **Cloudflare Access** preset fills in the names) and then pair. Headers work over HTTPS only, are sent only to your configured server's exact origin, and can be changed with **Replace** or deleted with **Remove** without pairing again. Full setups (Tailscale, Caddy/nginx, Cloudflare Tunnel) are in the [remote access guide](REMOTE_ACCESS.md).

## Stash

- **Toolbar button or `Alt+Shift+E`:** opens the popup with title, URL, note, tags, *Local only* and *Skip link preview*. Stash with the button or `Ctrl+Enter` (`Cmd+Enter` on Mac). If text is selected, choose **Stash page** or **Stash selection**.
- **Right-click menu:** *Stash selection / link / image / page in Elestash* stashes immediately with your default tags (or opens a note window; set it in extension settings). The toolbar badge shows ✓, the waiting count, or `!`.
- **`stash-immediately` shortcut:** unassigned by default; set it at `chrome://extensions/shortcuts` (Firefox: Add-ons Manager → gear → Manage Extension Shortcuts). Stashes the selection, or else the page.
- Images are downloaded by your server; if that fails the image is stashed as a link tagged `needs-media`. Selections skip the server's link preview.
- Items appear with source "browser". **Open in Elestash** opens the item directly.

Browser pages, local files, extension stores and built-in PDF viewers can't be read; the extension says so.

## Offline queue
Every stash is written to the device first, then sent. If your server is unreachable the popup says it was stashed on this device, the badge shows the count, and it retries automatically with backoff (and on **Retry now**). Retries reuse one idempotency key, so a capture is never created twice. The queue holds up to 100 captures or 50 MB. Rejected items show *Not sent* with **Edit as new** or **Delete**.

## Disconnect and revoke
**Disconnect** (extension settings) revokes this browser's token, then deletes the token, cached tags, recent items, queue and server permission from the device. If captures are still queued you choose to send them or delete them first. If your server is offline, revoke the token yourself in **Settings → Browser extension → Disconnect**. Switching servers requires disconnecting first. If a token expires or is revoked the popup shows **Reconnect**; queued captures are kept for the same server and account.

## Troubleshooting
| Message | Fix |
|---|---|
| Could not reach your server | Check the address and port, network, and that the server is running. |
| Does not support the browser extension | Update Elestash. |
| Redirected the request | Enter the final address (usually `https://`). |
| A login page or proxy answered | See access gateways above. |
| Token has admin access | Create a token with only `capture:write` and `tags:read`. |
| Permission no longer granted | Reconnect and accept the permission prompt. |
| Invalid or expired code | Make a new code; too many wrong tries are temporarily blocked. |

The extension is disabled in private windows. Extension storage is not an encrypted vault; don't use a shared browser profile for private captures.
