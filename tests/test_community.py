"""Missing-person finder, volunteer sign-up, citizen page languages and the how-to-use tour."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import community as cm
from app.main import create_app
from tests.conftest import make_settings

STATIC = Path(__file__).resolve().parent.parent / "static"


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), live_weather=False)) as test_client:
        yield test_client


# --- missing people ----------------------------------------------------------


def test_report_search_and_find(world):
    person = cm.report_missing(
        world, cm.MissingIn(name="  Ravi   Kumar ", age=9, zone="koti", description="blue shirt")
    )
    assert person.name == "Ravi Kumar" and person.status == "missing"
    assert any("Look out for Ravi Kumar" in m.text for m in world.messages)  # every team is told
    assert cm.search_missing(world, "ravi")[0]["id"] == person.id
    assert cm.search_missing(world, "blue")[0]["id"] == person.id
    assert cm.search_missing(world, "nobody") == []
    assert cm.search_missing(world, zone="ameerpet") == []
    cm.mark_found(world, person.id, cm.FoundIn(note="at shelter", zone="ameerpet"))
    row = cm.search_missing(world, "ravi")[0]
    assert row["status"] == "found" and row["found_at"] == "Ameerpet"
    assert world.counters["people_found"] == 1


def test_open_cases_listed_before_found(world):
    a = cm.report_missing(world, cm.MissingIn(name="Anil", zone="koti"))
    cm.report_missing(world, cm.MissingIn(name="Bina", zone="koti"))
    cm.mark_found(world, a.id, cm.FoundIn())
    assert [r["name"] for r in cm.search_missing(world)] == ["Bina", "Anil"]


def test_missing_contact_is_masked_and_area_validated(world):
    person = cm.report_missing(world, cm.MissingIn(name="Sita", zone="koti", contact="9876543210"))
    row = cm.missing_row(world, person)
    assert "9876543210" not in json.dumps(row) and row["contact"].endswith("3210")
    with pytest.raises(cm.CommunityError):
        cm.report_missing(world, cm.MissingIn(name="X", zone="atlantis"))
    with pytest.raises(cm.CommunityError):
        cm.mark_found(world, "MP-999", cm.FoundIn())


def test_missing_api(client):
    created = client.post("/api/missing", json={"name": "Ravi", "age": 9, "zone": "koti", "contact": "9876543210"})
    assert created.status_code == 201
    pid = created.json()["id"]
    assert client.get("/api/missing", params={"q": "rav"}).json()[0]["id"] == pid
    assert client.post(f"/api/missing/{pid}/found", json={"note": "safe"}).json()["status"] == "found"
    assert client.post("/api/missing/MP-999/found", json={}).status_code == 404
    assert client.post("/api/missing", json={"name": "", "zone": "koti"}).status_code == 422
    assert client.post("/api/missing", json={"name": "A", "zone": "atlantis"}).status_code == 422
    community = client.get("/api/state").json()["community"]
    assert community["found"] == 1 and community["missing_open"] == 0
    assert "9876543210" not in json.dumps(community)


# --- volunteers --------------------------------------------------------------


def _vol(**kw):
    base = {"name": "Asha", "phone": "9123456789", "zone": "malakpet", "skills": ["boat", "swimmer"]}
    return cm.VolunteerIn(**(base | kw))


def test_volunteer_register_dedupes_by_phone(world):
    first = cm.register_volunteer(world, _vol())
    again = cm.register_volunteer(world, _vol(zone="koti", skills=["medical"]))
    assert first.id == again.id and len(world.volunteers) == 1
    assert again.zone == "koti" and again.skills == ["medical"]
    with pytest.raises(cm.CommunityError):
        cm.register_volunteer(world, _vol(phone="12ab34"))


def test_nearest_volunteers_by_skill_and_call_release(world):
    near = cm.register_volunteer(world, _vol(name="Near", phone="9000000001", zone="malakpet"))
    cm.register_volunteer(world, _vol(name="Far", phone="9000000002", zone="miyapur"))
    cm.register_volunteer(world, _vol(name="Medic", phone="9000000003", zone="malakpet", skills=["medical"]))
    boats = cm.best_volunteers(world, "chandrayangutta", "boat")
    assert [v["name"] for v in boats] == ["Near", "Far"]
    cm.call_volunteer(world, near.id, cm.CallIn(task="Boat rescue", zone="chandrayangutta"))
    assert near.status == "called" and "Chandrayangutta" in near.task
    assert [v["name"] for v in cm.best_volunteers(world, "chandrayangutta", "boat")] == ["Far"]
    cm.release_volunteer(world, near.id)
    assert near.status == "available" and near.task == ""
    summary = cm.community_summary(world)
    assert summary["volunteers_by_skill"]["boat"] == 2 and summary["volunteers_available"] == 3


def test_volunteer_api_masks_phone_and_protects_call(monkeypatch):
    with TestClient(create_app(make_settings(ops_access_code="letmein"), live_weather=False)) as c:
        made = c.post(
            "/api/volunteers", json={"name": "Asha", "phone": "9123456789", "zone": "koti", "skills": ["boat"]}
        )
        assert made.status_code == 201
        vid = made.json()["id"]
        state = json.dumps(c.get("/api/state").json()["community"])
        assert "9123456789" not in state and "6789" in state
        assert c.post(f"/api/volunteers/{vid}/call", json={"task": "Boat rescue"}).status_code == 401
        ok = c.post(f"/api/volunteers/{vid}/call", json={"task": "Boat rescue"}, headers={"X-Access-Code": "letmein"})
        assert ok.status_code == 200 and ok.json()["status"] == "called" and ok.json()["sms"] == "preview"
        bad = c.post("/api/volunteers", json={"name": "A", "phone": "9123456789", "zone": "koti", "skills": ["magic"]})
        assert bad.status_code == 422
        assert c.get("/api/volunteers/nearest", params={"zone": "koti", "skill": "boat"}).json() == []


# --- citizen page languages and tour -----------------------------------------


def test_citizen_page_strings_have_all_translations():
    js = (STATIC / "i18n.js").read_text()
    entries = re.findall(r'"([^"]+)": \{\s*te: "([^"]+)",\s*hi: "([^"]+)",\s*ur: "([^"]+)"', js)
    assert len(entries) >= 80
    keys = {e[0] for e in entries}
    html = (STATIC / "help.html").read_text()
    for must in ("I need help", "Send SOS", "Missing people", "Volunteer", "Drinking water", "Sign up as volunteer"):
        assert must in keys and must in html
    assert 'RTL = new Set(["ur"])' in js  # Urdu reads right to left
    assert 'id="ui-lang"' in html


def test_service_worker_caches_translations(client):
    assert "/static/i18n.js" in client.get("/sw.js").text


def test_dashboard_tour_and_community_panels():
    html = (STATIC / "index.html").read_text()
    js = (STATIC / "app.js").read_text()
    assert 'id="tour"' in html and 'id="btn-tour"' in html and 'role="dialog"' in html
    assert js.count("title: ") >= 9 and "reliefswarm.toured" in js and '"Escape"' in js
    assert 'data-key="missing"' in html and 'data-key="volunteers"' in html
    for view in ("inbox", "stats"):
        assert f'view: "{view}"' in js  # the tour covers the new sidebar views
    for marker in (
        'class="city-form',
        'data-key="map"',
        'data-key="incoming"',
        'data-key="chat"',
        'data-key="weather"',
        'data-key="request"',
        'data-key="missing"',
        'id="comms"',
        'id="btn-download"',
    ):
        assert marker in html, marker
