"""DispatchAgent: autonomously turns relief orders into vehicle delivery legs.

For every open order (most urgent first) it negotiates with the other agents:

1. asks the **SupplyAgent** which suppliers can source the outstanding items
   over a safe route,
2. asks the **FleetAgent** for the idle vehicle that delivers fastest per unit
   (trucks on dry roads, boats when an area is cut off by water),
3. reserves stock, creates a leg and hands the vehicle its route.

Orders whose destination is unreachable are marked BLOCKED and retried every
tick, so they are dispatched automatically as soon as water recedes.
"""

from __future__ import annotations

from app.agents.base import Agent
from app.agents.fleet import FleetAgent, VehiclePlan
from app.agents.routing import Route, RouteAgent
from app.agents.supply import SourcingOption, SupplyAgent
from app.agents.weather import FLOOD_LEVEL, WARNING_LEVEL
from app.models import Leg, Order, OrderStatus
from app.world import World

# Life-critical goods are loaded first when a vehicle cannot take everything.
LOAD_ORDER: tuple[str, ...] = ("medical", "water", "food", "blankets")
MAX_LEGS_PER_TICK = 6


class DispatchAgent(Agent):
    name = "DispatchAgent"

    def __init__(self, world: World, router: RouteAgent, supply: SupplyAgent, fleet: FleetAgent) -> None:
        super().__init__(world)
        self.router = router
        self.supply = supply
        self.fleet = fleet

    def open_orders(self) -> list[Order]:
        active = (OrderStatus.PENDING, OrderStatus.BLOCKED)
        orders = [o for o in self.world.orders.values() if o.status in active and any(o.remaining.values())]
        return sorted(orders, key=lambda o: (o.priority.value, o.created_tick, o.id))

    def step(self, max_legs: int = MAX_LEGS_PER_TICK) -> None:
        legs_created = 0
        for order in self.open_orders():
            while legs_created < max_legs and any(order.remaining.values()):
                outcome = self._dispatch_one_leg(order)
                if outcome != "dispatched":
                    break
                legs_created += 1
            if not any(order.remaining.values()):
                order.status = OrderStatus.DISPATCHED

    def _route_any_mode(self, src: str, dst: str) -> Route | None:
        return self.router.shortest_path(src, dst) or self.router.shortest_path(src, dst, amphibious=True)

    def _dispatch_one_leg(self, order: Order) -> str:
        dest_name = self.world.nodes[order.destination].name
        options = self.supply.sourcing_options(order.remaining, order.destination, self._route_any_mode)
        if not options:
            if not self.supply.can_ever_fulfil(order.remaining):
                self._set_status(order, OrderStatus.BLOCKED, f"No regional stock left for {order.id}.")
            else:
                self._set_status(order, OrderStatus.BLOCKED, f"{dest_name} unreachable; {order.id} on hold.")
            return "blocked"

        for option in options:
            units = sum(option.available.values())
            plan = self.fleet.best_vehicle(option.supplier.node_id, order.destination, units)
            if plan is None:
                continue
            load = _fill(option.available, plan.vehicle.capacity)
            reason = self._explain(order, option, plan, len(options))
            self.supply.reserve(option.supplier, load)
            for item, qty in load.items():
                order.remaining[item] -= qty
            leg = Leg(
                id=self.world.next_id("LEG"),
                order_id=order.id,
                supplier_id=option.supplier.id,
                vehicle_id=plan.vehicle.id,
                items=load,
                reason=reason,
            )
            self.world.legs[leg.id] = leg
            order.legs.append(leg.id)
            order.status = OrderStatus.PENDING
            self.fleet.assign(plan.vehicle, leg.id, option.supplier.node_id, plan.to_pickup)
            self.world.job_started[plan.vehicle.id] = self.world.tick
            self.world.post(
                "Control",
                plan.vehicle.id,
                f"New job {order.id} ({order.priority.name.lower()}): collect "
                f"{', '.join(f'{q} {i}' for i, q in load.items())} at {option.supplier.name}, "
                f"deliver to {dest_name}. ETA ~{plan.eta_ticks:.0f} min.",
                "system",
            )
            self.tell(
                "FleetAgent",
                f"{plan.vehicle.id} ({plan.vehicle.kind.value}): collect "
                f"{', '.join(f'{q} {i}' for i, q in load.items())} from {option.supplier.name} "
                f"for {dest_name} [{order.id}], ETA ~{plan.eta_ticks:.0f} min.",
            )
            return "dispatched"

        # Stock and route exist but every suitable vehicle is busy.
        if order.status is not OrderStatus.PENDING:
            order.status = OrderStatus.PENDING
        return "waiting"

    def _explain(self, order: Order, option: SourcingOption, plan: VehiclePlan, n_suppliers: int) -> str:
        """Plain-language justification for the plan, shown to human responders."""
        nodes = self.world.nodes
        needed = sum(order.remaining.values())
        parts = [
            f"Supplier {option.supplier.name}: covers {sum(option.available.values())}/{needed} "
            f"outstanding units via the safest reachable route ({n_suppliers} supplier(s) considered).",
        ]
        chosen = plan.vehicle
        vehicle = f"{chosen.id} ({chosen.kind.value}, {chosen.capacity} units), ETA {plan.eta_ticks:.0f} min"
        if plan.runner_up:
            other = self.world.vehicles[plan.runner_up[0]]
            vehicle += (
                f": most supplies delivered per minute, ahead of {other.id} "
                f"({other.capacity} units, ETA {plan.runner_up[1]:.0f} min)"
            )
        parts.append(f"Vehicle {vehicle}; {plan.candidates} idle vehicle(s) compared.")
        if plan.vehicle.amphibious and nodes[order.destination].hazard >= WARNING_LEVEL:
            parts.append("Boat chosen because the destination is flooded or flooding.")
        route_nodes = set(plan.to_pickup.path) | set(plan.to_dropoff.path)
        avoided = sorted(
            n.name
            for n in nodes.values()
            if n.hazard >= FLOOD_LEVEL and n.id not in route_nodes and not plan.vehicle.amphibious
        )
        if avoided:
            parts.append(f"Route avoids flooded {', '.join(avoided[:4])}.")
        via = " → ".join(nodes[n].name for n in plan.to_dropoff.path)
        parts.append(f"Delivery route: {via} ({plan.to_dropoff.km} km).")
        return " ".join(parts)

    def _set_status(self, order: Order, status: OrderStatus, message: str) -> None:
        if order.status is not status:
            order.status = status
            self.report("alert", message)


def _fill(available: dict[str, int], capacity: int) -> dict[str, int]:
    """Load the most life-critical goods first, up to the vehicle's capacity."""
    load: dict[str, int] = {}
    space = capacity
    for item in sorted(available, key=lambda i: LOAD_ORDER.index(i) if i in LOAD_ORDER else len(LOAD_ORDER)):
        if space <= 0:
            break
        qty = min(available[item], space)
        if qty > 0:
            load[item] = qty
            space -= qty
    return load
