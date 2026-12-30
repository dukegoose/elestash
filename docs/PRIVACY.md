# Privacy policy — Save to Elestash browser extension

_Last updated: 2026-12-29. Applies to the Save to Elestash extension for Chrome, Edge, Brave and Firefox._

## Summary
Save to Elestash saves web content to **your own self-hosted Elestash server**, only when you ask. The developers receive nothing: there is no analytics, telemetry, crash reporting, advertising, cloud relay or remote code.

## Single purpose
Let a user save the current page, a selection, a link or an image, with an optional note and tags, to their own Elestash server.

## What is handled, and where it goes
When you click Stash, use the shortcut, or pick a right-click item, the extension sends to the server address **you entered** (and no other):
- the page URL and title, and basic page metadata (description, author, site name, language, canonical URL);
- selected text, link or image URL, your note, tags and options;
- your access token (authentication information), in an `Authorization` header.

It also asks your server for your tag names for suggestions. Nothing is sent without a user action; there is no background page reading, no browsing-history collection, and no content scripts. Your server then stores it under your account. By default your server may fetch the saved public page (link preview) or image directly from the original site, without your browser cookies; you can disable this per capture (*Skip link preview*) or server-wide. Separately, your Elestash server checks once a day for a newer Elestash version by downloading one public version file from GitHub, sending nothing about you or your server (server setting `ELESTASH_UPDATE_CHECK=false` turns it off); the extension itself does not do this. If you enable an AI provider in Elestash, Elestash's own AI settings apply (*Local only* keeps an item away from it). Data is not sold, shared with third parties by the extension, or used for creditworthiness, lending or advertising. Use of data complies with the Chrome Web Store Limited Use requirements.

## Permissions
| Permission | Why |
|---|---|
| `activeTab` | Temporary access to the current tab after you click the icon, press the shortcut or use the menu. |
| `scripting` | Run one small function at capture time to read page metadata and the selection. No persistent scripts. |
| `contextMenus` | Right-click stash actions for pages, selections, links and images. |
| `storage` | Keep your connection, token, preferences, tag cache and recent items on this device. |
| `alarms` | Retry the offline queue after the background process sleeps. |
| Optional host permissions (`http://*/*`, `https://*/*`) | Your server's address is unknown when the extension is published. At connect time only the single scheme, host and port you typed is requested. Nothing is granted at install. |

No `tabs`, `cookies`, `history`, `webRequest`, `downloads`, clipboard, notifications or unlimited-storage permissions. The extension is disabled in private windows and requests use no cookies and never follow redirects.

## Local storage and removal
Stored on your device only: server address, token, username, preferences, cached tags, recent saves, and queued captures (in IndexedDB) until delivered or deleted. The token is kept in `storage.local` (never synced) and is not hardware-encrypted. **Disconnect** revokes the token and deletes all of this; uninstalling also removes it. Tokens can be revoked at any time in Elestash Settings → Browser extension.

## Store data disclosures
- **Chrome Web Store:** website content (page text/selection, URLs), web history or browsing activity as saved URLs, authentication information (token), and personal content (your notes) — all sent only to the user's own server, only on user action.
- **Firefox AMO** (`data_collection_permissions.required`): `authenticationInfo`, `browsingActivity`, `websiteContent`.
- **Edge Add-ons:** same as Chrome.

The extension's source is public: https://github.com/dukegoose/elestash (folder `extension/`). Questions: open an issue in that repository.

## Your data on your Elestash server
These points concern the Elestash server itself, which you or your administrator run; the developers still receive nothing.
- **Export**: any user can download their whole library (items, notes as Markdown, original files, reminders, preferences) as a ZIP. It needs a browser session and the password (plus a two-factor code if enabled). The ZIP is built in a private temporary folder, downloadable once and deleted after 10 minutes or at server start. It contains no passwords, sessions, tokens or connector secrets.
- **Sign out everywhere**: ends all web sessions, optionally also API tokens, extension connections and push notifications. Email, Telegram and Slack saving connections stay until the account is deleted or the link is removed.
- **Two-factor sign-in**: the authenticator secret is stored encrypted with the server's secret key; recovery codes are stored only as hashes. A backup without that key cannot decrypt secrets.
- **Account deletion**: a user can permanently delete their own account (administrators cannot in this release). Items, Trash, files, search and embedding data, reminders, push subscriptions, tokens, sessions, two-factor data and chat/email links are removed immediately.
- **Backups**: server backups made before a deletion still contain that data until the backup is deleted. Treat backups as private and remove old ones.
- **Image text recognition and PDF previews**: both run locally on your Elestash server, including for items marked **Local only**, which are still never sent to external AI. Recognized text and previews stay on your server, and are deleted when the item is permanently deleted or the account is deleted (Trash keeps them so restore works).
