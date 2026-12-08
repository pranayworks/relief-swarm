"""Domain objects (internal state) and validated API schemas."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator

DATA_URL_MAX = 560_000  # ~400 KB image as base64

# The four essential supply categories the swarm moves around.
ITEM_TYPES: tuple[str, ...] = ("water", "food", "medical", "blankets")
ItemType = Literal["water", "food", "medical", "blankets"]


class Priority(int, Enum):
    """Lower value = more urgent. Used directly as a sort key."""

    CRITICAL = 0
    HIGH = 1
    NORMAL = 2


class OrderStatus(StrEnum):
    PENDING = "pending"
    BLOCKED = "blocked"  # destination currently unreachable
    DISPATCHED = "dispatched"
    DELIVERED = "delivered"


class VehicleKind(StrEnum):
    TRUCK = "truck"
    VAN = "van"
    BOAT = "boat"  # amphibious rescue boat: can cross flooded zones
    DRONE = "drone"  # cargo drone: flies over floods and blocked roads, small payload


class VehiclePhase(StrEnum):
    IDLE = "idle"
    TO_PICKUP = "to_pickup"
    TO_DROPOFF = "to_dropoff"


# --------------------------------------------------------------------------- #
# Internal state
# --------------------------------------------------------------------------- #


@dataclass
class Node:
    id: str
    name: str
    lat: float
    lon: float
    base_flood_risk: float  # 0..1, how low-lying / poorly drained the area is
    water_level: float = 0.0  # accumulated flood water, 0..1+
    live_rain_mm: float = 0.0  # last live observation (Open-Meteo), mm/h
    live_wind_kmh: float = 0.0
    forecast_mm: float = 0.0  # forecast rain over the look-ahead window, mm
    predicted_hazard: float = 0.0  # expected hazard at the end of the look-ahead window

    @property
    def hazard(self) -> float:
        return min(1.0, max(0.0, self.water_level))


@dataclass
class Edge:
    a: str
    b: str
    km: float
    manually_blocked: bool = False

    def other(self, node_id: str) -> str:
        return self.b if node_id == self.a else self.a


@dataclass
class Supplier:
    id: str
    name: str
    node_id: str
    stock: dict[str, int]


@dataclass
class Vehicle:
    id: str
    kind: VehicleKind
    capacity: int
    km_per_tick: float
    node_id: str  # last node reached
    phase: VehiclePhase = VehiclePhase.IDLE
    path: list[str] = field(default_factory=list)  # remaining nodes to visit
    target: str | None = None  # final node of the current trip segment
    progress_km: float = 0.0  # progress along the edge node_id -> path[0]
    load: dict[str, int] = field(default_factory=dict)
    leg_id: str | None = None
    km_travelled: float = 0.0
    available: bool = True  # driver on duty (off duty / broken down vehicles get no new jobs)
    gps: tuple[float, float] | None = None  # last real GPS fix from the driver app
    gps_at: float | None = None  # time.monotonic() of that fix

    @property
    def amphibious(self) -> bool:
        """Can cross flooded zones (boats sail, drones fly over)."""
        return self.kind in (VehicleKind.BOAT, VehicleKind.DRONE)

    @property
    def airborne(self) -> bool:
        """Drones also fly over manually blocked roads (collapsed bridges)."""
        return self.kind is VehicleKind.DRONE


@dataclass
class Leg:
    """One vehicle trip: pick up at a supplier, drop off at the destination."""

    id: str
    order_id: str
    supplier_id: str
    vehicle_id: str
    items: dict[str, int]
    delivered: bool = False
    reason: str = ""  # human-readable explanation of why this plan was chosen
    delivered_items: dict[str, int] = field(default_factory=dict)  # what the team actually handed over
    delivered_tick: int | None = None
    note: str = ""  # ground team's delivery report
    photo_id: str | None = None  # proof-of-delivery photo
    signature_id: str | None = None  # recipient's signature
    verified: bool | None = None  # shelter verification code matched (None = not given)


@dataclass
class Order:
    id: str
    destination: str
    requested: dict[str, int]
    priority: Priority
    notes: str
    created_tick: int
    remaining: dict[str, int] = field(default_factory=dict)  # not yet allocated
    delivered: dict[str, int] = field(default_factory=dict)
    status: OrderStatus = OrderStatus.PENDING
    legs: list[str] = field(default_factory=list)
    delivered_tick: int | None = None


@dataclass
class Emergency:
    id: str
    zone: str
    kind: str  # flood | sos | field
    message: str
    tick: int
    acknowledged: bool = False
    mobilized: bool = False
    photo_id: str | None = None
    people: int = 0


@dataclass
class Message:
    """One line of team radio: control room <-> vehicles."""

    id: str
    tick: int
    at: str  # wall-clock time, ISO 8601
    sender: str  # "Control" or a vehicle id
    to: str  # "all", "Control" or a vehicle id
    text: str
    kind: str = "chat"  # chat | status | system | alert
    translation: str | None = None
    seen: bool = False


@dataclass
class Event:
    tick: int
    agent: str
    kind: str
    message: str


# --------------------------------------------------------------------------- #
# API schemas (all user input is validated here)
# --------------------------------------------------------------------------- #


class OrderIn(BaseModel):
    destination: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    items: dict[ItemType, int] = Field(min_length=1)
    priority: Literal["critical", "high", "normal"] = "normal"
    notes: str = Field(default="", max_length=280)

    @field_validator("items")
    @classmethod
    def _positive_quantities(cls, value: dict[str, int]) -> dict[str, int]:
        cleaned = {k: v for k, v in value.items() if v}
        if not cleaned:
            raise ValueError("at least one item quantity must be greater than 0")
        for name, qty in cleaned.items():
            if qty < 0 or qty > 5000:
                raise ValueError(f"{name} quantity must be between 1 and 5000")
        return cleaned


class ParseIn(BaseModel):
    text: str = Field(min_length=3, max_length=500)


class HazardIn(BaseModel):
    node_id: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    severity: float = Field(ge=0.0, le=1.0)


# What people stranded by floods actually ask for (lessons from Chennai 2015,
# Kerala 2018, Hyderabad 2020): each maps to relief items per person.
SOS_NEEDS: dict[str, tuple[str, dict[str, float]]] = {
    "drinking_water": ("Drinking water", {"water": 3}),
    "food": ("Food", {"food": 2}),
    "medicine": ("Regular medicines", {"medical": 1}),
    "insulin": ("Insulin / cold-chain medicine", {"medical": 1}),
    "baby_food": ("Baby food & milk", {"food": 1}),
    "sanitary": ("Sanitary pads & hygiene kits", {"medical": 1}),
    "blankets": ("Dry clothes & blankets", {"blankets": 1}),
    "elderly": ("Elderly or disabled person needs evacuation", {}),
    "pregnant": ("Pregnant woman needs care", {"medical": 1}),
    "injured": ("Injured person", {"medical": 2}),
    "pets": ("Pets or livestock stranded", {"food": 1}),
    "power": ("Phone charging / power bank", {}),
}
URGENT_NEEDS = {"insulin", "elderly", "pregnant", "injured"}
SosNeed = Literal[
    "drinking_water", "food", "medicine", "insulin", "baby_food", "sanitary",
    "blankets", "elderly", "pregnant", "injured", "pets", "power",
]  # fmt: skip


class SosIn(BaseModel):
    needs: list[SosNeed] = Field(default_factory=list, max_length=12)
    zone: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    people: int = Field(default=0, ge=0, le=100_000)
    message: str = Field(default="", max_length=280)
    photo: str | None = Field(default=None, max_length=DATA_URL_MAX)


class SafeIn(BaseModel):
    zone: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    people: int = Field(default=1, ge=1, le=500)


class BulkIn(BaseModel):
    text: str = Field(min_length=3, max_length=4000)


class DeliveryIn(BaseModel):
    items: dict[ItemType, int] | None = None  # omitted = delivered exactly as loaded
    note: str = Field(default="", max_length=280)
    photo: str | None = Field(default=None, max_length=DATA_URL_MAX)
    signature: str | None = Field(default=None, max_length=DATA_URL_MAX)
    code: str | None = Field(default=None, pattern=r"^\d{4}$")

    @field_validator("items")
    @classmethod
    def _non_negative(cls, value: dict[str, int] | None) -> dict[str, int] | None:
        if value is not None and any(q < 0 or q > 5000 for q in value.values()):
            raise ValueError("delivered quantities must be between 0 and 5000")
        return value


QUICK_REPLIES: dict[str, str] = {
    "got_it": "Got it 👍",
    "on_the_way": "On the way 🚚",
    "reached": "Reached the location ✅",
    "delayed": "Delayed ~15 min ⏱️",
    "road_blocked": "Road blocked ahead ⛔",
    "need_help": "Need help 🆘",
    "low_fuel": "Low fuel ⛽",
    "breakdown": "Vehicle breakdown 🔧",
}


class MessageIn(BaseModel):
    to: str = Field(default="all", pattern=r"^(all|[A-Za-z0-9_-]{1,20})$")
    text: str = Field(min_length=1, max_length=280)


class DriverMessageIn(BaseModel):
    text: str = Field(default="", max_length=280)
    quick: (
        Literal["got_it", "on_the_way", "reached", "delayed", "road_blocked", "need_help", "low_fuel", "breakdown"]
        | None
    ) = None


class AvailabilityIn(BaseModel):
    available: bool


class SubscriberIn(BaseModel):
    phone: str = Field(min_length=8, max_length=20, pattern=r"^[+0-9 ()-]+$")
    zone: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    language: str = Field(default="English", max_length=20, pattern=r"^[A-Za-z]+$")


class UnsubscribeIn(BaseModel):
    phone: str = Field(min_length=8, max_length=20, pattern=r"^[+0-9 ()-]+$")


class CityIn(BaseModel):
    name: str = Field(min_length=2, max_length=80, pattern=r"^[^<>{}\\]+$")
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")  # ISO code, e.g. "IN"


class ModeIn(BaseModel):
    mode: Literal["drill", "live"]


class LocationIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0, le=100_000)


class StockIn(BaseModel):
    item: ItemType
    quantity: int = Field(ge=0, le=100_000)


class RoadIn(BaseModel):
    a: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    b: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    blocked: bool = True
