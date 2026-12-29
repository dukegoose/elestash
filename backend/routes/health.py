from fastapi import APIRouter, Request

from .. import __version__
from ..service import EXT_API_VERSION

router = APIRouter()


@router.get("/health")
def health(request: Request):
    s = request.app.state.cap
    return {"status": "ok", "version": __version__, "extension_api_version": EXT_API_VERSION,  # public: no user data or counts
            "models": {"embedding": {"name": s.settings.embed_model, "loaded": s.embedder.ready},
                       "whisper": {"name": s.settings.whisper_model, "loaded": s.transcriber.ready}}}
