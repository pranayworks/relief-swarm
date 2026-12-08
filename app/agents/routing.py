"""RouteAgent: finds safe delivery routes around flooded or blocked roads.

Uses Dijkstra over the road graph. Road vehicles cannot enter a zone whose
hazard is at or above ``FLOOD_LEVEL`` and pay a risk penalty on wet roads;
amphibious boats may cross flooded zones. Manually blocked roads (collapsed
bridge, landslide) are closed to everything except cargo drones, which fly over.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

from app.agents.base import Agent
from app.agents.weather import FLOOD_LEVEL, WARNING_LEVEL
from app.models import Edge

RISK_PENALTY = 2.0  # cost multiplier per unit of hazard on road routes


@dataclass(frozen=True)
class Route:
    path: list[str]
    km: float
    cost: float


class RouteAgent(Agent):
    name = "RouteAgent"

    def edge_cost(self, edge: Edge, amphibious: bool) -> float:
        if amphibious:
            return edge.km
        nodes = self.world.nodes
        risk = max(nodes[edge.a].hazard, nodes[edge.b].hazard)
        return edge.km * (1.0 + RISK_PENALTY * risk)

    def edge_status(self, edge: Edge) -> str:
        if edge.manually_blocked:
            return "blocked"
        risk = max(self.world.nodes[edge.a].hazard, self.world.nodes[edge.b].hazard)
        if risk >= FLOOD_LEVEL:
            return "flooded"
        if risk >= WARNING_LEVEL:
            return "risky"
        return "open"

    def shortest_path(self, src: str, dst: str, *, amphibious: bool = False, airborne: bool = False) -> Route | None:
        """Lowest-risk-weighted route from ``src`` to ``dst``, or None if cut off."""
        if src == dst:
            return Route(path=[src], km=0.0, cost=0.0)
        # A road vehicle may always *leave* a flooded zone it is already in
        # (it drives out slowly), but may never *enter* one.
        best: dict[str, float] = {src: 0.0}
        prev: dict[str, tuple[str, Edge]] = {}
        heap: list[tuple[float, str]] = [(0.0, src)]
        while heap:
            cost, node = heapq.heappop(heap)
            if node == dst:
                break
            if cost > best.get(node, float("inf")):
                continue
            for edge in self.world.neighbours(node):
                nxt = edge.other(node)
                if not self.can_enter(edge, nxt, amphibious, airborne):
                    continue
                new_cost = cost + self.edge_cost(edge, amphibious)
                if new_cost < best.get(nxt, float("inf")):
                    best[nxt] = new_cost
                    prev[nxt] = (node, edge)
                    heapq.heappush(heap, (new_cost, nxt))
        if dst not in best:
            return None
        path, km, cursor = [dst], 0.0, dst
        while cursor != src:
            parent, edge = prev[cursor]
            km += edge.km
            path.append(parent)
            cursor = parent
        path.reverse()
        return Route(path=path, km=round(km, 2), cost=round(best[dst], 2))

    def can_enter(self, edge: Edge, entering: str, amphibious: bool, airborne: bool = False) -> bool:
        """Whether a vehicle may travel along ``edge`` into node ``entering``."""
        if airborne:
            return True
        if edge.manually_blocked:
            return False
        if amphibious:
            return True
        return self.world.nodes[entering].hazard < FLOOD_LEVEL

    def set_road(self, a: str, b: str, blocked: bool) -> bool:
        edge = self.world.edge_between(a, b)
        if edge is None:
            return False
        edge.manually_blocked = blocked
        na, nb = self.world.nodes[a].name, self.world.nodes[b].name
        state = "CLOSED" if blocked else "reopened"
        self.report("alert" if blocked else "observation", f"Road {na} ↔ {nb} {state}.")
        return True
