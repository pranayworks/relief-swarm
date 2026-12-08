"""HTML pages, the offline service worker and uploaded media."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

from app.api.deps import STATIC_DIR, safe_id, services

logger = logging.getLogger("reliefswarm")
router = APIRouter()


@router.get("/alerts", include_in_schema=False)
@router.get("/help", include_in_schema=False)
async def help_page() -> FileResponse:
    """Citizen page: SOS, I'm safe, nearest shelters, SMS alerts."""
    return FileResponse(STATIC_DIR / "help.html", headers={"Cache-Control": "no-cache"})


@router.get("/report", include_in_schema=False)
async def report_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "report.html", headers={"Cache-Control": "no-cache"})


@router.get("/sw.js", include_in_schema=False)
async def service_worker() -> FileResponse:
    """Offline cache for the citizen help page (root scope so it covers /help)."""
    return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/media/{media_id}", include_in_schema=False)
async def get_media(media_id: str, request: Request) -> Response:
    item = services(request).media.get(safe_id(media_id))
    if item is None:
        raise HTTPException(status_code=404, detail="not found")
    content_type, raw = item
    return Response(raw, media_type=content_type, headers={"Cache-Control": "private, max-age=86400"})


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@router.get("/driver", include_in_schema=False)
async def driver() -> FileResponse:
    return FileResponse(STATIC_DIR / "driver.html", headers={"Cache-Control": "no-cache"})
