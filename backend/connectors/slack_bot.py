"""Slack connector: Socket Mode (outbound WebSocket only, no inbound port). Off by default.
Direct messages to the app and the "Stash in Elestash" message shortcut are saved to the sender's own library."""
import asyncio
import html
import io
import json
import logging
import re
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import connect

from .. import security
from ..chatcmd import try_command
from ..service import capture_item, connector_config, try_pair
from .base import BaseChatConnector

log = logging.getLogger("elestash.slack")
SHORTCUT_ID = "stash_in_elestash"
MAX_FILES = 10
LINK_RE = re.compile(r"<(https?://[^|>\s]+)(?:\|[^>]*)?>")
NOT_LINKED = ("Your Slack account isn't linked yet. Generate a code in Elestash Settings and send it to the "
              "Elestash app in a direct message.")


def clean(text: str) -> str:
    """Slack wraps links as <url|label> and escapes & < >."""
    return html.unescape(LINK_RE.sub(r"\1", text or "")).strip()


def slack_url(u: str | None, host: str) -> str | None:
    """`u` only if it is plain https on exactly `host` (no credentials, no odd port)."""
    try:
        p = urlsplit(u or "")
        ok = p.scheme == "https" and p.hostname == host and p.port in (None, 443) and not (p.username or p.password)
    except ValueError:
        return None
    return u if ok else None


class SlackConnector(BaseChatConnector):
    name = "slack"

    def __init__(self, state, client=None):
        self.state, self.task, self._client = state, None, client
        self._seen: dict[str, None] = {}  # recent event ids: Slack re-delivers events it thinks were not acked
        self._jobs: set = set()
        self._slots = asyncio.Semaphore(4)
        self.delay = 1

    # --- Slack Web API (the bot token only ever goes to slack.com and files.slack.com) ---
    async def api(self, method: str, token: str | None = None, **params):
        if self._client:
            return await self._client.api(method, **params)
        token = token or connector_config(self.state, "slack")["bot_token"]
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as c:
            r = await c.post(f"https://slack.com/api/{method}", json=params, headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
            d = r.json()
        if not d.get("ok"):
            raise RuntimeError(f"slack {method}: {d.get('error', 'error')}")
        return d

    async def download(self, url: str, name: str, size: int) -> tuple[str, bytes]:
        limit = self.state.settings.max_upload_mb * 1024 * 1024
        if size > limit:
            raise security.UploadError("file too large", 413)
        if self._client:
            return await self._client.download(url, name, size)
        buf = bytearray()
        async with httpx.AsyncClient(timeout=120, follow_redirects=False) as c:  # a redirect could leave Slack with our token
            async with c.stream("GET", url, headers={"Authorization": f"Bearer {connector_config(self.state, 'slack')['bot_token']}"}) as r:
                if r.status_code != 200:
                    raise ValueError("Slack refused the file download")
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > limit:
                        raise security.UploadError("file too large", 413)
        return name, bytes(buf)

    async def respond(self, response_url: str | None, user: str, text: str):
        """Private reply to a shortcut: ephemeral via response_url, else a DM to the user."""
        url = slack_url(response_url, "hooks.slack.com")
        if self._client:
            return await self._client.respond(url, text)
        if url:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as c:
                (await c.post(url, json={"response_type": "ephemeral", "text": text})).raise_for_status()
        else:
            await self.send(user, text)

    async def send(self, chat_id, text):
        await self.api("chat.postMessage", channel=chat_id, text=text)

    # --- capture ---
    async def _capture(self, owner, text: str, raw_files: list) -> str:
        """Save into the owner's own library; returns the reply text (never echoes the content)."""
        try:
            if len(raw_files) > MAX_FILES:
                raise ValueError(f"too many files (max {MAX_FILES})")
            files = []
            for f in raw_files:
                url = slack_url(f.get("url_private_download") or f.get("url_private"), "files.slack.com")
                if not url:
                    raise ValueError("that file isn't available to the app")
                name, data = await self.download(url, f.get("name") or f.get("title") or "file", int(f.get("size") or 0))
                files.append((name, None, io.BytesIO(data)))
            item = await asyncio.to_thread(capture_item, self.state, owner["id"], text=text, source="slack", files=files)
            return f"Saved ✓ (#{item['id']})"
        except (ValueError, security.UploadError) as e:
            return f"Couldn't save that: {e}"
        except Exception as e:
            log.warning("slack capture failed: %s", type(e).__name__)
            return "Couldn't save that (see server logs)."

    async def handle_message(self, team: str | None, ev: dict) -> str | None:
        """A direct message to the app. Bot messages, edits, deletes and everything outside DMs are ignored."""
        if (not team or ev.get("type") != "message" or ev.get("channel_type") != "im" or ev.get("bot_id")
                or ev.get("subtype") not in (None, "file_share") or not ev.get("user") or not ev.get("channel")):
            return None
        ext, text = f"{team}:{ev['user']}", clean(ev.get("text"))
        owner = self.state.repo.mapped_user("slack", ext)
        if not owner:  # unlinked: only a valid-looking pairing code gets any reaction
            reply = try_pair(self.state, "slack", ext, text)
        elif not ev.get("files") and (reply := try_command(self.state, owner["id"], "slack", text)) is not None:
            pass
        else:
            reply = await self._capture(owner, text, ev.get("files") or [])
            if reply.startswith("Saved") and not connector_config(self.state, "slack")["confirm"]:
                reply = None
        if reply:
            try:
                await self.send(ev["channel"], reply)
            except Exception as e:
                log.warning("slack reply failed: %s", type(e).__name__)
        return reply

    async def handle_shortcut(self, p: dict) -> str | None:
        """"Stash in Elestash" message shortcut. The confirmation is visible only to the person who clicked."""
        if p.get("type") != "message_action" or p.get("callback_id") != SHORTCUT_ID:
            return None
        team, user = (p.get("team") or {}).get("id"), (p.get("user") or {}).get("id")
        if not team or not user:
            return None
        owner = self.state.repo.mapped_user("slack", f"{team}:{user}")
        if not owner:
            reply = NOT_LINKED
        else:
            m = p.get("message") or {}
            text, files = clean(m.get("text")), m.get("files") or []
            reply = await self._capture(owner, text, files) if (text or files) else "Nothing to stash in that message."
        try:
            await self.respond(p.get("response_url"), user, reply)
        except Exception as e:
            log.warning("slack reply failed: %s", type(e).__name__)
        return reply

    # --- Socket Mode ---
    def _dup(self, eid) -> bool:
        if not eid:
            return False
        if eid in self._seen:
            return True
        self._seen[eid] = None
        if len(self._seen) > 500:
            self._seen.pop(next(iter(self._seen)))
        return False

    def _spawn(self, coro):
        async def run():
            async with self._slots:
                try:
                    await coro
                except Exception as e:
                    log.warning("slack handler failed: %s", type(e).__name__)
        t = asyncio.create_task(run())
        self._jobs.add(t)
        t.add_done_callback(self._jobs.discard)

    async def drain(self):
        await asyncio.gather(*self._jobs)

    async def handle_envelope(self, ws, env: dict) -> bool:
        """Ack immediately, then process in the background. Returns True if Slack asked us to reconnect."""
        if eid := env.get("envelope_id"):
            await ws.send(json.dumps({"envelope_id": eid}))
        kind, p = env.get("type"), env.get("payload") or {}
        if kind == "hello":
            self.delay = 1
        elif kind == "disconnect":
            return True
        elif kind == "events_api" and not self._dup(p.get("event_id")):
            self._spawn(self.handle_message(p.get("team_id"), p.get("event") or {}))
        elif kind == "interactive":
            self._spawn(self.handle_shortcut(p))
        return False

    def _fingerprint(self):
        c = connector_config(self.state, "slack")
        return (bool(c["enabled"]), c["bot_token"], c["app_token"])

    async def _session(self, cfg):
        d = await self.api("apps.connections.open", token=cfg["app_token"])
        u = urlsplit(d.get("url", ""))
        if u.scheme != "wss" or not (u.hostname or "").endswith(".slack.com"):
            raise RuntimeError("unexpected Socket Mode URL")
        fp = self._fingerprint()
        async with connect(d["url"]) as ws:
            while True:
                try:
                    raw = await asyncio.wait_for(ws.recv(), 5)
                except TimeoutError:
                    if self._fingerprint() != fp:  # settings changed: reconnect with the new ones (or stop if disabled)
                        return
                    continue
                if await self.handle_envelope(ws, json.loads(raw)):
                    return

    # --- lifecycle ---
    async def start(self):
        self.task = asyncio.create_task(self._loop())

    async def stop(self):
        if self.task:
            self.task.cancel()

    async def _loop(self):
        while True:
            cfg = connector_config(self.state, "slack")  # re-read every cycle so settings changes apply live
            if not (cfg["enabled"] and cfg["bot_token"] and cfg["app_token"]):
                await asyncio.sleep(5)
                continue
            try:
                await self._session(cfg)
                await asyncio.sleep(1)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("slack connection failed: %s", type(e).__name__)  # never log request details (tokens)
                await asyncio.sleep(self.delay)
                self.delay = min(self.delay * 2, 60)
