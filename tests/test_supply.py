import pytest

from app.agents.routing import RouteAgent
from app.agents.supply import SupplyAgent
from tests.conftest import dry


def test_sourcing_prefers_supplier_covering_most(world):
    dry(world)
    supply, router = SupplyAgent(world), RouteAgent(world)
    options = supply.sourcing_options({"medical": 1000}, "malakpet", router.shortest_path)
    assert options[0].supplier.id == "sup_koti"  # holds 1200 medical
    assert options[0].available == {"medical": 1000}


def test_sourcing_skips_unreachable_suppliers(world):
    dry(world)
    supply, router = SupplyAgent(world), RouteAgent(world)
    for edge in world.neighbours("chandrayangutta"):
        edge.manually_blocked = True
    assert supply.sourcing_options({"water": 10}, "chandrayangutta", router.shortest_path) == []


def test_reserve_decrements_stock(world):
    supply = SupplyAgent(world)
    sup = world.suppliers["sup_gachibowli"]
    before = sup.stock["water"]
    supply.reserve(sup, {"water": 100})
    assert sup.stock["water"] == before - 100
    assert supply.total_stock()["water"] == sum(s.stock["water"] for s in world.suppliers.values())


def test_reserve_never_overdraws(world):
    supply = SupplyAgent(world)
    sup = world.suppliers["sup_koti"]
    with pytest.raises(ValueError):
        supply.reserve(sup, {"water": 10_000})
    assert sup.stock["water"] == 600  # unchanged


def test_low_stock_warning_reported_once(world):
    supply = SupplyAgent(world)
    sup = world.suppliers["sup_koti"]
    supply.reserve(sup, {"food": 280})
    supply.reserve(sup, {"food": 5})
    warnings = [e for e in world.events if e.kind == "warning" and "low on food" in e.message]
    assert len(warnings) == 1


def test_can_ever_fulfil(world):
    supply = SupplyAgent(world)
    assert supply.can_ever_fulfil({"water": 1})
    for sup in world.suppliers.values():
        sup.stock["blankets"] = 0
    assert not supply.can_ever_fulfil({"blankets": 5})
