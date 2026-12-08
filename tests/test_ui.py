"""UI smoke tests: pages, static assets, icons, accessibility and safe DOM usage."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_settings

STATIC = Path(__file__).resolve().parent.parent / "static"
PAGES = {
    "/": "index.html",
    "/driver": "driver.html",
    "/help": "help.html",
    "/alerts": "help.html",
    "/report": "report.html",
}
SCRIPTS = ["app.js", "driver.js", "help.js", "report.js", "sw.js"]


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), live_weather=False)) as test_client:
        yield test_client


def sprite_ids() -> set[str]:
    return set(re.findall(r'<symbol id="([a-z0-9-]+)"', (STATIC / "icons.svg").read_text()))


@pytest.mark.parametrize("path", list(PAGES))
def test_pages_are_served_with_security_headers(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    csp = response.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_icon_sprite_is_served_and_complete(client):
    response = client.get("/static/icons.svg")
    assert response.status_code == 200
    assert len(sprite_ids()) >= 40


@pytest.mark.parametrize("name", sorted(set(PAGES.values())) + SCRIPTS)
def test_every_icon_reference_exists_in_sprite(name):
    text = (STATIC / name).read_text()
    used = set(re.findall(r"icons\.svg#([a-z0-9-]+)", text))
    used |= set(re.findall(r'\bicon\("([a-z0-9-]+)"', text))
    used |= set(re.findall(r'setIcon\([^,]+,\s*"([a-z0-9-]+)"', text))
    missing = used - sprite_ids()
    assert not missing, f"{name} uses icons missing from icons.svg: {missing}"


@pytest.mark.parametrize("name", sorted(set(PAGES.values())))
def test_static_references_resolve(client, name):
    html = (STATIC / name).read_text()
    for ref in re.findall(r'(?:src|href)="(/static/[^"#?]+)', html):
        assert client.get(ref).status_code == 200, ref


@pytest.mark.parametrize("name", sorted(set(PAGES.values())))
def test_pages_are_accessible(name):
    html = (STATIC / name).read_text()
    assert re.search(r'<html[^>]*\blang="', html)
    assert "<main" in html
    assert '<meta name="viewport"' in html
    assert "<title>" in html
    for match in re.finditer(r'<input\b[^>]*\bid="([^"]+)"[^>]*>', html):
        tag, field = match.group(0), match.group(1)
        if 'type="hidden"' in tag or 'type="range"' in tag:
            continue
        wrapped = re.search(r"<label\b[^>]*>\s*" + re.escape(tag), html)
        labelled = wrapped or f'for="{field}"' in html or "aria-label" in tag or "aria-labelledby" in tag
        assert labelled, f"input #{field} in {name} has no label"
    for img in re.findall(r"<img\b[^>]*>", html):
        assert "alt=" in img


@pytest.mark.parametrize("name", sorted(set(PAGES.values())) + SCRIPTS)
def test_no_unsafe_dom_or_inline_handlers(name):
    text = (STATIC / name).read_text()
    assert ".innerHTML" not in text
    assert "eval(" not in text
    assert not re.search(r"\son(click|load|error|submit|change)=", text)


def test_dashboard_has_navigation_views_and_themes():
    html = (STATIC / "index.html").read_text()
    css = (STATIC / "styles.css").read_text()
    views = set(re.findall(r'data-view-btn="([a-z]+)"', html))
    assert views == {"overview", "inbox", "stats", "operations", "public", "fleet", "insights"}
    for view in views:
        assert f'data-view="{view}"' in html
    assert 'id="btn-theme"' in html
    assert '[data-theme="dark"]' in css
    assert "prefers-reduced-motion" in css


def test_dashboard_uses_icons_not_emoji():
    emoji = re.compile("[\U0001f300-\U0001faff]")
    for name in ("index.html", "driver.html", "help.html"):
        assert not emoji.search((STATIC / name).read_text()), name


def test_dashboard_is_silent_no_siren_audio():
    js = (STATIC / "app.js").read_text()
    assert "AudioContext" not in js and "playSiren" not in js and "createOscillator" not in js
    assert "function notify(" in js and "silent: true" in js
    assert 'id="toasts"' in (STATIC / "index.html").read_text()
