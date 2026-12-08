"""DemandAgent: autonomously raises relief orders for shelters at risk.

It watches hazard levels at every relief shelter. When water first rises past
the warning level it pre-positions a standard relief package; when the zone
floods it raises a critical order for medical supplies and drinking water.
Each trigger fires once per zone, so it never floods the system with orders.
"""

from __future__ import annotations

from collections.abc import Callable

from app.agents.base import Agent
from app.agents.weather import FLOOD_LEVEL, WARNING_LEVEL
from app.models import OrderIn
from app.world import World

# Estimated displaced people per shelter zone (drives package size).
SHELTER_POPULATION: dict[str, int] = {
    "velachery": 1200,
    "mudichur": 900,
    "perungudi": 700,
    "adyar": 800,
    "sholinganallur": 600,
    "tiruvottiyur": 500,
    "porur": 400,
    "t_nagar": 500,
}


def _units(people: int, per_100: int) -> int:
    return max(10, round(people * per_100 / 100 / 10) * 10)


class DemandAgent(Agent):
    name = "DemandAgent"

    def __init__(self, world: World, place_order: Callable[[OrderIn], object]) -> None:
        super().__init__(world)
        self._place_order = place_order
        self._fired: set[tuple[str, str]] = set()

    def step(self) -> None:
        for zone_id, people in SHELTER_POPULATION.items():
            hazard = self.world.nodes[zone_id].hazard
            if hazard >= FLOOD_LEVEL and (zone_id, "flood") not in self._fired:
                self._fired.add((zone_id, "flood"))
                self._fired.add((zone_id, "warning"))
                self._raise(
                    zone_id,
                    "critical",
                    {
                        "medical": _units(people, 5),
                        "water": _units(people, 20),
                    },
                    f"Auto: {people} people cut off by flood water.",
                )
            elif hazard >= WARNING_LEVEL and (zone_id, "warning") not in self._fired:
                self._fired.add((zone_id, "warning"))
                self._raise(
                    zone_id,
                    "high",
                    {
                        "water": _units(people, 15),
                        "food": _units(people, 10),
                        "blankets": _units(people, 5),
                    },
                    f"Auto: pre-positioning for {people} people as water rises.",
                )

    def _raise(self, zone_id: str, priority: str, items: dict[str, int], note: str) -> None:
        name = self.world.nodes[zone_id].name
        self.tell("DispatchAgent", f"{name} shelter needs supplies ({priority}); raising order.")
        self._place_order(OrderIn(destination=zone_id, items=items, priority=priority, notes=note))
