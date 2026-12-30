import ipaddress
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from . import security
from .service import AppState

ALL_SCOPES = {"capture:write", "read", "admin", "tags:read"}
EXT_PREFIX = "/api/v1/extension/"


@dataclass
class Principal:
    user_id: int
    scopes: set  # token scopes: what a token may do inside its OWNER's library ("admin" = full access to that library)
    via: str  # "cookie" | "token"
    is_admin: bool = False  # server administrator (a property of the account, never of a token scope)
    token_id: int | None = None
    expires_at: str | None = None  # only extension-paired tokens expire


def get_state(request: Request) -> AppState:
    return request.app.state.cap


def _ip(v: str):
    try:
        a = ipaddress.ip_address(v.strip())
    except ValueError:
        return None
    return a.ipv4_mapped or a if a.version == 6 else a


def client_ip(request: Request, cfg) -> str:
    """Real client IP for rate limiting. Forwarded data is honoured only when the direct peer is a trusted proxy."""
    raw = request.client.host if request.client else "?"
    peer, nets = _ip(raw), cfg.proxy_networks
    if peer is None or not any(peer in n for n in nets):
        return str(peer or raw)
    if cfg.client_ip_header == "cf-connecting-ip":
        vals = request.headers.getlist("cf-connecting-ip")
        return str((len(vals) == 1 and _ip(vals[0])) or peer)
    safe = peer  # last address we know is a trusted hop
    parts = [p for line in request.headers.getlist("x-forwarded-for") for p in line.split(",")]
    for p in reversed(parts):
        a = _ip(p)
        if a is None:
            return str(safe)  # malformed: never trust anything further left
        if not any(a in n for n in nets):
            return str(a)
        safe = a
    return str(safe)


def is_https(obj, cfg) -> bool:
    """Request or ASGI scope: https directly, or via a trusted proxy that says so in X-Forwarded-Proto."""
    scope = getattr(obj, "scope", obj)
    if scope.get("scheme") == "https":
        return True
    peer = _ip(scope["client"][0]) if scope.get("client") else None
    if peer is None or not any(peer in n for n in cfg.proxy_networks):
        return False
    for k, v in scope.get("headers", []):
        if k == b"x-forwarded-proto":
            return v.decode("latin-1").split(",")[0].strip().lower() == "https"
    return False


def check_origin(request: Request):
    if not security.origin_ok(request.method, request.headers, request.headers.get("host", "")):
        raise HTTPException(403, "cross-origin request blocked")


def principal(request: Request, state: AppState = Depends(get_state)) -> Principal:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        t = state.repo.api_token_by_hash(security.hash_token(auth[7:].strip()))
        u = state.repo.get_user(t["user_id"]) if t else None
        if not u or u["disabled"]:
            raise HTTPException(401, "invalid or revoked token")
        if t["paired"] and not request.url.path.startswith(EXT_PREFIX):
            raise HTTPException(403, "this token is limited to the browser extension API")
        return Principal(u["id"], set(t["scopes"].split(",")), "token", bool(u["is_admin"]), t["id"], t["expires_at"])
    cookie = security.session_cookie(request)
    uid = state.repo.session_user(security.hash_token(cookie)) if cookie else None
    u = state.repo.get_user(uid) if uid else None
    if not u or u["disabled"]:
        raise HTTPException(401, "authentication required")
    check_origin(request)  # CSRF: only cookie auth is ambient, so only it needs the origin check
    return Principal(u["id"], set(ALL_SCOPES), "cookie", bool(u["is_admin"]))


def ext_principal(request: Request, state: AppState = Depends(get_state)) -> Principal:
    """Extension endpoints: Bearer tokens only; cookies are never looked at."""
    if not request.headers.get("authorization", "").lower().startswith("bearer "):
        raise HTTPException(401, "bearer token required")
    return principal(request, state)


def require(scope: str, *alt: str, base=principal):
    """Token needs `scope` (or one of `alt`); "admin" satisfies any."""
    def dep(p: Principal = Depends(base)) -> Principal:
        if "admin" not in p.scopes and not ({scope, *alt} & p.scopes):
            raise HTTPException(403, f"token lacks '{scope}' scope")
        return p
    return dep


def session_user(p: Principal = Depends(principal)) -> Principal:
    """Account-level actions (password, user management) need a real signed-in session, not an API token."""
    if p.via != "cookie":
        raise HTTPException(403, "sign in with a browser session for this action")
    return p


def require_admin(p: Principal = Depends(session_user)) -> Principal:
    """Server administrator only. Does NOT grant access to anyone's library."""
    if not p.is_admin:
        raise HTTPException(403, "administrator only")
    return p
