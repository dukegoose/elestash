from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from . import security
from .service import AppState

ALL_SCOPES = {"capture:write", "read", "admin"}


@dataclass
class Principal:
    user_id: int
    scopes: set
    via: str  # "cookie" | "token"


def get_state(request: Request) -> AppState:
    return request.app.state.cap


def check_origin(request: Request):
    if not security.origin_ok(request.method, request.headers, request.headers.get("host", "")):
        raise HTTPException(403, "cross-origin request blocked")


def principal(request: Request, state: AppState = Depends(get_state)) -> Principal:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        t = state.repo.api_token_by_hash(security.hash_token(auth[7:].strip()))
        if t:
            return Principal(t["user_id"], set(t["scopes"].split(",")), "token")
        raise HTTPException(401, "invalid or revoked token")
    cookie = request.cookies.get(security.SESSION_COOKIE)
    uid = state.repo.session_user(security.hash_token(cookie)) if cookie else None
    if uid is None:
        raise HTTPException(401, "authentication required")
    check_origin(request)  # CSRF: only cookie auth is ambient, so only it needs the origin check
    return Principal(uid, set(ALL_SCOPES), "cookie")


def require(scope: str):
    def dep(p: Principal = Depends(principal)) -> Principal:
        if "admin" not in p.scopes and scope not in p.scopes:
            raise HTTPException(403, f"token lacks '{scope}' scope")
        return p
    return dep
