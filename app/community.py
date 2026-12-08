"""Community features: missing-person finder and volunteer sign-up.

Privacy: phone numbers are stored for the control room to call back but are
only ever shown masked. Missing-person reports show name, age, area and a short
description so families and rescuers can match people; nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from app.sms import mask, normalise_phone
from app.world import World

Skill = Literal["boat", "swimmer", "tractor", "driver", "medical", "cooking", "electrician", "translator"]
SKILL_LABELS: dict[str, str] = {
    "boat": "Has a boat", "swimmer": "Strong swimmer", "tractor": "Tractor / high vehicle",
    "driver": "Driver with vehicle", "medical": "Doctor / nurse / first aid", "cooking": "Community kitchen",
    "electrician": "Electrician", "translator": "Translator",
}  # fmt: skip
MAX_RECORDS = 2000


class MissingIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    age: int | None = Field(default=None, ge=0, le=120)
    zone: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    description: str = Field(default="", max_length=280)
    contact: str = Field(default="", max_length=20)


class FoundIn(BaseModel):
    note: str = Field(default="", max_length=200)
    zone: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")


class VolunteerIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=6, max_length=20)
    zone: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    skills: list[Skill] = Field(min_length=1, max_length=8)
    note: str = Field(default="", max_length=200)


class CallIn(BaseModel):
    task: str = Field(min_length=1, max_length=200)
    zone: str | None = Field(default=None, min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")


@dataclass
class MissingPerson:
    id: str
    name: str
    age: int | None
    zone: str
    description: str
    contact: str | None
    tick: int
    status: str = "missing"  # missing | found
    found_note: str = ""
    found_zone: str | None = None


@dataclass
class Volunteer:
    id: str
    name: str
    phone: str
    zone: str
    skills: list[str]
    note: str
    tick: int
    status: str = "available"  # available | called
    task: str = ""
    history: list[str] = field(default_factory=list)


class CommunityError(ValueError):
    pass


def _clean(text: str) -> str:
    return " ".join(text.split())


def _zone(world: World, zone: str | None) -> str:
    if zone is None or zone not in world.nodes:
        raise CommunityError(f"unknown area '{zone}'")
    return zone


def report_missing(world: World, req: MissingIn) -> MissingPerson:
    zone = _zone(world, req.zone)
    if len(world.missing) >= MAX_RECORDS:
        raise CommunityError("missing-person register is full")
    person = MissingPerson(
        id=world.next_id("MP"), name=_clean(req.name), age=req.age, zone=zone, description=_clean(req.description),
        contact=normalise_phone(req.contact) if req.contact else None, tick=world.tick,
    )  # fmt: skip
    world.missing[person.id] = person
    world.log("Swarm", "report", f"Missing person reported in {world.nodes[zone].name}: {person.name} ({person.id}).")
    world.post("Control", "all", f"Look out for {person.name}"
               + (f", {person.age}" if person.age is not None else "")
               + f", missing near {world.nodes[zone].name}. {person.description}".rstrip(), kind="system")  # fmt: skip
    return person


def mark_found(world: World, person_id: str, req: FoundIn) -> MissingPerson:
    person = world.missing.get(person_id)
    if person is None:
        raise CommunityError(f"unknown person '{person_id}'")
    person.status = "found"
    person.found_note = _clean(req.note)
    person.found_zone = _zone(world, req.zone) if req.zone else person.zone
    world.count("people_found")
    world.log("Swarm", "complete", f"{person.name} ({person.id}) found safe at {world.nodes[person.found_zone].name}.")
    return person


def search_missing(world: World, query: str = "", zone: str | None = None) -> list[dict]:
    q = _clean(query).lower()
    rows = [
        p for p in world.missing.values()
        if (not q or q in p.name.lower() or q in p.description.lower()) and (not zone or p.zone == zone)
    ]  # fmt: skip
    rows.sort(key=lambda p: (p.status != "missing", -p.tick))
    return [missing_row(world, p) for p in rows[:100]]


def missing_row(world: World, p: MissingPerson) -> dict:
    return {
        "id": p.id, "name": p.name, "age": p.age, "zone": p.zone, "area": world.nodes[p.zone].name,
        "description": p.description, "status": p.status, "tick": p.tick, "found_note": p.found_note,
        "found_at": world.nodes[p.found_zone].name if p.found_zone else None,
        "contact": mask(p.contact) if p.contact else None,
    }  # fmt: skip


def register_volunteer(world: World, req: VolunteerIn) -> Volunteer:
    zone = _zone(world, req.zone)
    phone = normalise_phone(req.phone)
    if phone is None:
        raise CommunityError("enter a valid mobile number")
    for existing in world.volunteers.values():
        if existing.phone == phone:  # update instead of duplicating
            existing.name, existing.zone, existing.skills = _clean(req.name), zone, list(dict.fromkeys(req.skills))
            existing.note = _clean(req.note)
            return existing
    if len(world.volunteers) >= MAX_RECORDS:
        raise CommunityError("volunteer register is full")
    volunteer = Volunteer(
        id=world.next_id("VOL"), name=_clean(req.name), phone=phone, zone=zone,
        skills=list(dict.fromkeys(req.skills)), note=_clean(req.note), tick=world.tick,
    )  # fmt: skip
    world.volunteers[volunteer.id] = volunteer
    skills = ", ".join(SKILL_LABELS[s] for s in volunteer.skills)
    world.log("Swarm", "report", f"Volunteer {volunteer.name} signed up in {world.nodes[zone].name}: {skills}.")
    return volunteer


def call_volunteer(world: World, volunteer_id: str, req: CallIn) -> Volunteer:
    volunteer = world.volunteers.get(volunteer_id)
    if volunteer is None:
        raise CommunityError(f"unknown volunteer '{volunteer_id}'")
    where = world.nodes[_zone(world, req.zone)].name if req.zone else world.nodes[volunteer.zone].name
    volunteer.status = "called"
    volunteer.task = f"{_clean(req.task)} ({where})"
    volunteer.history.append(volunteer.task)
    world.count("volunteers_called")
    world.log("Swarm", "dispatch", f"Volunteer {volunteer.name} called in: {volunteer.task}.")
    return volunteer


def release_volunteer(world: World, volunteer_id: str) -> Volunteer:
    volunteer = world.volunteers.get(volunteer_id)
    if volunteer is None:
        raise CommunityError(f"unknown volunteer '{volunteer_id}'")
    volunteer.status, volunteer.task = "available", ""
    return volunteer


def volunteer_row(world: World, v: Volunteer) -> dict:
    return {
        "id": v.id, "name": v.name, "phone": mask(v.phone), "zone": v.zone, "area": world.nodes[v.zone].name,
        "skills": v.skills, "note": v.note, "status": v.status, "task": v.task,
    }  # fmt: skip


def best_volunteers(world: World, zone: str, skill: str | None = None, limit: int = 5) -> list[dict]:
    """Available volunteers nearest to ``zone`` (straight-line), optionally with a skill."""
    from app.data import haversine_km

    target = world.nodes[zone]
    pool = [v for v in world.volunteers.values() if v.status == "available" and (not skill or skill in v.skills)]
    pool.sort(key=lambda v: haversine_km(world.nodes[v.zone].lat, world.nodes[v.zone].lon, target.lat, target.lon))
    return [volunteer_row(world, v) for v in pool[:limit]]


def community_summary(world: World) -> dict:
    by_skill: dict[str, int] = {}
    for v in world.volunteers.values():
        if v.status == "available":
            for s in v.skills:
                by_skill[s] = by_skill.get(s, 0) + 1
    missing = [p for p in world.missing.values() if p.status == "missing"]
    return {
        "missing_open": len(missing),
        "found": world.counters.get("people_found", 0),
        "missing": search_missing(world)[:30],
        "volunteers_total": len(world.volunteers),
        "volunteers_available": sum(v.status == "available" for v in world.volunteers.values()),
        "volunteers_by_skill": by_skill,
        "volunteers": [volunteer_row(world, v) for v in list(world.volunteers.values())[-40:]],
        "skill_labels": SKILL_LABELS,
    }
