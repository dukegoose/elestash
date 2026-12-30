import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import security, totp
from ..db import now_iso
from ..deps import Principal, check_origin, client_ip, get_state, is_https, principal, require, session_user
from ..service import AppState
from .export import verify_credentials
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


def _login(state: AppState, resp: Response, uid: int, request: Request):
    tok = security.new_token("sess")
    exp = (datetime.now(UTC) + timedelta(seconds=security.SESSION_TTL)).isoformat(timespec="seconds")
    state.repo.create_session(security.hash_token(tok), uid, exp)
    resp.set_cookie(security.SESSION_COOKIE, tok, max_age=security.SESSION_TTL, httponly=True, samesite="lax",
                    secure=state.settings.cookie_secure or is_https(request, state.settings), path="/")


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
    if state.repo.user_count() > 0:
        raise HTTPException(409, "setup already completed")
    pw = security.hash_password(body.password)  # outside the DB lock; re-checked below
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
        uid = state.repo.create_user(body.username.strip(), pw, admin=True)  # first account = administrator
        state.setup_code = None  # one use; kept if create_user raised
    _login(state, resp, uid, request)
    return {"id": uid, "username": body.username.strip()}


@router.post("/login")
def login(body: Creds, request: Request, resp: Response, state: AppState = Depends(get_state)):
    check_origin(request)
    ip = security.rate_limit_ip(client_ip(request, state.settings))
    keys = [f"ip:{ip}", f"user:{body.username.strip().lower()}"]
    if any(state.limiter.blocked(k) for k in keys):
        raise HTTPException(429, "too many failed attempts; try again later")
    for k in keys:  # count first so parallel requests cannot race past the limit
        state.limiter.fail(k)
    u = state.repo.get_user_by_name(body.username.strip())
    ok = security.verify_password(u["password_hash"] if u else _DUMMY, body.password)
    if not (u and ok) or u["disabled"]:  # same answer for disabled accounts: no account probing
        raise HTTPException(401, "invalid credentials")
    state.limiter.reset(keys[1])
    state.limiter.refund(keys[0])  # only our own attempt: a full reset would let valid logins erase a stuffing attacker's count
    if state.repo.get_user(u["id"])["totp_enabled"]:  # no session until the second factor is proven
        tok = secrets.token_urlsafe(32)
        state.repo.create_challenge(security.hash_token(tok), u["id"], totp.expires(timedelta(minutes=5)))
        return {"totp_required": True, "challenge": tok}
    _login(state, resp, u["id"], request)
    return {"id": u["id"], "username": u["username"]}


class ChallengeIn(BaseModel):
    challenge: str = Field(min_length=1, max_length=256)
    code: str = Field(min_length=1, max_length=64)


@router.post("/login/totp")
def login_totp(body: ChallengeIn, request: Request, resp: Response, state: AppState = Depends(get_state)):
    check_origin(request)
    r, ip = state.repo, client_ip(request, state.settings)
    h = security.hash_token(body.challenge)
    ch = r.get_challenge(h)
    if not ch:
        state.limiter.fail(f"totp2ip:{ip}")
        raise HTTPException(401, "this sign-in expired; enter your password again")
    keys = [f"totp2ip:{ip}", f"totp2:{ch['user_id']}"]
    if any(state.limiter.blocked(k) for k in keys):
        raise HTTPException(429, "too many failed attempts; try again later")
    if not r.challenge_attempt(h):  # reserves one of 5 tries up front
        r.delete_challenge(h)
        raise HTTPException(401, "too many wrong codes; enter your password again")
    u = r.get_user(ch["user_id"])
    if not u or u["disabled"] or not u["totp_enabled"]:
        r.delete_challenge(h)
        raise HTTPException(401, "this sign-in expired; enter your password again")
    if not totp.verify_second_factor(r, state.settings.secret_key, state.fernet, u["id"], body.code):
        for k in keys:
            state.limiter.fail(k)
        r.prune_challenge(h)
        raise HTTPException(401, "the code is incorrect or was already used")
    if not r.delete_challenge(h):  # single use, even under parallel requests
        raise HTTPException(401, "this sign-in expired; enter your password again")
    state.limiter.reset(keys[1])
    _login(state, resp, u["id"], request)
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


class AccountDelete(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    username: str = Field(min_length=1, max_length=64)
    totp_code: str = Field(default="", max_length=64)


@router.delete("/account")
def delete_account(body: AccountDelete, request: Request, resp: Response, p: Principal = Depends(session_user),
                   state: AppState = Depends(get_state)):
    check_origin(request)
    if p.is_admin:
        raise HTTPException(403, "Administrator accounts cannot delete themselves in this release.")
    if body.username != state.repo.get_user(p.user_id)["username"]:
        raise HTTPException(400, "the username you typed does not match this account")
    verify_credentials(state, request, p, body.password, body.totp_code, scope="delacct")
    state.remove_user(p.user_id)
    resp.delete_cookie(security.SESSION_COOKIE, path="/")
    resp.delete_cookie(security.LEGACY_SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(p: Principal = Depends(principal), state: AppState = Depends(get_state)):
    return {**state.repo.get_user(p.user_id), "scopes": sorted(p.scopes), "via": p.via,
            "mappings": state.repo.mappings(p.user_id),
            "server_instance_id": state.repo.kv_get("server:instance_id"), "offline_capture": True}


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
    _login(state, resp, p.user_id, request)
    return {"ok": True}


class PwIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=64)


class PwCodeIn(PwIn, CodeIn):
    pass


@router.post("/totp/setup")
def totp_setup(body: PwIn, request: Request, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    if state.repo.get_user(p.user_id)["totp_enabled"]:
        raise HTTPException(409, "two-factor sign-in is already on")
    verify_credentials(state, request, p, body.password, scope="totp", second_factor=False)
    secret = totp.new_secret()
    state.repo.totp_begin(p.user_id, security.encrypt(state.fernet, secret), totp.expires(totp.PENDING_TTL))
    return {"secret": secret, "otpauth_url": totp.otpauth_url(state.repo.get_user(p.user_id)["username"], secret)}


@router.post("/totp/confirm")
def totp_confirm(body: CodeIn, request: Request, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    key = f"totp:{p.user_id}"
    if state.limiter.blocked(key):
        raise HTTPException(429, "too many failed attempts; try again later")
    row = state.repo.totp_row(p.user_id)
    if not row or row["enabled"] or not row["pending_expires_at"] or row["pending_expires_at"] < now_iso():
        raise HTTPException(409, "set-up expired; start again")
    code = body.code.strip().replace(" ", "")
    step = totp.match_step(security.decrypt(state.fernet, row["secret_enc"]), code) if code.isdigit() and len(code) == 6 else None
    if step is None:
        state.limiter.fail(key)
        raise HTTPException(403, "that code is not right; check the time on your phone and try again")
    codes = totp.new_recovery_codes()
    c = security.session_cookie(request)
    if not state.repo.totp_enable(p.user_id, step, [totp.recovery_hash(state.settings.secret_key, x) for x in codes],
                                  keep_session=security.hash_token(c) if c else None):
        raise HTTPException(409, "two-factor sign-in is already on")
    state.limiter.reset(key)
    return {"enabled": True, "recovery_codes": codes}


def _enabled_with_code(body: PwCodeIn, request, p, state):
    if not state.repo.get_user(p.user_id)["totp_enabled"]:
        raise HTTPException(409, "two-factor sign-in is not on")
    verify_credentials(state, request, p, body.password, body.code, scope="totp")


@router.post("/totp/disable")
def totp_disable(body: PwCodeIn, request: Request, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    _enabled_with_code(body, request, p, state)
    state.repo.totp_reset(p.user_id)
    return {"enabled": False}


@router.post("/totp/recovery-codes")
def totp_recovery_codes(body: PwCodeIn, request: Request, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    _enabled_with_code(body, request, p, state)
    codes = totp.new_recovery_codes()
    state.repo.set_recovery(p.user_id, [totp.recovery_hash(state.settings.secret_key, x) for x in codes])
    return {"recovery_codes": codes}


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
