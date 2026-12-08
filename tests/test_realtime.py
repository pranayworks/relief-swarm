"""Tests for real road geometry, emergencies, phone push, delivery reports, needs board and bulk lists."""

import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import OrderIn, OrderStatus, VehiclePhase
from app.notify import PhoneNotifier
from app.roads import RoadGeometry, decode_polyline
from app.swarm import Swarm, UnknownZoneError
from app.world import World
from tests.conftest import dry, make_settings


def _calm(swarm):
    dry(swarm.world)
    swarm.weather.storm_rain_at = lambda *_: 0.0


# --------------------------------------------------------------------------- #
# Real road geometry
# --------------------------------------------------------------------------- #


def test_decode_google_polyline():
    # Example from Google's polyline algorithm documentation.
    assert decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@") == [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]]


def _load(geometry, world, handler, google_key=None):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await geometry.load(world.nodes, world.edges, google_key=google_key, client=client)

    return asyncio.run(run())


def test_osrm_geometry_replaces_straight_lines_and_distances():
    world = World.seed()

    def osrm(request: httpx.Request) -> httpx.Response:
        assert "router.project-osrm.org" in str(request.url)
        coords = request.url.path.split("/")[-1].split(";")
        (lon1, lat1), (lon2, lat2) = (map(float, c.split(",")) for c in coords)
        mid = [(lon1 + lon2) / 2 + 0.001, (lat1 + lat2) / 2]
        geometry = {"coordinates": [[lon1, lat1], mid, [lon2, lat2]]}
        return httpx.Response(200, json={"routes": [{"geometry": geometry, "distance": 7300}]})

    geometry = RoadGeometry()
    assert _load(geometry, world, osrm) == "osrm"
    assert all(len(shape) == 3 for shape in geometry.shapes.values())
    assert all(edge.km == 7.3 for edge in world.edges)
    assert geometry.version == 1


def test_google_routes_used_when_key_present():
    world = World.seed()
    seen = []

    def google(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-Goog-Api-Key"))
        route = {"distanceMeters": 5000, "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"}}
        return httpx.Response(200, json={"routes": [route]})

    geometry = RoadGeometry()
    assert _load(geometry, world, google, google_key="k-123") == "google"
    assert seen and set(seen) == {"k-123"}
    assert world.edges[0].km == 5.0


def test_geometry_falls_back_to_straight_lines_offline():
    world = World.seed()
    geometry = RoadGeometry()
    before = [e.km for e in world.edges]
    assert _load(geometry, world, lambda r: httpx.Response(503)) == "straight"
    assert all(len(shape) == 2 for shape in geometry.shapes.values())
    assert [e.km for e in world.edges] == before


def test_real_distances_survive_reset(swarm):
    swarm.roads.km = {swarm.roads.key(e): 9.99 for e in swarm.world.edges}
    swarm.reset()
    assert all(e.km == 9.99 for e in swarm.world.edges)


# --------------------------------------------------------------------------- #
# Emergencies & phone push
# --------------------------------------------------------------------------- #


def test_flooding_raises_one_emergency_and_phone_alert(swarm):
    _calm(swarm)
    swarm.inject_hazard("malakpet", 0.95)
    swarm.inject_hazard("malakpet", 0.0)
    swarm.inject_hazard("malakpet", 0.95)  # still open: no duplicate
    open_ = [e for e in swarm.world.emergencies if not e.acknowledged]
    assert len(open_) == 1 and open_[0].zone == "malakpet" and open_[0].kind == "flood"
    notes = swarm.drain_outbox()
    assert any(n["priority"] == "urgent" and "Malakpet" in n["title"] for n in notes)
    assert swarm.drain_outbox() == []


def test_sos_mobilise_sends_every_idle_team(swarm):
    _calm(swarm)
    emergency = swarm.raise_sos("falaknuma", 40, "families on rooftops")
    assert emergency is not None and "40 people" in emergency.message
    assert swarm.raise_sos("falaknuma", 1, "") is None  # duplicate while open
    order = swarm.mobilize(emergency.id)
    teams = {swarm.world.legs[lid].vehicle_id for lid in order.legs}
    assert len(teams) == len(swarm.world.vehicles)  # all 7 idle vehicles go
    assert order.priority.name == "CRITICAL" and emergency.mobilized and emergency.acknowledged
    with pytest.raises(UnknownZoneError):
        swarm.mobilize("EMG-999")


def test_acknowledge(swarm):
    emergency = swarm.raise_sos("koti", 0, "")
    swarm.acknowledge(emergency.id)
    assert emergency.acknowledged
    assert swarm.raise_sos("koti", 0, "") is not None  # can be raised again after ack


def test_phone_notifier_posts_to_ntfy():
    sent = []

    def ntfy(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200)

    notifier = PhoneNotifier(make_settings(ntfy_topic="relief-test", public_url="https://x.run.app"))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(ntfy)) as client:
            return await notifier.send(
                [{"title": "EMERGENCY: Koti", "message": "Koti flooded", "priority": "urgent"}], client
            )

    assert asyncio.run(run()) == 1
    request = sent[0]
    assert str(request.url) == "https://ntfy.sh/relief-test"
    assert request.headers["Priority"] == "urgent" and request.headers["Click"] == "https://x.run.app"
    assert request.content == b"Koti flooded"


def test_phone_notifier_disabled_without_topic():
    notifier = PhoneNotifier(make_settings())
    assert not notifier.enabled
    assert asyncio.run(notifier.send([{"title": "t", "message": "m"}])) == 0


# --------------------------------------------------------------------------- #
# Ground-team delivery reports, needs board, bulk lists
# --------------------------------------------------------------------------- #


def _deliver_by_hand(swarm, order):
    leg = swarm.world.legs[order.legs[0]]
    vehicle = swarm.world.vehicles[leg.vehicle_id]
    if vehicle.phase is VehiclePhase.TO_PICKUP:
        swarm.confirm_arrival(vehicle.id)
    return leg, vehicle


def test_shortfall_in_delivery_report_is_resent(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="koti", items={"medical": 100}))
    leg, vehicle = _deliver_by_hand(swarm, order)
    swarm.confirm_arrival(vehicle.id, delivered={"medical": 70}, note="30 boxes water-damaged")
    assert leg.delivered_items == {"medical": 70} and leg.note == "30 boxes water-damaged"
    assert order.delivered == {"medical": 70}
    assert order.status is not OrderStatus.DELIVERED
    assert len(order.legs) == 2  # shortfall immediately re-dispatched
    assert swarm.world.legs[order.legs[1]].items == {"medical": 30}
    log = swarm.delivery_log()
    assert log[0]["note"] == "30 boxes water-damaged" and log[0]["to"] == "Koti"


def test_needs_board_tracks_requested_delivered_and_in_transit(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="miyapur", items={"food": 100, "medical": 20}))
    row = next(r for r in swarm.needs_by_zone() if r["zone"] == "miyapur")
    assert row["requested"] == {"food": 100, "medical": 20}
    assert row["in_transit"] == {"food": 100, "medical": 20} and row["delivered"] == {}
    _, vehicle = _deliver_by_hand(swarm, order)
    swarm.confirm_arrival(vehicle.id)
    row = next(r for r in swarm.needs_by_zone() if r["zone"] == "miyapur")
    assert row["delivered"] == {"food": 100, "medical": 20} and row["in_transit"] == {}


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), live_weather=False)) as c:
        yield c


def test_bulk_list_creates_orders(client):
    text = "Koti - 200 tablets and 100 food\nMiyapur, food, 50, high\nno numbers here\n"
    res = client.post("/api/orders/bulk", json={"text": text})
    assert res.status_code == 201
    body = res.json()
    assert body["lines"] == 3 and len(body["created"]) == 2
    assert body["created"][0]["items"] == {"medical": 200, "food": 100}
    assert body["created"][1] == {**body["created"][1], "destination": "miyapur", "items": {"food": 50}}
    needs = {row["zone"] for row in client.get("/api/state").json()["needs"]}
    assert {"koti", "miyapur"} <= needs


def test_emergency_api_flow(client):
    sos = client.post("/api/sos", json={"zone": "falaknuma", "people": 25, "message": "water rising fast"})
    assert sos.status_code == 201
    emg_id = sos.json()["id"]
    state = client.get("/api/state").json()
    assert state["emergencies"][0]["id"] == emg_id and not state["emergencies"][0]["acknowledged"]
    teams = client.post(f"/api/emergencies/{emg_id}/mobilize").json()["teams"]
    assert len(teams) == 7
    assert client.post(f"/api/emergencies/{emg_id}/ack").status_code == 200
    assert client.post("/api/emergencies/EMG-404/ack").status_code == 404
    assert client.post("/api/sos", json={"zone": "atlantis"}).status_code == 422


def test_driver_delivery_report_api(client):
    created = client.post("/api/orders", json={"destination": "koti", "items": {"water": 50}}).json()
    order = next(o for o in client.get("/api/state").json()["orders"] if o["id"] == created["id"])
    vehicle = order["legs"][0]["vehicle"]
    if client.get(f"/api/vehicles/{vehicle}").json()["phase"] == "to_pickup":
        client.post(f"/api/vehicles/{vehicle}/arrive")
    bad = client.post(f"/api/vehicles/{vehicle}/arrive", json={"items": {"water": -5}})
    assert bad.status_code == 422
    ok = client.post(
        f"/api/vehicles/{vehicle}/arrive", json={"items": {"water": 50}, "note": "received by shelter lead"}
    )
    assert ok.json() == {"confirmed": True}
    log = client.get("/api/state").json()["deliveries"]
    assert log[0]["note"] == "received by shelter lead"


def test_geometry_endpoint_and_health(client):
    geometry = client.get("/api/geometry").json()
    assert geometry["provider"] == "straight" and len(geometry["shapes"]) == 27
    health = client.get("/api/health").json()
    assert health["phone_push"] is False and health["roads"] == "straight"


def test_csp_allows_map_tiles_only(client):
    csp = client.get("/").headers["content-security-policy"]
    assert "https://*.basemaps.cartocdn.com" in csp and "script-src 'self';" in csp


def test_background_heartbeat_runs_without_requests():
    settings = make_settings(background_tick_seconds=0.05, seconds_per_tick=0.01)
    app = create_app(settings, live_weather=False)
    with TestClient(app):
        swarm: Swarm = app.state.swarm
        deadline = time.monotonic() + 3
        while swarm.world.tick == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert swarm.world.tick > 0


def test_mobilise_diverts_busy_routine_teams(swarm):
    _calm(swarm)
    routine = swarm.create_order(OrderIn(destination="miyapur", items={"food": 2000}, priority="normal"))
    swarm.dispatch.step()  # second batch: every vehicle now has a routine job
    assert all(v.phase is not VehiclePhase.IDLE for v in swarm.world.vehicles.values())
    emergency = swarm.raise_sos("falaknuma", 30, "")
    order = swarm.mobilize(emergency.id)
    teams = {swarm.world.legs[lid].vehicle_id for lid in order.legs}
    assert len(teams) >= 4  # vehicles not yet loaded are pulled off the routine job
    assert sum(routine.remaining.values()) > 0  # routine work re-queued, not lost
    assert any("diverted" in e.message for e in swarm.world.events)
