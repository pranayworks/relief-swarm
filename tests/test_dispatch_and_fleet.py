from app.agents.dispatch import _fill
from app.models import OrderIn, OrderStatus, VehiclePhase
from tests.conftest import dry


def _calm(swarm):
    """Dry the city and stop the scenario storm so tests are deterministic."""
    dry(swarm.world)
    swarm.weather.storm_rain_at = lambda *_: 0.0


def test_fill_loads_life_critical_items_first():
    load = _fill({"blankets": 100, "water": 100, "medical": 50}, capacity=120)
    assert load == {"medical": 50, "water": 70}


def test_order_is_dispatched_immediately(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="koti", items={"water": 100}, priority="high"))
    assert order.status is OrderStatus.DISPATCHED
    assert len(order.legs) == 1
    leg = swarm.world.legs[order.legs[0]]
    assert swarm.world.vehicles[leg.vehicle_id].phase is VehiclePhase.TO_PICKUP


def test_large_order_is_split_across_vehicles(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="ameerpet", items={"water": 900}, priority="normal"))
    assert len(order.legs) >= 3
    assert sum(swarm.world.legs[lid].items.get("water", 0) for lid in order.legs) == 900


def test_order_is_delivered_end_to_end(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="koti", items={"water": 100, "medical": 20}))
    swarm.run(120)
    assert order.status is OrderStatus.DELIVERED
    assert order.delivered == {"medical": 20, "water": 100}
    assert all(v.phase is VehiclePhase.IDLE for v in swarm.world.vehicles.values())
    assert any(e.kind == "complete" for e in swarm.world.events)


def test_critical_orders_dispatched_before_normal(swarm):
    _calm(swarm)
    for v in list(swarm.world.vehicles.values())[1:]:
        v.phase = VehiclePhase.TO_PICKUP  # only one vehicle free
        v.target = v.node_id
    normal = swarm._place_order(OrderIn(destination="begumpet", items={"food": 50}, priority="normal"))
    critical = swarm._place_order(OrderIn(destination="koti", items={"medical": 50}, priority="critical"))
    swarm.dispatch.step()
    assert critical.legs and not normal.legs


def test_cut_off_destination_is_blocked_then_recovers(swarm):
    _calm(swarm)
    for edge in swarm.world.neighbours("chandrayangutta"):
        edge.manually_blocked = True
    order = swarm.create_order(OrderIn(destination="chandrayangutta", items={"water": 50}))
    assert order.status is OrderStatus.BLOCKED
    swarm.set_road("falaknuma", "chandrayangutta", blocked=False)
    swarm.step()
    assert order.status is OrderStatus.DISPATCHED


def test_boat_is_used_for_flooded_destination(swarm):
    _calm(swarm)
    for drone in ("DRN-1", "DRN-2"):
        swarm.world.vehicles[drone].available = False  # test the boat path on its own
    swarm.world.nodes["malakpet"].water_level = 1.0
    order = swarm.create_order(OrderIn(destination="malakpet", items={"medical": 60}, priority="critical"))
    leg = swarm.world.legs[order.legs[0]]
    assert swarm.world.vehicles[leg.vehicle_id].kind.value == "boat"
    swarm.weather.step = lambda: None  # hold the flood in place
    swarm.run(200)
    assert order.status is OrderStatus.DELIVERED


def test_vehicle_reroutes_when_road_closes(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="tolichowki", items={"water": 100}))
    leg = swarm.world.legs[order.legs[0]]
    vehicle = swarm.world.vehicles[leg.vehicle_id]
    while not (vehicle.phase is VehiclePhase.TO_DROPOFF and vehicle.path):
        swarm.step()
    # Close the next road on its path; it must replan rather than drive through.
    swarm.set_road(vehicle.node_id, vehicle.path[0], blocked=True)
    vehicle.progress_km = 0.0
    swarm.run(200)
    assert order.status is OrderStatus.DELIVERED
    assert any(e.kind == "reroute" and vehicle.id in e.message for e in swarm.world.events)


def test_drone_flies_small_urgent_load_into_flooded_area(swarm):
    _calm(swarm)
    swarm.world.nodes["malakpet"].water_level = 1.0
    order = swarm.create_order(OrderIn(destination="malakpet", items={"medical": 30}, priority="critical"))
    vehicle = swarm.world.vehicles[swarm.world.legs[order.legs[0]].vehicle_id]
    assert vehicle.airborne and vehicle.capacity == 40
    swarm.weather.step = lambda: None
    swarm.run(120)
    assert order.status is OrderStatus.DELIVERED
    assert swarm.world.counters["drone_deliveries"] >= 1


def test_drone_route_ignores_blocked_roads_but_trucks_do_not(swarm):
    _calm(swarm)
    for edge in swarm.world.neighbours("malakpet"):
        edge.manually_blocked = True
    assert swarm.router.shortest_path("koti", "malakpet") is None
    assert swarm.router.shortest_path("koti", "malakpet", amphibious=True) is None
    flight = swarm.router.shortest_path("koti", "malakpet", amphibious=True, airborne=True)
    assert flight is not None and flight.path[-1] == "malakpet"


def test_big_loads_still_go_by_road(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="ameerpet", items={"water": 300}, priority="normal"))
    kinds = {swarm.world.vehicles[swarm.world.legs[leg].vehicle_id].kind.value for leg in order.legs}
    assert "drone" not in kinds
