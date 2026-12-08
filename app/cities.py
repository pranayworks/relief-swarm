"""City scenarios: the hand-curated Hyderabad network, or any city built on demand.

For any other city the network is generated from real, open data:

* **Location**: Open-Meteo geocoding (``name`` → lat/lon, state, country).
* **Areas**: OpenStreetMap neighbourhoods / suburbs around the centre
  (Overpass API), picked to cover the city evenly.
* **Flood risk**: real ground elevation (Open-Meteo elevation API): the
  lower an area sits relative to the rest of the city, the more flood-prone.
* **Roads**: each area linked to its nearest neighbours (always connected);
  real road shapes and distances are then loaded by ``app.roads``.
* **Depots / fleet / shelters**: depots on the highest, safest ground; boats
  at the most flood-prone areas; shelters in the low-lying half. Stock
  levels and populations are planning defaults that suppliers and
  responders overwrite with real figures from the dashboard.

Nothing is invented when data is missing: if areas can't be loaded the
request fails with a clear error instead of showing a fake city.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field

import httpx

from app import data
from app.data import haversine_km
from app.models import VehicleKind

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)
PHOTON_URL = "https://photon.komoot.io/api/"
AREA_RADIUS_M = 16_000
REQUEST_TIMEOUT = 20.0
MAX_AREAS = 18
MIN_SPACING_KM = 1.2
NEIGHBOURS = 3
USER_AGENT = {"User-Agent": "ReliefSwarm/1.0 (emergency logistics demo)"}
MIN_AREAS = 5
logger = logging.getLogger(__name__)

# Dropdown list: Indian cities grouped by state (geocoded inside India so e.g. Kochi isn't Japan).
CITY_GROUPS: dict[str, tuple[str, ...]] = {
    "Telangana": ("Hyderabad", "Warangal", "Karimnagar", "Nizamabad", "Khammam"),
    "Andhra Pradesh": ("Visakhapatnam", "Vijayawada", "Guntur", "Tirupati", "Nellore", "Kakinada"),
    "Karnataka": ("Bengaluru", "Mysuru", "Mangaluru", "Hubballi"),
    "Tamil Nadu": ("Chennai", "Coimbatore", "Madurai", "Tiruchirappalli"),
    "Kerala": ("Kochi", "Thiruvananthapuram", "Kozhikode"),
    "Maharashtra": ("Mumbai", "Pune", "Nagpur", "Nashik"),
    "Gujarat": ("Ahmedabad", "Surat", "Vadodara"),
    "Delhi NCR": ("Delhi", "Gurugram", "Noida"),
    "West Bengal": ("Kolkata",),
    "Odisha": ("Bhubaneswar", "Cuttack"),
    "Assam": ("Guwahati",),
    "Bihar": ("Patna",),
    "Uttar Pradesh": ("Lucknow", "Prayagraj", "Varanasi"),
    "Rajasthan": ("Jaipur",),
    "Madhya Pradesh": ("Bhopal", "Indore"),
    "Punjab & Chandigarh": ("Chandigarh", "Ludhiana"),
    "Uttarakhand": ("Dehradun",),
    "Jammu & Kashmir": ("Srinagar",),
}
QUICK_PICKS: tuple[str, ...] = tuple(city for group in CITY_GROUPS.values() for city in group)

# Alert languages (besides English) by Indian state.
STATE_LANGUAGES: dict[str, tuple[str, ...]] = {
    "Telangana": ("Telugu", "Urdu"), "Andhra Pradesh": ("Telugu",), "Karnataka": ("Kannada",),
    "Tamil Nadu": ("Tamil",), "Kerala": ("Malayalam",), "Maharashtra": ("Marathi", "Hindi"),
    "West Bengal": ("Bengali",), "Gujarat": ("Gujarati",), "Punjab": ("Punjabi",), "Odisha": ("Odia",),
    "Assam": ("Assamese",),
}  # fmt: skip


class CityError(RuntimeError):
    """The city could not be found or its areas could not be loaded."""


@dataclass
class CityScenario:
    key: str
    name: str
    region: str
    country: str
    lat: float
    lon: float
    nodes: list[tuple[str, str, float, float, float]]
    edges: list[tuple[str, str]]
    suppliers: list[tuple[str, str, str, dict[str, int]]]
    vehicles: list[tuple[str, VehicleKind, int, float, str]]
    shelters: dict[str, int]
    local_names: dict[str, str] = field(default_factory=dict)
    languages: tuple[str, ...] = ()
    source: str = "openstreetmap"
    storm_start: tuple[float, float] = (0.0, 0.0)
    storm_end: tuple[float, float] = (0.0, 0.0)
    initial_wetness: float = data.DRILL_INITIAL_WETNESS


def hyderabad() -> CityScenario:
    lat = sum(n[2] for n in data._NODES) / len(data._NODES)
    lon = sum(n[3] for n in data._NODES) / len(data._NODES)
    return CityScenario(
        key="hyderabad", name="Hyderabad", region="Telangana", country="India", lat=lat, lon=lon,
        nodes=list(data._NODES), edges=list(data._EDGES), suppliers=list(data._SUPPLIERS),
        vehicles=list(data._VEHICLES), shelters=dict(data.SHELTER_POPULATION),
        local_names=dict(data.TELUGU_NAMES), languages=("Telugu", "Urdu"), source="curated",
        storm_start=(17.27, 78.60), storm_end=(17.51, 78.33),
    )  # fmt: skip


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40]


# --------------------------------------------------------------------------- #
# Building a city from open data
# --------------------------------------------------------------------------- #
async def geocode(client: httpx.AsyncClient, query: str, country: str | None = None) -> dict:
    params = {"name": query, "count": 1, "language": "en", "format": "json"}
    if country:
        params["countryCode"] = country
    response = await client.get(GEOCODE_URL, params=params)
    response.raise_for_status()
    results = response.json().get("results") or []
    if not results:
        raise CityError(f"Couldn't find a place called '{query}'.")
    return results[0]


async def fetch_areas(client: httpx.AsyncClient, lat: float, lon: float) -> list[tuple[str, float, float]]:
    """Named neighbourhoods around the centre from OpenStreetMap (Overpass mirrors)."""
    query = (
        "[out:json][timeout:25];"
        f'node["place"~"^(suburb|neighbourhood|quarter|town|village|locality)$"](around:{AREA_RADIUS_M},{lat},{lon});'
        "out body 500;"
    )
    errors = []
    for url in OVERPASS_URLS:
        try:
            response = await client.post(url, data={"data": query}, headers=USER_AGENT, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            areas = []
            for element in response.json().get("elements", []):
                tags = element.get("tags", {})
                name = tags.get("name:en") or tags.get("name")
                if name and "lat" in element and "lon" in element:
                    areas.append((name.strip(), float(element["lat"]), float(element["lon"])))
            if areas:
                return areas
            errors.append(f"{url}: no areas")
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            errors.append(f"{url}: {type(exc).__name__}")
    logger.warning("Overpass found no areas: %s", "; ".join(errors))
    return []


async def fetch_areas_photon(
    client: httpx.AsyncClient, city: str, lat: float, lon: float
) -> list[tuple[str, float, float]]:
    """Second OpenStreetMap source (Photon search) used when Overpass is busy or sparse."""
    params = [("q", city), ("lat", f"{lat}"), ("lon", f"{lon}"), ("limit", "80"), ("lang", "en")]
    params += [("osm_tag", f"place:{kind}") for kind in ("suburb", "neighbourhood", "quarter", "locality", "village")]
    try:
        response = await client.get(PHOTON_URL, params=params, headers=USER_AGENT, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        areas = []
        for feat in response.json().get("features", []):
            name = feat.get("properties", {}).get("name")
            coords = feat.get("geometry", {}).get("coordinates") or []
            if name and len(coords) == 2:
                a_lon, a_lat = float(coords[0]), float(coords[1])
                if haversine_km(lat, lon, a_lat, a_lon) <= AREA_RADIUS_M / 1000 * 1.3:
                    areas.append((name.strip(), a_lat, a_lon))
        return areas
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Photon area search failed: %s", type(exc).__name__)
        return []


async def fetch_elevations(client: httpx.AsyncClient, points: list[tuple[float, float]]) -> list[float] | None:
    params = {
        "latitude": ",".join(f"{lat:.5f}" for lat, _ in points),
        "longitude": ",".join(f"{lon:.5f}" for _, lon in points),
    }
    try:
        response = await client.get(ELEVATION_URL, params=params)
        response.raise_for_status()
        values = response.json().get("elevation") or []
        return [float(v) for v in values] if len(values) == len(points) else None
    except (httpx.HTTPError, ValueError, TypeError):
        return None


def pick_areas(candidates: list[tuple[str, float, float]], lat: float, lon: float) -> list[tuple[str, float, float]]:
    """Choose up to MAX_AREAS well-spread areas, starting from the centre (farthest-point sampling)."""
    seen: set[str] = set()
    unique = []
    for name, a_lat, a_lon in candidates:
        if slug(name) and slug(name) not in seen:  # Latin-script names only (needed for ids)
            seen.add(slug(name))
            unique.append((name, a_lat, a_lon))
    if not unique:
        return []
    picked = [min(unique, key=lambda c: haversine_km(lat, lon, c[1], c[2]))]
    while len(picked) < MAX_AREAS:
        best, best_gap = None, 0.0
        for cand in unique:
            gap = min(haversine_km(cand[1], cand[2], p[1], p[2]) for p in picked)
            if gap > best_gap:
                best, best_gap = cand, gap
        if best is None or best_gap < MIN_SPACING_KM:
            break
        picked.append(best)
    return picked


def link_areas(points: dict[str, tuple[float, float]]) -> list[tuple[str, str]]:
    """Connect each area to its nearest neighbours, then join any separate clusters."""
    ids = list(points)
    dist = {(a, b): haversine_km(*points[a], *points[b]) for a in ids for b in ids if a < b}

    def d(a: str, b: str) -> float:
        return dist[(a, b) if a < b else (b, a)]

    edges: set[tuple[str, str]] = set()
    for a in ids:
        for b in sorted((x for x in ids if x != a), key=lambda x: d(a, x))[:NEIGHBOURS]:
            edges.add((a, b) if a < b else (b, a))
    parent = {i: i for i in ids}

    def find(i: str) -> str:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in edges:
        parent[find(a)] = find(b)
    for (a, b), _ in sorted(dist.items(), key=lambda kv: kv[1]):  # Kruskal-style bridging
        if find(a) != find(b):
            edges.add((a, b))
            parent[find(a)] = find(b)
    return sorted(edges)


def _spread(ids: list[str], points: dict[str, tuple[float, float]], count: int) -> list[str]:
    chosen = ids[:1]
    while len(chosen) < min(count, len(ids)):
        chosen.append(max((i for i in ids if i not in chosen),
                          key=lambda i: min(haversine_km(*points[i], *points[c]) for c in chosen)))  # fmt: skip
    return chosen


async def build_city(query: str, client: httpx.AsyncClient | None = None, country: str | None = None) -> CityScenario:
    own = client is None
    client = client or httpx.AsyncClient(timeout=REQUEST_TIMEOUT, headers=USER_AGENT)
    try:
        place = await geocode(client, query, country)
        lat, lon = float(place["latitude"]), float(place["longitude"])
        city_name = place.get("name", query)
        candidates = await fetch_areas(client, lat, lon)
        picked = pick_areas(candidates, lat, lon)
        if len(picked) < MIN_AREAS:  # Overpass busy or sparse here: add the second OpenStreetMap source
            candidates += await fetch_areas_photon(client, city_name, lat, lon)
            picked = pick_areas(candidates, lat, lon)
        logger.info("City %s: %d candidate areas, %d picked", city_name, len(candidates), len(picked))
        if len(picked) < MIN_AREAS:
            raise CityError(
                f"Couldn't load enough areas for {city_name} right now: the free OpenStreetMap services are "
                f"busy or have few named neighbourhoods there ({len(picked)} found). Please try again in a minute."
            )
        elevations = await fetch_elevations(client, [(a[1], a[2]) for a in picked])
    finally:
        if own:
            await client.aclose()

    if elevations:
        low, high = min(elevations), max(elevations)
        span = max(high - low, 1.0)
        risks = [round(0.2 + 0.7 * (high - e) / span, 2) for e in elevations]  # lowest ground = riskiest
    else:
        risks = [0.5] * len(picked)

    ids, used = [], set()
    for i, (name, _, _) in enumerate(picked):
        base = slug(name) or f"area_{i}"
        node_id = base if base not in used else f"{base}_{i}"
        used.add(node_id)
        ids.append(node_id)
    nodes = [(ids[i], picked[i][0], picked[i][1], picked[i][2], risks[i]) for i in range(len(picked))]
    points = {n[0]: (n[2], n[3]) for n in nodes}
    by_safety = [n[0] for n in sorted(nodes, key=lambda n: n[4])]  # highest ground first
    by_risk = list(reversed(by_safety))

    depots = _spread(by_safety[: max(4, len(by_safety) // 2)], points, 4)
    names = {n[0]: n[1] for n in nodes}
    stock = [
        {"water": 3000, "food": 2000, "medical": 300, "blankets": 800},
        {"water": 1500, "food": 3500, "medical": 150, "blankets": 400},
        {"water": 600, "food": 300, "medical": 1200, "blankets": 200},
        {"water": 1200, "food": 900, "medical": 250, "blankets": 1000},
    ]
    suppliers = [(f"sup_{d}", f"Relief depot · {names[d]}", d, dict(stock[i])) for i, d in enumerate(depots)]
    vehicles = [
        ("TRK-1", VehicleKind.TRUCK, 400, 0.6, depots[0]),
        ("TRK-2", VehicleKind.TRUCK, 400, 0.6, depots[1 % len(depots)]),
        ("TRK-3", VehicleKind.TRUCK, 400, 0.6, depots[2 % len(depots)]),
        ("VAN-1", VehicleKind.VAN, 150, 0.8, depots[3 % len(depots)]),
        ("VAN-2", VehicleKind.VAN, 150, 0.8, depots[0]),
        ("BOAT-1", VehicleKind.BOAT, 120, 0.4, by_risk[0]),
        ("BOAT-2", VehicleKind.BOAT, 120, 0.4, by_risk[1]),
        ("DRN-1", VehicleKind.DRONE, 40, 1.5, depots[1 % len(depots)]),
        ("DRN-2", VehicleKind.DRONE, 40, 1.5, depots[2 % len(depots)]),
    ]
    shelters = {zone: 600 for zone in by_risk[: min(9, max(3, len(by_risk) // 2))]}
    region, country = place.get("admin1", ""), place.get("country", "")
    languages = STATE_LANGUAGES.get(region, ("Hindi",)) if country == "India" else ()
    drift = 0.12 * max(0.6, math.cos(math.radians(lat)))
    return CityScenario(
        key=slug(f"{place.get('name', query)}_{region}") or "city",
        name=place.get("name", query), region=region, country=country, lat=lat, lon=lon,
        nodes=nodes, edges=link_areas(points), suppliers=suppliers, vehicles=vehicles, shelters=shelters,
        languages=languages, source="openstreetmap",
        storm_start=(lat - 0.12, lon + 0.14), storm_end=(lat + 0.12, lon - drift - 0.02),
    )  # fmt: skip
