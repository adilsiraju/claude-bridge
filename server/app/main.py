"""The bridge HTTP server. Run with: python -m server.app.main"""

import logging
import sqlite3
import sys
import time
from logging.handlers import RotatingFileHandler

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import __version__
from .auth import resolve_token
from .config import Settings, load_settings
from .database import init_db
from .routes import context, health, messages, status, tasks

MAX_BODY_BYTES = 512 * 1024
log = logging.getLogger("bridge")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    init_db(settings.db_path)
    app = FastAPI(title="claude-bridge", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False)
    app.state.settings = settings

    @app.middleware("http")
    async def limit_and_log(request: Request, call_next):
        started = time.perf_counter()
        length = request.headers.get("content-length")
        agent = await run_in_threadpool(
            resolve_token, settings.db_path, request.headers.get("authorization", "")
        )
        request.state.agent = agent
        if agent is None:
            response = JSONResponse(
                {"detail": "Missing or invalid token"}, 401, {"WWW-Authenticate": "Bearer"}
            )
        elif "transfer-encoding" in request.headers:
            response = JSONResponse({"detail": "Content-Length required"}, 411)
        elif length and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
            response = JSONResponse({"detail": "Request body too large"}, 413)
        else:
            response = await call_next(request)
        # Path only: never headers, query strings or bodies. Escaped, as it is caller input.
        path = request.url.path[:200].encode("unicode_escape").decode()
        log.info(
            "%s %s -> %s agent=%s %.0fms", request.method, path, response.status_code,
            agent.id if agent else "-", (time.perf_counter() - started) * 1000,
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        # The default handler echoes the input back, which could repeat a secret.
        detail = [
            {"field": ".".join(str(p) for p in e["loc"]), "error": e["msg"]} for e in error.errors()
        ]
        return JSONResponse({"detail": detail}, 422)

    @app.exception_handler(sqlite3.OperationalError)
    async def database_busy(request: Request, error: sqlite3.OperationalError):
        log.warning("database error: %s", error)
        return JSONResponse({"detail": "Database busy, try again"}, 503)

    for module in (health, messages, context, tasks, status):
        app.include_router(module.router)
    return app


def configure_logging(settings: Settings) -> None:
    if settings.log_path:
        settings.log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            settings.log_path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
    else:
        handler = logging.StreamHandler(sys.stderr)
    logging.basicConfig(
        level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    if settings.host in ("0.0.0.0", "::", ""):
        log.error("Refusing to listen on all interfaces. Use 127.0.0.1 with 'tailscale serve'.")
        raise SystemExit(2)
    log.info("claude-bridge %s on %s:%s db=%s", __version__, settings.host, settings.port,
             settings.db_path)
    try:
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port,
                    log_config=None, access_log=False, server_header=False)
    except Exception:
        log.exception("Server stopped with an error")
        raise


if __name__ == "__main__":
    main()
