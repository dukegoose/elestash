from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..deps import Principal, get_state, require
from ..reminders import parse_when, to_iso
from ..service import AppState
from .items import user_tz

router = APIRouter(prefix="/api/v1/reminders", tags=["reminders"])


class ReminderIn(BaseModel):
    title: str | None = Field(None, max_length=500)
    when: str | None = Field(None, description="plain language: 'tomorrow at 3pm', 'in 2 hours', 'next monday'")
    due_at: datetime | None = None
    item_id: int | None = None


def _due(state, uid, body: ReminderIn) -> str | None:
    if body.due_at:
        d = body.due_at if body.due_at.tzinfo else body.due_at.replace(tzinfo=UTC)
        return to_iso(d)
    if body.when:
        d = parse_when(body.when, tz=user_tz(state, uid))
        if not d:
            raise HTTPException(422, f"couldn't understand time '{body.when}'")
        return to_iso(d)
    return None


def _get(state, uid, rid):
    r = state.repo.get_reminder(uid, rid)
    if not r:
        raise HTTPException(404, "reminder not found")
    return r


@router.get("")
def list_reminders(when: str = "upcoming", p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    if when not in ("upcoming", "past"):
        raise HTTPException(422, "when must be upcoming or past")
    return {"reminders": state.repo.list_reminders(p.user_id, when == "upcoming")}


@router.post("", status_code=201)
def create(body: ReminderIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    due = _due(state, p.user_id, body)
    if not due:
        raise HTTPException(422, "provide 'when' or 'due_at'")
    title = body.title or ""
    if body.item_id:
        it = state.repo.get_item(p.user_id, body.item_id, full=False)
        if not it:
            raise HTTPException(404, "item not found")
        title = title or it["title"]
    if not title:
        raise HTTPException(422, "title or item_id required")
    return state.repo.get_reminder(p.user_id, state.repo.create_reminder(p.user_id, title, due, body.item_id))


@router.patch("/{rid}")
def update(rid: int, body: ReminderIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _get(state, p.user_id, rid)
    fields = {}
    if (due := _due(state, p.user_id, body)):
        fields.update(due_at=due, status="pending", delivered_at=None)  # rescheduling re-arms it
    if body.title:
        fields["title"] = body.title
    state.repo.update_reminder(p.user_id, rid, **fields)
    return state.repo.get_reminder(p.user_id, rid)


@router.post("/{rid}/complete")
def complete(rid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _get(state, p.user_id, rid)
    state.repo.update_reminder(p.user_id, rid, status="done")
    return state.repo.get_reminder(p.user_id, rid)


@router.post("/{rid}/dismiss")
def dismiss(rid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _get(state, p.user_id, rid)
    state.repo.update_reminder(p.user_id, rid, status="dismissed")
    return state.repo.get_reminder(p.user_id, rid)


@router.delete("/{rid}")
def delete(rid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.delete_reminder(p.user_id, rid):
        raise HTTPException(404, "reminder not found")
    return {"ok": True}
