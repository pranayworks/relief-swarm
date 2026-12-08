"""Community routes: missing-person finder, volunteers, citizen chat and sending the nearest team."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from app import community as cm
from app.api.deps import ops_guard, services, swarm_of
from app.swarm import Swarm

logger = logging.getLogger("reliefswarm")
router = APIRouter()


T = TypeVar("T")


def community_call(swarm: Swarm, fn: Callable[..., T], *args: Any) -> T:
    """Run a community action on the world, turning its errors into HTTP 404 / 422."""
    try:
        return fn(swarm.world, *args)
    except cm.CommunityError as exc:
        status = 404 if str(exc).startswith(("unknown person", "unknown volunteer", "unknown chat")) else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/api/missing", status_code=201)
async def report_missing(body: cm.MissingIn, request: Request) -> dict[str, Any]:
    """A family reports a missing person; every team gets a look-out message."""
    swarm = swarm_of(request)
    async with swarm.lock:
        person = community_call(swarm, cm.report_missing, body)
        row = cm.missing_row(swarm.world, person)
    services(request).flush(swarm)
    return row


@router.get("/api/missing")
async def search_missing(request: Request, q: str = "", zone: str | None = None) -> list[dict[str, Any]]:
    """Search the missing-person register by name or description, optionally by area."""
    swarm = swarm_of(request)
    async with swarm.lock:
        return cm.search_missing(swarm.world, q[:80], zone)


@router.post("/api/missing/{person_id}/found", dependencies=[Depends(ops_guard)])
async def found_missing(person_id: str, body: cm.FoundIn, request: Request) -> dict[str, Any]:
    swarm = swarm_of(request)
    async with swarm.lock:
        person = community_call(swarm, cm.mark_found, person_id[:20], body)
        return cm.missing_row(swarm.world, person)


@router.post("/api/volunteers", status_code=201)
async def register_volunteer(body: cm.VolunteerIn, request: Request) -> dict[str, Any]:
    """Local people with boats, tractors or skills sign up to help."""
    swarm = swarm_of(request)
    async with swarm.lock:
        volunteer = community_call(swarm, cm.register_volunteer, body)
        return {"id": volunteer.id, "area": swarm.world.nodes[volunteer.zone].name, "status": volunteer.status}


@router.get("/api/volunteers/nearest")
async def nearest_volunteers(request: Request, zone: str, skill: cm.Skill | None = None) -> list[dict[str, Any]]:
    swarm = swarm_of(request)
    async with swarm.lock:
        if zone not in swarm.world.nodes:
            raise HTTPException(status_code=422, detail="unknown area")
        return cm.best_volunteers(swarm.world, zone, skill)


@router.post("/api/volunteers/{volunteer_id}/call", dependencies=[Depends(ops_guard)])
async def call_volunteer(volunteer_id: str, body: cm.CallIn, request: Request) -> dict[str, Any]:
    swarm = swarm_of(request)
    async with swarm.lock:
        volunteer = community_call(swarm, cm.call_volunteer, volunteer_id[:20], body)
        row = cm.volunteer_row(swarm.world, volunteer)
    text = f"ReliefSwarm: you are requested for {volunteer.task}. Reply or call the control room. Stay safe."
    result = await services(request).sms.send_many([(volunteer.phone, text)])
    return row | {"sms": "sent" if result.sent else "preview"}


@router.post("/api/volunteers/{volunteer_id}/release", dependencies=[Depends(ops_guard)])
async def release_volunteer(volunteer_id: str, request: Request) -> dict[str, Any]:
    swarm = swarm_of(request)
    async with swarm.lock:
        return cm.volunteer_row(swarm.world, community_call(swarm, cm.release_volunteer, volunteer_id[:20]))


def chat_for_citizen(swarm: Swarm, chat_id: str, token: str | None) -> cm.ChatThread:
    thread = community_call(swarm, cm.get_thread, chat_id[:20])
    if not cm.check_token(thread, token or ""):
        raise HTTPException(status_code=403, detail="This chat belongs to someone else.")
    return thread


@router.post("/api/chats", status_code=201)
async def start_chat(body: cm.ChatStartIn, request: Request) -> dict[str, Any]:
    """A citizen opens a chat with the control room; keep the token to read replies."""
    swarm = swarm_of(request)
    async with swarm.lock:
        thread = community_call(swarm, cm.start_chat, body)
        return {"id": thread.id, "token": thread.token} | cm.thread_view(swarm.world, thread)


@router.get("/api/chats/{chat_id}")
async def read_chat(chat_id: str, request: Request, x_chat_token: str | None = Header(default=None)) -> dict:
    swarm = swarm_of(request)
    async with swarm.lock:
        return cm.thread_view(swarm.world, chat_for_citizen(swarm, chat_id, x_chat_token))


@router.post("/api/chats/{chat_id}/messages", status_code=201)
async def citizen_message(
    chat_id: str, body: cm.ChatPostIn, request: Request, x_chat_token: str | None = Header(default=None)
) -> dict[str, Any]:
    swarm = swarm_of(request)
    async with swarm.lock:
        thread = chat_for_citizen(swarm, chat_id, x_chat_token)
        cm.citizen_post(swarm.world, thread, body.text)
        return cm.thread_view(swarm.world, thread)


@router.post("/api/chats/{chat_id}/reply", dependencies=[Depends(ops_guard)], status_code=201)
async def control_reply(chat_id: str, body: cm.ChatPostIn, request: Request) -> dict[str, Any]:
    """The control room answers a citizen."""
    swarm = swarm_of(request)
    async with swarm.lock:
        community_call(swarm, cm.control_post, chat_id[:20], body.text)
        return cm.thread_view(swarm.world, swarm.world.chats[chat_id[:20]])


@router.post("/api/chats/{chat_id}/read", dependencies=[Depends(ops_guard)])
async def mark_chat_read(chat_id: str, request: Request) -> dict[str, Any]:
    swarm = swarm_of(request)
    async with swarm.lock:
        thread = community_call(swarm, cm.get_thread, chat_id[:20])
        thread.unread = 0
        return {"id": thread.id, "unread": 0}


@router.post("/api/nearest-team", dependencies=[Depends(ops_guard)])
async def send_nearest_team(body: cm.CallIn, request: Request) -> dict[str, Any]:
    """Send the nearest free vehicle team to an area with a task (from the incoming feed)."""
    swarm = swarm_of(request)
    async with swarm.lock:
        zone = body.zone if body.zone in swarm.world.nodes else None
        if zone is None:
            raise HTTPException(status_code=422, detail="unknown area")
        team = cm.nearest_team(swarm.world, zone)
        if team is None:
            raise HTTPException(status_code=409, detail="No team is free right now; it is queued for the next one.")
        name = swarm.world.nodes[zone].name
        swarm.world.post("Control", team, f"Go to {name}: {body.task}. Reply when you reach.", kind="alert")
        swarm.world.log("Swarm", "dispatch", f"{team} sent to {name}: {body.task}.")
    services(request).flush(swarm)
    return {"team": team, "area": name}
