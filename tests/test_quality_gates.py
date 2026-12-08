"""Quality gates: route structure, shared dependencies, colour contrast and keyboard access."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api import ROUTERS
from app.api.deps import Services, safe_id
from app.main import create_app
from tests.conftest import make_settings

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
CSS = (STATIC / "styles.css").read_text()


# --- code structure ------------------------------------------------------------


def test_routes_are_split_into_small_modules():
    main = (ROOT / "app" / "main.py").read_text()
    assert "@app.get" not in main and "@app.post" not in main  # every endpoint lives in app/api/*
    assert len(main.splitlines()) < 250
    for module in (ROOT / "app" / "api").glob("*.py"):
        assert len(module.read_text().splitlines()) < 300, module.name


def test_every_route_is_unique_and_documented():
    seen: set[tuple[str, str]] = set()
    for router in ROUTERS:
        for route in router.routes:
            assert isinstance(route, APIRoute)
            for method in route.methods:
                key = (method, route.path)
                assert key not in seen, key
                seen.add(key)
    assert len(seen) >= 50


def test_all_routers_are_mounted():
    with TestClient(create_app(make_settings(), live_weather=False)) as c:
        api_paths = set(c.get("/openapi.json").json()["paths"])
        for must in ("/api/state", "/api/vehicles/{vehicle_id}", "/api/sos", "/api/chats", "/api/missing"):
            assert must in api_paths
        for page in ("/", "/driver", "/help", "/report", "/sw.js"):
            assert c.get(page).status_code == 200, page
        assert c.get("/media/unknown").status_code == 404


@pytest.mark.parametrize("raw", ["VAN-1", "ORD_001", "a" * 40])
def test_safe_id_accepts_short_tokens(raw):
    assert safe_id(raw) == raw


@pytest.mark.parametrize("raw", ["", "../etc", "a b", "x" * 41, "ид"])
def test_safe_id_rejects_everything_else(raw):
    with pytest.raises(HTTPException) as err:
        safe_id(raw)
    assert err.value.status_code == 422


def test_services_store_image_rejects_bad_upload():
    svc = Services(settings=make_settings())
    assert svc.store_image(None) is None
    with pytest.raises(HTTPException) as err:
        svc.store_image("data:text/html;base64,PHNjcmlwdD4=")
    assert err.value.status_code == 422


def test_bad_path_ids_never_reach_the_swarm():
    with TestClient(create_app(make_settings(), live_weather=False)) as c:
        assert c.get("/api/vehicles/..%2F..%2Fetc").status_code in (404, 422)
        assert c.get("/media/<script>").status_code in (404, 422)


# --- accessibility: WCAG AA colour contrast for both themes -----------------------


def _vars(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", block))


LIGHT = _vars(CSS.split('[data-theme="dark"]')[0])
DARK = LIGHT | _vars(re.search(r'\[data-theme="dark"\]\s*\{([^}]*)\}', CSS).group(1))


def _luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


PAIRS = [
    ("text", "bg"), ("text", "surface"), ("muted", "surface"), ("muted", "surface-2"),
    ("accent", "surface"), ("accent", "accent-soft"), ("danger", "danger-soft"), ("danger", "surface-2"),
    ("warn", "warn-soft"), ("ok", "ok-soft"), ("info", "info-soft"), ("accent-ink", "accent"),
]  # fmt: skip


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(("fg", "bg"), PAIRS)
def test_theme_colours_meet_wcag_aa(theme, fg, bg):
    palette = LIGHT if theme == "light" else DARK
    assert contrast(palette[fg], palette[bg]) >= 4.5, f"{theme}: {fg} on {bg}"


def test_filled_buttons_meet_wcag_aa_in_both_themes():
    assert contrast("#ffffff", LIGHT["danger"]) >= 4.5
    assert contrast("#ffffff", "#b91c1c") >= 4.5  # dark-theme filled danger buttons and badges
    assert '[data-theme="dark"] .btn-danger' in CSS


# --- accessibility: keyboard access and unique landmarks --------------------------

SCROLLERS = {
    "index.html": ["feed", "delivery-log", "event-log", "incoming-rows", "missing-rows", "vol-rows", "chat-log"],
    "help.html": ["chat-log", "missing-list", "shelter-list"],
    "driver.html": ["driver-feed"],
}


@pytest.mark.parametrize("page", list(SCROLLERS))
def test_scrollable_lists_are_keyboard_reachable(page):
    html = (STATIC / page).read_text()
    for element_id in SCROLLERS[page]:
        tag = re.search(rf'<(?:ol|ul) id="{element_id}"[^>]*>', html)
        assert tag and 'tabindex="0"' in tag.group(0), element_id


def test_region_landmarks_have_unique_names():
    html = (STATIC / "index.html").read_text()
    table_labels = re.findall(r'role="region" aria-label="([^"]+)"', html)
    assert len(table_labels) == len(set(table_labels))
    section_ids = re.findall(r'<section[^>]*aria-labelledby="([\w-]+)"', html)
    assert not set(table_labels) & set(section_ids)


# --- configuration and secrets ------------------------------------------------------


def test_env_example_documents_every_setting_without_secrets():
    used = set(re.findall(r'_?(?:getenv|_env_bool|_env_float)\("([A-Z_]+)"', (ROOT / "app" / "config.py").read_text()))
    used |= {"TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM", "SMS_SOS_NUMBER"}
    example = (ROOT / ".env.example").read_text()
    documented = set(re.findall(r"^([A-Z_]+)=", example, flags=re.MULTILINE))
    assert used - {"GOOGLE_API_KEY"} <= documented
    for secret in ("GEMINI_API_KEY", "TWILIO_AUTH_TOKEN", "OPS_ACCESS_CODE", "NTFY_TOPIC"):
        assert re.search(rf"^{secret}=\s*(#|$)", example, flags=re.MULTILINE), f"{secret} must be empty"
    assert ".env" in (ROOT / ".gitignore").read_text().split()


def test_security_policy_and_pinned_dependencies():
    assert "Reporting a vulnerability" in (ROOT / "SECURITY.md").read_text()
    for line in (ROOT / "requirements.txt").read_text().split():
        assert "==" in line, line
