import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_settings


@pytest.fixture
def client():
    app = create_app(make_settings(), live_weather=False)
    with TestClient(app) as test_client:
        yield test_client


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["ai_online"] is False


def test_dashboard_served_with_security_headers(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "ReliefSwarm" in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_state_shape(client):
    state = client.get("/api/state").json()
    assert {"zones", "roads", "vehicles", "suppliers", "orders", "events", "metrics"} <= state.keys()
    assert len(state["zones"]) == 18 and len(state["vehicles"]) == 7
    assert client.get("/api/state").headers["cache-control"] == "no-store"


def test_create_order_and_see_it_in_state(client):
    response = client.post("/api/orders", json={"destination": "koti", "items": {"water": 120}, "priority": "high"})
    assert response.status_code == 201
    order_id = response.json()["id"]
    orders = client.get("/api/state").json()["orders"]
    assert any(o["id"] == order_id and o["requested"] == {"water": 120} for o in orders)


@pytest.mark.parametrize(
    "payload",
    [
        {"destination": "<script>", "items": {"water": 1}},
        {"destination": "koti", "items": {}},
        {"destination": "koti", "items": {"water": 0}},
        {"destination": "koti", "items": {"water": 999999}},
        {"destination": "koti", "items": {"gold": 5}},
        {"destination": "koti", "items": {"water": 5}, "priority": "whenever"},
    ],
)
def test_invalid_orders_rejected_without_echoing_input(client, payload):
    response = client.post("/api/orders", json=payload)
    assert response.status_code == 422
    assert "<script>" not in response.text


def test_unknown_zone_rejected(client):
    response = client.post("/api/orders", json={"destination": "atlantis", "items": {"water": 5}})
    assert response.status_code == 422


def test_parse_endpoint(client):
    draft = client.post("/api/orders/parse", json={"text": "50 medical kits to Malakpet asap"}).json()
    assert draft["destination"] == "malakpet" and draft["priority"] == "critical"


def test_hazard_and_road_endpoints(client):
    assert client.post("/api/hazards", json={"node_id": "koti", "severity": 0.95}).status_code == 200
    assert client.post("/api/hazards", json={"node_id": "koti", "severity": 5}).status_code == 422
    assert (
        client.post("/api/roads", json={"a": "falaknuma", "b": "chandrayangutta", "blocked": True}).status_code == 200
    )
    assert client.post("/api/roads", json={"a": "miyapur", "b": "uppal"}).status_code == 422
    roads = client.get("/api/state").json()["roads"]
    assert any(r["a"] == "falaknuma" and r["b"] == "chandrayangutta" and r["status"] == "blocked" for r in roads)


def test_sitrep_and_reset(client):
    report = client.post("/api/sitrep").json()
    assert report["source"] == "rules" and report["text"]
    client.post("/api/orders", json={"destination": "koti", "items": {"water": 10}})
    assert client.post("/api/reset").json() == {"status": "reset"}
    assert client.get("/api/state").json()["orders"] == []


def test_oversized_body_rejected(client):
    response = client.post("/api/orders/parse", content="x" * 9000, headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_rate_limit():
    app = create_app(make_settings(rate_limit_per_minute=3), live_weather=False)
    with TestClient(app) as c:
        codes = [c.post("/api/hazards", json={"node_id": "koti", "severity": 0.1}).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3:] == [429, 429]


def test_ai_endpoints_have_tighter_limit(client):
    codes = [client.post("/api/orders/parse", json={"text": "10 water to Koti"}).status_code for _ in range(12)]
    assert 429 in codes and codes[0] == 200
