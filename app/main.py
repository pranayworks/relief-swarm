"""HTTP API and static dashboard for ReliefSwarm (FastAPI, Cloud Run ready)."""

from __future__ import annotations

import hmac
import json
import logging
import sys
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.config import Settings, settings
from app.models import HazardIn, LocationIn, ModeIn, OrderIn, ParseIn, RoadIn, StockIn
from app.swarm import Swarm, UnknownZoneError

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
MAX_BODY_BYTES = 8_192
AI_PATHS = frozenset({"/api/orders/parse", "/api/sitrep", "/api/alert"})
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
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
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
def _safe_id(raw: str) -> str:
    """Path ids are short [A-Za-z0-9_-] tokens; reject anything else early."""
    if not raw or len(raw) > 40 or not all(c.isascii() and (c.isalnum() or c in "_-") for c in raw):
        raise HTTPException(status_code=422, detail="invalid id")
    return raw


def create_app(
    app_settings: Settings = settings, *, live_weather: bool | None = None, mode: str | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.swarm = Swarm(app_settings, live_weather=live_weather, mode=mode)
        logger.info("ReliefSwarm %s started (AI online: %s)", __version__, app.state.swarm.commander.ai_online)
        yield

    app = FastAPI(
        title="ReliefSwarm API",
        version=__version__,
        description="Autonomous emergency response & supply chain logistics swarm.",
        lifespan=lifespan,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    limiter = RateLimiter(app_settings.rate_limit_per_minute)
    ai_limiter = RateLimiter(AI_CALLS_PER_MINUTE)  # Gemini calls cost money: tighter cap

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if request.method in {"POST", "PUT", "DELETE"}:
            try:
                length = int(request.headers.get("content-length") or 0)
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
            if length > MAX_BODY_BYTES:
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

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Return field + message only; never echo the (untrusted) input back.
        errors = [
            {"field": ".".join(str(p) for p in err.get("loc", [])[1:]), "msg": err.get("msg", "invalid")}
            for err in exc.errors()
        ]
        return JSONResponse({"detail": errors}, status_code=422)

    def _check(expected: str | None, supplied: str | None) -> None:
        if expected and not hmac.compare_digest(expected.encode(), (supplied or "").encode()):
            raise HTTPException(status_code=401, detail="Valid access code required.")

    def ops_guard(x_access_code: str | None = Header(default=None)) -> None:
        """Optional protection for control-room actions (set OPS_ACCESS_CODE)."""
        _check(app_settings.ops_access_code, x_access_code)

    def driver_guard(x_access_code: str | None = Header(default=None)) -> None:
        """Optional protection for driver GPS updates (set DRIVER_ACCESS_CODE)."""
        _check(app_settings.driver_access_code, x_access_code)

    def swarm_of(request: Request) -> Swarm:
        return request.app.state.swarm

    async def synced_snapshot(request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            await swarm.sync_clock()
            return swarm.snapshot()

    # ------------------------------ API ------------------------------- #
    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        return {"status": "ok", "version": __version__, "mode": swarm.mode, "ai_online": swarm.commander.ai_online}

    @app.get("/api/state")
    async def state(request: Request) -> dict[str, Any]:
        return await synced_snapshot(request)

    @app.post("/api/orders", status_code=201)
    async def create_order(order: OrderIn, request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            await swarm.sync_clock()
            try:
                created = swarm.create_order(order)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {"id": created.id, "status": created.status.value}

    @app.post("/api/orders/parse")
    async def parse_order(body: ParseIn, request: Request) -> dict[str, Any]:
        """Use Gemini to turn a free-text field message into an order draft."""
        return await swarm_of(request).commander.parse_request(body.text)

    @app.post("/api/hazards", dependencies=[Depends(ops_guard)])
    async def report_hazard(body: HazardIn, request: Request) -> dict[str, str]:
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                swarm.inject_hazard(body.node_id, body.severity)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"status": "recorded"}

    @app.post("/api/roads", dependencies=[Depends(ops_guard)])
    async def set_road(body: RoadIn, request: Request) -> dict[str, str]:
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                swarm.set_road(body.a, body.b, body.blocked)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"status": "closed" if body.blocked else "open"}

    @app.post("/api/sitrep")
    async def sitrep(request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            await swarm.sync_clock()
        return await swarm.situation_report()

    @app.post("/api/reset", dependencies=[Depends(ops_guard)])
    async def reset(request: Request) -> dict[str, str]:
        swarm = swarm_of(request)
        async with swarm.lock:
            swarm.reset()
        return {"status": "reset"}

    @app.post("/api/mode", dependencies=[Depends(ops_guard)])
    async def set_mode(body: ModeIn, request: Request) -> dict[str, str]:
        """Switch between drill (rehearsal storm) and live (real data only)."""
        swarm = swarm_of(request)
        async with swarm.lock:
            swarm.set_mode(body.mode)
        return {"mode": body.mode}

    @app.post("/api/alert")
    async def public_alert(request: Request) -> dict[str, Any]:
        """Gemini drafts a citizen flood alert in English, Telugu and Urdu."""
        swarm = swarm_of(request)
        async with swarm.lock:
            await swarm.sync_clock()
        return await swarm.public_alert()

    @app.post("/api/suppliers/{supplier_id}/stock", dependencies=[Depends(ops_guard)])
    async def set_stock(supplier_id: str, body: StockIn, request: Request) -> dict[str, Any]:
        """Suppliers report real stock levels; blocked orders retry automatically."""
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                swarm.set_stock(_safe_id(supplier_id), body.item, body.quantity)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"supplier": supplier_id, "item": body.item, "quantity": body.quantity}

    @app.get("/api/vehicles/{vehicle_id}")
    async def vehicle_task(vehicle_id: str, request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            await swarm.sync_clock()
            try:
                return swarm.vehicle_task(_safe_id(vehicle_id))
            except UnknownZoneError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/vehicles/{vehicle_id}/location", dependencies=[Depends(driver_guard)])
    async def vehicle_location(vehicle_id: str, body: LocationIn, request: Request) -> dict[str, str]:
        """Real GPS fix from the driver app (phone browser geolocation)."""
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                zone = swarm.update_location(_safe_id(vehicle_id), body.lat, body.lon)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"zone": zone, "zone_name": swarm.world.nodes[zone].name}

    @app.post("/api/vehicles/{vehicle_id}/arrive", dependencies=[Depends(driver_guard)])
    async def vehicle_arrive(vehicle_id: str, request: Request) -> dict[str, bool]:
        """Driver confirms arrival at pickup or drop-off."""
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                ok = swarm.confirm_arrival(_safe_id(vehicle_id))
            except UnknownZoneError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"confirmed": ok}

    # --------------------------- Dashboard ---------------------------- #
    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/driver", include_in_schema=False)
    async def driver() -> FileResponse:
        return FileResponse(STATIC_DIR / "driver.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


configure_logging()
app = create_app()
