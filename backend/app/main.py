from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware

from . import bootstrap, settings_store
from .config import APP_VERSION, config
from .db import session_scope
from .live import hub
from .routers import admin_accounts, admin_directory, admin_ops, auth, ingest, recall, scanner, token
from .services import maintenance, transcription
from .services.mcp_server import MCPGate, mcp

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("open_p25")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(bootstrap.run_migrations)
    await asyncio.to_thread(bootstrap.seed)
    hub.bind_loop(asyncio.get_running_loop())
    tasks = [
        asyncio.create_task(transcription.worker(), name="transcription"),
        asyncio.create_task(maintenance.scheduler(), name="scheduler"),
    ]
    log.info("Open-P25 %s started; data dir %s", APP_VERSION, config.data_dir)
    async with mcp.session_manager.run():
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        if request.url.path.startswith("/api/") and "Cache-Control" not in h:
            h["Cache-Control"] = "no-store"
        return response


def create_app() -> FastAPI:
    app = FastAPI(title="Open-P25", version=APP_VERSION, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json")
    app.add_middleware(SecurityHeaders)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc", []) if x != "body")
        return JSONResponse({"detail": f"{loc}: {first.get('msg', 'invalid input')}".strip(": ")}, status_code=422)

    for r in (auth.router, scanner.router, recall.router, ingest.router, admin_accounts.router,
              admin_directory.router, admin_ops.router, token.router):
        app.include_router(r)

    @app.get("/api/health")
    def health() -> dict:
        try:
            with session_scope() as db:
                db.execute(__import__("sqlalchemy").text("SELECT 1"))
            return {"status": "ok", "version": APP_VERSION}
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"status": "error", "detail": str(exc)}, status_code=503)

    @app.get("/manifest.webmanifest")
    def manifest() -> JSONResponse:
        name = settings_store.get("app.display_name")
        return JSONResponse(
            {
                "name": name,
                "short_name": name[:12],
                "start_url": "/",
                "scope": "/",
                "display": "standalone",
                "background_color": "#1f2329",
                "theme_color": "#1f2329",
                "icons": [
                    {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                    {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                    {"src": "/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
                ],
            },
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    static = config.static_dir
    if static and static.is_dir():
        index = static / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            candidate = (static / path).resolve()
            if path and candidate.is_file() and static.resolve() in candidate.parents:
                headers = {}
                if path.startswith("assets/"):
                    headers["Cache-Control"] = "public, max-age=31536000, immutable"
                elif path in ("sw.js",):
                    headers["Cache-Control"] = "no-cache"
                return FileResponse(candidate, headers=headers)
            html = index.read_text().replace(
                "<title>Open-P25</title>", f"<title>{_html_escape(settings_store.get('app.display_name'))}</title>"
            )
            return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})

    return app


def _html_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


fastapi_app = create_app()
app = MCPGate(fastapi_app)
