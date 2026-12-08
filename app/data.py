"""Seed scenario: a monsoon flood in Chennai, India.

Coordinates are real neighbourhood centroids. ``base_flood_risk`` reflects
how low-lying an area is (e.g. Velachery and Mudichur flooded badly in 2015
and 2023). Road distances are great-circle distance x a 1.25 road factor.
"""

from __future__ import annotations

import math

from app.models import Edge, Node, Supplier, Vehicle, VehicleKind

ROAD_FACTOR = 1.25
INITIAL_WETNESS = 0.5

# id, display name, lat, lon, base flood risk
_NODES: list[tuple[str, str, float, float, float]] = [
    ("central", "Chennai Central", 13.0827, 80.2707, 0.30),
    ("tiruvottiyur", "Tiruvottiyur", 13.1600, 80.3000, 0.45),
    ("anna_nagar", "Anna Nagar", 13.0850, 80.2101, 0.25),
    ("ambattur", "Ambattur", 13.1143, 80.1548, 0.35),
    ("avadi", "Avadi", 13.1067, 80.0970, 0.20),
    ("porur", "Porur", 13.0382, 80.1565, 0.40),
    ("t_nagar", "T. Nagar", 13.0418, 80.2341, 0.35),
    ("guindy", "Guindy", 13.0067, 80.2206, 0.30),
    ("adyar", "Adyar", 13.0012, 80.2565, 0.55),
    ("velachery", "Velachery", 12.9815, 80.2180, 0.85),
    ("perungudi", "Perungudi", 12.9654, 80.2461, 0.70),
    ("sholinganallur", "Sholinganallur", 12.9010, 80.2279, 0.60),
    ("tambaram", "Tambaram", 12.9249, 80.1000, 0.45),
    ("mudichur", "Mudichur", 12.9100, 80.0690, 0.90),
]

_EDGES: list[tuple[str, str]] = [
    ("central", "tiruvottiyur"),
    ("central", "anna_nagar"),
    ("central", "t_nagar"),
    ("central", "adyar"),
    ("tiruvottiyur", "ambattur"),
    ("anna_nagar", "ambattur"),
    ("anna_nagar", "t_nagar"),
    ("anna_nagar", "porur"),
    ("ambattur", "avadi"),
    ("avadi", "porur"),
    ("porur", "guindy"),
    ("porur", "tambaram"),
    ("t_nagar", "guindy"),
    ("t_nagar", "adyar"),
    ("guindy", "velachery"),
    ("guindy", "tambaram"),
    ("adyar", "velachery"),
    ("adyar", "perungudi"),
    ("velachery", "perungudi"),
    ("velachery", "tambaram"),
    ("perungudi", "sholinganallur"),
    ("sholinganallur", "tambaram"),
    ("tambaram", "mudichur"),
]

# Regional suppliers (warehouses, depots, pharmacies) and their starting stock.
_SUPPLIERS: list[tuple[str, str, str, dict[str, int]]] = [
    (
        "sup_ambattur",
        "Ambattur Industrial Warehouse",
        "ambattur",
        {"water": 3000, "food": 2000, "medical": 300, "blankets": 800},
    ),
    (
        "sup_central",
        "Central Food Corporation Depot",
        "central",
        {"water": 1500, "food": 3500, "medical": 150, "blankets": 400},
    ),
    ("sup_guindy", "Guindy Medical Stores", "guindy", {"water": 600, "food": 300, "medical": 1200, "blankets": 200}),
    ("sup_tambaram", "Tambaram Relief Hub", "tambaram", {"water": 1200, "food": 900, "medical": 250, "blankets": 1000}),
]

# id, kind, capacity (units), km per tick (1 tick = 1 simulated minute), start node
_VEHICLES: list[tuple[str, VehicleKind, int, float, str]] = [
    ("TRK-1", VehicleKind.TRUCK, 400, 0.8, "ambattur"),
    ("TRK-2", VehicleKind.TRUCK, 400, 0.8, "central"),
    ("TRK-3", VehicleKind.TRUCK, 400, 0.8, "tambaram"),
    ("VAN-1", VehicleKind.VAN, 150, 1.0, "guindy"),
    ("VAN-2", VehicleKind.VAN, 150, 1.0, "anna_nagar"),
    ("BOAT-1", VehicleKind.BOAT, 120, 0.5, "adyar"),
    ("BOAT-2", VehicleKind.BOAT, 120, 0.5, "tambaram"),
]

# Relief shelters / requesting points shown in the UI order form.
SHELTERS: tuple[str, ...] = (
    "velachery",
    "mudichur",
    "perungudi",
    "adyar",
    "sholinganallur",
    "tiruvottiyur",
    "porur",
    "t_nagar",
)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def build_nodes() -> dict[str, Node]:
    # Soil is already saturated from days of rain: low-lying zones start wet.
    return {
        n[0]: Node(id=n[0], name=n[1], lat=n[2], lon=n[3], base_flood_risk=n[4], water_level=n[4] * INITIAL_WETNESS)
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
