"""HTTP API and static dashboard for ReliefSwarm (FastAPI, Cloud Run ready)."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import re
import sys
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__, cities
from app import community as cm
from app.config import Settings, settings
from app.media import MediaError, MediaStore
from app.models import (
    AvailabilityIn,
    BulkIn,
    CityIn,
    DeliveryIn,
    DriverMessageIn,
    HazardIn,
    LocationIn,
    MessageIn,
    ModeIn,
    OrderIn,
    ParseIn,
    RoadIn,
    SafeIn,
    SosIn,
    StockIn,
    SubscriberIn,
    UnsubscribeIn,
)
from app.notify import PhoneNotifier
from app.report import build_report, report_csv
from app.sms import SmsGateway, mask, normalise_phone, parse_sms_sos, twilio_signature, twiml
from app.swarm import Swarm, UnknownZoneError

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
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
def _safe_id(raw: str) -> str:
    """Path ids are short [A-Za-z0-9_-] tokens; reject anything else early."""
    if not raw or len(raw) > 40 or not all(c.isascii() and (c.isalnum() or c in "_-") for c in raw):
        raise HTTPException(status_code=422, detail="invalid id")
    return raw


def create_app(
    app_settings: Settings = settings, *, live_weather: bool | None = None, mode: str | None = None
) -> FastAPI:
    background: set[asyncio.Task[Any]] = set()
    sms = SmsGateway()
    media = MediaStore()

    def store_image(data_url: str | None) -> str | None:
        if not data_url:
            return None
        try:
            return media.add_data_url(data_url)
        except MediaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    last_alert: dict[str, Any] = {}
    notifier = PhoneNotifier(app_settings)

    def spawn(coro: Any) -> None:
        task = asyncio.create_task(coro)
        background.add(task)
        task.add_done_callback(background.discard)

    def flush(swarm: Swarm) -> None:
        """Push queued emergencies / forecasts to phones without blocking the request."""
        notes = swarm.drain_outbox()
        if notes and notifier.enabled:
            spawn(notifier.send(notes))

    async def load_roads(swarm: Swarm) -> None:
        await swarm.roads.load(swarm.world.nodes, swarm.world.edges, google_key=app_settings.google_maps_api_key)
        async with swarm.lock:
            swarm.roads.apply_km(swarm.world.edges)

    async def heartbeat(swarm: Swarm) -> None:
        """Keep the swarm (weather, forecasts, emergencies, pushes) running with nobody watching."""
        while True:
            await asyncio.sleep(app_settings.background_tick_seconds)
            try:
                async with swarm.lock:
                    await swarm.sync_clock()
                flush(swarm)
            except Exception:  # never let the heartbeat die
                logger.exception("Background tick failed")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        swarm = Swarm(app_settings, live_weather=live_weather, mode=mode)
        app.state.swarm = swarm
        app.state.flush = flush
        if app_settings.load_road_geometry:
            spawn(load_roads(swarm))
        if app_settings.background_tick_seconds > 0:
            spawn(heartbeat(swarm))
        logger.info(
            "ReliefSwarm %s started (AI online: %s, phone push: %s)",
            __version__,
            swarm.commander.ai_online,
            notifier.enabled,
        )
        yield
        for task in list(background):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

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
            snap = swarm.snapshot()
        flush(swarm)
        snap["phone_push"] = notifier.enabled
        snap["sms_enabled"] = sms.enabled
        return snap

    # ------------------------------ API ------------------------------- #
    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        return {
            "status": "ok",
            "version": __version__,
            "mode": swarm.mode,
            "ai_online": swarm.commander.ai_online,
            "live_weather": swarm.weather.live_status,
            "phone_push": notifier.enabled,
            "roads": swarm.roads.provider,
        }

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
        alert = await swarm.public_alert()
        last_alert.clear()
        last_alert.update(alert)
        return alert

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
    async def vehicle_arrive(vehicle_id: str, request: Request, body: DeliveryIn | None = None) -> dict[str, bool]:
        """Ground team confirms arrival: loads at pickup, or submits the delivery report at drop-off."""
        swarm = swarm_of(request)
        body = body or DeliveryIn()
        proof = {"photo_id": store_image(body.photo), "signature_id": store_image(body.signature), "code": body.code}
        async with swarm.lock:
            try:
                ok = swarm.confirm_arrival(_safe_id(vehicle_id), delivered=body.items, note=body.note, proof=proof)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"confirmed": ok}

    city_cache: dict[str, cities.CityScenario] = {"hyderabad": cities.hyderabad()}

    @app.get("/api/cities")
    async def list_cities(request: Request) -> dict[str, Any]:
        return {
            "current": swarm_of(request).city.name,
            "quick_picks": list(cities.QUICK_PICKS),
            "groups": {state: list(names) for state, names in cities.CITY_GROUPS.items()},
        }

    @app.post("/api/city", dependencies=[Depends(ops_guard)])
    async def change_city(body: CityIn, request: Request) -> dict[str, Any]:
        """Move the whole operation to any city: areas, flood risk and roads are built from open data."""
        swarm = swarm_of(request)
        key = cities.slug(body.name)
        scenario = city_cache.get(key)
        if scenario is None:
            try:
                scenario = await cities.build_city(body.name, country=body.country)
            except cities.CityError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except httpx.HTTPError as exc:
                raise HTTPException(status_code=502, detail="Map services are unreachable; try again.") from exc
            city_cache[key] = city_cache[scenario.key] = scenario
        async with swarm.lock:
            swarm.set_city(scenario)
        if app_settings.load_road_geometry:
            spawn(load_roads(swarm))
        logger.info("City switched to %s (%d areas)", scenario.name, len(scenario.nodes))
        return {
            "name": scenario.name,
            "region": scenario.region,
            "country": scenario.country,
            "areas": len(scenario.nodes),
            "source": scenario.source,
        }

    @app.post("/api/messages", status_code=201, dependencies=[Depends(ops_guard)])
    async def send_message(body: MessageIn, request: Request) -> dict[str, str]:
        """Control room → one team or all teams."""
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                message = swarm.send_to_teams(body.to, body.text)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"id": message.id}

    @app.get("/api/vehicles/{vehicle_id}/messages")
    async def vehicle_messages(vehicle_id: str, request: Request) -> list[dict[str, Any]]:
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                return swarm.vehicle_messages(_safe_id(vehicle_id))
            except UnknownZoneError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/vehicles/{vehicle_id}/messages", status_code=201, dependencies=[Depends(driver_guard)])
    async def driver_message(vehicle_id: str, body: DriverMessageIn, request: Request) -> dict[str, Any]:
        """Team → control room. Quick replies like 'road blocked' or 'need help' act immediately."""
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                message = swarm.driver_message(_safe_id(vehicle_id), body.text, body.quick)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        if body.text:
            translation = await swarm.commander.translate(body.text)
            if translation:
                message.translation = translation
        flush(swarm)
        return {"id": message.id, "translation": message.translation}

    @app.post("/api/vehicles/{vehicle_id}/availability", dependencies=[Depends(driver_guard)])
    async def availability(vehicle_id: str, body: AvailabilityIn, request: Request) -> dict[str, bool]:
        """Driver goes on / off duty. Off-duty vehicles get no new jobs; any current job is handed over."""
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                swarm.set_availability(_safe_id(vehicle_id), body.available)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"available": body.available}

    @app.post("/api/subscribers", status_code=201)
    async def subscribe(body: SubscriberIn, request: Request) -> dict[str, str]:
        """Citizen signs up for flood SMS alerts for an area (public, rate limited)."""
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                swarm.subscribe(body.phone, body.zone, body.language)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"status": "subscribed"}

    @app.post("/api/subscribers/remove")
    async def unsubscribe(body: UnsubscribeIn, request: Request) -> dict[str, bool]:
        swarm = swarm_of(request)
        async with swarm.lock:
            return {"removed": swarm.unsubscribe(body.phone)}

    @app.post("/api/alert/sms", dependencies=[Depends(ops_guard)])
    async def send_alert_sms(request: Request) -> dict[str, Any]:
        """Send the latest drafted public alert by SMS to subscribers in affected areas."""
        swarm = swarm_of(request)
        if not last_alert.get("alerts"):
            async with swarm.lock:
                await swarm.sync_clock()
            last_alert.update(await swarm.public_alert())
        async with swarm.lock:
            batch = swarm.sms_batch(last_alert["alerts"])
        result = await sms.send_many(batch)
        mode = (
            "preview (SMS provider not configured)" if result.preview else f"{result.sent} sent, {result.failed} failed"
        )
        swarm.world.log("Swarm", "alert", f"Public SMS alert to {len(batch)} subscriber(s): {mode}.")
        return {
            "recipients": len(batch), "sent": result.sent, "failed": result.failed,
            "preview": result.preview, "sample": result.recipients[:5],
        }  # fmt: skip

    @app.get("/alerts", include_in_schema=False)
    @app.get("/help", include_in_schema=False)
    async def help_page() -> FileResponse:
        """Citizen page: SOS, I'm safe, nearest shelters, SMS alerts."""
        return FileResponse(STATIC_DIR / "help.html", headers={"Cache-Control": "no-cache"})

    @app.get("/report", include_in_schema=False)
    async def report_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "report.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/geometry")
    async def geometry(request: Request) -> dict[str, Any]:
        """Real road shapes (fetched once): static, so cached by the browser per version."""
        roads = swarm_of(request).roads
        return {"version": roads.version, "provider": roads.provider, "shapes": roads.shapes}

    @app.post("/api/orders/bulk", status_code=201)
    async def bulk_orders(body: BulkIn, request: Request) -> dict[str, Any]:
        """Paste a needs list (one line per need, free text or CSV); each becomes an order."""
        swarm = swarm_of(request)
        drafts = await swarm.commander.parse_bulk(body.text)
        async with swarm.lock:
            await swarm.sync_clock()
            orders = swarm.create_bulk(drafts)
        return {
            "created": [{"id": o.id, "destination": o.destination, "items": o.requested} for o in orders],
            "lines": len([ln for ln in body.text.splitlines() if ln.strip()]),
            "source": drafts[0]["source"] if drafts else "none",
        }

    @app.post("/api/sos", status_code=201)
    async def sos(body: SosIn, request: Request) -> dict[str, Any]:
        """Anyone can raise an SOS (area or GPS, optional photo): control-room notification + phone push."""
        swarm = swarm_of(request)
        photo_id = store_image(body.photo)
        async with swarm.lock:
            try:
                emergency = swarm.raise_sos(
                    body.zone,
                    body.people,
                    body.message.strip(),
                    lat=body.lat,
                    lon=body.lon,
                    photo_id=photo_id,
                    needs=list(body.needs),
                )
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            zone = emergency.zone if emergency else swarm.resolve_zone(body.zone, body.lat, body.lon)
        flush(swarm)
        return {
            "id": emergency.id if emergency else None,
            "duplicate": emergency is None,
            "zone": swarm.world.nodes[zone].name,
        }

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> FileResponse:
        """Offline cache for the citizen help page (root scope so it covers /help)."""
        return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/api/sms/info")
    async def sms_info() -> dict[str, Any]:
        """Number and format for SOS by plain text message (no internet needed)."""
        number = os.getenv("SMS_SOS_NUMBER") or (sms.sender if sms.sender and sms.sender.startswith("+") else None)
        return {"number": number, "format": "SOS <area> <people> <needs>", "example": "SOS Koti 5 water insulin"}

    @app.post("/api/sms/inbound", include_in_schema=False)
    async def sms_inbound(request: Request) -> Response:
        """Twilio webhook: an SOS sent as an ordinary SMS from a phone with no data."""
        raw = (await request.body()).decode("utf-8", errors="replace")
        params = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
        if sms.token:
            url = (
                (app_settings.public_url.rstrip("/") + "/api/sms/inbound")
                if app_settings.public_url
                else str(request.url)
            )
            given = request.headers.get("x-twilio-signature", "")
            if not hmac.compare_digest(given, twilio_signature(sms.token, url, params)):
                raise HTTPException(status_code=403, detail="Invalid signature.")
        body = params.get("Body", "")[:300]
        sender = normalise_phone(params.get("From", ""))
        swarm = swarm_of(request)
        async with swarm.lock:
            zones = {z.id: z.name for z in swarm.world.nodes.values()}
            parsed = parse_sms_sos(body, zones)
            if parsed.zone is None:
                names = ", ".join(sorted(zones.values())[:6])
                reply = (
                    f"Area not found. Reply like: SOS <area> <people> <needs>. Areas include {names}. Emergency: 112."
                )
                return Response(twiml(reply), media_type="application/xml")
            who = f" (SMS from {mask(sender)})" if sender else " (SMS)"
            emergency = swarm.raise_sos(parsed.zone, parsed.people, parsed.text + who, needs=parsed.needs)
            name = swarm.world.nodes[parsed.zone].name
        flush(swarm)
        reply = (
            f"SOS received for {name}"
            + (" (already being handled)" if emergency is None else "")
            + (f". Sending: {', '.join(parsed.needs).replace('_', ' ')}" if parsed.needs else "")
            + ". Stay safe, keep phone on. Emergency: 112."
        )
        return Response(twiml(reply), media_type="application/xml")

    # ---- community: missing-person finder and volunteers -----------------
    def community_call(swarm: Swarm, fn, *args):  # noqa: ANN001
        try:
            return fn(swarm.world, *args)
        except cm.CommunityError as exc:
            status = 404 if str(exc).startswith(("unknown person", "unknown volunteer", "unknown chat")) else 422
            raise HTTPException(status_code=status, detail=str(exc)) from exc

    @app.post("/api/missing", status_code=201)
    async def report_missing(body: cm.MissingIn, request: Request) -> dict[str, Any]:
        """A family reports a missing person; every team gets a look-out message."""
        swarm = swarm_of(request)
        async with swarm.lock:
            person = community_call(swarm, cm.report_missing, body)
            row = cm.missing_row(swarm.world, person)
        flush(swarm)
        return row

    @app.get("/api/missing")
    async def search_missing(request: Request, q: str = "", zone: str | None = None) -> list[dict[str, Any]]:
        """Search the missing-person register by name or description, optionally by area."""
        swarm = swarm_of(request)
        async with swarm.lock:
            return cm.search_missing(swarm.world, q[:80], zone)

    @app.post("/api/missing/{person_id}/found", dependencies=[Depends(ops_guard)])
    async def found_missing(person_id: str, body: cm.FoundIn, request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            person = community_call(swarm, cm.mark_found, person_id[:20], body)
            return cm.missing_row(swarm.world, person)

    @app.post("/api/volunteers", status_code=201)
    async def register_volunteer(body: cm.VolunteerIn, request: Request) -> dict[str, Any]:
        """Local people with boats, tractors or skills sign up to help."""
        swarm = swarm_of(request)
        async with swarm.lock:
            volunteer = community_call(swarm, cm.register_volunteer, body)
            return {"id": volunteer.id, "area": swarm.world.nodes[volunteer.zone].name, "status": volunteer.status}

    @app.get("/api/volunteers/nearest")
    async def nearest_volunteers(request: Request, zone: str, skill: cm.Skill | None = None) -> list[dict[str, Any]]:
        swarm = swarm_of(request)
        async with swarm.lock:
            if zone not in swarm.world.nodes:
                raise HTTPException(status_code=422, detail="unknown area")
            return cm.best_volunteers(swarm.world, zone, skill)

    @app.post("/api/volunteers/{volunteer_id}/call", dependencies=[Depends(ops_guard)])
    async def call_volunteer(volunteer_id: str, body: cm.CallIn, request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            volunteer = community_call(swarm, cm.call_volunteer, volunteer_id[:20], body)
            row = cm.volunteer_row(swarm.world, volunteer)
        text = f"ReliefSwarm: you are requested for {volunteer.task}. Reply or call the control room. Stay safe."
        result = await sms.send_many([(volunteer.phone, text)])
        return row | {"sms": "sent" if result.sent else "preview"}

    @app.post("/api/volunteers/{volunteer_id}/release", dependencies=[Depends(ops_guard)])
    async def release_volunteer(volunteer_id: str, request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            return cm.volunteer_row(swarm.world, community_call(swarm, cm.release_volunteer, volunteer_id[:20]))

    # ---- citizen chat ------------------------------------------------------
    def chat_for_citizen(swarm: Swarm, chat_id: str, token: str | None) -> cm.ChatThread:
        thread = community_call(swarm, cm.get_thread, chat_id[:20])
        if not cm.check_token(thread, token or ""):
            raise HTTPException(status_code=403, detail="This chat belongs to someone else.")
        return thread

    @app.post("/api/chats", status_code=201)
    async def start_chat(body: cm.ChatStartIn, request: Request) -> dict[str, Any]:
        """A citizen opens a chat with the control room; keep the token to read replies."""
        swarm = swarm_of(request)
        async with swarm.lock:
            thread = community_call(swarm, cm.start_chat, body)
            return {"id": thread.id, "token": thread.token} | cm.thread_view(swarm.world, thread)

    @app.get("/api/chats/{chat_id}")
    async def read_chat(chat_id: str, request: Request, x_chat_token: str | None = Header(default=None)) -> dict:
        swarm = swarm_of(request)
        async with swarm.lock:
            return cm.thread_view(swarm.world, chat_for_citizen(swarm, chat_id, x_chat_token))

    @app.post("/api/chats/{chat_id}/messages", status_code=201)
    async def citizen_message(
        chat_id: str, body: cm.ChatPostIn, request: Request, x_chat_token: str | None = Header(default=None)
    ) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            thread = chat_for_citizen(swarm, chat_id, x_chat_token)
            cm.citizen_post(swarm.world, thread, body.text)
            return cm.thread_view(swarm.world, thread)

    @app.post("/api/chats/{chat_id}/reply", dependencies=[Depends(ops_guard)], status_code=201)
    async def control_reply(chat_id: str, body: cm.ChatPostIn, request: Request) -> dict[str, Any]:
        """The control room answers a citizen."""
        swarm = swarm_of(request)
        async with swarm.lock:
            community_call(swarm, cm.control_post, chat_id[:20], body.text)
            return cm.thread_view(swarm.world, swarm.world.chats[chat_id[:20]])

    @app.post("/api/chats/{chat_id}/read", dependencies=[Depends(ops_guard)])
    async def mark_chat_read(chat_id: str, request: Request) -> dict[str, Any]:
        swarm = swarm_of(request)
        async with swarm.lock:
            thread = community_call(swarm, cm.get_thread, chat_id[:20])
            thread.unread = 0
            return {"id": thread.id, "unread": 0}

    @app.post("/api/nearest-team", dependencies=[Depends(ops_guard)])
    async def send_nearest_team(body: cm.CallIn, request: Request) -> dict[str, Any]:
        """Send the nearest free vehicle team to an area with a task (from the incoming feed)."""
        swarm = swarm_of(request)
        async with swarm.lock:
            zone = body.zone if body.zone in swarm.world.nodes else None
            if zone is None:
                raise HTTPException(status_code=422, detail="unknown area")
            team = cm.nearest_team(swarm.world, zone)
            if team is None:
                raise HTTPException(status_code=409, detail="No team is free right now; it is queued for the next one.")
            name = swarm.world.nodes[zone].name
            swarm.world.post("Control", team, f"Go to {name}: {body.task}. Reply when you reach.", kind="alert")
            swarm.world.log("Swarm", "dispatch", f"{team} sent to {name}: {body.task}.")
        flush(swarm)
        return {"team": team, "area": name}

    @app.post("/api/safe", status_code=201)
    async def mark_safe(body: SafeIn, request: Request) -> dict[str, str]:
        """Citizen 'I'm safe' check-in (area or GPS)."""
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                zone = swarm.safe_checkin(body.zone, body.lat, body.lon, body.people)
            except UnknownZoneError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {"zone": swarm.world.nodes[zone].name}

    @app.get("/api/shelters")
    async def shelters(request: Request, lat: float | None = None, lon: float | None = None) -> list[dict[str, Any]]:
        """Shelters with status and walking directions, nearest first when a location is given."""
        if lat is not None and not (-90 <= lat <= 90) or lon is not None and not (-180 <= lon <= 180):
            raise HTTPException(status_code=422, detail="invalid location")
        swarm = swarm_of(request)
        async with swarm.lock:
            await swarm.sync_clock()
            return swarm.shelters_near(lat, lon)

    @app.get("/api/history")
    async def history(request: Request) -> list[dict[str, Any]]:
        """Replay frames: vehicle positions and water levels per minute (last 12 hours of sim time)."""
        swarm = swarm_of(request)
        async with swarm.lock:
            return list(swarm.world.history)

    @app.get("/api/report")
    async def download_report(request: Request, format: Literal["csv", "json"] = "csv") -> Response:
        """Download the shift report as CSV (Excel / Google Sheets) or JSON."""
        swarm = swarm_of(request)
        async with swarm.lock:
            report = build_report(swarm.snapshot())
        stamp = f"{swarm.city.key}-minute-{report['minute']}"
        headers = {"Content-Disposition": f'attachment; filename="reliefswarm-report-{stamp}.{format}"'}
        if format == "json":
            return JSONResponse(report, headers=headers)
        return Response(report_csv(report), media_type="text/csv; charset=utf-8", headers=headers)

    @app.get("/media/{media_id}", include_in_schema=False)
    async def get_media(media_id: str) -> Response:
        item = media.get(_safe_id(media_id))
        if item is None:
            raise HTTPException(status_code=404, detail="not found")
        content_type, raw = item
        return Response(raw, media_type=content_type, headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/emergencies/{emergency_id}/ack", dependencies=[Depends(ops_guard)])
    async def acknowledge(emergency_id: str, request: Request) -> dict[str, str]:
        swarm = swarm_of(request)
        async with swarm.lock:
            try:
                swarm.acknowledge(_safe_id(emergency_id))
            except UnknownZoneError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"status": "acknowledged"}

    @app.post("/api/emergencies/{emergency_id}/mobilize", dependencies=[Depends(ops_guard)])
    async def mobilize(emergency_id: str, request: Request) -> dict[str, Any]:
        """Send every available team to the emergency immediately."""
        swarm = swarm_of(request)
        async with swarm.lock:
            await swarm.sync_clock()
            try:
                order = swarm.mobilize(_safe_id(emergency_id))
            except UnknownZoneError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            teams = sorted({swarm.world.legs[lid].vehicle_id for lid in order.legs})
        flush(swarm)
        return {"order": order.id, "teams": teams}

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
