# Elestash

Elestash is an open-source, self-hosted app for saving and searching notes, links, voice, video and files. Repo: https://github.com/dukegoose/elestash

Self-hosted, local-first searchable capture: notes, checklists, links, photos, voice, video, PDFs, email and Telegram messages in one library you can search by keyword **and by meaning**. Everything (search, embeddings, transcription) runs locally; AI Q&A is optional and off by default.

> The web app is a PWA in `frontend/` (React + Vite + Tailwind), built into the Docker image and served by the backend. The API is documented at `/api/docs`.

## Quick start

```bash
cp .env.example .env
docker compose up -d --build      # http://localhost:27246
```

To publish on a different host port, set `ELESTASH_HOST_PORT` in `.env`.

First visit: create the administrator account on the setup screen (it only appears once). The administrator then adds everyone else in Settings → Users; there is no public sign-up. See [docs/PORTAINER.md](docs/PORTAINER.md) for unRaid/Portainer, HTTPS, connectors and backups, and [docs/IOS_SHORTCUT.md](docs/IOS_SHORTCUT.md) for the iOS share sheet.

Development:

```bash
uv sync
uv run pytest -v
cd frontend && npm install && npm run build   # outputs frontend/dist, served by the backend
ELESTASH_DATA_DIR=./data uv run python -m backend.main   # port 27246
```

## Features

- **Capture**: `POST /api/v1/capture` (JSON or multipart) from web, PWA, iOS Shortcut, email, Telegram. Returns `201` immediately; transcription, link previews, PDF text and embeddings run in a background queue (`processing_status`: pending → processing → ready/partial/error). Add `?sync=true` to wait.
- **Auto-tags**: `#web #shortcut #email #telegram` (source), `#note #link #checklist #image #voice #video #file` (type), `#youtube #tiktok #instagram` (domain), plus your own `#hashtags`. Lines starting with `- ` become a checklist.
- **Search**: SQLite FTS5 + local ONNX embeddings (`BAAI/bge-small-en-v1.5`) fused with Reciprocal Rank Fusion. Date phrases work inside queries: `today`, `yesterday`, `this week`, `last 7 days`, `this month`, `last 30 days`.
- **Media**: faster-whisper transcription, yt-dlp video links (captions first, then audio → whisper; falls back to URL + `#needs-media`), PDF/text extraction, readable article archiving.
- **Reminders**: "tomorrow at 3pm", "in 2 hours", "next monday"; delivered via Telegram/email when enabled.
- **Trash**: deleted items stay 30 days, then are purged with their files.
- **Ask your library** (optional): any OpenAI-compatible endpoint (hosted or local, e.g. Ollama). Items marked `local_only` are never sent. No silent fallback to another provider; calls are recorded in `ai_audit_logs` (provider, action, item ids; never content or keys).

## Multiple users

One Elestash instance can serve several people, each with a **private library**: items, files, tags, search, reminders, checklists, trash and Ask-your-library are all scoped to the signed-in user, and another user's items, files or tag IDs answer `404`. Nothing is shared between users yet.

- **Administrator**: the first account. Only the administrator can create, disable/re-enable, reset the password of, and remove users (Settings → Users, or `/api/v1/users`), and change server-wide settings (AI provider, email and Telegram connectors). The administrator **cannot read other people's libraries**, and the administrator account cannot be disabled or removed. Account management needs a signed-in browser session; API tokens never carry administrator rights.
- **Everyone** can change their own password (current password required), create their own API tokens, and set their own theme and timezone. The token scope called `admin` means "full access to my own library", not server administrator.
- **Disabling** a user ends their sessions, revokes their API tokens and blocks login. **Resetting** a password ends their sessions and revokes their tokens. **Removing** deletes their library, files, tags, reminders, tokens and links; user IDs are never reused.
- **Telegram and email**: the administrator links each Telegram user ID and each sender address to one user. Messages land in that user's library; unlinked senders and disabled users are ignored. `/start` and `/stop` apply to the Telegram user who sent them. Reminders go only to the owner: to their linked Telegram IDs, and by email only to their linked address (the administrator's reminders use the configured "Admin reminders to" address).
- **API tokens** write into the library of the user who created them.
- **Upgrading** a single-user install: everything moves to the first account (which becomes the administrator), including preferences and the old allowed Telegram IDs and senders. Before changing anything Elestash writes a private backup next to the database (`elestash.db.pre-multiuser-<time>.bak`, mode 600). The upgrade is one transaction and safe to repeat.
- The AI provider is one server-wide setting: when enabled, each user's questions and their own matching items are sent to it. Items marked Local only are never sent.
- `GET /health` is public and minimal (status, version, model-loaded flags); it contains no counts or user data.

## Security model

Per-user data isolation enforced in every database query (plus database triggers against cross-user links) · API responses are `no-store` · Argon2id passwords · SHA-256-hashed session and API tokens (shown once) · HttpOnly + SameSite=Lax cookies · same-origin check on cookie-authenticated writes · login rate limiting · connector secrets Fernet-encrypted (key derived from `ELESTASH_SECRET_KEY`) and never returned by the API · SSRF guard on every fetch and redirect hop (public IPs only, connection pinned to the validated IP) · uploads restricted by extension + MIME + size, stored under random UUID names, served with `nosniff`.

Known limits: login rate limiting is per-process memory (resets on restart); all `yt-dlp` traffic is forced through a loopback-only filtering proxy inside the app (public IPs only, ports 80/443, connection pinned to the validated IP, video hosts only), but the proxy trusts DNS answers the same way the link-preview guard does, so for defence in depth keep the container off networks with sensitive internal services. There is no LICENSE file yet; it is intended to be released as free open source.

Configuration: `ELESTASH_*` environment variables (see `.env.example`). Legacy `CAPTURE_*` names still work; `ELESTASH_*` wins if both are set.

## Layout

`backend/` FastAPI app (`db.py` repository layer is the seam for a Phase 2 Postgres + pgvector swap), `tests/` pytest suite, `docs/`, `Dockerfile`, `docker-compose.yml`, `portainer-stack.yml`.
