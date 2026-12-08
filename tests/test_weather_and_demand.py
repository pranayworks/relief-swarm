import asyncio

import httpx

from app.agents.demand import DemandAgent
from app.agents.weather import WeatherAgent
from tests.conftest import dry


def test_storm_rain_falls_off_with_distance(world):
    agent = WeatherAgent(world, drill=True, live_fetch=False, ttl_seconds=60)
    lat, lon = agent.storm_position(100)
    near = agent.storm_rain_at(lat, lon, 100)
    far = agent.storm_rain_at(lat + 0.3, lon - 0.3, 100)
    assert near > far >= 0


def test_storm_ends(world):
    agent = WeatherAgent(world, drill=True, live_fetch=False, ttl_seconds=60)
    assert agent.storm_position(10_000) is None
    assert agent.storm_rain_at(13.0, 80.2, 10_000) == 0.0


def test_low_lying_zones_flood_first(world):
    dry(world)
    agent = WeatherAgent(world, drill=True, live_fetch=False, ttl_seconds=60)
    agent.storm_rain_at = lambda *_: 2.0  # uniform heavy rain
    for _ in range(30):
        world.tick += 1
        agent.step()
    assert world.nodes["falaknuma"].hazard > world.nodes["gachibowli"].hazard


def test_threshold_crossing_is_reported(world):
    agent = WeatherAgent(world, drill=True, live_fetch=False, ttl_seconds=60)
    agent.inject_hazard("koti", 0.9)
    assert world.nodes["koti"].hazard == 0.9
    assert any(e.kind == "alert" and "Koti" in e.message for e in world.events)


def test_live_weather_batches_all_zones_in_one_call(world):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        body = [{"current": {"precipitation": 12.5, "wind_speed_10m": 40}} for _ in world.nodes]
        return httpx.Response(200, json=body)

    agent = WeatherAgent(world, drill=False, live_fetch=True, ttl_seconds=600)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await agent.refresh_live(client)
            await agent.refresh_live(client)  # within TTL: cached, no second call

    asyncio.run(run())
    assert len(calls) == 1
    assert agent.live_status == "ok"
    assert all(n.live_rain_mm == 12.5 for n in world.nodes.values())


def test_live_weather_failure_degrades_gracefully(world):
    agent = WeatherAgent(world, drill=False, live_fetch=True, ttl_seconds=600)
    transport = httpx.MockTransport(lambda r: httpx.Response(503))

    async def run():
        async with httpx.AsyncClient(transport=transport) as client:
            await agent.refresh_live(client)

    asyncio.run(run())
    assert agent.live_status == "unavailable"


def test_demand_agent_raises_each_order_once(world):
    dry(world)
    placed = []
    agent = DemandAgent(world, placed.append)
    world.nodes["tolichowki"].water_level = 0.6
    agent.step()
    agent.step()
    assert len(placed) == 1 and placed[0].priority == "high"
    world.nodes["tolichowki"].water_level = 0.9
    agent.step()
    agent.step()
    assert len(placed) == 2 and placed[1].priority == "critical"
    assert set(placed[1].items) == {"medical", "water"}
