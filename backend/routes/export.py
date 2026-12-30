"""Full library export: POST prepares a ZIP in <data_dir>/exports, GET streams it once and deletes it. Browser session only."""
import json
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import security, totp
from ..deps import Principal, client_ip, get_state, session_user
from ..service import AppState

router = APIRouter(prefix="/api/v1/export", tags=["export"])

TTL = 600  # seconds a prepared ZIP stays downloadable
MAX_ACTIVE = 2  # exports being built at once, server-wide
DISK_BUFFER = 64 * 1024 * 1024
STORED_EXT = {"jpg", "jpeg", "png", "webp", "gif", "heic", "avif", "mp4", "m4v", "mov", "webm", "mkv", "mp3", "m4a", "aac", "ogg", "opus", "flac",
              "zip", "gz", "tgz", "bz2", "xz", "7z", "rar", "pdf", "docx", "xlsx", "pptx", "epub"}
ITEM_FIELDS = ("id", "title", "body", "content", "kind", "url", "source", "pinned", "done", "archived", "local_only", "processing_status",
               "parent_id", "position", "color", "color_target", "meta", "created_at", "updated_at", "deleted_at", "expires_at")
README = """Elestash library export
=======================

library.json   Everything in one file: items (with extracted text and transcripts), checklists, tags, pages,
               item links, reminders, preferences. "format_version" is 1. "missing_files" lists uploaded files
               that were not found on the server when this archive was made.
notes/         One readable Markdown file per item: <item id>-<title>.md, with a metadata header and links to its files.
media/         The original uploaded files: <asset id>-<file name>.

No passwords, sign-in sessions, API tokens, connector secrets or other people's data are included.
Dates are UTC (ISO 8601). Treat this archive as private: it contains your whole library.
"""


class ExportIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    include_trash: bool = False
    totp_code: str = Field(default="", max_length=64)  # authenticator or recovery code; required when two-factor is on


def verify_credentials(state: AppState, request: Request, p: Principal, password: str, totp_code: str | None = "", *, scope="export", second_factor=True):
    """Re-entered credentials for sensitive actions: password, plus a two-factor code when the account has two-factor on."""
    keys = [f"{scope}:{p.user_id}", f"{scope}ip:{client_ip(request, state.settings)}"]
    if any(state.limiter.blocked(k) for k in keys):
        raise HTTPException(429, "too many failed attempts; try again later")
    if not security.verify_password(state.repo.get_user_pw(p.user_id)["password_hash"], password):
        for k in keys:
            state.limiter.fail(k)
        raise HTTPException(403, "current password is incorrect")
    if second_factor and state.repo.get_user(p.user_id)["totp_enabled"]:
        if not totp_code:
            raise HTTPException(403, "enter your authenticator or recovery code")
        if not totp.verify_second_factor(state.repo, state.settings.secret_key, state.fernet, p.user_id, totp_code):
            for k in keys:
                state.limiter.fail(k)
            raise HTTPException(403, "the code is incorrect or was already used")
    for k in keys:
        state.limiter.reset(k)


def exports_dir(settings) -> Path:
    return settings.data_dir / "exports"


def clean_exports_dir(settings):
    """Startup: anything left here is from a crash or an abandoned download."""
    d = exports_dir(settings)
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(d, 0o700)


def safe_name(name: str, default="file", limit=80) -> str:
    n = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename((name or "").replace("\\", "/"))).strip("._")
    stem, dot, ext = n.rpartition(".")
    if dot and len(ext) <= 10 and stem:
        n = stem[: limit - len(ext) - 1] + "." + ext
    return n[:limit] or default


def _drop(state: AppState, eid: str):
    with state.export_lock:
        e = state.exports.pop(eid, None)
    if e:
        Path(e["path"]).unlink(missing_ok=True)


def _snapshot(state: AppState, uid: int, include_trash: bool) -> dict:
    """One short transaction: every read below sees the same data, then the DB lock is released."""
    r = state.repo
    with r.tx():
        user = r.get_user(uid)
        items = r.q(f"SELECT {','.join(ITEM_FIELDS)} FROM items WHERE user_id=?" + ("" if include_trash else " AND deleted_at IS NULL") + " ORDER BY id", uid)
        ids = {i["id"] for i in items}
        tags = r.q("SELECT id,name,color,parent_id,hidden,trigger_keywords FROM tags WHERE user_id=? ORDER BY id", uid)
        item_tags = r.q("SELECT it.item_id, t.name, it.auto FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE t.user_id=?", uid)
        pages = r.q("SELECT id,name,color,position FROM pages WHERE user_id=? ORDER BY position,id", uid)
        item_pages = r.q("SELECT ip.item_id, ip.page_id FROM item_pages ip JOIN pages p ON p.id=ip.page_id WHERE p.user_id=?", uid)
        checks = r.q("SELECT c.id,c.item_id,c.parent_id,c.text,c.done,c.position FROM checklist_items c JOIN items i ON i.id=c.item_id "
                     "WHERE i.user_id=? ORDER BY c.item_id,c.position,c.id", uid)
        links = r.q("SELECT l.item_a, l.item_b FROM item_links l JOIN items i ON i.id=l.item_a WHERE i.user_id=?", uid)
        rems = r.q("SELECT id,item_id,title,due_at,status,delivered_at,created_at,recurrence,channels FROM reminders WHERE user_id=? ORDER BY id", uid)
        assets = r.q("SELECT a.id,a.item_id,a.stored_name,a.original_name,a.mime,a.size,a.kind FROM assets a JOIN items i ON i.id=a.item_id "
                     "WHERE i.user_id=? ORDER BY a.item_id,a.id", uid)
        prefs = r.prefs(uid)
    return {"username": user["username"], "items": items, "ids": ids, "tags": tags, "item_tags": item_tags, "pages": pages, "item_pages": item_pages,
            "checks": [c for c in checks if c["item_id"] in ids], "links": [(a, b) for a, b in ((l["item_a"], l["item_b"]) for l in links) if a in ids and b in ids],
            "reminders": [x for x in rems if x["item_id"] is None or x["item_id"] in ids], "assets": [a for a in assets if a["item_id"] in ids], "prefs": prefs}


def _note(it: dict, tags, pages, checks, files, missing) -> str:
    head = {"id": it["id"], "title": it["title"], "kind": it["kind"], "url": it["url"], "source": it["source"], "created_at": it["created_at"],
            "updated_at": it["updated_at"], "expires_at": it["expires_at"], "archived": bool(it["archived"]), "local_only": bool(it["local_only"]),
            "trashed_at": it["deleted_at"], "tags": tags, "pages": pages}
    out = ["---", *(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in head.items() if v not in (None, [], False)), "---", "",
           f"# {(it['title'] or '').replace(chr(10), ' ') or 'Untitled'}", ""]
    if it["body"]:
        out += [it["body"], ""]
    if checks:
        out += ["## Checklist", "", *(("  " if c["parent_id"] else "") + f"- [{'x' if c['done'] else ' '}] {c['text']}" for c in checks), ""]
    if it["content"]:
        out += ["## Extracted text", "", it["content"], ""]
    if files or missing:
        out += ["## Files", "", *(f"- [{n}](../media/{n})" for n in files), *(f"- {n} (file missing on the server)" for n in missing), ""]
    return "\n".join(out)


def _build(state: AppState, snap: dict, include_trash: bool, dest: Path) -> list[dict]:
    up = state.settings.upload_dir.resolve()
    missing, files = [], {}
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with zipfile.ZipFile(dest, "w", allowZip64=True) as zf:
        deflate = lambda name, text: zf.writestr(zipfile.ZipInfo(name, time.localtime(time.time())[:6]), text, compress_type=zipfile.ZIP_DEFLATED)  # noqa: E731
        for a in snap["assets"]:
            arc = f"{safe_name(a['id'], 'asset')}-{safe_name(a['original_name'])}"
            src = (up / a["stored_name"]).resolve()
            ext = arc.rpartition(".")[2].lower()
            try:
                if up not in src.parents:
                    raise FileNotFoundError(a["stored_name"])
                zf.write(src, f"media/{arc}", compress_type=zipfile.ZIP_STORED if ext in STORED_EXT else zipfile.ZIP_DEFLATED)
                files.setdefault(a["item_id"], []).append(arc)
            except OSError:
                missing.append({"item_id": a["item_id"], "asset_id": a["id"], "filename": a["original_name"]})
        miss_by = {}
        for m in missing:
            miss_by.setdefault(m["item_id"], []).append(m["filename"])
        tagn, pagen, checks = {}, {}, {}
        for t in snap["item_tags"]:
            tagn.setdefault(t["item_id"], []).append(t["name"])
        pn = {p["id"]: p["name"] for p in snap["pages"]}
        for ip in snap["item_pages"]:
            pagen.setdefault(ip["item_id"], []).append(pn.get(ip["page_id"], ""))
        for c in snap["checks"]:
            checks.setdefault(c["item_id"], []).append(c)
        for it in snap["items"]:
            i = it["id"]
            deflate(f"notes/{i}-{safe_name(it['title'], 'untitled', 50)}.md",
                    _note(it, tagn.get(i, []), pagen.get(i, []), checks.get(i, []), files.get(i, []), miss_by.get(i, [])))
        lib = {
            "format_version": 1, "exported_at": now, "username": snap["username"], "include_trash": include_trash, "missing_files": missing,
            "items": [{**{k: it[k] for k in ITEM_FIELDS if k not in ("meta", "pinned", "done", "archived", "local_only")},
                       **{k: bool(it[k]) for k in ("pinned", "done", "archived", "local_only")}, "meta": json.loads(it["meta"] or "{}"),
                       "tags": tagn.get(it["id"], []), "pages": pagen.get(it["id"], []), "checklist": checks.get(it["id"], []),
                       "files": [{"asset_id": a["id"], "filename": a["original_name"], "mime": a["mime"], "size": a["size"], "kind": a["kind"],
                                  "path": f"media/{safe_name(a['id'], 'asset')}-{safe_name(a['original_name'])}"}
                                 for a in snap["assets"] if a["item_id"] == it["id"]]} for it in snap["items"]],
            "tags": snap["tags"], "pages": snap["pages"], "links": [{"item_a": a, "item_b": b} for a, b in snap["links"]],
            "reminders": snap["reminders"], "preferences": snap["prefs"],
        }
        deflate("library.json", json.dumps(lib, ensure_ascii=False, indent=1))
        deflate("README.txt", README)
    return missing


@router.post("")
def prepare(body: ExportIn, request: Request, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    verify_credentials(state, request, p, body.password, body.totp_code)
    uid = p.user_id
    with state.export_lock:
        if uid in state.export_active:
            raise HTTPException(409, "an export is already running for your account")
        if len(state.export_active) >= MAX_ACTIVE:
            raise HTTPException(429, "the server is busy preparing other exports; try again in a few minutes")
        state.export_active.add(uid)
        old = [k for k, e in state.exports.items() if e["uid"] == uid]
    eid = secrets.token_urlsafe(24)
    dest = None
    try:
        for k in old:  # one prepared export per user
            _drop(state, k)
        snap = _snapshot(state, uid, body.include_trash)
        need = sum(a["size"] or 0 for a in snap["assets"]) + DISK_BUFFER
        d = exports_dir(state.settings)
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        if shutil.disk_usage(d).free < need:
            raise HTTPException(507, "not enough free disk space on the server to prepare your export")
        dest = d / f"{eid}.zip"
        missing = _build(state, snap, body.include_trash, dest)
        name = f"elestash-library-{datetime.now(UTC):%Y%m%d-%H%M%S}.zip"
        with state.export_lock:
            if not state.repo.get_user(uid):  # account deleted while the ZIP was being built
                raise HTTPException(404, "account no longer exists")
            state.exports[eid] = {"uid": uid, "path": str(dest), "expires": time.monotonic() + TTL, "filename": name}
        t = threading.Timer(TTL, _drop, (state, eid))
        t.daemon = True  # startup also wipes the folder, so a missed timer is harmless
        t.start()
    except BaseException:
        if dest:
            dest.unlink(missing_ok=True)
        raise
    finally:
        with state.export_lock:
            state.export_active.discard(uid)
    return {"download_id": eid, "download_url": f"/api/v1/export/{eid}", "filename": name, "missing_files": missing, "expires_in": TTL}


@router.get("/{download_id}")
def download(download_id: str, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    with state.export_lock:
        e = state.exports.get(download_id)
        if not e or e["uid"] != p.user_id:  # someone else's id is indistinguishable from a missing one
            raise HTTPException(404, "export not found or expired")
        del state.exports[download_id]  # single use
    path = Path(e["path"])
    if time.monotonic() > e["expires"] or not path.is_file():
        path.unlink(missing_ok=True)
        raise HTTPException(404, "export not found or expired")

    def stream():
        try:
            with open(path, "rb") as f:
                while chunk := f.read(1 << 20):
                    yield chunk
        finally:  # also runs when the client disconnects (generator is closed)
            path.unlink(missing_ok=True)

    return StreamingResponse(stream(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{e.get("filename", "elestash-library.zip")}"',
        "Content-Length": str(path.stat().st_size), "Cache-Control": "no-store"})
