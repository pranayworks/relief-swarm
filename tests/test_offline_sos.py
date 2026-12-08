"""SOS without internet: plain SMS (Twilio webhook), offline page cache, saved retries."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.sms import parse_sms_sos, twilio_signature, twiml
from tests.conftest import make_settings

STATIC = Path(__file__).resolve().parent.parent / "static"
ZONES = {"koti": "Koti", "lb_nagar": "LB Nagar", "ameerpet": "Ameerpet", "malakpet": "Malakpet"}
FORM = {"content-type": "application/x-www-form-urlencoded"}


@pytest.fixture
def client(monkeypatch):
    for key in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM", "SMS_SOS_NUMBER"):
        monkeypatch.delenv(key, raising=False)
    with TestClient(create_app(make_settings(), live_weather=False)) as test_client:
        yield test_client


# --- parsing ---------------------------------------------------------------


def test_parse_full_message():
    sos = parse_sms_sos("SOS Koti 5 water insulin", ZONES)
    assert (sos.zone, sos.people, sos.needs) == ("koti", 5, ["drinking_water", "insulin"])


def test_parse_is_case_and_order_free_and_prefers_longest_area():
    sos = parse_sms_sos("help!! 3 old people, need FOOD and blankets at lb nagar", ZONES)
    assert sos.zone == "lb_nagar" and sos.people == 3
    assert sos.needs == ["elderly", "food", "blankets"]


def test_parse_local_words_and_defaults():
    sos = parse_sms_sos("ameerpet paani dawai", ZONES)
    assert sos.people == 1 and sos.needs == ["drinking_water", "medicine"]


def test_parse_unknown_area_and_caps():
    sos = parse_sms_sos("SOS nowhere 999999 water", ZONES)
    assert sos.zone is None and sos.people == 10_000
    assert len(parse_sms_sos("x " * 500, ZONES).text) <= 300


def test_parse_does_not_match_area_inside_another_word():
    assert parse_sms_sos("SOS kotis 2", ZONES).zone is None


def test_twiml_escapes_text():
    assert "&lt;b&gt;" in twiml("<b>") and twiml("ok").startswith("<?xml")


# --- webhook ---------------------------------------------------------------


def test_inbound_sms_raises_sos_and_order(client):
    form = urlencode({"From": "+919876543210", "Body": "SOS LB Nagar 4 water insulin"})
    response = client.post("/api/sms/inbound", content=form, headers=FORM)
    assert response.status_code == 200 and response.headers["content-type"].startswith("application/xml")
    assert "SOS received for LB Nagar" in response.text
    state = client.get("/api/state").json()
    message = state["emergencies"][0]["message"]
    assert "Insulin" in message and "9876543210" not in message and "3210" in message
    assert any(o["notes"].startswith("Citizen SOS") and o["priority"] == "critical" for o in state["orders"])


def test_inbound_sms_unknown_area_gets_help_reply(client):
    response = client.post("/api/sms/inbound", content=urlencode({"Body": "help me"}), headers=FORM)
    assert "Area not found" in response.text and "112" in response.text
    assert client.get("/api/state").json()["emergencies"] == []


def test_inbound_sms_requires_valid_twilio_signature_when_configured(monkeypatch):
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret-token")
    with TestClient(create_app(make_settings(), live_weather=False)) as c:
        params = {"From": "+919876543210", "Body": "SOS Koti 2 food"}
        form = urlencode(params)
        bad = c.post("/api/sms/inbound", content=form, headers={**FORM, "X-Twilio-Signature": "forged"})
        assert bad.status_code == 403
        signature = twilio_signature("secret-token", "http://testserver/api/sms/inbound", params)
        good = c.post("/api/sms/inbound", content=form, headers={**FORM, "X-Twilio-Signature": signature})
        assert good.status_code == 200 and "Koti" in good.text


def test_sms_info_exposes_number_from_env(monkeypatch):
    monkeypatch.setenv("SMS_SOS_NUMBER", "+15550001111")
    with TestClient(create_app(make_settings(), live_weather=False)) as c:
        info = c.get("/api/sms/info").json()
        assert info["number"] == "+15550001111" and info["example"].startswith("SOS")


def test_sms_info_without_number(client):
    assert client.get("/api/sms/info").json()["number"] is None


# --- offline page ----------------------------------------------------------


def test_service_worker_is_served_from_root_scope(client):
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    assert response.headers["cache-control"] == "no-cache"
    assert '"/help"' in response.text and "/api/" in response.text  # API calls are never cached


def test_help_page_has_offline_fallback():
    html = (STATIC / "help.html").read_text()
    js = (STATIC / "help.js").read_text()
    assert 'id="offline-box"' in html and 'id="sms-link"' in html and 'id="net-status"' in html
    assert "serviceWorker" in js and "flushQueue" in js and 'addEventListener("online"' in js
    assert "sms:" in js  # opens the phone's Messages app with the SOS pre-filled
