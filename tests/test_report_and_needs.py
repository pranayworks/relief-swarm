"""Citizen SOS needs become relief orders; shift report downloads as CSV and JSON."""

from __future__ import annotations

import csv
import io

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import SOS_NEEDS, OrderStatus
from app.report import _safe_cell, build_report, report_csv
from tests.conftest import make_settings


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), live_weather=False)) as test_client:
        yield test_client


def test_every_need_has_a_label():
    assert len(SOS_NEEDS) == 12
    assert all(label for label, _ in SOS_NEEDS.values())


def test_sos_needs_create_a_critical_order(swarm):
    swarm.raise_sos("koti", 10, "water in the ground floor", needs=["drinking_water", "insulin", "baby_food"])
    order = next(o for o in swarm.world.orders.values() if o.notes.startswith("Citizen SOS"))
    assert order.destination == "koti" and order.priority.name == "CRITICAL"
    assert order.requested == {"water": 30, "medical": 10, "food": 10}
    emergency = swarm.world.emergencies[-1] if isinstance(swarm.world.emergencies, list) else None
    if emergency is not None:
        assert "Insulin" in emergency.message


def test_non_urgent_needs_are_high_priority(swarm):
    swarm.raise_sos("ameerpet", 4, "", needs=["food", "blankets"])
    order = next(o for o in swarm.world.orders.values() if o.notes.startswith("Citizen SOS"))
    assert order.priority.name == "HIGH"
    assert order.status in (OrderStatus.DISPATCHED, OrderStatus.PENDING)


def test_needs_without_items_raise_sos_but_no_order(swarm):
    swarm.raise_sos("ameerpet", 2, "", needs=["elderly", "power"])
    assert not any(o.notes.startswith("Citizen SOS") for o in swarm.world.orders.values())


def test_sos_api_accepts_needs_and_rejects_unknown(client):
    ok = client.post("/api/sos", json={"zone": "koti", "people": 3, "needs": ["medicine", "food"]})
    assert ok.status_code == 201
    orders = client.get("/api/state").json()["orders"]
    assert any(o["notes"].startswith("Citizen SOS") for o in orders)
    bad = client.post("/api/sos", json={"zone": "koti", "needs": ["rocket"]})
    assert bad.status_code == 422


def test_report_csv_download(client):
    client.post("/api/orders", json={"destination": "koti", "items": {"water": 50}, "priority": "high"})
    response = client.get("/api/report")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text)))
    flat = [cell for row in rows for cell in row]
    for section in ("SUMMARY", "ORDERS", "DELIVERIES", "SHELTERS", "FLEET", "EMERGENCIES"):
        assert section in flat
    assert "DRN-1" in flat


def test_report_json_download(client):
    response = client.get("/api/report?format=json")
    assert response.status_code == 200
    data = response.json()
    assert data["city"] == "Hyderabad" and len(data["fleet"]) == 9
    assert ".json" in response.headers["content-disposition"]


def test_report_rejects_unknown_format(client):
    assert client.get("/api/report?format=exe").status_code == 422


def test_report_never_contains_phone_numbers(swarm):
    swarm.subscribe("+919876543210", "koti", "English")
    text = report_csv(build_report(swarm.snapshot()))
    assert "9876543210" not in text


@pytest.mark.parametrize("value", ["=HYPERLINK(1)", "+1", "-2", "@cmd"])
def test_csv_formula_injection_is_neutralised(value):
    assert _safe_cell(value).startswith("'")
    assert _safe_cell("Koti") == "Koti" and _safe_cell(5) == 5
