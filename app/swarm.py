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
from app.cities import CityScenario, hyderabad
from app.config import Settings
from app.data import nearest_node
from app.models import (
    ITEM_TYPES,
    QUICK_REPLIES,
    Emergency,
    Message,
    Order,
    OrderIn,
    OrderStatus,
    Priority,
    Vehicle,
    VehiclePhase,
)
from app.roads import RoadGeometry
from app.sms import normalise_phone
from app.world import World

_PRIORITY = {"critical": Priority.CRITICAL, "high": Priority.HIGH, "normal": Priority.NORMAL}
UNITS_PER_PERSON_DAY = 3  # rough relief planning figure (water + food + kit)
GPS_SNAP_KM = 4.0  # a GPS fix further than this from every zone is out of area


def hazard_label(hazard: float) -> str:
    return "flooded" if hazard >= 0.8 else "water rising" if hazard >= 0.5 else "forecast to flood"


class UnknownZoneError(ValueError):
    """Raised when a request references a zone, road, vehicle or supplier that does not exist."""


class Swarm:
    def __init__(self, settings: Settings, *, live_weather: bool | None = None, mode: str | None = None) -> None:
        self.settings = settings
        self._live_fetch = settings.live_weather if live_weather is None else live_weather
        self.mode = mode or settings.mode
        self.lock = asyncio.Lock()
        self.roads = RoadGeometry()
        self.city: CityScenario = hyderabad()
        self._build()

    @property
    def drill(self) -> bool:
        return self.mode == "drill"

    @property
    def seconds_per_tick(self) -> float:
        return self.settings.seconds_per_tick if self.drill else self.settings.live_seconds_per_tick

    def _build(self) -> None:
        self.world = World.seed(initial_wetness=self.city.initial_wetness if self.drill else 0.0, city=self.city)
        self.roads.straight(self.world.nodes, self.world.edges)
        self.roads.apply_km(self.world.edges)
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
        self.world.log("Swarm", "system", f"Swarm online over {self.city.name}: 7 agents active. {what}")

    def reset(self) -> None:
        self._build()

    def set_city(self, city: CityScenario) -> None:
        """Switch the whole operation to another city (new areas, roads, depots, fleet)."""
        self.city = city
        self.roads = RoadGeometry()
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
            raise UnknownZoneError(f"location is {km:.1f} km from the nearest {self.city.name} zone")
        self.fleet.apply_gps(vehicle, lat, lon, zone_id)
        return zone_id

    def confirm_arrival(self, vehicle_id: str, delivered: dict[str, int] | None = None, note: str = "") -> bool:
        vehicle = self.world.vehicles.get(vehicle_id)
        if vehicle is None:
            raise UnknownZoneError(f"unknown vehicle '{vehicle_id}'")
        ok = self.fleet.confirm_arrival(vehicle, delivered=delivered, note=note)
        if ok:
            self.dispatch.step()  # re-send any reported shortfall straight away
        return ok

    # ------------------------------------------------------------------ #
    # Emergencies
    # ------------------------------------------------------------------ #
    def _emergency(self, emergency_id: str) -> Emergency:
        for emergency in self.world.emergencies:
            if emergency.id == emergency_id:
                return emergency
        raise UnknownZoneError(f"unknown emergency '{emergency_id}'")

    def raise_sos(self, zone: str, people: int, message: str) -> Emergency | None:
        if zone not in self.world.nodes:
            raise UnknownZoneError(f"unknown zone '{zone}'")
        name = self.world.nodes[zone].name
        text = f"SOS from {name}" + (f": {people} people" if people else "") + (f". {message}" if message else ".")
        return self.world.raise_emergency(zone, "sos", text)

    def acknowledge(self, emergency_id: str) -> None:
        emergency = self._emergency(emergency_id)
        emergency.acknowledged = True
        self.world.log("Swarm", "report", f"{emergency.id} acknowledged by control room.")

    def mobilize(self, emergency_id: str) -> Order:
        """Send every available team to an emergency with a critical relief load."""
        emergency = self._emergency(emergency_id)
        diverted = self._divert_for_emergency()
        idle = [v for v in self.world.vehicles.values() if v.phase is VehiclePhase.IDLE]
        capacity = max(120, sum(v.capacity for v in idle))
        load = {"medical": capacity * 3 // 10, "water": capacity // 2, "food": capacity // 5}
        order = self._place_order(
            OrderIn(
                destination=emergency.zone,
                items=load,
                priority="critical",
                notes=f"MOBILISATION for {emergency.id}: {emergency.message}"[:280],
            )
        )
        emergency.mobilized = emergency.acknowledged = True
        self.dispatch.step(max_legs=len(self.world.vehicles) * 2)  # every team, right now
        teams = sorted({self.world.legs[lid].vehicle_id for lid in order.legs})
        name = self.world.nodes[emergency.zone].name
        extra = f" (diverted from routine jobs: {', '.join(diverted)})" if diverted else ""
        self.world.log("Swarm", "alert", f"ALL TEAMS MOBILISED to {name}: {', '.join(teams) or 'queued'}{extra}.")
        self.world.notify(f"Teams mobilised: {name}", f"{len(teams)} team(s) sent to {name} for {emergency.id}.")
        self.world.post(
            "Control", "all", f"🚨 ALL TEAMS: emergency at {name} ({emergency.id}). Check your new job now.", "alert"
        )
        return order

    def _divert_for_emergency(self) -> list[str]:
        """Free vehicles still driving to a pickup for non-critical work (no cargo on board).

        Their reserved stock goes back to the supplier and the items back onto
        the original order, which the swarm re-dispatches once teams are free.
        """
        diverted = []
        for vehicle in self.world.vehicles.values():
            leg = self.world.legs.get(vehicle.leg_id or "")
            if vehicle.phase is not VehiclePhase.TO_PICKUP or leg is None:
                continue
            if self.world.orders[leg.order_id].priority is Priority.CRITICAL:
                continue
            self._hand_back_job(vehicle)
            diverted.append(vehicle.id)
        return diverted

    def _hand_back_job(self, vehicle: Vehicle) -> None:
        """Take a vehicle off its current trip and put the goods back on the order for another team."""
        w = self.world
        leg = w.legs.get(vehicle.leg_id or "")
        if leg is None:
            self.fleet.release(vehicle)
            return
        order = w.orders[leg.order_id]
        if vehicle.phase is VehiclePhase.TO_PICKUP:  # nothing loaded yet: stock returns to the depot
            supplier = w.suppliers[leg.supplier_id]
            for item, qty in leg.items.items():
                supplier.stock[item] = supplier.stock.get(item, 0) + qty
        for item, qty in leg.items.items():
            order.remaining[item] = order.remaining.get(item, 0) + qty
        order.legs.remove(leg.id)
        order.status = OrderStatus.PENDING
        del w.legs[leg.id]
        self.fleet.release(vehicle)

    def set_availability(self, vehicle_id: str, available: bool, reason: str = "") -> None:
        vehicle = self.world.vehicles.get(vehicle_id)
        if vehicle is None:
            raise UnknownZoneError(f"unknown vehicle '{vehicle_id}'")
        vehicle.available = available
        if not available and vehicle.phase is not VehiclePhase.IDLE:
            self._hand_back_job(vehicle)
            reason = f"{reason} Job handed to another team.".strip()
        state = "back ON DUTY ✅" if available else "OFF DUTY ⏸️"
        self.world.post(vehicle_id, "Control", f"{vehicle_id} is {state}. {reason}".strip(), "status")
        self.dispatch.step()

    def create_bulk(self, drafts: list[dict[str, Any]]) -> list[Order]:
        orders = []
        for draft in drafts:
            try:
                req = OrderIn(
                    destination=draft["destination"],
                    items=draft["items"],
                    priority=draft["priority"],
                    notes=draft.get("notes", ""),
                )
            except ValueError:
                continue
            orders.append(self._place_order(req))
        self.dispatch.step()
        return orders

    # ------------------------------------------------------------------ #
    # Team comms
    # ------------------------------------------------------------------ #
    def send_to_teams(self, to: str, text: str) -> Message:
        if to != "all" and to not in self.world.vehicles:
            raise UnknownZoneError(f"unknown vehicle '{to}'")
        return self.world.post("Control", to, text.strip(), "chat")

    def driver_message(self, vehicle_id: str, text: str, quick: str | None) -> Message:
        """A team writes to control. Quick replies can trigger automatic actions."""
        vehicle = self.world.vehicles.get(vehicle_id)
        if vehicle is None:
            raise UnknownZoneError(f"unknown vehicle '{vehicle_id}'")
        body = " · ".join(part for part in (QUICK_REPLIES.get(quick or ""), text.strip()) if part)
        if not body:
            raise UnknownZoneError("empty message")
        here = self.world.nodes[vehicle.node_id].name
        message = self.world.post(
            vehicle_id, "Control", body, "alert" if quick in {"road_blocked", "need_help"} else "chat"
        )
        if quick == "road_blocked" and vehicle.path:
            # One tap closes the road ahead for every vehicle; the swarm reroutes around it.
            ahead = vehicle.path[0]
            self.router.set_road(vehicle.node_id, ahead, blocked=True)
            self.world.post("Control", "all", f"⛔ Road {here} ↔ {self.world.nodes[ahead].name} closed "
                            f"(reported by {vehicle_id}). Routes updated.", "system")  # fmt: skip
        if quick == "need_help":
            self.world.raise_emergency(vehicle.node_id, "team", f"{vehicle_id} needs help at {here}. {text}".strip())
        if quick == "breakdown":
            self.set_availability(vehicle_id, False, f"Broken down at {here}.")
            self.world.notify(f"Breakdown: {vehicle_id}", f"{vehicle_id} broke down at {here}. Job reassigned.")
        if quick == "low_fuel":
            depot = min(self.world.suppliers.values(), key=lambda s: self.world.nodes[s.node_id].hazard)
            self.world.post(
                "Control", vehicle_id, f"Refuel after this drop. Nearest safe depot: {depot.name}.", "system"
            )
        return message

    def vehicle_messages(self, vehicle_id: str, *, mark_seen: bool = True) -> list[dict[str, Any]]:
        if vehicle_id not in self.world.vehicles:
            raise UnknownZoneError(f"unknown vehicle '{vehicle_id}'")
        mine = [m for m in self.world.messages if m.to in (vehicle_id, "all") or m.sender == vehicle_id]
        if mark_seen:
            for m in mine:
                if m.to == vehicle_id:
                    m.seen = True
        return [_message_dict(m) for m in mine[-60:]]

    def fleet_board(self) -> list[dict[str, Any]]:
        """Which vehicles are in which area right now."""
        board: dict[str, dict[str, Any]] = {}
        for v in self.world.vehicles.values():
            row = board.setdefault(v.node_id, {"zone": v.node_id, "name": self.world.nodes[v.node_id].name,
                                               "truck": 0, "van": 0, "boat": 0, "vehicles": []})  # fmt: skip
            row[v.kind.value] += 1
            row["vehicles"].append(v.id)
        return sorted(board.values(), key=lambda r: (-len(r["vehicles"]), r["name"]))

    # ------------------------------------------------------------------ #
    # Public SMS alerts
    # ------------------------------------------------------------------ #
    def subscribe(self, phone: str, zone: str, language: str) -> str:
        if zone not in self.world.nodes:
            raise UnknownZoneError(f"unknown area '{zone}'")
        number = normalise_phone(phone)
        if number is None:
            raise UnknownZoneError("that doesn't look like a valid mobile number")
        if len(self.world.subscribers) >= 5000 and number not in self.world.subscribers:
            raise UnknownZoneError("subscriber list is full")
        self.world.subscribers[number] = {"zone": zone, "language": language}
        return number

    def unsubscribe(self, phone: str) -> bool:
        number = normalise_phone(phone)
        return bool(number and self.world.subscribers.pop(number, None))

    def subscriber_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for info in self.world.subscribers.values():
            counts[info["zone"]] = counts.get(info["zone"], 0) + 1
        return counts

    def affected_zones(self) -> list[str]:
        return [n.id for n in self.world.nodes.values() if n.hazard >= 0.5 or n.predicted_hazard >= 0.8]

    def sms_batch(self, alerts: list[dict[str, str]]) -> list[tuple[str, str]]:
        """(phone, text) for every subscriber in an affected area (everyone if no area is affected)."""
        by_language = {a["language"]: a["text"] for a in alerts}
        english = by_language.get("English") or next(iter(by_language.values()), "")
        affected = set(self.affected_zones()) or set(self.world.nodes)
        return [
            (phone, by_language.get(info["language"], english))
            for phone, info in self.world.subscribers.items()
            if info["zone"] in affected
        ]

    def drain_outbox(self) -> list[dict[str, str]]:
        pending, self.world.outbox = self.world.outbox, []
        return pending

    async def situation_report(self) -> dict[str, Any]:
        report = await self.commander.situation_report()
        self._sitrep = {**report, "tick": self.world.tick}
        return self._sitrep

    async def public_alert(self) -> dict[str, Any]:
        return {**await self.commander.public_alert(), "tick": self.world.tick}

    # ------------------------------------------------------------------ #
    # Read models
    # ------------------------------------------------------------------ #
    def _remaining_km(self, v: Vehicle) -> float:
        km, here = 0.0, v.node_id
        for nxt in v.path:
            edge = self.world.edge_between(here, nxt)
            km += edge.km if edge else 0.0
            here = nxt
        return max(0.0, km - v.progress_km)

    def _eta(self, v: Vehicle) -> int | None:
        if v.target is None or (not v.path and v.node_id != v.target):
            return None
        return round(self._remaining_km(v) / v.km_per_tick)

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
            "available": vehicle.available,
            "position": list(vehicle.gps)
            if vehicle.gps and self.fleet.is_tracked(vehicle)
            else [w.nodes[vehicle.node_id].lat, w.nodes[vehicle.node_id].lon],
            "next_stop": {
                "name": w.nodes[vehicle.path[0]].name,
                "lat": w.nodes[vehicle.path[0]].lat,
                "lon": w.nodes[vehicle.path[0]].lon,
            }
            if vehicle.path
            else None,
            "destination": {
                "name": w.nodes[vehicle.target].name,
                "lat": w.nodes[vehicle.target].lat,
                "lon": w.nodes[vehicle.target].lon,
            }
            if vehicle.target
            else None,
            "km_remaining": round(self._remaining_km(vehicle), 1),
            "eta_min": self._eta(vehicle),
            "route_hazards": [
                {"name": w.nodes[n].name, "level": hazard_label(w.nodes[n].hazard)}
                for n in vehicle.path
                if w.nodes[n].hazard >= 0.5 or w.nodes[n].predicted_hazard >= 0.8
            ],
            "weather_here": self.weather.conditions.get(vehicle.node_id),
            "stats": {
                "deliveries": sum(1 for leg in w.legs.values() if leg.vehicle_id == vehicle.id and leg.delivered),
                "km": round(vehicle.km_travelled, 1),
            },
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
            "city": {
                "key": self.city.key,
                "name": self.city.name,
                "region": self.city.region,
                "country": self.city.country,
                "source": self.city.source,
                "languages": list(self.city.languages),
            },
            "mode": self.mode,
            "tick": w.tick,
            "seconds_per_tick": self.seconds_per_tick,
            "lookahead_minutes": self.weather.lookahead,
            "ai_online": self.commander.ai_online,
            "live_weather": self.weather.live_status,
            "weather_now": self.weather.city_summary(),
            "storm": {"lat": storm[0], "lon": storm[1]} if storm else None,
            "zones": [
                {
                    "id": n.id,
                    "name": n.name,
                    "name_te": self.city.local_names.get(n.id, ""),
                    "lat": n.lat,
                    "lon": n.lon,
                    "hazard": round(n.hazard, 3),
                    "predicted_hazard": n.predicted_hazard,
                    "forecast_mm": n.forecast_mm,
                    "live_rain_mm": n.live_rain_mm,
                    "now": self.weather.conditions.get(n.id),
                    "shelter": n.id in self.city.shelters,
                    "population": self.city.shelters.get(n.id, 0),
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
                    "path": list(v.path),
                    "progress_km": round(v.progress_km, 2),
                    "phase": v.phase.value,
                    "target": v.target,
                    "load": dict(v.load),
                    "km_travelled": round(v.km_travelled, 1),
                    "gps": list(v.gps) if v.gps and self.fleet.is_tracked(v) else None,
                    "speed": v.km_per_tick,
                    "last_heard": w.last_heard.get(v.id),
                    "available": v.available,
                    "eta_min": self._eta(v),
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
            "roads_version": self.roads.version,
            "road_provider": self.roads.provider,
            "emergencies": [
                {
                    "id": e.id,
                    "zone": e.zone,
                    "zone_name": w.nodes[e.zone].name,
                    "kind": e.kind,
                    "message": e.message,
                    "tick": e.tick,
                    "acknowledged": e.acknowledged,
                    "mobilized": e.mobilized,
                }
                for e in sorted(w.emergencies, key=lambda e: (e.acknowledged, -e.tick))[:20]
            ],
            "needs": self.needs_by_zone(),
            "messages": [_message_dict(m) for m in list(w.messages)[-80:]],
            "fleet_board": self.fleet_board(),
            "quick_replies": QUICK_REPLIES,
            "subscribers": {
                "total": len(w.subscribers),
                "by_zone": self.subscriber_counts(),
                "affected": self.affected_zones(),
            },
            "deliveries": self.delivery_log(),
        }

    def needs_by_zone(self) -> list[dict[str, Any]]:
        """Per area: requested, delivered, on the way, and still needed (not yet assigned)."""
        w = self.world
        table: dict[str, dict[str, Any]] = {}
        for order in w.orders.values():
            row = table.setdefault(
                order.destination,
                {
                    "zone": order.destination,
                    "name": w.nodes[order.destination].name,
                    "requested": {},
                    "delivered": {},
                    "in_transit": {},
                    "still_needed": {},
                    "orders": 0,
                },
            )
            row["orders"] += 1
            for key, source in (
                ("requested", order.requested),
                ("delivered", order.delivered),
                ("still_needed", order.remaining),
            ):
                for item, qty in source.items():
                    if qty:
                        row[key][item] = row[key].get(item, 0) + qty
            for leg in (w.legs[lid] for lid in order.legs if not w.legs[lid].delivered):
                for item, qty in leg.items.items():
                    row["in_transit"][item] = row["in_transit"].get(item, 0) + qty
        return sorted(table.values(), key=lambda r: -sum(r["still_needed"].values()) - sum(r["in_transit"].values()))

    def delivery_log(self, limit: int = 40) -> list[dict[str, Any]]:
        w = self.world
        done = sorted((leg for leg in w.legs.values() if leg.delivered), key=lambda leg: -(leg.delivered_tick or 0))
        return [
            {
                "leg": leg.id,
                "order": leg.order_id,
                "tick": leg.delivered_tick,
                "vehicle": leg.vehicle_id,
                "from": w.suppliers[leg.supplier_id].name,
                "to": w.nodes[w.orders[leg.order_id].destination].name,
                "items": leg.delivered_items,
                "note": leg.note,
            }
            for leg in done[:limit]
        ]


def _message_dict(m: Message) -> dict[str, Any]:
    return {
        "id": m.id, "tick": m.tick, "at": m.at, "from": m.sender, "to": m.to, "text": m.text,
        "kind": m.kind, "translation": m.translation, "seen": m.seen,
    }  # fmt: skip
