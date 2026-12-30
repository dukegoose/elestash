"""User management: administrator only. Nothing here reads or lists anyone's library."""
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import security
from ..deps import Principal, get_state, require_admin
from ..service import AppState

router = APIRouter(prefix="/api/v1/users", tags=["users"])
NAME_RE = re.compile(r"[\w.@-]{1,64}")


class NewUser(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class Password(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class Mappings(BaseModel):
    telegram: list[str] | None = Field(None, max_length=20)
    email: list[str] | None = Field(None, max_length=20)


def _check_pw(pw):
    if len(pw) < 10:
        raise HTTPException(422, "password must be at least 10 characters")


def _target(state, uid, *, allow_admin=False):
    u = state.repo.get_user(uid)
    if not u:
        raise HTTPException(404, "user not found")
    if u["is_admin"] and not allow_admin:
        raise HTTPException(409, "the administrator account cannot be changed this way")
    return u


@router.get("")
def list_users(p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    return {"users": state.repo.list_users()}


@router.post("", status_code=201)
def create_user(body: NewUser, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    name = body.username.strip()
    if not NAME_RE.fullmatch(name):
        raise HTTPException(422, "username may use letters, numbers and . _ @ - only")
    _check_pw(body.password)
    pw = security.hash_password(body.password)  # ~100 ms Argon2id: keep it out of the DB lock
    with state.repo.lock:
        if state.repo.get_user_by_name(name):
            raise HTTPException(409, "username already taken")
        uid = state.repo.create_user(name, pw)
    return state.repo.get_user(uid)


@router.post("/{uid}/disable")
def disable(uid: int, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    _target(state, uid)
    state.repo.set_disabled(uid, True)  # also ends sessions and revokes API tokens
    return state.repo.get_user(uid)


@router.post("/{uid}/enable")
def enable(uid: int, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    _target(state, uid)
    state.repo.set_disabled(uid, False)
    return state.repo.get_user(uid)


@router.post("/{uid}/password")
def reset_password(uid: int, body: Password, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    _target(state, uid)  # administrators change their own password via /auth/password
    _check_pw(body.password)
    state.repo.reset_password(uid, security.hash_password(body.password))  # ends sessions, revokes API tokens
    return {"ok": True}


@router.post("/{uid}/reset-totp")
def reset_totp(uid: int, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    _target(state, uid)  # the administrator uses the local command: python -m backend.reset_totp <username>
    state.repo.totp_reset(uid, end_sessions=True)
    return state.repo.get_user(uid)


@router.delete("/{uid}")
def remove(uid: int, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    _target(state, uid)
    state.remove_user(uid)  # library, files, tags, reminders, tokens, mappings
    return {"ok": True}


@router.put("/{uid}/mappings")
def set_mappings(uid: int, body: Mappings, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    _target(state, uid, allow_admin=True)
    tg = None
    if body.telegram is not None:
        tg = [t.strip() for t in body.telegram if t.strip()]
        if not all(re.fullmatch(r"\d{1,20}", t) for t in tg):
            raise HTTPException(422, "Telegram user IDs are numbers")
    em = None
    if body.email is not None:
        em = [e.strip().lower() for e in body.email if e.strip()]
        if not all(re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", e) for e in em):
            raise HTTPException(422, "invalid email address")
    try:
        with state.repo.tx():  # both lists or neither
            for kind, ids in (("telegram", tg), ("email", em)):
                if ids is not None:
                    state.repo.set_mappings(uid, kind, ids)
    except KeyError as e:
        raise HTTPException(409, f"{e.args[0]} is already linked to another user")
    return {"mappings": state.repo.mappings(uid)}
