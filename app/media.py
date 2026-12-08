"""In-memory store for delivery photos, signatures and SOS photos.

Images arrive as base64 data URLs (already shrunk in the browser), are checked
against real JPEG / PNG / WebP file signatures, capped in size and count, and
served back under unguessable ids. Nothing is written to disk.
"""

from __future__ import annotations

import base64
import binascii
import re
import secrets
from collections import OrderedDict

MAX_BYTES = 400_000
MAX_ITEMS = 300
_DATA_URL = re.compile(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)$")
_SIGNATURES = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/webp": (b"RIFF",),
}


class MediaError(ValueError):
    """The upload is not a valid, small enough image."""


class MediaStore:
    def __init__(self) -> None:
        self._items: OrderedDict[str, tuple[str, bytes]] = OrderedDict()

    def add_data_url(self, data_url: str) -> str:
        match = _DATA_URL.match(data_url.strip())
        if not match:
            raise MediaError("expected a JPEG, PNG or WebP image")
        content_type, payload = match.groups()
        try:
            raw = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise MediaError("image data is corrupted") from exc
        if len(raw) > MAX_BYTES:
            raise MediaError("image is too large (max 400 KB)")
        if not raw.startswith(_SIGNATURES[content_type]):
            raise MediaError("file content doesn't match its image type")
        media_id = secrets.token_urlsafe(12)
        self._items[media_id] = (content_type, raw)
        while len(self._items) > MAX_ITEMS:
            self._items.popitem(last=False)
        return media_id

    def get(self, media_id: str) -> tuple[str, bytes] | None:
        return self._items.get(media_id)
