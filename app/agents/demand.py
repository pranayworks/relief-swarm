"""DemandAgent: autonomously raises relief orders for shelters at risk.

It watches every relief shelter's current *and forecast* hazard:

* **forecast** - the WeatherAgent predicts flooding soon: pre-position a
  package *before* roads close (the swarm's proactive behaviour),
* **warning** - water is rising: send a standard relief package,
* **flood** - the zone is under water: raise a critical order for medical
  supplies and drinking water (boats will be used).

Each trigger fires once per zone, so the system is never flooded with orders.
"""

from __future__ import annotations

from collections.abc import Callable

from app.agents.base import Agent
from app.agents.weather import FLOOD_LEVEL, WARNING_LEVEL
from app.models import OrderIn
from app.world import World


def _units(people: int, per_100: int) -> int:
    return max(10, round(people * per_100 / 100 / 10) * 10)


class DemandAgent(Agent):
    name = "DemandAgent"

    def __init__(self, world: World, place_order: Callable[[OrderIn], object]) -> None:
        super().__init__(world)
        self._place_order = place_order
        self._fired: set[tuple[str, str]] = set()

    def step(self) -> None:
        shelters = self.world.city.shelters if self.world.city else {}
        for zone_id, people in shelters.items():
            node = self.world.nodes[zone_id]
            if node.hazard >= FLOOD_LEVEL and (zone_id, "flood") not in self._fired:
                self._fired.update({(zone_id, "flood"), (zone_id, "warning"), (zone_id, "forecast")})
                self._raise(
                    zone_id,
                    "critical",
                    {
                        "medical": _units(people, 5),
                        "water": _units(people, 20),
                    },
                    f"Auto: {people} people cut off by flood water.",
                )
            elif node.hazard >= WARNING_LEVEL and (zone_id, "warning") not in self._fired:
                self._fired.update({(zone_id, "warning"), (zone_id, "forecast")})
                self._raise(
                    zone_id,
                    "high",
                    {
                        "water": _units(people, 15),
                        "food": _units(people, 10),
                        "blankets": _units(people, 5),
                    },
                    f"Auto: relief for {people} people as water rises.",
                )
            elif node.predicted_hazard >= FLOOD_LEVEL and (zone_id, "forecast") not in self._fired:
                self._fired.update({(zone_id, "forecast"), (zone_id, "warning")})
                self._raise(
                    zone_id,
                    "high",
                    {
                        "water": _units(people, 15),
                        "food": _units(people, 10),
                        "medical": _units(people, 2),
                    },
                    f"Auto: pre-positioned for {people} people before forecast flooding.",
                )

    def _raise(self, zone_id: str, priority: str, items: dict[str, int], note: str) -> None:
        name = self.world.nodes[zone_id].name
        self.tell("DispatchAgent", f"{name} shelter needs supplies ({priority}); raising order.")
        self._place_order(OrderIn(destination=zone_id, items=items, priority=priority, notes=note))
