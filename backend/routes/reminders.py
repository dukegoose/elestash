import json
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..deps import Principal, get_state, require
from ..reminders import (CHANNELS, default_time, next_occurrence, parse_recurrence, parse_when_ex, to_iso,
                         valid_recurrence)
from ..service import AppState
from .items import user_tz

router = APIRouter(prefix="/api/v1/reminders", tags=["reminders"])


class ReminderIn(BaseModel):
    title: str | None = Field(None, max_length=500)
    when: str | None = Field(None, description="plain language: 'tomorrow at 3pm', 'in 2 hours', 'next monday'")
    due_at: datetime | None = None
    item_id: int | None = None
    recurrence: dict | None = Field(None, description="{freq: daily|weekdays|weekly|monthly, days: [0-6], day: 1-31}")
    channels: list[str] | None = Field(None, max_length=5, description="override delivery channels for this reminder")


def _due(state, uid, body: ReminderIn):
    """-> (due_at iso | None, recurrence rule | None, time-of-day came from the default?)"""
    tz, prefs = user_tz(state, uid), state.repo.prefs(uid)
    dt = default_time(prefs)
    try:
        rule = valid_recurrence(body.recurrence) if body.recurrence else (parse_recurrence(body.when) if body.when else None)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if body.due_at:
        d = body.due_at if body.due_at.tzinfo else body.due_at.replace(tzinfo=UTC)
        return to_iso(d), rule, False
    if rule:
        from ..reminders import _clock
        clock = _clock((body.when or "").lower())
        now = datetime.now(UTC)
        return to_iso(next_occurrence(rule, now, tz, now, clock or dt)), rule, clock is None
    if body.when:
        d, defaulted = parse_when_ex(body.when, tz=tz, default=dt)
        if not d:
            raise HTTPException(422, f"couldn't understand time '{body.when}'")
        return to_iso(d), None, defaulted
    return None, None, False


def _channels(body: ReminderIn) -> str | None:
    if body.channels is None:
        return None
    if any(c not in CHANNELS for c in body.channels):
        raise HTTPException(422, f"channels must be from {', '.join(CHANNELS)}")
    return json.dumps(body.channels)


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
    due, rule, defaulted = _due(state, p.user_id, body)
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
    rid = state.repo.create_reminder(p.user_id, title, due, body.item_id, json.dumps(rule) if rule else None, _channels(body))
    return {**state.repo.get_reminder(p.user_id, rid), "time_defaulted": defaulted}  # lets the UI confirm the time used


@router.patch("/{rid}")
def update(rid: int, body: ReminderIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    _get(state, p.user_id, rid)
    fields = {}
    due, rule, _ = _due(state, p.user_id, body)
    if due:
        fields.update(due_at=due, status="pending", delivered_at=None)  # rescheduling re-arms it
        fields["recurrence"] = json.dumps(rule) if rule else None
    if body.channels is not None:
        fields["channels"] = _channels(body)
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
