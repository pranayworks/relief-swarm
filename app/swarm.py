"""Swarm orchestrator: owns the world and runs the agents in a fixed cycle.

One tick = one minute. The clock advances lazily from wall time whenever the
API is called (capped per request), so there is no background thread to
manage and Cloud Run can scale to zero safely.

Modes:
  * ``drill`` - rehearsal: a cloudburst crosses Hyderabad, 1 minute = 2 s.
  * ``live``  - real operations: only real weather (current + forecast),
    real time, real vehicle GPS from the driver app, real stock entered by
    suppliers. Nothing is simulated except vehicles without GPS.

Cycle per tick:  Weather → Demand → Dispatch ⇄ Supply/Route/Fleet → Fleet move
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from app.agents import CommanderAgent, DemandAgent, DispatchAgent, FleetAgent, RouteAgent, SupplyAgent, WeatherAgent
from app.config import Settings
from app.data import (
    CITY,
    DRILL_INITIAL_WETNESS,
    HUSSAIN_SAGAR,
    MUSI_RIVER,
    SHELTER_POPULATION,
    TELUGU_NAMES,
    nearest_node,
)
from app.models import ITEM_TYPES, Order, OrderIn, OrderStatus, Priority, VehiclePhase
from app.world import World

_PRIORITY = {"critical": Priority.CRITICAL, "high": Priority.HIGH, "normal": Priority.NORMAL}
UNITS_PER_PERSON_DAY = 3  # rough relief planning figure (water + food + kit)
GPS_SNAP_KM = 4.0  # a GPS fix further than this from every zone is out of area


class UnknownZoneError(ValueError):
    """Raised when a request references a zone, road, vehicle or supplier that does not exist."""


class Swarm:
    def __init__(self, settings: Settings, *, live_weather: bool | None = None, mode: str | None = None) -> None:
        self.settings = settings
        self._live_fetch = settings.live_weather if live_weather is None else live_weather
        self.mode = mode or settings.mode
        self.lock = asyncio.Lock()
        self._build()

    @property
    def drill(self) -> bool:
        return self.mode == "drill"

    @property
    def seconds_per_tick(self) -> float:
        return self.settings.seconds_per_tick if self.drill else self.settings.live_seconds_per_tick

    def _build(self) -> None:
        self.world = World.seed(initial_wetness=DRILL_INITIAL_WETNESS if self.drill else 0.0)
        self.weather = WeatherAgent(
            self.world, drill=self.drill, live_fetch=self._live_fetch, ttl_seconds=self.settings.weather_ttl_seconds
        )
        self.router = RouteAgent(self.world)
        self.supply = SupplyAgent(self.world)
        self.fleet = FleetAgent(self.world, self.router)
        self.dispatch = DispatchAgent(self.world, self.router, self.supply, self.fleet)
        self.demand = DemandAgent(self.world, self._place_order)
        self.commander = CommanderAgent(self.world, self.settings)
        self._last_wall = time.monotonic()
        self._sitrep: dict[str, Any] | None = None
        what = "Drill: cloudburst approaching from the south-east." if self.drill else "Live: real weather only."
        self.world.log("Swarm", "system", f"Swarm online over {CITY}: 7 agents active. {what}")

    def reset(self) -> None:
        self._build()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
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
        elapsed = time.monotonic() - self._last_wall
        ticks = int(elapsed / self.seconds_per_tick)
        if ticks <= 0:
            return 0
        self._last_wall += ticks * self.seconds_per_tick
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
        if order.notes.startswith("Auto: pre-positioned"):
            self.world.count("pre_positioned")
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

    def set_stock(self, supplier_id: str, item: str, quantity: int) -> None:
        supplier = self.world.suppliers.get(supplier_id)
        if supplier is None:
            raise UnknownZoneError(f"unknown supplier '{supplier_id}'")
        supplier.stock[item] = quantity
        self.supply.acknowledge_restock(supplier, item)
        self.world.log("SupplyAgent", "report", f"{supplier.name} reports {quantity} {item} in stock.")

    def update_location(self, vehicle_id: str, lat: float, lon: float) -> str:
        vehicle = self.world.vehicles.get(vehicle_id)
        if vehicle is None:
            raise UnknownZoneError(f"unknown vehicle '{vehicle_id}'")
        zone_id, km = nearest_node(self.world.nodes, lat, lon)
        if km > GPS_SNAP_KM:
            raise UnknownZoneError(f"location is {km:.1f} km from the nearest {CITY} zone")
        self.fleet.apply_gps(vehicle, lat, lon, zone_id)
        return zone_id

    def confirm_arrival(self, vehicle_id: str) -> bool:
        vehicle = self.world.vehicles.get(vehicle_id)
        if vehicle is None:
            raise UnknownZoneError(f"unknown vehicle '{vehicle_id}'")
        return self.fleet.confirm_arrival(vehicle)

    async def situation_report(self) -> dict[str, Any]:
        report = await self.commander.situation_report()
        self._sitrep = {**report, "tick": self.world.tick}
        return self._sitrep

    async def public_alert(self) -> dict[str, Any]:
        return {**await self.commander.public_alert(), "tick": self.world.tick}

    # ------------------------------------------------------------------ #
    # Read models
    # ------------------------------------------------------------------ #
    def vehicle_task(self, vehicle_id: str) -> dict[str, Any]:
        """What the driver app shows: current job, load and turn-by-turn zones."""
        w = self.world
        vehicle = w.vehicles.get(vehicle_id)
        if vehicle is None:
            raise UnknownZoneError(f"unknown vehicle '{vehicle_id}'")
        leg = w.legs.get(vehicle.leg_id or "")
        task: dict[str, Any] = {
            "id": vehicle.id,
            "kind": vehicle.kind.value,
            "phase": vehicle.phase.value,
            "zone": w.nodes[vehicle.node_id].name,
            "tracked": self.fleet.is_tracked(vehicle),
            "target": w.nodes[vehicle.target].name if vehicle.target else None,
            "directions": [w.nodes[n].name for n in vehicle.path],
            "cut_off": bool(vehicle.target and not vehicle.path and vehicle.node_id != vehicle.target),
            "load": dict(vehicle.load),
        }
        if leg is not None:
            order = w.orders[leg.order_id]
            task["job"] = {
                "order": order.id,
                "priority": order.priority.name.lower(),
                "pickup": w.suppliers[leg.supplier_id].name,
                "dropoff": w.nodes[order.destination].name,
                "items": leg.items,
                "reason": leg.reason,
            }
        return task

    def snapshot(self, *, event_limit: int = 60) -> dict[str, Any]:
        w = self.world
        storm = self.weather.storm_position(w.tick)
        orders = sorted(w.orders.values(), key=lambda o: (o.status is OrderStatus.DELIVERED, o.priority.value, o.id))
        delivered_units = sum(sum(o.delivered.values()) for o in w.orders.values())
        done = [o for o in w.orders.values() if o.delivered_tick is not None]
        avg_minutes = (
            round(sum((o.delivered_tick or 0) - o.created_tick for o in done) / len(done), 1) if done else None
        )
        return {
            "city": CITY,
            "mode": self.mode,
            "tick": w.tick,
            "seconds_per_tick": self.seconds_per_tick,
            "lookahead_minutes": self.weather.lookahead,
            "ai_online": self.commander.ai_online,
            "live_weather": self.weather.live_status,
            "storm": {"lat": storm[0], "lon": storm[1]} if storm else None,
            "water": {"musi": MUSI_RIVER, "hussain_sagar": HUSSAIN_SAGAR},
            "zones": [
                {
                    "id": n.id,
                    "name": n.name,
                    "name_te": TELUGU_NAMES.get(n.id, ""),
                    "lat": n.lat,
                    "lon": n.lon,
                    "hazard": round(n.hazard, 3),
                    "predicted_hazard": n.predicted_hazard,
                    "forecast_mm": n.forecast_mm,
                    "live_rain_mm": n.live_rain_mm,
                    "shelter": n.id in SHELTER_POPULATION,
                    "population": SHELTER_POPULATION.get(n.id, 0),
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
                    "gps": list(v.gps) if v.gps and self.fleet.is_tracked(v) else None,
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
                    "created_tick": o.created_tick,
                    "delivered_tick": o.delivered_tick,
                    "notes": o.notes,
                    "legs": [
                        {
                            "id": leg.id,
                            "vehicle": leg.vehicle_id,
                            "supplier": w.suppliers[leg.supplier_id].name,
                            "items": leg.items,
                            "delivered": leg.delivered,
                            "reason": leg.reason,
                        }
                        for leg in (w.legs[lid] for lid in o.legs)
                    ],
                }
                for o in orders
            ],
            "metrics": {
                "orders_total": len(w.orders),
                "orders_delivered": len(done),
                "units_delivered": delivered_units,
                "people_supplied": delivered_units // UNITS_PER_PERSON_DAY,
                "avg_delivery_minutes": avg_minutes,
                "stock": self.supply.total_stock(),
                "flooded_zones": sum(1 for n in w.nodes.values() if n.hazard >= 0.8),
                "forecast_flood_zones": sum(1 for n in w.nodes.values() if n.hazard < 0.8 <= n.predicted_hazard),
                "reroutes": w.counters.get("reroutes", 0),
                "boat_deliveries": w.counters.get("boat_deliveries", 0),
                "pre_positioned": w.counters.get("pre_positioned", 0),
                "vehicles_busy": sum(1 for v in w.vehicles.values() if v.phase is not VehiclePhase.IDLE),
                "vehicles_gps": sum(1 for v in w.vehicles.values() if self.fleet.is_tracked(v)),
            },
            "events": [
                {"tick": e.tick, "agent": e.agent, "kind": e.kind, "message": e.message}
                for e in list(w.events)[-event_limit:]
            ][::-1],
            "sitrep": self._sitrep,
            "item_types": list(ITEM_TYPES),
        }
