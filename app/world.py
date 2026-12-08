"""Shared world state that all agents read from and write to."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from app import data
from app.models import Edge, Event, Leg, Node, Order, Supplier, Vehicle

MAX_EVENTS = 300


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
    _adjacency: dict[str, list[Edge]] = field(default_factory=dict, repr=False)
    _seq: dict[str, int] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._adjacency = {node_id: [] for node_id in self.nodes}
        for edge in self.edges:
            self._adjacency[edge.a].append(edge)
            self._adjacency[edge.b].append(edge)

    @classmethod
    def seed(cls, *, initial_wetness: float = 0.0) -> World:
        nodes = data.build_nodes(initial_wetness)
        return cls(
            nodes=nodes,
            edges=data.build_edges(nodes),
            suppliers=data.build_suppliers(),
            vehicles=data.build_vehicles(),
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

    def log(self, agent: str, kind: str, message: str) -> None:
        self.events.append(Event(tick=self.tick, agent=agent, kind=kind, message=message))
