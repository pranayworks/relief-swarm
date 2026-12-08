"""Public SMS alerts.

Citizens sign up with a mobile number, their area and language (at ``/alerts``
or via the control room). When an alert is sent, each subscriber in an
affected area gets the alert text in their language.

Delivery uses Twilio's REST API when ``TWILIO_ACCOUNT_SID``,
``TWILIO_AUTH_TOKEN`` and ``TWILIO_FROM`` are set. Without them the app runs
in **preview mode**: nothing is sent and the control room sees exactly who
would have received what. Phone numbers never leave the server except to the
SMS provider, and the public dashboard only ever shows counts.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

TWILIO_URL = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
MAX_PER_SEND = 300


def normalise_phone(raw: str, default_country: str = "+91") -> str | None:
    """E.164 form, e.g. '98480 22338' -> '+919848022338'. None if it isn't a plausible mobile number."""
    digits = re.sub(r"[^\d+]", "", raw.strip())
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if not digits.startswith("+"):
        digits = default_country + digits.lstrip("0")
    return digits if re.fullmatch(r"\+\d{10,15}", digits) else None


def mask(phone: str) -> str:
    return phone[:3] + "•" * max(0, len(phone) - 7) + phone[-4:]


@dataclass
class SmsResult:
    sent: int
    failed: int
    preview: bool
    recipients: list[dict[str, str]]


class SmsGateway:
    def __init__(self) -> None:
        self.sid = os.getenv("TWILIO_ACCOUNT_SID")
        self.token = os.getenv("TWILIO_AUTH_TOKEN")
        self.sender = os.getenv("TWILIO_FROM")  # a Twilio number or Messaging Service SID (MG...)

    @property
    def enabled(self) -> bool:
        return bool(self.sid and self.token and self.sender)

    async def send_many(self, messages: list[tuple[str, str]], client: httpx.AsyncClient | None = None) -> SmsResult:
        """messages: (phone, text) pairs."""
        messages = messages[:MAX_PER_SEND]
        recipients = [{"to": mask(phone), "text": text} for phone, text in messages]
        if not self.enabled:
            return SmsResult(sent=0, failed=0, preview=True, recipients=recipients)
        own = client is None
        client = client or httpx.AsyncClient(timeout=10.0)
        sent = failed = 0
        key = "MessagingServiceSid" if str(self.sender).startswith("MG") else "From"
        try:
            for phone, text in messages:
                try:
                    response = await client.post(
                        TWILIO_URL.format(sid=self.sid),
                        data={"To": phone, key: self.sender, "Body": text[:600]},
                        auth=(self.sid or "", self.token or ""),
                    )
                    response.raise_for_status()
                    sent += 1
                except httpx.HTTPError as exc:
                    failed += 1
                    logger.warning("SMS to %s failed: %s", mask(phone), exc)
        finally:
            if own:
                await client.aclose()
        return SmsResult(sent=sent, failed=failed, preview=False, recipients=recipients)


# ---------------------------------------------------------------------------
# Inbound SMS SOS: works on 2G when mobile data and the internet are down.
# Format (any order, any case):  SOS <area> <people> <needs...>
#   e.g. "SOS Koti 5 water insulin"   "help ameerpet 3 elderly food"
# ---------------------------------------------------------------------------

NEED_WORDS: dict[str, str] = {
    "water": "drinking_water", "drinking": "drinking_water", "paani": "drinking_water", "pani": "drinking_water",
    "food": "food", "khana": "food", "rice": "food",
    "medicine": "medicine", "medicines": "medicine", "tablets": "medicine", "dawai": "medicine",
    "insulin": "insulin", "baby": "baby_food", "milk": "baby_food",
    "pads": "sanitary", "sanitary": "sanitary", "hygiene": "sanitary",
    "blanket": "blankets", "blankets": "blankets", "clothes": "blankets",
    "elderly": "elderly", "old": "elderly", "disabled": "elderly", "wheelchair": "elderly",
    "pregnant": "pregnant", "delivery": "pregnant",
    "injured": "injured", "injury": "injured", "hurt": "injured", "bleeding": "injured",
    "pet": "pets", "pets": "pets", "dog": "pets", "cattle": "pets", "cow": "pets",
    "charge": "power", "charging": "power", "power": "power", "battery": "power",
}  # fmt: skip


@dataclass
class SmsSos:
    zone: str | None
    people: int
    needs: list[str]
    text: str


def parse_sms_sos(body: str, zones: dict[str, str]) -> SmsSos:
    """Read a free-form SOS text. ``zones`` maps zone id -> display name."""
    text = " ".join(body.split())[:300]
    lower = text.lower()
    words = re.findall(r"[a-z]+|\d+", lower)
    zone = None
    # Longest area name wins, so "LB Nagar" beats "Nagar"-style partial hits.
    for zone_id, name in sorted(zones.items(), key=lambda kv: -len(kv[1])):
        variants = {name.lower(), zone_id.replace("_", " ")}
        if any(re.search(rf"\b{re.escape(v)}\b", lower) for v in variants):
            zone = zone_id
            break
    numbers = [int(w) for w in words if w.isdigit()]
    people = max(1, min(numbers[0], 10_000)) if numbers else 1
    needs = list(dict.fromkeys(NEED_WORDS[w] for w in words if w in NEED_WORDS))
    return SmsSos(zone=zone, people=people, needs=needs, text=text)


def twilio_signature(token: str, url: str, params: dict[str, str]) -> str:
    """Twilio's X-Twilio-Signature: base64(HMAC-SHA1(token, url + sorted key+value))."""
    payload = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def twiml(message: str) -> str:
    """Minimal TwiML reply, XML-escaped."""
    from xml.sax.saxutils import escape

    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(message)}</Message></Response>'
