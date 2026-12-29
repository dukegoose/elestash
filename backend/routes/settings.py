from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import ai_client
from ..deps import Principal, get_state, require, require_admin
from ..service import CONNECTOR_DEFAULTS, AppState, connector_config, public_connector_config, save_connector_config

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


class PrefsIn(BaseModel):
    theme: str | None = None
    timezone: str | None = None
    preferences: dict | None = None


def _view(state, p: Principal):
    """Preferences are per user. Server-wide connector config is only included for the administrator."""
    out = {"theme": "system", "timezone": "UTC", "preferences": {}, **state.repo.prefs(p.user_id),
           "ai_enabled": bool(connector_config(state, "ai")["enabled"])}  # a flag only; provider details stay admin-only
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
    cur = state.repo.prefs(p.user_id)
    cur.update(body.model_dump(exclude_none=True))
    state.repo.set_prefs(p.user_id, cur)
    return _view(state, p)


@router.put("/connectors/{name}")
def put_connector(name: str, body: dict, p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    if name not in CONNECTOR_DEFAULTS:
        raise HTTPException(404, "unknown connector")
    save_connector_config(state, name, body)  # secrets encrypted; empty secret keeps the stored one
    return public_connector_config(state, name)


@router.post("/test-ai")
def test_ai(p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    try:
        ai_client.chat(connector_config(state, "ai"), [{"role": "user", "content": "Reply with the single word: OK"}])
    except ai_client.AIError as e:
        raise HTTPException(502, str(e))
    return {"ok": True}
