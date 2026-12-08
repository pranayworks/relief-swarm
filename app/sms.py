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
