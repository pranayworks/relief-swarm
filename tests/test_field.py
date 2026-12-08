"""Tests for proof of delivery, shelter codes, citizen SOS / safe / shelters, auto status pings,
restock planning and the replay history."""

import base64

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.media import MediaError, MediaStore
from app.models import OrderIn, VehiclePhase
from app.swarm import UnknownZoneError
from tests.conftest import dry, make_settings

JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 200).decode()
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 100).decode()


def _calm(swarm):
    dry(swarm.world)
    swarm.weather.storm_rain_at = lambda *_: 0.0


def _to_dropoff(swarm, destination="charminar", items=None):
    order = swarm.create_order(OrderIn(destination=destination, items=items or {"water": 50}))
    vehicle = swarm.world.vehicles[swarm.world.legs[order.legs[0]].vehicle_id]
    if vehicle.phase is VehiclePhase.TO_PICKUP:
        swarm.confirm_arrival(vehicle.id)
    return order, vehicle


def test_media_store_accepts_only_real_small_images():
    store = MediaStore()
    media_id = store.add_data_url(JPEG)
    assert store.get(media_id)[0] == "image/jpeg"
    with pytest.raises(MediaError):
        store.add_data_url("data:image/jpeg;base64," + base64.b64encode(b"<script>").decode())  # wrong magic bytes
    with pytest.raises(MediaError):
        store.add_data_url("data:text/html;base64,PGI+")
    with pytest.raises(MediaError):
        store.add_data_url("data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 500_000).decode())


def test_delivery_with_photo_signature_and_correct_code(swarm):
    _calm(swarm)
    order, vehicle = _to_dropoff(swarm)
    code = swarm.world.shelter_codes["charminar"]
    swarm.confirm_arrival(vehicle.id, proof={"photo_id": "p1", "signature_id": "s1", "code": code})
    leg = swarm.world.legs[order.legs[0]]
    assert leg.verified is True and leg.photo_id == "p1"
    report = swarm.world.messages[-1].text if swarm.world.messages[-1].sender == vehicle.id else ""
    assert "📷 photo" in report and "✍️ signed" in report and "code verified" in report
    log = swarm.delivery_log()[0]
    assert log["photo"] == "/media/p1" and log["signature"] == "/media/s1" and log["verified"] is True


def test_wrong_shelter_code_is_flagged(swarm):
    _calm(swarm)
    order, vehicle = _to_dropoff(swarm)
    swarm.confirm_arrival(vehicle.id, proof={"code": "0000"})
    assert swarm.world.legs[order.legs[0]].verified is False
    assert any("WRONG shelter code" in m.text for m in swarm.world.messages)


def test_citizen_sos_by_gps_and_safe_checkin(swarm):
    emergency = swarm.raise_sos(None, 6, "water at waist level", lat=17.3315, lon=78.4731, photo_id="x")
    assert emergency.zone == "falaknuma" and emergency.people == 6 and emergency.photo_id == "x"
    with pytest.raises(UnknownZoneError):
        swarm.raise_sos(None, 1, "", lat=28.61, lon=77.21)  # Delhi is not in Hyderabad
    assert swarm.safe_checkin(None, 17.385, 78.4867, 4) == "koti"
    assert swarm.snapshot()["safe_total"] == 4


def test_nearest_open_shelters_first(swarm):
    swarm.world.nodes["mehdipatnam"].water_level = 0.95
    rows = swarm.shelters_near(17.392, 78.44)  # standing in Mehdipatnam
    assert rows[-1]["name"] == "Mehdipatnam" and rows[-1]["status"].startswith("flooded")
    assert rows[0]["km"] <= rows[1]["km"] and "google.com/maps/dir" in rows[0]["directions"]


def test_shelter_board_days_of_supplies(swarm):
    _calm(swarm)
    order, vehicle = _to_dropoff(swarm, "falaknuma", {"water": 300, "food": 200})
    swarm.run(200)
    row = next(r for r in swarm.shelter_board() if r["zone"] == "falaknuma")
    assert row["water_days"] == round(300 / (1000 * 3), 1) and row["code"].isdigit()


def test_silent_team_gets_auto_status_check(swarm):
    _calm(swarm)
    for v in swarm.world.vehicles.values():
        v.km_per_tick = 0.01  # crawl, so trips take long and nobody reports in
    order = swarm.create_order(OrderIn(destination="miyapur", items={"water": 50}))
    vid = swarm.world.legs[order.legs[0]].vehicle_id
    swarm.run(35)
    assert any(m.to == vid and m.text.startswith("Auto check") for m in swarm.world.messages)
    swarm.run(40)
    assert any(e.kind == "warning" and f"{vid} silent" in e.message for e in swarm.world.events)


def test_restock_suggestions_move_surplus_to_low_depots(swarm):
    swarm.world.suppliers["sup_koti"].stock["water"] = 50  # Koti started with 600
    tips = swarm.restock_suggestions()
    tip = next(t for t in tips if t["item"] == "water" and t["to"] == "Koti Medical Wholesale Market")
    assert tip["from"] == "Kukatpally Wholesale Depot" and tip["qty"] > 0


def test_history_frames_for_replay(swarm):
    swarm.run(5)
    frames = list(swarm.world.history)
    assert [f["tick"] for f in frames] == [1, 2, 3, 4, 5]
    assert len(frames[0]["vehicles"]) == 9 and "koti" in frames[0]["hazard"]


def test_field_api():
    with TestClient(create_app(make_settings(), live_weather=False)) as client:
        sos = client.post("/api/sos", json={"lat": 17.3315, "lon": 78.4731, "people": 3, "photo": JPEG})
        assert sos.status_code == 201 and sos.json()["zone"] == "Falaknuma"
        photo_url = client.get("/api/state").json()["emergencies"][0]["photo"]
        image = client.get(photo_url)
        assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
        assert client.post("/api/sos", json={"zone": "koti", "photo": "data:image/jpeg;base64,AAAA"}).status_code == 422
        assert client.post("/api/safe", json={"zone": "koti", "people": 2}).json() == {"zone": "Koti"}
        shelters = client.get("/api/shelters", params={"lat": 17.38, "lon": 78.48}).json()
        assert shelters[0]["km"] is not None
        assert isinstance(client.get("/api/history").json(), list)
        assert client.get("/media/does-not-exist").status_code == 404
        assert "SOS" in client.get("/help").text and client.get("/alerts").status_code == 200
        state = client.get("/api/state").json()
        assert {"shelters", "restock", "safe_total"} <= state.keys()


def test_delivery_proof_api():
    with TestClient(create_app(make_settings(), live_weather=False)) as client:
        created = client.post("/api/orders", json={"destination": "charminar", "items": {"water": 20}}).json()
        order = next(o for o in client.get("/api/state").json()["orders"] if o["id"] == created["id"])
        vid = order["legs"][0]["vehicle"]
        if client.get(f"/api/vehicles/{vid}").json()["phase"] == "to_pickup":
            client.post(f"/api/vehicles/{vid}/arrive")
        code = next(r["code"] for r in client.get("/api/state").json()["shelters"] if r["zone"] == "charminar")
        res = client.post(f"/api/vehicles/{vid}/arrive", json={"photo": JPEG, "signature": PNG, "code": code})
        assert res.json() == {"confirmed": True}
        log = client.get("/api/state").json()["deliveries"][0]
        assert log["verified"] is True and client.get(log["signature"]).headers["content-type"] == "image/png"
        assert client.post(f"/api/vehicles/{vid}/arrive", json={"code": "12a4"}).status_code == 422


def test_report_page_and_map_layer_hosts():
    with TestClient(create_app(make_settings(), live_weather=False)) as client:
        assert "shift report" in client.get("/report").text
        csp = client.get("/").headers["content-security-policy"]
        assert "tilecache.rainviewer.com" in csp and "server.arcgisonline.com" in csp and "script-src 'self';" in csp
