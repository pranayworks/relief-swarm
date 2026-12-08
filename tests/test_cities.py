"""Tests for building any city from open data (geocoding, OpenStreetMap areas, elevation)."""

import asyncio
import math

import httpx
import pytest
from fastapi.testclient import TestClient

from app import cities
from app.cities import CityError, build_city, hyderabad, link_areas, pick_areas
from app.main import create_app
from app.swarm import Swarm
from app.world import World
from tests.conftest import make_settings

BLR = (12.9716, 77.5946)
BLR_AREAS = [
    ("Koramangala", 12.9352, 77.6245), ("Indiranagar", 12.9784, 77.6408), ("Whitefield", 12.9698, 77.7500),
    ("Jayanagar", 12.9250, 77.5938), ("Malleshwaram", 13.0035, 77.5710), ("Hebbal", 13.0358, 77.5970),
    ("Yelahanka", 13.1007, 77.5963), ("Electronic City", 12.8452, 77.6602), ("Marathahalli", 12.9591, 77.6974),
    ("Rajajinagar", 12.9915, 77.5554), ("Banashankari", 12.9255, 77.5468), ("HSR Layout", 12.9116, 77.6474),
    ("Bellandur", 12.9258, 77.6764), ("Yeshwanthpur", 13.0285, 77.5400), ("Majestic", 12.9767, 77.5713),
    ("Koramangala", 12.9350, 77.6240),  # duplicate name: dropped
    ("ಕನ್ನಡ ಹೆಸರು", 12.95, 77.60),  # no Latin name: dropped
]  # fmt: skip


def bengaluru_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "geocoding-api" in url:
        assert request.url.params["name"] == "Bengaluru"
        place = {
            "name": "Bengaluru",
            "latitude": BLR[0],
            "longitude": BLR[1],
            "admin1": "Karnataka",
            "country": "India",
        }
        return httpx.Response(200, json={"results": [place]})
    if "overpass" in url:
        elements = [{"lat": lat, "lon": lon, "tags": {"name": name}} for name, lat, lon in BLR_AREAS]
        return httpx.Response(200, json={"elements": elements})
    if "elevation" in url:
        n = len(request.url.params["latitude"].split(","))
        return httpx.Response(200, json={"elevation": [880 + 5 * i for i in range(n)]})
    return httpx.Response(404)


def _build(handler, name="Bengaluru"):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await build_city(name, client)

    return asyncio.run(run())


def test_build_bengaluru_from_open_data():
    city = _build(bengaluru_handler)
    assert city.name == "Bengaluru" and city.region == "Karnataka" and city.source == "openstreetmap"
    names = [n[1] for n in city.nodes]
    assert len(names) == len(set(names)) >= 6 and "ಕನ್ನಡ ಹೆಸರು" not in names
    assert city.languages == ("Kannada",)
    # Flood risk from real elevation: the lowest area is the riskiest.
    risks = {n[1]: n[4] for n in city.nodes}
    assert max(risks.values()) == pytest.approx(0.9) and min(risks.values()) == pytest.approx(0.2)
    # Depots and shelters sit on real areas; boats start in the riskiest places.
    ids = {n[0] for n in city.nodes}
    assert all(s[2] in ids for s in city.suppliers) and set(city.shelters) <= ids
    riskiest = max(city.nodes, key=lambda n: n[4])[0]
    assert ("BOAT-1", riskiest) == (city.vehicles[5][0], city.vehicles[5][4])


def test_generated_city_runs_the_whole_swarm():
    city = _build(bengaluru_handler)
    swarm = Swarm(make_settings(), live_weather=False)
    swarm.set_city(city)
    assert swarm.world.city.name == "Bengaluru" and len(swarm.world.nodes) == len(city.nodes)
    swarm.run(150)  # drill storm crosses Bengaluru; agents raise and deliver orders
    snap = swarm.snapshot()
    assert snap["city"]["name"] == "Bengaluru"
    assert snap["metrics"]["orders_total"] > 0
    assert all(z["name_te"] == "" for z in snap["zones"])


def test_road_network_is_always_connected():
    points = {f"a{i}": (12.9 + 0.02 * math.cos(i), 77.5 + 0.02 * i) for i in range(10)}
    points.update({"far1": (13.5, 78.5), "far2": (13.51, 78.51)})  # an island cluster
    edges = link_areas(points)
    graph = {k: set() for k in points}
    for a, b in edges:
        graph[a].add(b)
        graph[b].add(a)
    seen, stack = set(), ["a0"]
    while stack:
        node = stack.pop()
        if node not in seen:
            seen.add(node)
            stack.extend(graph[node])
    assert seen == set(points)


def test_pick_areas_spreads_out():
    picked = pick_areas([(n, lat, lon) for n, lat, lon in BLR_AREAS], *BLR)
    assert picked[0][0] == "Majestic"  # starts nearest the centre
    assert len(picked) <= cities.MAX_AREAS


def test_unknown_city_is_an_error_not_a_fake_map():
    with pytest.raises(CityError, match="Couldn't find"):
        _build(lambda r: httpx.Response(200, json={"results": []}), "Atlantis")


def test_overpass_outage_is_an_error():
    def handler(request: httpx.Request) -> httpx.Response:
        if "geocoding-api" in str(request.url):
            return bengaluru_handler(request)
        return httpx.Response(504)

    with pytest.raises(CityError, match="OpenStreetMap"):
        _build(handler)


def test_hyderabad_is_the_curated_default():
    city = hyderabad()
    assert city.source == "curated" and city.languages == ("Telugu", "Urdu") and len(city.nodes) == 18
    assert World.seed().city.name == "Hyderabad"


def test_city_api(monkeypatch):
    async def fake_build(name, client=None, country=None):
        async with httpx.AsyncClient(transport=httpx.MockTransport(bengaluru_handler)) as c:
            return await build_city(name, c)

    monkeypatch.setattr(cities, "build_city", fake_build)
    with TestClient(create_app(make_settings(), live_weather=False)) as client:
        picks = client.get("/api/cities").json()
        assert picks["current"] == "Hyderabad" and "Bengaluru" in picks["quick_picks"]
        res = client.post("/api/city", json={"name": "Bengaluru"})
        assert res.status_code == 200 and res.json()["name"] == "Bengaluru"
        state = client.get("/api/state").json()
        assert state["city"]["name"] == "Bengaluru" and state["city"]["languages"] == ["Kannada"]
        assert client.post("/api/city", json={"name": "Hyderabad"}).json()["source"] == "curated"
        assert client.post("/api/city", json={"name": "<script>"}).status_code == 422


VJA = (16.5062, 80.6480)
VJA_AREAS = [
    ("Benz Circle", 16.4995, 80.6560), ("Governorpet", 16.5150, 80.6290), ("Patamata", 16.4905, 80.6700),
    ("Gunadala", 16.5280, 80.6610), ("Bhavanipuram", 16.5300, 80.5900), ("Moghalrajpuram", 16.5050, 80.6480),
    ("Ajit Singh Nagar", 16.5400, 80.6330), ("Auto Nagar", 16.4870, 80.6950), ("Kanuru", 16.4870, 80.6950 + 0.03),
]  # fmt: skip


def test_photon_backup_when_overpass_is_down():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url.split("/")[2])
        if "geocoding-api" in url:
            place = {"name": "Vijayawada", "latitude": VJA[0], "longitude": VJA[1],
                     "admin1": "Andhra Pradesh", "country": "India"}  # fmt: skip
            return httpx.Response(200, json={"results": [place]})
        if "photon" in url:
            assert ("osm_tag", "place:suburb") in request.url.params.multi_items()
            feats = [{"properties": {"name": n}, "geometry": {"coordinates": [lon, lat]}} for n, lat, lon in VJA_AREAS]
            feats.append({"properties": {"name": "Far Away Town"}, "geometry": {"coordinates": [82.0, 18.0]}})
            return httpx.Response(200, json={"features": feats})
        if "elevation" in url:
            n = len(request.url.params["latitude"].split(","))
            return httpx.Response(200, json={"elevation": [20 + i for i in range(n)]})
        return httpx.Response(504)  # every Overpass mirror is busy

    city = _build(handler, "Vijayawada")
    names = {n[1] for n in city.nodes}
    assert city.name == "Vijayawada" and city.languages == ("Telugu",)
    assert len(names) >= cities.MIN_AREAS and "Moghalrajpuram" in names and "Far Away Town" not in names
    assert sum("overpass" in host or "mail.ru" in host for host in seen) == len(cities.OVERPASS_URLS)
