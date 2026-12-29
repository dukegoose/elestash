# Elestash

Open-source, self-hosted searchable capture app. Repo: https://github.com/dukegoose/elestash

Self-hosted, local-first searchable capture: notes, checklists, links, photos, voice, video, PDFs, email and Telegram messages in one library you can search by keyword **and by meaning**. Everything (search, embeddings, transcription) runs locally; AI Q&A is optional and off by default.

> The web app is a PWA in `frontend/` (React + Vite + Tailwind), built into the Docker image and served by the backend. The API is documented at `/api/docs`.

## Quick start

```bash
cp .env.example .env
docker compose up -d --build      # http://localhost:8787
```

First visit: create the admin account (`POST /api/v1/auth/setup`, only works once). See [docs/PORTAINER.md](docs/PORTAINER.md) for unRaid/Portainer, HTTPS, connectors and backups, and [docs/IOS_SHORTCUT.md](docs/IOS_SHORTCUT.md) for the iOS share sheet.

Development:

```bash
uv sync
uv run pytest -v
cd frontend && npm install && npm run build   # outputs frontend/dist, served by the backend
ELESTASH_DATA_DIR=./data uv run python -m backend.main   # port 8787
```

## Features

- **Capture**: `POST /api/v1/capture` (JSON or multipart) from web, PWA, iOS Shortcut, email, Telegram. Returns `201` immediately; transcription, link previews, PDF text and embeddings run in a background queue (`processing_status`: pending → processing → ready/partial/error). Add `?sync=true` to wait.
- **Auto-tags**: `#web #shortcut #email #telegram` (source), `#note #link #checklist #image #voice #video #file` (type), `#youtube #tiktok #instagram` (domain), plus your own `#hashtags`. Lines starting with `- ` become a checklist.
- **Search**: SQLite FTS5 + local ONNX embeddings (`BAAI/bge-small-en-v1.5`) fused with Reciprocal Rank Fusion. Date phrases work inside queries: `today`, `yesterday`, `this week`, `last 7 days`, `this month`, `last 30 days`.
- **Media**: faster-whisper transcription, yt-dlp video links (captions first, then audio → whisper; falls back to URL + `#needs-media`), PDF/text extraction, readable article archiving.
- **Reminders**: "tomorrow at 3pm", "in 2 hours", "next monday"; delivered via Telegram/email when enabled.
- **Trash**: deleted items stay 30 days, then are purged with their files.
- **Ask your library** (optional): any OpenAI-compatible endpoint (hosted or local, e.g. Ollama). Items marked `local_only` are never sent. No silent fallback to another provider; calls are recorded in `ai_audit_logs` (provider, action, item ids; never content or keys).

## Security model

Argon2id passwords · SHA-256-hashed session and API tokens (shown once) · HttpOnly + SameSite=Lax cookies · same-origin check on cookie-authenticated writes · login rate limiting · connector secrets Fernet-encrypted (key derived from `ELESTASH_SECRET_KEY`) and never returned by the API · SSRF guard on every fetch and redirect hop (public IPs only, connection pinned to the validated IP) · uploads restricted by extension + MIME + size, stored under random UUID names, served with `nosniff`.

Known limits: login rate limiting is per-process memory (resets on restart); `yt-dlp` does its own network fetching after the initial URL check, so keep the container on a network without sensitive internal services if you capture untrusted video links. There is no LICENSE file yet; it is intended to be released as free open source.

Configuration: `ELESTASH_*` environment variables (see `.env.example`). Legacy `CAPTURE_*` names still work; `ELESTASH_*` wins if both are set.

## Layout

`backend/` FastAPI app (`db.py` repository layer is the seam for a Phase 2 Postgres + pgvector swap), `tests/` pytest suite, `docs/`, `Dockerfile`, `docker-compose.yml`, `portainer-stack.yml`.
