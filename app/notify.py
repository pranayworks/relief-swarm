"""Real-time phone notifications through ntfy (https://ntfy.sh).

The control room installs the free ntfy app (Android / iOS) and subscribes to
a secret topic name; the server publishes emergencies and forecasts to it, so
alerts reach the phone instantly even when the dashboard is closed. No
account or SDK is needed: publishing is a single HTTPS POST.
"""

from __future__ import annotations

import logging

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class PhoneNotifier:
    def __init__(self, settings: Settings) -> None:
        self.topic = settings.ntfy_topic
        self.url = f"{settings.ntfy_server}/{settings.ntfy_topic}" if settings.ntfy_topic else None
        self.click = settings.public_url
        self.sent = 0

    @property
    def enabled(self) -> bool:
        return self.url is not None

    async def send(self, notes: list[dict[str, str]], client: httpx.AsyncClient | None = None) -> int:
        if not self.url or not notes:
            return 0
        own = client is None
        client = client or httpx.AsyncClient(timeout=5.0)
        delivered = 0
        try:
            for note in notes[-10:]:  # burst cap
                headers = {
                    # HTTP headers must be latin-1: keep titles ASCII, the body carries full text.
                    "Title": note["title"].encode("ascii", "ignore").decode() or "ReliefSwarm",
                    "Priority": "urgent" if note.get("priority") == "urgent" else "default",
                    "Tags": "rotating_light" if note.get("priority") == "urgent" else "cloud_with_rain",
                }
                if self.click:
                    headers["Click"] = self.click
                try:
                    response = await client.post(self.url, content=note["message"].encode(), headers=headers)
                    response.raise_for_status()
                    delivered += 1
                except httpx.HTTPError as exc:
                    logger.warning("Phone notification failed: %s", exc)
        finally:
            if own:
                await client.aclose()
        self.sent += delivered
        return delivered
