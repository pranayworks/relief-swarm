"""Vehicle and driver-app routes: tasks, live GPS, deliveries, availability and team messages."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import driver_guard, ops_guard, safe_id, services, swarm_of
from app.models import (
    AvailabilityIn,
    DeliveryIn,
    DriverMessageIn,
    LocationIn,
    MessageIn,
)
from app.swarm import UnknownZoneError

logger = logging.getLogger("reliefswarm")
router = APIRouter()


@router.get("/api/vehicles/{vehicle_id}")
async def vehicle_task(vehicle_id: str, request: Request) -> dict[str, Any]:
    swarm = swarm_of(request)
    async with swarm.lock:
        await swarm.sync_clock()
        try:
            return swarm.vehicle_task(safe_id(vehicle_id))
        except UnknownZoneError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/vehicles/{vehicle_id}/location", dependencies=[Depends(driver_guard)])
async def vehicle_location(vehicle_id: str, body: LocationIn, request: Request) -> dict[str, str]:
    """Real GPS fix from the driver app (phone browser geolocation)."""
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            zone = swarm.update_location(safe_id(vehicle_id), body.lat, body.lon)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"zone": zone, "zone_name": swarm.world.nodes[zone].name}


@router.post("/api/vehicles/{vehicle_id}/arrive", dependencies=[Depends(driver_guard)])
async def vehicle_arrive(vehicle_id: str, request: Request, body: DeliveryIn | None = None) -> dict[str, bool]:
    """Ground team confirms arrival: loads at pickup, or submits the delivery report at drop-off."""
    svc = services(request)
    swarm = swarm_of(request)
    body = body or DeliveryIn()
    proof = {
        "photo_id": svc.store_image(body.photo),
        "signature_id": svc.store_image(body.signature),
        "code": body.code,
    }
    async with swarm.lock:
        try:
            ok = swarm.confirm_arrival(safe_id(vehicle_id), delivered=body.items, note=body.note, proof=proof)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"confirmed": ok}


@router.post("/api/messages", status_code=201, dependencies=[Depends(ops_guard)])
async def send_message(body: MessageIn, request: Request) -> dict[str, str]:
    """Control room → one team or all teams."""
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            message = swarm.send_to_teams(body.to, body.text)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"id": message.id}


@router.get("/api/vehicles/{vehicle_id}/messages")
async def vehicle_messages(vehicle_id: str, request: Request) -> list[dict[str, Any]]:
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            return swarm.vehicle_messages(safe_id(vehicle_id))
        except UnknownZoneError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/vehicles/{vehicle_id}/messages", status_code=201, dependencies=[Depends(driver_guard)])
async def driver_message(vehicle_id: str, body: DriverMessageIn, request: Request) -> dict[str, Any]:
    """Team → control room. Quick replies like 'road blocked' or 'need help' act immediately."""
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            message = swarm.driver_message(safe_id(vehicle_id), body.text, body.quick)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.text:
        translation = await swarm.commander.translate(body.text)
        if translation:
            message.translation = translation
    services(request).flush(swarm)
    return {"id": message.id, "translation": message.translation}


@router.post("/api/vehicles/{vehicle_id}/availability", dependencies=[Depends(driver_guard)])
async def availability(vehicle_id: str, body: AvailabilityIn, request: Request) -> dict[str, bool]:
    """Driver goes on / off duty. Off-duty vehicles get no new jobs; any current job is handed over."""
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            swarm.set_availability(safe_id(vehicle_id), body.available)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"available": body.available}
