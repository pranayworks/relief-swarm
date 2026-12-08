"""Runtime configuration, read once from environment variables.

Secrets (the Gemini API key) are only ever read from the environment, which on
Cloud Run is populated from Secret Manager. They are never logged or sent to
the browser.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Immutable application settings."""

    gemini_api_key: str | None
    use_vertex_ai: bool
    gemini_model: str
    live_weather: bool
    weather_ttl_seconds: float
    seconds_per_tick: float
    max_ticks_per_request: int
    rate_limit_per_minute: int
    mode: str = "drill"  # "drill" (rehearsal storm) or "live" (real weather only)
    live_seconds_per_tick: float = 60.0  # live mode runs in real time
    ops_access_code: str | None = None  # optional: protects control-room actions
    driver_access_code: str | None = None  # optional: protects driver GPS updates
    ntfy_topic: str | None = None  # phone push via the ntfy app (secret topic name)
    ntfy_server: str = "https://ntfy.sh"
    public_url: str | None = None  # dashboard link opened from phone notifications
    google_maps_api_key: str | None = None  # optional: Google Routes API road geometry
    load_road_geometry: bool = True
    background_tick_seconds: float = 0.0  # >0: keep the swarm running with nobody watching

    @property
    def ai_enabled(self) -> bool:
        """Gemini is usable via an API key or via Vertex AI (ADC on Cloud Run)."""
        return bool(self.gemini_api_key) or self.use_vertex_ai


def load_settings() -> Settings:
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"),
        use_vertex_ai=_env_bool("GOOGLE_GENAI_USE_VERTEXAI", False),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        live_weather=_env_bool("LIVE_WEATHER", True),
        weather_ttl_seconds=_env_float("WEATHER_TTL_SECONDS", 600.0),
        seconds_per_tick=_env_float("SECONDS_PER_TICK", 2.0),
        max_ticks_per_request=int(_env_float("MAX_TICKS_PER_REQUEST", 30)),
        rate_limit_per_minute=int(_env_float("RATE_LIMIT_PER_MINUTE", 120)),
        mode="live" if os.getenv("MODE", "drill").strip().lower() == "live" else "drill",
        live_seconds_per_tick=_env_float("LIVE_SECONDS_PER_TICK", 60.0),
        ops_access_code=os.getenv("OPS_ACCESS_CODE") or None,
        driver_access_code=os.getenv("DRIVER_ACCESS_CODE") or None,
        ntfy_topic=os.getenv("NTFY_TOPIC") or None,
        ntfy_server=os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/"),
        public_url=os.getenv("PUBLIC_URL") or None,
        google_maps_api_key=os.getenv("GOOGLE_MAPS_API_KEY") or None,
        load_road_geometry=_env_bool("LOAD_ROAD_GEOMETRY", True),
        background_tick_seconds=_env_float("BACKGROUND_TICK_SECONDS", 10.0),
    )


settings = load_settings()
