# iOS Shortcut: save anything to Elestash

Works for the share sheet in TikTok, Instagram, Safari, Photos (and anything else that shares URLs, text, images, video or audio). Requires the app to be reachable from your phone over HTTPS (see PORTAINER.md §4).

## 1. Make a revocable token

Log in, then create a token that can only add items:

```bash
curl -X POST https://elestash.example.com/api/v1/auth/tokens -H 'Content-Type: application/json' -b cookies.txt \
  -d '{"name":"iPhone shortcut","scopes":["capture:write"]}'
```

Copy the `token` value (`cap_…`) immediately; it is shown once. Lost phone? `DELETE /api/v1/auth/tokens/<id>` revokes it instantly.

## 2. Build the shortcut

1. Shortcuts app → **+** → name it **Save to Elestash**.
2. Tap the (i) info button → enable **Show in Share Sheet** → **Share Sheet Types**: select *URLs, Text, Images, Media* (leave the rest off).
3. Add **Get Contents of URL**:
   - **URL**: `https://elestash.example.com/api/v1/capture`
   - Tap **Show More** → **Method**: `POST`
   - **Headers** → Add: `Authorization` = `Bearer cap_YOURTOKEN`
   - **Request Body**: **Form**, then add fields:
     | Type | Key | Value |
     |---|---|---|
     | Text | `source` | `shortcut` |
     | Text | `url` | **Shortcut Input** (for URLs shared from TikTok / Instagram / Safari) |
     | File | `file` | **Shortcut Input** (for Photos / videos / audio) |
4. Because one shortcut receives either a link or a file, add an **If** at the top: *If* **Shortcut Input** *has any value* → keep the **Get Contents of URL** above, but for the file case duplicate the action under **Otherwise** with only `source` + `file` (and the link case with only `source` + `url`). Check the type with **Get Type of Shortcut Input** (is `URL` → `url` field; otherwise → `file` field).
5. Optional: add **Show Notification** with the result so you see `201`/an error.
6. Optional hashtags: add a Text field `tags` = `inbox,tiktok` (comma separated) or put `#hashtags` in a `text` field.

## 3. Use it

- **TikTok / Instagram**: Share → *Copy link* is not needed; tap **Share → Save to Elestash**. The link is saved instantly with `#tiktok` / `#instagram` and `#link`; the server then tries captions or audio transcription. If the platform blocks it, the URL and metadata are kept and the item is tagged `#needs-media`.
- **Safari**: Share → Save to Elestash saves the page URL; the article text is archived for search.
- **Photos**: select photos/videos → Share → Save to Elestash (tagged `#image` / `#video`).

**Home Screen app:** you can also add Elestash itself to the Home Screen (Share → Add to Home Screen; see the README's "Install as an app"). iOS does not support the Web Share Target, so the Home Screen app cannot receive shares. This Shortcut is the way to share into Elestash.

Troubleshooting: `401` bad/revoked token, `413` file bigger than `ELESTASH_MAX_UPLOAD_MB` (also check your reverse proxy limit), `415` unsupported file type (HEIC/JPEG/PNG, MP4/MOV, M4A/MP3, PDF, TXT/MD/CSV/JSON are accepted).
