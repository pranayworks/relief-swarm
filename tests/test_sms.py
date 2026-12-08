"""Tests for public SMS alerts: sign-up, privacy, targeting, Twilio delivery and preview mode."""

import asyncio

import httpx
from fastapi.testclient import TestClient

from app.main import create_app
from app.sms import SmsGateway, mask, normalise_phone
from tests.conftest import dry, make_settings


def test_phone_normalisation():
    assert normalise_phone("98480 22338") == "+919848022338"
    assert normalise_phone("+44 7700 900123") == "+447700900123"
    assert normalise_phone("0091-9848022338") == "+919848022338"
    assert normalise_phone("12345") is None
    assert mask("+919848022338") == "+91••••••2338"


def test_sms_goes_to_affected_areas_in_each_language(swarm):
    dry(swarm.world)
    swarm.subscribe("9848022338", "malakpet", "Telugu")
    swarm.subscribe("9000000001", "miyapur", "English")
    swarm.world.nodes["malakpet"].water_level = 0.9
    alerts = [{"language": "English", "text": "FLOOD ALERT"}, {"language": "Telugu", "text": "వరద హెచ్చరిక"}]
    assert swarm.sms_batch(alerts) == [("+919848022338", "వరద హెచ్చరిక")]  # Miyapur is dry: not messaged
    assert swarm.unsubscribe("+91 98480 22338") and swarm.sms_batch(alerts) == []


def test_preview_mode_without_provider(monkeypatch):
    for key in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM"):
        monkeypatch.delenv(key, raising=False)
    result = asyncio.run(SmsGateway().send_many([("+919848022338", "hi")]))
    assert result.preview and result.sent == 0 and result.recipients[0]["to"] == "+91••••••2338"


def test_twilio_delivery(monkeypatch):
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    monkeypatch.setenv("TWILIO_FROM", "+15550001111")
    calls = []

    def twilio(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(201 if b"To=%2B91" in request.content else 400)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(twilio)) as client:
            return await SmsGateway().send_many([("+919848022338", "alert"), ("+15550002222", "alert")], client)

    result = asyncio.run(run())
    assert (result.sent, result.failed, result.preview) == (1, 1, False)
    assert "/Accounts/AC123/Messages.json" in str(calls[0].url) and calls[0].headers["Authorization"].startswith(
        "Basic "
    )


def test_sms_api_and_privacy():
    with TestClient(create_app(make_settings(), live_weather=False)) as client:
        assert "Get flood alerts by SMS" in client.get("/alerts").text
        assert client.post("/api/subscribers", json={"phone": "98480 22338", "zone": "koti"}).status_code == 201
        assert client.post("/api/subscribers", json={"phone": "123", "zone": "koti"}).status_code == 422
        assert client.post("/api/subscribers", json={"phone": "9848022339", "zone": "atlantis"}).status_code == 422
        state = client.get("/api/state")
        assert state.json()["subscribers"]["by_zone"] == {"koti": 1}
        assert "9848022338" not in state.text  # numbers are never public
        client.post("/api/hazards", json={"node_id": "koti", "severity": 0.95})
        res = client.post("/api/alert/sms").json()
        assert res["recipients"] == 1 and res["preview"] is True and res["sample"][0]["to"].endswith("2338")
        assert client.post("/api/subscribers/remove", json={"phone": "+919848022338"}).json() == {"removed": True}
