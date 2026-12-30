import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import ai_client, security
from ..deps import Principal, get_state, require, require_admin, session_user
from ..reminders import CHANNELS
from ..service import (CONNECTOR_DEFAULTS, AppState, connector_config, new_extension_pairing_code, new_pairing_code, public_connector_config,
                       save_connector_config)

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


class PrefsIn(BaseModel):
    theme: str | None = None
    timezone: str | None = None
    preferences: dict | None = None
    default_reminder_time: str | None = None  # HH:MM in the user's timezone
    delivery_channels: list[str] | None = None  # ordered; first that works wins
    digest_enabled: bool | None = None
    digest_hour: int | None = None  # local hour 0-23
    digest_channel: str | None = None  # chat | email
    ocr_enabled: bool | None = None  # recognize text in this user's images


def _view(state, p: Principal):
    """Preferences are per user. Server-wide connector config is only included for the administrator."""
    out = {"theme": "system", "timezone": "UTC", "preferences": {}, "default_reminder_time": "09:00", "delivery_channels": None,
           "digest_enabled": False, "digest_hour": 8, "digest_channel": "chat", "ocr_enabled": True, **state.repo.prefs(p.user_id),
           "ai_enabled": bool(connector_config(state, "ai")["enabled"]),  # flags only; provider details stay admin-only
           "chat_enabled": {n: bool(connector_config(state, n)["enabled"]) for n in ("telegram", "slack")}}
    out.update(server_instance_id=state.repo.kv_get("server:instance_id"), offline_capture=True)
    if p.is_admin and p.via == "cookie":
        out["connectors"] = {n: public_connector_config(state, n) for n in CONNECTOR_DEFAULTS}
    return out


@router.get("")
def get_settings(p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    return _view(state, p)


@router.put("")
def put_settings(body: PrefsIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if body.theme is not None and body.theme not in ("system", "light", "dark"):
        raise HTTPException(422, "theme must be system, light or dark")
    if body.timezone:
        try:
            ZoneInfo(body.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(422, "unknown timezone")
    if body.default_reminder_time is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", body.default_reminder_time):
        raise HTTPException(422, "default_reminder_time must be HH:MM")
    if body.delivery_channels is not None and (len(set(body.delivery_channels)) != len(body.delivery_channels)
                                               or any(c not in CHANNELS for c in body.delivery_channels)):
        raise HTTPException(422, f"delivery_channels must be unique values from {', '.join(CHANNELS)}")
    if body.digest_hour is not None and not 0 <= body.digest_hour <= 23:
        raise HTTPException(422, "digest_hour must be 0-23")
    if body.digest_channel is not None and body.digest_channel not in ("chat", "email"):
        raise HTTPException(422, "digest_channel must be chat or email")
    if body.preferences is not None and len(json.dumps(body.preferences)) > 16 * 1024:
        raise HTTPException(422, "preferences too large (16 KB max)")
    cur = state.repo.prefs(p.user_id)
    was_on = cur.get("ocr_enabled", True)
    cur.update(body.model_dump(exclude_none=True))
    state.repo.set_prefs(p.user_id, cur)
    if state.worker and cur.get("ocr_enabled", True) and not was_on and state.settings.ocr_backfill:
        state.worker.submit_backfill(p.user_id)  # re-enabled: resume unfinished work
    return _view(state, p)


@router.put("/connectors/{name}")
def put_connector(name: str, body: dict, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    if name not in CONNECTOR_DEFAULTS:
        raise HTTPException(404, "unknown connector")
    for k, prefix in (("bot_token", "xoxb-"), ("app_token", "xapp-")):
        if name == "slack" and body.get(k) and not str(body[k]).startswith(prefix):
            raise HTTPException(422, f"Slack {k.replace('_', ' ')} should start with {prefix}")
    for k, lo, hi in (("port", 1, 65535), ("smtp_port", 1, 65535), ("poll_seconds", 30, 86400)):
        if k in body and body[k] not in (None, ""):
            v = body[k]
            if isinstance(v, bool) or not isinstance(v, (int, str)) or not str(v).strip().isdigit() or not lo <= int(v) <= hi:
                raise HTTPException(422, f"{k} must be an integer between {lo} and {hi}")
    if name == "ai" and body.get("base_url"):
        u = urlsplit(str(body["base_url"]).strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            raise HTTPException(422, "base_url must start with http:// or https:// and include a host")
    save_connector_config(state, name, body)  # secrets encrypted; empty secret keeps the stored one
    return public_connector_config(state, name)


@router.post("/test-ai")
def test_ai(p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    try:
        ai_client.chat(connector_config(state, "ai"), [{"role": "user", "content": "Reply with the single word: OK"}])
    except ai_client.AIError as e:
        raise HTTPException(502, str(e))
    return {"ok": True}


# ---- chat accounts: each user links their own Telegram / Slack account with a short-lived pairing code ----
@router.get("/linked-accounts")
def linked_accounts(p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    return {"accounts": state.repo.linked_accounts(p.user_id)}


@router.delete("/linked-accounts/{kind}/{external_id:path}")
def unlink_account(kind: str, external_id: str, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    if not state.repo.unlink_account(p.user_id, kind, external_id):
        raise HTTPException(404, "not linked")
    return {"ok": True}


@router.post("/pairing-code")
def pairing_code(p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    if state.limiter.blocked(f"pairgen:{p.user_id}"):
        raise HTTPException(429, "too many codes requested; wait a few minutes")
    state.limiter.fail(f"pairgen:{p.user_id}")  # counts every request: at most 5 new codes per 5 minutes
    code, expires_at = new_pairing_code(state, p.user_id)
    return {"code": code, "expires_at": expires_at}


class ExtPairIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = ["capture:write", "tags:read"]


@router.post("/extension-pairing-code")
def extension_pairing_code(body: ExtPairIn, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    scopes = sorted(set(body.scopes))
    if not scopes or set(scopes) - (security.SCOPES - {"admin"}):
        raise HTTPException(422, f"scopes must be a non-empty subset of {sorted(security.SCOPES - {'admin'})}")
    if state.limiter.blocked(f"extpairgen:{p.user_id}"):
        raise HTTPException(429, "too many codes requested; wait a few minutes")
    state.limiter.fail(f"extpairgen:{p.user_id}")  # counts every request: at most 5 new codes per 5 minutes
    code, expires_at = new_extension_pairing_code(state, p.user_id, body.name.strip(), scopes)
    return {"code": code, "expires_at": expires_at, "name": body.name.strip(), "scopes": scopes}
