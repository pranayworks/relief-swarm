"""Shared world state that all agents read from and write to."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app import data
from app.models import Edge, Emergency, Event, Leg, Message, Node, Order, Supplier, Vehicle

if TYPE_CHECKING:
    from app.cities import CityScenario

MAX_EVENTS = 300
MAX_MESSAGES = 400
MAX_HISTORY = 720


@dataclass
class World:
    nodes: dict[str, Node]
    edges: list[Edge]
    suppliers: dict[str, Supplier]
    vehicles: dict[str, Vehicle]
    orders: dict[str, Order] = field(default_factory=dict)
    legs: dict[str, Leg] = field(default_factory=dict)
    events: deque[Event] = field(default_factory=lambda: deque(maxlen=MAX_EVENTS))
    tick: int = 0
    counters: dict[str, int] = field(default_factory=dict)
    emergencies: list[Emergency] = field(default_factory=list)
    outbox: list[dict[str, str]] = field(default_factory=list)  # phone notifications to send
    messages: deque[Message] = field(default_factory=lambda: deque(maxlen=MAX_MESSAGES))
    last_heard: dict[str, int] = field(default_factory=dict)  # vehicle id -> tick of last message / GPS
    subscribers: dict[str, dict[str, str]] = field(default_factory=dict)  # phone -> {zone, language}; never public
    shelter_codes: dict[str, str] = field(default_factory=dict)  # shelter zone -> 4-digit hand-over code
    safe_checkins: dict[str, int] = field(default_factory=dict)  # zone -> people who reported themselves safe
    missing: dict[str, Any] = field(default_factory=dict)  # id -> community.MissingPerson
    chats: dict[str, Any] = field(default_factory=dict)  # id -> community.ChatThread (tokens never public)
    volunteers: dict[str, Any] = field(default_factory=dict)  # id -> community.Volunteer (phones never public)
    job_started: dict[str, int] = field(default_factory=dict)  # vehicle id -> tick its current job began
    pinged: dict[str, int] = field(default_factory=dict)  # vehicle id -> tick of the last automatic status check
    history: deque[dict] = field(default_factory=lambda: deque(maxlen=MAX_HISTORY))  # replay frames
    city: CityScenario | None = None
    _adjacency: dict[str, list[Edge]] = field(default_factory=dict, repr=False)
    _seq: dict[str, int] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        import secrets

        if self.city and not self.shelter_codes:
            self.shelter_codes = {zone: f"{secrets.randbelow(9000) + 1000}" for zone in self.city.shelters}
        self._adjacency = {node_id: [] for node_id in self.nodes}
        for edge in self.edges:
            self._adjacency[edge.a].append(edge)
            self._adjacency[edge.b].append(edge)

    @classmethod
    def seed(cls, *, initial_wetness: float = 0.0, city: CityScenario | None = None) -> World:
        from app.cities import hyderabad

        city = city or hyderabad()
        nodes = data.build_nodes(initial_wetness, city.nodes)
        return cls(
            nodes=nodes,
            edges=data.build_edges(nodes, city.edges),
            suppliers=data.build_suppliers(city.suppliers),
            vehicles=data.build_vehicles(city.vehicles),
            city=city,
        )

    # ------------------------------------------------------------------ #
    def neighbours(self, node_id: str) -> list[Edge]:
        return self._adjacency.get(node_id, [])

    def edge_between(self, a: str, b: str) -> Edge | None:
        for edge in self._adjacency.get(a, []):
            if edge.other(a) == b:
                return edge
        return None

    def next_id(self, prefix: str) -> str:
        self._seq[prefix] = self._seq.get(prefix, 0) + 1
        return f"{prefix}-{self._seq[prefix]:03d}"

    def count(self, key: str, amount: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + amount

    def post(self, sender: str, to: str, text: str, kind: str = "chat") -> Message:
        """Put a message on the team channel (visible in the control room and the driver app)."""
        message = Message(
            id=self.next_id("MSG"),
            tick=self.tick,
            at=datetime.now(UTC).isoformat(timespec="seconds"),
            sender=sender,
            to=to,
            text=text[:280],
            kind=kind,
        )
        self.messages.append(message)
        if sender in self.vehicles:
            self.last_heard[sender] = self.tick
        return message

    def notify(self, title: str, message: str, *, urgent: bool = False) -> None:
        self.outbox.append({"title": title, "message": message, "priority": "urgent" if urgent else "default"})
        del self.outbox[:-50]  # never let an unreachable push service grow memory

    def raise_emergency(self, zone: str, kind: str, message: str) -> Emergency | None:
        """Open an emergency (notification + phone push) unless one is already active for this zone and kind."""
        for existing in self.emergencies:
            if existing.zone == zone and existing.kind == kind and not existing.acknowledged:
                return None
        emergency = Emergency(id=self.next_id("EMG"), zone=zone, kind=kind, message=message, tick=self.tick)
        self.emergencies.append(emergency)
        del self.emergencies[:-100]
        self.log("Swarm", "emergency", f"EMERGENCY {emergency.id}: {message}")
        self.notify(f"EMERGENCY: {self.nodes[zone].name}", message, urgent=True)
        return emergency

    def log(self, agent: str, kind: str, message: str) -> None:
        self.events.append(Event(tick=self.tick, agent=agent, kind=kind, message=message))
