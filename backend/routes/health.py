from fastapi import APIRouter, Request

from .. import __version__

router = APIRouter()


@router.get("/health")
def health(request: Request):
    s = request.app.state.cap
    return {"status": "ok", "version": __version__, "counts": s.repo.counts(),
            "models": {"embedding": {"name": s.settings.embed_model, "loaded": s.embedder.ready},
                       "whisper": {"name": s.settings.whisper_model, "loaded": s.transcriber.ready}}}
