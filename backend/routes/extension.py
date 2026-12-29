import hashlib
import io
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from PIL import Image

from .. import security
from ..deps import EXT_PREFIX, Principal, client_ip, ext_principal, get_state, require
from ..service import EXT_API_VERSION, EXT_PAIR_RE, EXT_TOKEN_TTL, AppState, capture_item

IMAGE_EXT = {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "WEBP": "webp"}  # Pillow formats that validate_upload also accepts
IMAGE_MAX_BYTES = 10 * 1024 * 1024
CAPTURE_KEEP = timedelta(days=90)
KEY_RE = re.compile(r"[\x21-\x7e]{1,200}")

router = APIRouter(prefix=EXT_PREFIX.rstrip("/"), tags=["extension"])


class PairIn(BaseModel):
    code: str


def _instance_id(state):
    return state.repo.kv_get("server:instance_id")


@router.get("/info")
def info():
    return {"product": "elestash", "api_version": EXT_API_VERSION, "features": ["pairing", "tags"]}


@router.post("/pair", status_code=201)
def pair(body: PairIn, request: Request, state: AppState = Depends(get_state)):
    ip = client_ip(request, state.settings)
    if state.ext_pair_ip.blocked(ip) or state.ext_pair_global.blocked("all"):
        raise HTTPException(429, "too many failed attempts; wait a few minutes")
    code = re.sub(r"[-\s]", "", body.code).upper()
    tok = security.new_token("cap")
    exp = (datetime.now(UTC) + EXT_TOKEN_TTL).isoformat(timespec="seconds")
    res = state.repo.consume_ext_pairing_code(security.hash_token(code), security.hash_token(tok), exp) if EXT_PAIR_RE.fullmatch(code) else None
    if not res:
        state.ext_pair_ip.fail(ip)
        state.ext_pair_global.fail("all")
        raise HTTPException(400, "invalid or expired code")
    return {"token": tok, "scopes": res["scopes"], "expires_at": exp, "username": state.repo.get_user(res["user_id"])["username"],
            "user_id": res["user_id"], "server_instance_id": _instance_id(state)}


@router.get("/connection")
def connection(p: Principal = Depends(ext_principal), state: AppState = Depends(get_state)):
    return {"username": state.repo.get_user(p.user_id)["username"], "user_id": p.user_id, "scopes": sorted(p.scopes),
            "expires_at": p.expires_at, "server_instance_id": _instance_id(state),
            "max_upload_mb": state.settings.max_upload_mb, "link_previews": not state.settings.disable_link_previews}


@router.get("/tags")
def tags(p: Principal = Depends(require("tags:read", "read", base=ext_principal)), state: AppState = Depends(get_state)):
    return {"tags": [{k: t[k] for k in ("name", "color", "parent_id", "hidden")} for t in state.repo.list_tags(p.user_id)]}


@router.delete("/connection")
def disconnect(p: Principal = Depends(ext_principal), state: AppState = Depends(get_state)):
    state.repo.revoke_api_token(p.user_id, p.token_id)
    return {"ok": True}


def _http_url(v: str) -> str:
    p = urlsplit(v)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or re.search(r"\s", v):
        raise ValueError("must be an http(s) URL without credentials")
    return v


class Meta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str | None = Field(None, max_length=1000)
    author: str | None = Field(None, max_length=1000)
    site_name: str | None = Field(None, max_length=1000)
    language: str | None = Field(None, max_length=1000)
    canonical_url: str | None = Field(None, max_length=8192)

    @field_validator("canonical_url")
    @classmethod
    def _canon(cls, v):
        return v if v is None else _http_url(v)


class CaptureIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["page", "selection", "link", "image"]
    url: str = Field(max_length=8192)
    image_url: str | None = Field(None, max_length=8192)
    title: str = Field("", max_length=500)
    selection: str | None = Field(None, max_length=100_000)
    note: str = Field("", max_length=10_000)
    tags: list[str] = Field(default=[], max_length=30)
    local_only: bool = False
    fetch_preview: bool | None = None  # default: pages and links only
    captured_at: str | None = Field(None, max_length=40)
    metadata: Meta = Meta()

    @field_validator("url", "image_url")
    @classmethod
    def _url(cls, v):
        return v if v is None else _http_url(v)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v):
        if any(len(t) > 200 for t in v):
            raise ValueError("tag too long")
        return v

    @field_validator("captured_at")
    @classmethod
    def _at(cls, v):
        if v is not None:
            datetime.fromisoformat(v)
        return v

    @model_validator(mode="after")
    def _combo(self):
        if (self.type == "image") != bool(self.image_url):
            raise ValueError("image_url is required for, and only allowed with, type image")
        if (self.type == "selection") != bool(self.selection and self.selection.strip()):
            raise ValueError("selection is required for, and only allowed with, type selection")
        return self


def _cutoff():
    return (datetime.now(UTC) - CAPTURE_KEEP).isoformat(timespec="seconds")


def _stored(state, uid, key, h):
    """The original result for this key: (status, body), 409 if the same key carried different content, None if unseen."""
    r = state.repo.q1("SELECT request_hash, result FROM extension_captures WHERE user_id=? AND idempotency_key=? AND created_at>=?", uid, key, _cutoff())
    if not r:
        return None
    if r["request_hash"] != h:
        raise HTTPException(409, "Idempotency-Key was already used with different content")
    return json.loads(r["result"])


def _download_image(state, url: str) -> tuple[bytes, str] | str:
    """(bytes, verified extension) or a short warning code. SSRF protection is safe_fetch's."""
    limit = min(IMAGE_MAX_BYTES, state.settings.max_upload_mb * 1024 * 1024)
    try:
        r = security.safe_fetch(url, max_bytes=limit)
    except security.SSRFError as e:
        return "image_too_large" if "too large" in str(e) else "image_download_failed"
    except Exception:
        return "image_download_failed"
    if r.status_code >= 400:
        return "image_download_failed"
    try:
        with Image.open(io.BytesIO(r.content)) as im:
            fmt = im.format
            im.verify()
    except Exception:
        return "image_unsupported_format"
    return (r.content, IMAGE_EXT[fmt]) if fmt in IMAGE_EXT else "image_unsupported_format"


@router.post("/capture", status_code=201)
def capture(body: CaptureIn, response: Response, idempotency_key: str | None = Header(None),
            p: Principal = Depends(require("capture:write", base=ext_principal)), state: AppState = Depends(get_state)):
    if not idempotency_key or not KEY_RE.fullmatch(idempotency_key):
        raise HTTPException(400, "Idempotency-Key header (1-200 printable characters) is required")
    repo, uid = state.repo, p.user_id
    h = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    if (prev := _stored(state, uid, idempotency_key, h)) is not None:
        response.status_code = 200
        return prev
    warnings, files = [], []
    if body.type == "image":  # network I/O stays outside the DB transaction
        got = _download_image(state, body.image_url)
        if isinstance(got, str):
            warnings.append(got)
        else:
            files = [(f"image.{got[1]}", None, io.BytesIO(got[0]))]
    fetch = body.fetch_preview if body.fetch_preview is not None else body.type in ("page", "link")
    b = {"type": body.type, "captured_at": body.captured_at or datetime.now(UTC).isoformat(timespec="seconds"), "fetch_preview": fetch}
    b.update({k: v for k, v in {"image_url": body.image_url, "selection": body.selection, "note": body.note or None,
                                **body.metadata.model_dump()}.items() if v})
    text = f"{body.selection.strip()}\n\n{body.note.strip()}".strip() if body.type == "selection" else body.note
    tags = [*body.tags, *(["needs-media"] if warnings else [])]
    try:
        with repo.tx():
            if (prev := _stored(state, uid, idempotency_key, h)) is not None:  # lost a race with an identical request
                response.status_code = 200
                return prev
            repo.x("DELETE FROM extension_captures WHERE created_at<?", _cutoff())
            item = capture_item(state, uid, text=text, url=body.url, title=body.title, tags=tags, source="browser", local_only=body.local_only,
                                files=files, literal=True, meta={"browser": b}, defer_worker=True)
            res = {"item_id": item["id"], "processing_status": "pending", "warnings": warnings, "path": f"/?open={item['id']}"}
            try:
                repo.x("INSERT INTO extension_captures(user_id,idempotency_key,request_hash,item_id,result,created_at) VALUES(?,?,?,?,?,?)",
                       uid, idempotency_key, h, item["id"], json.dumps(res), datetime.now(UTC).isoformat(timespec="seconds"))
            except BaseException:  # the item rolls back; its file would not
                for a in item["assets"]:
                    (state.settings.upload_dir / repo.get_asset(uid, a["id"])["stored_name"]).unlink(missing_ok=True)
                raise
    except security.UploadError as e:
        raise HTTPException(e.status, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    if state.worker:  # only after the commit, so the worker can see the item
        state.worker.submit(item["id"])
    return res
