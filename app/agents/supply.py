"""SupplyAgent: tracks regional supplier inventory and sources orders.

Given the outstanding items of an order, it ranks suppliers by how cheaply
(safely) goods can travel from them to the destination and proposes what each
can contribute. Stock is only decremented when a leg is actually committed,
so proposals never double-allocate inventory.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.agents.base import Agent
from app.agents.routing import Route
from app.models import ITEM_TYPES, Supplier
from app.world import World

LOW_STOCK_FRACTION = 0.1

RouteFinder = Callable[[str, str], Route | None]


@dataclass(frozen=True)
class SourcingOption:
    supplier: Supplier
    available: dict[str, int]
    route: Route


class SupplyAgent(Agent):
    name = "SupplyAgent"

    def __init__(self, world: World) -> None:
        super().__init__(world)
        self._initial = {s.id: dict(s.stock) for s in world.suppliers.values()}
        self._low_reported: set[tuple[str, str]] = set()

    def total_stock(self) -> dict[str, int]:
        totals = dict.fromkeys(ITEM_TYPES, 0)
        for supplier in self.world.suppliers.values():
            for item, qty in supplier.stock.items():
                totals[item] += qty
        return totals

    def sourcing_options(
        self, needed: dict[str, int], destination: str, find_route: RouteFinder
    ) -> list[SourcingOption]:
        """Suppliers that hold any needed item and can reach the destination, best first."""
        options: list[SourcingOption] = []
        for supplier in self.world.suppliers.values():
            available = {
                item: min(qty, supplier.stock.get(item, 0))
                for item, qty in needed.items()
                if qty > 0 and supplier.stock.get(item, 0) > 0
            }
            if not available:
                continue
            route = find_route(supplier.node_id, destination)
            if route is None:
                continue
            options.append(SourcingOption(supplier, available, route))
        # Prefer suppliers that cover more of the request, then the safest route.
        options.sort(key=lambda o: (-sum(o.available.values()), o.route.cost))
        return options

    def can_ever_fulfil(self, needed: dict[str, int]) -> bool:
        totals = self.total_stock()
        return any(totals.get(item, 0) > 0 for item, qty in needed.items() if qty > 0)

    def reserve(self, supplier: Supplier, items: dict[str, int]) -> None:
        for item, qty in items.items():
            if supplier.stock.get(item, 0) < qty:
                raise ValueError(f"{supplier.id} cannot reserve {qty} {item}")
        for item, qty in items.items():
            supplier.stock[item] -= qty
            self._check_low(supplier, item)

    def acknowledge_restock(self, supplier: Supplier, item: str) -> None:
        """A supplier reported new stock: re-arm the low-stock alert and baseline."""
        self._low_reported.discard((supplier.id, item))
        self._initial.setdefault(supplier.id, {})
        self._initial[supplier.id][item] = max(self._initial[supplier.id].get(item, 0), supplier.stock[item])

    def _check_low(self, supplier: Supplier, item: str) -> None:
        initial = self._initial.get(supplier.id, {}).get(item, 0)
        key = (supplier.id, item)
        if initial and supplier.stock[item] <= initial * LOW_STOCK_FRACTION and key not in self._low_reported:
            self._low_reported.add(key)
            self.report(
                "warning",
                f"{supplier.name} is low on {item} ({supplier.stock[item]} left). Requesting resupply.",
            )
