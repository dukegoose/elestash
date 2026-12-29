"""SQLite storage + repository layer. Routes/services only talk to `Repo`; Phase 2 can provide a
Postgres+pgvector class with the same methods."""
import json
import re
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import numpy as np

SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_tokens(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL, scopes TEXT NOT NULL, created_at TEXT NOT NULL,
  last_used_at TEXT, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES items(id) ON DELETE SET NULL,
  title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', content TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'note', url TEXT, source TEXT NOT NULL DEFAULT 'web',
  pinned INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
  local_only INTEGER NOT NULL DEFAULT 0, processing_status TEXT NOT NULL DEFAULT 'ready',
  meta TEXT NOT NULL DEFAULT '{}', embedding BLOB,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT);
CREATE INDEX IF NOT EXISTS idx_items_created ON items(created_at);
CREATE TABLE IF NOT EXISTS checklist_items(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tags(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, color TEXT NOT NULL DEFAULT '#888888');
CREATE TABLE IF NOT EXISTS item_tags(item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE, auto INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(item_id, tag_id));
CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  stored_name TEXT NOT NULL, original_name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY, item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
  title TEXT NOT NULL DEFAULT '', due_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  delivered_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ai_audit_logs(id INTEGER PRIMARY KEY, ts TEXT NOT NULL, provider TEXT NOT NULL,
  action TEXT NOT NULL, item_ids TEXT NOT NULL, ok INTEGER NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(title, body, content, tags, tokenize='porter unicode61');
"""
MIGRATIONS: list[str] = []  # index i upgrades schema version i+1 -> i+2; append SQL here for future changes

TRASH_DAYS = 30
HASHTAG_RE = re.compile(r"(?<![\w&/#])#([A-Za-z][\w-]{0,39})")
ITEM_COLS = {"title", "body", "content", "kind", "url", "source", "pinned", "done", "archived", "local_only",
             "processing_status", "meta", "parent_id"}


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def norm_tag(name: str) -> str:
    n = name.strip().lstrip("#").lower()
    if not re.fullmatch(r"[a-z][\w-]{0,39}", n):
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


class Repo:
    def __init__(self, path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self._migrate()

    # ---- plumbing ----
    def _migrate(self):
        with self.lock:
            self.conn.executescript(SCHEMA)
            v = self.conn.execute("PRAGMA user_version").fetchone()[0] or 1
            for sql in MIGRATIONS[v - 1:]:
                self.conn.executescript(sql)
                v += 1
            self.conn.execute(f"PRAGMA user_version={max(v, SCHEMA_VERSION)}")

    def q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, a).fetchall()]

    def q1(self, sql, *a):
        r = self.q(sql, *a)
        return r[0] if r else None

    def x(self, sql, *a) -> int:
        with self.lock:
            return self.conn.execute(sql, a).lastrowid

    def tx(self):
        return _Tx(self)

    def close(self):
        self.conn.close()

    # ---- users / sessions / tokens ----
    def user_count(self) -> int:
        return self.q1("SELECT COUNT(*) n FROM users")["n"]

    def create_user(self, username, pw_hash) -> int:
        return self.x("INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)", username, pw_hash, now_iso())

    def get_user_by_name(self, username):
        return self.q1("SELECT * FROM users WHERE username=?", username)

    def get_user(self, uid):
        return self.q1("SELECT id,username,created_at FROM users WHERE id=?", uid)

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
        r = self.q1("SELECT * FROM api_tokens WHERE token_hash=? AND revoked_at IS NULL", token_hash)
        if r:
            self.x("UPDATE api_tokens SET last_used_at=? WHERE id=?", now_iso(), r["id"])
        return r

    def list_api_tokens(self, uid):
        return self.q("SELECT id,name,scopes,created_at,last_used_at,revoked_at FROM api_tokens WHERE user_id=? ORDER BY id", uid)

    def revoke_api_token(self, uid, tid) -> bool:
        with self.lock:
            c = self.conn.execute("UPDATE api_tokens SET revoked_at=? WHERE id=? AND user_id=? AND revoked_at IS NULL",
                                  (now_iso(), tid, uid))
            return c.rowcount > 0

    # ---- kv ----
    def kv_get(self, key, default=None):
        r = self.q1("SELECT value FROM kv WHERE key=?", key)
        return json.loads(r["value"]) if r else default

    def kv_set(self, key, value):
        self.x("INSERT INTO kv VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, json.dumps(value))

    # ---- tags ----
    def _tag_id(self, name, color=None) -> int:
        r = self.q1("SELECT id FROM tags WHERE name=?", name)
        if r:
            return r["id"]
        return self.x("INSERT INTO tags(name,color) VALUES(?,?)", name, color or "#888888")

    def set_item_tags(self, item_id, names, auto: bool):
        """Replace the auto (or manual) tag set of an item."""
        with self.tx():
            self.x("DELETE FROM item_tags WHERE item_id=? AND auto=?", item_id, int(auto))
            for n in dict.fromkeys(names):
                self.x("INSERT OR IGNORE INTO item_tags VALUES(?,?,?)", item_id, self._tag_id(norm_tag(n)), int(auto))
        self.reindex(item_id)

    def add_manual_tags(self, item_id, names):
        for n in names:
            self.x("INSERT OR IGNORE INTO item_tags VALUES(?,?,0)", item_id, self._tag_id(norm_tag(n)))
        self.reindex(item_id)

    def manual_tags(self, item_id) -> list[str]:
        return [r["name"] for r in self.q("SELECT t.name FROM item_tags it JOIN tags t ON t.id=it.tag_id "
                                          "WHERE it.item_id=? AND it.auto=0 ORDER BY t.name", item_id)]

    def list_tags(self):
        return self.q("SELECT t.id,t.name,t.color,COUNT(i.id) count FROM tags t LEFT JOIN item_tags it ON it.tag_id=t.id "
                      "LEFT JOIN items i ON i.id=it.item_id AND i.deleted_at IS NULL GROUP BY t.id ORDER BY t.name")

    def create_tag(self, name, color) -> dict:
        n = norm_tag(name)
        if self.q1("SELECT 1 FROM tags WHERE name=?", n):
            raise KeyError("exists")
        return self.q1("SELECT * FROM tags WHERE id=?", self._tag_id(n, color))

    def update_tag(self, tid, name=None, color=None):
        t = self.q1("SELECT * FROM tags WHERE id=?", tid)
        if not t:
            return None
        if name is not None:
            n = norm_tag(name)
            if n != t["name"] and self.q1("SELECT 1 FROM tags WHERE name=?", n):
                raise KeyError("exists")
            self.x("UPDATE tags SET name=? WHERE id=?", n, tid)
        if color is not None:
            self.x("UPDATE tags SET color=? WHERE id=?", color, tid)
        for r in self.q("SELECT item_id FROM item_tags WHERE tag_id=?", tid):
            self.reindex(r["item_id"])
        return self.q1("SELECT * FROM tags WHERE id=?", tid)

    def delete_tag(self, tid) -> bool:
        ids = [r["item_id"] for r in self.q("SELECT item_id FROM item_tags WHERE tag_id=?", tid)]
        with self.lock:
            ok = self.conn.execute("DELETE FROM tags WHERE id=?", (tid,)).rowcount > 0
        for i in ids:
            self.reindex(i)
        return ok

    # ---- items ----
    def create_item(self, uid_unused=None, *, title="", body="", kind="note", url=None, source="web", local_only=False,
                    status="ready", parent_id=None, checklist: list[str] | None = None) -> int:
        ts = now_iso()
        with self.tx():
            iid = self.x("INSERT INTO items(parent_id,title,body,kind,url,source,local_only,processing_status,created_at,updated_at)"
                         " VALUES(?,?,?,?,?,?,?,?,?,?)", parent_id, title, body, kind, url, source, int(local_only), status, ts, ts)
            for pos, t in enumerate(checklist or []):
                self.x("INSERT INTO checklist_items(item_id,text,position) VALUES(?,?,?)", iid, t, pos)
        return iid

    def update_item(self, iid, **fields):
        fields = {k: v for k, v in fields.items() if k in ITEM_COLS}
        if "meta" in fields and not isinstance(fields["meta"], str):
            fields["meta"] = json.dumps(fields["meta"])
        for k in ("pinned", "done", "archived", "local_only"):
            if k in fields:
                fields[k] = int(bool(fields[k]))
        if fields:
            cols = ", ".join(f"{k}=?" for k in fields)
            self.x(f"UPDATE items SET {cols}, updated_at=? WHERE id=?", *fields.values(), now_iso(), iid)
        self.reindex(iid)

    def add_asset(self, item_id, asset_id, stored_name, original_name, mime, size, kind):
        self.x("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", asset_id, item_id, stored_name, original_name, mime, size, kind)

    def get_asset(self, asset_id):
        return self.q1("SELECT a.*, i.deleted_at FROM assets a JOIN items i ON i.id=a.item_id WHERE a.id=?", asset_id)

    def get_item(self, iid, full=True):
        r = self.q1("SELECT * FROM items WHERE id=?", iid)
        return self._hydrate([r], full)[0] if r else None

    def _hydrate(self, rows, full=True):
        if not rows:
            return []
        ids = [r["id"] for r in rows]
        ph = ",".join("?" * len(ids))
        tags, assets, checks = {}, {}, {}
        for t in self.q(f"SELECT it.item_id, t.name, t.color, it.auto FROM item_tags it JOIN tags t ON t.id=it.tag_id "
                        f"WHERE it.item_id IN ({ph}) ORDER BY t.name", *ids):
            tags.setdefault(t["item_id"], []).append({"name": t["name"], "color": t["color"], "auto": bool(t["auto"])})
        for a in self.q(f"SELECT id,item_id,original_name,mime,size,kind FROM assets WHERE item_id IN ({ph})", *ids):
            assets.setdefault(a["item_id"], []).append({"id": a["id"], "filename": a["original_name"], "mime": a["mime"],
                                                        "size": a["size"], "kind": a["kind"], "url": f"/api/v1/media/{a['id']}"})
        for c in self.q(f"SELECT id,item_id,text,done,position FROM checklist_items WHERE item_id IN ({ph}) ORDER BY position,id", *ids):
            checks.setdefault(c["item_id"], []).append({"id": c["id"], "text": c["text"], "done": bool(c["done"]), "position": c["position"]})
        out = []
        for r in rows:
            r = dict(r)
            r.pop("embedding", None)
            for k in ("pinned", "done", "archived", "local_only"):
                r[k] = bool(r[k])
            r["meta"] = json.loads(r["meta"] or "{}")
            if not full:
                r["content"] = r["content"][:300]
            r.update(tags=tags.get(r["id"], []), assets=assets.get(r["id"], []), checklist=checks.get(r["id"], []))
            out.append(r)
        return out

    @staticmethod
    def _filter(f: dict):
        w, p = [], []
        if f.get("trash"):
            w.append("i.deleted_at IS NOT NULL")
        else:
            w.append("i.deleted_at IS NULL")
            w.append("i.archived=?")
            p.append(int(bool(f.get("archived"))))
        for k in ("pinned", "done", "local_only"):
            if f.get(k) is not None:
                w.append(f"i.{k}=?")
                p.append(int(f[k]))
        for k in ("kind", "source"):
            if f.get(k):
                w.append(f"i.{k}=?")
                p.append(f[k])
        if f.get("exclude_local_only"):
            w.append("i.local_only=0")
        if f.get("tag"):
            w.append("EXISTS(SELECT 1 FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE it.item_id=i.id AND t.name=?)")
            p.append(f["tag"])
        if f.get("no_tag"):  # no user-applied tags (automatic #web/#note etc. don't count)
            w.append("NOT EXISTS(SELECT 1 FROM item_tags it WHERE it.item_id=i.id AND it.auto=0)")
        if f.get("start"):
            w.append("i.created_at>=?")
            p.append(f["start"])
        if f.get("end"):
            w.append("i.created_at<?")
            p.append(f["end"])
        return " AND ".join(w), p

    def list_items(self, f: dict, limit=50, offset=0):
        w, p = self._filter(f)
        order = "i.deleted_at DESC" if f.get("trash") else "i.pinned DESC, i.created_at DESC, i.id DESC"
        rows = self.q(f"SELECT i.* FROM items i WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?", *p, limit, offset)
        return self._hydrate(rows, full=False)

    def items_by_ids(self, ids, full=False):
        if not ids:
            return []
        rows = self.q(f"SELECT * FROM items WHERE id IN ({','.join('?' * len(ids))})", *ids)
        by = {r["id"]: r for r in self._hydrate(rows, full)}
        return [by[i] for i in ids if i in by]

    def fts_ids(self, match: str, f: dict, limit=100) -> list[int]:
        w, p = self._filter(f)
        try:
            rows = self.q(f"SELECT i.id FROM items_fts JOIN items i ON i.id=items_fts.rowid WHERE items_fts MATCH ? AND {w} "
                          f"ORDER BY bm25(items_fts) LIMIT ?", match, *p, limit)
        except sqlite3.OperationalError:
            return []
        return [r["id"] for r in rows]

    def embedding_rows(self, f: dict):
        w, p = self._filter(f)
        rows = self.q(f"SELECT i.id, i.embedding FROM items i WHERE i.embedding IS NOT NULL AND {w}", *p)
        return [(r["id"], np.frombuffer(r["embedding"], dtype=np.float32)) for r in rows]

    def set_embedding(self, iid, vec):
        self.x("UPDATE items SET embedding=? WHERE id=?", np.asarray(vec, dtype=np.float32).tobytes(), iid)

    def embed_text(self, iid) -> str:
        r = self.q1("SELECT title, body, content FROM items WHERE id=?", iid)
        if not r:
            return ""
        tags = " ".join(self.manual_tags(iid))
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

    def soft_delete(self, iid) -> bool:
        with self.lock:
            return self.conn.execute("UPDATE items SET deleted_at=? WHERE id=? AND deleted_at IS NULL", (now_iso(), iid)).rowcount > 0

    def restore(self, iid) -> bool:
        with self.lock:
            return self.conn.execute("UPDATE items SET deleted_at=NULL WHERE id=? AND deleted_at IS NOT NULL", (iid,)).rowcount > 0

    def hard_delete(self, ids) -> list[str]:
        """Delete items; returns stored filenames of their assets for the caller to unlink."""
        files = []
        for iid in ids:
            files += [a["stored_name"] for a in self.q("SELECT stored_name FROM assets WHERE item_id=?", iid)]
            with self.lock:
                self.conn.execute("DELETE FROM items_fts WHERE rowid=?", (iid,))
                self.conn.execute("DELETE FROM items WHERE id=?", (iid,))
        return files

    def expired_trash_ids(self) -> list[int]:
        cutoff = (datetime.now(UTC) - timedelta(days=TRASH_DAYS)).isoformat(timespec="seconds")
        return [r["id"] for r in self.q("SELECT id FROM items WHERE deleted_at IS NOT NULL AND deleted_at<?", cutoff)]

    def pending_item_ids(self):
        return [r["id"] for r in self.q("SELECT id FROM items WHERE processing_status IN ('pending','processing') AND deleted_at IS NULL")]

    def counts(self):
        r = self.q1("SELECT COUNT(*) FILTER (WHERE deleted_at IS NULL) items, COUNT(*) FILTER (WHERE deleted_at IS NOT NULL) trashed,"
                    " COUNT(*) FILTER (WHERE embedding IS NOT NULL AND deleted_at IS NULL) embedded,"
                    " COUNT(*) FILTER (WHERE processing_status IN ('pending','processing')) processing FROM items")
        r["reminders_pending"] = self.q1("SELECT COUNT(*) n FROM reminders WHERE status='pending'")["n"]
        return r

    # ---- checklist ----
    def checklist(self, iid):
        return self.q("SELECT id,text,done,position FROM checklist_items WHERE item_id=? ORDER BY position,id", iid)

    def add_check(self, iid, text) -> int:
        pos = self.q1("SELECT COALESCE(MAX(position),-1)+1 p FROM checklist_items WHERE item_id=?", iid)["p"]
        cid = self.x("INSERT INTO checklist_items(item_id,text,position) VALUES(?,?,?)", iid, text, pos)
        self.touch(iid)
        return cid

    def update_check(self, iid, cid, text=None, done=None, toggle=False) -> bool:
        r = self.q1("SELECT * FROM checklist_items WHERE id=? AND item_id=?", cid, iid)
        if not r:
            return False
        done = (not r["done"]) if toggle else (r["done"] if done is None else done)
        self.x("UPDATE checklist_items SET text=?, done=? WHERE id=?", r["text"] if text is None else text, int(bool(done)), cid)
        self.touch(iid)
        return True

    def delete_check(self, iid, cid) -> bool:
        with self.lock:
            ok = self.conn.execute("DELETE FROM checklist_items WHERE id=? AND item_id=?", (cid, iid)).rowcount > 0
        self.touch(iid)
        return ok

    def replace_checklist(self, iid, texts: list[str]):
        with self.tx():
            self.x("DELETE FROM checklist_items WHERE item_id=?", iid)
            for pos, t in enumerate(texts):
                self.x("INSERT INTO checklist_items(item_id,text,position) VALUES(?,?,?)", iid, t, pos)
        self.touch(iid)

    def touch(self, iid):
        self.x("UPDATE items SET updated_at=? WHERE id=?", now_iso(), iid)
        self.reindex(iid)

    # ---- reminders ----
    def create_reminder(self, title, due_at, item_id=None) -> int:
        return self.x("INSERT INTO reminders(item_id,title,due_at,created_at) VALUES(?,?,?,?)", item_id, title, due_at, now_iso())

    def get_reminder(self, rid):
        return self.q1("SELECT * FROM reminders WHERE id=?", rid)

    def list_reminders(self, upcoming: bool):
        if upcoming:
            return self.q("SELECT * FROM reminders WHERE status='pending' ORDER BY due_at")
        return self.q("SELECT * FROM reminders WHERE status!='pending' ORDER BY due_at DESC")

    def update_reminder(self, rid, **fields):
        fields = {k: v for k, v in fields.items() if k in ("title", "due_at", "status", "delivered_at", "item_id")}
        if fields:
            self.x(f"UPDATE reminders SET {', '.join(k + '=?' for k in fields)} WHERE id=?", *fields.values(), rid)

    def delete_reminder(self, rid) -> bool:
        with self.lock:
            return self.conn.execute("DELETE FROM reminders WHERE id=?", (rid,)).rowcount > 0

    def due_reminders(self, now):
        return self.q("SELECT * FROM reminders WHERE status='pending' AND due_at<=? ORDER BY due_at", now)

    # ---- AI audit ----
    def audit_ai(self, provider, action, item_ids, ok):
        self.x("INSERT INTO ai_audit_logs(ts,provider,action,item_ids,ok) VALUES(?,?,?,?,?)",
               now_iso(), provider, action, json.dumps(item_ids), int(ok))


class _Tx:
    def __init__(self, repo):
        self.r = repo

    def __enter__(self):
        self.r.lock.acquire()
        self.r.conn.execute("BEGIN")

    def __exit__(self, et, *_):
        try:
            self.r.conn.execute("ROLLBACK" if et else "COMMIT")
        finally:
            self.r.lock.release()
