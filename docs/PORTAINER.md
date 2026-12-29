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

## Part 5: Turn on the extras (all optional, all off by default)

Open **Settings** in Elestash. Each section has an **Enabled** switch and a **Save** button. Passwords and keys are stored encrypted and never shown again (you will see "saved").

**Email Intake** (save things by emailing them). Use a mailbox just for this, with an *app password*, not your main password.
1. Turn **Enabled** on.
2. IMAP host and Port: from your email provider (for example `imap.gmail.com`, `993`).
3. Username and Password: the mailbox login (the app password).
4. Folder: `INBOX` is normal.
5. Allowed senders: the email addresses you will send from, separated by commas. Mail from anyone else is ignored.
6. Only if you want reminders by email: fill in SMTP host, SMTP port and "Send reminders to".
7. Click **Save**.

**Telegram Bot** (save things by messaging a bot).
1. In Telegram, message **@BotFather**, send `/newbot`, follow the steps, and copy the bot token.
2. Message **@userinfobot** to get your numeric user ID.
3. In Settings, turn **Enabled** on, paste the **Bot token**, and put your ID in **Allowed user IDs** (several IDs: separate with commas).
4. Switch **Reply on save** on if you want the bot to answer "saved".
5. Click **Save**. No port forwarding is needed. Anyone not on the list is ignored.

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

## Backups

Everything is in `/mnt/user/appdata/elestash` (`elestash.db`, `uploads/`, `.secret_key`, `models/`). Older installs may have `capture.db` instead of `elestash.db`; Elestash keeps using it. Keep `.secret_key`: without it the saved email, Telegram and AI secrets cannot be read.

1. In Portainer, stop the `elestash` container.
2. Copy the whole folder somewhere safe (or use unRaid's Appdata Backup plugin). You can skip `models/`.
3. Start the container again.

To restore, stop the container, put the files back, run `chown -R 1000:1000 /mnt/user/appdata/elestash`, and start it.

## Updating

1. Make a backup first.
2. In Portainer open **Stacks → elestash → Editor**.
3. Turn on **Re-pull image** (wording varies) and click **Update the stack**.
4. Database upgrades happen automatically when it starts.

## Troubleshooting

- **Container is "unhealthy" or keeps restarting**: open **Containers → elestash → Logs** and read the last lines. Most often it is one of the two items below.
- **"Permission denied" writing `/data`**: the folder is not owned by 1000:1000. Run `chown -R 1000:1000 /mnt/user/appdata/elestash` in the unRaid terminal, then restart the container.
- **"unauthorized" or "denied" when pulling the image**: the registry login is wrong. Check Part 2: the username is your GitHub username, the token has `read:packages`, has not expired, and the stack uses the ghcr.io registry. Fix it under **Registries**, then deploy again.
- **Page does not load**: check the container is running and nothing else uses port 27246.
