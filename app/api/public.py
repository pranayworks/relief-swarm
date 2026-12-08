"""Citizen routes: SOS (web and plain SMS), safe check-ins, shelters and SMS alert sign-up."""

from __future__ import annotations

import hmac
import logging
import os
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.deps import ops_guard, services, swarm_of
from app.models import (
    SafeIn,
    SosIn,
    SubscriberIn,
    UnsubscribeIn,
)
from app.sms import mask, normalise_phone, parse_sms_sos, twilio_signature, twiml
from app.swarm import UnknownZoneError

logger = logging.getLogger("reliefswarm")
router = APIRouter()


@router.post("/api/subscribers", status_code=201)
async def subscribe(body: SubscriberIn, request: Request) -> dict[str, str]:
    """Citizen signs up for flood SMS alerts for an area (public, rate limited)."""
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            swarm.subscribe(body.phone, body.zone, body.language)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "subscribed"}


@router.post("/api/subscribers/remove")
async def unsubscribe(body: UnsubscribeIn, request: Request) -> dict[str, bool]:
    swarm = swarm_of(request)
    async with swarm.lock:
        return {"removed": swarm.unsubscribe(body.phone)}


@router.post("/api/alert/sms", dependencies=[Depends(ops_guard)])
async def send_alert_sms(request: Request) -> dict[str, Any]:
    """Send the latest drafted public alert by SMS to subscribers in affected areas."""
    svc = services(request)
    swarm = swarm_of(request)
    if not svc.last_alert.get("alerts"):
        async with swarm.lock:
            await swarm.sync_clock()
        svc.last_alert.update(await swarm.public_alert())
    async with swarm.lock:
        batch = swarm.sms_batch(svc.last_alert["alerts"])
    result = await svc.sms.send_many(batch)
    mode = "preview (SMS provider not configured)" if result.preview else f"{result.sent} sent, {result.failed} failed"
    swarm.world.log("Swarm", "alert", f"Public SMS alert to {len(batch)} subscriber(s): {mode}.")
    return {
        "recipients": len(batch), "sent": result.sent, "failed": result.failed,
        "preview": result.preview, "sample": result.recipients[:5],
    }  # fmt: skip


@router.post("/api/sos", status_code=201)
async def sos(body: SosIn, request: Request) -> dict[str, Any]:
    """Anyone can raise an SOS (area or GPS, optional photo): control-room notification + phone push."""
    svc = services(request)
    swarm = swarm_of(request)
    photo_id = svc.store_image(body.photo)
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
    svc.flush(swarm)
    return {
        "id": emergency.id if emergency else None,
        "duplicate": emergency is None,
        "zone": swarm.world.nodes[zone].name,
    }


@router.get("/api/sms/info")
async def sms_info(request: Request) -> dict[str, Any]:
    """Number and format for SOS by plain text message (no internet needed)."""
    sender = services(request).sms.sender
    number = os.getenv("SMS_SOS_NUMBER") or (sender if sender and sender.startswith("+") else None)
    return {"number": number, "format": "SOS <area> <people> <needs>", "example": "SOS Koti 5 water insulin"}


@router.post("/api/sms/inbound", include_in_schema=False)
async def sms_inbound(request: Request) -> Response:
    """Twilio webhook: an SOS sent as an ordinary SMS from a phone with no data."""
    svc = services(request)
    raw = (await request.body()).decode("utf-8", errors="replace")
    params = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
    if svc.sms.token:
        url = (
            (svc.settings.public_url.rstrip("/") + "/api/sms/inbound") if svc.settings.public_url else str(request.url)
        )
        given = request.headers.get("x-twilio-signature", "")
        if not hmac.compare_digest(given, twilio_signature(svc.sms.token, url, params)):
            raise HTTPException(status_code=403, detail="Invalid signature.")
    body = params.get("Body", "")[:300]
    sender = normalise_phone(params.get("From", ""))
    swarm = swarm_of(request)
    async with swarm.lock:
        zones = {z.id: z.name for z in swarm.world.nodes.values()}
        parsed = parse_sms_sos(body, zones)
        if parsed.zone is None:
            names = ", ".join(sorted(zones.values())[:6])
            reply = f"Area not found. Reply like: SOS <area> <people> <needs>. Areas include {names}. Emergency: 112."
            return Response(twiml(reply), media_type="application/xml")
        who = f" (SMS from {mask(sender)})" if sender else " (SMS)"
        emergency = swarm.raise_sos(parsed.zone, parsed.people, parsed.text + who, needs=parsed.needs)
        name = swarm.world.nodes[parsed.zone].name
    svc.flush(swarm)
    reply = (
        f"SOS received for {name}"
        + (" (already being handled)" if emergency is None else "")
        + (f". Sending: {', '.join(parsed.needs).replace('_', ' ')}" if parsed.needs else "")
        + ". Stay safe, keep phone on. Emergency: 112."
    )
    return Response(twiml(reply), media_type="application/xml")


@router.post("/api/safe", status_code=201)
async def mark_safe(body: SafeIn, request: Request) -> dict[str, str]:
    """Citizen 'I'm safe' check-in (area or GPS)."""
    swarm = swarm_of(request)
    async with swarm.lock:
        try:
            zone = swarm.safe_checkin(body.zone, body.lat, body.lon, body.people)
        except UnknownZoneError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"zone": swarm.world.nodes[zone].name}


@router.get("/api/shelters")
async def shelters(request: Request, lat: float | None = None, lon: float | None = None) -> list[dict[str, Any]]:
    """Shelters with status and walking directions, nearest first when a location is given."""
    if lat is not None and not (-90 <= lat <= 90) or lon is not None and not (-180 <= lon <= 180):
        raise HTTPException(status_code=422, detail="invalid location")
    swarm = swarm_of(request)
    async with swarm.lock:
        await swarm.sync_clock()
        return swarm.shelters_near(lat, lon)
