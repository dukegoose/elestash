"""App state + business logic shared by routes and connectors."""
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from dataclasses import dataclass, field
from typing import Any, BinaryIO

from . import security
from .config import Settings
from .db import Repo, auto_tags_for, extract_hashtags, norm_color
from .media import Transcriber
from .search import Embedder

SOURCES = {"web", "shortcut", "email", "telegram", "slack", "api"}
URL_RE = re.compile(r"^https?://\S+$", re.I)
DASH_RE = re.compile(r"^\s*[-*]\s+(?:\[([ xX])\]\s*)?(.*\S)\s*$")
SECRET_FIELDS = {"imap": {"password"}, "telegram": {"bot_token"}, "slack": {"bot_token", "app_token"}, "ai": {"api_key"}}
CONNECTOR_DEFAULTS = {
    "imap": {"enabled": False, "host": "", "port": 993, "username": "", "password": "", "folder": "INBOX",
             "poll_seconds": 120, "smtp_host": "", "smtp_port": 587, "notify_to": ""},
    "telegram": {"enabled": False, "bot_token": "", "confirm": True},
    "slack": {"enabled": False, "bot_token": "", "app_token": "", "confirm": True},
    "ai": {"enabled": False, "provider": "openai-compatible", "base_url": "", "api_key": "", "model": ""},
}


@dataclass
class AppState:
    settings: Settings
    repo: Repo
    embedder: Embedder
    transcriber: Transcriber
    fernet: Any
    limiter: security.RateLimiter = field(default_factory=security.RateLimiter)
    pair_sender: security.RateLimiter = field(default_factory=lambda: security.RateLimiter(5, 600))  # wrong codes per chat account
    pair_global: security.RateLimiter = field(default_factory=lambda: security.RateLimiter(30, 600))  # wrong codes, all senders
    worker: Any = None
    connectors: dict = field(default_factory=dict)

    def unlink(self, names):
        for name in names:
            (self.settings.upload_dir / name).unlink(missing_ok=True)

    def purge_trash(self):
        for uid, iid in self.repo.expired_trash():
            self.hard_delete(uid, [iid])

    def hard_delete(self, uid, ids):
        self.unlink(self.repo.hard_delete(uid, ids))

    def remove_user(self, uid):
        self.unlink(self.repo.remove_user(uid))


# ---------- connector config (secrets encrypted at rest) ----------
def connector_config(state: AppState, name: str) -> dict:
    """Decrypted config (internal use only; never return this from an API route)."""
    stored = state.repo.kv_get(f"connector:{name}", {})
    cfg = {**CONNECTOR_DEFAULTS[name], **stored}
    for k in SECRET_FIELDS[name]:
        cfg[k] = security.decrypt(state.fernet, cfg[k]) if cfg.get(k) else ""
    return cfg


def save_connector_config(state: AppState, name: str, updates: dict):
    stored = state.repo.kv_get(f"connector:{name}", {})
    for k, v in updates.items():
        if k not in CONNECTOR_DEFAULTS[name]:
            continue
        if k in SECRET_FIELDS[name]:
            if v:  # empty/None keeps the existing secret
                stored[k] = security.encrypt(state.fernet, v)
        else:
            stored[k] = v
    state.repo.kv_set(f"connector:{name}", stored)


def public_connector_config(state: AppState, name: str) -> dict:
    cfg = connector_config(state, name)
    out = {k: v for k, v in cfg.items() if k not in SECRET_FIELDS[name]}
    for k in SECRET_FIELDS[name]:
        out[f"{k}_set"] = bool(cfg[k])
    return out


# ---------- capture ----------
def parse_checklist(text: str, force: bool = False) -> list[tuple[str, bool]] | None:
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return None
    m = [DASH_RE.match(l) for l in lines]
    if all(m) and (len(lines) >= 2 or force):
        return [(x.group(2), (x.group(1) or " ") in "xX") for x in m]
    return [(l.strip(), False) for l in lines] if force else None


PAGE_RE = re.compile(r'(?<!\S)page:(?:"([^"\n]{1,60})"|([\w-]{1,60}))', re.I)


def extract_pages(text: str) -> tuple[str, list[str]]:
    """`page:Name` / `page:"Two words"` tokens in a stash (chat, email, web) -> page names; tokens are removed from the text."""
    names = [a or b for a, b in PAGE_RE.findall(text or "")]
    return (re.sub(r"[ \t]{2,}", " ", PAGE_RE.sub("", text)).strip() if names else text), list(dict.fromkeys(names))


def sync_auto_tags(repo: Repo, uid: int, iid: int):
    it = repo.q1("SELECT kind, source, url FROM items WHERE id=? AND user_id=?", iid, uid)
    if it:
        repo.set_item_tags(uid, iid, auto_tags_for(it["kind"], it["source"], it["url"]), auto=True)


def capture_item(state: AppState, uid: int, *, text: str = "", url: str | None = None, title: str | None = None,
                 tags: list[str] | None = None, source: str = "web", local_only: bool = False, kind: str | None = None,
                 files: list[tuple[str, str | None, BinaryIO]] | None = None, sync: bool = False, parent_id: int | None = None,
                 pages: list[str] | None = None) -> dict:
    """Create an item (+assets) in user `uid`'s library, tag it, and queue/process enrichment. Raises security.UploadError / ValueError."""
    repo, st = state.repo, state.settings
    if source not in SOURCES:
        raise ValueError(f"source must be one of {sorted(SOURCES)}")
    text, title = (text or "").strip(), (title or "").strip()
    text, p1 = extract_pages(text)
    title, p2 = extract_pages(title)
    pages = list(dict.fromkeys([*(pages or []), *p1, *p2]))
    for n in pages:
        repo._page_name(n)  # validate before anything is written
    if url and not URL_RE.match(url.strip()):
        raise ValueError("url must be http(s)")
    url = url.strip() if url else None
    if not url and URL_RE.match(text):
        url, text = text, ""
    # validate every upload before touching disk or DB
    valid = [(security.validate_upload(n, ct), fo) for n, ct, fo in (files or [])]
    if not (text or url or valid or title):
        raise ValueError("nothing to capture")

    checklist = None
    if not valid and not url and kind in (None, "checklist"):
        parsed = parse_checklist(text, force=kind == "checklist")
        if parsed:
            checklist, kind, text = parsed, "checklist", ""
    if valid:
        kind = valid[0][0].kind
    elif url:
        kind = "link"
    elif kind != "checklist":
        kind = "note"

    saved: list[tuple] = []
    try:
        for up, fo in valid:
            size = security.save_upload(st.upload_dir, up, fo, st.max_upload_mb * 1024 * 1024)
            saved.append((up, size))
        first_line = (text.splitlines() or [""])[0][:80]
        t = title or first_line or (valid[0][0].original_name if valid else "") or url or (checklist[0][0][:80] if checklist else "")
        iid = repo.create_item(uid, title=t, body=text, kind=kind, url=url, source=source, local_only=local_only,
                               status="pending", parent_id=parent_id, checklist=[c[0] for c in checklist or []])
        if checklist:
            for row, (_, done) in zip(repo.checklist(uid, iid), checklist):
                if done:
                    repo.update_check(uid, iid, row["id"], done=True)
        for up, size in saved:
            repo.add_asset(uid, iid, up.stored_id, up.stored_name, up.original_name, up.mime, size, up.kind)
    except BaseException:
        for up, _ in saved:
            (st.upload_dir / up.stored_name).unlink(missing_ok=True)
        raise
    sync_auto_tags(repo, uid, iid)
    manual = list(dict.fromkeys([*(tags or []), *extract_hashtags(f"{title} {text}")]))
    repo.add_manual_tags(uid, iid, manual)
    repo.add_to_pages(uid, iid, pages)
    if sync:
        from .worker import process_item
        process_item(state, iid)
    elif state.worker:
        state.worker.submit(iid)
    return repo.get_item(uid, iid)


# ---------- chat pairing codes ----------
PAIR_TTL = timedelta(minutes=10)
PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
START_RE = re.compile(r"/start(?:@\w+)?\s+(.+)", re.I | re.S)
PAIR_RE = re.compile(rf"[{PAIR_ALPHABET}]{{8}}")


def new_pairing_code(state: AppState, uid: int) -> tuple[str, str]:
    """Create a single-use code for `uid` (replacing any unused one). Only its hash is stored."""
    raw = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(8))
    exp = (datetime.now(UTC) + PAIR_TTL).isoformat(timespec="seconds")
    state.repo.set_pairing_code(uid, security.hash_token(raw), exp)
    return f"{raw[:4]}-{raw[4:]}", exp


def pairing_code_in(text: str) -> str | None:
    """The code if the whole message is one (optionally after /start); anything else is not a pairing attempt."""
    t = (text or "").strip()
    m = START_RE.fullmatch(t)
    t = re.sub(r"[-\s]", "", m.group(1) if m else t).upper()
    return t if PAIR_RE.fullmatch(t) else None


def try_pair(state: AppState, kind: str, external_id: str, text: str) -> str | None:
    """Pairing attempt from a chat account that is not linked. Returns a reply, or None if `text` is not a code (ignore)."""
    code = pairing_code_in(text)
    if not code:
        return None
    key = f"{kind}:{external_id}"
    if state.pair_sender.blocked(key) or state.pair_global.blocked("all"):
        return "Too many attempts. Please wait a few minutes and try again."
    res = state.repo.consume_pairing_code(security.hash_token(code), kind, external_id)
    if res == "ok":
        state.pair_sender.reset(key)
        return "Linked ✓ Anything you send here is now saved to your Elestash library."
    if res == "taken":
        return "This chat account is already linked to another Elestash user. Unlink it in that user's Settings first."
    state.pair_sender.fail(key)
    state.pair_global.fail("all")
    return "That code is invalid or has expired. Generate a new one in Elestash Settings."


# ---------- chat colour command (#29) ----------
COLOR_CMD_RE = re.compile(r"^/?colou?r\s+(?:#?(\d+|last)\s+)?(\S+)(?:\s+(card|text|border))?\s*$", re.I)


def try_color(state: AppState, uid: int, text: str) -> str | None:
    """`color [id|last] <name|#hex> [card|text|border]` or `color [id|last] clear`. None means: not a colour command."""
    m = COLOR_CMD_RE.match((text or "").strip())
    if not m:
        return None
    ref, val, target = m[1], m[2], (m[3] or "card").lower()
    clear = val.lower() in ("clear", "none", "default", "reset")
    if not clear:
        try:
            norm_color(val)
        except ValueError:
            return None  # "color theory" is a note, not a command: never swallow content
    if ref in (None, "last"):
        row = state.repo.q1("SELECT id FROM items WHERE user_id=? AND deleted_at IS NULL ORDER BY id DESC LIMIT 1", uid)
        iid = row["id"] if row else None
    else:
        iid = int(ref)
    if iid is None or not state.repo.owns(uid, iid):
        return "I couldn't find that item."
    try:
        if clear:
            state.repo.update_item(uid, iid, color="")
            return f"Color cleared (#{iid})"
        state.repo.update_item(uid, iid, color=val, color_target=target)
    except ValueError as e:
        return str(e)
    return f"Colored #{iid} ({target}) ✓"
