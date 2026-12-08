"""Tests for team comms: control <-> vehicle messages, automatic status reports, quick-reply actions."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import OrderIn, VehiclePhase
from app.swarm import UnknownZoneError
from tests.conftest import dry, make_settings
from tests.test_commander import FakeModels, commander_with


def _calm(swarm):
    dry(swarm.world)
    swarm.weather.storm_rain_at = lambda *_: 0.0


def texts(swarm, sender=None, to=None):
    return [
        m.text for m in swarm.world.messages if (sender is None or m.sender == sender) and (to is None or m.to == to)
    ]


def test_new_job_pickup_and_delivery_are_reported_on_the_channel(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="koti", items={"water": 80}))
    vehicle_id = swarm.world.legs[order.legs[0]].vehicle_id
    assert any(t.startswith(f"New job {order.id}") for t in texts(swarm, "Control", vehicle_id))
    swarm.run(150)
    reports = texts(swarm, vehicle_id, "Control")
    assert any(t.startswith("Reached ") and "Loaded 80 water" in t for t in reports)
    assert any(t.startswith("Delivered 80 water at Koti") for t in reports)
    assert swarm.world.last_heard[vehicle_id] > 0


def test_control_can_message_one_team_or_all(swarm):
    swarm.send_to_teams("all", "Fuel up before 6 pm")
    swarm.send_to_teams("TRK-2", "Call me")
    assert swarm.world.messages[-2].to == "all" and swarm.world.messages[-1].to == "TRK-2"
    with pytest.raises(UnknownZoneError):
        swarm.send_to_teams("TRK-99", "hello")


def test_vehicle_inbox_and_read_receipts(swarm):
    swarm.send_to_teams("TRK-2", "Call me")
    swarm.send_to_teams("all", "Briefing at 5")
    swarm.send_to_teams("VAN-1", "Not for TRK-2")
    inbox = swarm.vehicle_messages("TRK-2")
    assert [m["text"] for m in inbox if m["from"] == "Control"] == ["Call me", "Briefing at 5"]
    direct = next(m for m in swarm.world.messages if m.text == "Call me")
    assert direct.seen  # control sees ✓✓ once the driver app has fetched it


def test_quick_reply_road_blocked_closes_the_road_for_everyone(swarm):
    _calm(swarm)
    order = swarm.create_order(OrderIn(destination="tolichowki", items={"water": 100}))
    vehicle = swarm.world.vehicles[swarm.world.legs[order.legs[0]].vehicle_id]
    while not vehicle.path:
        swarm.step()
    here, ahead = vehicle.node_id, vehicle.path[0]
    swarm.driver_message(vehicle.id, "", "road_blocked")
    assert swarm.world.edge_between(here, ahead).manually_blocked
    assert any("closed" in t and vehicle.id in t for t in texts(swarm, "Control", "all"))


def test_quick_reply_need_help_raises_emergency_and_phone_alert(swarm):
    swarm.driver_message("VAN-1", "engine flooded", "need_help")
    emergency = swarm.world.emergencies[-1]
    assert emergency.kind == "team" and "VAN-1 needs help" in emergency.message
    assert any(n["priority"] == "urgent" for n in swarm.drain_outbox())
    assert swarm.world.messages[-1].kind == "alert"


def test_empty_driver_message_rejected(swarm):
    with pytest.raises(UnknownZoneError):
        swarm.driver_message("VAN-1", "  ", None)


def test_fleet_board_counts_vehicles_per_area(swarm):
    board = {row["zone"]: row for row in swarm.fleet_board()}
    assert sum(len(r["vehicles"]) for r in board.values()) == 7
    assert board["kukatpally"]["truck"] == 1 and "TRK-1" in board["kukatpally"]["vehicles"]


def test_mobilisation_broadcasts_to_all_teams(swarm):
    _calm(swarm)
    emergency = swarm.raise_sos("falaknuma", 10, "")
    swarm.mobilize(emergency.id)
    assert any("ALL TEAMS" in t for t in texts(swarm, "Control", "all"))
    assert all(v.phase is not VehiclePhase.IDLE for v in swarm.world.vehicles.values())


def test_gemini_translates_team_messages(world):
    agent = commander_with(world, FakeModels(text="Water has entered the houses"))
    assert asyncio.run(agent.translate("ఇళ్లలోకి నీళ్లు వచ్చాయి")) == "Water has entered the houses"
    assert asyncio.run(agent.translate("all good here")) is None  # English: no call needed


def test_comms_api():
    with TestClient(create_app(make_settings(), live_weather=False)) as client:
        assert client.post("/api/messages", json={"to": "all", "text": "Stay safe"}).status_code == 201
        assert client.post("/api/messages", json={"to": "TRK-9", "text": "x"}).status_code == 422
        assert client.post("/api/messages", json={"to": "all", "text": ""}).status_code == 422
        sent = client.post("/api/vehicles/TRK-1/messages", json={"quick": "on_the_way", "text": "ETA 10 min"})
        assert sent.status_code == 201
        inbox = client.get("/api/vehicles/TRK-1/messages").json()
        assert inbox[-1]["text"] == "On the way 🚚 · ETA 10 min" and inbox[-2]["text"] == "Stay safe"
        assert client.post("/api/vehicles/TRK-1/messages", json={"quick": "dance"}).status_code == 422
        state = client.get("/api/state").json()
        assert state["messages"][-1]["from"] == "TRK-1" and len(state["fleet_board"]) >= 1
        assert "need_help" in state["quick_replies"]
