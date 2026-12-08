from __future__ import annotations

import pytest

from app.config import Settings
from app.swarm import Swarm
from app.world import World


def make_settings(**overrides) -> Settings:
    base = {
        "gemini_api_key": None,
        "use_vertex_ai": False,
        "gemini_model": "gemini-2.5-flash",
        "live_weather": False,
        "weather_ttl_seconds": 600.0,
        "seconds_per_tick": 3600.0,  # clock effectively frozen unless a test runs ticks
        "max_ticks_per_request": 30,
        "rate_limit_per_minute": 1000,
        "load_road_geometry": False,
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def swarm(settings: Settings) -> Swarm:
    return Swarm(settings, live_weather=False)


@pytest.fixture
def world() -> World:
    return World.seed()


def dry(world: World) -> None:
    """Remove all flood water so tests start from a known state."""
    for node in world.nodes.values():
        node.water_level = 0.0
