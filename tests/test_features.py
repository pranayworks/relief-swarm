"""Tests for forecasting, live mode, driver GPS, stock reports, explanations and alerts."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agents.commander import CommanderAgent, _alert_templates
from app.agents.weather import WeatherAgent
from app.main import create_app
from app.models import OrderIn, OrderStatus, VehiclePhase
from app.swarm import Swarm, UnknownZoneError
from tests.conftest import dry, make_settings
from tests.test_commander import FakeModels, commander_with

# --------------------------------------------------------------------------- #
# Forecasting & proactive demand
# --------------------------------------------------------------------------- #


def test_drill_forecast_predicts_flooding_ahead_of_the_storm(swarm):
    swarm.run(40)
    ahead = [n for n in swarm.world.nodes.values() if n.predicted_hazard > n.hazard + 0.05]
    assert ahead, "zones in the storm's path should be predicted to get worse"


def test_forecast_triggers_pre_positioning_before_flooding(swarm):
    for _ in range(200):
        swarm.step()
        if swarm.world.counters.get("pre_positioned"):
            break
    pre = [o for o in swarm.world.orders.values() if o.notes.startswith("Auto: pre-positioned")]
    assert pre, "DemandAgent should order supplies before a shelter floods"
    assert swarm.world.nodes[pre[0].destination].hazard < 0.5  # placed while still dry
    assert any(e.kind == "forecast" for e in swarm.world.events)


def test_live_mode_has_no_simulated_storm_and_starts_dry():
    swarm = Swarm(make_settings(), live_weather=False, mode="live")
    assert swarm.weather.storm_position(10) is None
    assert all(n.water_level == 0 for n in swarm.world.nodes.values())
    swarm.run(60)
    assert all(n.hazard == 0 for n in swarm.world.nodes.values())  # no rain, no flood, no fake data
    assert swarm.world.orders == {}


def test_live_forecast_from_open_meteo_raises_predicted_hazard(world):
    dry(world)

    def handler(request: httpx.Request) -> httpx.Response:
        assert "hourly" in request.url.params and request.url.params["forecast_hours"] == "6"
        body = [{"current": {"precipitation": 0}, "hourly": {"precipitation": [40, 40, 40]}} for _ in world.nodes]
        return httpx.Response(200, json=body)

    agent = WeatherAgent(world, drill=False, live_fetch=True, ttl_seconds=600)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await agent.refresh_live(client)

    asyncio.run(run())
    world.tick += 1
    agent.step()
    assert world.nodes["falaknuma"].forecast_mm == pytest.approx(120.0)
    assert world.nodes["falaknuma"].predicted_hazard >= 0.8
    assert world.nodes["falaknuma"].hazard == 0  # nothing has happened yet: it is a prediction


# --------------------------------------------------------------------------- #
# Driver GPS
# --------------------------------------------------------------------------- #


def _calm(swarm):
    dry(swarm.world)
    swarm.weather.storm_rain_at = lambda *_: 0.0


def test_gps_fix_snaps_vehicle_to_nearest_zone(swarm):
    zone = swarm.update_location("TRK-1", 17.3620, 78.4750)  # next to Charminar
    vehicle = swarm.world.vehicles["TRK-1"]
    assert zone == "charminar" and vehicle.node_id == "charminar"
    assert swarm.fleet.is_tracked(vehicle)
    assert swarm.snapshot()["metrics"]["vehicles_gps"] == 1


def test_gps_outside_city_is_rejected(swarm):
    with pytest.raises(UnknownZoneError):
        swarm.update_location("TRK-1", 12.97, 77.59)  # Bengaluru


def test_tracked_vehicle_is_not_dead_reckoned_and_driver_confirms_arrival(swarm):
    _calm(swarm)
    for v in swarm.world.vehicles.values():
        if v.id != "TRK-1":
            v.phase = VehiclePhase.TO_PICKUP  # keep others busy so TRK-1 gets the job
            v.target = v.node_id
    miyapur = swarm.world.nodes["miyapur"]  # no supplier here
    swarm.update_location("TRK-1", miyapur.lat, miyapur.lon)
    order = swarm.create_order(OrderIn(destination="charminar", items={"water": 50}))
    vehicle = swarm.world.vehicles["TRK-1"]
    assert vehicle.phase is VehiclePhase.TO_PICKUP
    swarm.run(30)
    assert vehicle.node_id == "miyapur" and vehicle.km_travelled == 0  # position only changes via GPS
    assert swarm.vehicle_task("TRK-1")["directions"]  # driver gets a safe route to the supplier
    assert swarm.confirm_arrival("TRK-1")  # at the supplier: loads
    assert vehicle.phase is VehiclePhase.TO_DROPOFF and vehicle.load == {"water": 50}
    assert swarm.vehicle_task("TRK-1")["directions"][-1] == "Charminar"
    assert swarm.confirm_arrival("TRK-1")  # at the shelter: delivers
    assert order.status is OrderStatus.DELIVERED


# --------------------------------------------------------------------------- #
# Stock reports & explanations
# --------------------------------------------------------------------------- #


def test_reported_stock_unblocks_waiting_order(swarm):
    _calm(swarm)
    for sup in swarm.world.suppliers.values():
        sup.stock["blankets"] = 0
    order = swarm.create_order(OrderIn(destination="koti", items={"blankets": 50}))
    assert order.status is OrderStatus.BLOCKED
    swarm.set_stock("sup_koti", "blankets", 300)
    swarm.step()
    assert order.status is OrderStatus.DISPATCHED
    with pytest.raises(UnknownZoneError):
        swarm.set_stock("sup_nowhere", "water", 1)


def test_every_leg_explains_its_choices(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="malakpet", items={"water": 500}))
    for leg_id in order.legs:
        reason = swarm.world.legs[leg_id].reason
        assert "Supplier" in reason and "Vehicle" in reason and "Delivery route" in reason


def test_boat_explanation_mentions_flooding(swarm):
    _calm(swarm)
    swarm.world.nodes["malakpet"].water_level = 1.0
    order = swarm.create_order(OrderIn(destination="malakpet", items={"medical": 50}))
    assert "Boat chosen" in swarm.world.legs[order.legs[0]].reason


# --------------------------------------------------------------------------- #
# Multilingual intake & public alerts
# --------------------------------------------------------------------------- #


def test_telugu_request_is_understood_without_ai(world):
    agent = CommanderAgent(world, make_settings())
    draft = agent.rule_based_parse("టోలిచౌకి లో 200 నీళ్ళు, 50 మందులు అత్యవసరం")
    assert draft == {
        **draft,
        "destination": "tolichowki",
        "items": {"water": 200, "medical": 50},
        "priority": "critical",
        "language": "Telugu",
    }


def test_romanised_hindi_request(world):
    draft = CommanderAgent(world, make_settings()).rule_based_parse("Malakpet mein 300 paani aur 100 khana jaldi")
    assert draft["destination"] == "malakpet" and draft["items"] == {"water": 300, "food": 100}
    assert draft["priority"] == "high"


def test_alert_templates_follow_city_languages():
    alerts = _alert_templates(["Malakpet", "Falaknuma"], "Hyderabad", ["English", "Telugu", "Urdu"])
    assert [a["language"] for a in alerts] == ["English", "Telugu", "Urdu"]
    assert all("Malakpet" in a["text"] and "112" in a["text"] for a in alerts)
    assert "వరద" in alerts[1]["text"] and "سیلاب" in alerts[2]["text"]
    hindi = _alert_templates([], "Delhi", ["English", "Hindi", "Klingon"])
    assert [a["language"] for a in hindi] == ["English", "Hindi"]  # no template, no fake text


def test_gemini_public_alert(world):
    world.nodes["koti"].water_level = 0.9
    payload = {"alerts": [{"language": "English", "text": "Flood in Koti"}, {"language": "Telugu", "text": "కోఠిలో వరద"}]}
    alert = asyncio.run(commander_with(world, FakeModels(text=json.dumps(payload))).public_alert())
    assert alert["source"] == "gemini" and alert["alerts"][1]["text"] == "కోఠిలో వరద"


# --------------------------------------------------------------------------- #
# HTTP API for the new features
# --------------------------------------------------------------------------- #


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), live_weather=False)) as c:
        yield c


def test_mode_switch(client):
    assert client.get("/api/health").json()["mode"] == "drill"
    assert client.post("/api/mode", json={"mode": "live"}).json() == {"mode": "live"}
    state = client.get("/api/state").json()
    assert state["mode"] == "live" and state["storm"] is None and state["city"]["name"] == "Hyderabad"
    assert client.post("/api/mode", json={"mode": "chaos"}).status_code == 422


def test_stock_endpoint(client):
    ok = client.post("/api/suppliers/sup_koti/stock", json={"item": "medical", "quantity": 999})
    assert ok.status_code == 200
    stock = {s["id"]: s["stock"] for s in client.get("/api/state").json()["suppliers"]}
    assert stock["sup_koti"]["medical"] == 999
    assert client.post("/api/suppliers/nope/stock", json={"item": "medical", "quantity": 1}).status_code == 404
    assert client.post("/api/suppliers/sup_koti/stock", json={"item": "gold", "quantity": 1}).status_code == 422
    assert client.post("/api/suppliers/..%2Fetc/stock", json={"item": "water", "quantity": 1}).status_code in (404, 422)


def test_driver_endpoints(client):
    assert "Driver" in client.get("/driver").text
    assert client.post("/api/vehicles/VAN-1/location", json={"lat": 17.385, "lon": 78.4867}).json()["zone"] == "koti"
    task = client.get("/api/vehicles/VAN-1").json()
    assert task["tracked"] is True and task["zone"] == "Koti"
    assert client.post("/api/vehicles/VAN-1/location", json={"lat": 999, "lon": 0}).status_code == 422
    assert client.get("/api/vehicles/NOPE-9").status_code == 404
    assert client.post("/api/vehicles/VAN-1/arrive").json() == {"confirmed": False}


def test_alert_endpoint(client):
    alert = client.post("/api/alert").json()
    assert alert["source"] == "rules" and [a["language"] for a in alert["alerts"]] == ["English", "Telugu", "Urdu"]


def test_access_codes_protect_actions_when_configured():
    settings = make_settings(ops_access_code="ops-secret", driver_access_code="drive-secret")
    with TestClient(create_app(settings, live_weather=False)) as c:
        assert c.post("/api/reset").status_code == 401
        assert c.post("/api/reset", headers={"X-Access-Code": "wrong"}).status_code == 401
        assert c.post("/api/reset", headers={"X-Access-Code": "ops-secret"}).status_code == 200
        fix = {"lat": 17.385, "lon": 78.4867}
        assert c.post("/api/vehicles/VAN-1/location", json=fix).status_code == 401
        assert (
            c.post("/api/vehicles/VAN-1/location", json=fix, headers={"X-Access-Code": "drive-secret"}).status_code
            == 200
        )
        assert c.get("/api/state").status_code == 200  # reading stays public


def test_permissions_policy_allows_gps_and_voice_for_self(client):
    policy = client.get("/").headers["permissions-policy"]
    assert "geolocation=(self)" in policy and "microphone=(self)" in policy and "camera=()" in policy
