# Deploy on unRaid with Portainer

## 1. Prepare storage (unRaid)

```bash
mkdir -p /mnt/user/appdata/elestash
chown -R 1000:1000 /mnt/user/appdata/elestash     # container runs as uid 1000 (user `elestash`)
```

## 2. Create the stack

**Option A – Git (recommended; Portainer builds the image).** Stacks → Add stack → *Repository*: your repo URL, compose path `portainer-stack.yml`.

**Option B – Web editor.** Build and push the image first (`docker build -t <registry>/elestash:latest . && docker push …`), then Stacks → Add stack → *Web editor*, paste `portainer-stack.yml`, delete the `build:` block and set `image:` to your tag.

In the file, comment out `- elestash_data:/data` and enable `- /mnt/user/appdata/elestash:/data` for an unRaid-visible bind mount.

Under *Environment variables* optionally set `ELESTASH_SECRET_KEY` (leave blank to auto-generate; stored in `/data/.secret_key`), `ELESTASH_WHISPER_MODEL`, `ELESTASH_MAX_UPLOAD_MB`. See `.env.example` for all of them.

Deploy. The first search/transcription downloads the embedding (~130 MB) and Whisper models into `/data/models` (needs internet once).

## 3. First admin account

Open `http://<unraid-ip>:8787`. Until the web UI ships, use the API docs at `/api/docs`, or:

```bash
curl -X POST http://<unraid-ip>:8787/api/v1/auth/setup -H 'Content-Type: application/json' \
  -d '{"username":"you","password":"at-least-10-characters"}'
```

Setup only works while no user exists. Afterwards `GET /api/v1/auth/setup-status` returns `{"setup_required": false}`.

## 4. HTTPS (required for iOS Shortcuts away from home; set `ELESTASH_COOKIE_SECURE=true` afterwards)

- **Cloudflare Tunnel**: add the `cloudflared` container; public hostname → `http://elestash:8787` (same Docker network). Put Cloudflare Access in front if you like.
- **Tailscale**: `tailscale serve --bg 8787` on the unRaid host (or `tailscale funnel` only if you really want it public). Reach it at `https://<host>.<tailnet>.ts.net`.
- **Nginx Proxy Manager**: Proxy Host → forward to `<unraid-ip>:8787`, enable SSL (Let's Encrypt), turn on *Websockets* and *Block common exploits*, and raise *client_max_body_size* (Advanced: `client_max_body_size 110m;`) to match `ELESTASH_MAX_UPLOAD_MB`.

Do not expose port 8787 directly to the internet without TLS.

## 5. Connectors (all off by default)

Configure via `PUT /api/v1/settings/connectors/{imap|telegram|ai}` (secrets are encrypted; reading settings only reports `*_set: true`). Send an empty secret to keep the stored one.

**IMAP email intake** – use a dedicated mailbox and an app password:

```bash
curl -X PUT $URL/api/v1/settings/connectors/imap -H 'Content-Type: application/json' -b cookies.txt -d '{
 "enabled":true,"host":"imap.example.com","port":993,"username":"elestash@example.com","password":"APP-PASSWORD",
 "allowed_senders":["you@example.com"],"poll_seconds":120}'
```

Only allowlisted senders are captured (mail failing SPF/DKIM/DMARC per the `Authentication-Results` header is rejected). Subject → title, signatures and quoted replies are stripped, each attachment becomes a linked item, tag `#email`. Optional email reminders: also set `smtp_host`, `smtp_port`, `notify_to`.

**Telegram** – create a bot with @BotFather, find your numeric user id (e.g. via @userinfobot):

```bash
curl -X PUT $URL/api/v1/settings/connectors/telegram -H 'Content-Type: application/json' -b cookies.txt \
 -d '{"enabled":true,"bot_token":"123456:ABC...","allowed_user_ids":[123456789],"confirm":true}'
```

The bot only makes outbound requests (long-polling), so no port forwarding or webhook is needed. Everyone not on the allowlist is silently ignored. Commands: `/start`, `/stop` (pause saving), `/help`.

**AI (optional)** – any OpenAI-compatible server. Local Ollama: `base_url` `http://<host>:11434/v1`, model `llama3.1`, blank `api_key`. Hosted: `https://api.openai.com/v1` + key. Then `POST /api/v1/settings/test-ai` and use `POST /api/v1/ai/ask {"question": "..."}`. Mark sensitive items `local_only: true` and they are never sent to any provider.

## 6. Backup, restore, upgrade

Everything lives in `/data` (`capture.db`, `uploads/`, `.secret_key`, `models/`).

```bash
docker stop elestash
tar czf elestash-backup-$(date +%F).tgz -C /mnt/user/appdata/elestash --exclude=models .
docker start elestash
```

Restore: stop the container, extract the archive into the data directory (keep `.secret_key`, otherwise connector secrets cannot be decrypted), fix ownership (`chown -R 1000:1000`), start. Hot backup alternative: `sqlite3 capture.db ".backup backup.db"` plus copying `uploads/`.

Upgrade: back up, then in Portainer *Pull and redeploy* the stack (Git) or push a new image and *Update the stack* with *Re-pull image*. Schema migrations run automatically at startup. Roll back by restoring the backup and the previous image tag.
