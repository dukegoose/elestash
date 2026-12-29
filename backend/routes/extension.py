import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import security
from ..deps import EXT_PREFIX, Principal, client_ip, ext_principal, get_state, require
from ..service import EXT_API_VERSION, EXT_PAIR_RE, EXT_TOKEN_TTL, AppState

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
