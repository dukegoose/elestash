# Changelog

All notable changes to Elestash are listed here, newest first. The project version is `0.6.5` (see `pyproject.toml`). The browser extension has its own version, `0.10.1`.

## Unreleased

## 0.6.5 - 2027-01-01

- **Fix: search showed notes that did not match**: searching a word or a hashtag put the matches first but still listed every other note below them, because the meaning (semantic) search accepted almost any note. Now a keyword match is a real filter: only notes containing the word are listed, ranked best first, and meaning search only re-orders them. Meaning-only results (no shared words) appear only when no note contains the word and the match is very close, so "travel paperwork" still finds a passport note but unrelated notes stay hidden. `#tag` in the search box is now an exact tag filter (any words beside it narrow it further), and a search with no match shows "Nothing matches that search." Date, pinned and tag filters still apply, and clearing the search brings back the full list.
- **Exact phrases and AND / OR / NOT in search**: put words in quotes to find an exact phrase (`"hay delivery"`, case-insensitive, in note text, titles, checklists, recognized text, transcripts and extracted text), and combine terms with `AND`, `OR` and `NOT` (uppercase only) or a `-` prefix (`invoice -paid`, `-#finance`). Words next to each other mean AND once a search uses quotes or operators. `#tags` work inside the expression (`#finance OR #barn`), and parentheses group terms (`(hay OR straw) -#finance`; NOT binds tighter than AND, AND tighter than OR). Every result must satisfy the expression: meaning search only re-orders the matches and never adds a note that fails it, and a search made only of NOT terms lists the notes that do not match. Date, pinned, tag, All items, archive and Trash filters still apply, and a date phrase inside quotes is searched as text instead of becoming a filter. Lowercase `and`, `or`, `not` stay ordinary words, and searches without quotes or operators behave exactly as before. A dangling operator, empty `""` or unbalanced quote is ignored instead of causing an error, and search text is never passed to FTS5 as query syntax. A new **?** button beside the search box shows these tips on desktop and phone, in light and dark themes. Phrase matching ignores case for English letters only.

## 0.6.4 - 2026-12-30

- **Fix: image text lost on photos of a page on a dark background**: a light page photographed on a dark surface (for example a recipe card on a counter) lost the first characters of many lines, because Tesseract's global threshold was pulled down by the background. Elestash now detects such photos with a cheap check on a small grayscale copy and reads them with a local threshold in single-column mode; if that pass fails or finds nothing, the usual settings run within the same time limit. Other images, including screenshots, are read as before. The stored photo is never changed or cropped.
- **One-time refresh of existing image text**: after the upgrade, finished image text is redone once for existing photos that match the check, newest first, behind new uploads, one at a time. It replaces only the recognized text (search and meaning search update), keeps the old text if the new pass fails or finds nothing, and skips Trash, expired items, PDFs, failed or skipped images and people who turned OCR off. It does not run when `ELESTASH_OCR_BACKFILL=false`. Progress is kept in the database so a restart resumes it. No new setting.

## 0.6.3 - 2026-12-30

- **Fix: update notice that never clears**: if `/sw.js` reaches the browser with different bytes each time while the build is the same, the browser keeps installing a waiting worker, so "A new version of Elestash is ready" stayed on screen and **Check for updates** said a new version was ready even on the latest version. Elestash now compares the waiting worker's build with the active worker's build and only announces a real new build. If the same build is still waiting after **Reload**, the notice is not shown again for it.

## 0.6.2 - 2026-12-30

- **Fix: update notice stuck after Reload**: **Reload** on the "new version is ready" notice now always ends on the new version, even when another tab already took the update or the browser never signals the switch (it reloads after about 2.5 s). Other open tabs keep a working notice instead of a dead one, and **Check for updates** only says a new version is ready when one is actually waiting.
- **Stash count and storage in Settings**: **Settings → Your data** now shows how many stashes you have (Archived included, Trash excluded) and about how much storage they use (original files, PDF previews, stored text and embeddings; Trash included, with its share shown). New `GET /api/v1/usage` endpoint (`read` scope, own data only, never cached). Display only: no quotas, no schema change.

## 0.6.1 - 2026-12-29

- **Backend security**: replaced `BaseHTTPMiddleware` with a pure-ASGI security-headers and request-body size limit middleware (enforcing `max_upload_mb + 5` MiB on chunked uploads too); auto-enabled `Secure` session cookies and HSTS on HTTPS requests (direct or via trusted-proxy `X-Forwarded-Proto`); capped concurrent Argon2id password verifications, closed login rate-limit races, normalized IPv6 rate-limit keys to `/64`, and preserved active lockouts during eviction; redacted Telegram bot tokens from error logs; added per-user rate limiting (20 / 5 min) and a 60 s timeout on `/api/v1/ai/ask`.
- **Backend performance & reliability**: incremental in-place embedding cache updates with a 16-user LRU cap and mixed-dimension safety when `ELESTASH_EMBED_MODEL` changes; moved password hashing out of `repo.lock` and streamed idempotency SHA-256 in 1 MiB chunks; deterministic IPv4-first multi-IP fallback and total transfer deadline in `safe_fetch`/`safe_post`; bounded search query length (500 chars) and FTS5 prefix tokens (16); daily digests are marked sent only after at least one delivery channel succeeds.
- **Frontend PWA**: smart 4 s polling for pending/processing items only; `React.lazy` code splitting for secondary views, O(1) `Set` selection lookup, and CSS `content-visibility` on feed cards; `safeHref` applied to card links; atomic IndexedDB updates preventing resurrect-on-delete races, fast `count()` check, HTTP 408/425 transient retry, non-blocking service-worker precaching, and Lightbox accessibility/Escape fixes.
- **Browser extension 0.10.1**: disconnecting now clears saved drafts and `lastCapture`; account-mismatch reconnects best-effort revoke the newly minted token; atomic queue failure updates and chained forced flushes; release builds omit the `-dev` version suffix.
- **Docker & CI**: pinned all GitHub Actions to full commit SHAs with concurrency and timeouts; split the extension release workflow into read-only build and write-scoped publish jobs with sanitized manual-upload inputs; added `init: true`, `cap_drop: [ALL]`, and `security_opt: [no-new-privileges:true]` to Docker Compose files.

## 0.6.0 - 2026-12-29

- **PWA improvements**: Settings → General has **Install app** (Chrome/Edge button, numbered iPhone/iPad steps, Installed state, plain-HTTP note) and **Installed version** with **Check for updates**. Manifest shortcuts **Stash a note** and **Search**. A verified per-build app shell, cache headers, and a full-width notice when a new version is ready (**Reload** / **Later**, with an unsaved-changes warning; nothing reloads automatically). A marigold notice when a gateway sign-in (e.g. Cloudflare Access) has expired. Back navigation closes sheets and drawers, and asks before discarding a draft. Shared text waits for you in the composer. Clicking a reminder notification opens Reminders. Lock-screen alerts explain plain HTTP, iPhone/iPad browser tabs, blocked, unsupported and needs-enabling-again states.
- **Push on sign-out**: signing out explicitly disconnects push for this device; cached app files and shared content are cleared on sign-out and account deletion.

## 0.5.0 - 2026-12-29

- **Browser extension 0.10.0: remote access headers**: optional custom headers (up to 5, with a **Cloudflare Access** preset for `CF-Access-Client-Id` / `CF-Access-Client-Secret`) let the extension pass through an access gateway. HTTPS only, bound to the exact server origin, stored in extension `storage.local`, never in queued captures. **Replace** or **Remove** them on a connected extension without pairing again. New guide: [Remote access](docs/REMOTE_ACCESS.md) (Tailscale, Caddy/nginx, Cloudflare Tunnel + Access, troubleshooting).
- **Offline capture in the web app and PWA**: notes and photos stashed while Elestash is unreachable are saved in this browser (up to 100 captures or 50 MB), then sent automatically when the server returns: on open, return to the tab, `online`, with backoff, or **Retry now**. A **N waiting** pill opens a **Waiting to send** panel. Reminders, voice memos and non-image files stay online-only. Expired captures can keep no expiration, get a new one or be discarded; rejected or over-90-day captures can be copied or deleted. Sign-out (and Sign out everywhere) offers to keep or delete unsent captures; account deletion removes them. Waiting captures are stored unencrypted in the browser. See [PRIVACY](docs/PRIVACY.md).
- **Reopen offline (HTTPS or localhost)**: `sw.js` now caches the public app shell only (never API, media or library data), keeps push notifications, and updates without `skipWaiting` or `clients.claim`. If the server is unreachable and a user was signed in, a limited capture screen opens. Plain HTTP can only queue in an already open tab. Settings → General shows which applies.
- **API**: `Idempotency-Key` on `POST /api/v1/capture` and `/api/v1/items` (replay returns the original item; 409 if the content differs; kept 90 days), `X-Elestash-User-Id` / `X-Elestash-Instance-Id` checks, and `server_instance_id` / `offline_capture` on `GET /api/v1/auth/me`. Schema version 15 (`web_captures`).
- **Fixed**: the composer's "Expires" button now has a rounded pill highlight that fully contains its label on hover, focus, and while the picker is open (desktop and mobile).

## 0.4.0 - 2026-12-29

### Image text search and PDF previews
- **Image text search (OCR)**: text in JPEG, PNG and WebP images is recognized locally with Tesseract and added to search. The item drawer shows it in a collapsed **Recognized text** section; your own note is unchanged. Existing images are processed in the background, newest first (disable with `ELESTASH_OCR_BACKFILL=false`). Settings → **Recognize text in images** (on by default) stops new recognition and backfill for your account; text already recognized stays searchable unless the item is deleted. Server switches: `ELESTASH_OCR`, `ELESTASH_OCR_LANGS`.
- **PDF first-page previews**: cards show a page-1 preview above the file name, rendered locally with pypdfium2. Turn off with `ELESTASH_PDF_PREVIEWS=false`. API: `GET /api/v1/media/{asset_id}/preview`. With `sync=true`, OCR and previews are still queued asynchronously.
- Upgrading runs a schema migration (version 14). Previews are deleted when an item is permanently deleted or the account is removed. The Docker image now includes Tesseract.

### Data ownership and account safety
- **Full library export**: Settings → Your data downloads one ZIP with `library.json`, a Markdown file per item, and the original files; optionally includes Trash. Needs your password (and two-factor code). API: `POST /api/v1/export`, then `GET /api/v1/export/{id}` (single use, expires after 10 minutes).
- **Sign out everywhere**: ends all web sessions, optionally also revokes API tokens, extensions and push subscriptions. Email, Telegram and Slack saving connections are unaffected. API: `POST /api/v1/auth/logout-all`.
- **Two-factor sign-in** (optional TOTP, 8 recovery codes): `POST /api/v1/auth/login/totp` and `/api/v1/auth/totp/*`. Secrets are encrypted with the server secret key, so backups must keep it. The administrator can **Reset 2FA** for a user; for the administrator run `docker exec <container> python -m backend.reset_totp <username>`. Upgrading adds three tables after the usual pre-migration backup; nobody has two-factor on by default.
- **Permanent account deletion**: Settings → Delete account (non-administrators) removes the whole library, files, sessions, tokens, reminders, chat/email mappings and chat follow-up keys at once. Older server backups keep the data until removed. API: `DELETE /api/v1/auth/account`. Administrators cannot delete themselves in this release. Removing a user now also clears their `last:<id>:<source>` chat keys, and late background work can no longer recreate data for a removed user.

### First-run setup protection
- A fresh install now requires a one-time setup code to create the administrator account, so someone who reaches the page first cannot take it. Elestash prints a random code in the container log at startup (`docker logs elestash`; in Portainer, Containers → elestash → Logs). A restart before setup finishes prints a new code.
- Automated installs can set `ELESTASH_SETUP_CODE` (12 to 256 characters). It is never logged. There is no option to turn the check off.
- The setup screen has a new "Setup code" field. Wrong codes get `403`; 5 wrong attempts per 5 minutes per client address get `429`. The code is held in memory only and stops working once the administrator exists.
- API: `POST /api/v1/auth/setup` now requires `setup_code`. `GET /api/v1/auth/setup-status` and login are unchanged.
- Existing installs: no action needed, no code is generated, and no migration runs.

### Note expiration dates
- Any item (note, link, checklist, image, voice note, video or file) can have an optional expiration date. Nothing expires by default. At the end of the chosen day in your saved timezone, the item moves to Trash and stays recoverable for the usual 30 days; it is never deleted permanently on that day. Only that item is affected, not linked items.
- Set it from the new **Expires** hourglass beside the reminder button in the composer (Tomorrow, In 1 week, In 1 month, or a date) and from the **Expires** row in an open item; **Never** removes it. Cards show a small hourglass and date, in the accent color during the final 24 hours. There are no warning notifications yet.
- Restoring an expired item keeps it permanently. A date that passes while an item is already in Trash is dropped on restore (also for bulk undo). Reminders for items in Trash no longer fire.
- API: `expires_at` (date `YYYY-MM-DD` or ISO timestamp with offset; `null` clears on `PATCH`) on `POST /api/v1/capture`, `POST /api/v1/items` and `PATCH /api/v1/items/{id}`; item responses include it in UTC. Invalid, offset-less or past values get `422`.
- Upgrading: schema version 12 adds a nullable `items.expires_at` column and an index, after the usual pre-migration backup. Existing items are unchanged. The browser extension, email and chat capture do not set expirations in this version.

## 0.3.2 - 2026-12-29

### Linked items on cards
- Cards that have linked items show a link icon in the tag row (even with no tags). Clicking it shows only the linked items, with a "Linked to: ..." chip to clear the filter. The logo, All Items and the other sidebar entries also clear it.
- API: items in `GET /api/v1/items` now include `link_count`, and `linked_to=<item id>` filters the list to items linked to that item (archived ones included, trashed ones excluded).

### Update notice
- Administrators see an "update available" button beside the logo when a newer version exists on `main`. Click it to open the changelog; hover or focus shows the new and current versions.
- The server checks once a day and shortly after startup by fetching one public file (`backend/__init__.py` on GitHub, capped at 4 KB, no redirects). No cookies, identifiers or version information are sent, and failures are silent. Set `ELESTASH_UPDATE_CHECK=false` to disable it; no request is made then.
- New administrator-only endpoint `GET /api/v1/update` returns the cached result and never makes a request itself.

### All Items menu
- The "All Items" entry above Pinned (sidebar and mobile menu) now returns to the main view like the logo, clearing search and filters and closing any open item. It is no longer highlighted while viewing a page.

## 0.3.1 - 2026-12-29

### Logo returns to the main view
- Clicking the Elestash logo (desktop sidebar, or the mark at top left on mobile) goes back to the main items view from Settings or anywhere else. It also closes any open item and clears search and filters.

### Dependency updates
- Docker and CI now use Python 3.14 and Node 26. Python 3.13 or later remains supported.
- Updated the GitHub Actions used to build, test, and publish the app and browser extension.

### Item list refresh and push response limit
- Fixed: the item list refresh failed once more than 200 items were loaded. It now refetches in pages of up to 200.
- Web Push responses are no longer read past the size cap; reading stops once the limit is reached.

### Extension links in Settings
- Settings → Browser extension has **Download extension** and **Install steps** links above the pairing code controls.

### Version in the sidebar
- The desktop sidebar shows the app version (for example `v0.3.1`) next to the logo.

### Restyled cards with a quiet footer
- Note cards and the note drawer no longer show titles. Other item types show a title only when it adds information, such as a link preview title or an email subject.
- Cards put content first, followed by a quiet footer with tags, date, source and status.
- Card actions are in one **More actions** menu: Move up, Move down, Pin, Mark done, Archive and Move to Trash (Restore and Delete forever in Trash).
- Items other than notes have an optional title in the item drawer, with **Add title** and **Remove title**.
- Compact and Board cards show a content preview (text, checklist progress, thumbnail or link preview) instead of a title.
- Fixed: Undo after moving an item to Trash now brings the card back right away.
- Updated README screenshots.

### Browser extension download and installation documentation
- Documented downloading the browser extension from GitHub Releases and installing it manually.
- Fixed a timing problem in the browser extension end-to-end test that waits for the options page.

## 0.3.0 - 2026-12-29

### Set the app version to 0.3.0
- The app version is now 0.3.0 across the backend, frontend and documentation.

### Reorganized the README
- Reorganized the README, added build, license and version badges, API usage examples and Docker volume backup commands, and removed outdated notes that said the Docker image was private.

### Removed the focus outline from the capture box
- Removed the square outline that appeared around the new-note text box when it had focus.

### Added the Save to Elestash browser extension
- New browser extension (version `0.9.0`) for Chrome, Edge, Brave and Firefox: stash the current page, selected text, links or images from the toolbar, the right-click menu, or **Alt+Shift+E**.
- Add notes and tags, set default tags, mark captures **Local only** or skip link previews, and open saved items in Elestash. Saved images are downloaded by the server.
- Connect with a one-time pairing code or a limited API token (`capture:write`, optionally `tags:read`). Paired tokens expire after 365 days. Manage and disconnect browsers in **Settings → Browser extension**.
- An offline queue stores captures on the device and retries automatically without creating duplicates.
- Added extension unit and end-to-end tests to CI, an extension packaging workflow, a [user guide](docs/BROWSER_EXTENSION.md) and a [privacy policy](docs/PRIVACY.md). The database upgrade to schema version 11 keeps existing data.

### Added phase 3 organization, views, reminders and branding
- Nested tags (up to 5 levels), hidden tags, and filtering by several tags with Any or All.
- Pages that can hold the same item in more than one place, bulk cleanup with undo, and links between related items.
- Manual reordering, card, text and border colors, and List, Board, Calendar and Flex views.
- Extra themes (Ink, Navy, Cream, Paper), system font choices, printing to Letter, 4×6 cards or receipt rolls, a Help page and a welcome tour.
- Checklist sub-items, chat list commands, follow-up edits from chat, tag trigger keywords and local tag and page suggestions.
- Repeating reminders, reminder confirmation with a default time, delivery fallback across Telegram, Slack, email, Web Push and in-app, reminder commands in chat and email, and an optional morning digest.
- Email reminder commands stay off until a trusted mail-server identifier (authserv-id) is set.
- New Elestash logo, icons and color palette.
- Added `docker-compose.install.yml`, a copy-paste stack for Docker Compose or Portainer that uses the prebuilt image, and documented it in the README.
- The `latest` image tag is now published only from `main`, not from version tags.
- README: added the logo and new screenshots of the branded app.

### Added license and public documentation
- Elestash is now licensed under the Apache License, Version 2.0. Copyright 2026 onefortyseven creations llc.
- Expanded the README and added screenshots, contributing guidelines, a code of conduct, a security policy, and contribution templates.

### Added trusted proxy settings, optional API docs, and CI test gate
- `ELESTASH_TRUSTED_PROXIES` and `ELESTASH_CLIENT_IP_HEADER` let Elestash see the real visitor address behind a reverse proxy or Cloudflare Tunnel, so login rate limiting works per visitor.
- The interactive API docs are now off by default; enable them with `ELESTASH_ENABLE_API_DOCS=true`.
- The image is built and published only after the test suite passes.

### Hardened security, optimized performance, and added custom date range filter
- Security hardening across the API and connectors.
- Faster search and listing.
- Search can be limited to a custom date range.

### Added chat account pairing and Slack Socket Mode connector
- Each person links their own Telegram or Slack account with a one-time pairing code (Settings → Stash from Chat).
- New Slack connector using Socket Mode: DM the app or use the "Stash in Elestash" message shortcut. No public URL needed.

### Added multi-user support with private libraries and admin user management
- One instance can serve several people, each with a private library.
- The first account is the administrator and manages users; there is no public sign-up.
- Existing single-user installs are migrated automatically, with a backup written first.

### Changed the default port to 27246 and allowed a host port override
- Default port is now 27246; set `ELESTASH_HOST_PORT` to publish on another host port.

### Made Elestash deployable
- Fixed the Docker health check, added a GitHub Actions workflow that publishes an amd64 image to ghcr.io, and added a Portainer/unRaid stack.
- Added a filtering proxy that restricts video downloads (yt-dlp) to public addresses.
- Checklist editing and wording fixes.

### Initial release
- Self-hosted searchable capture app for notes, links, photos, voice, video, PDFs, email and Telegram messages, with keyword and semantic search.
