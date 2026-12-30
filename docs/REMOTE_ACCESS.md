# Remote access for the browser extension

The Save to Elestash extension needs to reach your Elestash server over HTTPS. This guide covers four setups. All addresses are examples; replace them with your own.

The extension sends a Bearer token, no cookies, and never follows redirects. Anything in front of Elestash that answers with a login page or redirect will make the connection fail, so the gateway has to let the extension's requests (`/api/v1/extension/*`) through.

> **Never expose plain HTTP to the internet.** Anyone on the path can read your token and what you save. Use HTTPS, or a private network such as Tailscale. The extension refuses custom headers over HTTP.

## 1. Tailscale (recommended for personal use)

No gateway, no public address, and no custom headers.

1. Install Tailscale on the Elestash server and on the device running the browser, and sign in to the same tailnet.
2. Make sure your access rules (ACLs) allow the browser device to reach the server.
3. On the server, publish Elestash over HTTPS inside the tailnet (Elestash listens on port 27246):

   ```bash
   tailscale serve --bg https / http://127.0.0.1:27246
   ```

   Tailscale prints an address such as `https://elestash.tail1234.ts.net` (HTTPS certificates must be enabled for your tailnet).
4. In Elestash, create a pairing code (**Settings → Browser extension**). In the extension, enter `https://elestash.tail1234.ts.net` and the code.

Don't use `tailscale funnel` unless you intend to publish Elestash to the public internet.

## 2. Reverse proxy (Caddy or nginx)

Requirements:

- A valid HTTPS certificate (not self-signed, unless the CA is installed on the device).
- Forward to Elestash, e.g. `127.0.0.1:27246`.
- Do not put an interactive login (basic auth prompt, SSO redirect) in front of `/api/v1/extension/*`. Protect the rest if you like.
- Set `ELESTASH_TRUSTED_PROXIES` to the proxy's address only (for example `172.18.0.2` or `127.0.0.1`), never a broad range. Leave it empty if you don't need real client IPs. `ELESTASH_CLIENT_IP_HEADER` defaults to `x-forwarded-for`.
- Keep the upload limit at least `ELESTASH_MAX_UPLOAD_MB` (default 100); a smaller proxy limit makes large captures fail with 413.

Caddy:

```caddyfile
elestash.example.com {
    request_body {
        max_size 100MB
    }
    reverse_proxy 127.0.0.1:27246
}
```

nginx (inside a `server` block with `listen 443 ssl;` and your certificate):

```nginx
server_name elestash.example.com;
client_max_body_size 100m;
location / {
    proxy_pass http://127.0.0.1:27246;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

If the proxy sits behind another gateway that needs headers, see section 3.

## 3. Cloudflare Tunnel + Cloudflare Access

1. Run `cloudflared` with a tunnel whose public hostname (for example `https://elestash.example.com`) points to `http://localhost:27246`.
2. In Cloudflare Zero Trust, create an **Access application** for that hostname.
3. Create a **service token** (Access → Service Auth). Copy the Client ID and Client Secret; the secret is shown once.
4. Add a policy to the application with action **Service Auth** that includes that token. (Keep your normal login policy for people.)
5. In the extension's setup page, open **Remote access headers (optional)**, choose the **Cloudflare Access** preset, and enter:
   - `CF-Access-Client-Id`: the Client ID
   - `CF-Access-Client-Secret`: the Client Secret
6. Enter `https://elestash.example.com` and your pairing code, then connect. The headers are used for the pairing call too, so enter them **before** pairing.

Set `ELESTASH_CLIENT_IP_HEADER=cf-connecting-ip` and `ELESTASH_TRUSTED_PROXIES` to the tunnel's address only if you want real client IPs.

### Rotating the token

Service tokens expire (the default is one year). Create a new token or rotate the existing one in Cloudflare, make sure the Service Auth policy includes it, then on the extension's connected screen choose **Replace** and enter the new values. You do not need to pair again. If the new headers fail the connection test, the previous ones are kept. **Remove** deletes them.

## Web app and PWA behind a proxy

To install Elestash or reopen it offline, the proxy must:

- Serve a valid HTTPS certificate.
- Forward the whole origin at the root (`https://elestash.example.com/`). Hosting under a subpath is not supported.
- Not cache `sw.js`, the entry page (`/`, `/index.html`) or the manifest at the proxy; Elestash sends the right cache headers.
- Not redirect to a different host.
- Not bypass Cloudflare Access for any path: sign in through it as usual. If its session expires, Elestash shows a notice with **Sign in again**; queued captures stay on the device.

## 4. Troubleshooting

| Symptom | Check |
|---|---|
| "A login page or proxy answered" | A gateway intercepted the request. Check the headers/token and that a Service Auth (or bypass) policy covers `/api/v1/extension/*`. |
| "Redirected the request" | Enter the final HTTPS address; the extension never follows redirects (watch for `http`→`https`, `www`, or trailing-host redirects). |
| Worked, then stopped | The Access service token may have expired or been revoked. Rotate it and use **Replace**. |
| Can't connect at all | Verify the device can reach the server: open `https://your-address/health` in the browser; check VPN/tailnet is up, DNS, firewall, certificate validity. |
| Large capture fails | Proxy body-size limit lower than `ELESTASH_MAX_UPLOAD_MB`. |
| Headers section refuses to save | Custom headers work only over `https://`, and not with names such as `Authorization`, `Cookie` or `Content-Type`. |

Queued captures stay on the device and retry automatically once the connection works again.

## Security and storage

- Custom headers are allowed over HTTPS only, and are bound to the exact origin (scheme, host, port) you entered. Changing servers does not carry them over.
- They are sent only to that Elestash origin: never to captured pages, link previews, images, or any other host or subdomain.
- They are stored in the browser extension's `storage.local`, the same place as the extension token. This is not an OS encrypted keychain or passphrase-protected vault. Where the browser supports it, access is limited to trusted extension contexts; that restriction is browser-specific.
- They are never saved in queued capture records, `storage.sync`, URLs, logs or error messages. Disconnecting deletes them. Elestash itself does not store them.
- The connected screen shows header names only; values are never displayed again.
