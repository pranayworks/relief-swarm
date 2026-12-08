from app.agents.routing import RouteAgent
from tests.conftest import dry


def test_direct_route_on_dry_roads(world):
    dry(world)
    route = RouteAgent(world).shortest_path("guindy", "velachery")
    assert route is not None
    assert route.path == ["guindy", "velachery"]
    assert route.km > 0
    assert route.cost == route.km  # no hazard, no penalty


def test_same_node_route_is_trivial(world):
    route = RouteAgent(world).shortest_path("adyar", "adyar")
    assert route is not None and route.path == ["adyar"] and route.km == 0


def test_trucks_avoid_flooded_zone(world):
    dry(world)
    world.nodes["velachery"].water_level = 0.95
    route = RouteAgent(world).shortest_path("guindy", "perungudi")
    assert route is not None
    assert "velachery" not in route.path


def test_boats_may_cross_flooded_zone(world):
    dry(world)
    world.nodes["velachery"].water_level = 0.95
    router = RouteAgent(world)
    assert router.shortest_path("guindy", "velachery") is None
    boat = router.shortest_path("guindy", "velachery", amphibious=True)
    assert boat is not None and boat.path[-1] == "velachery"


def test_risky_roads_are_penalised(world):
    dry(world)
    router = RouteAgent(world)
    edge = world.edge_between("guindy", "velachery")
    clean = router.edge_cost(edge, amphibious=False)
    world.nodes["velachery"].water_level = 0.6
    assert router.edge_cost(edge, amphibious=False) > clean
    assert router.edge_status(edge) == "risky"


def test_closed_road_blocks_everyone(world):
    dry(world)
    router = RouteAgent(world)
    assert router.set_road("tambaram", "mudichur", blocked=True)
    assert router.shortest_path("tambaram", "mudichur") is None
    assert router.shortest_path("tambaram", "mudichur", amphibious=True) is None
    assert router.edge_status(world.edge_between("tambaram", "mudichur")) == "blocked"
    router.set_road("tambaram", "mudichur", blocked=False)
    assert router.shortest_path("tambaram", "mudichur") is not None


def test_unknown_road_is_rejected(world):
    assert RouteAgent(world).set_road("avadi", "adyar", blocked=True) is False


def test_vehicle_can_drive_out_of_a_flooded_zone(world):
    dry(world)
    world.nodes["velachery"].water_level = 0.95
    route = RouteAgent(world).shortest_path("velachery", "guindy")
    assert route is not None and route.path == ["velachery", "guindy"]
