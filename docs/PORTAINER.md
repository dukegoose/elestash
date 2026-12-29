# Install Elestash on unRaid with Portainer

No coding needed. You will use the unRaid web page, GitHub, and Portainer's web page. Allow about 20 minutes.

## Part 1: Make a folder for your data

Elestash keeps everything (database, uploads, secret key) in one folder. The program inside the container runs as **user 1000**, and it cannot save anything unless that user owns the folder.

1. Open the unRaid web page and go to **Tools → Terminal** (or open an SSH session).
2. Paste these two lines, one at a time, pressing Enter after each:
   ```
   mkdir -p /mnt/user/appdata/elestash
   chown -R 1000:1000 /mnt/user/appdata/elestash
   ```
   - No terminal? Create the folder `elestash` inside the `appdata` share (Shares tab, or Dynamix File Manager). Then, in Krusader or Dynamix File Manager, set the **owner to 1000 and group to 1000** (the "chown" / permissions option) on that folder, including everything inside it. If the tool has a permissions (chmod) option too, `755` is fine.
3. Check it: `ls -ld /mnt/user/appdata/elestash` should show `1000 1000`.

## Part 2: Let Portainer download the private image

The Elestash image lives on GitHub (ghcr.io) and is **private**, so Portainer needs a key to download it.

1. Sign in to GitHub. Click your picture → **Settings → Developer settings → Personal access tokens → Tokens (classic) → Generate new token (classic)**.
2. Name it `portainer-elestash`, choose an expiry, and tick **only `read:packages`**. Nothing else.
3. Click **Generate token** and copy it now. GitHub shows it only once.
4. In Portainer, open **Registries → Add registry → Custom registry** and fill in:
   - Name: `ghcr.io`
   - Registry URL: `ghcr.io`
   - Authentication: on
   - Username: your GitHub username
   - Password: the token you just copied
5. Click **Add registry**.

## Part 3: Create the stack

1. In Portainer, pick your unRaid environment, then **Stacks → Add stack**.
2. Name it `elestash`. Choose **Web editor**.
3. Open the file `portainer-stack.yml` from this repo, copy all of it, and paste it into the editor. It already points at `ghcr.io/dukegoose/elestash:latest` and at `/mnt/user/appdata/elestash`.
4. (Optional) Under **Environment variables**, add `ELESTASH_SECRET_KEY` with a long random value. Leave it out and Elestash makes one and stores it in the data folder. Other settings (`ELESTASH_MAX_UPLOAD_MB`, `ELESTASH_WHISPER_MODEL`, …) have good defaults. To use a different host port than 27246, add `ELESTASH_HOST_PORT` here.
5. If Portainer asks for a registry (for example "Registry" or "Use authentication when pulling"), pick the **ghcr.io** one you made in Part 2.
6. Click **Deploy the stack**.
7. Wait a minute. In **Containers**, `elestash` should turn **running** and then **healthy**.

The first time you search or transcribe, Elestash downloads its search and speech models (about 130 MB and more) into the data folder. The server needs internet for that once.

## Part 4: Create your account

1. In a browser, open `http://<unraid-ip>:27246` (for example `http://192.168.1.50:27246`).
2. The first-run screen asks you to create the admin account. Choose a username and a password of at least 10 characters.
3. That screen only appears once. After this, everyone has to sign in.
4. This first account is the **administrator**. It can add other people, but it cannot read their notes, and they cannot read yours.

## Adding other people (optional)

Elestash can be shared by a household or small team. Everyone gets their own private library. Nothing is shared between accounts.

1. Sign in as the administrator and open **Settings → Users**.
2. Under the list, type a username and a temporary password (10 characters or more) and click **Add user**. Tell the person their username and password.
3. They sign in, open **Settings → Account**, and change the password to one only they know.
4. To manage someone, tap their name in the list:
   - **Reset password**: use this if they forget it. They are signed out everywhere.
   - **Disable**: stops them signing in and signs them out. Their notes are kept. Click **Enable** to let them back in.
   - **Remove**: permanently deletes that person's notes, files, tags and reminders. This cannot be undone.
5. The administrator account itself cannot be disabled or removed, so you cannot lock yourself out.

There is no public sign-up. Only the administrator can add people.

## Part 5: Turn on the extras (all optional, all off by default)

Open **Settings** in Elestash. Each section has an **Enabled** switch and a **Save** button. Passwords and keys are stored encrypted and never shown again (you will see "saved").

**Email Intake** (save things by emailing them). Use a mailbox just for this, with an *app password*, not your main password.
1. Turn **Enabled** on.
2. IMAP host and Port: from your email provider (for example `imap.gmail.com`, `993`).
3. Username and Password: the mailbox login (the app password).
4. Folder: `INBOX` is normal.
5. Only if you want reminders by email: fill in SMTP host, SMTP port and "Admin reminders to" (that address receives the administrator's reminders only).
6. Click **Save**.
7. Under **Users**, tap each person, type the email address(es) they will send from in **Email addresses** (separate several with commas), and click **Save links**. Mail from that address goes into that person's library. Mail from any other address is ignored, and so is mail for a disabled person. An address can belong to only one person.

**Email reminder commands** ("remind me to ...", or a time reply) stay off until "Trusted authserv-id" (Email Intake) is set; they then run only when the topmost `Authentication-Results` header shows `dkim=pass`, `spf=pass` or `dmarc=pass` aligned with the sender's domain, with no failures. Set it to your mail server's identifier (the first token of that header, e.g. `mx.example.com`); only headers carrying exactly that id are trusted, so make sure your server adds one. Without a pass, the message is saved as an ordinary note and no reminder is created. Reminder confirmations are not emailed back.

Reminder emails go only to the person who owns the reminder, at their linked address. Someone with no linked address gets no reminder emails (they still get Telegram reminders if they have a linked Telegram ID).

**Telegram Bot** (save things by messaging a bot).
1. In Telegram, message **@BotFather**, send `/newbot`, follow the steps, and copy the bot token.
2. Message **@userinfobot** to get your numeric user ID.
3. In Settings, turn **Enabled** on and paste the **Bot token**.
4. Switch **Reply on save** on if you want the bot to answer "saved". Click **Save**.
5. Each person links their own Telegram: they sign in to Elestash, open **Settings → Stash from Chat**, click **Create pairing code**, then open a **private chat** with your bot and send the code (or `/start CODE`). The bot answers "Linked". The code works once and expires after 10 minutes. Their messages then go into their own library, and `/start` and `/stop` only affect the person who sent them. Anyone not linked is ignored. No port forwarding is needed.
6. To unlink, use **Unlink** in the same place. (Older setups where you typed Telegram IDs under **Users** keep working.)

**Slack App** (save things by messaging Elestash in Slack, or with the "Stash in Elestash" shortcut on any message).
1. Go to <https://api.slack.com/apps> → **Create New App** → **From a manifest**, choose your workspace, and paste the contents of `docs/slack-app-manifest.yaml` from the Elestash repository.
2. Click **Install to Workspace**, then copy the **Bot User OAuth Token** (starts with `xoxb-`).
3. On **Basic Information → App-Level Tokens**, click **Generate Token and Scopes**, add the scope `connections:write`, and copy the token (starts with `xapp-`).
4. In Elestash, open **Settings → Slack App**, turn **Enabled** on, paste both tokens, and click **Save**. It starts within a few seconds. No restart, no port forwarding.
5. Each person opens **Settings → Stash from Chat**, creates a pairing code, and sends it to the Elestash app as a direct message in Slack (Apps → Elestash → Messages). Then DMs to the app, and the **Stash in Elestash** shortcut (⋯ menu on a message), save into that person's own library with the `#slack` tag. Replies to the shortcut are private to the person who used it.

**AI Provider** (lets you ask questions about your library).
1. Turn **Enabled** on.
2. **Base URL** and **Model**: for OpenAI use `https://api.openai.com/v1` and a model such as `gpt-4o-mini`. For Ollama on your network use `http://<host>:11434/v1` and a model you have pulled (for example `llama3.1`).
3. **API key**: your key (leave blank for Ollama).
4. Click **Save**, then **Test Connection**.

Items you mark **Local only** are never sent to the AI provider.

## Part 6: HTTPS (do this if you will use it away from home)

Do not expose port 27246 directly to the internet. Pick one:
- **Cloudflare Tunnel**: run the `cloudflared` container on the same Docker network and point a public hostname at `http://elestash:27246`.
- **Tailscale**: install it on the unRaid server, then run `tailscale serve --bg 27246`. You get a private `https://…ts.net` address.
- **Nginx Proxy Manager**: add a Proxy Host that forwards to `<unraid-ip>:27246`, turn on SSL (Let's Encrypt), and under Advanced add `client_max_body_size 110m;` so uploads work.

Once HTTPS works, edit the stack and set the environment variable `ELESTASH_COOKIE_SECURE` to `true`, then update the stack.

### Telling Elestash who is really connecting (`ELESTASH_TRUSTED_PROXIES`)

Behind a proxy every request appears to come from the proxy, so the login rate limit would count all visitors as one. Set these in the stack's environment variables (all optional):

- `ELESTASH_TRUSTED_PROXIES`: comma-separated IP addresses or CIDR ranges of your reverse proxy, for example `172.20.0.5` or `172.20.0.0/29`. Empty (the default) means forwarded headers are ignored completely. An invalid value stops Elestash at startup. Only requests that arrive directly from one of these addresses are allowed to say who the real visitor is. Trust as little as possible: never `0.0.0.0/0`.
- `ELESTASH_CLIENT_IP_HEADER`: `x-forwarded-for` (default; Elestash reads it from the right and skips trusted proxies) or `cf-connecting-ip` (Cloudflare's header; read only when you choose it).
- `ELESTASH_ENABLE_API_DOCS`: `false` (default). Set `true` only if you want the interactive API docs at `/api/docs` and `/api/openapi.json`.

**Cloudflare Tunnel example.** Put `cloudflared` and Elestash on one shared Docker network (add the same user-defined network to both containers, and point the tunnel hostname at `http://elestash:27246`). Then:

1. Find the cloudflared address: `docker inspect cloudflared --format '{{json .NetworkSettings.Networks}}'` and read `IPAddress` for the shared network. To see the subnet and every container on it: `docker network inspect <network-name>`.
2. Set `ELESTASH_TRUSTED_PROXIES` to that single IP (for example `172.20.0.5`), or to the narrowest subnet that holds only trusted containers. Container IPs can change when recreated; a fixed IP in the network settings, or a small subnet, avoids surprises.
3. Set `ELESTASH_CLIENT_IP_HEADER=cf-connecting-ip`.
4. Set `ELESTASH_COOKIE_SECURE=true` (Cloudflare serves HTTPS).

Do not rely on a published port (`27246:27246`) for this: Docker can rewrite the source address of those connections to the bridge gateway (SNAT), so every visitor looks like one proxy address and trusting it would trust everyone on that path. Use the shared network, and do not publish the port to the internet.

**This home instance:** Stephen hosts Elestash on a subdomain of his home domain using his own Cloudflare Tunnel, and sets `ELESTASH_COOKIE_SECURE=true` once HTTPS works. Your address and tunnel will be different.

## Backups

Everything for all users is in `/mnt/user/appdata/elestash` (`elestash.db`, `uploads/`, `.secret_key`, `models/`). Older installs may have `capture.db` instead of `elestash.db`; Elestash keeps using it. Keep `.secret_key`: without it the saved email, Telegram, Slack and AI secrets cannot be read.

1. In Portainer, stop the `elestash` container.
2. Copy the whole folder somewhere safe (or use unRaid's Appdata Backup plugin). You can skip `models/`.
3. Start the container again.

To restore, stop the container, put the files back, run `chown -R 1000:1000 /mnt/user/appdata/elestash`, and start it.

## Updating

1. Make a backup first.
2. In Portainer open **Stacks → elestash → Editor**.
3. Turn on **Re-pull image** (wording varies) and click **Update the stack**.
4. Database upgrades happen automatically when it starts. When an older single-user install first starts on this version, everything moves to your account (which becomes the administrator) and Elestash first saves a private copy of the database in the data folder, named like `elestash.db.pre-multiuser-20261229-120000-000000.bak`. Keep it until you are happy, then delete it. It contains all your notes, so treat it like the database itself.

## Troubleshooting

- **Container is "unhealthy" or keeps restarting**: open **Containers → elestash → Logs** and read the last lines. Most often it is one of the two items below.
- **"Permission denied" writing `/data`**: the folder is not owned by 1000:1000. Run `chown -R 1000:1000 /mnt/user/appdata/elestash` in the unRaid terminal, then restart the container.
- **"unauthorized" or "denied" when pulling the image**: the registry login is wrong. Check Part 2: the username is your GitHub username, the token has `read:packages`, has not expired, and the stack uses the ghcr.io registry. Fix it under **Registries**, then deploy again.
- **Slack does not answer**: check Settings → Slack App is Enabled with both tokens saved, and that the app manifest was applied (Socket Mode on, `message.im` event, the three bot scopes). Then look at **Containers → elestash → Logs** for "slack connection failed". If a person's DMs are ignored they have not paired yet.
- **"Too many attempts" when pairing**: wait about 10 minutes, then create a fresh code.
- **Page does not load**: check the container is running and nothing else uses port 27246.

## Lock-screen reminders (Web Push) and the morning digest

- **Push needs HTTPS.** Browsers only allow service workers and push on `https://` addresses (and `localhost`). A plain LAN `http://` address will show "Enable push" greyed out. Use a reverse proxy with a certificate, Tailscale (`tailscale serve`) or a Cloudflare Tunnel, as in Part 6.
- Push messages only say "You have a reminder". Elestash generates its own VAPID key on first use and stores the private half encrypted. Optionally set `ELESTASH_VAPID_SUBJECT` to a `mailto:` or `https:` contact for push services.
- Push endpoints must be public `https` addresses on port 443; the server re-checks them on every send and never follows redirects.
- Delivery falls back along your channel order (Settings → Reminders), e.g. Push → Telegram/Slack → Email → in-app.
- **Morning digest** (Settings → Notifications): off by default, 08:00 in your timezone, sent once per day by chat or email (the other is the fallback).
- **Email commands** ("list reminders", "cancel 3", "move 3 to tomorrow 5pm") work only for senders whose mail passes the Trusted authserv-id check; replies go only to that sender.
