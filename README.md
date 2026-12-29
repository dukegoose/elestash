# Elestash

Elestash is a self-hosted, local-first app for saving and searching notes, checklists, links, photos, voice, video, PDFs, email and chat messages in one library you can search by keyword **and by meaning**. Search, embeddings and transcription run on your own server; AI question answering is optional and off by default. One instance can serve a household or small team, with a private library for each person.

## Features

- **Capture** from the web app (a PWA), an iOS Shortcut, email, Telegram, Slack or the HTTP API. Capture returns immediately; transcription, link previews, PDF text and embeddings run in a background queue.
- **Auto-tags**: source (`#web #shortcut #email #telegram #slack`), type (`#note #link #checklist #image #voice #video #file`), domain (`#youtube #tiktok #instagram`), plus your own `#hashtags`. Lines starting with `- ` become a checklist.
- **Hybrid search**: SQLite FTS5 plus local ONNX embeddings (`BAAI/bge-small-en-v1.5`), fused with Reciprocal Rank Fusion. Date phrases work inside queries (`today`, `yesterday`, `this week`, `last 7 days`, `this month`, `last 30 days`), and there is a custom date range filter.
- **Media**: faster-whisper transcription, yt-dlp video links (captions first, then audio → whisper; falls back to the URL plus `#needs-media`), PDF and text extraction, readable article archiving.
- **Reminders**: "tomorrow at 3pm", "in 2 hours", "next monday", delivered through Telegram or email when enabled.
- **Trash**: deleted items stay for 30 days, then are purged with their files.
- **Ask your library** (optional): any OpenAI-compatible endpoint, hosted or local (for example Ollama). Items marked *Local only* are never sent. There is no silent fallback to another provider, and calls are recorded in `ai_audit_logs` (provider, action, item ids; never content or keys).
- **Multiple users** with private libraries and an administrator who manages accounts.

## Screenshots

| Desktop (light) | Desktop (dark) |
| --- | --- |
| ![Desktop, light theme](docs/screenshots/desktop-light.png) | ![Desktop, dark theme](docs/screenshots/desktop-dark.png) |

| Mobile | Search with date filter | Settings |
| --- | --- | --- |
| ![Mobile](docs/screenshots/mobile.png) | ![Search with date filter](docs/screenshots/search-date-filter.png) | ![Settings](docs/screenshots/settings.png) |

## Requirements

- **To run**: Docker with Compose. The published image is `linux/amd64` only.
- **To develop**: Python 3.13, [uv](https://docs.astral.sh/uv/), Node 22 and ffmpeg.

## Quick start (Docker Compose, from source)

```bash
git clone https://github.com/dukegoose/elestash.git
cd elestash
cp .env.example .env
docker compose up -d --build      # http://localhost:27246
```

Data lives in the `elestash_data` Docker volume. To publish on a different host port, set `ELESTASH_HOST_PORT` in `.env`.

## Portainer / unRaid

[docs/PORTAINER.md](docs/PORTAINER.md) is a step-by-step guide for deploying the prebuilt image with `portainer-stack.yml`, including the data folder permissions (the container runs as user 1000), HTTPS, connectors, backups and updates.

The image is published to `ghcr.io/dukegoose/elestash`. While the repository and package are private, Portainer needs a registry login (a GitHub token with `read:packages`); the guide explains how. After a public release, the image can be pulled without credentials if the package is made public.

## First run and users

1. Open the app and create the **administrator** account on the setup screen (it appears only once; passwords need at least 10 characters).
2. The administrator adds everyone else in **Settings → Users**. There is no public sign-up.
3. Each person has a **private library**: items, files, tags, search, reminders, checklists, trash and Ask-your-library are scoped to the signed-in user. Another user's items answer `404`.

Details:

- **Administrator**: can create, disable/re-enable, reset the password of, and remove users, and change server-wide settings (AI provider, email, Telegram and Slack connectors). The administrator **cannot read other people's libraries**, and the administrator account cannot be disabled or removed. Account management needs a signed-in browser session; API tokens never carry administrator rights.
- **Everyone** can change their own password, create their own API tokens, and set their own theme and timezone. The token scope called `admin` means "full access to my own library", not server administrator.
- **Disabling** a user ends their sessions, revokes their API tokens and blocks login. **Resetting** a password ends their sessions and revokes their tokens. **Removing** deletes their library, files, tags, reminders, tokens and links; user IDs are never reused.
- **Telegram and email**: the administrator links each sender address to one user. Messages land in that user's library; unlinked senders and disabled users are ignored. Reminders go only to the owner (by email, only to their linked address; the administrator's reminders use the configured "Admin reminders to" address).
- **Chat pairing**: each person links their own Telegram or Slack account in **Settings → Stash from Chat** with a one-time code (8 characters, works once, expires after 10 minutes, a new code replaces the old one; only a hash is stored). A code can never take over a chat account that already belongs to someone else, and wrong guesses are rate limited per sender and for the whole server. Telegram IDs the administrator set up earlier keep working.
- **API tokens** write into the library of the user who created them.
- The AI provider is one server-wide setting: when enabled, each user's questions and their own matching items are sent to it.
- `GET /health` is public and minimal (status, version, model-loaded flags); it contains no counts or user data.

## Configuration

Settings are environment variables with the `ELESTASH_` prefix, read from the environment or a `.env` file. Copy [`.env.example`](.env.example) to `.env` to start. Legacy `CAPTURE_*` names still work; `ELESTASH_*` wins if both are set.

| Variable | Default | Description |
| --- | --- | --- |
| `ELESTASH_DATA_DIR` | `./data` (`/data` in the image) | Folder for the database, uploads, models and the generated secret key. |
| `ELESTASH_SECRET_KEY` | empty | Key used to encrypt connector secrets. Empty generates one and saves it to `<data dir>/.secret_key` (mode 600). Keep it: without it saved secrets cannot be read. |
| `ELESTASH_HOST` | `0.0.0.0` | Address the server binds to. |
| `ELESTASH_PORT` | `27246` | Port the server listens on. |
| `ELESTASH_HOST_PORT` | `27246` | Docker Compose only: host port published for the container. |
| `ELESTASH_MAX_UPLOAD_MB` | `100` | Maximum upload size in MB. |
| `ELESTASH_WHISPER_MODEL` | `base` | faster-whisper model used for transcription. |
| `ELESTASH_EMBED_MODEL` | `BAAI/bge-small-en-v1.5` | Embedding model for semantic search. |
| `ELESTASH_DISABLE_LINK_PREVIEWS` | `false` | Turn off link preview fetching. |
| `ELESTASH_COOKIE_SECURE` | `false` | Mark session cookies `Secure`. Set `true` once you serve Elestash over HTTPS. |
| `ELESTASH_TRUSTED_PROXIES` | empty | Comma-separated IPs or CIDR ranges of your reverse proxy. Empty ignores forwarded headers completely. An invalid value stops startup. |
| `ELESTASH_CLIENT_IP_HEADER` | `x-forwarded-for` | Header that carries the real client address: `x-forwarded-for` (read from the right, skipping trusted proxies) or `cf-connecting-ip`. Read only for requests from a trusted proxy. |
| `ELESTASH_ENABLE_API_DOCS` | `false` | Serve the interactive API docs at `/api/docs` and `/api/openapi.json`. |

Email, Telegram, Slack and AI provider settings are configured in the web UI (Settings), not in environment variables. Models are downloaded into the data folder on first use, so the server needs internet access once.

## Reverse proxy and HTTPS

Do not expose the port directly to the internet. Put Elestash behind an HTTPS reverse proxy or tunnel (Cloudflare Tunnel, Tailscale, Nginx Proxy Manager, Caddy and similar), then set `ELESTASH_COOKIE_SECURE=true`. Allow request bodies at least as large as `ELESTASH_MAX_UPLOAD_MB` (for Nginx, `client_max_body_size 110m;`).

**Trusted proxies.** Behind a proxy every request appears to come from the proxy, so login rate limiting would treat all visitors as one. Set `ELESTASH_TRUSTED_PROXIES` to the proxy's own address (or the narrowest range that holds only trusted containers; never `0.0.0.0/0`), and choose `ELESTASH_CLIENT_IP_HEADER`. Only requests arriving directly from a trusted address may say who the real visitor is.

**Cloudflare Tunnel.** Put `cloudflared` and Elestash on one shared Docker network, point the tunnel at `http://elestash:27246`, trust the cloudflared container's IP, and use `cf-connecting-ip`. Do not rely on a published port for this: Docker can rewrite the source address of published-port connections. The full walkthrough is in [docs/PORTAINER.md](docs/PORTAINER.md#part-6-https-do-this-if-you-will-use-it-away-from-home).

## Backups

Everything for all users is in the data folder: `elestash.db`, `uploads/`, `.secret_key` and `models/` (models can be skipped). Older installs may have `capture.db`; Elestash keeps using it. Keep `.secret_key`, because saved connector secrets cannot be read without it.

To back up, stop the container, copy the whole data folder, and start it again. To restore, stop the container, put the files back (owned by user 1000 for the image), and start it. With Docker Compose the data is in the `elestash_data` volume.

## Upgrading

Back up first, then pull or rebuild and restart:

```bash
git pull && docker compose up -d --build     # Compose from source
```

For Portainer, re-pull the image and update the stack (see [docs/PORTAINER.md](docs/PORTAINER.md#updating)). Database upgrades run automatically at startup.

- A single-user install moves to the multi-user layout on first start: everything goes to the first account (which becomes the administrator). Elestash first writes a private backup next to the database (`elestash.db.pre-multiuser-<time>.bak`, mode 600). The upgrade is one transaction and safe to repeat.
- Updating a multi-user install to the version with chat pairing adds one small table and likewise writes a backup first (`elestash.db.pre-v3-<time>.bak`).
- These backups contain all your notes; treat them like the database and delete them when you are happy.

See [CHANGELOG.md](CHANGELOG.md) for what changed.

## Troubleshooting

- **Container unhealthy or restarting**: read the container logs. The usual cause is the next item.
- **"Permission denied" writing `/data`**: the data folder must be owned by user 1000 (`chown -R 1000:1000 <folder>`). Docker named volumes get this right automatically.
- **"unauthorized" or "denied" pulling the image**: while the package is private, the registry login is wrong or the token lacks `read:packages` or has expired. Building from source avoids the registry.
- **Page does not load**: check the container is running and nothing else uses the port.
- **Sessions do not stick over HTTPS, or login fails over plain HTTP**: `ELESTASH_COOKIE_SECURE=true` requires HTTPS.
- **Every visitor is rate limited together**: set `ELESTASH_TRUSTED_PROXIES` as described above.
- **Search or transcription is slow the first time**: models download on first use.
- **Slack or Telegram does not answer**: check the connector is Enabled with its tokens saved and that the person has paired their account. "Too many attempts" when pairing: wait about 10 minutes and create a fresh code.

## Connectors

All connectors are off by default and are configured by the administrator in Settings. Each person links their own sender address or chat account.

- **Email**: Elestash reads a dedicated mailbox over IMAP (use an app password); mail from linked addresses is saved. Optional SMTP sends reminder emails. Setup: [docs/PORTAINER.md](docs/PORTAINER.md#part-5-turn-on-the-extras-all-optional-all-off-by-default).
- **Telegram**: message a bot you create with @BotFather. Elestash connects out, so no port forwarding is needed. Same guide.
- **Slack**: Socket Mode (no public URL). Create the app from [docs/slack-app-manifest.yaml](docs/slack-app-manifest.yaml), then paste the bot token (`xoxb-…`) and app-level token (`xapp-…`) in Settings → Slack App. People DM the app or use the **Stash in Elestash** message shortcut. Files are downloaded only from `https://files.slack.com`, never through redirects, and are subject to the same type and size checks as uploads. Bot messages, edits and deletions are ignored.
- **iOS Shortcut**: save from the share sheet through the HTTP API with a personal API token. See [docs/IOS_SHORTCUT.md](docs/IOS_SHORTCUT.md).

The capture API is `POST /api/v1/capture` (JSON or multipart); add `?sync=true` to wait for processing.

## Security

- Per-user data isolation enforced in every database query, plus database triggers against cross-user links.
- API responses are `no-store`.
- Argon2id password hashing; SHA-256-hashed session and API tokens (API tokens are shown once).
- HttpOnly, SameSite=Lax cookies, with an optional `Secure` flag; same-origin check on cookie-authenticated writes.
- Login rate limiting.
- Connector secrets are Fernet-encrypted (key derived from `ELESTASH_SECRET_KEY`) and never returned by the API.
- SSRF guard on every fetch and redirect hop (public IPs only, connection pinned to the validated IP).
- Uploads restricted by extension, MIME type and size, stored under random UUID names, and served with `nosniff`.
- Forwarded headers are ignored unless the request comes from a configured trusted proxy. API docs are off by default.

**Known limits**: login rate limiting is per-process memory (it resets on restart). All `yt-dlp` traffic is forced through a loopback-only filtering proxy inside the app (public IPs only, ports 80/443, connection pinned to the validated IP, video hosts only), but that proxy trusts DNS answers the same way the link-preview guard does, so for defence in depth keep the container off networks with sensitive internal services. Cookies are not marked `Secure` until you set `ELESTASH_COOKIE_SECURE=true`.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Development

```bash
uv sync
uv run pytest -q
cd frontend && npm ci && npm run build        # outputs frontend/dist, served by the backend
cd ..
ELESTASH_DATA_DIR=./data uv run python -m backend.main   # http://localhost:27246
```

Use `npm run dev` in `frontend/` for the Vite dev server. Tests use a fake embedder and transcriber, so they need no model downloads. CI runs the tests and the frontend build on every pull request and publishes the image only from `main`, version tags and manual runs.

Layout: `backend/` is the FastAPI app (`db.py` is the repository layer), `frontend/` is the React + Vite + Tailwind PWA, `tests/` is the pytest suite, and `docs/` holds the guides. `Dockerfile`, `docker-compose.yml` (build from source) and `portainer-stack.yml` (prebuilt image) cover deployment.

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately as described in [SECURITY.md](SECURITY.md).

## License

Copyright 2026 onefortyseven creations llc.

Elestash is licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for the full text. Third-party dependencies remain under their own licenses.
