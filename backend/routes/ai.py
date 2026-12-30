from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import ai_client, search
from ..deps import Principal, get_state, require
from ..service import AppState, connector_config

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    limit: int = Field(8, ge=1, le=20)


@router.post("/ask")
def ask(body: Ask, p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    key = f"ai:{p.user_id}"
    if state.ai_limiter.blocked(key):
        raise HTTPException(429, "too many AI requests; try again later")
    state.ai_limiter.fail(key)  # counts every call
    cfg = connector_config(state, "ai")
    if not cfg["enabled"]:
        raise HTTPException(400, "AI is disabled. Enable it in Settings first.")
    # only the caller's own items; local_only items are excluded at retrieval time (and again in build_context)
    ids = search.hybrid_search(state.repo, state.embedder, p.user_id, body.question, {"exclude_local_only": True}, body.limit)
    try:
        return ai_client.ask(state.repo, p.user_id, cfg, body.question, state.repo.items_by_ids(p.user_id, ids, full=True))
    except ai_client.AIError as e:
        raise HTTPException(502, str(e))
