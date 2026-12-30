"""Telegram connector: outbound long-polling only (no webhook / inbound port). Off by default."""
import asyncio
import io
import logging

import httpx

from .. import security
from ..chatcmd import try_command
from ..service import capture_item, connector_config, try_pair
from .base import BaseChatConnector

log = logging.getLogger("elestash.telegram")
HELP = ("Send me text, links, photos, voice notes, audio, video or documents and I'll save them to your Elestash library.\n"
        "Add #tags anywhere in the message.\n/start – resume saving\n/stop – pause saving\n/help – this message")
MEDIA_FIELDS = ("voice", "audio", "video", "video_note", "document")


class TelegramConnector(BaseChatConnector):
    name = "telegram"

    def __init__(self, state, client=None):
        self.state, self.task, self.offset = state, None, 0
        self._client = client

    # --- Bot API ---
    @property
    def token(self):
        return connector_config(self.state, "telegram")["bot_token"]

    async def api(self, method: str, **params):
        if self._client:
            return await self._client.api(method, **params)
        async with httpx.AsyncClient(timeout=70) as c:
            r = await c.post(f"https://api.telegram.org/bot{self.token}/{method}", json=params)
            r.raise_for_status()
            return r.json()["result"]

    async def download(self, file_id: str) -> tuple[str, bytes]:
        if self._client:
            return await self._client.download(file_id)
        info = await self.api("getFile", file_id=file_id)
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.get(f"https://api.telegram.org/file/bot{self.token}/{info['file_path']}")
            r.raise_for_status()
        return info["file_path"].rsplit("/", 1)[-1], r.content

    async def send(self, chat_id, text):
        await self.api("sendMessage", chat_id=chat_id, text=text)

    # --- message handling ---
    async def handle_update(self, upd: dict) -> str | None:
        """Process one update; returns the reply text (also sent) or None if ignored."""
        msg = upd.get("message") or upd.get("edited_message")
        if not msg or "from" not in msg:
            return None
        cfg = connector_config(self.state, "telegram")
        tg_id = msg["from"]["id"]
        owner = self.state.repo.mapped_user("telegram", tg_id)  # unmapped or disabled: silently ignored
        chat = msg["chat"]["id"]
        if not owner:  # unlinked: the only thing we react to is a valid-looking pairing code sent in a private chat
            reply = None
            if "message" in upd and msg["chat"].get("type") == "private":
                reply = try_pair(self.state, "telegram", tg_id, msg.get("text") or "")
            if reply:
                try:
                    await self.send(chat, reply)
                except Exception:
                    log.warning("telegram reply failed")
            return reply
        text = (msg.get("text") or msg.get("caption") or "").strip()
        cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else None
        reply = None
        if cmd == "/help":
            reply = HELP
        elif cmd == "/stop":
            self.state.repo.set_paused("telegram", tg_id, True)
            reply = "Paused. Nothing will be saved until you send /start."
        elif cmd == "/start":
            self.state.repo.set_paused("telegram", tg_id, False)
            reply = "Elestash is on. " + HELP
        elif owner["paused"]:
            reply = "Paused. Send /start to resume."
        elif not (msg.get("photo") or any(msg.get(f) for f in MEDIA_FIELDS)) and (reply := try_command(self.state, owner["id"], "telegram", text)) is not None:
            pass
        else:
            files = []
            try:
                fid = None
                if msg.get("photo"):
                    fid = max(msg["photo"], key=lambda p: p.get("file_size", 0))["file_id"]
                    files.append(await self.download(fid))
                    if not files[-1][0].lower().endswith(("jpg", "jpeg", "png", "webp")):
                        files[-1] = ("photo.jpg", files[-1][1])
                for f in MEDIA_FIELDS:
                    if msg.get(f):
                        name, data = await self.download(msg[f]["file_id"])
                        if f == "video_note" and "." not in name:
                            name += ".mp4"
                        files.append((msg[f].get("file_name") or name, data))
                        break
                item = await asyncio.to_thread(
                    capture_item, self.state, owner["id"], text=text, source="telegram",
                    files=[(n, None, io.BytesIO(d)) for n, d in files])
                reply = f"Saved ✓ (#{item['id']})" if cfg["confirm"] else None
            except (ValueError, security.UploadError) as e:
                reply = f"Couldn't save that: {e}"
            except Exception as e:
                log.warning("telegram capture failed: %s", type(e).__name__)  # httpx messages can contain the bot token URL
                reply = "Couldn't save that (see server logs)."
        if reply:
            try:
                await self.send(chat, reply)
            except Exception:
                log.warning("telegram reply failed")
        return reply

    # --- lifecycle ---
    async def start(self):
        self.task = asyncio.create_task(self._loop())

    async def stop(self):
        if self.task:
            self.task.cancel()

    async def _loop(self):
        while True:
            cfg = connector_config(self.state, "telegram")
            if not (cfg["enabled"] and cfg["bot_token"]):
                await asyncio.sleep(10)
                continue
            try:
                for u in await self.api("getUpdates", offset=self.offset, timeout=50):
                    self.offset = u["update_id"] + 1
                    await self.handle_update(u)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("telegram poll failed: %s", type(e).__name__)  # never log the URL (contains the token)
                await asyncio.sleep(10)
