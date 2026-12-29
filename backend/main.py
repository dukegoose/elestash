import asyncio
import contextlib
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from starlette.middleware.base import BaseHTTPMiddleware

from . import __version__, security
from .config import Settings
from .connectors.imap_intake import ImapConnector
from .connectors.slack_bot import SlackConnector
from .connectors.telegram_bot import TelegramConnector
from .db import Repo
from .media import Transcriber
from .reminders import scheduler_loop
from .routes import ai, auth, extension, health, items, push, reminders, settings, tags, updates, users
from .search import Embedder
from .service import AppState
from .updates import update_loop
from .worker import Worker

DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: http: data: blob:; "
       "media-src 'self' blob:; frame-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'")


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        r = await call_next(request)
        r.headers.setdefault("X-Content-Type-Options", "nosniff")
        r.headers.setdefault("X-Frame-Options", "DENY")
        r.headers.setdefault("Referrer-Policy", "same-origin")
        r.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self), payment=(), usb=()")
        if request.url.path not in ("/api/docs", "/api/openapi.json"):
            r.headers.setdefault("Content-Security-Policy", CSP)
        if request.url.path.startswith("/api/"):  # per-user data must never sit in a shared browser/proxy cache
            r.headers["Cache-Control"] = "private, no-store"
        return r


def create_app(settings_: Settings | None = None, embedder=None, transcriber=None) -> FastAPI:
    cfg = (settings_ or Settings()).prepare()
    state = AppState(settings=cfg, repo=Repo(cfg.db_path),
                     embedder=embedder or Embedder(cfg.embed_model, cfg.model_dir),
                     transcriber=transcriber or Transcriber(cfg.whisper_model, cfg.model_dir / "whisper"),
                     fernet=security.make_fernet(cfg.secret_key))
    state.worker = None

    @contextlib.asynccontextmanager
    async def lifespan(app):
        tasks = []
        if not cfg.disable_background:
            state.worker = Worker(state)
            await state.worker.start()
            state.connectors = {"telegram": TelegramConnector(state), "slack": SlackConnector(state), "imap": ImapConnector(state)}
            for c in state.connectors.values():
                await c.start()
            tasks.append(asyncio.create_task(scheduler_loop(state)))
            if cfg.update_check:
                tasks.append(asyncio.create_task(update_loop(state)))
        yield
        for c in state.connectors.values():
            await c.stop()
        if state.worker:
            await state.worker.stop()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        state.worker = None
        state.repo.close()

    docs = cfg.enable_api_docs or None  # None disables the endpoint
    app = FastAPI(title="Elestash", version=__version__, lifespan=lifespan, docs_url=docs and "/api/docs", openapi_url=docs and "/api/openapi.json",
                  redoc_url=None, swagger_ui_oauth2_redirect_url=None)
    app.state.cap = state
    app.add_middleware(SecurityHeaders)
    for m in (health, auth, extension, users, items, tags, reminders, settings, ai, push, updates):
        app.include_router(m.router)

    if (DIST / "index.html").is_file():
        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith(("api/", "health")):
                raise HTTPException(404)
            f = (DIST / path).resolve()
            if path and f.is_file() and DIST.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(DIST / "index.html")
    return app


def run():
    import uvicorn
    s = Settings()
    # proxy_headers off: uvicorn would rewrite request.client for 127.0.0.1; only ELESTASH_TRUSTED_PROXIES decides trust.
    uvicorn.run(create_app(s), host=s.host, port=s.port, proxy_headers=False)


if __name__ == "__main__":
    run()
