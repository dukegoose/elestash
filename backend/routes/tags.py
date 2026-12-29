from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..deps import Principal, get_state, require
from ..db import UNSET
from ..service import AppState

router = APIRouter(prefix="/api/v1/tags", tags=["tags"])
COLOR = r"^#[0-9a-fA-F]{6}$"


class TagIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    color: str | None = Field(None, pattern=COLOR)
    parent_id: int | None = None  # send null to un-nest
    hidden: bool | None = None


def _wrap(fn, *a):
    try:
        return fn(*a)
    except KeyError:
        raise HTTPException(409, "tag already exists")
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("")
def list_tags(p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    return {"tags": state.repo.list_tags(p.user_id)}


@router.post("", status_code=201)
def create_tag(body: TagIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not body.name:
        raise HTTPException(422, "name required")
    return _wrap(state.repo.create_tag, p.user_id, body.name, body.color)


@router.patch("/{tid}")
def update_tag(tid: int, body: TagIn, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    t = _wrap(state.repo.update_tag, p.user_id, tid, body.name, body.color,
              body.parent_id if "parent_id" in body.model_fields_set else UNSET, body.hidden)
    if not t:
        raise HTTPException(404, "tag not found")
    return t


@router.delete("/{tid}")
def delete_tag(tid: int, p: Principal = Depends(require("admin")), state: AppState = Depends(get_state)):
    if not state.repo.delete_tag(p.user_id, tid):  # items stay; only the label is removed
        raise HTTPException(404, "tag not found")
    return {"ok": True}
