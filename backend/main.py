import asyncio
import contextlib
import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders

from . import __version__, media, security
from .config import Settings
from .connectors.imap_intake import ImapConnector
from .connectors.slack_bot import SlackConnector
from .connectors.telegram_bot import TelegramConnector
from .db import Repo
from .deps import is_https
from .media import Transcriber
from .reminders import scheduler_loop
from .routes import ai, auth, export, extension, health, items, push, reminders, settings, tags, updates, usage, users
from .search import Embedder
from .service import PAIR_ALPHABET, AppState
from .updates import update_loop
from .worker import Worker

DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: http: data: blob:; "
       "media-src 'self' blob:; frame-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'")


class _TooLarge(BaseException):  # BaseException so routes that catch Exception while parsing cannot swallow it
    pass


class SecurityHeaders:
    """Pure-ASGI: security headers, plus a hard request-body cap that also covers chunked uploads."""

    def __init__(self, app, cfg):
        self.app, self.cfg = app, cfg
        self.limit = (cfg.max_upload_mb + 5) * 1024 * 1024

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, started = scope["path"], False
        hsts = self.cfg.cookie_secure or is_https(scope, self.cfg)

        async def send_h(msg):
            nonlocal started
            if msg["type"] == "http.response.start":
                started = True
                h = MutableHeaders(scope=msg)
                h.setdefault("X-Content-Type-Options", "nosniff")
                h.setdefault("X-Frame-Options", "DENY")
                h.setdefault("Referrer-Policy", "same-origin")
                h.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self), payment=(), usb=()")
                if path not in ("/api/docs", "/api/openapi.json"):
                    h.setdefault("Content-Security-Policy", CSP)
                if path.startswith("/api/"):  # per-user data must never sit in a shared browser/proxy cache
                    h["Cache-Control"] = "private, no-store"
                if hsts:
                    h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            await send(msg)

        seen = 0

        async def recv():
            nonlocal seen
            m = await receive()
            if m["type"] == "http.request":
                seen += len(m.get("body", b""))
                if seen > self.limit:
                    raise _TooLarge
            return m

        try:
            clen = int(Headers(scope=scope).get("content-length") or 0)
        except ValueError:
            clen = 0  # the route reports malformed lengths
        try:
            if clen > self.limit:
                raise _TooLarge
            await self.app(scope, recv, send_h)
        except _TooLarge:
            if started:
                raise
            await JSONResponse({"detail": "request body too large"}, status_code=413)(scope, receive, send_h)


def create_app(settings_: Settings | None = None, embedder=None, transcriber=None) -> FastAPI:
    cfg = (settings_ or Settings()).prepare()
    state = AppState(settings=cfg, repo=Repo(cfg.db_path),
                     embedder=embedder or Embedder(cfg.embed_model, cfg.model_dir),
                     transcriber=transcriber or Transcriber(cfg.whisper_model, cfg.model_dir / "whisper"),
                     fernet=security.make_fernet(cfg.secret_key))
    state.worker = None
    state.ocr_ready = cfg.ocr and media.check_ocr(cfg.ocr_langs)  # raises on a missing language
    export.clean_exports_dir(cfg)
    if state.repo.user_count() == 0:  # existing installs get no code
        if cfg.setup_code:
            if not 12 <= len(cfg.setup_code) <= 256:
                raise ValueError("ELESTASH_SETUP_CODE must be 12 to 256 characters (or leave it empty to generate a code)")
            state.setup_code = cfg.setup_code
        else:
            state.setup_code, state.setup_code_generated = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(16)), True

    @contextlib.asynccontextmanager
    async def lifespan(app):
        tasks = []
        if state.setup_code and state.setup_code_generated:
            c = state.setup_code
            print(f"Elestash setup code: {'-'.join(c[i:i + 4] for i in range(0, 16, 4))}\n"
                  "Enter it on the setup screen to create the administrator account. A new code is generated if Elestash restarts before setup finishes.", flush=True)
        elif state.setup_code:
            print("Elestash setup code: using ELESTASH_SETUP_CODE. Enter it on the setup screen to create the administrator account.", flush=True)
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
    app.add_middleware(SecurityHeaders, cfg=cfg)
    for m in (health, auth, export, extension, users, items, tags, reminders, settings, ai, push, updates, usage):
        app.include_router(m.router)

    if (DIST / "index.html").is_file():
        NO_CACHE = {"/", "/index.html", "/sw.js", "/manifest.webmanifest", "/theme.js"}

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith(("api/", "health")):
                raise HTTPException(404)
            f = (DIST / path).resolve()
            if path and f.is_file() and DIST.resolve() in f.parents:
                if path.startswith("assets/"):  # hashed file names never change
                    return FileResponse(f, headers={"Cache-Control": "public, max-age=31536000, immutable"})
                if f"/{path}" in NO_CACHE:
                    return FileResponse(f, headers={"Cache-Control": "no-cache"},
                                        **({"media_type": "application/manifest+json"} if path == "manifest.webmanifest" else {}))
                return FileResponse(f)
            if path.startswith("assets/"):  # never answer a missing bundle with the HTML page
                raise HTTPException(404)
            return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})
    return app


def run():
    import uvicorn
    s = Settings()
    # proxy_headers off: uvicorn would rewrite request.client for 127.0.0.1; only ELESTASH_TRUSTED_PROXIES decides trust.
    uvicorn.run(create_app(s), host=s.host, port=s.port, proxy_headers=False)


if __name__ == "__main__":
    run()
