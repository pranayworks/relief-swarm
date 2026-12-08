"""Control-room routes: live state, orders, hazards, cities, alerts, reports and emergencies."""

from __future__ import annotations

import logging
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app import __version__, cities
from app.api.deps import ops_guard, safe_id, services, swarm_of, synced_snapshot
from app.models import (
    BulkIn,
    CityIn,
    HazardIn,
    ModeIn,
    OrderIn,
    ParseIn,
    RoadIn,
    StockIn,
)
from app.report import build_report, report_csv
from app.swarm import UnknownZoneError

logger = logging.getLogger("reliefswarm")
router = APIRouter()


@router.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    swarm = swarm_of(request)
    return {
        "status": "ok",
        "version": __version__,
        "mode": swarm.mode,
        "ai_online": swarm.commander.ai_online,
        "live_weather": swarm.weather.live_status,
        "phone_push": services(request).notifier.enabled,
        "roads": swarm.roads.provider,
    }


@router.get("/api/state")
async def state(request: Request) -> dict[str, Any]:
    return await synced_snapshot(request)


@router.post("/api/orders", status_code=201)
async def create_order(order: OrderIn, request: Request) -> dict[str, Any]:
    swarm = swarm_of(request)
    async with swarm.lock:
        await swarm.sync_clock()
        try:
            created = swarm.create_order(order)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"id": created.id, "status": created.status.value}


@router.post("/api/orders/parse")
async def parse_order(body: ParseIn, request: Request) -> dict[str, Any]:
    """Use Gemini to turn a free-text field message into an order draft."""
    return await swarm_of(request).commander.parse_request(body.text)


@router.post("/api/hazards", dependencies=[Depends(ops_guard)])
async def report_hazard(body: HazardIn, request: Request) -> dict[str, str]:
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            swarm.inject_hazard(body.node_id, body.severity)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "recorded"}


@router.post("/api/roads", dependencies=[Depends(ops_guard)])
async def set_road(body: RoadIn, request: Request) -> dict[str, str]:
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            swarm.set_road(body.a, body.b, body.blocked)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "closed" if body.blocked else "open"}


@router.post("/api/sitrep")
async def sitrep(request: Request) -> dict[str, Any]:
    swarm = swarm_of(request)
    async with swarm.lock:
        await swarm.sync_clock()
    return await swarm.situation_report()


@router.post("/api/reset", dependencies=[Depends(ops_guard)])
async def reset(request: Request) -> dict[str, str]:
    swarm = swarm_of(request)
    async with swarm.lock:
        swarm.reset()
    return {"status": "reset"}


@router.post("/api/mode", dependencies=[Depends(ops_guard)])
async def set_mode(body: ModeIn, request: Request) -> dict[str, str]:
    """Switch between drill (rehearsal storm) and live (real data only)."""
    swarm = swarm_of(request)
    async with swarm.lock:
        swarm.set_mode(body.mode)
    return {"mode": body.mode}


@router.post("/api/alert")
async def public_alert(request: Request) -> dict[str, Any]:
    """Gemini drafts a citizen flood alert in English, Telugu and Urdu."""
    svc = services(request)
    swarm = swarm_of(request)
    async with swarm.lock:
        await swarm.sync_clock()
    alert = await swarm.public_alert()
    svc.last_alert.clear()
    svc.last_alert.update(alert)
    return alert


@router.post("/api/suppliers/{supplier_id}/stock", dependencies=[Depends(ops_guard)])
async def set_stock(supplier_id: str, body: StockIn, request: Request) -> dict[str, Any]:
    """Suppliers report real stock levels; blocked orders retry automatically."""
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            swarm.set_stock(safe_id(supplier_id), body.item, body.quantity)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"supplier": supplier_id, "item": body.item, "quantity": body.quantity}


@router.get("/api/cities")
async def list_cities(request: Request) -> dict[str, Any]:
    return {
        "current": swarm_of(request).city.name,
        "quick_picks": list(cities.QUICK_PICKS),
        "groups": {state: list(names) for state, names in cities.CITY_GROUPS.items()},
    }


@router.post("/api/city", dependencies=[Depends(ops_guard)])
async def change_city(body: CityIn, request: Request) -> dict[str, Any]:
    """Move the whole operation to any city: areas, flood risk and roads are built from open data."""
    svc = services(request)
    swarm = swarm_of(request)
    key = cities.slug(body.name)
    scenario = svc.city_cache.get(key)
    if scenario is None:
        try:
            scenario = await cities.build_city(body.name, country=body.country)
        except cities.CityError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail="Map services are unreachable; try again.") from exc
        svc.city_cache[key] = svc.city_cache[scenario.key] = scenario
    async with swarm.lock:
        swarm.set_city(scenario)
    if svc.settings.load_road_geometry:
        svc.spawn(svc.load_roads(swarm))
    logger.info("City switched to %s (%d areas)", scenario.name, len(scenario.nodes))
    return {
        "name": scenario.name,
        "region": scenario.region,
        "country": scenario.country,
        "areas": len(scenario.nodes),
        "source": scenario.source,
    }


@router.get("/api/geometry")
async def geometry(request: Request) -> dict[str, Any]:
    """Real road shapes (fetched once): static, so cached by the browser per version."""
    roads = swarm_of(request).roads
    return {"version": roads.version, "provider": roads.provider, "shapes": roads.shapes}


@router.post("/api/orders/bulk", status_code=201)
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


@router.get("/api/history")
async def history(request: Request) -> list[dict[str, Any]]:
    """Replay frames: vehicle positions and water levels per minute (last 12 hours of sim time)."""
    swarm = swarm_of(request)
    async with swarm.lock:
        return list(swarm.world.history)


@router.get("/api/report")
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


@router.post("/api/emergencies/{emergency_id}/ack", dependencies=[Depends(ops_guard)])
async def acknowledge(emergency_id: str, request: Request) -> dict[str, str]:
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            swarm.acknowledge(safe_id(emergency_id))
        except UnknownZoneError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "acknowledged"}


@router.post("/api/emergencies/{emergency_id}/mobilize", dependencies=[Depends(ops_guard)])
async def mobilize(emergency_id: str, request: Request) -> dict[str, Any]:
    """Send every available team to the emergency immediately."""
    swarm = swarm_of(request)
    async with swarm.lock:
        await swarm.sync_clock()
        try:
            order = swarm.mobilize(safe_id(emergency_id))
        except UnknownZoneError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        teams = sorted({swarm.world.legs[lid].vehicle_id for lid in order.legs})
    services(request).flush(swarm)
    return {"order": order.id, "teams": teams}
