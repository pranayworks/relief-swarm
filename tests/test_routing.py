from app.agents.routing import RouteAgent
from tests.conftest import dry


def test_direct_route_on_dry_roads(world):
    dry(world)
    route = RouteAgent(world).shortest_path("koti", "malakpet")
    assert route is not None
    assert route.path == ["koti", "malakpet"]
    assert route.km > 0
    assert route.cost == route.km  # no hazard, no penalty


def test_same_node_route_is_trivial(world):
    route = RouteAgent(world).shortest_path("koti", "koti")
    assert route is not None and route.path == ["koti"] and route.km == 0


def test_trucks_avoid_flooded_zone(world):
    dry(world)
    world.nodes["malakpet"].water_level = 0.95
    route = RouteAgent(world).shortest_path("koti", "dilsukhnagar")
    assert route is not None
    assert "malakpet" not in route.path


def test_boats_may_cross_flooded_zone(world):
    dry(world)
    world.nodes["malakpet"].water_level = 0.95
    router = RouteAgent(world)
    assert router.shortest_path("koti", "malakpet") is None
    boat = router.shortest_path("koti", "malakpet", amphibious=True)
    assert boat is not None and boat.path[-1] == "malakpet"


def test_risky_roads_are_penalised(world):
    dry(world)
    router = RouteAgent(world)
    edge = world.edge_between("koti", "malakpet")
    clean = router.edge_cost(edge, amphibious=False)
    world.nodes["malakpet"].water_level = 0.6
    assert router.edge_cost(edge, amphibious=False) > clean
    assert router.edge_status(edge) == "risky"


def test_closed_road_blocks_everyone(world):
    dry(world)
    router = RouteAgent(world)
    assert router.set_road("falaknuma", "chandrayangutta", blocked=True)
    assert router.set_road("lb_nagar", "chandrayangutta", blocked=True)
    assert router.shortest_path("falaknuma", "chandrayangutta") is None
    assert router.shortest_path("falaknuma", "chandrayangutta", amphibious=True) is None
    assert router.edge_status(world.edge_between("falaknuma", "chandrayangutta")) == "blocked"
    router.set_road("falaknuma", "chandrayangutta", blocked=False)
    assert router.shortest_path("falaknuma", "chandrayangutta") is not None


def test_unknown_road_is_rejected(world):
    assert RouteAgent(world).set_road("miyapur", "uppal", blocked=True) is False


def test_vehicle_can_drive_out_of_a_flooded_zone(world):
    dry(world)
    world.nodes["malakpet"].water_level = 0.95
    route = RouteAgent(world).shortest_path("malakpet", "koti")
    assert route is not None and route.path == ["malakpet", "koti"]
