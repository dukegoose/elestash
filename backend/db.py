"""SQLite storage + repository layer. Routes/services only talk to `Repo`; Phase 2 can provide a
Postgres+pgvector class with the same methods."""
import json
import os
import re
import secrets
import sqlite3
import threading
from collections import OrderedDict
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import urlsplit

import numpy as np

UNSET = object()
SCHEMA_VERSION = 15
# v2 = multi-user. v3 = chat pairing codes. v4 = indexes only. v5 = nested/hidden tags. v6 = pages + item links. v7 = order/colour. v8 = list sub-items + tag trigger keywords. AUTOINCREMENT so a deleted user's id is never handed to a new account.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
  password_hash TEXT NOT NULL, created_at TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_tokens(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL, scopes TEXT NOT NULL, created_at TEXT NOT NULL,
  last_used_at TEXT, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS connector_maps(kind TEXT NOT NULL, external_id TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, paused INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(kind, external_id));
CREATE TABLE IF NOT EXISTS pairing_codes(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  code_hash TEXT UNIQUE NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  parent_id INTEGER REFERENCES items(id) ON DELETE SET NULL,
  title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', content TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'note', url TEXT, source TEXT NOT NULL DEFAULT 'web',
  pinned INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
  local_only INTEGER NOT NULL DEFAULT 0, processing_status TEXT NOT NULL DEFAULT 'ready',
  meta TEXT NOT NULL DEFAULT '{}', embedding BLOB,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS checklist_items(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tags(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, color TEXT NOT NULL DEFAULT '#888888', UNIQUE(user_id, name));
CREATE TABLE IF NOT EXISTS item_tags(item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE, auto INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(item_id, tag_id));
CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  stored_name TEXT NOT NULL, original_name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
  title TEXT NOT NULL DEFAULT '', due_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  delivered_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ai_audit_logs(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  ts TEXT NOT NULL, provider TEXT NOT NULL, action TEXT NOT NULL, item_ids TEXT NOT NULL, ok INTEGER NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(title, body, content, tags, tokenize='porter unicode61');
CREATE INDEX IF NOT EXISTS idx_items_user_created ON items(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_reminders_user ON reminders(user_id, status, due_at);
CREATE INDEX IF NOT EXISTS idx_assets_item ON assets(item_id);
CREATE INDEX IF NOT EXISTS idx_checklist_item ON checklist_items(item_id);
CREATE INDEX IF NOT EXISTS idx_item_tags_tag ON item_tags(tag_id);
CREATE INDEX IF NOT EXISTS idx_items_feed ON items(user_id, deleted_at, archived, pinned DESC, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_items_deleted ON items(deleted_at);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(processing_status);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, due_at);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_connector_maps_user ON connector_maps(user_id);
-- Defence in depth: the database itself refuses links between two users' rows.
CREATE TRIGGER IF NOT EXISTS item_tags_same_user BEFORE INSERT ON item_tags
WHEN (SELECT user_id FROM items WHERE id=NEW.item_id) IS NOT (SELECT user_id FROM tags WHERE id=NEW.tag_id)
BEGIN SELECT RAISE(ABORT, 'cross-user tag link'); END;
CREATE TRIGGER IF NOT EXISTS items_parent_same_user_ins BEFORE INSERT ON items
WHEN NEW.parent_id IS NOT NULL AND (SELECT user_id FROM items WHERE id=NEW.parent_id) IS NOT NEW.user_id
BEGIN SELECT RAISE(ABORT, 'cross-user parent link'); END;
CREATE TRIGGER IF NOT EXISTS items_parent_same_user_upd BEFORE UPDATE OF parent_id, user_id ON items
WHEN NEW.parent_id IS NOT NULL AND (SELECT user_id FROM items WHERE id=NEW.parent_id) IS NOT NEW.user_id
BEGIN SELECT RAISE(ABORT, 'cross-user parent link'); END;
CREATE TRIGGER IF NOT EXISTS reminders_item_same_user BEFORE INSERT ON reminders
WHEN NEW.item_id IS NOT NULL AND (SELECT user_id FROM items WHERE id=NEW.item_id) IS NOT NEW.user_id
BEGIN SELECT RAISE(ABORT, 'cross-user reminder link'); END;
"""


def _stmts(script: str):
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                yield buf.strip()
            buf = ""


PREVIEW_PREFIX = "preview:"  # marks a previews-dir name in the file lists returned by hard_delete / remove_user


def PREVIEW_PREFIX_LIST(rows) -> list[str]:
    return [PREVIEW_PREFIX + r["f"] for r in rows if r["f"]]


def prefs_key(uid: int) -> str:
    return f"prefs:{uid}"


# New columns (added with _add_cols before the v5 index/triggers that use them are created).
V5_COLS = {"tags": {"parent_id": "INTEGER REFERENCES tags(id) ON DELETE SET NULL", "hidden": "INTEGER NOT NULL DEFAULT 0",
                    "trigger_keywords": "TEXT"}}
SCHEMA_V5 = """
CREATE INDEX IF NOT EXISTS idx_tags_parent ON tags(user_id, parent_id);
CREATE TRIGGER IF NOT EXISTS tags_parent_same_user_ins BEFORE INSERT ON tags
WHEN NEW.parent_id IS NOT NULL AND (SELECT user_id FROM tags WHERE id=NEW.parent_id) IS NOT NEW.user_id
BEGIN SELECT RAISE(ABORT, 'cross-user tag parent'); END;
CREATE TRIGGER IF NOT EXISTS tags_parent_same_user_upd BEFORE UPDATE OF parent_id, user_id ON tags
WHEN NEW.parent_id IS NOT NULL AND (SELECT user_id FROM tags WHERE id=NEW.parent_id) IS NOT NEW.user_id
BEGIN SELECT RAISE(ABORT, 'cross-user tag parent'); END;
"""

SCHEMA_V6 = """
CREATE TABLE IF NOT EXISTS pages(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, color TEXT NOT NULL DEFAULT '#888888', position INTEGER NOT NULL DEFAULT 0, UNIQUE(user_id, name));
CREATE TABLE IF NOT EXISTS item_pages(item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE, PRIMARY KEY(item_id, page_id));
CREATE TABLE IF NOT EXISTS item_links(item_a INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  item_b INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, CHECK(item_a<item_b), PRIMARY KEY(item_a, item_b));
CREATE INDEX IF NOT EXISTS idx_item_pages_page ON item_pages(page_id);
CREATE INDEX IF NOT EXISTS idx_item_links_b ON item_links(item_b);
CREATE TRIGGER IF NOT EXISTS item_pages_same_user BEFORE INSERT ON item_pages
WHEN (SELECT user_id FROM items WHERE id=NEW.item_id) IS NOT (SELECT user_id FROM pages WHERE id=NEW.page_id)
BEGIN SELECT RAISE(ABORT, 'cross-user page link'); END;
CREATE TRIGGER IF NOT EXISTS item_links_same_user BEFORE INSERT ON item_links
WHEN (SELECT user_id FROM items WHERE id=NEW.item_a) IS NOT (SELECT user_id FROM items WHERE id=NEW.item_b)
BEGIN SELECT RAISE(ABORT, 'cross-user item link'); END;
"""

V7_COLS = {"items": {"position": "REAL", "color": "TEXT", "color_target": "TEXT"}}
# Manual order: position overrides the chronological key, so items without one keep today's order.
SORT_KEY = "COALESCE(i.position, -julianday(i.created_at))"
SCHEMA_V7 = """
CREATE INDEX IF NOT EXISTS idx_items_feed2 ON items(user_id, deleted_at, archived, pinned DESC,
  (COALESCE(position, -julianday(created_at))), id DESC);
"""
V12_COLS = {"items": {"expires_at": "TEXT"}}  # UTC, NULL = never expires
SCHEMA_V12 = """
CREATE INDEX IF NOT EXISTS idx_items_expires_at ON items(expires_at) WHERE expires_at IS NOT NULL AND deleted_at IS NULL;
"""
# v14 = image text search and PDF previews. preview_filename lives in <data_dir>/previews and is never sent to clients.
SCHEMA_V14 = """
CREATE TABLE IF NOT EXISTS asset_processing(asset_id TEXT PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
  ocr_status TEXT, ocr_text TEXT, ocr_error TEXT, preview_status TEXT, preview_filename TEXT, preview_error TEXT, updated_at TEXT);
"""
# v15 = idempotent web capture. item_id goes NULL (not deleted) with its item, so a replay never recreates it.
SCHEMA_V15 = """
CREATE TABLE IF NOT EXISTS web_captures(user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, capture_key TEXT NOT NULL,
  fingerprint TEXT NOT NULL, item_id INTEGER REFERENCES items(id) ON DELETE SET NULL, created_at TEXT NOT NULL,
  PRIMARY KEY(user_id, capture_key));
"""
# v13 = two-factor sign-in. user ids are INTEGER (as users.id), so the FKs are too.
SCHEMA_V13 = """
CREATE TABLE IF NOT EXISTS user_totp(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, secret_enc TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0, pending_expires_at TEXT, last_step INTEGER, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS totp_recovery(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  code_hash TEXT NOT NULL, used_at TEXT);
CREATE INDEX IF NOT EXISTS idx_totp_recovery_user ON totp_recovery(user_id, code_hash);
CREATE TABLE IF NOT EXISTS login_challenges(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL, failed_attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_login_challenges_user ON login_challenges(user_id);
"""
V9_COLS = {"reminders": {"recurrence": "TEXT", "channels": "TEXT"}}  # JSON rule / ordered channel list
V8_COLS = {"checklist_items": {"parent_id": "INTEGER REFERENCES checklist_items(id) ON DELETE CASCADE"},
           "tags": {"trigger_keywords": "TEXT"}}
SCHEMA_V8 = """
CREATE INDEX IF NOT EXISTS idx_checklist_parent ON checklist_items(parent_id);
CREATE TRIGGER IF NOT EXISTS checklist_sub_same_item_ins BEFORE INSERT ON checklist_items
WHEN NEW.parent_id IS NOT NULL AND ((SELECT item_id FROM checklist_items WHERE id=NEW.parent_id) IS NOT NEW.item_id
  OR (SELECT parent_id FROM checklist_items WHERE id=NEW.parent_id) IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'sub-item must sit directly under a row of the same list'); END;
CREATE TRIGGER IF NOT EXISTS checklist_sub_same_item_upd BEFORE UPDATE OF parent_id, item_id ON checklist_items
WHEN NEW.parent_id IS NOT NULL AND ((SELECT item_id FROM checklist_items WHERE id=NEW.parent_id) IS NOT NEW.item_id
  OR (SELECT parent_id FROM checklist_items WHERE id=NEW.parent_id) IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'sub-item must sit directly under a row of the same list'); END;
"""
SCHEMA_V10 = """
CREATE TABLE IF NOT EXISTS push_subscriptions(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  endpoint TEXT NOT NULL UNIQUE, p256dh TEXT NOT NULL, auth TEXT NOT NULL, user_agent TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_push_user ON push_subscriptions(user_id);
"""
SCHEMA_V11 = """
CREATE TABLE IF NOT EXISTS extension_pairing_codes(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  code_hash TEXT NOT NULL UNIQUE, name TEXT NOT NULL, scopes TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS extension_connections(token_id INTEGER PRIMARY KEY REFERENCES api_tokens(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS extension_captures(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL, item_id INTEGER REFERENCES items(id) ON DELETE SET NULL,
  result TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, UNIQUE(user_id, idempotency_key));
"""
COLOR_NAMES = {"red": "#c0392b", "orange": "#d9730d", "yellow": "#c9a227", "green": "#2f8f5b", "teal": "#1f8a8a",
               "blue": "#2f6fd0", "purple": "#7b4fc4", "pink": "#c8467f", "gray": "#6b7280", "grey": "#6b7280"}
COLOR_TARGETS = ("card", "text", "border")
_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")


def norm_color(v: str) -> str:
    """Named or #rgb/#rrggbb colour -> canonical #rrggbb. Anything else is rejected (it ends up in a style attribute)."""
    v = v.strip().lower()
    if v in COLOR_NAMES:
        return COLOR_NAMES[v]
    if not _HEX.fullmatch(v):
        raise ValueError("color must be a name (red, blue, ...) or a hex value like #2f6fd0")
    return "#" + "".join(c * 2 for c in v[1:]) if len(v) == 4 else v


TRASH_DAYS = 30
_SEG = r"[A-Za-z][\w-]{0,39}"
HASHTAG_RE = re.compile(rf"(?<![\w&/#])#({_SEG}(?:/{_SEG}){{0,4}})")
ITEM_COLS = {"title", "body", "content", "kind", "url", "source", "pinned", "done", "archived", "local_only",
             "processing_status", "meta", "parent_id", "color", "color_target", "expires_at"}


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def expiry_utc(value, tz: str = "UTC") -> str:
    """API expires_at -> stored UTC string. YYYY-MM-DD expires at the start of the NEXT day in `tz`; an ISO timestamp
    must carry an offset. Raises ValueError for anything else or a time that is not in the future."""
    if not isinstance(value, str):
        raise ValueError("expires_at must be a date (YYYY-MM-DD) or an ISO timestamp with a timezone")
    value = value.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            try:
                zone = ZoneInfo(tz or "UTC")
            except (ZoneInfoNotFoundError, ValueError):
                zone = UTC
            dt = datetime.combine(date.fromisoformat(value) + timedelta(days=1), time(0), zone)
        else:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo is None:
                raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("expires_at must be a date (YYYY-MM-DD) or an ISO timestamp with a timezone") from None
    out = dt.astimezone(UTC).replace(microsecond=0).isoformat(timespec="seconds")
    if out <= now_iso():
        raise ValueError("expires_at must be in the future")
    return out


def norm_keywords(words) -> list[str]:
    out = [re.sub(r"\s+", " ", str(w).strip().lower()) for w in words or []]
    if any(len(w) > 40 for w in out) or len(out) > 30:
        raise ValueError("at most 30 keywords of up to 40 characters")
    return list(dict.fromkeys(w for w in out if w))


def _tk(r):
    if r is not None:
        r["trigger_keywords"] = json.loads(r.get("trigger_keywords") or "[]")
    return r


def norm_tag(name: str) -> str:
    n = name.strip().lstrip("#").lower()
    if not re.fullmatch(r"[a-z][\w-]{0,39}(/[a-z][\w-]{0,39}){0,4}", n):  # `a/b/c` = nested, max 5 levels
        raise ValueError("invalid tag name")
    return n


def extract_hashtags(text: str) -> list[str]:
    return list(dict.fromkeys(m.lower() for m in HASHTAG_RE.findall(text or "")))


def auto_tags_for(kind: str, source: str, url: str | None) -> list[str]:
    tags = [source, kind]
    host = (urlsplit(url).hostname or "").lower() if url else ""
    for key, names in (("youtube", ("youtube.com", "youtu.be")), ("tiktok", ("tiktok.com",)),
                       ("instagram", ("instagram.com",))):
        if any(host == n or host.endswith("." + n) for n in names):
            tags.append(key)
    return tags


_COLS = "id, user_id, parent_id, title, body, kind, url, source, pinned, done, archived, local_only, processing_status, meta, created_at, updated_at, deleted_at, position, color, color_target, expires_at"
_FULL = "i." + _COLS.replace(", ", ", i.").replace("body,", "body, i.content,", 1)  # no embedding: _hydrate drops it
_LIST = _FULL.replace("i.content", "substr(i.content, 1, 300) AS content")


class Repo:
    """Every item/tag/reminder/asset method takes `uid` and filters on it in SQL: a row that belongs to someone
    else is indistinguishable from a missing one (routes turn that into 404)."""

    def __init__(self, path):
        self.path = path
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA temp_store=MEMORY")
        try:  # SQLite 3.43+; older builds fall back to a byte-exact length of the BLOB-cast value
            self.conn.execute("SELECT octet_length('é')")
            self._blen = "octet_length({})"
        except sqlite3.OperationalError:
            self._blen = "length(CAST({} AS BLOB))"
        self._emb_cache: OrderedDict[int, tuple[list[int], np.ndarray]] = OrderedDict()
        self._emb_lock = threading.Lock()
        self._migrate()

    # ---- plumbing ----
    def _migrate(self):
        """Fresh DB: create the v2 schema. Existing v1 (single-user) DB: back it up with SQLite's backup API
        (includes WAL contents), then upgrade in ONE transaction. Re-running is a no-op."""
        with self.lock:
            c = self.conn
            ver = c.execute("PRAGMA user_version").fetchone()[0]
            if ver >= SCHEMA_VERSION:
                return
            has_users = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone() is not None
            legacy = has_users and ver < 2  # v1 (single-user) needs the full upgrade; v2 only gains a table
            if has_users:
                self._backup("pre-multiuser" if legacy else f"pre-v{ver + 1}")
            c.execute("PRAGMA foreign_keys=OFF")  # table rebuilds; must be set outside a transaction
            try:
                c.execute("BEGIN IMMEDIATE")
                if legacy:
                    self._upgrade_v1()
                for st in _stmts(SCHEMA):
                    c.execute(st)
                self._add_cols(V5_COLS)
                for st in _stmts(SCHEMA_V5):
                    c.execute(st)
                for st in _stmts(SCHEMA_V6):
                    c.execute(st)
                self._add_cols(V7_COLS)
                for st in _stmts(SCHEMA_V7):
                    c.execute(st)
                self._add_cols(V8_COLS)
                for st in _stmts(SCHEMA_V8):
                    c.execute(st)
                self._add_cols(V9_COLS)
                for st in _stmts(SCHEMA_V10):
                    c.execute(st)
                for st in _stmts(SCHEMA_V11):
                    c.execute(st)
                self._add_cols(V12_COLS)
                for st in _stmts(SCHEMA_V12):
                    c.execute(st)
                for st in _stmts(SCHEMA_V13):
                    c.execute(st)
                for st in _stmts(SCHEMA_V14):
                    c.execute(st)
                for st in _stmts(SCHEMA_V15):
                    c.execute(st)
                c.execute("INSERT OR IGNORE INTO kv VALUES('server:instance_id', ?)", (json.dumps(secrets.token_hex(16)),))
                c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                if c.execute("PRAGMA foreign_key_check").fetchall():
                    raise sqlite3.IntegrityError("foreign key check failed after migration")
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise
            finally:
                c.execute("PRAGMA foreign_keys=ON")

    def _add_cols(self, spec: dict):
        for table, cols in spec.items():
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for col, ddl in cols.items():
                if col not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def _backup(self, label):
        dest = f"{self.path}.{label}-{datetime.now(UTC):%Y%m%d-%H%M%S-%f}.bak"
        os.close(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))  # private from the first byte
        dst = sqlite3.connect(dest)
        try:
            self.conn.backup(dst)
        finally:
            dst.close()
        os.chmod(dest, 0o600)

    def _upgrade_v1(self):
        c = self.conn
        r = c.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
        first = r[0] if r else None  # the first account becomes the administrator and owns everything
        c.execute("CREATE TABLE users_new(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL COLLATE NOCASE,"
                  " password_hash TEXT NOT NULL, created_at TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0,"
                  " disabled INTEGER NOT NULL DEFAULT 0)")
        c.execute("INSERT INTO users_new(id,username,password_hash,created_at,is_admin) SELECT id,username,password_hash,created_at,"
                  "(id=?) FROM users", (first,))
        c.execute("DROP TABLE users")
        c.execute("ALTER TABLE users_new RENAME TO users")
        for t in ("items", "reminders", "ai_audit_logs"):
            c.execute(f"ALTER TABLE {t} ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE")
            c.execute(f"UPDATE {t} SET user_id=?", (first,))
        c.execute("CREATE TABLE tags_new(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
                  " name TEXT NOT NULL, color TEXT NOT NULL DEFAULT '#888888', UNIQUE(user_id, name))")
        if first is not None:
            c.execute("INSERT INTO tags_new(id,user_id,name,color) SELECT id,?,name,color FROM tags", (first,))
        c.execute("DROP TABLE tags")
        c.execute("ALTER TABLE tags_new RENAME TO tags")
        c.execute("CREATE TABLE IF NOT EXISTS connector_maps(kind TEXT NOT NULL, external_id TEXT NOT NULL,"
                  " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, paused INTEGER NOT NULL DEFAULT 0,"
                  " PRIMARY KEY(kind, external_id))")
        if first is None:
            return

        def kv(key):
            r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            return json.loads(r[0]) if r else None
        # single-user allowlists -> mappings to the first user; the global lists are then dropped
        paused = {str(x) for x in (kv("telegram:paused") or [])}
        for name, field, kind in (("telegram", "allowed_user_ids", "telegram"), ("imap", "allowed_senders", "email")):
            cfg = kv(f"connector:{name}")
            if cfg is None:
                continue
            for ext in cfg.pop(field, []) or []:
                ext = str(ext).strip().lower()
                if ext:
                    c.execute("INSERT OR IGNORE INTO connector_maps VALUES(?,?,?,?)", (kind, ext, first, int(ext in paused)))
            c.execute("UPDATE kv SET value=? WHERE key=?", (json.dumps(cfg), f"connector:{name}"))
        c.execute("DELETE FROM kv WHERE key='telegram:paused'")
        c.execute("UPDATE kv SET key=? WHERE key='user:prefs'", (prefs_key(first),))

    def q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, a).fetchall()]

    def q1(self, sql, *a):
        r = self.q(sql, *a)
        return r[0] if r else None

    def x(self, sql, *a) -> int:
        with self.lock:
            return self.conn.execute(sql, a).lastrowid

    def n(self, sql, *a) -> int:
        """Rows affected."""
        with self.lock:
            return self.conn.execute(sql, a).rowcount

    def tx(self):
        return _Tx(self)

    def usage_rows(self, uid, blen=None) -> dict:
        """Per-user counts and byte totals (Trash included in bytes; *_trash is the Trash part) from one read snapshot,
        plus `previews`: [(filename, in_trash)] for the caller to size on disk after the lock is released."""
        B = lambda c: "COALESCE(" + (blen or self._blen).format(c) + ",0)"
        tr = "i.deleted_at IS NOT NULL"
        with self.tx():
            it = self.q1(f"SELECT COALESCE(SUM(deleted_at IS NULL),0) stashes, COALESCE(SUM(deleted_at IS NULL AND archived=1),0) archived, "
                         f"COALESCE(SUM(deleted_at IS NOT NULL),0) trash, "
                         f"COALESCE(SUM({B('title')}+{B('body')}+{B('content')}+{B('url')}+{B('meta')}),0) text, "
                         f"COALESCE(SUM(CASE WHEN {tr.replace('i.', '')} THEN {B('title')}+{B('body')}+{B('content')}+{B('url')}+{B('meta')} END),0) text_trash, "
                         f"COALESCE(SUM({B('embedding')}),0) emb, COALESCE(SUM(CASE WHEN {tr.replace('i.', '')} THEN {B('embedding')} END),0) emb_trash "
                         "FROM items WHERE user_id=?", uid)
            a = self.q1(f"SELECT COALESCE(SUM(a.size),0) files, COALESCE(SUM(CASE WHEN {tr} THEN a.size END),0) files_trash, "
                        f"COALESCE(SUM({B('p.ocr_text')}),0) ocr, COALESCE(SUM(CASE WHEN {tr} THEN {B('p.ocr_text')} END),0) ocr_trash "
                        "FROM assets a JOIN items i ON i.id=a.item_id LEFT JOIN asset_processing p ON p.asset_id=a.id WHERE i.user_id=?", uid)
            c = self.q1(f"SELECT COALESCE(SUM({B('c.text')}),0) n, COALESCE(SUM(CASE WHEN {tr} THEN {B('c.text')} END),0) t "
                        "FROM checklist_items c JOIN items i ON i.id=c.item_id WHERE i.user_id=?", uid)
            other = sum(self.q1(f"SELECT COALESCE(SUM({B(col)}),0) n FROM {t} WHERE user_id=?", uid)["n"]
                        for t, col in (("tags", "name"), ("pages", "name"), ("reminders", "title")))
            pv = self.q(f"SELECT p.preview_filename f, {tr} t FROM asset_processing p JOIN assets a ON a.id=p.asset_id "
                        "JOIN items i ON i.id=a.item_id WHERE i.user_id=? AND p.preview_filename IS NOT NULL", uid)
        return {"stashes": it["stashes"], "archived": it["archived"], "trash": it["trash"], "files": a["files"], "files_trash": a["files_trash"],
                "text": it["text"] + a["ocr"] + c["n"] + other, "text_trash": it["text_trash"] + a["ocr_trash"] + c["t"],
                "embedding": it["emb"], "embedding_trash": it["emb_trash"], "previews": [(r["f"], bool(r["t"])) for r in pv]}

    def close(self):
        self.conn.close()

    # ---- users / sessions / tokens ----
    def user_count(self) -> int:
        return self.q1("SELECT COUNT(*) n FROM users")["n"]

    def create_user(self, username, pw_hash, admin=False) -> int:
        return self.x("INSERT INTO users(username,password_hash,created_at,is_admin) VALUES(?,?,?,?)",
                      username, pw_hash, now_iso(), int(admin))

    def get_user_by_name(self, username):
        return self.q1("SELECT * FROM users WHERE username=?", username)

    @staticmethod
    def _flags(u):
        if u:
            u["is_admin"], u["disabled"] = bool(u["is_admin"]), bool(u["disabled"])
            if "totp_enabled" in u:
                u["totp_enabled"] = bool(u["totp_enabled"])
        return u

    def get_user(self, uid):
        return self._flags(self.q1("SELECT id,username,created_at,is_admin,disabled,EXISTS(SELECT 1 FROM user_totp t WHERE t.user_id=users.id AND t.enabled=1) AS totp_enabled FROM users WHERE id=?", uid))

    def get_user_pw(self, uid):
        return self.q1("SELECT * FROM users WHERE id=?", uid)

    def list_users(self):
        users = self.q("SELECT id,username,created_at,is_admin,disabled,EXISTS(SELECT 1 FROM user_totp t WHERE t.user_id=users.id AND t.enabled=1) AS totp_enabled FROM users ORDER BY id")
        for u in users:
            self._flags(u)
            u["mappings"] = self.mappings(u["id"])
        return users

    def set_password(self, uid, pw_hash):
        with self.tx():
            self.x("UPDATE users SET password_hash=? WHERE id=?", pw_hash, uid)
            self.x("DELETE FROM sessions WHERE user_id=?", uid)
            self.x("DELETE FROM login_challenges WHERE user_id=?", uid)

    def reset_password(self, uid, pw_hash):
        """Admin reset: new password, all sessions ended, API tokens revoked."""
        with self.tx():
            self.x("UPDATE users SET password_hash=? WHERE id=?", pw_hash, uid)
            self.x("DELETE FROM sessions WHERE user_id=?", uid)
            self.x("DELETE FROM login_challenges WHERE user_id=?", uid)
            self.x("UPDATE api_tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", now_iso(), uid)

    def logout_all(self, uid, integrations: bool):
        """End every web session; optionally also revoke API tokens and drop pairing codes and push subscriptions."""
        with self.tx():
            self.x("DELETE FROM sessions WHERE user_id=?", uid)
            if integrations:
                self.x("UPDATE api_tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", now_iso(), uid)
                for t in ("extension_pairing_codes", "push_subscriptions"):
                    self.x(f"DELETE FROM {t} WHERE user_id=?", uid)

    def set_disabled(self, uid, disabled: bool):
        with self.tx():
            self.x("UPDATE users SET disabled=? WHERE id=?", int(disabled), uid)
            if disabled:
                self.x("DELETE FROM login_challenges WHERE user_id=?", uid)
                self.x("DELETE FROM sessions WHERE user_id=?", uid)
                self.x("UPDATE api_tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", now_iso(), uid)

    def remove_user(self, uid) -> list[str]:
        """Delete the account and its whole library (FK cascades); returns upload filenames for the caller to unlink."""
        with self.tx():
            files = [r["stored_name"] for r in self.q("SELECT a.stored_name FROM assets a JOIN items i ON i.id=a.item_id "
                                                      "WHERE i.user_id=?", uid)]
            files += PREVIEW_PREFIX_LIST(self.q("SELECT p.preview_filename f FROM asset_processing p JOIN assets a ON a.id=p.asset_id "
                                                "JOIN items i ON i.id=a.item_id WHERE i.user_id=?", uid))
            self.x("DELETE FROM items_fts WHERE rowid IN (SELECT id FROM items WHERE user_id=?)", uid)
            self.x("DELETE FROM kv WHERE key=?", prefs_key(uid))
            self.x("DELETE FROM kv WHERE key=?", f"rpending:{uid}")
            self.x("DELETE FROM kv WHERE key=?", f"digest:{uid}")
            self.x("DELETE FROM kv WHERE key LIKE ?", f"last:{uid}:%")  # chat capture follow-up targets
            self.x("DELETE FROM users WHERE id=?", uid)
        self._emb_drop(uid)
        return files

    def purge_expired_auth(self) -> int:
        now = now_iso()
        return self.n("DELETE FROM sessions WHERE expires_at<?", now) + self.n("DELETE FROM pairing_codes WHERE expires_at<?", now) + self.n("DELETE FROM extension_pairing_codes WHERE expires_at<?", now) + self.n("DELETE FROM login_challenges WHERE expires_at<?", now)

    # ---- two-factor ----
    def totp_row(self, uid):
        return self.q1("SELECT * FROM user_totp WHERE user_id=?", uid)

    def totp_begin(self, uid, secret_enc, expires_at):
        """Store a pending (not yet enabled) secret; replaces an earlier pending one. Caller has checked it is not enabled."""
        self.x("INSERT INTO user_totp(user_id,secret_enc,enabled,pending_expires_at,last_step,updated_at) VALUES(?,?,0,?,NULL,?) "
               "ON CONFLICT(user_id) DO UPDATE SET secret_enc=excluded.secret_enc, pending_expires_at=excluded.pending_expires_at, "
               "last_step=NULL, updated_at=excluded.updated_at WHERE enabled=0", uid, secret_enc, expires_at, now_iso())

    def totp_claim_step(self, uid, step) -> bool:
        """Atomic replay guard: True only for the first use of a step newer than any accepted before."""
        return self.n("UPDATE user_totp SET last_step=? WHERE user_id=? AND enabled=1 AND (last_step IS NULL OR last_step<?)", step, uid, step) == 1

    def totp_enable(self, uid, step, code_hashes, keep_session=None) -> bool:
        with self.tx():
            if self.n("UPDATE user_totp SET enabled=1, pending_expires_at=NULL, last_step=?, updated_at=? WHERE user_id=? AND enabled=0",
                      step, now_iso(), uid) != 1:
                return False
            self.set_recovery(uid, code_hashes)
            self.x("DELETE FROM login_challenges WHERE user_id=?", uid)
            self.x("DELETE FROM sessions WHERE user_id=? AND token_hash IS NOT ?", uid, keep_session)
        return True

    def set_recovery(self, uid, code_hashes):
        with self.tx():
            self.x("DELETE FROM totp_recovery WHERE user_id=?", uid)
            for h in code_hashes:
                self.x("INSERT INTO totp_recovery(user_id,code_hash) VALUES(?,?)", uid, h)

    def consume_recovery(self, uid, code_hash) -> bool:
        return self.n("UPDATE totp_recovery SET used_at=? WHERE id=(SELECT id FROM totp_recovery WHERE user_id=? AND code_hash=? AND used_at IS NULL LIMIT 1) "
                      "AND used_at IS NULL", now_iso(), uid, code_hash) == 1

    def totp_reset(self, uid, end_sessions=False):
        """Remove two-factor entirely (disable / admin reset / local CLI) and drop pending sign-ins."""
        with self.tx():
            for t in ("user_totp", "totp_recovery", "login_challenges") + (("sessions",) if end_sessions else ()):
                self.x(f"DELETE FROM {t} WHERE user_id=?", uid)

    def create_challenge(self, token_hash, uid, expires_at):
        self.x("INSERT INTO login_challenges VALUES(?,?,?,0,?)", token_hash, uid, expires_at, now_iso())

    def get_challenge(self, token_hash):
        r = self.q1("SELECT * FROM login_challenges WHERE token_hash=?", token_hash)
        if r and r["expires_at"] < now_iso():
            self.delete_challenge(token_hash)
            return None
        return r

    def challenge_attempt(self, token_hash) -> bool:
        """Reserve one of the 5 tries before checking the code, so parallel guesses cannot exceed the cap."""
        return self.n("UPDATE login_challenges SET failed_attempts=failed_attempts+1 WHERE token_hash=? AND failed_attempts<5", token_hash) == 1

    def prune_challenge(self, token_hash):
        self.x("DELETE FROM login_challenges WHERE token_hash=? AND failed_attempts>=5", token_hash)

    def delete_challenge(self, token_hash) -> bool:
        return self.n("DELETE FROM login_challenges WHERE token_hash=?", token_hash) == 1

    def create_session(self, token_hash, uid, expires_at):
        self.x("INSERT INTO sessions VALUES(?,?,?)", token_hash, uid, expires_at)

    def session_user(self, token_hash):
        r = self.q1("SELECT user_id, expires_at FROM sessions WHERE token_hash=?", token_hash)
        if not r:
            return None
        if r["expires_at"] < now_iso():
            self.delete_session(token_hash)
            return None
        return r["user_id"]

    def delete_session(self, token_hash):
        self.x("DELETE FROM sessions WHERE token_hash=?", token_hash)

    def create_api_token(self, uid, name, token_hash, scopes) -> int:
        return self.x("INSERT INTO api_tokens(user_id,name,token_hash,scopes,created_at) VALUES(?,?,?,?,?)",
                      uid, name, token_hash, ",".join(scopes), now_iso())

    def api_token_by_hash(self, token_hash):
        """Live token (not revoked, not expired). `expires_at`/`paired` are set only for extension-paired tokens."""
        r = self.q1("SELECT t.*, c.expires_at, c.token_id IS NOT NULL AS paired FROM api_tokens t "
                    "LEFT JOIN extension_connections c ON c.token_id=t.id WHERE t.token_hash=? AND t.revoked_at IS NULL", token_hash)
        if r:
            now = now_iso()
            if r["expires_at"] and r["expires_at"] <= now:
                return None
            # throttle: last_used_at is only a display hint, don't turn every read into a write
            if not r["last_used_at"] or r["last_used_at"] < (datetime.fromisoformat(now) - timedelta(seconds=60)).isoformat(timespec="seconds"):
                self.x("UPDATE api_tokens SET last_used_at=? WHERE id=?", now, r["id"])
        return r

    def list_api_tokens(self, uid):
        return self.q("SELECT t.id,t.name,t.scopes,t.created_at,t.last_used_at,t.revoked_at,c.expires_at FROM api_tokens t "
                      "LEFT JOIN extension_connections c ON c.token_id=t.id WHERE t.user_id=? ORDER BY t.id", uid)

    def set_ext_pairing_code(self, uid, code_hash, name, scopes, expires_at):
        """One live code per user: a new one replaces any unused older one."""
        self.x("INSERT INTO extension_pairing_codes VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET code_hash=excluded.code_hash, "
               "name=excluded.name, scopes=excluded.scopes, expires_at=excluded.expires_at", uid, code_hash, name, ",".join(scopes), expires_at)

    def consume_ext_pairing_code(self, code_hash, token_hash, token_expires_at):
        """Spend the code and create the paired token in ONE transaction. None if unknown/expired/spent/disabled user."""
        with self.tx():
            row = self.q1("SELECT p.* FROM extension_pairing_codes p JOIN users u ON u.id=p.user_id "
                          "WHERE p.code_hash=? AND p.expires_at>? AND u.disabled=0", code_hash, now_iso())
            if not row or self.n("DELETE FROM extension_pairing_codes WHERE code_hash=?", code_hash) != 1:  # single use, even under races
                return None
            scopes = row["scopes"].split(",")
            tid = self.create_api_token(row["user_id"], row["name"], token_hash, scopes)
            self.x("INSERT INTO extension_connections VALUES(?,?)", tid, token_expires_at)
            return {"user_id": row["user_id"], "token_id": tid, "scopes": scopes}

    def revoke_api_token(self, uid, tid) -> bool:
        return self.n("UPDATE api_tokens SET revoked_at=? WHERE id=? AND user_id=? AND revoked_at IS NULL", now_iso(), tid, uid) > 0

    # ---- connector mappings (external Telegram id / sender address -> user) ----
    def mappings(self, uid) -> dict:
        out = {"telegram": [], "email": []}  # administrator-editable kinds; Slack links are managed via pairing only
        for r in self.q("SELECT kind, external_id FROM connector_maps WHERE user_id=? ORDER BY external_id", uid):
            if r["kind"] in out:
                out[r["kind"]].append(r["external_id"])
        return out

    # ---- chat pairing (Telegram / Slack) ----
    def linked_accounts(self, uid) -> list[dict]:
        return self.q("SELECT kind, external_id FROM connector_maps WHERE user_id=? AND kind IN ('telegram','slack') "
                      "ORDER BY kind, external_id", uid)

    def unlink_account(self, uid, kind, external_id) -> bool:
        return self.n("DELETE FROM connector_maps WHERE user_id=? AND kind=? AND external_id=? AND kind IN ('telegram','slack')",
                      uid, kind, str(external_id).strip().lower()) > 0

    def set_pairing_code(self, uid, code_hash, expires_at):
        """One live code per user: a new one replaces any unused older one."""
        self.x("INSERT INTO pairing_codes VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
               "code_hash=excluded.code_hash, expires_at=excluded.expires_at", uid, code_hash, expires_at)

    def consume_pairing_code(self, code_hash, kind, external_id) -> str:
        """Atomically spend a code and link the chat account. Returns 'ok', 'invalid' (unknown/expired/spent/disabled user)
        or 'taken' (that chat account already belongs to another user; the code is NOT spent)."""
        ext = str(external_id).strip().lower()
        with self.tx():
            row = self.q1("SELECT p.user_id FROM pairing_codes p JOIN users u ON u.id=p.user_id "
                          "WHERE p.code_hash=? AND p.expires_at>? AND u.disabled=0", code_hash, now_iso())
            if not row:
                return "invalid"
            o = self.q1("SELECT user_id FROM connector_maps WHERE kind=? AND external_id=?", kind, ext)
            if o and o["user_id"] != row["user_id"]:
                return "taken"
            if self.n("DELETE FROM pairing_codes WHERE code_hash=?", code_hash) != 1:  # single use, even under races
                return "invalid"
            self.x("INSERT OR IGNORE INTO connector_maps(kind,external_id,user_id) VALUES(?,?,?)", kind, ext, row["user_id"])
            return "ok"

    def set_mappings(self, uid, kind, ids: list[str]):
        """Replace a user's mappings of one kind. Raises KeyError(id) if an id already belongs to another user."""
        ids = list(dict.fromkeys(i.strip().lower() for i in ids if i.strip()))
        with self.tx():
            for i in ids:
                o = self.q1("SELECT user_id FROM connector_maps WHERE kind=? AND external_id=?", kind, i)
                if o and o["user_id"] != uid:
                    raise KeyError(i)
            keep = ",".join("?" * len(ids))
            self.x(f"DELETE FROM connector_maps WHERE user_id=? AND kind=?" + (f" AND external_id NOT IN ({keep})" if ids else ""),
                   uid, kind, *ids)
            for i in ids:
                self.x("INSERT OR IGNORE INTO connector_maps(kind,external_id,user_id) VALUES(?,?,?)", kind, i, uid)

    def mapped_user(self, kind, external_id):
        """Enabled owner of an external identity, else None (unmapped and disabled users are both ignored)."""
        return self.q1("SELECT u.id, u.is_admin, m.paused FROM connector_maps m JOIN users u ON u.id=m.user_id "
                       "WHERE m.kind=? AND m.external_id=? AND u.disabled=0", kind, str(external_id).strip().lower())

    def has_mappings(self, kind) -> bool:
        return self.q1("SELECT 1 x FROM connector_maps WHERE kind=?", kind) is not None

    def set_paused(self, kind, external_id, paused: bool):
        self.x("UPDATE connector_maps SET paused=? WHERE kind=? AND external_id=?", int(paused), kind, str(external_id).lower())

    # ---- kv ----
    def kv_get(self, key, default=None):
        r = self.q1("SELECT value FROM kv WHERE key=?", key)
        return json.loads(r["value"]) if r else default

    def kv_set(self, key, value):
        self.x("INSERT INTO kv VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, json.dumps(value))

    def kv_set_user(self, uid, key, value):
        """kv_set for a user-scoped key; no-op once the user is gone, so late work cannot resurrect it."""
        self.x("INSERT INTO kv SELECT ?,? WHERE EXISTS(SELECT 1 FROM users WHERE id=?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, json.dumps(value), uid)

    def prefs(self, uid) -> dict:
        return self.kv_get(prefs_key(uid), {}) or {}

    def set_prefs(self, uid, prefs: dict):
        self.kv_set_user(uid, prefs_key(uid), prefs)

    # ---- tags ----
    def _tag_id(self, uid, name, color=None) -> int:
        r = self.q1("SELECT id FROM tags WHERE user_id=? AND name=?", uid, name)
        if r:
            return r["id"]
        parent = self._tag_id(uid, name.rsplit("/", 1)[0]) if "/" in name else None  # `a/b` creates `a`
        return self.x("INSERT INTO tags(user_id,name,color,parent_id) VALUES(?,?,?,?)", uid, name, color or "#888888", parent)

    def set_item_tags(self, uid, item_id, names, auto: bool):
        """Replace the auto (or manual) tag set of an item."""
        if not self.owns(uid, item_id):
            return
        with self.tx():
            self.x("DELETE FROM item_tags WHERE item_id=? AND auto=?", item_id, int(auto))
            for n in dict.fromkeys(names):
                self.x("INSERT OR IGNORE INTO item_tags VALUES(?,?,?)", item_id, self._tag_id(uid, norm_tag(n)), int(auto))
        self.reindex(item_id)

    def add_manual_tags(self, uid, item_id, names):
        if not self.owns(uid, item_id):
            return
        for n in names:
            self.x("INSERT OR IGNORE INTO item_tags VALUES(?,?,0)", item_id, self._tag_id(uid, norm_tag(n)))
        self.reindex(item_id)

    def keyword_tags(self, uid, text: str) -> list[str]:
        """Existing tags whose leaf name (3+ chars) or trigger keywords occur as whole words in `text`."""
        low, out = (text or "").lower(), []
        for t in self.q("SELECT name, trigger_keywords FROM tags WHERE user_id=?", uid):
            words = [t["name"].rsplit("/", 1)[-1], *json.loads(t["trigger_keywords"] or "[]")]
            if any(len(w) >= 3 and re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low) for w in words):
                out.append(t["name"])
        return out

    def manual_tags(self, uid, item_id) -> list[str]:
        return [r["name"] for r in self.q("SELECT t.name FROM item_tags it JOIN tags t ON t.id=it.tag_id JOIN items i ON i.id=it.item_id "
                                          "WHERE it.item_id=? AND it.auto=0 AND i.user_id=? ORDER BY t.name", item_id, uid)]

    def list_tags(self, uid):
        """Flat list; `parent_id` + path-style `name` ("a/b") let the client build the tree."""
        rows = self.q("SELECT t.id,t.name,t.color,t.parent_id,t.hidden,t.trigger_keywords,COUNT(i.id) count FROM tags t LEFT JOIN item_tags it ON it.tag_id=t.id "
                      "LEFT JOIN items i ON i.id=it.item_id AND i.deleted_at IS NULL WHERE t.user_id=? GROUP BY t.id ORDER BY t.name", uid)
        return [_tk(r) for r in rows]

    def _tag(self, uid, tid):
        return _tk(self.q1("SELECT id,name,color,parent_id,hidden,trigger_keywords FROM tags WHERE id=? AND user_id=?", tid, uid))

    def create_tag(self, uid, name, color) -> dict:
        n = norm_tag(name)
        if self.q1("SELECT 1 FROM tags WHERE user_id=? AND name=?", uid, n):
            raise KeyError("exists")
        return self._tag(uid, self._tag_id(uid, n, color))

    def update_tag(self, uid, tid, name=None, color=None, parent=UNSET, hidden=None, keywords=None):
        with self.tx():
            return self._update_tag(uid, tid, name, color, parent, hidden, keywords)

    def _rename_tag(self, uid, t, new):
        """Rename/move a tag and its descendants (names are paths). Rejects cycles and collisions."""
        old = t["name"]
        if new == old:
            return
        if new.startswith(old + "/"):
            raise ValueError("a tag cannot be nested under itself")
        moved = self.q("SELECT id,name FROM tags WHERE user_id=? AND (id=? OR substr(name,1,?)=?)", uid, t["id"], len(old) + 1, old + "/")
        mids = {r["id"] for r in moved}
        plan = [(r["id"], new + r["name"][len(old):]) for r in moved]
        for _, n in plan:
            hit = self.q1("SELECT id FROM tags WHERE user_id=? AND name=?", uid, n)
            if hit and hit["id"] not in mids:
                raise KeyError("exists")
        parent = self._tag_id(uid, new.rsplit("/", 1)[0]) if "/" in new else None
        if parent in mids:
            raise ValueError("a tag cannot be nested under itself")
        for i, n in plan:
            self.x("UPDATE tags SET name=? WHERE id=? AND user_id=?", n, i, uid)
        self.x("UPDATE tags SET parent_id=? WHERE id=? AND user_id=?", parent, t["id"], uid)
        for i in mids:
            for r in self.q("SELECT item_id FROM item_tags WHERE tag_id=?", i):
                self.reindex(r["item_id"])

    def _update_tag(self, uid, tid, name, color, parent, hidden, keywords=None):
        t = self._tag(uid, tid)
        if not t:
            return None
        if parent is not UNSET:
            pt = None
            if parent is not None:
                pt = self._tag(uid, parent)
                if not pt:
                    return None  # someone else's (or missing) tag: same as not found
            leaf = (name and norm_tag(name) or t["name"]).rsplit("/", 1)[-1]
            name = f"{pt['name']}/{leaf}" if pt else leaf
        if name is not None:
            self._rename_tag(uid, t, norm_tag(name))
        if color is not None:
            self.x("UPDATE tags SET color=? WHERE id=? AND user_id=?", color, tid, uid)
        if hidden is not None:
            self.x("UPDATE tags SET hidden=? WHERE id=? AND user_id=?", int(hidden), tid, uid)
        if keywords is not None:
            self.x("UPDATE tags SET trigger_keywords=? WHERE id=? AND user_id=?", json.dumps(norm_keywords(keywords)), tid, uid)
        return self._tag(uid, tid)

    def delete_tag(self, uid, tid) -> bool:
        with self.tx():
            return self._delete_tag(uid, tid)

    def _delete_tag(self, uid, tid) -> bool:
        ids = [r["item_id"] for r in self.q("SELECT item_id FROM item_tags WHERE tag_id=? AND tag_id IN "
                                            "(SELECT id FROM tags WHERE user_id=?)", tid, uid)]
        ok = self.n("DELETE FROM tags WHERE id=? AND user_id=?", tid, uid) > 0
        for i in ids:
            self.reindex(i)
        return ok

    # ---- items ----
    def owns(self, uid, iid) -> bool:
        return self.q1("SELECT 1 x FROM items WHERE id=? AND user_id=?", iid, uid) is not None

    def item_owner(self, iid):
        """For the background worker only (it is handed an id from our own queue)."""
        r = self.q1("SELECT user_id FROM items WHERE id=?", iid)
        return r["user_id"] if r else None

    def create_item(self, uid, *, title="", body="", kind="note", url=None, source="web", local_only=False,
                    status="ready", parent_id=None, checklist: list[str] | None = None, expires_at=None) -> int:
        if parent_id is not None and not self.owns(uid, parent_id):
            raise ValueError("parent item not found")
        ts = now_iso()
        with self.tx():
            iid = self.x("INSERT INTO items(user_id,parent_id,title,body,kind,url,source,local_only,processing_status,created_at,updated_at,expires_at)"
                         " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", uid, parent_id, title, body, kind, url, source, int(local_only), status, ts, ts, expires_at)
            for pos, t in enumerate(checklist or []):
                self.x("INSERT INTO checklist_items(item_id,text,position) VALUES(?,?,?)", iid, t, pos)
        return iid

    def update_item(self, uid, iid, **fields) -> bool:
        fields = {k: v for k, v in fields.items() if k in ITEM_COLS}
        if "parent_id" in fields and fields["parent_id"] is not None and not self.owns(uid, fields["parent_id"]):
            raise ValueError("parent item not found")
        if "meta" in fields and not isinstance(fields["meta"], str):
            fields["meta"] = json.dumps(fields["meta"])
        for k in ("pinned", "done", "archived", "local_only"):
            if k in fields:
                fields[k] = int(bool(fields[k]))
        if "color" in fields:  # empty/None clears both colour fields
            fields["color"] = norm_color(fields["color"]) if fields["color"] else None
            fields["color_target"] = (fields.get("color_target") or "card") if fields["color"] else None
        if fields.get("color_target") not in (None, *COLOR_TARGETS):
            raise ValueError("color_target must be card, text or border")
        cols = "".join(f"{k}=?, " for k in fields)
        if not self.n(f"UPDATE items SET {cols}updated_at=? WHERE id=? AND user_id=?", *fields.values(), now_iso(), iid, uid):
            return False
        self.reindex(iid)
        return True

    def add_asset(self, uid, item_id, asset_id, stored_name, original_name, mime, size, kind):
        if not self.owns(uid, item_id):
            raise ValueError("item not found")
        self.x("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", asset_id, item_id, stored_name, original_name, mime, size, kind)

    def get_asset(self, uid, asset_id):
        return self.q1("SELECT a.*, i.deleted_at FROM assets a JOIN items i ON i.id=a.item_id WHERE a.id=? AND i.user_id=?", asset_id, uid)

    # ---- image text / PDF previews (worker + media route; callers have checked ownership where it matters) ----
    def asset_proc(self, asset_id):
        return self.q1("SELECT * FROM asset_processing WHERE asset_id=?", asset_id) or {}

    def set_proc(self, asset_id, **f) -> bool:
        """Upsert processing state; False if the asset no longer exists (deleted mid-processing: discard the result)."""
        cols = list(f)
        return self.n(f"INSERT INTO asset_processing(asset_id,{','.join(cols)},updated_at) SELECT id,{','.join('?' * len(cols))},? FROM assets WHERE id=? "
                      f"ON CONFLICT(asset_id) DO UPDATE SET {','.join(f'{c}=excluded.{c}' for c in cols)},updated_at=excluded.updated_at",
                      *f.values(), now_iso(), asset_id) > 0

    def asset_job(self, asset_id):
        """Asset + owner + whether its item is live (not in Trash, not past its expiry); None if gone."""
        r = self.q1("SELECT a.id,a.item_id,a.stored_name,a.kind,i.user_id,i.deleted_at,i.expires_at FROM assets a JOIN items i ON i.id=a.item_id WHERE a.id=?", asset_id)
        if r:
            r["live"] = r["deleted_at"] is None and not (r["expires_at"] and r["expires_at"] <= now_iso())
        return r

    def ocr_block(self, iid) -> str:
        return "\n\n".join(r["ocr_text"] for r in self.q("SELECT p.ocr_text FROM asset_processing p JOIN assets a ON a.id=p.asset_id "
                                                         "WHERE a.item_id=? AND p.ocr_text<>'' ORDER BY a.rowid", iid))

    def set_content_quiet(self, iid, content):
        """Replace extracted text without touching updated_at, then refresh keyword search."""
        self.x("UPDATE items SET content=? WHERE id=?", content, iid)
        self.reindex(iid)

    def assets_needing_work(self, uid=None) -> list[str]:
        """Live (not trashed, not expired) JPEG/PNG/WebP/PDF assets with unfinished OCR or preview work, newest first."""
        now = now_iso()
        return [r["id"] for r in self.q(
            "SELECT a.id FROM assets a JOIN items i ON i.id=a.item_id LEFT JOIN asset_processing p ON p.asset_id=a.id "
            "WHERE i.deleted_at IS NULL AND (i.expires_at IS NULL OR i.expires_at>?)  "
            "AND ((lower(a.stored_name) GLOB '*.jp*g' OR lower(a.stored_name) GLOB '*.png' OR lower(a.stored_name) GLOB '*.webp') AND (p.ocr_status IS NULL OR p.ocr_status='pending') "
            "  OR lower(a.stored_name) GLOB '*.pdf' AND (p.preview_status IS NULL OR p.preview_status='pending')) "
            + ("AND i.user_id=? " if uid else "") + "ORDER BY i.created_at DESC, a.rowid DESC", *( [now] + ([uid] if uid else []) ))]

    def assets_ocr_done(self) -> list[str]:
        """Live JPEG/PNG/WebP assets whose OCR finished with text, newest first (candidates for the one-time dark-background refresh)."""
        return [r["id"] for r in self.q(
            "SELECT a.id FROM assets a JOIN items i ON i.id=a.item_id JOIN asset_processing p ON p.asset_id=a.id "
            "WHERE i.deleted_at IS NULL AND (i.expires_at IS NULL OR i.expires_at>?) AND p.ocr_status='done' AND p.ocr_text<>'' "
            "AND (lower(a.stored_name) GLOB '*.jp*g' OR lower(a.stored_name) GLOB '*.png' OR lower(a.stored_name) GLOB '*.webp') "
            "ORDER BY i.created_at DESC, a.rowid DESC", now_iso())]

    def get_item(self, uid, iid, full=True):
        r = self.q1(f"SELECT {_FULL} FROM items i WHERE i.id=? AND i.user_id=?", iid, uid)
        return self._hydrate([r], full)[0] if r else None

    def _hydrate(self, rows, full=True):
        if not rows:
            return []
        ids = [r["id"] for r in rows]
        ph = ",".join("?" * len(ids))
        tags, assets, checks, pages = {}, {}, {}, {}
        for g in self.q(f"SELECT ip.item_id, p.id, p.name FROM item_pages ip JOIN pages p ON p.id=ip.page_id "
                        f"WHERE ip.item_id IN ({ph}) ORDER BY p.position, p.name", *ids):
            pages.setdefault(g["item_id"], []).append({"id": g["id"], "name": g["name"]})
        for t in self.q(f"SELECT it.item_id, t.name, t.color, it.auto FROM item_tags it JOIN tags t ON t.id=it.tag_id "
                        f"WHERE it.item_id IN ({ph}) ORDER BY t.name", *ids):
            tags.setdefault(t["item_id"], []).append({"name": t["name"], "color": t["color"], "auto": bool(t["auto"])})
        for a in self.q(f"SELECT a.id,a.item_id,a.original_name,a.mime,a.size,a.kind,p.ocr_status,p.ocr_text,(p.preview_status='done' AND p.preview_filename IS NOT NULL) hp "
                        f"FROM assets a LEFT JOIN asset_processing p ON p.asset_id=a.id WHERE a.item_id IN ({ph})", *ids):
            assets.setdefault(a["item_id"], []).append({"id": a["id"], "filename": a["original_name"], "mime": a["mime"],
                                                        "size": a["size"], "kind": a["kind"], "url": f"/api/v1/media/{a['id']}",
                                                        "has_preview": bool(a["hp"]), "preview_url": f"/api/v1/media/{a['id']}/preview" if a["hp"] else None,
                                                        "ocr_status": a["ocr_status"],
                                                        "ocr_text": a["ocr_text"] if full or a["ocr_text"] is None else a["ocr_text"][:300]})
        for c in self.q(f"SELECT id,item_id,text,done,position,parent_id FROM checklist_items WHERE item_id IN ({ph}) ORDER BY position,id", *ids):
            checks.setdefault(c["item_id"], []).append({"id": c["id"], "text": c["text"], "done": bool(c["done"]), "position": c["position"],
                                                        "parent_id": c["parent_id"]})
        links = {r["id"]: r["n"] for r in self.q(
            f"SELECT x.id, COUNT(*) n FROM (SELECT item_a id, item_b o FROM item_links WHERE item_a IN ({ph}) "
            f"UNION ALL SELECT item_b, item_a FROM item_links WHERE item_b IN ({ph})) x "
            f"JOIN items s ON s.id=x.id JOIN items o ON o.id=x.o AND o.user_id=s.user_id AND o.deleted_at IS NULL GROUP BY x.id", *ids, *ids)}
        out = []
        for r in rows:
            r = dict(r)
            r["link_count"] = links.get(r["id"], 0)
            r.pop("embedding", None)
            for k in ("pinned", "done", "archived", "local_only"):
                r[k] = bool(r[k])
            r["meta"] = json.loads(r["meta"] or "{}")
            if not full:
                r["content"] = r["content"][:300]
            r.update(pages=pages.get(r["id"], []), tags=tags.get(r["id"], []), assets=assets.get(r["id"], []), checklist=checks.get(r["id"], []))
            out.append(r)
        return out

    @staticmethod
    def _filter(uid: int, f: dict):
        """WHERE clause for items `i`. The owner test is always first, so ownership is applied before any ranking/limit."""
        w, p = ["i.user_id=?"], [uid]
        if f.get("trash"):
            w.append("i.deleted_at IS NOT NULL")
        else:
            w.append("i.deleted_at IS NULL")
            if f.get("linked_to") is None:  # a linked view shows archived items too, like related()
                w.append("i.archived=?")
                p.append(int(bool(f.get("archived"))))
        if f.get("linked_to") is not None:
            w.append("i.deleted_at IS NULL")  # linked views never include trashed items
            # both link directions; the source must be the same user's, and is never listed
            w.append("i.id<>? AND EXISTS(SELECT 1 FROM items s WHERE s.id=? AND s.user_id=i.user_id) AND EXISTS("
                     "SELECT 1 FROM item_links l WHERE (l.item_a=? AND l.item_b=i.id) OR (l.item_b=? AND l.item_a=i.id))")
            p += [f["linked_to"]] * 4
        for k in ("pinned", "done", "local_only"):
            if f.get(k) is not None:
                w.append(f"i.{k}=?")
                p.append(int(f[k]))
        for n in f.get("required_tags") or []:
            w.append("EXISTS(SELECT 1 FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE it.item_id=i.id AND t.user_id=i.user_id "
                     "AND (t.name=? OR substr(t.name,1,?)=?))")
            p += [n, len(n) + 1, n + "/"]
        for k in ("kind", "source"):
            if f.get(k):
                w.append(f"i.{k}=?")
                p.append(f[k])
        if f.get("exclude_local_only"):
            w.append("i.local_only=0")
        names = list(dict.fromkeys([*([f["tag"]] if f.get("tag") else []), *(f.get("tags") or [])]))
        if names:  # a tag also matches its descendants ("a" matches "a/b"); match=all needs every tag, any needs one
            one = ("EXISTS(SELECT 1 FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE it.item_id=i.id AND t.user_id=i.user_id "
                   "AND (t.name=? OR substr(t.name,1,?)=?))")
            for n in names:
                p += [n, len(n) + 1, n + "/"]
            w.append("(" + (" AND " if f.get("match") == "all" else " OR ").join([one] * len(names)) + ")")
        if f.get("page") is not None:
            w.append("EXISTS(SELECT 1 FROM item_pages ip JOIN pages pg ON pg.id=ip.page_id WHERE ip.item_id=i.id AND pg.id=? AND pg.user_id=i.user_id)")
            p.append(f["page"])
        if f.get("no_tag"):  # no user-applied tags (automatic #web/#note etc. don't count)
            w.append("NOT EXISTS(SELECT 1 FROM item_tags it WHERE it.item_id=i.id AND it.auto=0)")
        if f.get("start"):
            w.append("i.created_at>=?")
            p.append(f["start"])
        if f.get("end"):
            w.append("i.created_at<?")
            p.append(f["end"])
        return " AND ".join(w), p

    def list_items(self, uid, f: dict, limit=50, offset=0):
        w, p = self._filter(uid, f)
        order = "i.deleted_at DESC" if f.get("trash") else f"i.pinned DESC, {SORT_KEY}, i.id DESC"
        rows = self.q(f"SELECT {_LIST} FROM items i WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?", *p, limit, offset)
        return self._hydrate(rows, full=False)

    def reorder(self, uid, ids: list[int]) -> bool:
        """Permute the sort keys the given items already hold, so everything else keeps its place. False if any
        id is not the caller's live item; ValueError if the ids mix pinned and unpinned."""
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate ids")
        rows = self.q(f"SELECT i.id, i.pinned, {SORT_KEY} AS k FROM items i WHERE i.user_id=? AND i.deleted_at IS NULL "
                      f"AND i.id IN ({','.join('?' * len(ids))})", uid, *ids)
        if len(rows) != len(ids):
            return False
        if len({r["pinned"] for r in rows}) > 1:
            raise ValueError("cannot reorder pinned and unpinned items together")
        keys = sorted(r["k"] for r in rows)
        for j in range(1, len(keys)):
            keys[j] = max(keys[j], keys[j - 1] + 1e-6)
        with self.tx():
            for iid, k in zip(ids, keys):
                self.x("UPDATE items SET position=? WHERE id=? AND user_id=?", k, iid, uid)
        return True

    def items_by_ids(self, uid, ids, full=False):
        if not ids:
            return []
        cols = _FULL if full else _LIST
        rows = self.q(f"SELECT {cols} FROM items i WHERE i.user_id=? AND i.id IN ({','.join('?' * len(ids))})", uid, *ids)
        by = {r["id"]: r for r in self._hydrate(rows, full)}
        return [by[i] for i in ids if i in by]

    def fts_ids(self, uid, match: str, f: dict, limit=100) -> list[int]:
        w, p = self._filter(uid, f)
        try:
            rows = self.q(f"SELECT i.id FROM items_fts JOIN items i ON i.id=items_fts.rowid WHERE items_fts MATCH ? AND {w} "
                          f"ORDER BY bm25(items_fts) LIMIT ?", match, *p, limit)
        except sqlite3.OperationalError:
            return []
        return [r["id"] for r in rows]

    def _bool_sql(self, node) -> tuple[str, list]:
        k = node[0]
        if k == "word":  # keyword match via FTS5; tokens are \w+ only so user text cannot add FTS syntax
            return "i.id IN (SELECT rowid FROM items_fts WHERE items_fts MATCH ?)", [" ".join(f'"{t}"*' for t in node[1])]
        if k == "phrase":  # exact, case-insensitive substring of any searched text field (shortcut: lower() is ASCII-only)
            fold = lambda c: f"replace(replace(lower(coalesce({c},'')),char(10),' '),char(13),' ')"
            cols = [fold(c) for c in ("i.title", "i.body", "i.content")]
            sql = " OR ".join(f"instr({c},?)>0" for c in cols) + (
                " OR EXISTS(SELECT 1 FROM checklist_items c WHERE c.item_id=i.id AND instr(" + fold("c.text") + ",?)>0)")
            return f"({sql})", [node[1]] * 4
        if k == "tag":
            n = node[1]
            return ("EXISTS(SELECT 1 FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE it.item_id=i.id AND t.user_id=i.user_id "
                    "AND (t.name=? OR substr(t.name,1,?)=?))"), [n, len(n) + 1, n + "/"]
        if k == "not":
            s, p = self._bool_sql(node[1])
            return f"NOT ({s})", p
        parts = [self._bool_sql(c) for c in node[1]]
        return "(" + (" AND " if k == "and" else " OR ").join(s for s, _ in parts) + ")", [x for _, p in parts for x in p]

    def bool_ids(self, uid, tree, f: dict, limit=1000) -> list[int]:
        """Ids (newest first) of the user's stashes satisfying a parsed boolean expression and the normal filters."""
        w, p = self._filter(uid, f)
        s, ep = self._bool_sql(tree)
        try:
            rows = self.q(f"SELECT i.id FROM items i WHERE {w} AND {s} ORDER BY i.created_at DESC, i.id DESC LIMIT ?", *p, *ep, limit)
        except sqlite3.OperationalError:
            return []
        return [r["id"] for r in rows]

    def _emb_drop(self, uid):
        with self._emb_lock:
            self._emb_cache.pop(uid, None)

    def _emb_all(self, uid, dim=None):
        """(ids, matrix) of the user's embedded items, cached (LRU of 16 users). Mixed dimensions (embed model
        changed) are filtered to `dim`, else to the newest item's dimension, so np.stack never fails."""
        with self._emb_lock:
            hit = self._emb_cache.get(uid)
            if hit and (dim is None or not hit[0] or hit[1].shape[1] == dim):
                self._emb_cache.move_to_end(uid)
                return hit
        with self.lock:  # writers also take this lock, so a stale matrix can't be stored after an invalidation
            rows = self.q("SELECT id, embedding FROM items WHERE user_id=? AND embedding IS NOT NULL ORDER BY id", uid)
            want = dim * 4 if dim else (len(rows[-1]["embedding"]) if rows else 0)
            rows = [r for r in rows if len(r["embedding"]) == want and want]
            ids = [r["id"] for r in rows]
            mat = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows]) if rows else np.zeros((0, 0), np.float32)
            with self._emb_lock:
                self._emb_cache[uid] = (ids, mat)
                self._emb_cache.move_to_end(uid)
                while len(self._emb_cache) > 16:
                    self._emb_cache.popitem(last=False)
        return ids, mat

    def embedding_matrix(self, uid, f: dict, dim=None):
        """(ids, matrix) restricted to items matching filter `f`; embeddings come from the cache, ids from SQLite."""
        w, p = self._filter(uid, f)
        ok = {r["id"] for r in self.q(f"SELECT i.id FROM items i WHERE i.embedding IS NOT NULL AND {w}", *p)}
        ids, mat = self._emb_all(uid, dim)
        keep = [k for k, i in enumerate(ids) if i in ok]
        return [ids[k] for k in keep], mat[keep]

    def embedding_rows(self, uid, f: dict):
        ids, mat = self.embedding_matrix(uid, f)
        return list(zip(ids, mat))

    # The next three take a bare item id: worker/internal use after the caller has established ownership.
    def set_embedding(self, iid, vec):
        v = np.asarray(vec, dtype=np.float32)
        self.x("UPDATE items SET embedding=? WHERE id=?", v.tobytes(), iid)
        r = self.q1("SELECT user_id FROM items WHERE id=?", iid)
        if not r:
            return
        uid = r["user_id"]
        with self._emb_lock:
            hit = self._emb_cache.get(uid)
            if hit is None:
                return
            ids, mat = hit
            if ids and mat.shape[1] != v.size:
                self._emb_cache.pop(uid, None)  # dimension changed: reload lazily
            elif iid in ids:
                m = mat.copy()  # copy: readers may hold the old matrix
                m[ids.index(iid)] = v
                self._emb_cache[uid] = (ids, m)
            elif not ids or iid > ids[-1]:
                self._emb_cache[uid] = (ids + [iid], np.vstack([mat.reshape(-1, v.size), v]))
            else:  # out-of-order id: keep ORDER BY id invariant by reloading
                self._emb_cache.pop(uid, None)

    def embed_text(self, iid) -> str:
        r = self.q1("SELECT title, body, content, user_id FROM items WHERE id=?", iid)
        if not r:
            return ""
        tags = " ".join(self.manual_tags(r["user_id"], iid))
        checks = " ".join(c["text"] for c in self.q("SELECT text FROM checklist_items WHERE item_id=?", iid))
        return f"{r['title']}\n{r['body']}\n{checks}\n{r['content'][:2000]}\n{tags}".strip()

    def reindex(self, iid):
        r = self.q1("SELECT title, body, content FROM items WHERE id=?", iid)
        tags = " ".join(t["name"] for t in self.q("SELECT t.name FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE it.item_id=?", iid))
        checks = " ".join(c["text"] for c in self.q("SELECT text FROM checklist_items WHERE item_id=?", iid))
        with self.lock:
            self.conn.execute("DELETE FROM items_fts WHERE rowid=?", (iid,))
            if r:
                self.conn.execute("INSERT INTO items_fts(rowid,title,body,content,tags) VALUES(?,?,?,?,?)",
                                  (iid, r["title"], r["body"] + " " + checks, r["content"], tags))

    # ---- pages (folders; an item may be on several) ----
    def list_pages(self, uid):
        return self.q("SELECT p.id,p.name,p.color,p.position,COUNT(i.id) count FROM pages p LEFT JOIN item_pages ip ON ip.page_id=p.id "
                      "LEFT JOIN items i ON i.id=ip.item_id AND i.deleted_at IS NULL AND i.archived=0 WHERE p.user_id=? "
                      "GROUP BY p.id ORDER BY p.position,p.name", uid)

    def _page_id(self, uid, name, color=None) -> int:
        r = self.q1("SELECT id FROM pages WHERE user_id=? AND name=? COLLATE NOCASE", uid, name)
        if r:
            return r["id"]
        pos = self.q1("SELECT COALESCE(MAX(position),0)+1 n FROM pages WHERE user_id=?", uid)["n"]
        return self.x("INSERT INTO pages(user_id,name,color,position) VALUES(?,?,?,?)", uid, name, color or "#888888", pos)

    @staticmethod
    def _page_name(name) -> str:
        n = re.sub(r"\s+", " ", (name or "").strip())
        if not n or len(n) > 60 or "<" in n or ">" in n:
            raise ValueError("invalid page name")
        return n

    def create_page(self, uid, name, color=None) -> dict:
        n = self._page_name(name)
        if self.q1("SELECT 1 x FROM pages WHERE user_id=? AND name=? COLLATE NOCASE", uid, n):
            raise KeyError("exists")
        return self.q1("SELECT id,name,color,position FROM pages WHERE id=?", self._page_id(uid, n, color))

    def update_page(self, uid, pid, name=None, color=None):
        if not self.q1("SELECT 1 x FROM pages WHERE id=? AND user_id=?", pid, uid):
            return None
        if name is not None:
            n = self._page_name(name)
            if self.q1("SELECT 1 x FROM pages WHERE user_id=? AND name=? COLLATE NOCASE AND id<>?", uid, n, pid):
                raise KeyError("exists")
            self.n("UPDATE pages SET name=? WHERE id=? AND user_id=?", n, pid, uid)
        if color is not None:
            self.n("UPDATE pages SET color=? WHERE id=? AND user_id=?", color, pid, uid)
        return self.q1("SELECT id,name,color,position FROM pages WHERE id=?", pid)

    def delete_page(self, uid, pid) -> bool:  # items stay; only the memberships go (FK cascade)
        return self.n("DELETE FROM pages WHERE id=? AND user_id=?", pid, uid) > 0

    def add_to_pages(self, uid, iid, names):
        if not self.owns(uid, iid):
            return
        with self.tx():
            for n in names:
                self.x("INSERT OR IGNORE INTO item_pages VALUES(?,?)", iid, self._page_id(uid, self._page_name(n)))

    def page_item(self, uid, iid, pid, on: bool) -> bool:
        if not (self.owns(uid, iid) and self.q1("SELECT 1 x FROM pages WHERE id=? AND user_id=?", pid, uid)):
            return False
        if on:
            self.x("INSERT OR IGNORE INTO item_pages VALUES(?,?)", iid, pid)
        else:
            self.n("DELETE FROM item_pages WHERE item_id=? AND page_id=?", iid, pid)
        return True

    # ---- related-item links (undirected; stored with item_a < item_b) ----
    def link_items(self, uid, ids) -> bool:
        ids = sorted(set(ids))
        if len(ids) < 2 or not self.all_owned(uid, ids):
            return False
        with self.tx():
            for k, a in enumerate(ids):
                for b in ids[k + 1:]:
                    self.x("INSERT OR IGNORE INTO item_links VALUES(?,?)", a, b)
        return True

    def unlink_items(self, uid, a, b) -> bool:
        if not self.all_owned(uid, [a, b]):
            return False
        a, b = sorted((a, b))
        return self.n("DELETE FROM item_links WHERE item_a=? AND item_b=?", a, b) > 0

    def related(self, uid, iid):
        ids = [r["o"] for r in self.q("SELECT CASE WHEN item_a=? THEN item_b ELSE item_a END o FROM item_links "
                                      "WHERE (item_a=? OR item_b=?) AND EXISTS(SELECT 1 FROM items WHERE id=? AND user_id=?)",
                                      iid, iid, iid, iid, uid)]
        return [i for i in self.items_by_ids(uid, ids) if not i["deleted_at"]]

    def all_owned(self, uid, ids) -> bool:
        ids = set(ids)
        ph = ",".join("?" * len(ids))
        return bool(ids) and self.q1(f"SELECT COUNT(*) n FROM items WHERE user_id=? AND id IN ({ph})", uid, *ids)["n"] == len(ids)

    # ---- bulk cleanup (#91): all-or-nothing, returns an undo record ----
    def bulk(self, uid, ids, action, tags=()) -> list[dict] | None:
        ids = list(dict.fromkeys(ids))
        names = [norm_tag(t) for t in tags] if action == "tag" else []
        with self.tx():
            if not self.all_owned(uid, ids):
                return None
            undo = []
            for i in ids:
                r = self.q1("SELECT archived, deleted_at FROM items WHERE id=? AND user_id=?", i, uid)
                rec = {"id": i, "archived": bool(r["archived"]), "deleted_at": r["deleted_at"], "added_tags": []}
                if action == "tag":
                    for n in names:
                        tid = self._tag_id(uid, n)
                        if self.n("INSERT OR IGNORE INTO item_tags VALUES(?,?,0)", i, tid):
                            rec["added_tags"].append(n)
                elif action in ("archive", "unarchive"):
                    self.n("UPDATE items SET archived=?, updated_at=? WHERE id=? AND user_id=?", int(action == "archive"), now_iso(), i, uid)
                elif action == "trash":
                    self.n("UPDATE items SET deleted_at=? WHERE id=? AND user_id=? AND deleted_at IS NULL", now_iso(), i, uid)
                undo.append(rec)
        if action == "tag":
            for i in ids:
                self.reindex(i)
        return undo

    def bulk_undo(self, uid, recs) -> bool:
        with self.tx():
            if not self.all_owned(uid, [r["id"] for r in recs]):
                return False
            for r in recs:
                # only when this undo brings the item back out of Trash: a date that passed meanwhile is dropped
                self.n("UPDATE items SET archived=?, deleted_at=?, updated_at=?, "
                       "expires_at=CASE WHEN deleted_at IS NOT NULL AND ? IS NULL AND expires_at<=? THEN NULL ELSE expires_at END "
                       "WHERE id=? AND user_id=?", int(r["archived"]), r["deleted_at"], now_iso(), r["deleted_at"], now_iso(), r["id"], uid)
                for n in r["added_tags"]:
                    self.n("DELETE FROM item_tags WHERE item_id=? AND auto=0 AND tag_id IN (SELECT id FROM tags WHERE user_id=? AND name=?)",
                           r["id"], uid, norm_tag(n))
        for r in recs:
            self.reindex(r["id"])
        return True

    def soft_delete(self, uid, iid) -> bool:
        return self.n("UPDATE items SET deleted_at=? WHERE id=? AND user_id=? AND deleted_at IS NULL", now_iso(), iid, uid) > 0

    def restore(self, uid, iid) -> bool:
        # a date that passed while in Trash is dropped, so the item is not re-trashed on the next tick
        return self.n("UPDATE items SET deleted_at=NULL, expires_at=CASE WHEN expires_at<=? THEN NULL ELSE expires_at END "
                      "WHERE id=? AND user_id=? AND deleted_at IS NOT NULL", now_iso(), iid, uid) > 0

    def expire_due(self) -> int:
        """Move every user's overdue items to Trash (scheduler only); idempotent. Clears expires_at so a restore keeps the item."""
        return self.n("UPDATE items SET deleted_at=?, expires_at=NULL WHERE expires_at IS NOT NULL AND expires_at<=? AND deleted_at IS NULL",
                      now_iso(), now_iso())

    def hard_delete(self, uid, ids) -> list[str]:
        """Delete the user's items; returns stored filenames of their assets for the caller to unlink."""
        files = []
        for iid in ids:
            if not self.owns(uid, iid):
                continue
            with self.lock:  # list + delete atomically so a preview saved mid-delete is never orphaned
                files += [a["stored_name"] for a in self.q("SELECT stored_name FROM assets WHERE item_id=?", iid)]
                files += PREVIEW_PREFIX_LIST(self.q("SELECT p.preview_filename f FROM asset_processing p JOIN assets a ON a.id=p.asset_id "
                                                    "WHERE a.item_id=?", iid))
                self.conn.execute("DELETE FROM items_fts WHERE rowid=?", (iid,))
                self.conn.execute("DELETE FROM items WHERE id=? AND user_id=?", (iid, uid))
        self._emb_drop(uid)
        return files

    def expired_trash(self) -> list[tuple[int, int]]:
        """(user_id, item_id) of every user's trash past retention: scheduler only."""
        cutoff = (datetime.now(UTC) - timedelta(days=TRASH_DAYS)).isoformat(timespec="seconds")
        return [(r["user_id"], r["id"]) for r in self.q("SELECT id, user_id FROM items WHERE deleted_at IS NOT NULL AND deleted_at<?", cutoff)]

    def pending_item_ids(self):
        return [r["id"] for r in self.q("SELECT id FROM items WHERE processing_status IN ('pending','processing') AND deleted_at IS NULL")]

    # ---- checklist (every method checks the item belongs to uid) ----
    def checklist(self, uid, iid):
        return self.q("SELECT c.id,c.text,c.done,c.position,c.parent_id FROM checklist_items c JOIN items i ON i.id=c.item_id "
                      "WHERE c.item_id=? AND i.user_id=? ORDER BY c.position,c.id", iid, uid)

    def add_check(self, uid, iid, text, parent_id=None) -> int | None:
        """None: not your item. ValueError: parent is not a top-level row of this list (one level of sub-items)."""
        if not self.owns(uid, iid):
            return None
        if parent_id is not None and not self.q1("SELECT 1 x FROM checklist_items WHERE id=? AND item_id=? AND parent_id IS NULL", parent_id, iid):
            raise ValueError("parent must be a top-level row of this list")
        pos = self.q1("SELECT COALESCE(MAX(position),-1)+1 p FROM checklist_items WHERE item_id=?", iid)["p"]
        cid = self.x("INSERT INTO checklist_items(item_id,text,position,parent_id) VALUES(?,?,?,?)", iid, text, pos, parent_id)
        self.touch(iid)
        return cid

    def update_check(self, uid, iid, cid, text=None, done=None, toggle=False) -> bool:
        r = self.q1("SELECT c.* FROM checklist_items c JOIN items i ON i.id=c.item_id WHERE c.id=? AND c.item_id=? AND i.user_id=?",
                    cid, iid, uid)
        if not r:
            return False
        done = (not r["done"]) if toggle else (r["done"] if done is None else done)
        self.x("UPDATE checklist_items SET text=?, done=? WHERE id=?", r["text"] if text is None else text, int(bool(done)), cid)
        self.touch(iid)
        return True

    def delete_check(self, uid, iid, cid) -> bool:
        ok = self.n("DELETE FROM checklist_items WHERE id=? AND item_id=? AND item_id IN (SELECT id FROM items WHERE user_id=?)",
                    cid, iid, uid) > 0
        if ok:
            self.touch(iid)
        return ok

    def replace_checklist(self, uid, iid, texts: list[str]):
        if not self.owns(uid, iid):
            return
        with self.tx():
            self.x("DELETE FROM checklist_items WHERE item_id=?", iid)
            for pos, t in enumerate(texts):
                self.x("INSERT INTO checklist_items(item_id,text,position) VALUES(?,?,?)", iid, t, pos)
        self.touch(iid)

    def touch(self, iid):
        self.x("UPDATE items SET updated_at=? WHERE id=?", now_iso(), iid)
        self.reindex(iid)

    # ---- reminders ----
    def create_reminder(self, uid, title, due_at, item_id=None, recurrence=None, channels=None) -> int:
        if item_id is not None and not self.owns(uid, item_id):
            raise ValueError("item not found")
        return self.x("INSERT INTO reminders(user_id,item_id,title,due_at,created_at,recurrence,channels) VALUES(?,?,?,?,?,?,?)",
                      uid, item_id, title, due_at, now_iso(), recurrence, channels)

    def claim_reminder(self, uid, rid, old_due, **fields) -> bool:
        """Atomically take a due reminder (compare-and-set on due_at+status) so it is delivered at most once."""
        return self.n(f"UPDATE reminders SET {', '.join(k + '=?' for k in fields)} WHERE id=? AND user_id=? AND due_at=? AND status='pending'",
                      *fields.values(), rid, uid, old_due) > 0

    def get_reminder(self, uid, rid):
        return self.q1("SELECT * FROM reminders WHERE id=? AND user_id=?", rid, uid)

    def list_reminders(self, uid, upcoming: bool):
        if upcoming:
            return self.q("SELECT * FROM reminders WHERE user_id=? AND status='pending' ORDER BY due_at", uid)
        return self.q("SELECT * FROM reminders WHERE user_id=? AND status!='pending' ORDER BY due_at DESC", uid)

    def update_reminder(self, uid, rid, **fields) -> bool:
        fields = {k: v for k, v in fields.items() if k in ("title", "due_at", "status", "delivered_at", "recurrence", "channels")}
        if not fields:
            return self.get_reminder(uid, rid) is not None
        return self.n(f"UPDATE reminders SET {', '.join(k + '=?' for k in fields)} WHERE id=? AND user_id=?", *fields.values(), rid, uid) > 0

    def delete_reminder(self, uid, rid) -> bool:
        return self.n("DELETE FROM reminders WHERE id=? AND user_id=?", rid, uid) > 0

    def due_reminders(self, now):
        """Every enabled user's due reminders (scheduler only); each row carries its owner in user_id."""
        return self.q("SELECT r.* FROM reminders r JOIN users u ON u.id=r.user_id WHERE u.disabled=0 AND r.status='pending' "
                      "AND r.due_at<=? "
                      "AND NOT EXISTS (SELECT 1 FROM items i WHERE i.id=r.item_id AND i.deleted_at IS NOT NULL) ORDER BY r.due_at", now)

    # ---- push subscriptions (#46); every method is scoped by uid ----
    def add_push_sub(self, uid, endpoint, p256dh, auth, ua="") -> int:
        return self.x("INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,user_agent,created_at) VALUES(?,?,?,?,?,?)",
                      uid, endpoint, p256dh, auth, ua[:200], now_iso())

    def list_push_subs(self, uid):
        return self.q("SELECT * FROM push_subscriptions WHERE user_id=? ORDER BY id", uid)

    def delete_push_sub(self, uid, sid) -> bool:
        return self.n("DELETE FROM push_subscriptions WHERE id=? AND user_id=?", sid, uid) > 0

    def push_owner(self, endpoint):
        r = self.q1("SELECT user_id FROM push_subscriptions WHERE endpoint=?", endpoint)
        return r["user_id"] if r else None

    # ---- AI audit ----
    def audit_ai(self, uid, provider, action, item_ids, ok):
        self.x("INSERT INTO ai_audit_logs(user_id,ts,provider,action,item_ids,ok) VALUES(?,?,?,?,?,?)",
               uid, now_iso(), provider, action, json.dumps(item_ids), int(ok))


class _Tx:
    """Re-entrant: an inner `with tx()` joins the outer transaction; any exception rolls everything back."""

    def __init__(self, repo):
        self.r = repo

    def __enter__(self):
        self.r.lock.acquire()
        d = getattr(self.r, "_depth", 0)
        if d == 0:
            self.r.conn.execute("BEGIN")
        self.r._depth = d + 1

    def __exit__(self, et, *_):
        self.r._depth -= 1
        try:
            if et:
                self.r._failed = True
            if self.r._depth == 0:
                bad, self.r._failed = getattr(self.r, "_failed", False), False
                self.r.conn.execute("ROLLBACK" if bad else "COMMIT")
        finally:
            self.r.lock.release()
