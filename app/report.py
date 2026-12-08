"""Downloadable shift report (CSV for Excel/Sheets, JSON for other systems).

Built from the same snapshot the dashboard shows, so the download always
matches the screen. Phone numbers and access codes never appear in it.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any


def _items(items: dict[str, int] | None) -> str:
    return ", ".join(f"{qty} {name}" for name, qty in (items or {}).items() if qty) or "-"


def build_report(snap: dict[str, Any]) -> dict[str, Any]:
    """Structured report: summary, orders, deliveries, shelters, fleet, emergencies."""
    city = snap["city"]
    return {
        "title": f"ReliefSwarm shift report: {city['name']}",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "city": city["name"],
        "region": city.get("region", ""),
        "mode": snap["mode"],
        "minute": snap["tick"],
        "summary": snap["metrics"],
        "orders": [
            {
                "id": o["id"],
                "destination": o["destination"],
                "priority": o["priority"],
                "status": o["status"],
                "requested": _items(o["requested"]),
                "delivered": _items(o["delivered"]),
                "created_minute": o["created_tick"],
                "delivered_minute": o["delivered_tick"],
                "notes": o.get("notes", ""),
            }
            for o in snap["orders"]
        ],  # fmt: skip
        "deliveries": [
            {
                "minute": d["tick"],
                "order": d["order"],
                "vehicle": d["vehicle"],
                "from": d["from"],
                "to": d["to"],
                "items": _items(d["items"]),
                "verified": d["verified"],
                "photo": bool(d["photo"]),
                "signature": bool(d["signature"]),
                "note": d["note"],
            }
            for d in snap["deliveries"]
        ],  # fmt: skip
        "shelters": [
            {
                "shelter": s["name"],
                "people": s["people"],
                "flood_level": s["hazard"],
                "received": _items(s["received"]),
                "water_days_left": s["water_days"],
                "food_days_left": s["food_days"],
                "marked_safe": s["safe"],
                "open_sos": s["sos"],
            }
            for s in snap["shelters"]
        ],  # fmt: skip
        "fleet": [
            {
                "vehicle": v["id"],
                "kind": v["kind"],
                "capacity": v["capacity"],
                "phase": v["phase"],
                "zone": v["zone"],
                "load": _items(v["load"]),
                "km_travelled": v["km_travelled"],
            }
            for v in snap["vehicles"]
        ],  # fmt: skip
        "emergencies": [
            {
                "id": e["id"],
                "zone": e.get("zone_name", e["zone"]),
                "kind": e["kind"],
                "message": e["message"],
                "acknowledged": e["acknowledged"],
            }
            for e in snap["emergencies"]
        ],  # fmt: skip
    }


def report_csv(report: dict[str, Any]) -> str:
    """One CSV with a titled block per section; opens cleanly in Excel or Sheets."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([report["title"]])
    writer.writerow(["Generated (UTC)", report["generated_at"], "Mode", report["mode"], "Minute", report["minute"]])
    writer.writerow([])
    writer.writerow(["SUMMARY"])
    for key, value in report["summary"].items():
        writer.writerow([key.replace("_", " "), _items(value) if isinstance(value, dict) else value])
    for section in ("orders", "deliveries", "shelters", "fleet", "emergencies"):
        writer.writerow([])
        writer.writerow([section.upper()])
        rows = report[section]
        if not rows:
            writer.writerow(["none"])
            continue
        writer.writerow([key.replace("_", " ") for key in rows[0]])
        for row in rows:
            writer.writerow([_safe_cell(value) for value in row.values()])
    return out.getvalue()


def _safe_cell(value: Any) -> Any:
    """Stop spreadsheet formula injection from free-text fields."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value
