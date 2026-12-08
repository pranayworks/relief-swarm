"""Shared services and request dependencies for the route modules."""

from __future__ import annotations

import asyncio
import hmac
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import Header, HTTPException, Request

from app import cities
from app.config import Settings
from app.media import MediaError, MediaStore
from app.notify import PhoneNotifier
from app.sms import SmsGateway
from app.swarm import Swarm

STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "static"
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


@dataclass
class Services:
    """Process-wide helpers shared by every route (one instance per app)."""

    settings: Settings
    sms: SmsGateway = field(default_factory=SmsGateway)
    media: MediaStore = field(default_factory=MediaStore)
    notifier: PhoneNotifier | None = None
    last_alert: dict[str, Any] = field(default_factory=dict)
    background: set[asyncio.Task[Any]] = field(default_factory=set)
    city_cache: dict[str, cities.CityScenario] = field(default_factory=lambda: {"hyderabad": cities.hyderabad()})

    def __post_init__(self) -> None:
        if self.notifier is None:
            self.notifier = PhoneNotifier(self.settings)

    def spawn(self, coro: Any) -> None:
        """Run a coroutine in the background and keep a reference until it finishes."""
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self.background.discard)

    def flush(self, swarm: Swarm) -> None:
        """Push queued emergencies / forecasts to phones without blocking the request."""
        notes = swarm.drain_outbox()
        if notes and self.notifier.enabled:
            self.spawn(self.notifier.send(notes))

    async def load_roads(self, swarm: Swarm) -> None:
        """Fetch real road shapes for the current city in the background."""
        await swarm.roads.load(swarm.world.nodes, swarm.world.edges, google_key=self.settings.google_maps_api_key)
        async with swarm.lock:
            swarm.roads.apply_km(swarm.world.edges)

    def store_image(self, data_url: str | None) -> str | None:
        """Validate and keep an uploaded photo or signature; returns its media id."""
        if not data_url:
            return None
        try:
            return self.media.add_data_url(data_url)
        except MediaError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


def services(request: Request) -> Services:
    return request.app.state.services


def swarm_of(request: Request) -> Swarm:
    return request.app.state.swarm


def safe_id(raw: str) -> str:
    """Path ids are short [A-Za-z0-9_-] tokens; reject anything else early."""
    if not _SAFE_ID.match(raw or ""):
        raise HTTPException(status_code=422, detail="invalid id")
    return raw


def _check(expected: str | None, supplied: str | None) -> None:
    if expected and not hmac.compare_digest(expected.encode(), (supplied or "").encode()):
        raise HTTPException(status_code=401, detail="Valid access code required.")


def ops_guard(request: Request, x_access_code: str | None = Header(default=None)) -> None:
    """Optional protection for control-room actions (set OPS_ACCESS_CODE)."""
    _check(services(request).settings.ops_access_code, x_access_code)


def driver_guard(request: Request, x_access_code: str | None = Header(default=None)) -> None:
    """Optional protection for driver GPS updates (set DRIVER_ACCESS_CODE)."""
    _check(services(request).settings.driver_access_code, x_access_code)


async def synced_snapshot(request: Request) -> dict[str, Any]:
    """Advance the clock to 'now' and return the full dashboard state."""
    swarm = swarm_of(request)
    async with swarm.lock:
        await swarm.sync_clock()
        snap = swarm.snapshot()
    svc = services(request)
    svc.flush(swarm)
    snap["phone_push"] = svc.notifier.enabled
    snap["sms_enabled"] = svc.sms.enabled
    return snap
