import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import security
from ..deps import Principal, check_origin, client_ip, get_state, principal, require, session_user
from ..service import AppState
from .users import NAME_RE

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
_DUMMY = security.hash_password("dummy-password-for-timing")


class Creds(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class SetupIn(Creds):
    setup_code: str = Field(default="", max_length=256)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = ["capture:write"]


def _login(state: AppState, resp: Response, uid: int):
    tok = security.new_token("sess")
    exp = (datetime.now(UTC) + timedelta(seconds=security.SESSION_TTL)).isoformat(timespec="seconds")
    state.repo.create_session(security.hash_token(tok), uid, exp)
    resp.set_cookie(security.SESSION_COOKIE, tok, max_age=security.SESSION_TTL, httponly=True, samesite="lax",
                    secure=state.settings.cookie_secure, path="/")


@router.get("/setup-status")
def setup_status(state: AppState = Depends(get_state)):
    return {"setup_required": state.repo.user_count() == 0}


@router.post("/setup", status_code=201)
def setup(body: SetupIn, request: Request, resp: Response, state: AppState = Depends(get_state)):
    check_origin(request)
    if not NAME_RE.fullmatch(body.username.strip()):
        raise HTTPException(422, "username may only contain letters, digits, . _ @ - (max 64)")
    if len(body.password) < 10:
        raise HTTPException(422, "password must be at least 10 characters")
    with state.repo.lock:  # first-run only; atomic with the insert
        if state.repo.user_count() > 0:
            raise HTTPException(409, "setup already completed")
        key = f"setup:{client_ip(request, state.settings)}"
        if state.limiter.blocked(key):
            raise HTTPException(429, "too many failed attempts; try again later")
        sent = body.setup_code
        if state.setup_code_generated:  # shown grouped and in capitals; env-supplied codes match exactly
            sent = sent.replace("-", "").replace(" ", "").upper()
        if not state.setup_code or not secrets.compare_digest(sent.encode(), state.setup_code.encode()):
            state.limiter.fail(key)
            raise HTTPException(403, "incorrect setup code; find it in the Elestash container log")
        uid = state.repo.create_user(body.username.strip(), security.hash_password(body.password), admin=True)  # first account = administrator
        state.setup_code = None  # one use; kept if create_user raised
    _login(state, resp, uid)
    return {"id": uid, "username": body.username.strip()}


@router.post("/login")
def login(body: Creds, request: Request, resp: Response, state: AppState = Depends(get_state)):
    check_origin(request)
    ip = client_ip(request, state.settings)
    keys = [f"ip:{ip}", f"user:{body.username.strip().lower()}"]
    if any(state.limiter.blocked(k) for k in keys):
        raise HTTPException(429, "too many failed attempts; try again later")
    u = state.repo.get_user_by_name(body.username.strip())
    ok = security.verify_password(u["password_hash"] if u else _DUMMY, body.password)
    if not (u and ok) or u["disabled"]:  # same answer for disabled accounts: no account probing
        for k in keys:
            state.limiter.fail(k)
        raise HTTPException(401, "invalid credentials")
    for k in keys:
        state.limiter.reset(k)
    _login(state, resp, u["id"])
    return {"id": u["id"], "username": u["username"]}


@router.post("/logout")
def logout(request: Request, resp: Response, state: AppState = Depends(get_state)):
    check_origin(request)
    c = security.session_cookie(request)
    if c:
        state.repo.delete_session(security.hash_token(c))
    resp.delete_cookie(security.SESSION_COOKIE, path="/")
    resp.delete_cookie(security.LEGACY_SESSION_COOKIE, path="/")
    return {"ok": True}


class LogoutAll(BaseModel):
    disconnect_integrations: bool = False


@router.post("/logout-all")
def logout_all(request: Request, resp: Response, body: LogoutAll = LogoutAll(), p: Principal = Depends(session_user),
               state: AppState = Depends(get_state)):
    check_origin(request)
    state.repo.logout_all(p.user_id, body.disconnect_integrations)
    resp.delete_cookie(security.SESSION_COOKIE, path="/")
    resp.delete_cookie(security.LEGACY_SESSION_COOKIE, path="/")
    return {"ok": True, "disconnected_integrations": body.disconnect_integrations}


@router.get("/me")
def me(p: Principal = Depends(principal), state: AppState = Depends(get_state)):
    return {**state.repo.get_user(p.user_id), "scopes": sorted(p.scopes), "via": p.via,
            "mappings": state.repo.mappings(p.user_id)}


@router.post("/password")
def change_password(body: PasswordChange, request: Request, resp: Response, p: Principal = Depends(session_user),
                    state: AppState = Depends(get_state)):
    key = f"pw:{p.user_id}"
    if state.limiter.blocked(key):
        raise HTTPException(429, "too many failed attempts; try again later")
    if not security.verify_password(state.repo.get_user_pw(p.user_id)["password_hash"], body.current_password):
        state.limiter.fail(key)
        raise HTTPException(403, "current password is incorrect")
    if len(body.new_password) < 10:
        raise HTTPException(422, "password must be at least 10 characters")
    state.limiter.reset(key)
    state.repo.set_password(p.user_id, security.hash_password(body.new_password))  # ends every session, including this one
    _login(state, resp, p.user_id)
    return {"ok": True}


@router.get("/tokens")
def list_tokens(p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    return {"tokens": state.repo.list_api_tokens(p.user_id)}


@router.post("/tokens", status_code=201)
def create_token(body: TokenIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    bad = set(body.scopes) - security.SCOPES
    if bad or not body.scopes:
        raise HTTPException(422, f"scopes must be a non-empty subset of {sorted(security.SCOPES)}")
    tok = security.new_token("cap")
    tid = state.repo.create_api_token(p.user_id, body.name, security.hash_token(tok), sorted(set(body.scopes)))
    return {"id": tid, "name": body.name, "scopes": sorted(set(body.scopes)), "token": tok,
            "note": "Store this token now; it cannot be shown again."}


@router.delete("/tokens/{tid}")
def revoke_token(tid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.revoke_api_token(p.user_id, tid):
        raise HTTPException(404, "token not found")
    return {"ok": True}
