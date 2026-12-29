# Elestash

Elestash is an open-source, self-hosted app for saving and searching notes, links, voice, video and files. Repo: https://github.com/dukegoose/elestash

Self-hosted, local-first searchable capture: notes, checklists, links, photos, voice, video, PDFs, email and Telegram messages in one library you can search by keyword **and by meaning**. Everything (search, embeddings, transcription) runs locally; AI Q&A is optional and off by default.

> The web app is a PWA in `frontend/` (React + Vite + Tailwind), built into the Docker image and served by the backend. The interactive API docs at `/api/docs` are off by default; set `ELESTASH_ENABLE_API_DOCS=true` to enable them.

## Quick start

```bash
cp .env.example .env
docker compose up -d --build      # http://localhost:27246
```

To publish on a different host port, set `ELESTASH_HOST_PORT` in `.env`.

First visit: create the administrator account on the setup screen (it only appears once). The administrator then adds everyone else in Settings → Users; there is no public sign-up. See [docs/PORTAINER.md](docs/PORTAINER.md) for unRaid/Portainer, HTTPS, connectors and backups, and [docs/IOS_SHORTCUT.md](docs/IOS_SHORTCUT.md) for the iOS share sheet.

### Install from the prebuilt image (Docker or Portainer)

The file [`docker-compose.install.yml`](docker-compose.install.yml) uses the published image `ghcr.io/dukegoose/elestash:latest` and a named volume, so it works on any Docker host without edits. Copy it as shown, or paste the same YAML below.

- **Docker:** save it as `docker-compose.yml` in an empty folder, then run `docker compose up -d` and open http://localhost:27246.
- **Portainer:** go to **Stacks → Add stack**, give the stack a name, paste the YAML into the **Web editor**, and click **Deploy the stack**.

While the image package is private, log in to `ghcr.io` first (`docker login ghcr.io` with a token that has `read:packages`), or add a ghcr.io registry in Portainer.

```yaml
name: elestash
# Elestash: copy-paste stack for Docker Compose or Portainer (Stacks > Add stack > Web editor).
# Uses the prebuilt image and a named volume, so it runs on any Docker host without edits.
# Open http://<host>:27246 and create the administrator account on the first visit.
# Every setting below is optional; the defaults work as they are.
services:
  elestash:
    image: ghcr.io/dukegoose/elestash:latest
    container_name: elestash
    platform: linux/amd64
    restart: unless-stopped
    ports:
      - "${ELESTASH_HOST_PORT:-27246}:27246"   # change the left side to use another host port
    environment:
      ELESTASH_SECRET_KEY: ${ELESTASH_SECRET_KEY:-}                  # blank = auto-generate and keep in the data volume
      ELESTASH_MAX_UPLOAD_MB: ${ELESTASH_MAX_UPLOAD_MB:-100}          # max size of one upload, in MB
      ELESTASH_WHISPER_MODEL: ${ELESTASH_WHISPER_MODEL:-base}         # speech-to-text: tiny | base | small | medium | large-v3
      ELESTASH_EMBED_MODEL: ${ELESTASH_EMBED_MODEL:-BAAI/bge-small-en-v1.5}  # model for meaning-based search
      ELESTASH_DISABLE_LINK_PREVIEWS: ${ELESTASH_DISABLE_LINK_PREVIEWS:-false}  # true = never fetch link previews
      ELESTASH_COOKIE_SECURE: ${ELESTASH_COOKIE_SECURE:-false}        # true once served over HTTPS
      ELESTASH_ENABLE_API_DOCS: ${ELESTASH_ENABLE_API_DOCS:-false}    # true exposes /api/docs
      ELESTASH_TRUSTED_PROXIES: ${ELESTASH_TRUSTED_PROXIES:-}         # reverse proxy IPs/CIDRs; blank = ignore forwarded headers
      ELESTASH_CLIENT_IP_HEADER: ${ELESTASH_CLIENT_IP_HEADER:-x-forwarded-for}  # or cf-connecting-ip
      ELESTASH_VAPID_SUBJECT: ${ELESTASH_VAPID_SUBJECT:-mailto:admin@example.com}  # mailto: or https: contact for Web Push
    volumes:
      - elestash_data:/data   # database, uploads, models and secret key

volumes:
  elestash_data:
```

To update later, run `docker compose pull && docker compose up -d` (in Portainer, redeploy the stack with **Re-pull image** on).

Development:

```bash
uv sync
uv run pytest -v
cd frontend && npm install && npm run build   # outputs frontend/dist, served by the backend
ELESTASH_DATA_DIR=./data uv run python -m backend.main   # port 27246
```

## Features

- **Capture**: `POST /api/v1/capture` (JSON or multipart) from web, PWA, iOS Shortcut, email, Telegram, Slack. Returns `201` immediately; transcription, link previews, PDF text and embeddings run in a background queue (`processing_status`: pending → processing → ready/partial/error). Add `?sync=true` to wait.
- **Nested tags**: write `#project/web` to nest a tag (up to 5 levels); the parent is created for you. Filtering by a parent includes its subtags. In the sidebar, edit mode lets you rename; renaming a parent renames its subtags. API: `PATCH /api/v1/tags/{id}` with `parent_id` (null to un-nest); cycles are rejected.
- **Hide tags**: double-click/double-tap a tag, press `H` on a focused tag, or use the eye button (edit mode) or **Hide tag** when a tag is selected. Hidden tags leave the tag bar and card chips but still apply to items, filter and search; **Show hidden** reveals them.
- **Multi-tag filter**: turn on **Select several tags** (or Shift/Ctrl-click), pick tags, then choose **Any** or **All**. API: `GET /api/v1/items?tags=a,b&match=any|all` (`tag=` still works).
- **Pages**: folders where one item can sit on several pages. Add `page:Reading` or `page:"Big Ideas"` to a stash from chat, email or the web composer (the token is removed from the text; the page is created if new), drag a card onto a page in the sidebar, or use **Move to page** in the item drawer or select bar. Deleting a page keeps its items. API: `/api/v1/pages`, `PUT|DELETE /api/v1/pages/{id}/items/{item}`, `GET /api/v1/items?page={id}`.
- **Bulk cleanup**: **Select** in the toolbar, tick items, then Tag, Archive, Trash, Link or Move to page. Tag/archive/trash apply to every item or to none, and the toast offers **Undo** (restores archive/trash state and removes only the tags that action added). API: `POST /api/v1/items/bulk` (max 200 ids) and `/items/bulk/undo`.
- **Related items**: link two or more of your own items (Select → Link, or search in the item drawer); open a related item from either side, or unlink it. API: `POST /api/v1/items/link`, `GET /items/{id}/related`, `DELETE /items/{id}/related/{other}`.
- **Reorder**: in List/Flex view use the up/down buttons on a card, or drag a card onto another, to set a manual order within the pinned and unpinned groups (newest-first order applies until you do; new items still land on top). API: `POST /api/v1/items/reorder` `{ids:[...]}`.
- **Colors**: pick a color for a card, its text or its border in the item drawer, or in chat send `color red`, `color 12 #2f6fd0 border`, `color last clear` (Telegram/Slack). API: `PATCH /items/{id}` with `color` (name or hex, `""` clears) and `color_target`.
- **Views**: List, Board (columns per selected tag, else Not done/Done, with move buttons), Calendar (created date + reminders) and Flex (masonry). The choice is remembered per device in `localStorage`. On touch screens, pull down at the top to refresh.
- **Auto-tags**: `#web #shortcut #email #telegram #slack` (source), `#note #link #checklist #image #voice #video #file` (type), `#youtube #tiktok #instagram` (domain), plus your own `#hashtags`. Lines starting with `- ` become a checklist.
- **Search**: SQLite FTS5 + local ONNX embeddings (`BAAI/bge-small-en-v1.5`) fused with Reciprocal Rank Fusion. Date phrases work inside queries: `today`, `yesterday`, `this week`, `last 7 days`, `this month`, `last 30 days`.
- **Media**: faster-whisper transcription, yt-dlp video links (captions first, then audio → whisper; falls back to URL + `#needs-media`), PDF/text extraction, readable article archiving.
- **Chat shortcuts & lists**: right after a stash from Telegram, Slack or email, send only `#tag`, `page:Name` or a color name within 10 minutes to add it to that item. `#createlist Groceries` makes a list; "add eggs to my grocery list" adds to it (creating it if needed, case-insensitive). Other messages are stashed as before.
- **Repeating reminders, defaults and delivery**: `recurrence` is `{freq: daily|weekdays|weekly|monthly, days: [0-6 Mon..Sun], day: 1-31}`; the next time is computed in your timezone (DST-safe, monthly clamps to the last day, missed runs collapse to one). In chat or email: "remind me to X tomorrow" (day only -> your default time, confirmed; reply "at 4pm" within 10 minutes to change it), "...every weekday", "...every mon, wed", "daily", "monthly"; with no time the bot asks. Settings → Reminders sets the default time (`default_reminder_time`, default 09:00) and delivery channels (`delivery_channels`, among `telegram`, `slack`, `email`, `inapp`; first that works wins, in-app is the last fallback). Users who never chose keep Telegram + email. `push` is Web Push (needs HTTPS or localhost; payload is only “You have a reminder”; see docs/PORTAINER.md). Chat/email commands: `list reminders`, `cancel 3`, `move 3 to tomorrow 5pm` (email only from authenticated senders; replies go to that sender). Optional morning digest: prefs `digest_enabled`, `digest_hour` (default 8), `digest_channel` (`chat`|`email`).
- **Auto-filing & suggestions**: tags can have trigger keywords (`PATCH /tags/{id}` `trigger_keywords`); new stashes that mention a tag name or keyword get that tag automatically (marked auto). `GET /items/{id}/suggestions` returns tags, pages (from similar items, local embeddings) and a reminder (only if a date phrase is found); `POST /items/{id}/suggestions/ignore` hides one. Nothing is sent to any AI provider.
- **List sub-items**: `POST /items/{id}/checklist` with `parent_id` adds a sub-item (one level). Done parents fold into Done with their sub-items.
- **Reminders**: "tomorrow at 3pm", "in 2 hours", "next monday"; delivered via Telegram/email when enabled.
- **Trash**: deleted items stay 30 days, then are purged with their files.
- **Themes and fonts**: Light, Dark, System, plus Ink, Navy, Cream and Paper themes, four system font stacks (no web fonts) and optional weekday names on dates. Extra themes, font and weekday choice are stored per device in the browser.
- **Print / PDF**: the Print button prints everything matching the current filters (up to 500 items) as a Letter page, 4×6 index cards or an 80 mm receipt roll. Use "Save as PDF" in the browser print dialog.
- **Help and tour**: a Help page in the sidebar, and a welcome tour on first visit that can be replayed from Settings or Help.
- **Ask your library** (optional): any OpenAI-compatible endpoint (hosted or local, e.g. Ollama). Items marked `local_only` are never sent. No silent fallback to another provider; calls are recorded in `ai_audit_logs` (provider, action, item ids; never content or keys).

## Multiple users

One Elestash instance can serve several people, each with a **private library**: items, files, tags, search, reminders, checklists, trash and Ask-your-library are all scoped to the signed-in user, and another user's items, files or tag IDs answer `404`. Nothing is shared between users yet.

- **Administrator**: the first account. Only the administrator can create, disable/re-enable, reset the password of, and remove users (Settings → Users, or `/api/v1/users`), and change server-wide settings (AI provider, email and Telegram connectors). The administrator **cannot read other people's libraries**, and the administrator account cannot be disabled or removed. Account management needs a signed-in browser session; API tokens never carry administrator rights.
- **Everyone** can change their own password (current password required), create their own API tokens, and set their own theme and timezone. The token scope called `admin` means "full access to my own library", not server administrator.
- **Disabling** a user ends their sessions, revokes their API tokens and blocks login. **Resetting** a password ends their sessions and revokes their tokens. **Removing** deletes their library, files, tags, reminders, tokens and links; user IDs are never reused.
- **Telegram and email**: the administrator links each Telegram user ID and each sender address to one user. Messages land in that user's library; unlinked senders and disabled users are ignored. `/start` and `/stop` apply to the Telegram user who sent them. Reminders go only to the owner: to their linked Telegram IDs, and by email only to their linked address (the administrator's reminders use the configured "Admin reminders to" address).
- **Telegram and Slack pairing**: each person links their own chat account. In Settings → **Stash from Chat** they create a pairing code (8 characters, works once, expires after 10 minutes, a new code replaces the old one; only a hash is stored) and send it to the bot: in a private Telegram chat (`/start CODE` or just the code) or in a Slack direct message to the Elestash app. From then on their messages go into their own library only. They can unlink at any time in the same place. A code can never take over a chat account that already belongs to someone else, wrong guesses are rate limited per sender and for the whole server, and messages from unlinked senders are ignored. Telegram IDs the administrator already set up keep working.
- **API tokens** write into the library of the user who created them.
- **Upgrading** a single-user install: everything moves to the first account (which becomes the administrator), including preferences and the old allowed Telegram IDs and senders. Before changing anything Elestash writes a private backup next to the database (`elestash.db.pre-multiuser-<time>.bak`, mode 600). The upgrade is one transaction and safe to repeat. Updating a multi-user install to the version with chat pairing adds one small table and likewise writes a backup first (`elestash.db.pre-v3-<time>.bak`).
- The AI provider is one server-wide setting: when enabled, each user's questions and their own matching items are sent to it. Items marked Local only are never sent.
- `GET /health` is public and minimal (status, version, model-loaded flags); it contains no counts or user data.

## Slack

Off by default. Elestash connects out to Slack with **Socket Mode**, so you do not open any port or need a public URL. People can then DM the Elestash app (text, links, files) or use the **Stash in Elestash** message shortcut (the ⋯ menu on any message → More message shortcuts). Items get the `#slack` tag. In a channel, the shortcut's confirmation is a private "only visible to you" reply that never repeats the message.

Setup (administrator, about 5 minutes):

1. Go to <https://api.slack.com/apps> → **Create New App** → **From a manifest**, pick your workspace, and paste the contents of [`docs/slack-app-manifest.yaml`](docs/slack-app-manifest.yaml).
2. **Install to Workspace** (Install App page) and copy the **Bot User OAuth Token** (`xoxb-…`).
3. **Basic Information → App-Level Tokens → Generate Token**, add the scope `connections:write`, and copy the token (`xapp-…`).
4. In Elestash: Settings → **Slack App**: turn **Enabled** on, paste both tokens, click **Save**. Changes apply within seconds; no restart needed.
5. Everyone who wants to use it creates a pairing code in Settings → **Stash from Chat** and sends it to the Elestash app in Slack (Apps → Elestash → Messages).

Security notes: tokens are stored encrypted. Files are downloaded only from `https://files.slack.com`, never through redirects, and the bot token is sent nowhere else. They go through the same file-type and size checks as uploads. Bot messages, edits and deletions are ignored; only direct messages and the shortcut are handled. Dependency: `websockets` (already installed with the web server).

## Security model

Per-user data isolation enforced in every database query (plus database triggers against cross-user links) · API responses are `no-store` · Argon2id passwords · SHA-256-hashed session and API tokens (shown once) · HttpOnly + SameSite=Lax cookies · same-origin check on cookie-authenticated writes · login rate limiting · connector secrets Fernet-encrypted (key derived from `ELESTASH_SECRET_KEY`) and never returned by the API · SSRF guard on every fetch and redirect hop (public IPs only, connection pinned to the validated IP) · uploads restricted by extension + MIME + size, stored under random UUID names, served with `nosniff`.

Known limits: login rate limiting is per-process memory (resets on restart); all `yt-dlp` traffic is forced through a loopback-only filtering proxy inside the app (public IPs only, ports 80/443, connection pinned to the validated IP, video hosts only), but the proxy trusts DNS answers the same way the link-preview guard does, so for defence in depth keep the container off networks with sensitive internal services. There is no LICENSE file yet; it is intended to be released as free open source.

Configuration: `ELESTASH_*` environment variables (see `.env.example`). Legacy `CAPTURE_*` names still work; `ELESTASH_*` wins if both are set.

## Layout

`backend/` FastAPI app (`db.py` repository layer is the seam for a Phase 2 Postgres + pgvector swap), `tests/` pytest suite, `docs/`, `Dockerfile`, `docker-compose.yml` (build from source), `docker-compose.install.yml` (prebuilt image, copy-paste), `portainer-stack.yml` (unRaid/Portainer).
