"""Real road geometry and distances for every road segment in the network.

Providers, tried in order:

1. **Google Maps Routes API** (``GOOGLE_MAPS_API_KEY`` set): road-accurate
   polylines and driving distances.
2. **OSRM** public routing over OpenStreetMap (no key).
3. Straight line (offline fallback): the app keeps working without network.

Geometry is fetched once at start-up, concurrently, then cached in memory.
Vehicles are drawn along these real roads with their true heading.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from app.models import Edge, Node

logger = logging.getLogger(__name__)

GOOGLE_ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving"
MAX_CONCURRENT = 4
TIMEOUT_SECONDS = 6.0

LatLon = list[float]


def decode_polyline(encoded: str) -> list[LatLon]:
    """Decode a Google encoded polyline (precision 5) into [lat, lon] pairs."""
    coords: list[LatLon] = []
    index = lat = lon = 0
    while index < len(encoded):
        for is_lat in (True, False):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if is_lat:
                lat += delta
            else:
                lon += delta
        coords.append([lat / 1e5, lon / 1e5])
    return coords


async def _google(client: httpx.AsyncClient, key: str, a: Node, b: Node) -> tuple[list[LatLon], float]:
    body = {
        "origin": {"location": {"latLng": {"latitude": a.lat, "longitude": a.lon}}},
        "destination": {"location": {"latLng": {"latitude": b.lat, "longitude": b.lon}}},
        "travelMode": "DRIVE",
    }
    headers = {"X-Goog-Api-Key": key, "X-Goog-FieldMask": "routes.distanceMeters,routes.polyline.encodedPolyline"}
    response = await client.post(GOOGLE_ROUTES_URL, json=body, headers=headers)
    response.raise_for_status()
    route = response.json()["routes"][0]
    return decode_polyline(route["polyline"]["encodedPolyline"]), route["distanceMeters"] / 1000


async def _osrm(client: httpx.AsyncClient, a: Node, b: Node) -> tuple[list[LatLon], float]:
    url = f"{OSRM_URL}/{a.lon:.5f},{a.lat:.5f};{b.lon:.5f},{b.lat:.5f}"
    response = await client.get(url, params={"overview": "full", "geometries": "geojson"})
    response.raise_for_status()
    route = response.json()["routes"][0]
    return [[lat, lon] for lon, lat in route["geometry"]["coordinates"]], route["distance"] / 1000


class RoadGeometry:
    """Holds the shape of each road (keyed ``"a|b"``, drawn from a to b)."""

    def __init__(self) -> None:
        self.shapes: dict[str, list[LatLon]] = {}
        self.km: dict[str, float] = {}
        self.provider = "straight"
        self.version = 0

    def apply_km(self, edges: list[Edge]) -> None:
        """Re-apply real road distances to a freshly built road network."""
        for edge in edges:
            if self.key(edge) in self.km:
                edge.km = self.km[self.key(edge)]

    @staticmethod
    def key(edge: Edge) -> str:
        return f"{edge.a}|{edge.b}"

    def straight(self, nodes: dict[str, Node], edges: list[Edge]) -> None:
        for edge in edges:
            if self.key(edge) in self.shapes:
                continue
            a, b = nodes[edge.a], nodes[edge.b]
            self.shapes[self.key(edge)] = [[a.lat, a.lon], [b.lat, b.lon]]

    async def load(
        self,
        nodes: dict[str, Node],
        edges: list[Edge],
        *,
        google_key: str | None,
        client: httpx.AsyncClient | None = None,
    ) -> str:
        """Fetch real geometry; update ``edge.km`` with real road distance."""
        self.straight(nodes, edges)
        own = client is None
        client = client or httpx.AsyncClient(timeout=TIMEOUT_SECONDS)
        limiter = asyncio.Semaphore(MAX_CONCURRENT)
        providers: list[tuple[str, Any]] = []
        if google_key:
            providers.append(("google", lambda a, b: _google(client, google_key, a, b)))
        providers.append(("osrm", lambda a, b: _osrm(client, a, b)))

        async def fetch(edge: Edge) -> str | None:
            async with limiter:
                for name, provider in providers:
                    try:
                        shape, km = await provider(nodes[edge.a], nodes[edge.b])
                    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
                        logger.info("Road geometry via %s failed for %s: %s", name, self.key(edge), exc)
                        continue
                    if len(shape) >= 2 and 0 < km < 60:
                        self.shapes[self.key(edge)] = shape
                        edge.km = self.km[self.key(edge)] = round(km, 2)
                        return name
                return None

        try:
            results = await asyncio.gather(*(fetch(edge) for edge in edges))
        finally:
            if own:
                await client.aclose()
        used = [r for r in results if r]
        if used:
            self.provider = max(set(used), key=used.count)
            self.version += 1
        logger.info("Road geometry: %d/%d roads from %s", len(used), len(edges), self.provider)
        return self.provider
