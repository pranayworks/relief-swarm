"""Seed scenario: monsoon flooding in Hyderabad, India.

Coordinates are real neighbourhood centroids. ``base_flood_risk`` reflects how
flood-prone an area is: the Musi river belt (Malakpet, Chaderghat), the old
city (Falaknuma, Chandrayangutta) and the Tolichowki lake beds flooded badly
in October 2020. Road distances are great-circle distance x a 1.3 road factor
unless real distances from the Google Maps Routes API are loaded.
"""

from __future__ import annotations

import math

from app.models import Edge, Node, Supplier, Vehicle, VehicleKind

CITY = "Hyderabad"
ROAD_FACTOR = 1.3
DRILL_INITIAL_WETNESS = 0.5  # drill: soil already saturated from days of rain

# id, display name, lat, lon, base flood risk
_NODES: list[tuple[str, str, float, float, float]] = [
    ("miyapur", "Miyapur", 17.4968, 78.3614, 0.25),
    ("kukatpally", "Kukatpally", 17.4849, 78.4138, 0.45),
    ("gachibowli", "Gachibowli", 17.4401, 78.3489, 0.20),
    ("hitech_city", "HITEC City", 17.4435, 78.3772, 0.30),
    ("ameerpet", "Ameerpet", 17.4375, 78.4483, 0.40),
    ("begumpet", "Begumpet", 17.4447, 78.4664, 0.45),
    ("secunderabad", "Secunderabad", 17.4399, 78.4983, 0.35),
    ("khairatabad", "Khairatabad", 17.4116, 78.4609, 0.60),
    ("tolichowki", "Tolichowki", 17.3950, 78.4100, 0.80),
    ("mehdipatnam", "Mehdipatnam", 17.3916, 78.4398, 0.50),
    ("koti", "Koti", 17.3850, 78.4867, 0.50),
    ("charminar", "Charminar", 17.3616, 78.4747, 0.60),
    ("malakpet", "Malakpet", 17.3752, 78.5030, 0.75),
    ("dilsukhnagar", "Dilsukhnagar", 17.3687, 78.5247, 0.55),
    ("uppal", "Uppal", 17.4058, 78.5591, 0.35),
    ("lb_nagar", "LB Nagar", 17.3457, 78.5522, 0.65),
    ("falaknuma", "Falaknuma", 17.3313, 78.4729, 0.85),
    ("chandrayangutta", "Chandrayangutta", 17.3070, 78.4870, 0.85),
]

# Telugu names, used by the request parser and shown in the zone table.
TELUGU_NAMES: dict[str, str] = {
    "miyapur": "మియాపూర్",
    "kukatpally": "కూకట్‌పల్లి",
    "gachibowli": "గచ్చిబౌలి",
    "hitech_city": "హైటెక్ సిటీ",
    "ameerpet": "అమీర్‌పేట్",
    "begumpet": "బేగంపేట్",
    "secunderabad": "సికింద్రాబాద్",
    "khairatabad": "ఖైరతాబాద్",
    "tolichowki": "టోలిచౌకి",
    "mehdipatnam": "మెహదీపట్నం",
    "koti": "కోఠి",
    "charminar": "చార్మినార్",
    "malakpet": "మలక్‌పేట్",
    "dilsukhnagar": "దిల్‌సుఖ్‌నగర్",
    "uppal": "ఉప్పల్",
    "lb_nagar": "ఎల్‌బీ నగర్",
    "falaknuma": "ఫలక్‌నుమా",
    "chandrayangutta": "చాంద్రాయణగుట్ట",
}

_EDGES: list[tuple[str, str]] = [
    ("miyapur", "kukatpally"),
    ("miyapur", "gachibowli"),
    ("kukatpally", "hitech_city"),
    ("kukatpally", "ameerpet"),
    ("gachibowli", "hitech_city"),
    ("gachibowli", "tolichowki"),
    ("hitech_city", "ameerpet"),
    ("hitech_city", "tolichowki"),
    ("tolichowki", "mehdipatnam"),
    ("mehdipatnam", "khairatabad"),
    ("mehdipatnam", "charminar"),
    ("ameerpet", "begumpet"),
    ("ameerpet", "khairatabad"),
    ("begumpet", "secunderabad"),
    ("khairatabad", "secunderabad"),
    ("khairatabad", "koti"),
    ("koti", "secunderabad"),
    ("koti", "charminar"),
    ("koti", "malakpet"),
    ("charminar", "falaknuma"),
    ("falaknuma", "chandrayangutta"),
    ("chandrayangutta", "lb_nagar"),
    ("malakpet", "dilsukhnagar"),
    ("dilsukhnagar", "lb_nagar"),
    ("dilsukhnagar", "uppal"),
    ("secunderabad", "uppal"),
    ("uppal", "lb_nagar"),
]

# Regional suppliers (warehouses, godowns, wholesale markets) and starting stock.
_SUPPLIERS: list[tuple[str, str, str, dict[str, int]]] = [
    (
        "sup_kukatpally",
        "Kukatpally Wholesale Depot",
        "kukatpally",
        {"water": 3000, "food": 2000, "medical": 300, "blankets": 800},
    ),
    (
        "sup_secunderabad",
        "FCI Godown Secunderabad",
        "secunderabad",
        {"water": 1500, "food": 3500, "medical": 150, "blankets": 400},
    ),
    (
        "sup_koti",
        "Koti Medical Wholesale Market",
        "koti",
        {"water": 600, "food": 300, "medical": 1200, "blankets": 200},
    ),
    (
        "sup_gachibowli",
        "Gachibowli Relief Warehouse",
        "gachibowli",
        {"water": 1200, "food": 900, "medical": 250, "blankets": 1000},
    ),
    (
        "sup_lb_nagar",
        "LB Nagar Distribution Hub",
        "lb_nagar",
        {"water": 1000, "food": 1200, "medical": 200, "blankets": 600},
    ),
]

# id, kind, capacity (units), km per tick (1 tick = 1 minute), start node
_VEHICLES: list[tuple[str, VehicleKind, int, float, str]] = [
    ("TRK-1", VehicleKind.TRUCK, 400, 0.6, "kukatpally"),
    ("TRK-2", VehicleKind.TRUCK, 400, 0.6, "secunderabad"),
    ("TRK-3", VehicleKind.TRUCK, 400, 0.6, "gachibowli"),
    ("VAN-1", VehicleKind.VAN, 150, 0.8, "koti"),
    ("VAN-2", VehicleKind.VAN, 150, 0.8, "ameerpet"),
    ("BOAT-1", VehicleKind.BOAT, 120, 0.4, "khairatabad"),  # DRF boats at Hussain Sagar
    ("BOAT-2", VehicleKind.BOAT, 120, 0.4, "malakpet"),
]

# Relief shelters and estimated displaced people (drives automatic orders).
SHELTER_POPULATION: dict[str, int] = {
    "tolichowki": 1100,
    "falaknuma": 1000,
    "chandrayangutta": 900,
    "malakpet": 900,
    "charminar": 800,
    "khairatabad": 600,
    "lb_nagar": 700,
    "mehdipatnam": 500,
    "dilsukhnagar": 500,
}
SHELTERS: tuple[str, ...] = tuple(SHELTER_POPULATION)

# Water bodies drawn on the map: the Musi river (west to east) and Hussain Sagar.
MUSI_RIVER: list[tuple[float, float]] = [
    (17.3800, 78.3700),
    (17.3720, 78.4000),
    (17.3690, 78.4300),
    (17.3660, 78.4600),
    (17.3710, 78.4800),
    (17.3740, 78.4930),
    (17.3690, 78.5100),
    (17.3640, 78.5300),
    (17.3760, 78.5500),
    (17.3850, 78.5700),
]
HUSSAIN_SAGAR = {"lat": 17.4239, "lon": 78.4738, "radius_km": 1.3}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def build_nodes(initial_wetness: float = 0.0) -> dict[str, Node]:
    return {
        n[0]: Node(id=n[0], name=n[1], lat=n[2], lon=n[3], base_flood_risk=n[4], water_level=n[4] * initial_wetness)
        for n in _NODES
    }


def build_edges(nodes: dict[str, Node]) -> list[Edge]:
    edges = []
    for a, b in _EDGES:
        na, nb = nodes[a], nodes[b]
        km = round(haversine_km(na.lat, na.lon, nb.lat, nb.lon) * ROAD_FACTOR, 2)
        edges.append(Edge(a=a, b=b, km=km))
    return edges


def build_suppliers() -> dict[str, Supplier]:
    return {s[0]: Supplier(id=s[0], name=s[1], node_id=s[2], stock=dict(s[3])) for s in _SUPPLIERS}


def build_vehicles() -> dict[str, Vehicle]:
    return {v[0]: Vehicle(id=v[0], kind=v[1], capacity=v[2], km_per_tick=v[3], node_id=v[4]) for v in _VEHICLES}


def nearest_node(nodes: dict[str, Node], lat: float, lon: float) -> tuple[str, float]:
    """Closest zone to a GPS fix and its distance in km."""
    best_id, best_km = "", float("inf")
    for node in nodes.values():
        km = haversine_km(lat, lon, node.lat, node.lon)
        if km < best_km:
            best_id, best_km = node.id, km
    return best_id, best_km
