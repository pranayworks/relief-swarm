"""WeatherAgent: monitors rainfall and turns it into flood hazard per zone.

Two signals are fused:

* **Live observations** from the Open-Meteo API (no key required), refreshed
  at most once per ``weather_ttl_seconds`` for all zones in a single request.
* **A scenario storm cell** (a cyclone band crossing the city) so the swarm
  always has an evolving emergency to respond to during a demo.

Rain raises each zone's water level in proportion to how low-lying it is;
drainage lowers it again. Threshold crossings are reported to the swarm.
"""

from __future__ import annotations

import logging
import math
import time

import httpx

from app.agents.base import Agent
from app.data import haversine_km
from app.world import World

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WARNING_LEVEL = 0.5
FLOOD_LEVEL = 0.8

# Scenario storm: moves from the Bay of Bengal (east) inland (west-south-west).
STORM_START = (13.02, 80.30)
STORM_END = (12.90, 80.00)
STORM_DURATION_TICKS = 360
STORM_PEAK_MM_PER_TICK = 2.2
STORM_RADIUS_KM = 7.0
RAIN_TO_WATER = 0.016
DRAINAGE_PER_TICK = 0.004


class WeatherAgent(Agent):
    name = "WeatherAgent"

    def __init__(self, world: World, *, live: bool, ttl_seconds: float) -> None:
        super().__init__(world)
        self.live = live
        self.ttl_seconds = ttl_seconds
        self._last_fetch: float | None = None
        self.live_status = "disabled" if not live else "pending"

    # ------------------------------------------------------------------ #
    # Scenario storm
    # ------------------------------------------------------------------ #
    def storm_position(self, tick: int) -> tuple[float, float] | None:
        if tick > STORM_DURATION_TICKS:
            return None
        t = tick / STORM_DURATION_TICKS
        lat = STORM_START[0] + (STORM_END[0] - STORM_START[0]) * t
        lon = STORM_START[1] + (STORM_END[1] - STORM_START[1]) * t
        return lat, lon

    def storm_rain_at(self, lat: float, lon: float, tick: int) -> float:
        """Rain in mm for one tick at a location (Gaussian rain band)."""
        centre = self.storm_position(tick)
        if centre is None:
            return 0.0
        # Storm intensifies over the first 15% of its life, then holds.
        ramp = min(1.0, tick / (STORM_DURATION_TICKS * 0.15) + 0.2)
        d = haversine_km(lat, lon, *centre)
        return STORM_PEAK_MM_PER_TICK * ramp * math.exp(-(d * d) / (2 * STORM_RADIUS_KM**2))

    # ------------------------------------------------------------------ #
    # Live weather (Open-Meteo, batched: one HTTP call for every zone)
    # ------------------------------------------------------------------ #
    async def refresh_live(self, client: httpx.AsyncClient | None = None) -> None:
        if not self.live:
            return
        if self._last_fetch is not None and time.monotonic() - self._last_fetch < self.ttl_seconds:
            return
        self._last_fetch = time.monotonic()
        nodes = list(self.world.nodes.values())
        params = {
            "latitude": ",".join(f"{n.lat:.4f}" for n in nodes),
            "longitude": ",".join(f"{n.lon:.4f}" for n in nodes),
            "current": "precipitation,wind_speed_10m",
        }
        try:
            if client is None:
                async with httpx.AsyncClient(timeout=4.0) as own_client:
                    response = await own_client.get(OPEN_METEO_URL, params=params)
            else:
                response = await client.get(OPEN_METEO_URL, params=params)
            response.raise_for_status()
            payload = response.json()
            readings = payload if isinstance(payload, list) else [payload]
            for node, reading in zip(nodes, readings, strict=False):
                current = reading.get("current", {})
                node.live_rain_mm = float(current.get("precipitation") or 0.0)
                node.live_wind_kmh = float(current.get("wind_speed_10m") or 0.0)
            self.live_status = "ok"
            wettest = max(nodes, key=lambda n: n.live_rain_mm)
            self.report(
                "observation",
                f"Live weather refreshed for {len(nodes)} zones; wettest is "
                f"{wettest.name} at {wettest.live_rain_mm:.1f} mm/h.",
            )
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            self.live_status = "unavailable"
            logger.warning("Open-Meteo fetch failed: %s", exc)

    # ------------------------------------------------------------------ #
    def step(self) -> None:
        tick = self.world.tick
        for node in self.world.nodes.values():
            before = node.hazard
            rain = self.storm_rain_at(node.lat, node.lon, tick)
            rain += node.live_rain_mm / 60.0  # mm/h -> mm per 1-minute tick
            node.water_level += rain * RAIN_TO_WATER * (0.3 + node.base_flood_risk)
            node.water_level -= DRAINAGE_PER_TICK * (1.2 - node.base_flood_risk)
            node.water_level = max(0.0, min(1.2, node.water_level))
            self._report_crossing(node.name, before, node.hazard)

    def _report_crossing(self, name: str, before: float, after: float) -> None:
        if before < FLOOD_LEVEL <= after:
            self.report("alert", f"{name} is FLOODED (hazard {after:.2f}). Roads closed to trucks.")
        elif before < WARNING_LEVEL <= after:
            self.report("warning", f"{name} water rising (hazard {after:.2f}). Routes marked risky.")
        elif after < WARNING_LEVEL <= before:
            self.report("observation", f"{name} water receding (hazard {after:.2f}). Roads reopening.")

    def inject_hazard(self, node_id: str, severity: float) -> None:
        node = self.world.nodes[node_id]
        before = node.hazard
        node.water_level = severity
        self.report("report", f"Field report: {node.name} hazard set to {severity:.2f}.")
        self._report_crossing(node.name, before, node.hazard)
