"""WeatherAgent: monitors rainfall, forecasts flooding, and sets per-zone hazard.

Signals:

* **Live observations and forecast** from the Open-Meteo API (no key needed):
  current rainfall plus hourly rain forecast for every zone, in one batched
  request, refreshed at most once per ``ttl_seconds``.
* **Drill storm** (drill mode only): a cloudburst band crossing Hyderabad from
  the south-east, so responders can rehearse when the sky is clear.

Rain raises each zone's water level in proportion to how flood-prone it is;
drainage lowers it. The agent also **predicts** each zone's hazard at the end
of a look-ahead window, so other agents can act *before* an area floods.
"""

from __future__ import annotations

import logging
import math
import time

import httpx

from app.agents.base import Agent
from app.data import haversine_km
from app.models import Node
from app.world import World

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
LIVE_FORECAST_HOURS = 3
OUTLOOK_HOURS = 6
CURRENT_FIELDS = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,"
    "cloud_cover,wind_speed_10m,wind_direction_10m,is_day"
)
WARNING_LEVEL = 0.5
FLOOD_LEVEL = 0.8

# Drill storm: a cloudburst band moving from LB Nagar towards Gachibowli.
STORM_START = (17.27, 78.60)
STORM_END = (17.51, 78.33)
STORM_DURATION_TICKS = 360
STORM_PEAK_MM_PER_TICK = 1.7
STORM_RADIUS_KM = 4.0
RAIN_TO_WATER = 0.016
DRAINAGE_PER_TICK = 0.005
DRILL_LOOKAHEAD_TICKS = 45
LIVE_LOOKAHEAD_TICKS = LIVE_FORECAST_HOURS * 60


class WeatherAgent(Agent):
    name = "WeatherAgent"

    def __init__(self, world: World, *, drill: bool, live_fetch: bool, ttl_seconds: float) -> None:
        super().__init__(world)
        self.drill = drill
        self.live_fetch = live_fetch
        self.ttl_seconds = ttl_seconds
        self.lookahead = DRILL_LOOKAHEAD_TICKS if drill else LIVE_LOOKAHEAD_TICKS
        self._last_fetch: float | None = None
        self._live_forecast_mm: dict[str, float] = {}
        self._forecast_flagged: set[str] = set()
        self.live_status = "pending" if live_fetch else "disabled"
        self.conditions: dict[str, dict] = {}  # zone id -> current observed weather
        self.outlook: list[dict] = []  # next hours at the city centre
        self.observed_at: str | None = None  # observation time reported by the weather service

    # ------------------------------------------------------------------ #
    # Drill storm
    # ------------------------------------------------------------------ #
    def storm_position(self, tick: int) -> tuple[float, float] | None:
        if not self.drill or tick > STORM_DURATION_TICKS:
            return None
        city = self.world.city
        start, end = (city.storm_start, city.storm_end) if city else (STORM_START, STORM_END)
        t = tick / STORM_DURATION_TICKS
        return start[0] + (end[0] - start[0]) * t, start[1] + (end[1] - start[1]) * t

    def storm_rain_at(self, lat: float, lon: float, tick: int) -> float:
        """Drill rain in mm for one tick at a location (Gaussian rain band)."""
        centre = self.storm_position(tick)
        if centre is None:
            return 0.0
        ramp = min(1.0, tick / (STORM_DURATION_TICKS * 0.15) + 0.2)
        d = haversine_km(lat, lon, *centre)
        return STORM_PEAK_MM_PER_TICK * ramp * math.exp(-(d * d) / (2 * STORM_RADIUS_KM**2))

    # ------------------------------------------------------------------ #
    # Live weather (Open-Meteo, batched: one HTTP call for every zone)
    # ------------------------------------------------------------------ #
    async def refresh_live(self, client: httpx.AsyncClient | None = None) -> None:
        if not self.live_fetch:
            return
        if self._last_fetch is not None and time.monotonic() - self._last_fetch < self.ttl_seconds:
            return
        self._last_fetch = time.monotonic()
        nodes = list(self.world.nodes.values())
        params = {
            "latitude": ",".join(f"{n.lat:.4f}" for n in nodes),
            "longitude": ",".join(f"{n.lon:.4f}" for n in nodes),
            "current": CURRENT_FIELDS,
            "hourly": "precipitation,temperature_2m,precipitation_probability,weather_code",
            "forecast_hours": str(OUTLOOK_HOURS),
            "timezone": "auto",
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
                hourly = reading.get("hourly", {}).get("precipitation") or []
                self._live_forecast_mm[node.id] = float(sum(v or 0.0 for v in hourly[:LIVE_FORECAST_HOURS]))
                self.conditions[node.id] = _current_conditions(current)
            centre = readings[self._centre_index(nodes)] if readings else {}
            self.outlook = _outlook(centre.get("hourly", {}))
            self.observed_at = centre.get("current", {}).get("time")
            self.live_status = "ok"
            wettest = max(nodes, key=lambda n: n.live_rain_mm + self._live_forecast_mm.get(n.id, 0.0))
            self.report(
                "observation",
                f"Live weather for {len(nodes)} zones: wettest is {wettest.name} "
                f"({wettest.live_rain_mm:.1f} mm/h now, "
                f"{self._live_forecast_mm.get(wettest.id, 0.0):.1f} mm forecast next {LIVE_FORECAST_HOURS} h).",
            )
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            self.live_status = "unavailable"
            logger.warning("Open-Meteo fetch failed: %s", exc)

    @staticmethod
    def _centre_index(nodes: list[Node]) -> int:
        lat = sum(n.lat for n in nodes) / len(nodes)
        lon = sum(n.lon for n in nodes) / len(nodes)
        return min(range(len(nodes)), key=lambda i: (nodes[i].lat - lat) ** 2 + (nodes[i].lon - lon) ** 2)

    def city_summary(self) -> dict | None:
        """City-wide 'weather now': averages across all zones plus the most common sky condition."""
        if not self.conditions:
            return None
        rows = list(self.conditions.values())

        def avg(key: str) -> float | None:
            values = [r[key] for r in rows if r.get(key) is not None]
            return round(sum(values) / len(values), 1) if values else None

        codes = [r["code"] for r in rows if r.get("code") is not None]
        temps = [r["temp_c"] for r in rows if r.get("temp_c") is not None]
        wettest_id = max(self.conditions, key=lambda k: self.conditions[k].get("rain_mm") or 0)
        return {
            "observed_at": self.observed_at,
            "temp_c": avg("temp_c"),
            "feels_c": avg("feels_c"),
            "humidity": avg("humidity"),
            "wind_kmh": avg("wind_kmh"),
            "wind_dir": avg("wind_dir"),
            "rain_mm": avg("rain_mm"),
            "cloud": avg("cloud"),
            "code": max(set(codes), key=codes.count) if codes else None,
            "is_day": rows[0].get("is_day"),
            "temp_min": min(temps) if temps else None,
            "temp_max": max(temps) if temps else None,
            "wettest": self.world.nodes[wettest_id].name,
            "outlook": self.outlook,
        }

    # ------------------------------------------------------------------ #
    def step(self) -> None:
        tick = self.world.tick
        for node in self.world.nodes.values():
            before = node.hazard
            rain = self.storm_rain_at(node.lat, node.lon, tick) + node.live_rain_mm / 60.0
            node.water_level += rain * RAIN_TO_WATER * (0.3 + node.base_flood_risk)
            node.water_level -= DRAINAGE_PER_TICK * (1.2 - node.base_flood_risk)
            node.water_level = max(0.0, min(1.2, node.water_level))
            self._report_crossing(node, before)
            self._forecast(node)

    def _forecast(self, node: Node) -> None:
        """Expected hazard ``lookahead`` minutes from now."""
        tick = self.world.tick
        storm_mm = sum(self.storm_rain_at(node.lat, node.lon, tick + k) * 5 for k in range(5, self.lookahead + 1, 5))
        live_mm = self._live_forecast_mm.get(node.id, node.live_rain_mm * LIVE_FORECAST_HOURS)
        live_mm *= self.lookahead / LIVE_LOOKAHEAD_TICKS
        node.forecast_mm = round(storm_mm + live_mm, 1)
        gain = node.forecast_mm * RAIN_TO_WATER * (0.3 + node.base_flood_risk)
        drain = DRAINAGE_PER_TICK * self.lookahead * (1.2 - node.base_flood_risk)
        node.predicted_hazard = round(max(0.0, min(1.0, node.water_level + gain - drain)), 3)
        if node.predicted_hazard >= FLOOD_LEVEL and node.hazard < WARNING_LEVEL:
            if node.id not in self._forecast_flagged:
                self._forecast_flagged.add(node.id)
                self.report(
                    "forecast",
                    f"Forecast: {node.name} likely to flood within ~{self.lookahead} min "
                    f"({node.forecast_mm:.0f} mm expected). Pre-positioning advised.",
                )
                self.world.notify(
                    f"Flood forecast: {node.name}",
                    f"{node.name} likely to flood within ~{self.lookahead} min "
                    f"({node.forecast_mm:.0f} mm rain expected).",
                )
        elif node.predicted_hazard < WARNING_LEVEL:
            self._forecast_flagged.discard(node.id)

    def _report_crossing(self, node: Node, before: float) -> None:
        name, after = node.name, node.hazard
        if before < FLOOD_LEVEL <= after:
            self.report("alert", f"{name} is FLOODED (hazard {after:.2f}). Roads closed to trucks.")
            self.world.raise_emergency(
                node.id, "flood", f"{name} is flooded. Roads closed to trucks; boats and drones take over."
            )
        elif before < WARNING_LEVEL <= after:
            self.report("warning", f"{name} water rising (hazard {after:.2f}). Routes marked risky.")
        elif after < WARNING_LEVEL <= before:
            self.report("observation", f"{name} water receding (hazard {after:.2f}). Roads reopening.")

    def inject_hazard(self, node_id: str, severity: float) -> None:
        node = self.world.nodes[node_id]
        before = node.hazard
        node.water_level = severity
        self.report("report", f"Field report: {node.name} hazard set to {severity:.2f}.")
        self._report_crossing(node, before)


def _num(value: object) -> float | None:
    try:
        return None if value is None else float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _current_conditions(current: dict) -> dict:
    return {
        "temp_c": _num(current.get("temperature_2m")),
        "feels_c": _num(current.get("apparent_temperature")),
        "humidity": _num(current.get("relative_humidity_2m")),
        "rain_mm": _num(current.get("precipitation")),
        "code": int(current["weather_code"]) if current.get("weather_code") is not None else None,
        "cloud": _num(current.get("cloud_cover")),
        "wind_kmh": _num(current.get("wind_speed_10m")),
        "wind_dir": _num(current.get("wind_direction_10m")),
        "is_day": bool(current.get("is_day", 1)),
    }


def _outlook(hourly: dict) -> list[dict]:
    times = hourly.get("time") or []
    return [
        {
            "time": t,
            "temp_c": _num((hourly.get("temperature_2m") or [None] * len(times))[i]),
            "rain_mm": _num((hourly.get("precipitation") or [None] * len(times))[i]),
            "rain_chance": _num((hourly.get("precipitation_probability") or [None] * len(times))[i]),
            "code": (hourly.get("weather_code") or [None] * len(times))[i],
        }
        for i, t in enumerate(times[:OUTLOOK_HOURS])
    ]
