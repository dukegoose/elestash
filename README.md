<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/elestash-lockup-dark.png">
    <img alt="Elestash" src="docs/brand/elestash-lockup-light.png" width="360">
  </picture>
</p>

# Elestash

Elestash is a self-hosted app that lets individuals, households and small teams save and search their notes, links, files and messages in one private library.

[![Build status](https://github.com/dukegoose/elestash/actions/workflows/image.yml/badge.svg?branch=main)](https://github.com/dukegoose/elestash/actions/workflows/image.yml) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-596852.svg)](LICENSE) [![Version](https://img.shields.io/badge/version-0.6.5-596852.svg)](#changelog)

**Current version:** `0.6.5` (pre-1.0) · **Browser extension:** `0.10.1` · [What's new](#changelog)

![Elestash feed in the light theme](docs/screenshots/feed-light.png)

## Contents

- [Features](#features)
- [Installation](#installation)
  - [Prerequisites](#prerequisites)
  - [Quick start with the prebuilt image](#quick-start-with-the-prebuilt-image)
  - [Build from source](#build-from-source)
  - [Portainer / unRaid](#portainer--unraid)
- [Usage](#usage)
  - [Install as an app](#install-as-an-app)
- [Configuration](#configuration)
- [First run and users](#first-run-and-users)
- [Your data and account safety](#your-data-and-account-safety)
- [Connectors](#connectors)
- [More screenshots](#more-screenshots)
- [Reverse proxy and HTTPS](#reverse-proxy-and-https)
- [Backups](#backups)
- [Upgrading](#upgrading)
- [Security](#security)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [Changelog](#changelog)
- [Contributing](#contributing)
- [License](#license)

## Features

Save notes, checklists, links, photos, voice, video, PDFs, email and chat messages in one library and search by keyword **and by meaning**. Search, embeddings and transcription run on your own server; AI question answering is optional and off by default. Each person on the same instance gets a private library.

### Capture
- **Web app**: type notes and links, paste images, or attach up to 10 files at a time. Drop files anywhere in the app to save them. The default upload limit is 100 MB per file; see [Configuration](#configuration).
- **Supported content**: notes, checklists, links, images (JPEG, PNG, GIF, WebP, HEIC, HEIF), audio (MP3, M4A, WAV, OGG, Opus, AAC, FLAC), video (MP4, MOV, MKV, M4V, WebM), PDFs, and TXT, Markdown, CSV and JSON files.
- **Voice notes**: record a voice memo in the capture box (HTTPS or localhost required).
- **Options while saving**: use checklist mode, set a reminder at the same time, or mark an item **Local only**.
- **Expiration dates** (optional): choose when an item should leave your library. Any item type can expire; by default nothing does. At the end of the chosen day (your timezone) the item moves to Trash, where you can restore it for 30 days.
- **Installable web app**: install Elestash as a progressive web app on desktop or mobile from **Settings → General → Install app**. The app icon offers **Stash a note** and **Search** shortcuts on supported devices, and you choose when to reload for a new version. Supported devices can share text and links to Elestash to prefill a new capture, including offline or before signing in. The layout adapts to phones and supports pull to refresh. See [Install as an app](#install-as-an-app).
- **Offline capture** (notes and photos): if Elestash is unreachable when you press Stash, the capture is saved on this device and sent automatically when the server is back, once only, even if a reply was lost. **N waiting** in the top bar lists waiting captures (Retry now, delete, copy text, or choose a new expiration if one passed). Reminders, voice memos, video, PDFs and other files need a connection. Captures older than 90 days are not sent automatically. Opening the app while the server is down works on **HTTPS or localhost** (a service worker keeps only the public app shell: page, scripts, styles, icons; never API responses, media or your library). On **plain HTTP** (for example a home network address), captures can still be saved while the tab stays open, but reopening Elestash offline is not possible. Waiting captures are stored **unencrypted** in this browser until sent; on sign-out you can send, keep or delete them, and a different user on the same browser never sees them.
- **Email**: forward or send messages from your linked addresses to a dedicated IMAP mailbox. Email attachments are saved as linked items.
- **Telegram and Slack**: link each person's Telegram or Slack account with a one-time pairing code. Send messages or files to the Telegram bot or Slack app, or use the Slack **Stash in Elestash** message shortcut. Neither needs a public URL. See [Connectors](#connectors); connectors are off by default.
- **iOS Shortcut and HTTP API**: save from the iPhone share sheet ([iOS Shortcut guide](docs/IOS_SHORTCUT.md)) or use the `POST /api/v1/capture` API (JSON or multipart). Interactive API docs are optional.
- **Background processing**: saving returns immediately. Transcription, link previews, PDF text, image text recognition, PDF previews and embeddings run in a background queue, which resumes pending work after a restart.

### Browser extension
- **Save to Elestash**: a Manifest V3 extension for Chrome, Edge, Brave and Firefox on desktop. [Download the browser extension](https://github.com/dukegoose/elestash/releases) from GitHub Releases, then follow the [manual installation guide](docs/BROWSER_EXTENSION.md#install).
- **Save from the browser**: use the toolbar button or **Alt+Shift+E** to stash the current page or selected text, with a title, note, tag suggestions, **Local only** and **Skip link preview**. Right-click to stash a page, selection, link or image, or assign an optional shortcut that stashes immediately.
- **Default tags**: add default tags to every capture, and open a saved item directly in Elestash. The server downloads saved images; if that fails, it keeps the link and marks it `#needs-media`.
- **Offline queue**: captures are stored on the device first and sent again automatically when the server is unreachable. Each capture is created only once. The queue holds up to 100 captures or 50 MB.
- **Limited connection**: pair with a one-time code from **Settings → Browser extension**, or use a limited API token. The same section has **Download extension** and **Install steps** links. The extension can save items and read tag names, but cannot read your library. See the [browser extension guide](docs/BROWSER_EXTENSION.md) and its [privacy policy](docs/PRIVACY.md). For access from outside your home network, see [remote access](docs/REMOTE_ACCESS.md): Tailscale, a reverse proxy, or Cloudflare Access, where the extension can send optional HTTPS-only remote access headers (such as a Cloudflare Access service token).

### Search and content processing
- **Hybrid search**: combines keyword search (SQLite FTS5) and search by meaning with local ONNX embeddings (`BAAI/bge-small-en-v1.5`), fused with Reciprocal Rank Fusion. Notes that contain your words are the only ones listed (meaning re-ranks them); a note with no shared words is shown only when nothing matches by keyword and it is a very close match. `#tag` in the search box filters by that tag. If the embedding model is unavailable, keyword search still works.
- **Exact phrases and operators**: put words in quotes for an exact phrase (`"hay delivery"`, case-insensitive), and use `AND`, `OR` and `NOT` (uppercase) or a `-` prefix to leave something out (`invoice -paid`, `-#finance`). A space between words means AND once a search uses quotes or operators. Use `#tags` in the same way (`#finance OR #barn`) and parentheses to group (`(hay OR straw) -#finance`). Every result must satisfy the expression (meaning only re-orders), a search made only of `NOT` terms lists the notes that do not match, and date, pinned, tag, archive and Trash filters still apply. Lowercase `and`, `or` and `not` are ordinary words, a search with no quotes or operators works as before, and a dangling operator or unbalanced quote is ignored. The **?** button beside the search box lists the syntax. Phrase matching ignores letter case for English letters only.
- **Filters**: filter by type, source, pinned items, archive, trash, pages, untagged items, or a custom date range. Put date phrases in queries: `today`, `yesterday`, `this week`, `last 7 days`, `this month`, `last 30 days`.
- **Transcription**: faster-whisper transcribes uploaded audio and video on your server.
- **Video links**: for YouTube, TikTok, Instagram and Vimeo, Elestash uses captions first, then uses yt-dlp to get the audio and transcribes it with Whisper. If neither works, it keeps the URL and adds `#needs-media`.
- **Image text search (OCR)**: text in JPEG, PNG and WebP photos and screenshots is recognized on your server with Tesseract and becomes searchable. It appears under **Recognized text** in the item, never in your own note. On by default; each person can turn it off in Settings.
- **PDF previews**: cards show a first-page preview above the PDF's file name, rendered locally. If a PDF cannot be rendered, the file row is shown as before.
- **Documents and articles**: extracts text from PDFs and text files, and saves link previews and readable article text. Link previews can be turned off for the whole server.
- **Update notice**: administrators see a small "update available" button beside the logo when a newer version is on GitHub. The server checks once a day by fetching one public version file; no data about you or your server is sent. Turn it off with `ELESTASH_UPDATE_CHECK=false`.
- **Media viewer**: view images, play audio and video, read PDFs, and read transcripts or extracted text inside Elestash.
- **Ask your library** (optional, off by default): ask questions in plain language and get answers with source items, using any OpenAI-compatible endpoint, hosted or local (for example Ollama). Items marked **Local only** are never sent. There is no silent fallback to another provider, and calls are recorded in `ai_audit_logs` (provider, action, item ids; never content or keys).

### Tags, pages and checklists
- **Auto-tags**: by source (`#web #browser #shortcut #email #telegram #slack #api`), type (`#note #link #checklist #image #voice #video #file`) and domain (`#youtube #tiktok #instagram`), plus your own `#hashtags`.
- **Nested tags**: write `#project/web` (up to 5 levels). Filtering by a parent includes its subtags, and renaming a parent renames its subtags. Create, rename, recolor and delete tags.
- **Hidden tags and tag filters**: hide tags you rarely use; hidden tags still apply to items, filters and search. Filter by several tags at once with **Any** or **All**.
- **Automatic filing and suggestions**: a tag's name and trigger keywords file matching new items automatically. Local embeddings also suggest tags, pages and reminders, which you can accept or ignore.
- **Pages**: folders where one item can sit on several pages. Add `page:Reading` or `page:"Two words"` when you stash, drag a card onto a page, or use **Move to page**. Deleting a page keeps its items.
- **Checklists**: lines starting with `- ` become a checklist. Check, edit, add and remove rows, and add one level of sub-items. Checked rows fold into Done. Convert between notes and checklists.
- **Related items**: link your own items together, open a related item from either side, or unlink them. Cards with links show a link icon beside the tags; clicking it lists only the linked items.

### Manage, view and customize
- **Edit and organize**: edit content and tags; links, files, images and other non-note items can have an optional title (add or remove it in the item). Notes show their text, never a title. Use the **More actions** menu on a card to move, pin, mark done, archive or trash it.
- **Bulk cleanup**: **Select** items, then tag, archive, trash, link or move them to a page. Tag, archive and trash actions offer **Undo**.
- **Trash**: deleted items, and items whose expiration date has passed, stay for 30 days and can be restored during that time. You can also delete an item permanently; otherwise it is purged with its files.
- **Order and colors**: reorder cards by hand in List or Flex view, sort newest or oldest, and give a card, its text or its border a color.
- **Views**: List, Board (one column per selected tag, otherwise Not done and Done), Calendar (created dates and reminders) and Flex (masonry). Choose normal or compact cards. The view is remembered on each device.
- **Themes and fonts**: Light, Dark and System, plus Ink, Navy, Cream and Paper themes, four system font stacks and optional weekday names on dates.
- **Keyboard shortcuts**: **N** starts a new capture, **Ctrl+K** or **Cmd+K** opens search, and **Ctrl+Enter** or **Cmd+Enter** stashes what you wrote.
- **Print / PDF**: print the items matching the current filters as a Letter page, 4×6 index cards or an 80 mm receipt roll, or save them as a PDF from the browser print dialog.
- **Return to the main view**: click the Elestash logo or **All Items** (in the sidebar or mobile menu) to go back to all items from Settings or anywhere else, closing any open item and clearing search and filters. The desktop sidebar also shows the app version next to the logo.
- **Help and tour**: a Help page in the sidebar, and a welcome tour on the first visit that can be replayed from Settings or Help.

### Reminders and chat commands
- **Natural-language reminders**: "tomorrow at 3pm", "in 2 hours", "next monday". Times are computed in your timezone. A reminder with a day but no time uses your default time and is confirmed, and you can reply with a time to change it.
- **Repeating reminders**: daily, weekdays, weekly on chosen days, or monthly.
- **Reminder management**: view upcoming and past reminders, attach reminders to items or create standalone ones, and complete, dismiss or delete them.
- **Delivery**: tries your chosen channels in order (Telegram, Slack, email, Web Push, in-app), and in-app is the last fallback. Web Push lock-screen alerts do not show the reminder's details.
- **Morning digest** (optional): at an hour you choose, lists today's reminders and what you stashed yesterday.
- **Chat and email commands**: create a reminder with "remind me to call Sam tomorrow", and send `list reminders`, `cancel 3` or `move 3 to tomorrow 5pm`. Email reminder commands run only for senders that pass the trusted mail-server check.
- **Lists and quick edits from chat**: `#createlist Groceries` makes a list and "add eggs to my grocery list" adds to it. Within 10 minutes after a stash, a follow-up message with only a `#tag`, `page:Name` or color updates that item.

### Users and privacy
- **Multiple users**: one instance serves a household or small team, and each person has a private library that nobody else, including the administrator, can read. There is no public sign-up.
- **Protected first run**: a fresh install asks for a one-time setup code (printed in the container log, or set with `ELESTASH_SETUP_CODE`) before anyone can create the administrator account.
- **Administration**: the administrator creates, disables, re-enables and removes users, resets passwords, and manages server-wide AI, email, Telegram and Slack settings.
- **Accounts**: users change their own password and set their own timezone and preferences. Changing a password signs out other devices.
- **Data ownership**: every person can see how many stashes they have and about how much storage they use, download their whole library as a ZIP, sign out everywhere, turn on two-factor sign-in, and permanently delete their own account. See [Your data and account safety](#your-data-and-account-safety).
- **API tokens**: create tokens with capture-only, read or full access to your own library, and revoke them at any time.
- **Local processing**: search, embeddings and transcription run on your own server. Connector secrets are encrypted at rest. See [Security](#security).

### Self-hosting
- **Docker**: use the prebuilt image with a copy-paste [Compose file](docker-compose.install.yml), [build from source](#build-from-source), or deploy on [Portainer or unRaid](docs/PORTAINER.md).
- **Single data folder**: the SQLite database, uploads, models and secret key live in one folder for [backup and restore](#backups).
- **Upgrades and monitoring**: database upgrades run automatically at startup, with backups before some migrations. The container runs as a non-root user and has a health check.
- **Network**: supports HTTPS reverse proxies and tunnels, configurable trusted proxies for login rate limiting, and a custom host port.

## Installation

### Prerequisites

- **To run**: Docker with Docker Compose (`docker compose`). The published image is `linux/amd64` only.
- **Internet access**: needed to download the image and, on first use, the search and speech models. Afterwards the server makes a few optional outbound requests: link previews, the daily update check, and any AI or chat connector you enable.
- **A free port**: the default is `27246`.
- **curl** (optional): for the download and API examples below.
- **For Portainer**: an existing Portainer environment; see [Portainer / unRaid](#portainer--unraid).
- **To develop**: Python 3.14, [uv](https://docs.astral.sh/uv/), Node 26 and ffmpeg.
- **Source installs only**: `tesseract-ocr` and `tesseract-ocr-eng` (for example `apt install tesseract-ocr tesseract-ocr-eng`) for image text search. The Docker image includes them. If Tesseract is missing, Elestash still runs and items are saved without recognized text.

### Quick start with the prebuilt image

The image `ghcr.io/dukegoose/elestash:latest` is public and can be downloaded without signing in. Run these commands to download the [Compose file](docker-compose.install.yml) and start Elestash:

```bash
mkdir -p ~/elestash && cd ~/elestash
curl -fsSL -o docker-compose.yml https://raw.githubusercontent.com/dukegoose/elestash/main/docker-compose.install.yml
docker compose up -d
```

Alternatively, create a file named `docker-compose.yml` in an empty folder, paste the YAML below, and run `docker compose up -d`.

**Portainer:** go to **Stacks → Add stack**, give the stack a name, paste the same YAML into the **Web editor**, and click **Deploy the stack**.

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
      ELESTASH_SETUP_CODE: ${ELESTASH_SETUP_CODE:-}                  # blank = print a random first-run code in the log
      ELESTASH_MAX_UPLOAD_MB: ${ELESTASH_MAX_UPLOAD_MB:-100}          # max size of one upload, in MB
      ELESTASH_WHISPER_MODEL: ${ELESTASH_WHISPER_MODEL:-base}         # speech-to-text: tiny | base | small | medium | large-v3
      ELESTASH_EMBED_MODEL: ${ELESTASH_EMBED_MODEL:-BAAI/bge-small-en-v1.5}  # model for meaning-based search
      ELESTASH_DISABLE_LINK_PREVIEWS: ${ELESTASH_DISABLE_LINK_PREVIEWS:-false}  # true = never fetch link previews
      ELESTASH_UPDATE_CHECK: ${ELESTASH_UPDATE_CHECK:-true}  # false = never check GitHub for a newer version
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

**First run:** run `docker logs elestash` and copy the setup code. Open http://localhost:27246 (or `http://<host>:27246` for another machine), enter the code and create the administrator account right away. The password needs at least 10 characters. If Elestash restarts before you finish, it prints a new code. If you set `ELESTASH_SETUP_CODE`, use that value instead.

**Check that it is running:**

```bash
curl -s http://localhost:27246/health
```

Expected output (shortened):

```json
{"status": "ok", "version": "0.6.5", "extension_api_version": 1}
```

Data lives in the `elestash_data` Docker volume. To publish on a different host port, set `ELESTASH_HOST_PORT` in a file named `.env` next to the Compose file, or add it as an environment variable in Portainer.

### Build from source

Requires Git and Docker with Compose. The Docker image builds the web app with Node 26 and runs the backend on Python 3.14. The included `docker-compose.yml` also sets the build platform to `linux/amd64`.

```bash
git clone https://github.com/dukegoose/elestash.git
cd elestash
cp .env.example .env
docker compose up -d --build      # http://localhost:27246
```

Run `docker logs elestash` to find the setup code, open http://localhost:27246 and create the administrator account with it (or set `ELESTASH_SETUP_CODE` in `.env`). Data lives in the `elestash_data` Docker volume. To publish on a different host port, set `ELESTASH_HOST_PORT` in `.env`.

**Note:** both installation methods use the same project name, container name and data volume. Use only one of them on the same Docker host, unless you change these names.

### Portainer / unRaid

[docs/PORTAINER.md](docs/PORTAINER.md) is a step-by-step guide for deploying the prebuilt image with [`portainer-stack.yml`](portainer-stack.yml), including the data folder permissions (the container runs as user 1000), HTTPS, connectors, backups and updates.

The image is published to `ghcr.io/dukegoose/elestash` and is public, so Portainer can pull it without credentials.

## Usage

### Save and find things in the web app

**1. Save a note.** Type this into the capture box and click **Stash** (or press **Ctrl+Enter** / **Cmd+Enter**):

```text
Try the sourdough recipe this weekend #recipes page:Cooking
```

**Result:** a note tagged `#web`, `#note` and `#recipes`, filed on the **Cooking** page.

**2. Create a checklist.** Enter one row per line:

```text
- Milk
- Eggs
- Bread
```

**Result:** a checklist with three rows that you can check off.

**3. Save links and files.** Paste a URL to save a link with a preview, or drop a photo, PDF or audio file into the app. Elestash saves it immediately and processes it in the background.

**4. Find it again.** Press **Ctrl+K** or **Cmd+K** and search:

```text
sourdough this week
```

**Result:** items from this week that match the words or the meaning. Select the **recipes** tag to narrow the results further.

**5. Set a reminder.** Open an item and add a reminder, or send `remind me to call Sam tomorrow at 3pm` through Telegram, Slack or email once those [connectors](#connectors) are set up.

**6. Let an item expire.** In the composer, click the hourglass (**Expires**) and pick Tomorrow, In 1 week, In 1 month or a date; a pill shows the choice and the **x** removes it. In an open item, use the **Expires** row to add, change or remove the date (**Never**). Cards show a small hourglass and date, in the accent color during the last 24 hours. Elestash checks every 30 seconds and moves expired items to Trash (never deletes them on that day). A restored item no longer expires; set a new date if you want one. Voice memos and dropped files start without an expiration; set it in the item afterwards.

### Install as an app

Elestash can be installed and opened in its own window, and it keeps working as a normal web page if you skip this.

- **Where:** Settings → General → **Install app** (right under Offline capture). **Installed version** shows the version and **Check for updates**.
- **Chrome and Edge:** press **Install Elestash**. The browser prompt opens only after you press the button.
- **iPhone and iPad:** 1. Tap **Share** in the browser toolbar. 2. Choose **Add to Home Screen**. 3. If you see **Open as Web App**, turn it on, then tap **Add**. The Home Screen app may have separate storage from Safari and may ask you to sign in again.
- **Shortcuts:** long-press (or right-click) the app icon for **Stash a note** and **Search**.
- **Updates:** when a new version is ready, a notice under the header offers **Reload** or **Later**. Nothing reloads until you choose; if you have unsaved text, Reload warns first. **Reload** opens the new version even if another tab already updated. The notice appears only when a different build is waiting. Captures waiting to send stay on the device.
- **HTTPS required:** installing, reopening offline and lock-screen alerts need HTTPS (or `localhost`). Plain HTTP keeps working as a normal web app. Behind a reverse proxy, see [Remote access](docs/REMOTE_ACCESS.md#web-app-and-pwa-behind-a-proxy).
- **Sharing text and links:** share from another app on a supported device to prefill a new capture. Shared text waits for you in the composer, even if you are offline or need to sign in first.
- **Access gateways:** the install settings load with your sign-in, which lets installation work behind Cloudflare Access. If the gateway sign-in expires, a notice offers **Sign in again**.
- **Navigation:** Back closes open sheets and drawers and asks before discarding a draft. Clicking a reminder notification opens Reminders.
- **Signing out:** signing out turns off push notifications on this device only. Cached app files and shared content are cleared when you sign out or delete your account.
- **Sharing from iOS:** iOS does not support Web Share Target, so use the [iOS Shortcut](docs/IOS_SHORTCUT.md).

### Save from your browser

**1.** Install the extension ([manual installation](docs/BROWSER_EXTENSION.md#install)).
**2.** In Elestash, open **Settings → Browser extension** and create a pairing code.
**3.** Enter your server address and the code in the extension.
**4.** On any web page, press **Alt+Shift+E**, add an optional note and tags, and click **Stash**.

**Result:** the page appears in your library with the `#browser` tag. If the server is offline, the extension keeps the capture and sends it later. See the [browser extension guide](docs/BROWSER_EXTENSION.md).

### Use the HTTP API

**API change:** `POST /api/v1/auth/setup` now also requires `setup_code` in the JSON body (`{"username": ..., "password": ..., "setup_code": ...}`). A missing or wrong code returns `403`; repeated wrong codes from one address return `429`; once an administrator exists it returns `409`. Login and all other endpoints are unchanged.

In **Settings → API Tokens & iOS Shortcut**, create a token with **Full access** to try all examples below. A **Capture only** token is enough if you only save items. Set the token and the server address:

```bash
export ELESTASH_URL=http://localhost:27246
export ELESTASH_TOKEN='replace-with-your-token'
```

The capture API is `POST /api/v1/capture` (JSON or multipart); add `?sync=true` to wait for processing. With `sync=true`, existing extraction (transcripts, PDF text, link previews) stays synchronous, while image text recognition and PDF previews are still queued in the background. `GET /api/v1/media/{asset_id}/preview` returns a PDF's first-page JPEG preview with the same ownership checks as the media route; items list `has_preview`, `preview_url`, `ocr_status` and `ocr_text` per file. Successful captures return **201 Created**. Optionally send an `Idempotency-Key` header (1-128 printable ASCII characters) on `POST /api/v1/capture` or `POST /api/v1/items`: a retry with the same key and content returns the original item (**200**) instead of creating another, the same key with different content gets **409**, and keys are remembered for 90 days. The web app also sends `X-Elestash-User-Id` and `X-Elestash-Instance-Id` (from `GET /api/v1/auth/me`, which now returns `server_instance_id` and `offline_capture`) so a capture queued for another account or server is rejected with **409**. The responses below are shortened; item IDs depend on your library.

**Save a note**

```bash
curl -s "$ELESTASH_URL/api/v1/capture" \
  -H "Authorization: Bearer $ELESTASH_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"text": "Try the sourdough recipe this weekend #recipes page:Cooking", "source": "api"}'
```

```json
{"id": 1, "title": "Try the sourdough recipe this weekend #recipes", "kind": "note", "source": "api", "processing_status": "pending", "tags": [{"name": "api", "color": "#888888", "auto": true}, {"name": "note", "color": "#888888", "auto": true}, {"name": "recipes", "color": "#888888", "auto": false}], "pages": [{"id": 1, "name": "Cooking"}]}
```

**Save a link**

```bash
curl -s "$ELESTASH_URL/api/v1/capture" \
  -H "Authorization: Bearer $ELESTASH_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"url": "https://example.com/article", "tags": ["reading"], "source": "api"}'
```

Expected output (shortened):

```json
{"id": 2, "kind": "link", "url": "https://example.com/article", "processing_status": "pending"}
```

**Save a checklist**

```bash
curl -s "$ELESTASH_URL/api/v1/capture" \
  -H "Authorization: Bearer $ELESTASH_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"title": "Groceries", "text": "- Milk\n- Eggs\n- Bread", "source": "api"}'
```

**Result:** item 3, a checklist named **Groceries** with the rows **Milk**, **Eggs** and **Bread**.

**Upload a file**

```bash
printf 'Discuss the garden plan.\n' > meeting.txt
curl -s "$ELESTASH_URL/api/v1/capture" \
  -H "Authorization: Bearer $ELESTASH_TOKEN" \
  -F 'text=Meeting notes' \
  -F 'source=api' \
  -F 'file=@meeting.txt;type=text/plain'
```

Expected output (shortened):

```json
{"id": 4, "title": "Meeting notes", "kind": "file", "processing_status": "pending"}
```

**Search**

```bash
curl -s -G "$ELESTASH_URL/api/v1/items" \
  -H "Authorization: Bearer $ELESTASH_TOKEN" \
  --data-urlencode 'q=sourdough' \
  --data-urlencode 'tag=recipes'
```

Expected output (shortened):

```json
{"items": [{"id": 1, "title": "Try the sourdough recipe this weekend #recipes", "kind": "note"}]}
```

Every item in a list carries `link_count`, the number of live (not trashed) items linked to it. Add `linked_to=<item id>` to `GET /api/v1/items` to list only the items linked to that item (either link direction, archived ones included, the item itself excluded). It combines with `limit`, `offset` and `q`.

**Set or clear an expiration date**

`expires_at` is optional on `POST /api/v1/capture` and `POST /api/v1/items` (JSON or multipart) and on `PATCH /api/v1/items/{id}`. Send a day (`YYYY-MM-DD`), which expires at the start of the next day in your saved timezone, or an ISO timestamp with an offset (`2030-06-15T12:00:00Z`). Invalid values, timestamps without an offset and times that are not in the future get **422**. On `PATCH`, leave it out to keep the current value, or send `null` to clear it. Responses return UTC (or `null`) in `expires_at`.

```bash
curl -s "$ELESTASH_URL/api/v1/capture" \
  -H "Authorization: Bearer $ELESTASH_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"text": "Parking code 4821", "expires_at": "2030-06-15"}'

curl -s -X PATCH "$ELESTASH_URL/api/v1/items/1" \
  -H "Authorization: Bearer $ELESTASH_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"expires_at": null}'
```

**Result:** the first call returns **201 Created** with `"expires_at": "2030-06-16T04:00:00+00:00"` (timezone America/New_York); the second returns the item with `"expires_at": null`. The browser extension, email and chat capture do not set expirations yet.

**Create a reminder**

```bash
curl -s "$ELESTASH_URL/api/v1/reminders" \
  -H "Authorization: Bearer $ELESTASH_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"item_id": 1, "when": "tomorrow at 3pm"}'
```

**Result:** **201 Created** and a reminder for item 1 at 3 PM tomorrow in your timezone.

**Check your stash count and storage**

```bash
curl -s "$ELESTASH_URL/api/v1/usage" \
  -H "Authorization: Bearer $ELESTASH_TOKEN"
```

**Result:** **200 OK** with your own numbers only, for example `{"stashes": 128, "archived": 12, "trash": 3, "total_bytes": 412000000, "files_bytes": 405000000, "preview_bytes": 2000000, "text_bytes": 4800000, "embedding_bytes": 200000, "trash_bytes": 24000000}`. `stashes` counts items outside Trash (Archived included in it, also shown as `archived`); `trash` is the number of items in Trash. `total_bytes` is the sum of the four byte fields and includes Trash; `trash_bytes` is the part of it in Trash. Needs a token with `read` or full access (capture-only and tags-only tokens get `403`). The response is never cached. See [Stashes and storage](#your-data-and-account-safety) for what is counted.

For mobile capture, see the [iOS Shortcut guide](docs/IOS_SHORTCUT.md).

## Configuration

Settings are environment variables with the `ELESTASH_` prefix, read from the environment or a `.env` file. Copy [`.env.example`](.env.example) to `.env` to start. Legacy `CAPTURE_*` names still work; `ELESTASH_*` wins if both are set.

| Variable | Default | Description |
| --- | --- | --- |
| `ELESTASH_DATA_DIR` | `./data` (`/data` in the image) | Folder for the database, uploads, models and the generated secret key. |
| `ELESTASH_SECRET_KEY` | empty | Key used to encrypt connector secrets. Empty generates one and saves it to `<data dir>/.secret_key` (mode 600). Keep it: without it saved secrets cannot be read. |
| `ELESTASH_SETUP_CODE` | empty | Optional one-time code for automated first-run setup, 12–256 characters. Empty prints a random code in the container log at startup. Used only while no administrator exists; never logged; a value outside 12–256 characters stops startup on a fresh install. |
| `ELESTASH_HOST` | `0.0.0.0` | Address the server binds to. |
| `ELESTASH_PORT` | `27246` | Port the server listens on. |
| `ELESTASH_HOST_PORT` | `27246` | Docker Compose only: host port published for the container. |
| `ELESTASH_MAX_UPLOAD_MB` | `100` | Maximum upload size in MB. |
| `ELESTASH_WHISPER_MODEL` | `base` | faster-whisper model used for transcription. |
| `ELESTASH_EMBED_MODEL` | `BAAI/bge-small-en-v1.5` | Embedding model for semantic search. |
| `ELESTASH_DISABLE_LINK_PREVIEWS` | `false` | Turn off link preview fetching. |
| `ELESTASH_OCR` | `true` | Recognize text in images (Tesseract, runs on your server). `false` turns it off for everyone. Each user can also opt out in Settings. |
| `ELESTASH_PDF_PREVIEWS` | `true` | Render a first-page preview of PDFs for cards. `false` turns it off. |
| `ELESTASH_OCR_LANGS` | `eng` | Tesseract language codes, for example `eng+deu`. Only English data is bundled; other languages need their Tesseract language data installed. Unavailable languages are reported at startup. |
| `ELESTASH_OCR_BACKFILL` | `true` | After an upgrade, recognize text and render previews for existing images and PDFs, newest first, one at a time. `false` processes only new uploads and skips the one-time re-read of dark-background photos. |
| `ELESTASH_COOKIE_SECURE` | `false` | Always mark session cookies `Secure` and send HSTS. HTTPS requests (or `X-Forwarded-Proto: https` from a trusted proxy) enable both automatically. |
| `ELESTASH_TRUSTED_PROXIES` | empty | Comma-separated IPs or CIDR ranges of your reverse proxy. Empty ignores forwarded headers completely. An invalid value stops startup. |
| `ELESTASH_CLIENT_IP_HEADER` | `x-forwarded-for` | Header that carries the real client address: `x-forwarded-for` (read from the right, skipping trusted proxies) or `cf-connecting-ip`. Read only for requests from a trusted proxy. |
| `ELESTASH_ENABLE_API_DOCS` | `false` | Serve the interactive API docs at `/api/docs` and `/api/openapi.json`. |
| `ELESTASH_VAPID_SUBJECT` | `mailto:admin@example.com` | `mailto:` or `https://` contact for Web Push. An empty value uses the default. |
| `ELESTASH_ALLOW_PROXY_NETS` | empty | Comma-separated CIDR ranges that Elestash may fetch from in addition to public addresses, for example a proxy network. **Warning:** this can let Elestash reach private networks. Leave it empty unless you need it. |
| `ELESTASH_UPDATE_CHECK` | `true` | Once a day (and shortly after startup) the server downloads the latest version number from `raw.githubusercontent.com` (a public file, under 4 KB, no redirects followed) so administrators can see "update available". It sends no cookies, accounts, identifiers or your version. Set `false` to make no such request. |
| `ELESTASH_DISABLE_BACKGROUND` | `false` | Advanced, for tests and operations: turns off the background worker, connectors and reminder scheduler. Keep `false` for normal use. |

Email, Telegram, Slack and AI provider settings are configured in the web UI (Settings), not in environment variables. Models are downloaded into the data folder on first use, so the server needs internet access once.

**Apply settings:** for the prebuilt image, put a value after the `:-` in the Compose file, or set the variable in a `.env` file next to it. For a build from source with Docker, edit `.env`. Then run `docker compose up -d` again. The prebuilt Compose file passes only the variables listed in it; add another entry under `environment` to pass `ELESTASH_ALLOW_PROXY_NETS`.

## First run and users

1. Find the **setup code** in the container log (`docker logs elestash`) or use your `ELESTASH_SETUP_CODE`. Open the app and enter it on the setup screen to create the **administrator** account (it appears only once; passwords need at least 10 characters). The code stops working as soon as the account exists.
2. The administrator adds everyone else in **Settings → Users**. There is no public sign-up.
3. Each person has a **private library**: items, files, tags, search, reminders, checklists, trash and Ask-your-library are scoped to the signed-in user. Another user's items answer `404`.

Details:

- **Administrator**: can create, disable/re-enable, reset the password of, and remove users, and change server-wide settings (AI provider, email, Telegram and Slack connectors). The administrator **cannot read other people's libraries**, and the administrator account cannot be disabled or removed. Account management needs a signed-in browser session; API tokens never carry administrator rights.
- **Everyone** can change their own password, create their own API tokens, and set their own theme and timezone. The token scope called `admin` means "full access to my own library", not server administrator.
- **Disabling** a user ends their sessions, revokes their API tokens and blocks login. **Resetting** a password ends their sessions and revokes their tokens. **Removing** deletes their library, files, tags, reminders, tokens, links and chat/email mappings; user IDs are never reused. People can also delete their own account (see below).
- **Telegram and email**: the administrator links each sender address to one user. Messages land in that user's library; unlinked senders and disabled users are ignored. Reminders go only to the owner (by email, only to their linked address; the administrator's reminders use the configured "Admin reminders to" address).
- **Chat pairing**: each person links their own Telegram or Slack account in **Settings → Stash from Chat** with a one-time code (8 characters, works once, expires after 10 minutes, a new code replaces the old one; only a hash is stored). A code can never take over a chat account that already belongs to someone else, and wrong guesses are rate limited per sender and for the whole server. Telegram IDs the administrator set up earlier keep working.
- **API tokens** write into the library of the user who created them.
- The AI provider is one server-wide setting: when enabled, each user's questions and their own matching items are sent to it.
- `GET /health` is public and minimal (status, version, model-loaded flags); it contains no counts or user data.

## Your data and account safety

Except for the usage check, all of these need a signed-in **browser session** (API tokens get `403`) and, where you re-enter credentials, are rate limited.

**Stashes and storage** (Settings → Your data, top two rows). Shows how many stashes you have and about how much space they use. Any signed-in user sees only their own numbers, administrators included; there is no limit or quota. The count is every item you own outside Trash, Archived and Local only items included (so it can be higher than the main feed, which hides Archived); a hint shows how many are archived. Storage is calculated fresh each time Settings opens and shows "About" because it counts content, not disk blocks: the sizes of your original uploaded files, PDF preview images, stored text (titles, notes, extracted text, transcripts, recognized image text, link metadata, checklist items, tag, page and reminder names) and search embeddings. Trash is included in the total (its files stay on the server for 30 days) and a hint shows how much of the total is in Trash; permanently deleted items disappear from the next reading. Not counted: AI models, backups, the secret key, other people's data, link-preview images (loaded from other sites), temporary files, export ZIPs, offline queues on your devices, sessions and tokens, and database overhead such as indexes, the search index and free space. A file removed by hand from the server still counts until its item is permanently deleted. The total will therefore differ from the size of the Docker volume or an export ZIP. API: `GET /api/v1/usage`.

**Download my library** (Settings → Your data). Enter your password (and a two-factor code if it is on) and Elestash prepares one ZIP: `library.json` (items with extracted text and transcripts, checklists, tags, pages, links, reminders, preferences; `format_version` 1), `notes/` (one Markdown file per item) and `media/` (the original uploaded files), plus a `README.txt`. Trash is included only if you tick **Include Trash**. No passwords, sessions, tokens or connector secrets are included. The ZIP is built in a private temporary folder, can be downloaded once, and is deleted after 10 minutes or at the next server start. API: `POST /api/v1/export` (`password`, `include_trash`, `totp_code`), then `GET` the returned `download_url`.

**Sign out everywhere** (Settings → Account). Ends every web session, including this one. Tick **Also disconnect API tokens, browser extensions, and push notifications** to revoke those too; otherwise they stay active. Email, Telegram and Slack saving connections are separate: signing out never removes them, only deleting your account does (the administrator can also edit the email and Telegram links). API: `POST /api/v1/auth/logout-all` with `{"disconnect_integrations": false}`.

**Two-factor sign-in** (Settings → Account). Optional, per person, with any authenticator app (TOTP). Setup shows a secret key and an `otpauth://` link, asks for one code, then shows 8 one-time **recovery codes**; save them somewhere safe. Turning it on signs out your other devices. Sign-in then asks for a code after the password (an authenticator or recovery code); the same is required to export, disable two-factor, regenerate recovery codes or delete the account. API tokens and extension connections are not affected. The secret is encrypted at rest with the server secret key and recovery codes are stored only as hashes. API: `/api/v1/auth/totp/{setup,confirm,disable,recovery-codes}` and `POST /api/v1/auth/login/totp`.

If someone loses their authenticator **and** recovery codes:

- **A non-admin user**: the administrator opens Settings → Users and chooses **Reset 2FA** for them. That also signs them out.
- **The administrator**: on the server, run `docker exec <container> python -m backend.reset_totp <username>`. It works only with access to the server, turns two-factor off for that account and ends its sessions.

**Delete account** (Settings, last group, non-administrators only). Enter your password, a two-factor code if it is on, and type your exact username. Deletion is immediate and permanent: your items, archive, Trash, media files, search and AI data, reminders, push subscriptions, API tokens, extension connections, sessions, two-factor data, and chat and email mappings are all removed, and any waiting export is discarded. The account is disabled first so nothing can be added while it is removed. Download your library first. **Backups are not touched**: any server backup made earlier still contains your data until that backup is deleted. The administrator account cannot delete itself in this release (it can export its library and remove other users). API: `DELETE /api/v1/auth/account` with `{"password", "username", "totp_code"}`.

**Backups and two-factor:** a backup must include `.secret_key` (or you must keep the same `ELESTASH_SECRET_KEY`). Two-factor secrets are encrypted with it, so a restore without the key leaves everyone with two-factor on unable to sign in until the administrator resets it.

## Connectors

All connectors are off by default and are configured by the administrator in Settings. Each person links their own sender address or chat account.

- **Email**: Elestash reads a dedicated mailbox over IMAP (use an app password); mail from linked addresses is saved. Optional SMTP sends reminder emails. Setup: [docs/PORTAINER.md](docs/PORTAINER.md#part-5-turn-on-the-extras-all-optional-all-off-by-default).
- **Telegram**: message a bot you create with @BotFather. Elestash connects out, so no port forwarding is needed. Same guide.
- **Slack**: Socket Mode (no public URL). Create the app from [docs/slack-app-manifest.yaml](docs/slack-app-manifest.yaml), then paste the bot token (`xoxb-…`) and app-level token (`xapp-…`) in Settings → Slack App. People DM the app or use the **Stash in Elestash** message shortcut. Files are downloaded only from `https://files.slack.com`, never through redirects, and are subject to the same type and size checks as uploads. Bot messages, edits and deletions are ignored.
- **iOS Shortcut**: save from the share sheet through the HTTP API with a personal API token. See [docs/IOS_SHORTCUT.md](docs/IOS_SHORTCUT.md).

The browser extension needs no administrator setup: each person connects their own browser from **Settings → Browser extension**. See [docs/BROWSER_EXTENSION.md](docs/BROWSER_EXTENSION.md).

The capture API is `POST /api/v1/capture` (JSON or multipart); add `?sync=true` to wait for processing.

## More screenshots

| Feed (dark) | Board view with several tags |
| --- | --- |
| ![Feed, dark theme](docs/screenshots/feed-dark.png) | ![Board view filtered by several tags](docs/screenshots/board.png) |

| Search by words or meaning | Mobile |
| --- | --- |
| ![Search results for "bread recipe"](docs/screenshots/search.png) | ![Mobile feed, dark theme](docs/screenshots/mobile.png) |

![Settings](docs/screenshots/settings.png)

## Reverse proxy and HTTPS

Do not expose the port directly to the internet. Put Elestash behind an HTTPS reverse proxy or tunnel (Cloudflare Tunnel, Tailscale, Nginx Proxy Manager, Caddy and similar), then set `ELESTASH_COOKIE_SECURE=true`. Allow request bodies at least as large as `ELESTASH_MAX_UPLOAD_MB` (for Nginx, `client_max_body_size 110m;`).

**Trusted proxies.** Behind a proxy every request appears to come from the proxy, so login rate limiting would treat all visitors as one. Set `ELESTASH_TRUSTED_PROXIES` to the proxy's own address (or the narrowest range that holds only trusted containers; never `0.0.0.0/0`), and choose `ELESTASH_CLIENT_IP_HEADER`. Only requests arriving directly from a trusted address may say who the real visitor is.

**Cloudflare Tunnel.** Put `cloudflared` and Elestash on one shared Docker network, point the tunnel at `http://elestash:27246`, trust the cloudflared container's IP, and use `cf-connecting-ip`. Do not rely on a published port for this: Docker can rewrite the source address of published-port connections. The full walkthrough is in [docs/PORTAINER.md](docs/PORTAINER.md#part-6-https-do-this-if-you-will-use-it-away-from-home).

## Backups

Everything for all users is in the data folder: `elestash.db`, `uploads/`, `.secret_key` and `models/` (models can be skipped). Older installs may have `capture.db`; Elestash keeps using it. Keep `.secret_key`, because saved connector secrets and two-factor secrets cannot be read without it. Backups keep data that users later delete (including deleted accounts) until you remove the backup.

To back up, stop the container, copy the whole data folder, and start it again. To restore, stop the container, put the files back (owned by user 1000 for the image), and start it. With Docker Compose the data is in the `elestash_data` volume.

**Back up the Docker volume.** Run this in the folder with your Compose file:

```bash
docker compose stop
docker run --rm --user 0 --volumes-from elestash -v "$PWD":/backup --entrypoint sh "$(docker inspect --format '{{.Config.Image}}' elestash)" -c 'tar -czf /backup/elestash-backup.tar.gz -C /data .'
docker compose start
```

**Result:** `elestash-backup.tar.gz` in the current folder. Keep it private, because it contains your notes and secret key.

**Restore the Docker volume.** This replaces files in the volume with the same names from the backup.

```bash
docker compose stop
docker run --rm --user 0 --volumes-from elestash -v "$PWD":/backup:ro --entrypoint sh "$(docker inspect --format '{{.Config.Image}}' elestash)" -c 'tar -xzf /backup/elestash-backup.tar.gz -C /data && chown -R 1000:1000 /data'
docker compose start
```

## Upgrading

Back up first, then pull or rebuild and restart:

**Prebuilt image:**

```bash
docker compose pull && docker compose up -d
```

**Build from source:**

```bash
git pull && docker compose up -d --build
```

Existing installs need no action: if any user already exists, no setup code is generated or printed and login is unchanged. Only a fresh or fully reset data volume asks for a code.

For Portainer, redeploy the stack with **Re-pull image** on to update it (see [docs/PORTAINER.md](docs/PORTAINER.md#updating)). Database upgrades run automatically at startup.

- A single-user install moves to the multi-user layout on first start: everything goes to the first account (which becomes the administrator). Elestash first writes a private backup next to the database (`elestash.db.pre-multiuser-<time>.bak`, mode 600). The upgrade is one transaction and safe to repeat.
- Updating a multi-user install to the version with chat pairing adds one small table and likewise writes a backup first (`elestash.db.pre-v3-<time>.bak`).
- Updating to the version with expiration dates adds one nullable column (`items.expires_at`) and an index (schema version 12) and writes a backup first (`elestash.db.pre-v12-<time>.bak`). Existing items never expire. Rolling back to an older app version needs that backup.
- These backups contain all your notes; treat them like the database and delete them when you are happy.

See [CHANGELOG.md](CHANGELOG.md) for what changed.

## Security

- Per-user data isolation enforced in every database query, plus database triggers against cross-user links.
- API responses are `no-store`.
- Argon2id password hashing; SHA-256-hashed session and API tokens (API tokens are shown once).
- HttpOnly, SameSite=Lax cookies, with an optional `Secure` flag; same-origin check on cookie-authenticated writes.
- Login rate limiting.
- Optional two-factor sign-in (TOTP) with hashed recovery codes; secrets are Fernet-encrypted at rest. Export, sign-out-everywhere and account deletion are browser-session only and re-check the password (and two-factor code).
- A one-time setup code protects first-run administrator creation. It is held in memory, printed in the container log (anyone who can read the log can see it), cleared once the administrator exists, and limited to 5 wrong attempts per 5 minutes per client address.
- Connector secrets are Fernet-encrypted (key derived from `ELESTASH_SECRET_KEY`) and never returned by the API.
- SSRF guard on every fetch and redirect hop (public IPs only, connection pinned to the validated IP).
- Uploads restricted by extension, MIME type and size, stored under random UUID names, and served with `nosniff`.
- Forwarded headers are ignored unless the request comes from a configured trusted proxy. API docs are off by default.

**Known limits**: login rate limiting is per-process memory (it resets on restart). All `yt-dlp` traffic is forced through a loopback-only filtering proxy inside the app (public IPs only, ports 80/443, connection pinned to the validated IP, video hosts only), but that proxy trusts DNS answers the same way the link-preview guard does, so for defence in depth keep the container off networks with sensitive internal services. Cookies are marked `Secure` and HSTS is sent automatically on HTTPS requests (including `X-Forwarded-Proto: https` from a trusted proxy) or whenever `ELESTASH_COOKIE_SECURE=true`.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Troubleshooting

- **Container unhealthy or restarting**: read the container logs. The usual cause is the next item.
- **"Permission denied" writing `/data`**: the data folder must be owned by user 1000 (`chown -R 1000:1000 <folder>`). Docker named volumes get this right automatically.
- **"unauthorized" or "denied" pulling the image**: check the image name `ghcr.io/dukegoose/elestash:latest`. If Docker or Portainer has an old `ghcr.io` registry login, remove the outdated credentials and try again. Building from source is another option.
- **Page does not load**: check the container is running and nothing else uses the port.
- **Sessions do not stick over HTTPS, or login fails over plain HTTP**: `ELESTASH_COOKIE_SECURE=true` requires HTTPS.
- **Every visitor is rate limited together**: set `ELESTASH_TRUSTED_PROXIES` as described above.
- **Search or transcription is slow the first time**: models download on first use.
- **Slack or Telegram does not answer**: check the connector is Enabled with its tokens saved and that the person has paired their account. "Too many attempts" when pairing: wait about 10 minutes and create a fresh code.

## Development

Use Python 3.14 and Node 26 for development, matching Docker and CI. Python 3.13 or later remains supported.

```bash
uv sync
uv run pytest -q
cd frontend && npm ci && npm run build        # outputs frontend/dist, served by the backend
cd ..
ELESTASH_DATA_DIR=./data uv run python -m backend.main   # http://localhost:27246
```

Use `npm run dev` in `frontend/` for the Vite dev server. Tests use a fake embedder and transcriber, so they need no model downloads. CI runs the tests and the frontend build on every pull request and publishes the image only from `main`, version tags and manual runs.

**Browser extension:** see [extension/README.md](extension/README.md) for its tests and builds.

Layout: `backend/` is the FastAPI app (`db.py` is the repository layer), `frontend/` is the React + Vite + Tailwind PWA, `extension/` is the browser extension, `tests/` is the pytest suite, and `docs/` holds the guides. `Dockerfile`, `docker-compose.yml` (build from source), `docker-compose.install.yml` (prebuilt image, copy-paste) and `portainer-stack.yml` (unRaid/Portainer) cover deployment.

## Changelog

### 0.6.5 - 2027-01-01

- **Fix: search showed notes that did not match:** A search for a word or a `#tag` now shows only matching notes, ranked best first. See [Search and content processing](#search-and-content-processing).
- **Exact phrases and operators:** Put words in quotes to find an exact phrase, and combine terms with `AND`, `OR` and `NOT`. Select the **?** button beside the search box for the search rules. See [Search and content processing](#search-and-content-processing).

### 0.6.4 - 2026-12-30

- **Fix: image text lost on photos of a page on a dark background:** When you photograph a light page on a dark surface, such as a recipe card on a counter, Elestash now keeps the beginning of each line when it reads the text. The stored photo is not changed. See [Search and content processing](#search-and-content-processing).
- **One-time refresh of existing image text:** After upgrading, Elestash reads existing photos of this kind again in the background and updates search. The previous text stays if the new reading fails or finds nothing. See [Upgrading](#upgrading).

### 0.6.3 - 2026-12-30

- **Fix: update notice that never clears:** The update notice and **Check for updates** now report a new version only when a different build is waiting. If the same build is still waiting after **Reload**, the notice does not come back for it. See [Install as an app](#install-as-an-app).

### 0.6.2 - 2026-12-30

- **Stash count and storage in Settings:** **Settings → Your data** shows how many stashes you have, including archived items and excluding Trash, and about how much storage they use. Items in Trash are included in the storage total, and their share is shown separately. Each user sees only their own usage. See [Your data and account safety](#your-data-and-account-safety).
- **Fix: update notice stuck after Reload:** **Reload** now always opens the new version, even when another tab already took the update. **Check for updates** reports a new version only when one is actually waiting. See [Install as an app](#install-as-an-app).

### 0.6.1 - 2026-12-29

**Security & hardening**
- Enforced upload body size limits on chunked requests via pure-ASGI middleware, and automatically set `Secure` session cookies and HSTS on HTTPS requests (including behind trusted proxies).
- Hardened login rate limiting (Argon2 concurrency cap, race-free counting, IPv6 `/64` keys), redacted Telegram bot tokens from error logs, and rate-limited `/api/v1/ai/ask`.
- Hardened Docker Compose files (`init: true`, `cap_drop: [ALL]`, `no-new-privileges`) and pinned all CI actions to commit SHAs.

**Performance & reliability**
- Incremental LRU embedding cache safe across model dimension changes, lock-free password hashing, streaming file idempotency hashes, deterministic IPv4-first SSRF fetch fallback with a total deadline, and bounded search queries.
- Smart item-only polling, lazy-loaded secondary views, non-blocking service-worker precaching, and atomic offline-queue updates in the PWA.

**Browser extension 0.10.1**
- Disconnect clears drafts and last-capture metadata; account-mismatch reconnects revoke the unused token; atomic queue updates, chained forced retries, and clean release version names.

### 0.6.0 - 2026-12-29

**Installable web app (PWA)**
- Added **Install app** and **Installed version** rows to **Settings → General**, with an install button for Chrome and Edge, numbered steps for iPhone and iPad, and **Check for updates**.
- Added **Stash a note** and **Search** shortcuts to the app icon.
- When a new version is ready, a notice offers **Reload** or **Later**. Elestash never reloads automatically and warns before discarding unsaved changes.
- Improved installation behind access gateways such as Cloudflare Access, and added a notice when the gateway sign-in expires.
- Shared text and links wait in the composer if you are offline or need to sign in. Back navigation closes sheets and drawers, and clicking a reminder notification opens Reminders.

**Privacy**
- Signing out turns off push notifications on that device and clears cached app files and shared content.

See [Install as an app](#install-as-an-app).

### 0.5.0 - 2026-12-29

**Offline capture**
- The web app and installed PWA save notes and photos while the server is unreachable and send them automatically when it returns, without creating duplicates.
- Over HTTPS or localhost, Elestash can reopen offline to a limited capture screen. Only the public app files are cached, never library data. See [Privacy](docs/PRIVACY.md).
- The database upgrades automatically to schema version 15.

**Browser extension 0.10.0**
- Added optional custom headers so the extension can connect through an access gateway, with a **Cloudflare Access** preset. Headers are sent only over HTTPS to the configured server.
- Added the [remote access guide](docs/REMOTE_ACCESS.md).

**Fixes**
- Fixed the composer's **Expires** button highlight so its rounded background fully contains the label.

### 0.4.0 - 2026-12-29

**Image text search and PDF previews**
- Text in JPEG, PNG and WebP images is recognized locally with Tesseract and added to search. The Docker image now includes Tesseract.
- PDF cards show a preview of the first page, rendered locally with pypdfium2.

**Data ownership and account safety**
- Added a full library export as a ZIP file and **Sign out everywhere** in Settings.
- Added optional two-factor sign-in with an authenticator app and recovery codes.
- Users other than administrators can permanently delete their account and library.

**First-run setup protection**
- A fresh install requires a one-time setup code from the container log to create the administrator account. Automated installs can set `ELESTASH_SETUP_CODE`. Existing installs need no action.

**Expiration dates**
- Any item can have an optional expiration date. At the end of that day, the item moves to Trash and can be restored for 30 days.

**Upgrading**
- The database upgrades automatically to schema version 14 after writing a backup. Keep the server's secret key in your backups, because it is needed to read two-factor and connector secrets.

### 0.3.2 - 2026-12-29

**Linked items on cards**
- Cards with linked items show a link icon in the tag row. Click it to show only the linked items.
- API: items in `GET /api/v1/items` include `link_count`, and `linked_to=<item id>` lists only the items linked to that item.

**Update notice**
- Administrators see an "update available" button beside the logo when a newer version exists on `main`. Clicking it opens the changelog.
- The server checks once a day by fetching one public version file from GitHub, without sending cookies, identifiers or version information. Set `ELESTASH_UPDATE_CHECK=false` to disable the check.

**Navigation**
- **All Items** in the sidebar and mobile menu now returns to the main view like the logo, clearing search and filters and closing any open item. It is no longer highlighted while viewing a page.

### 0.3.1 - 2026-12-29

**Dependencies**
- Docker and CI now use Python 3.14 and Node 26. Python 3.13 or later remains supported.
- Updated the GitHub Actions used to build, test, and publish the app and browser extension.

**Fixes**
- Fixed the item list refresh, which failed once more than 200 items were loaded. It now reloads items in pages of up to 200.
- Web Push responses are no longer read past the size limit.

**Settings**
- Settings → Browser extension has **Download extension** and **Install steps** links above the pairing code controls.

**Sidebar**
- Clicking the Elestash logo (desktop or mobile) returns to the main items view from Settings or anywhere else, closes any open item, and clears search and filters.
- The desktop sidebar shows the app version (for example `v0.3.1`) next to the logo.

**Cards**
- Restyled cards: content comes first, followed by a quiet footer with tags, date, source and status.
- Note cards and the note drawer no longer show titles. Other item types show a title only when it adds information, such as a link preview title or an email subject.
- Card actions now live in one **More actions** menu (Move up, Move down, Pin, Mark done, Archive, Move to Trash; Restore and Delete forever in Trash).
- Non-note items have an optional title in the item drawer, with **Add title** and **Remove title**.
- Compact and Board cards show a content preview (text, checklist progress, thumbnail or link preview) instead of a title.
- Undo after moving an item to Trash now brings the card back right away.

### 0.3.0 - 2026-12-29

**Browser extension**
- Added the **Save to Elestash** browser extension for Chrome, Edge, Brave and Firefox: stash pages, selected text, links and images from the toolbar, by right-click, or with a keyboard shortcut.
- Added an offline queue for the extension that retries automatically without creating duplicates.
- Connect browsers with a one-time pairing code or a limited API token, and view or disconnect them in **Settings → Browser extension**.
- Added extension tests to CI and documented installation, use and privacy.

**Version**
- Set the app version to 0.3.0 across the backend, frontend and documentation.

**Web app**
- Removed the square focus outline from the new-note text box.

**Organization, views, reminders and branding**
- Added nested and hidden tags, filtering by several tags, pages, bulk actions with undo, and links between related items.
- Added List, Board, Calendar and Flex views, manual reordering, card colors, extra themes, font choices and printing.
- Added checklist sub-items, chat commands, automatic filing by keyword, and local suggestions.
- Added repeating reminders, delivery fallback across Telegram, Slack, email, Web Push and in-app, reminder commands, and an optional morning digest.
- Added the Elestash logo, icons and color palette, and a copy-paste Compose file for Docker and Portainer.

**Earlier changes**
- Relicensed Elestash under Apache-2.0 and added public documentation.
- Added multiple users with private libraries, Slack capture, custom date range search, trusted proxy settings and optional API docs.

See the [full changelog](CHANGELOG.md) for all changes.

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately as described in [SECURITY.md](SECURITY.md).

## License

Copyright 2026 onefortyseven creations llc.

Elestash is licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for the full text. Third-party dependencies remain under their own licenses.
