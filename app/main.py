"""HTTP API and static dashboard for ReliefSwarm (FastAPI, Cloud Run ready)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import sys
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import ROUTERS
from app.api.deps import STATIC_DIR, Services
from app.config import Settings, settings
from app.swarm import Swarm

MAX_BODY_BYTES = 8_192
MAX_UPLOAD_BYTES = 1_300_000  # photo + signature on delivery reports and SOS
UPLOAD_PATH = re.compile(r"^/api/(sos|vehicles/[A-Za-z0-9_-]+/arrive)$")
AI_PATHS = frozenset(
    {"/api/orders/parse", "/api/orders/bulk", "/api/sitrep", "/api/alert", "/api/city", "/api/subscribers"}
)
AI_CALLS_PER_MINUTE = 10


# --------------------------------------------------------------------------- #
# Structured JSON logging: Cloud Run forwards stdout to Cloud Logging, which
# parses ``severity`` and ``message`` fields automatically.
# --------------------------------------------------------------------------- #
class CloudLoggingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(CloudLoggingFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


logger = logging.getLogger("reliefswarm")


# --------------------------------------------------------------------------- #
# Rate limiting (per client IP, sliding one-minute window, write endpoints)
# --------------------------------------------------------------------------- #
class RateLimiter:
    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        window = self._hits[key]
        while window and now - window[0] > 60.0:
            window.popleft()
        if len(window) >= self.per_minute:
            return False
        window.append(now)
        if len(self._hits) > 10_000:  # bound memory under abuse
            self._hits.clear()
        return True


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else "unknown"


SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data: blob: https://*.openfreemap.org https://tilecache.rainviewer.com "
        "https://server.arcgisonline.com; "
        "connect-src 'self' https://*.openfreemap.org https://api.rainviewer.com https://tilecache.rainviewer.com "
        "https://server.arcgisonline.com; worker-src 'self' blob:; child-src blob:; "
        "font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(self), microphone=(self), camera=()",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


# --------------------------------------------------------------------------- #
# Application factory
# --------------------------------------------------------------------------- #
async def _heartbeat(swarm: Swarm, svc: Services) -> None:
    """Keep the swarm (weather, forecasts, emergencies, pushes) running with nobody watching."""
    while True:
        await asyncio.sleep(svc.settings.background_tick_seconds)
        try:
            async with swarm.lock:
                await swarm.sync_clock()
            svc.flush(swarm)
        except Exception:  # never let the heartbeat die
            logger.exception("Background tick failed")


def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """Return field + message only; never echo the (untrusted) input back."""
    errors = [
        {"field": ".".join(str(p) for p in err.get("loc", [])[1:]), "msg": err.get("msg", "invalid")}
        for err in exc.errors()
    ]
    return JSONResponse({"detail": errors}, status_code=422)


def create_app(
    app_settings: Settings = settings, *, live_weather: bool | None = None, mode: str | None = None
) -> FastAPI:
    """Build the FastAPI app: shared services, security middleware and all routers."""
    svc = Services(settings=app_settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        swarm = Swarm(app_settings, live_weather=live_weather, mode=mode)
        app.state.swarm = swarm
        if app_settings.load_road_geometry:
            svc.spawn(svc.load_roads(swarm))
        if app_settings.background_tick_seconds > 0:
            svc.spawn(_heartbeat(swarm, svc))
        logger.info(
            "ReliefSwarm %s started (AI online: %s, phone push: %s)",
            __version__,
            swarm.commander.ai_online,
            svc.notifier.enabled,
        )
        yield
        for task in list(svc.background):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    app = FastAPI(
        title="ReliefSwarm API",
        version=__version__,
        description="Autonomous emergency response & supply chain logistics swarm.",
        lifespan=lifespan,
    )
    app.state.services = svc
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    limiter = RateLimiter(app_settings.rate_limit_per_minute)
    ai_limiter = RateLimiter(AI_CALLS_PER_MINUTE)  # Gemini calls cost money: tighter cap

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """Body-size cap, per-IP rate limits and security headers on every response."""
        if request.method in {"POST", "PUT", "DELETE"}:
            try:
                length = int(request.headers.get("content-length") or 0)
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
            limit = MAX_UPLOAD_BYTES if UPLOAD_PATH.match(request.url.path) else MAX_BODY_BYTES
            if length > limit:
                return JSONResponse({"detail": "Request body too large."}, status_code=413)
            ip = client_ip(request)
            if not limiter.allow(ip) or (request.url.path in AI_PATHS and not ai_limiter.allow(ip)):
                return JSONResponse({"detail": "Too many requests. Slow down."}, status_code=429)
        response = await call_next(request)
        for header, value in SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.add_exception_handler(RequestValidationError, _validation_error)
    for router in ROUTERS:
        app.include_router(router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


configure_logging()
app = create_app()
