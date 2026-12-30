import os
import stat

from fastapi import APIRouter, Depends, Response

from ..deps import Principal, get_state, require
from ..service import AppState

router = APIRouter(prefix="/api/v1/usage", tags=["usage"])


def _size(d, name) -> int:
    """Byte size of a stored preview; a name that is not a plain filename, a missing file, a symlink or a non-regular file counts 0."""
    if not name or name in (".", "..") or name != os.path.basename(name) or "\\" in name:
        return 0
    try:
        st = os.lstat(d / name)
    except OSError:
        return 0
    return st.st_size if stat.S_ISREG(st.st_mode) else 0


@router.get("")
def usage(response: Response, p: Principal = Depends(require("read")), state: AppState = Depends(get_state)):
    """The caller's own stash count and approximate storage. Computed fresh; the lock is released before previews are stat'ed."""
    response.headers["Cache-Control"] = "no-store"
    u = state.repo.usage_rows(p.user_id)
    d = state.settings.preview_dir
    pv = [(_size(d, f), t) for f, t in u["previews"]]
    preview, preview_trash = sum(s for s, _ in pv), sum(s for s, t in pv if t)
    total = u["files"] + preview + u["text"] + u["embedding"]
    return {"stashes": u["stashes"], "archived": u["archived"], "trash": u["trash"], "total_bytes": total, "files_bytes": u["files"],
            "preview_bytes": preview, "text_bytes": u["text"], "embedding_bytes": u["embedding"],
            "trash_bytes": u["files_trash"] + preview_trash + u["text_trash"] + u["embedding_trash"]}
