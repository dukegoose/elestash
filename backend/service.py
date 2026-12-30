"""App state + business logic shared by routes and connectors."""
import json
import re
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, BinaryIO

from . import security
from .config import Settings
from .db import PREVIEW_PREFIX, Repo, auto_tags_for, extract_hashtags, norm_color
from .media import Transcriber
from .search import Embedder

CHAT_SOURCES = ("telegram", "slack", "email")
SOURCES = {"web", "shortcut", "email", "telegram", "slack", "api", "browser"}
URL_RE = re.compile(r"^https?://\S+$", re.I)
DASH_RE = re.compile(r"^\s*[-*]\s+(?:\[([ xX])\]\s*)?(.*\S)\s*$")
SECRET_FIELDS = {"imap": {"password"}, "telegram": {"bot_token"}, "slack": {"bot_token", "app_token"}, "ai": {"api_key"}}
CONNECTOR_DEFAULTS = {
    "imap": {"enabled": False, "host": "", "port": 993, "username": "", "password": "", "folder": "INBOX",
             "poll_seconds": 120, "smtp_host": "", "smtp_port": 587, "notify_to": "", "authserv_id": ""},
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
    ai_limiter: security.RateLimiter = field(default_factory=lambda: security.RateLimiter(20, 300))  # AI asks per user
    pair_sender: security.RateLimiter = field(default_factory=lambda: security.RateLimiter(5, 600))  # wrong codes per chat account
    pair_global: security.RateLimiter = field(default_factory=lambda: security.RateLimiter(30, 600))  # wrong codes, all senders
    ext_pair_ip: security.RateLimiter = field(default_factory=lambda: security.RateLimiter(5, 600))  # failed extension exchanges per client IP
    ext_pair_global: security.RateLimiter = field(default_factory=lambda: security.RateLimiter(30, 600))
    worker: Any = None
    ocr_ready: bool = False  # Tesseract found with the requested languages
    connectors: dict = field(default_factory=dict)
    setup_code: str | None = None  # in memory only; set while no administrator exists
    setup_code_generated: bool = False
    latest_version: str | None = None  # cached result of the daily update check
    export_lock: Any = field(default_factory=threading.Lock)
    exports: dict = field(default_factory=dict)  # prepared ZIPs by download id
    export_active: set = field(default_factory=set)  # user ids with an export being built

    def unlink(self, names):
        for name in names:
            d = self.settings.preview_dir if name.startswith(PREVIEW_PREFIX) else self.settings.upload_dir
            (d / name.removeprefix(PREVIEW_PREFIX)).unlink(missing_ok=True)

    def expire_items(self) -> int:
        return self.repo.expire_due()

    def purge_trash(self):
        for uid, iid in self.repo.expired_trash():
            self.hard_delete(uid, [iid])

    def hard_delete(self, uid, ids):
        self.unlink(self.repo.hard_delete(uid, ids))

    def remove_user(self, uid):
        """Disable first (sessions/tokens revoked, new requests refused), then delete rows, files and prepared exports."""
        self.repo.set_disabled(uid, True)
        self.unlink(self.repo.remove_user(uid))
        with self.export_lock:  # after the delete: an export finishing now sees the user gone and discards itself
            gone = [self.exports.pop(k) for k in [k for k, e in self.exports.items() if e["uid"] == uid]]
        for e in gone:
            Path(e["path"]).unlink(missing_ok=True)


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


def sync_auto_tags(repo: Repo, uid: int, iid: int, literal: bool = False):
    it = repo.q1("SELECT kind, source, url, title, body FROM items WHERE id=? AND user_id=?", iid, uid)
    if it:
        text = " ".join([it["title"], it["body"], *(c["text"] for c in repo.checklist(uid, iid))])
        # #21: existing tags named in the note (or matching their trigger keywords) are filed automatically, marked auto
        repo.set_item_tags(uid, iid, [*auto_tags_for(it["kind"], it["source"], it["url"]), *([] if literal else repo.keyword_tags(uid, text))], auto=True)


def capture_item(state: AppState, uid: int, *, text: str = "", url: str | None = None, title: str | None = None,
                 tags: list[str] | None = None, source: str = "web", local_only: bool = False, kind: str | None = None,
                 files: list[tuple[str, str | None, BinaryIO]] | None = None, sync: bool = False, parent_id: int | None = None,
                 pages: list[str] | None = None, literal: bool = False, meta: dict | None = None, defer_worker: bool = False,
                 expires_at: str | None = None) -> dict:
    """Create an item (+assets) in user `uid`'s library, tag it, and queue/process enrichment. Raises security.UploadError / ValueError.
    literal: text/title are kept verbatim (no page:/#hashtag/keyword-tag parsing; only `tags` apply). meta: stored before enrichment.
    defer_worker: caller submits the item to the worker itself (after its own transaction commits)."""
    repo, st = state.repo, state.settings
    if source not in SOURCES:
        raise ValueError(f"source must be one of {sorted(SOURCES)}")
    text, title = (text or "").strip(), (title or "").strip()
    p1 = p2 = []
    if not literal:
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
                               status="pending", parent_id=parent_id, checklist=[c[0] for c in checklist or []], expires_at=expires_at)
        if meta:
            repo.update_item(uid, iid, meta=meta)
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
    sync_auto_tags(repo, uid, iid, literal)
    if source in CHAT_SOURCES:  # #17: a bare follow-up (#tag, page:, colour) applies to this item for a few minutes
        repo.kv_set_user(uid, f"last:{uid}:{source}", {"id": iid, "at": time.time()})
    manual = list(dict.fromkeys([*(tags or []), *([] if literal else extract_hashtags(f"{title} {text}"))]))
    repo.add_manual_tags(uid, iid, manual)
    repo.add_to_pages(uid, iid, pages)
    if sync:
        from .worker import process_item
        process_item(state, iid)
    elif state.worker and not defer_worker:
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


EXT_API_VERSION = 1
EXT_PAIR_LEN = 12
EXT_TOKEN_TTL = timedelta(days=365)
EXT_PAIR_RE = re.compile(rf"[{PAIR_ALPHABET}]{{{EXT_PAIR_LEN}}}")


def new_extension_pairing_code(state: AppState, uid: int, name: str, scopes: list[str]) -> tuple[str, str]:
    raw = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(EXT_PAIR_LEN))
    exp = (datetime.now(UTC) + PAIR_TTL).isoformat(timespec="seconds")
    state.repo.set_ext_pairing_code(uid, security.hash_token(raw), name, scopes, exp)
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}", exp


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


# ---------- suggestions (#21): local only (keywords + embeddings of your own items); never sent to any AI provider ----------
def suggestions(state: AppState, uid: int, iid: int) -> dict | None:
    from .reminders import default_time, parse_when
    repo = state.repo
    it = repo.get_item(uid, iid)
    if not it:
        return None
    ignored = set(it["meta"].get("ignored_suggestions", []))
    have_t, have_p = {t["name"] for t in it["tags"]}, {p["name"].lower() for p in it["pages"]}
    tags: dict[str, str] = {}
    pages: dict[str, dict] = {}
    row = repo.q1("SELECT embedding FROM items WHERE id=? AND user_id=?", iid, uid)
    if row and row["embedding"]:
        import numpy as np
        ids, mat = repo.embedding_matrix(uid, {})
        v = np.frombuffer(row["embedding"], dtype=np.float32)
        if len(ids) and mat.shape[1] == len(v):
            sims = mat @ v
            near = [ids[k] for k in np.argsort(-sims)[:6] if ids[k] != iid and sims[k] >= 0.45][:5]
            if near:
                ph = ",".join("?" * len(near))
                for r in repo.q(f"SELECT t.name FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE it.auto=0 AND t.user_id=? "
                                f"AND it.item_id IN ({ph})", uid, *near):
                    tags[r["name"]] = "similar items use it"
                for r in repo.q(f"SELECT p.id, p.name FROM item_pages ip JOIN pages p ON p.id=ip.page_id WHERE p.user_id=? "
                                f"AND ip.item_id IN ({ph})", uid, *near):
                    pages[r["name"]] = {"id": r["id"], "name": r["name"], "reason": "similar items are on it"}
    text = " ".join([it["title"], it["body"], *(c["text"] for c in it["checklist"])])
    for n in repo.keyword_tags(uid, text):
        tags.setdefault(n, "mentioned in the item")
    out_t = [{"name": n, "reason": r} for n, r in tags.items() if n not in have_t and f"tag:{n}" not in ignored]
    out_p = [p for n, p in pages.items() if n.lower() not in have_p and f"page:{n}" not in ignored]
    rem = None
    if "reminder" not in ignored and not repo.q1("SELECT 1 x FROM reminders WHERE item_id=? AND user_id=?", iid, uid):
        prefs = repo.prefs(uid)
        when = parse_when(text.strip(), tz=prefs.get("timezone") or "UTC", default=default_time(prefs))
        if when:
            rem = {"due_at": when.isoformat(timespec="seconds"), "reason": "a date was mentioned"}
    return {"tags": out_t[:5], "pages": out_p[:3], "reminder": rem}


def ignore_suggestion(repo: Repo, uid: int, iid: int, kind: str, name: str) -> bool:
    it = repo.get_item(uid, iid)
    if not it:
        return False
    meta = it["meta"]
    key = "reminder" if kind == "reminder" else f"{kind}:{name}"
    meta["ignored_suggestions"] = list(dict.fromkeys([*meta.get("ignored_suggestions", []), key]))[-100:]
    return repo.update_item(uid, iid, meta=meta)
