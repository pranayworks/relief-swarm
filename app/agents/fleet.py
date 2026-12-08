"""FleetAgent: tracks vehicle locations, moves them, and reroutes around floods.

Vehicles whose driver shares real GPS from the driver app are *tracked*: their
position comes from the phone, not the simulation. Other vehicles are
dead-reckoned: each tick they travel ``km_per_tick`` along the planned path. Before
entering each road segment it asks the RouteAgent whether the segment is
still safe; if conditions changed (new flooding, a closed bridge) it replans
on the spot. Arrivals at a supplier trigger loading; arrivals at a shelter
complete the delivery leg.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from app.agents.base import Agent
from app.agents.routing import Route, RouteAgent
from app.agents.weather import WARNING_LEVEL
from app.models import OrderStatus, Vehicle, VehiclePhase
from app.world import World

TRUCK_FLOOD_RISK_PENALTY = 1.6
GPS_STALE_SECONDS = 300.0


@dataclass(frozen=True)
class VehiclePlan:
    vehicle: Vehicle
    to_pickup: Route
    to_dropoff: Route
    eta_ticks: float
    candidates: int = 1
    runner_up: tuple[str, float] | None = None  # (vehicle id, ETA) of next-best option


class FleetAgent(Agent):
    name = "FleetAgent"

    def __init__(self, world: World, router: RouteAgent, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(world)
        self.router = router
        self.clock = clock
        self._stuck: set[str] = set()

    def is_tracked(self, vehicle: Vehicle) -> bool:
        """True when a fresh real GPS fix from the driver app is available."""
        return vehicle.gps_at is not None and self.clock() - vehicle.gps_at < GPS_STALE_SECONDS

    # ------------------------------------------------------------------ #
    # Planning
    # ------------------------------------------------------------------ #
    def best_vehicle(self, pickup: str, dropoff: str, units: int) -> VehiclePlan | None:
        """Idle vehicle that delivers the most units per tick for this trip."""
        scored: list[tuple[float, VehiclePlan]] = []
        # Predictive: if the destination is already taking on water, a truck may
        # be cut off before it arrives, so boats get a head start.
        wet_destination = self.world.nodes[dropoff].hazard >= WARNING_LEVEL
        for vehicle in self.world.vehicles.values():
            if vehicle.phase is not VehiclePhase.IDLE or not vehicle.available:
                continue
            amph, air = vehicle.amphibious, vehicle.airborne
            leg1 = self.router.shortest_path(vehicle.node_id, pickup, amphibious=amph, airborne=air)
            if leg1 is None:
                continue
            leg2 = self.router.shortest_path(pickup, dropoff, amphibious=amph, airborne=air)
            if leg2 is None:
                continue
            eta = (leg1.km + leg2.km) / vehicle.km_per_tick
            score = (eta + 1.0) / min(vehicle.capacity, units)
            if wet_destination and not amph:
                score *= TRUCK_FLOOD_RISK_PENALTY
            scored.append((score, VehiclePlan(vehicle, leg1, leg2, round(eta, 1))))
        if not scored:
            return None
        scored.sort(key=lambda pair: (pair[0], pair[1].vehicle.id))
        best = scored[0][1]
        runner = scored[1][1] if len(scored) > 1 else None
        return VehiclePlan(
            best.vehicle,
            best.to_pickup,
            best.to_dropoff,
            best.eta_ticks,
            candidates=len(scored),
            runner_up=(runner.vehicle.id, runner.eta_ticks) if runner else None,
        )

    def assign(self, vehicle: Vehicle, leg_id: str, pickup: str, route: Route) -> None:
        vehicle.phase = VehiclePhase.TO_PICKUP
        vehicle.leg_id = leg_id
        vehicle.target = pickup
        vehicle.path = route.path[1:]
        vehicle.progress_km = 0.0

    # ------------------------------------------------------------------ #
    # Movement
    # ------------------------------------------------------------------ #
    def step(self) -> None:
        for vehicle in self.world.vehicles.values():
            if vehicle.phase is VehiclePhase.IDLE or vehicle.target is None:
                continue
            if self.is_tracked(vehicle):
                # Real position comes from GPS; keep directions ready for the driver.
                if not vehicle.path and vehicle.node_id != vehicle.target:
                    self._replan(vehicle)
            else:
                self._advance(vehicle)
            if not vehicle.path and vehicle.node_id == vehicle.target:
                self._arrive(vehicle)

    def _advance(self, vehicle: Vehicle) -> None:
        budget = vehicle.km_per_tick
        while budget > 1e-9:
            if not vehicle.path:
                if vehicle.node_id == vehicle.target or not self._replan(vehicle):
                    return
                continue
            nxt = vehicle.path[0]
            edge = self.world.edge_between(vehicle.node_id, nxt)
            if edge is None:  # defensive: corrupt path, replan from scratch
                vehicle.path = []
                continue
            if vehicle.progress_km == 0.0 and not self.router.can_enter(
                edge, nxt, vehicle.amphibious, vehicle.airborne
            ):
                if not self._replan(vehicle):
                    return
                continue
            needed = edge.km - vehicle.progress_km
            if budget >= needed:
                vehicle.node_id = nxt
                vehicle.path.pop(0)
                vehicle.progress_km = 0.0
                vehicle.km_travelled += needed
                budget -= needed
            else:
                vehicle.progress_km += budget
                vehicle.km_travelled += budget
                budget = 0.0

    def _replan(self, vehicle: Vehicle) -> bool:
        assert vehicle.target is not None
        route = self.router.shortest_path(
            vehicle.node_id, vehicle.target, amphibious=vehicle.amphibious, airborne=vehicle.airborne
        )
        target_name = self.world.nodes[vehicle.target].name
        if route is None:
            if vehicle.id not in self._stuck:
                self._stuck.add(vehicle.id)
                self.tell("RouteAgent", f"{vehicle.id} cut off from {target_name}; holding position.")
                here = self.world.nodes[vehicle.node_id].name
                self.world.post(
                    vehicle.id, "Control", f"Cut off from {target_name} by water. Holding at {here}.", "alert"
                )
            vehicle.path = []
            return False
        self._stuck.discard(vehicle.id)
        vehicle.path = route.path[1:]
        self.world.count("reroutes")
        via = " → ".join(self.world.nodes[n].name for n in route.path)
        self.report("reroute", f"{vehicle.id} rerouted to {target_name} via {via} ({route.km} km).")
        self.world.post(vehicle.id, "Control", f"Rerouting to {target_name} via {via}.", "status")
        return True

    def apply_gps(self, vehicle: Vehicle, lat: float, lon: float, zone_id: str) -> None:
        """Record a real GPS fix and snap the vehicle to its nearest zone."""
        vehicle.gps = (lat, lon)
        vehicle.gps_at = self.clock()
        self.world.last_heard[vehicle.id] = self.world.tick
        if zone_id == vehicle.node_id:
            return
        vehicle.node_id = zone_id
        vehicle.progress_km = 0.0
        if zone_id in vehicle.path:
            vehicle.path = vehicle.path[vehicle.path.index(zone_id) + 1 :]
        else:
            vehicle.path = []  # driver left the planned route; replan from here
        self.report("gps", f"{vehicle.id} GPS: now at {self.world.nodes[zone_id].name}.")

    def confirm_arrival(
        self, vehicle: Vehicle, delivered: dict[str, int] | None = None, note: str = "", proof: dict | None = None
    ) -> bool:
        """Ground team confirms arrival: loads at a supplier, or reports the hand-over at a shelter."""
        if vehicle.target is None:
            return False
        vehicle.node_id = vehicle.target
        vehicle.path = []
        vehicle.progress_km = 0.0
        self._arrive(vehicle, delivered=delivered, note=note, proof=proof)
        return True

    def _arrive(
        self, vehicle: Vehicle, *, delivered: dict[str, int] | None = None, note: str = "", proof: dict | None = None
    ) -> None:
        leg = self.world.legs.get(vehicle.leg_id or "")
        if leg is None:
            self.release(vehicle)
            return
        order = self.world.orders[leg.order_id]
        if vehicle.phase is VehiclePhase.TO_PICKUP:
            supplier = self.world.suppliers[leg.supplier_id]
            vehicle.load = dict(leg.items)
            vehicle.phase = VehiclePhase.TO_DROPOFF
            vehicle.target = order.destination
            route = self.router.shortest_path(
                vehicle.node_id, order.destination, amphibious=vehicle.amphibious, airborne=vehicle.airborne
            )
            vehicle.path = route.path[1:] if route else []  # empty: replanned (or held) next tick
            self.report("pickup", f"{vehicle.id} loaded {_fmt(leg.items)} at {supplier.name}.")
            dest_name = self.world.nodes[order.destination].name
            self.world.post(
                vehicle.id,
                "Control",
                f"Reached {supplier.name}. Loaded {_fmt(leg.items)}. Heading to {dest_name}.",
                "status",
            )
            return
        # Drop-off complete: record what was actually handed over.
        actual = {item: min(qty, (delivered or leg.items).get(item, 0)) for item, qty in leg.items.items()}
        for item, qty in leg.items.items():
            order.delivered[item] = order.delivered.get(item, 0) + actual[item]
            shortfall = qty - actual[item]
            if shortfall > 0:  # damaged / short: put it back on the order so the swarm re-sends it
                order.remaining[item] = order.remaining.get(item, 0) + shortfall
                order.status = OrderStatus.PENDING
        leg.delivered = True
        leg.delivered_items = actual
        leg.delivered_tick = self.world.tick
        leg.note = note.strip()[:280]
        proof = proof or {}
        leg.photo_id = proof.get("photo_id")
        leg.signature_id = proof.get("signature_id")
        if proof.get("code"):
            leg.verified = proof["code"] == self.world.shelter_codes.get(order.destination)
        self.world.count("deliveries")
        if vehicle.airborne:
            self.world.count("drone_deliveries")
        elif vehicle.amphibious:
            self.world.count("boat_deliveries")
        dest = self.world.nodes[order.destination].name
        report = f"{vehicle.id} delivered {_fmt(actual)} to {dest} for {order.id}."
        if leg.note:
            report += f' Team note: "{leg.note}"'
        if actual != leg.items:
            report += " Shortfall re-queued."
        self.report("delivery", report)
        radio = f"Delivered {_fmt(actual)} at {dest} ({order.id})."
        badges = [b for b, on in (("📷 photo", leg.photo_id), ("✍️ signed", leg.signature_id)) if on]
        if leg.verified is not None:
            badges.append("✅ code verified" if leg.verified else "⚠️ WRONG shelter code")
        if badges:
            radio += " " + " · ".join(badges)
        if leg.note:
            radio += f" Note: {leg.note}"
        self.world.post(vehicle.id, "Control", radio, "status")
        self.release(vehicle)
        all_legs_done = all(self.world.legs[lid].delivered for lid in order.legs)
        if all_legs_done and not any(order.remaining.values()):
            order.status = OrderStatus.DELIVERED
            order.delivered_tick = self.world.tick
            minutes = self.world.tick - order.created_tick
            self.report("complete", f"{order.id} to {dest} fully delivered in {minutes} min.")

    @staticmethod
    def release(vehicle: Vehicle) -> None:
        vehicle.phase = VehiclePhase.IDLE
        vehicle.target = None
        vehicle.path = []
        vehicle.load = {}
        vehicle.leg_id = None
        vehicle.progress_km = 0.0


def _fmt(items: dict[str, int]) -> str:
    return ", ".join(f"{qty} {item}" for item, qty in items.items() if qty)
