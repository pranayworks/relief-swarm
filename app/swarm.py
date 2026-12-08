"""Swarm orchestrator: owns the world and runs the agents in a fixed cycle.

One tick = one simulated minute. The clock advances lazily from wall time
whenever the API is called (capped per request), so there is no background
thread to manage and Cloud Run can scale to zero safely.

Cycle per tick:  Weather → Demand → Dispatch ⇄ Supply/Route/Fleet → Fleet move
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from app.agents import CommanderAgent, DemandAgent, DispatchAgent, FleetAgent, RouteAgent, SupplyAgent, WeatherAgent
from app.config import Settings
from app.data import SHELTERS
from app.models import ITEM_TYPES, Order, OrderIn, OrderStatus, Priority
from app.world import World

_PRIORITY = {"critical": Priority.CRITICAL, "high": Priority.HIGH, "normal": Priority.NORMAL}


class UnknownZoneError(ValueError):
    """Raised when a request references a zone or road that does not exist."""


class Swarm:
    def __init__(self, settings: Settings, *, live_weather: bool | None = None) -> None:
        self.settings = settings
        self._live = settings.live_weather if live_weather is None else live_weather
        self.lock = asyncio.Lock()
        self._build()

    def _build(self) -> None:
        self.world = World.seed()
        self.weather = WeatherAgent(self.world, live=self._live, ttl_seconds=self.settings.weather_ttl_seconds)
        self.router = RouteAgent(self.world)
        self.supply = SupplyAgent(self.world)
        self.fleet = FleetAgent(self.world, self.router)
        self.dispatch = DispatchAgent(self.world, self.router, self.supply, self.fleet)
        self.demand = DemandAgent(self.world, self._place_order)
        self.commander = CommanderAgent(self.world, self.settings)
        self._last_wall = time.monotonic()
        self._sitrep: dict[str, Any] | None = None
        self.world.log("Swarm", "system", "Swarm online: 7 agents active. Monitoring cyclone over Chennai.")

    def reset(self) -> None:
        self._build()

    # ------------------------------------------------------------------ #
    # Clock
    # ------------------------------------------------------------------ #
    def step(self) -> None:
        """Run exactly one tick of the agent cycle."""
        self.world.tick += 1
        self.weather.step()
        self.demand.step()
        self.dispatch.step()
        self.fleet.step()

    def run(self, ticks: int) -> None:
        for _ in range(max(0, ticks)):
            self.step()

    async def sync_clock(self) -> int:
        """Advance the simulation by the wall time elapsed since the last call."""
        await self.weather.refresh_live()
        now = time.monotonic()
        elapsed = now - self._last_wall
        ticks = int(elapsed / self.settings.seconds_per_tick)
        if ticks <= 0:
            return 0
        self._last_wall += ticks * self.settings.seconds_per_tick
        ticks = min(ticks, self.settings.max_ticks_per_request)
        self.run(ticks)
        return ticks

    # ------------------------------------------------------------------ #
    # Commands
    # ------------------------------------------------------------------ #
    def create_order(self, req: OrderIn) -> Order:
        """Accept an order from a human operator and dispatch it immediately."""
        order = self._place_order(req)
        self.dispatch.step()
        return order

    def _place_order(self, req: OrderIn) -> Order:
        if req.destination not in self.world.nodes:
            raise UnknownZoneError(f"unknown zone '{req.destination}'")
        items = {k: int(v) for k, v in req.items.items() if v > 0}
        order = Order(
            id=self.world.next_id("ORD"),
            destination=req.destination,
            requested=dict(items),
            remaining=dict(items),
            priority=_PRIORITY[req.priority],
            notes=req.notes.strip(),
            created_tick=self.world.tick,
        )
        self.world.orders[order.id] = order
        dest = self.world.nodes[order.destination].name
        summary = ", ".join(f"{q} {i}" for i, q in items.items())
        self.world.log("DispatchAgent", "order", f"New {req.priority} order {order.id}: {summary} → {dest}.")
        return order

    def inject_hazard(self, node_id: str, severity: float) -> None:
        if node_id not in self.world.nodes:
            raise UnknownZoneError(f"unknown zone '{node_id}'")
        self.weather.inject_hazard(node_id, severity)

    def set_road(self, a: str, b: str, blocked: bool) -> None:
        if not self.router.set_road(a, b, blocked):
            raise UnknownZoneError(f"no road between '{a}' and '{b}'")

    async def situation_report(self) -> dict[str, Any]:
        report = await self.commander.situation_report()
        self._sitrep = {**report, "tick": self.world.tick}
        return self._sitrep

    # ------------------------------------------------------------------ #
    # Read model for the dashboard
    # ------------------------------------------------------------------ #
    def snapshot(self, *, event_limit: int = 60) -> dict[str, Any]:
        w = self.world
        storm = self.weather.storm_position(w.tick)
        orders = sorted(w.orders.values(), key=lambda o: (o.status is OrderStatus.DELIVERED, o.priority.value, o.id))
        delivered_units = sum(sum(o.delivered.values()) for o in w.orders.values())
        done = [o for o in w.orders.values() if o.delivered_tick is not None]
        avg_minutes = (
            round(sum(o.delivered_tick - o.created_tick for o in done) / len(done), 1)  # type: ignore[operator]
            if done
            else None
        )
        return {
            "tick": w.tick,
            "ai_online": self.commander.ai_online,
            "live_weather": self.weather.live_status,
            "storm": {"lat": storm[0], "lon": storm[1]} if storm else None,
            "zones": [
                {
                    "id": n.id,
                    "name": n.name,
                    "lat": n.lat,
                    "lon": n.lon,
                    "hazard": round(n.hazard, 3),
                    "live_rain_mm": n.live_rain_mm,
                    "shelter": n.id in SHELTERS,
                }
                for n in w.nodes.values()
            ],
            "roads": [{"a": e.a, "b": e.b, "km": e.km, "status": self.router.edge_status(e)} for e in w.edges],
            "suppliers": [
                {"id": s.id, "name": s.name, "zone": s.node_id, "stock": dict(s.stock)} for s in w.suppliers.values()
            ],
            "vehicles": [
                {
                    "id": v.id,
                    "kind": v.kind.value,
                    "capacity": v.capacity,
                    "zone": v.node_id,
                    "next": v.path[0] if v.path else None,
                    "progress_km": round(v.progress_km, 2),
                    "phase": v.phase.value,
                    "target": v.target,
                    "load": dict(v.load),
                    "km_travelled": round(v.km_travelled, 1),
                }
                for v in w.vehicles.values()
            ],
            "orders": [
                {
                    "id": o.id,
                    "destination": o.destination,
                    "priority": o.priority.name.lower(),
                    "status": o.status.value,
                    "requested": o.requested,
                    "delivered": o.delivered,
                    "legs": len(o.legs),
                    "created_tick": o.created_tick,
                    "delivered_tick": o.delivered_tick,
                    "notes": o.notes,
                }
                for o in orders
            ],
            "metrics": {
                "orders_total": len(w.orders),
                "orders_delivered": len(done),
                "units_delivered": delivered_units,
                "avg_delivery_minutes": avg_minutes,
                "stock": self.supply.total_stock(),
                "flooded_zones": sum(1 for n in w.nodes.values() if n.hazard >= 0.8),
            },
            "events": [
                {"tick": e.tick, "agent": e.agent, "kind": e.kind, "message": e.message}
                for e in list(w.events)[-event_limit:]
            ][::-1],
            "sitrep": self._sitrep,
            "item_types": list(ITEM_TYPES),
        }
