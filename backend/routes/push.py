from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from .. import webpush
from ..deps import Principal, get_state, session_user
from ..service import AppState

router = APIRouter(prefix="/api/v1/push", tags=["push"])


class Keys(BaseModel):
    p256dh: str
    auth: str


class SubIn(BaseModel):
    endpoint: str
    keys: Keys


@router.get("/vapid")
def vapid(p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    return {"key": webpush.public_key(state)}


@router.get("/subscriptions")
def list_subs(p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    return {"subscriptions": [{"id": s["id"], "host": urlsplit(s["endpoint"]).hostname, "user_agent": s["user_agent"], "created_at": s["created_at"]}
                              for s in state.repo.list_push_subs(p.user_id)]}


@router.post("/subscriptions", status_code=201)
def subscribe(body: SubIn, p: Principal = Depends(session_user), state: AppState = Depends(get_state), user_agent: str = Header("")):
    try:
        webpush.validate_subscription(body.endpoint, body.keys.p256dh, body.keys.auth)
    except ValueError as e:
        raise HTTPException(422, str(e))
    owner = state.repo.push_owner(body.endpoint)
    if owner is not None and owner != p.user_id:
        raise HTTPException(409, "endpoint already registered")
    if owner == p.user_id:  # re-subscribe from the same browser: refresh keys
        state.repo.x("DELETE FROM push_subscriptions WHERE endpoint=? AND user_id=?", body.endpoint, p.user_id)
    if len(state.repo.list_push_subs(p.user_id)) >= webpush.MAX_SUBS:
        raise HTTPException(422, f"at most {webpush.MAX_SUBS} devices")
    return {"id": state.repo.add_push_sub(p.user_id, body.endpoint, body.keys.p256dh, body.keys.auth, user_agent)}


@router.delete("/subscriptions/{sid}")
def unsubscribe(sid: int, p: Principal = Depends(session_user), state: AppState = Depends(get_state)):
    if not state.repo.delete_push_sub(p.user_id, sid):
        raise HTTPException(404, "not found")
    return {"ok": True}
