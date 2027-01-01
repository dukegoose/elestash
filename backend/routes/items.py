import hashlib
import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import security, search
from ..db import HASHTAG_RE, expiry_utc, extract_hashtags
from ..deps import Principal, get_state, require
from ..service import AppState, capture_item, ignore_suggestion, parse_checklist, suggestions, sync_auto_tags

router = APIRouter(prefix="/api/v1", tags=["items"])
INLINE = ("image/", "audio/", "video/", "application/pdf", "text/plain")


def user_tz(state, uid) -> str:
    return state.repo.prefs(uid).get("timezone", "UTC")


def _item_or_404(state, uid, iid):
    it = state.repo.get_item(uid, iid)
    if not it:
        raise HTTPException(404, "item not found")
    return it


def _reembed(state, iid, sync):  # iid already verified as the caller's
    if sync:
        from ..worker import process_item
        process_item(state, iid, embed_only=True)
    elif state.worker:
        state.worker.submit(iid, embed_only=True)


# ---------- capture ----------
MAX_FILES = 10
MAX_TEXT = 500_000


def _check_text(t: str):
    if len(t) > MAX_TEXT:
        raise HTTPException(422, f"text too long (max {MAX_TEXT} characters)")


async def _parse_capture(request: Request, state: AppState) -> dict:
    limit = (state.settings.max_upload_mb + 5) * 1024 * 1024
    try:
        clen = int(request.headers.get("content-length") or 0)
    except ValueError:
        clen = -1
    if clen < 0:
        raise HTTPException(400, "invalid Content-Length")
    if clen > limit:
        raise HTTPException(413, "request too large")
    ct = request.headers.get("content-type", "")
    if ct.startswith("multipart/form-data") or ct.startswith("application/x-www-form-urlencoded"):
        form = await request.form()
        files = [(f.filename or "file", f.content_type, f.file) for k in ("file", "files") for f in form.getlist(k)
                 if hasattr(f, "filename")]
        if len(files) > MAX_FILES:
            raise HTTPException(422, f"at most {MAX_FILES} files per request")
        tags = [t for raw in form.getlist("tags") for t in re.split(r"[,\s]+", str(raw)) if t]
        _check_text(str(form.get("text") or ""))
        return dict(text=str(form.get("text") or ""), url=form.get("url") or None, title=form.get("title") or None, tags=tags,
                    source=str(form.get("source") or "web"), local_only=str(form.get("local_only", "")).lower() in ("1", "true", "yes"),
                    kind=form.get("kind") or None, files=files, expires_at=form.get("expires_at") or None,
                    pages=[str(x) for x in form.getlist("pages")])
    try:
        j = await request.json()
        assert isinstance(j, dict)
    except Exception:
        raise HTTPException(400, "expected a JSON object or multipart form")
    tags = j.get("tags") or []
    if isinstance(tags, str):
        tags = [t for t in re.split(r"[,\s]+", tags) if t]
    _check_text(str(j.get("text") or ""))
    return dict(text=str(j.get("text") or ""), url=j.get("url"), title=j.get("title"), tags=tags, source=str(j.get("source") or "web"),
                local_only=bool(j.get("local_only")), kind=j.get("kind"), files=[], expires_at=j.get("expires_at"),
                pages=[str(x) for x in j.get("pages") or []] if isinstance(j.get("pages"), list) else [])


def _expiry(state, uid, value):
    try:
        return expiry_utc(value, user_tz(state, uid))
    except ValueError as e:
        raise HTTPException(422, str(e))


KEY_RE = re.compile(r"[\x21-\x7e]{1,128}")
WEB_CAPTURE_KEEP = timedelta(days=90)


def _fingerprint(args: dict) -> str:
    """Parsed fields + file names, MIME types and bytes: never the multipart boundary."""
    h = hashlib.sha256(json.dumps({k: v for k, v in args.items() if k != "files"}, sort_keys=True, default=str).encode())
    for name, ct, fo in args["files"]:
        fo.seek(0)
        fh = hashlib.sha256()
        while chunk := fo.read(1024 * 1024):
            fh.update(chunk)
        h.update(json.dumps([name, ct]).encode() + fh.digest())
        fo.seek(0)
    return h.hexdigest()


def _replay(state, uid, key, fp, response):
    """None if the key is unseen; else the original result (409 if the same key carried different content)."""
    cutoff = (datetime.now(UTC) - WEB_CAPTURE_KEEP).isoformat(timespec="seconds")
    r = state.repo.q1("SELECT fingerprint, item_id FROM web_captures WHERE user_id=? AND capture_key=? AND created_at>=?", uid, key, cutoff)
    if not r:
        return None
    if r["fingerprint"] != fp:
        raise HTTPException(409, "Idempotency-Key was already used with different content")
    response.status_code = 200
    item = state.repo.get_item(uid, r["item_id"]) if r["item_id"] else None
    if item and not item.get("deleted_at"):
        return item
    return {"id": r["item_id"], "deleted": True, "replayed": True}  # never recreate a deleted item


def _idempotent_capture(state, uid, key, args, sync, response):
    fp = _fingerprint(args)
    if (prev := _replay(state, uid, key, fp, response)) is not None:  # before time-sensitive checks
        return prev
    if args["expires_at"] is not None:
        args["expires_at"] = _expiry(state, uid, args["expires_at"])
    repo = state.repo
    try:
        with repo.tx():
            repo.x("DELETE FROM web_captures WHERE created_at<?", (datetime.now(UTC) - WEB_CAPTURE_KEEP).isoformat(timespec="seconds"))
            item = capture_item(state, uid, defer_worker=True, **args)
            try:
                repo.x("INSERT INTO web_captures(user_id,capture_key,fingerprint,item_id,created_at) VALUES(?,?,?,?,?)",
                       uid, key, fp, item["id"], datetime.now(UTC).isoformat(timespec="seconds"))
            except BaseException:  # the item rolls back; its file would not
                for a in item["assets"]:
                    (state.settings.upload_dir / repo.get_asset(uid, a["id"])["stored_name"]).unlink(missing_ok=True)
                raise
    except sqlite3.IntegrityError:  # concurrent duplicate won the insert
        if (prev := _replay(state, uid, key, fp, response)) is not None:
            return prev
        raise
    if sync:
        from ..worker import process_item
        process_item(state, item["id"])
        item = repo.get_item(uid, item["id"])
    elif state.worker:  # only after the commit, so the worker can see the item
        state.worker.submit(item["id"])
    return item


async def _capture(request: Request, sync: bool, state: AppState, uid: int, response: Response):
    key = request.headers.get("idempotency-key")
    if key is not None and not KEY_RE.fullmatch(key):
        raise HTTPException(400, "Idempotency-Key must be 1-128 printable ASCII characters")
    if key is not None:  # a mismatched target is rejected before anything is parsed or created
        if (u := request.headers.get("x-elestash-user-id")) is not None and u != str(uid):
            raise HTTPException(409, "This capture was queued for a different Elestash account")
        if (i := request.headers.get("x-elestash-instance-id")) is not None and i != state.repo.kv_get("server:instance_id"):
            raise HTTPException(409, "This capture was queued for a different Elestash server")
    args = await _parse_capture(request, state)
    try:
        if key is not None:
            return await run_in_threadpool(_idempotent_capture, state, uid, key, args, sync, response)
        if args["expires_at"] is not None:
            args["expires_at"] = _expiry(state, uid, args["expires_at"])
        return await run_in_threadpool(lambda: capture_item(state, uid, sync=sync, **args))
    except security.UploadError as e:
        raise HTTPException(e.status, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/capture", status_code=201)
async def capture(request: Request, response: Response, sync: bool = False, p: Principal = Depends(require("capture:write")),
                  state: AppState = Depends(get_state)):
    return await _capture(request, sync, state, p.user_id, response)


@router.post("/items", status_code=201)
async def create_item(request: Request, response: Response, sync: bool = False, p: Principal = Depends(require("admin")),
                      state: AppState = Depends(get_state)):
    return await _capture(request, sync, state, p.user_id, response)


# ---------- list / search ----------
@router.get("/items")
def list_items(q: str = "", tag: str | None = None, tags: list[str] = Query(default=[]),
               match: str = Query("any", pattern="^(any|all)$"), no_tag: bool = False, pinned: bool | None = None, done: bool | None = None,
               archived: bool = False, trash: bool = False, kind: str | None = None, source: str | None = None,
               date: str | None = None, page: int | None = None, linked_to: int | None = None, start: str | None = None, end: str | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
               p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    q, phrase = search.extract_date_phrase(q)
    phrase = date or phrase
    tl = [t.strip().lower().lstrip("#") for raw in tags for t in raw.split(",") if t.strip()][:20]
    tree = search.parse_boolean(q)  # quotes / AND OR NOT / -x: hashtags are handled inside the expression
    typed = [] if tree else extract_hashtags(q)  # "#finance" in the search box is an exact tag filter, not a fuzzy word match
    if typed:
        q = HASHTAG_RE.sub(" ", q)
    f = dict(tag=tag.lower().lstrip("#") if tag else None, tags=tl, match=match, no_tag=no_tag, pinned=pinned, done=done, archived=archived,
             trash=trash, kind=kind, source=source, page=page, linked_to=linked_to)
    if typed:
        f["required_tags"] = typed[:20]
    if start or end:  # explicit range wins over a date phrase
        try:
            f["start"], f["end"] = search.parse_date_bounds(start, end, tz=user_tz(state, p.user_id))
        except ValueError as e:
            raise HTTPException(422, str(e))
    elif phrase:
        rng = search.date_range(phrase, tz=user_tz(state, p.user_id))
        if not rng:
            raise HTTPException(422, f"unknown date phrase '{phrase}'")
        f["start"], f["end"] = rng
    if tree:
        ids = search.boolean_search(state.repo, state.embedder, p.user_id, tree, f, limit, offset)
        return {"items": state.repo.items_by_ids(p.user_id, ids)}
    if q.strip():
        ids = search.hybrid_search(state.repo, state.embedder, p.user_id, q, f, limit, offset, semantic=not typed, strict=True)
        return {"items": state.repo.items_by_ids(p.user_id, ids)}
    return {"items": state.repo.list_items(p.user_id, f, limit, offset)}


# ---------- bulk cleanup (#91) ----------
class Bulk(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)
    action: str = Field(pattern="^(tag|archive|unarchive|trash)$")
    tags: list[str] = Field(default=[], max_length=20)


class UndoRec(BaseModel):
    id: int
    archived: bool
    deleted_at: str | None = Field(None, max_length=40)
    added_tags: list[str] = Field(default=[], max_length=20)


class BulkUndo(BaseModel):
    undo: list[UndoRec] = Field(min_length=1, max_length=200)


@router.post("/items/bulk")
def bulk_items(body: Bulk, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if body.action == "tag" and not body.tags:
        raise HTTPException(422, "tags required")
    try:
        undo = state.repo.bulk(p.user_id, body.ids, body.action, body.tags)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if undo is None:
        raise HTTPException(404, "item not found")
    return {"ok": True, "count": len(undo), "undo": undo}


@router.post("/items/bulk/undo")
def bulk_undo(body: BulkUndo, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    try:
        for r in body.undo:
            if r.deleted_at:
                datetime.fromisoformat(r.deleted_at)
        ok = state.repo.bulk_undo(p.user_id, [r.model_dump() for r in body.undo])
    except ValueError as e:
        raise HTTPException(422, str(e))
    if not ok:
        raise HTTPException(404, "item not found")
    return {"ok": True, "count": len(body.undo)}


# ---------- related items (#92) ----------
class LinkIn(BaseModel):
    ids: list[int] = Field(min_length=2, max_length=50)


class ReorderIn(BaseModel):
    ids: list[int] = Field(min_length=2, max_length=200)


@router.post("/items/reorder")
def reorder_items(body: ReorderIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    try:
        ok = state.repo.reorder(p.user_id, body.ids)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if not ok:
        raise HTTPException(404, "item not found")
    return {"ok": True}


@router.post("/items/link")
def link_items(body: LinkIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.link_items(p.user_id, body.ids):
        raise HTTPException(404, "item not found")
    return {"ok": True}


@router.get("/items/{iid}/related")
def related(iid: int, p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    _item_or_404(state, p.user_id, iid)
    return {"items": state.repo.related(p.user_id, iid)}


@router.delete("/items/{iid}/related/{other}")
def unlink(iid: int, other: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.unlink_items(p.user_id, iid, other):
        raise HTTPException(404, "link not found")
    return {"ok": True}


# ---------- pages (#26) ----------
class PageIn(BaseModel):
    name: str | None = Field(None, max_length=60)
    color: str | None = Field(None, pattern="^#[0-9a-fA-F]{6}$")


@router.get("/pages")
def list_pages(p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    return {"pages": state.repo.list_pages(p.user_id)}


@router.post("/pages", status_code=201)
def create_page(body: PageIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    try:
        return state.repo.create_page(p.user_id, body.name or "", body.color)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except KeyError:
        raise HTTPException(409, "page exists")


@router.patch("/pages/{pid}")
def update_page(pid: int, body: PageIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    try:
        r = state.repo.update_page(p.user_id, pid, body.name, body.color)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except KeyError:
        raise HTTPException(409, "page exists")
    if not r:
        raise HTTPException(404, "page not found")
    return r


@router.delete("/pages/{pid}")
def delete_page(pid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.delete_page(p.user_id, pid):
        raise HTTPException(404, "page not found")
    return {"ok": True}


@router.put("/pages/{pid}/items/{iid}")
def add_to_page(pid: int, iid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.page_item(p.user_id, iid, pid, True):
        raise HTTPException(404, "not found")
    return {"ok": True}


@router.delete("/pages/{pid}/items/{iid}")
def remove_from_page(pid: int, iid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.page_item(p.user_id, iid, pid, False):
        raise HTTPException(404, "not found")
    return {"ok": True}


@router.get("/items/{iid}")
def get_item(iid: int, p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    return _item_or_404(state, p.user_id, iid)


class ItemPatch(BaseModel):
    title: str | None = Field(None, max_length=500)
    body: str | None = Field(None, max_length=500_000)
    pinned: bool | None = None
    done: bool | None = None
    archived: bool | None = None
    local_only: bool | None = None
    tags: list[str] | None = None
    color: str | None = Field(None, max_length=20)  # "" or null clears
    color_target: str | None = Field(None, pattern="^(card|text|border)$")
    expires_at: str | None = Field(None, max_length=40)  # date or timestamp with offset; null clears


@router.patch("/items/{iid}")
def patch_item(iid: int, body: ItemPatch, sync: bool = False, p: Principal = Depends(require("admin")),
               state: AppState = Depends(get_state)):
    it = _item_or_404(state, p.user_id, iid)
    fields = body.model_dump(exclude_unset=True, exclude={"tags"})
    if "body" in fields and it["kind"] == "checklist":
        raise HTTPException(422, "edit checklist rows via /checklist, or convert to a note first")
    if any(v is None for k, v in fields.items() if k not in ("color", "expires_at")):
        raise HTTPException(422, "null not allowed")
    if fields.get("expires_at") is not None:
        fields["expires_at"] = _expiry(state, p.user_id, fields["expires_at"])
    if "color" in fields and fields["color"] is None:
        fields["color"] = ""
    try:
        state.repo.update_item(p.user_id, iid, **fields)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if body.tags is not None or "body" in fields or "title" in fields:
        text = f"{fields.get('title', it['title'])} {fields.get('body', it['body'])}"
        manual = (body.tags if body.tags is not None else state.repo.manual_tags(p.user_id, iid))
        try:
            state.repo.set_item_tags(p.user_id, iid, [*manual, *extract_hashtags(text)], auto=False)
        except ValueError as e:
            raise HTTPException(422, str(e))
    if {"title", "body"} & fields.keys() or body.tags is not None:
        _reembed(state, iid, sync)
    return state.repo.get_item(p.user_id, iid)


# ---------- trash ----------
@router.delete("/items/{iid}")
def delete_item(iid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.soft_delete(p.user_id, iid):
        raise HTTPException(404, "item not found")
    return {"ok": True, "purged_after_days": 30}


@router.post("/items/{iid}/restore")
def restore_item(iid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.restore(p.user_id, iid):
        raise HTTPException(404, "item not in trash")
    item = state.repo.get_item(p.user_id, iid)
    if state.worker:  # resume OCR / previews that were skipped while in Trash
        for a in item["assets"]:
            state.worker.submit_asset(a["id"])
    return item


@router.delete("/items/{iid}/permanent")
def permanent_delete(iid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _item_or_404(state, p.user_id, iid)
    state.hard_delete(p.user_id, [iid])
    return {"ok": True}


# ---------- checklists ----------
class CheckIn(BaseModel):
    text: str | None = Field(None, min_length=1, max_length=1000)
    done: bool | None = None
    parent_id: int | None = None  # POST only: nest under a top-level row (one level)


def _checklist_item(state, uid, iid):
    it = _item_or_404(state, uid, iid)
    if it["kind"] != "checklist":
        raise HTTPException(422, "item is not a checklist")
    return it


@router.post("/items/{iid}/checklist", status_code=201)
def add_check(iid: int, body: CheckIn, sync: bool = False, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _checklist_item(state, p.user_id, iid)
    if not body.text:
        raise HTTPException(422, "text required")
    try:
        state.repo.add_check(p.user_id, iid, body.text, body.parent_id)
    except ValueError as e:
        raise HTTPException(422, str(e))
    _reembed(state, iid, sync)
    return state.repo.get_item(p.user_id, iid)


@router.patch("/items/{iid}/checklist/{cid}")
def edit_check(iid: int, cid: int, body: CheckIn, sync: bool = False, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _checklist_item(state, p.user_id, iid)
    if not state.repo.update_check(p.user_id, iid, cid, text=body.text, done=body.done):
        raise HTTPException(404, "checklist row not found")
    _reembed(state, iid, sync)
    return state.repo.get_item(p.user_id, iid)


@router.post("/items/{iid}/checklist/{cid}/toggle")
def toggle_check(iid: int, cid: int, sync: bool = False, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _checklist_item(state, p.user_id, iid)
    if not state.repo.update_check(p.user_id, iid, cid, toggle=True):
        raise HTTPException(404, "checklist row not found")
    _reembed(state, iid, sync)
    return state.repo.get_item(p.user_id, iid)


@router.delete("/items/{iid}/checklist/{cid}")
def delete_check(iid: int, cid: int, sync: bool = False, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _checklist_item(state, p.user_id, iid)
    if not state.repo.delete_check(p.user_id, iid, cid):
        raise HTTPException(404, "checklist row not found")
    _reembed(state, iid, sync)
    return state.repo.get_item(p.user_id, iid)


class Convert(BaseModel):
    to: str = Field(pattern="^(note|checklist)$")


@router.post("/items/{iid}/convert")
def convert(iid: int, body: Convert, sync: bool = False, p: Principal = Depends(require("admin")),
            state: AppState = Depends(get_state)):
    it = _item_or_404(state, p.user_id, iid)
    if it["kind"] == body.to:
        return it
    if body.to == "checklist":
        if it["kind"] != "note":
            raise HTTPException(422, "only notes can become checklists")
        rows = parse_checklist(it["body"], force=True) or []
        state.repo.replace_checklist(p.user_id, iid, [r[0] for r in rows])
        for row, (_, done) in zip(state.repo.checklist(p.user_id, iid), rows):
            if done:
                state.repo.update_check(p.user_id, iid, row["id"], done=True)
        state.repo.update_item(p.user_id, iid, kind="checklist", body="")
    else:
        if it["kind"] != "checklist":
            raise HTTPException(422, "only checklists can become notes")
        rows = it["checklist"]
        order = [(c, "") for t in rows if not t["parent_id"] for c in [t, *(s for s in rows if s["parent_id"] == t["id"])]]
        body_txt = "\n".join(f"{'  ' if c['parent_id'] else ''}- {'[x] ' if c['done'] else ''}{c['text']}" for c, _ in order)
        state.repo.replace_checklist(p.user_id, iid, [])
        state.repo.update_item(p.user_id, iid, kind="note", body=body_txt)
    sync_auto_tags(state.repo, p.user_id, iid)
    _reembed(state, iid, sync)
    return state.repo.get_item(p.user_id, iid)


# ---------- suggestions (#21) ----------
class IgnoreIn(BaseModel):
    kind: str = Field(pattern="^(tag|page|reminder)$")
    name: str = Field("", max_length=200)


@router.get("/items/{iid}/suggestions")
def get_suggestions(iid: int, p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    r = suggestions(state, p.user_id, iid)
    if r is None:
        raise HTTPException(404, "item not found")
    return r


@router.post("/items/{iid}/suggestions/ignore")
def ignore(iid: int, body: IgnoreIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not ignore_suggestion(state.repo, p.user_id, iid, body.kind, body.name):
        raise HTTPException(404, "item not found")
    return {"ok": True}


# ---------- media ----------
@router.get("/media/{asset_id}")
def get_media(asset_id: str, p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    a = state.repo.get_asset(p.user_id, asset_id) if re.fullmatch(r"[0-9a-f]{32}", asset_id) else None
    path = state.settings.upload_dir / a["stored_name"] if a else None
    if not a or not path.is_file() or state.settings.upload_dir.resolve() not in path.resolve().parents:
        raise HTTPException(404, "not found")
    disp = "inline" if a["mime"].startswith(INLINE) else "attachment"
    return FileResponse(path, media_type=a["mime"], filename=a["original_name"], content_disposition_type=disp,
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'"})


@router.get("/media/{asset_id}/preview")
def get_media_preview(asset_id: str, p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    a = state.repo.get_asset(p.user_id, asset_id) if re.fullmatch(r"[0-9a-f]{32}", asset_id) else None
    name = a and state.repo.asset_proc(asset_id).get("preview_filename")
    path = state.settings.preview_dir / name if name else None
    if not path or not path.is_file() or state.settings.preview_dir.resolve() not in path.resolve().parents:
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'"})
