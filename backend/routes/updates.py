from fastapi import APIRouter, Depends

from .. import updates
from ..deps import Principal, get_state, require_admin
from ..service import AppState

router = APIRouter(prefix="/api/v1/update", tags=["update"])


@router.get("")
def update_status(p: Principal = Depends(require_admin), state: AppState = Depends(get_state)):
    """Cached result only: reading this never makes a network request. Administrator browser session only (not tokens)."""
    return updates.status(state)
