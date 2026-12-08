"""FleetAgent: tracks vehicle locations, moves them, and reroutes around floods.

Each tick a vehicle travels ``km_per_tick`` along its planned path. Before
entering each road segment it asks the RouteAgent whether the segment is
still safe; if conditions changed (new flooding, a closed bridge) it replans
on the spot. Arrivals at a supplier trigger loading; arrivals at a shelter
complete the delivery leg.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.agents.base import Agent
from app.agents.routing import Route, RouteAgent
from app.agents.weather import WARNING_LEVEL
from app.models import OrderStatus, Vehicle, VehiclePhase
from app.world import World

TRUCK_FLOOD_RISK_PENALTY = 1.6


@dataclass(frozen=True)
class VehiclePlan:
    vehicle: Vehicle
    to_pickup: Route
    to_dropoff: Route
    eta_ticks: float


class FleetAgent(Agent):
    name = "FleetAgent"

    def __init__(self, world: World, router: RouteAgent) -> None:
        super().__init__(world)
        self.router = router
        self._stuck: set[str] = set()

    # ------------------------------------------------------------------ #
    # Planning
    # ------------------------------------------------------------------ #
    def best_vehicle(self, pickup: str, dropoff: str, units: int) -> VehiclePlan | None:
        """Idle vehicle that delivers the most units per tick for this trip."""
        best: VehiclePlan | None = None
        best_score = float("inf")
        # Predictive: if the destination is already taking on water, a truck may
        # be cut off before it arrives, so boats get a head start.
        wet_destination = self.world.nodes[dropoff].hazard >= WARNING_LEVEL
        for vehicle in self.world.vehicles.values():
            if vehicle.phase is not VehiclePhase.IDLE:
                continue
            amph = vehicle.amphibious
            leg1 = self.router.shortest_path(vehicle.node_id, pickup, amphibious=amph)
            if leg1 is None:
                continue
            leg2 = self.router.shortest_path(pickup, dropoff, amphibious=amph)
            if leg2 is None:
                continue
            eta = (leg1.km + leg2.km) / vehicle.km_per_tick
            score = (eta + 1.0) / min(vehicle.capacity, units)
            if wet_destination and not amph:
                score *= TRUCK_FLOOD_RISK_PENALTY
            if score < best_score:
                best_score = score
                best = VehiclePlan(vehicle, leg1, leg2, round(eta, 1))
        return best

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
            if vehicle.progress_km == 0.0 and not self.router.can_enter(edge, nxt, vehicle.amphibious):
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
        route = self.router.shortest_path(vehicle.node_id, vehicle.target, amphibious=vehicle.amphibious)
        target_name = self.world.nodes[vehicle.target].name
        if route is None:
            if vehicle.id not in self._stuck:
                self._stuck.add(vehicle.id)
                self.tell("RouteAgent", f"{vehicle.id} cut off from {target_name}; holding position.")
            vehicle.path = []
            return False
        self._stuck.discard(vehicle.id)
        vehicle.path = route.path[1:]
        via = " → ".join(self.world.nodes[n].name for n in route.path)
        self.report("reroute", f"{vehicle.id} rerouted to {target_name} via {via} ({route.km} km).")
        return True

    def _arrive(self, vehicle: Vehicle) -> None:
        leg = self.world.legs.get(vehicle.leg_id or "")
        if leg is None:
            self._release(vehicle)
            return
        order = self.world.orders[leg.order_id]
        if vehicle.phase is VehiclePhase.TO_PICKUP:
            supplier = self.world.suppliers[leg.supplier_id]
            vehicle.load = dict(leg.items)
            vehicle.phase = VehiclePhase.TO_DROPOFF
            vehicle.target = order.destination
            vehicle.path = []
            self.report("pickup", f"{vehicle.id} loaded {_fmt(leg.items)} at {supplier.name}.")
            return
        # Drop-off complete.
        for item, qty in leg.items.items():
            order.delivered[item] = order.delivered.get(item, 0) + qty
        leg.delivered = True
        dest = self.world.nodes[order.destination].name
        self.report("delivery", f"{vehicle.id} delivered {_fmt(leg.items)} to {dest} for {order.id}.")
        self._release(vehicle)
        all_legs_done = all(self.world.legs[lid].delivered for lid in order.legs)
        if all_legs_done and not any(order.remaining.values()):
            order.status = OrderStatus.DELIVERED
            order.delivered_tick = self.world.tick
            minutes = self.world.tick - order.created_tick
            self.report("complete", f"{order.id} to {dest} fully delivered in {minutes} min.")

    @staticmethod
    def _release(vehicle: Vehicle) -> None:
        vehicle.phase = VehiclePhase.IDLE
        vehicle.target = None
        vehicle.path = []
        vehicle.load = {}
        vehicle.leg_id = None
        vehicle.progress_km = 0.0


def _fmt(items: dict[str, int]) -> str:
    return ", ".join(f"{qty} {item}" for item, qty in items.items() if qty)
