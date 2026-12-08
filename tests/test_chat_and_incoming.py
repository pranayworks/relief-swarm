"""Citizen chat with the control room, the Overview's incoming feed and 'send nearest team'."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import community as cm
from app.main import create_app
from app.models import VehiclePhase
from tests.conftest import make_settings

STATIC = Path(__file__).resolve().parent.parent / "static"


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), live_weather=False)) as test_client:
        yield test_client


def _start(c, text="Water rising, 4 people on first floor"):
    res = c.post("/api/chats", json={"name": "Lakshmi", "zone": "koti", "text": text})
    assert res.status_code == 201
    return res.json()


def test_citizen_chat_round_trip(client):
    started = _start(client)
    cid, token = started["id"], started["token"]
    assert started["messages"][0]["from"] == "citizen"
    headers = {"X-Chat-Token": token}
    reply = client.post(f"/api/chats/{cid}/reply", json={"text": "Help is on the way"})
    assert reply.status_code == 201 and reply.json()["unread"] == 0
    thread = client.get(f"/api/chats/{cid}", headers=headers).json()
    assert [m["from"] for m in thread["messages"]] == ["citizen", "control"]
    more = client.post(f"/api/chats/{cid}/messages", json={"text": "Thank you"}, headers=headers)
    assert more.status_code == 201 and more.json()["unread"] == 1


def test_chat_token_protects_the_thread(client):
    cid = _start(client)["id"]
    assert client.get(f"/api/chats/{cid}").status_code == 403
    assert client.get(f"/api/chats/{cid}", headers={"X-Chat-Token": "guess"}).status_code == 403
    assert (
        client.post(f"/api/chats/{cid}/messages", json={"text": "hi"}, headers={"X-Chat-Token": "x"}).status_code == 403
    )
    assert client.get("/api/chats/CHAT-999", headers={"X-Chat-Token": "x"}).status_code == 404


def test_chat_tokens_never_appear_in_public_state(client):
    token = _start(client)["token"]
    state = client.get("/api/state").json()
    assert token not in json.dumps(state)
    chats = state["community"]["chats"]
    assert chats[0]["name"] == "Lakshmi" and chats[0]["unread"] == 1


def test_chat_validation(client):
    assert client.post("/api/chats", json={"name": "", "zone": "koti", "text": "x"}).status_code == 422
    assert client.post("/api/chats", json={"name": "A", "zone": "atlantis", "text": "x"}).status_code == 422
    assert client.post("/api/chats", json={"name": "A", "zone": "koti", "text": "x" * 501}).status_code == 422


def test_control_reply_and_read_need_access_code_when_set():
    with TestClient(create_app(make_settings(ops_access_code="ops"), live_weather=False)) as c:
        cid = _start(c)["id"]
        assert c.post(f"/api/chats/{cid}/reply", json={"text": "hi"}).status_code == 401
        assert c.post(f"/api/chats/{cid}/read", json={}).status_code == 401
        assert c.post(f"/api/chats/{cid}/read", json={}, headers={"X-Access-Code": "ops"}).json()["unread"] == 0


def test_thread_keeps_only_recent_messages(world):
    thread = cm.start_chat(world, cm.ChatStartIn(name="A", zone="koti", text="first"))
    for i in range(cm.MAX_THREAD_MESSAGES + 10):
        cm.citizen_post(world, thread, f"m{i}")
    assert len(thread.messages) == cm.MAX_THREAD_MESSAGES and thread.messages[-1]["text"].endswith("69")


def test_incoming_feed_collects_public_requests(client):
    client.post("/api/sos", json={"zone": "koti", "people": 3, "needs": ["insulin"]})
    client.post("/api/missing", json={"name": "Ravi", "zone": "ameerpet"})
    _start(client)
    incoming = client.get("/api/state").json()["community"]["incoming"]
    kinds = {i["type"] for i in incoming}
    assert {"sos", "order", "missing", "chat"} <= kinds
    assert all(not i["done"] for i in incoming if i["type"] in ("sos", "missing", "chat"))


def test_answered_chat_moves_down_the_incoming_feed(client):
    cid = _start(client)["id"]
    client.post("/api/missing", json={"name": "Ravi", "zone": "ameerpet"})
    client.post(f"/api/chats/{cid}/reply", json={"text": "ok"})
    incoming = client.get("/api/state").json()["community"]["incoming"]
    assert incoming[-1]["type"] == "chat" and incoming[-1]["done"]


def test_send_nearest_team(client):
    res = client.post("/api/nearest-team", json={"zone": "koti", "task": "Respond to SOS"})
    assert res.status_code == 200 and res.json()["area"] == "Koti"
    team = res.json()["team"]
    messages = client.get(f"/api/vehicles/{team}/messages").json()
    assert any("Go to Koti" in m["text"] for m in messages)
    assert client.post("/api/nearest-team", json={"zone": "atlantis", "task": "x"}).status_code == 422


def test_nearest_team_picks_closest_free_vehicle(world):
    team = cm.nearest_team(world, "koti")
    assert team == "VAN-1"  # VAN-1 starts at Koti
    world.vehicles["VAN-1"].phase = VehiclePhase.TO_PICKUP
    assert cm.nearest_team(world, "koti") != "VAN-1"
    for v in world.vehicles.values():
        v.available = False
    assert cm.nearest_team(world, "koti") is None


def test_dashboard_has_incoming_chat_and_language_switch():
    html = (STATIC / "index.html").read_text()
    js = (STATIC / "app.js").read_text()
    for marker in ('data-key="incoming"', 'data-key="chat"', 'id="chat-form"', 'id="ui-lang"', "/static/i18n.js"):
        assert marker in html, marker
    assert "function renderIncoming" in js and "function sendNearestTeam" in js and "/api/nearest-team" in js
    help_html = (STATIC / "help.html").read_text()
    assert 'id="tab-chat"' in help_html and 'id="chat-start"' in help_html
    assert "X-Chat-Token" in (STATIC / "help.js").read_text()
