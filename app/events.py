"""Events: the per-occurrence surface of a service project.

An EVENT is one dated/located session of a project (app/projects.py owns the
durable umbrella). Everything that happens *at* an occurrence lives here: RSVP,
self check-in, the organizer's roster + event-leader designation, closing the
event (check out everyone, mint), and the check-in code + QR.

"Leader" throughout means a ``project_leaders`` organizer of the event's project
(resolved event -> project_id). See docs/design/API.md § Events and DOMAIN.md.

(The append-only check-in/out audit trail is app/audit.py -> the ``audit_log``
table; not to be confused with this ``events`` domain table.)
"""
from __future__ import annotations

import asyncio
import logging

import psycopg
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, field_validator

from datetime import datetime, timedelta, timezone

from app import activity, audit, db, live, locations, matching, push, serializers, social, told
from app.auth import bearer, current_user, session_user
from app.deps import When, api_error
from app.projects import (
    Agreement, Needed, PlannedMinutes, agreed_waiver_id, current_waiver, is_leader, leaders, new_code,
)
from app.scan import attested_user_ids, has_attestation, qr_svg
from app.tokens import check_out_elsewhere, do_checkout

router = APIRouter()
log = logging.getLogger("live")

class LeaderFlagIn(BaseModel):
    is_leader: bool


class EventUpdate(BaseModel):
    """Correct an occurrence: when, where, how long, how many are needed, and where exactly.

    ``lat``/``lon`` pin the event for record matching (FEED.md F5); send both
    (nulls clear them). Everything is optional -- only what is sent is written.
    """
    starts_at: When | None = None
    location_text: str | None = None
    expected_minutes: PlannedMinutes | None = None
    volunteers_needed: Needed | None = None   # sent as null, it is cleared
    lat: locations.Latitude | None = None
    lon: locations.Longitude | None = None

    @field_validator("location_text")
    @classmethod
    def _v_location(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not (1 <= len(v) <= 200):
            raise ValueError("location must be 1-200 characters")
        return v


# ---- helpers ----------------------------------------------------------------

def _get_event(event_id: int) -> dict | None:
    """The event row plus a computed is_over flag."""
    return db.query_one(
        f"SELECT *, {serializers.IS_OVER} AS is_over FROM events e WHERE e.id = %s", (event_id,)
    )


def _event_rsvps(event_id: int) -> list[dict]:
    """Everyone who RSVP'd to this event, oldest first, with check-in state: three queries
    however many, as the lead screen asks for it at each check-in."""
    rows = db.query(
        "SELECT r.user_id, u.display_name, r.is_leader, r.created_at, "
        "EXISTS (SELECT 1 FROM project_leaders pl JOIN events e ON e.project_id = pl.project_id "
        "WHERE e.id = r.event_id AND pl.user_id = r.user_id) AS is_organizer FROM rsvps r "
        "JOIN users u ON u.id = r.user_id WHERE r.event_id = %s "
        "ORDER BY r.created_at, r.user_id",
        (event_id,),
    )
    # Who came ({user: still here}), by any participation here, open or closed.
    came = {
        r["user_id"]: r["here"]
        for r in db.query(
            "SELECT user_id, bool_or(checked_out_at IS NULL) AS here FROM participations "
            "WHERE event_id = %s GROUP BY user_id",
            (event_id,),
        )
    }
    seen = attested_user_ids(event_id)
    return [
        {
            "user": {"id": r["user_id"], "display_name": r["display_name"]},  # user_brief's shape
            "is_leader": r["is_leader"],
            # An organizer of the event's project (project_leaders), so the lead screen says so
            # in place of the event-leader switch, which an organizer has no need of.
            "is_organizer": r["is_organizer"],
            "is_checked_in": came.get(r["user_id"], False),
            "has_participated": r["user_id"] in came,
            # Somebody's scan puts them at this event, true even before they check in
            # themselves, so the organizer can see who is actually here (CHECKIN_PROOF.md §6).
            "is_attested": r["user_id"] in seen,
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def _event_response(event_id: int, user_id: int) -> dict:
    """The GET /events/{id} shape: event_detail + project summary + waiver + state."""
    ev = _get_event(event_id)
    pid = ev["project_id"]
    am_leader = is_leader(pid, user_id)
    state = serializers.event_state(event_id, user_id)
    detail = serializers.event_detail(ev, state, am_leader)
    proj = db.query_one("SELECT id, title FROM projects WHERE id = %s", (pid,))
    detail["project"] = {
        "id": pid,
        "title": proj["title"],
        "cover_image_id": serializers.cover_image_id("project", pid),
        # Who to follow to be invited to the next one (SOCIAL.md S12), and whether I do.
        "organizers": [{**p, "is_following": social.is_following(user_id, p["id"])} for p in leaders(pid)],
    }
    detail["waiver"] = current_waiver(pid)
    detail["am_leader"] = am_leader
    return detail


def _require_leader(event_id: int, user_id: int) -> dict:
    """Fetch the event or 404; require the caller to lead its project or 403."""
    ev = _get_event(event_id)
    if not ev:
        raise api_error(404, "not_found")
    if not is_leader(ev["project_id"], user_id):
        raise api_error(403, "not_a_leader")
    return ev


# ---- "which event am I at?" -------------------------------------------------
# Declared BEFORE /events/{event_id} so the literal path wins the match.

@router.get("/events/candidates")
def event_candidates(
    lat: float | None = Query(default=None),
    lon: float | None = Query(default=None),
    user: dict = Depends(current_user),
):
    """Every event currently collecting photos, ranked for this caller.

    ``match`` is what a record posted right now would attach to (FEED.md §4) --
    the log screen shows it as "Posting to ..."; ``candidates`` is the list behind
    its Change link. Coordinates are optional: the check-in / RSVP signals work
    without any location permission at all.
    """
    rows = matching.candidate_rows(user["id"], lat, lon)
    cands = [
        {
            "event_id": r["event_id"],
            "project_id": r["project_id"],
            "project_title": r["project_title"],
            "starts_at": r["starts_at"],
            "location_text": r["location_text"],
            "distance_km": round(r["distance_km"], 2) if r["distance_km"] is not None else None,
            "reason": matching.reason_for(r),
        }
        for r in rows
    ]
    chosen, _ = matching.resolve_event(user["id"], lat, lon)
    match = next((c for c in cands if c["event_id"] == chosen), None)
    return {"match": match, "candidates": cands}


# ---- event detail -----------------------------------------------------------

@router.get("/events/{event_id}")
def get_event(event_id: int, user: dict = Depends(current_user)):
    if not _get_event(event_id):
        raise api_error(404, "not_found")
    return _event_response(event_id, user["id"])


@router.patch("/events/{event_id}")
def update_event(
    event_id: int, body: EventUpdate, user: dict = Depends(current_user)
):
    """Leader: correct this occurrence's schedule, place, or coordinates.

    Project-wide fields (title/description/waiver) stay on the project; this is
    the per-occurrence counterpart, and the only way to pin lat/lon for matching.
    """
    ev = _require_leader(event_id, user["id"])
    # A null clears the number needed and the pin; for the rest, which an event must have, it
    # says nothing.
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items()
            if v is not None or k in ("lat", "lon", "volunteers_needed")}
    told_count = 0
    if data:
        with db.tx() as c:
            # An address is also a LOCATION (LOCATIONS.md): a changed one re-links
            # this event, and either teaches that venue where it is or inherits
            # coordinates it already knows.
            lat = data.get("lat", ev["lat"])
            lon = data.get("lon", ev["lon"])
            if "location_text" in data:
                loc_id, lat2, lon2 = locations.apply_to_event(c, data["location_text"], lat, lon)
                data["location_id"] = loc_id
                if (lat2, lon2) != (lat, lon):
                    data["lat"], data["lon"] = lat2, lon2
            else:
                locations.teach(c, ev["location_id"], lat, lon)
            sets = ", ".join(f"{k} = %s" for k in data)
            c.execute(
                f"UPDATE events SET {sets}, updated_at = now() WHERE id = %s",
                list(data.values()) + [event_id],
            )
            # A new time or place is news to whoever is coming, while it can still be.
            new = [word for word, k in (("time", "starts_at"), ("place", "location_text"))
                   if k in data and data[k] != ev[k]]
            moved = False
            if new:
                marks, was = [], []
                if "time" in new:
                    marks.append("starts_moved_at = now(), starts_was = %s")
                    was.append(ev["starts_at"])
                if "place" in new:
                    marks.append("place_moved_at = now()")
                moved = c.execute(
                    f"UPDATE events e SET {', '.join(marks)} WHERE e.id = %s "
                    f"AND NOT {serializers.IS_OVER} RETURNING id", was + [event_id]).fetchone()
        if moved:
            told_count = told.tell(event_id, f"New {' and '.join(new)}. Tap to see it.")
    return {**_event_response(event_id, user["id"]), "told": told_count}


# ---- RSVP / self check-in ---------------------------------------------------

@router.post("/events/{event_id}/rsvp")
def rsvp(event_id: int, user: dict = Depends(current_user)):
    """RSVP to an event any time it is not over. Idempotent."""
    ev = _get_event(event_id)
    if not ev:
        raise api_error(404, "not_found")
    if ev["is_over"]:
        raise api_error(409, "event_over")
    with db.tx() as c:
        row = c.execute(
            "INSERT INTO rsvps(event_id, user_id) VALUES (%s, %s) "
            "ON CONFLICT (event_id, user_id) DO NOTHING RETURNING id",
            (event_id, user["id"]),
        ).fetchone()
        # Only a NEW rsvp is news: re-tapping an idempotent endpoint must not
        # re-announce it to everyone's feed.
        if row:
            activity.record(c, "rsvp", user["id"], event_id=event_id)
    if row:
        push.announce_activity(user, "rsvp", event_id)   # after the commit (P5)
    return _event_response(event_id, user["id"])


@router.delete("/events/{event_id}/rsvp")
def cancel_rsvp(event_id: int, user: dict = Depends(current_user)):
    """Take an RSVP back, while the event is not over: off Who's coming, and its
    news out of the feed and the bell (activity.retract). Idempotent. Someone who
    has checked in came, so there is nothing to cancel (409)."""
    ev = _get_event(event_id)
    if not ev:
        raise api_error(404, "not_found")
    if ev["is_over"]:
        raise api_error(409, "event_over")
    with db.tx() as c:
        came = c.execute(
            "SELECT 1 FROM participations WHERE event_id = %s AND user_id = %s LIMIT 1",
            (event_id, user["id"]),
        ).fetchone()
        if came:
            raise api_error(409, "already_checked_in")
        c.execute(
            "DELETE FROM rsvps WHERE event_id = %s AND user_id = %s", (event_id, user["id"])
        )
        activity.retract(c, "rsvp", user["id"], event_id=event_id)
    return _event_response(event_id, user["id"])


@router.post("/events/{event_id}/checkin")
def self_checkin(
    event_id: int, body: Agreement | None = None, user: dict = Depends(current_user)
):
    """The event's own, ASSERTED check-in (no QR): the person agreed to the waiver
    on the event's check-in screen. Through the gate (agreed_waiver_id), ensure an
    RSVP, then create a participation pinned to the waiver they agreed to (I6).

    "I say I was here": ``attested`` is false unless somebody already scanned
    this person at this event, in which case the sighting catches up with them
    (CHECKIN_PROOF.md P8 / §5.4).
    """
    ev = _get_event(event_id)
    if not ev:
        raise api_error(404, "not_found")
    waiver_id = agreed_waiver_id(ev, body)
    pid = ev["project_id"]
    attested = has_attestation(event_id, user["id"])
    try:
        with db.tx() as c:
            c.execute(
                "INSERT INTO rsvps(event_id, user_id) VALUES (%s, %s) "
                "ON CONFLICT (event_id, user_id) DO NOTHING",
                (event_id, user["id"]),
            )
            closed = check_out_elsewhere(c, user["id"], event_id)
            part = c.execute(
                "INSERT INTO participations(event_id, user_id, waiver_id, attested) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (event_id, user["id"], waiver_id, attested),
            ).fetchone()
            audit.log(
                c, "check_in", actor_user_id=user["id"], subject_user_id=user["id"],
                project_id=pid, event_id=event_id, participation_id=part["id"],
            )
            activity.record(c, "checked_in", user["id"], event_id=event_id, project_id=pid)
    except psycopg.errors.UniqueViolation:
        raise api_error(409, "already_checked_in")
    push.announce_activity(user, "checked_in", event_id)
    out = _event_response(event_id, user["id"])
    if not out["my_open_participation"]:  # a check-in sent at the same moment has closed this one
        raise api_error(409, "checked_in_elsewhere")
    out["my_open_participation"]["checked_out_elsewhere"] = closed
    return out


# ---- RSVP roster + event-leader designation ---------------------------------

@router.get("/events/{event_id}/rsvps")
def list_rsvps(event_id: int, user: dict = Depends(current_user)):
    """The organizer's view of everyone who RSVP'd. Leaders only."""
    _require_leader(event_id, user["id"])
    return _event_rsvps(event_id)


@router.post("/events/{event_id}/rsvps/{user_id}/leader")
def set_rsvp_leader(
    event_id: int,
    user_id: int,
    body: LeaderFlagIn,
    user: dict = Depends(current_user),
):
    """Toggle a RSVP'd volunteer's event-leader designation. Organizer only."""
    _require_leader(event_id, user["id"])
    with db.tx() as c:
        cur = c.execute(
            "UPDATE rsvps SET is_leader = %s WHERE event_id = %s AND user_id = %s",
            (body.is_leader, event_id, user_id),
        )
        if cur.rowcount == 0:
            raise api_error(404, "not_found")
    return _event_rsvps(event_id)


# ---- close ------------------------------------------------------------------

@router.post("/events/{event_id}/close")
def close_event(event_id: int, user: dict = Depends(current_user)):
    """Leader: complete the event and check out everyone still on site (mint). Before its
    start, with nobody checked in, that calls it off, which whoever said they are coming is
    told (S20)."""
    ev = _require_leader(event_id, user["id"])
    if ev["status"] != "open":
        raise api_error(409, "event_not_open")
    with db.tx() as c:
        off = c.execute(
            "UPDATE events SET status = 'completed', updated_at = now(), "
            "called_off_at = CASE WHEN now() < starts_at AND NOT EXISTS "
            "  (SELECT 1 FROM participations p WHERE p.event_id = events.id) THEN now() END "
            "WHERE id = %s RETURNING called_off_at", (event_id,),
        ).fetchone()["called_off_at"]
        # Check out everyone still on site, in the same tx (capped mint each).
        open_parts = c.execute(
            "SELECT p.id, p.user_id, p.checked_in_at, p.event_id, "
            "       e.project_id, e.expected_minutes "
            "FROM participations p JOIN events e ON e.id = p.event_id "
            "WHERE p.event_id = %s AND p.checked_out_at IS NULL",
            (event_id,),
        ).fetchall()
        for part in open_parts:
            do_checkout(c, part, actor_user_id=user["id"])
    told_count = told.tell(event_id, "Called off. Don't go.") if off else 0
    return {**_event_response(event_id, user["id"]), "told": told_count}


# ---- check-in code + QR -----------------------------------------------------

@router.post("/events/{event_id}/code/regenerate")
def regenerate_code(event_id: int, user: dict = Depends(current_user)):
    """A new code while the event is not over. Once it is, the code checks nobody in, and
    anyone still there checks out with it, so it stays (409 event_over, as an invite)."""
    if _require_leader(event_id, user["id"])["is_over"]:
        raise api_error(409, "event_over")
    code = new_code()
    with db.tx() as c:
        c.execute(
            "UPDATE events SET checkin_code = %s, updated_at = now() WHERE id = %s",
            (code, event_id),
        )
    return {"checkin_code": code}


@router.get("/events/{event_id}/qr.svg")
def event_qr(event_id: int, request: Request, user: dict = Depends(current_user)):
    ev = _require_leader(event_id, user["id"])
    host = request.headers.get("host", "")
    return qr_svg(f"{request.url.scheme}://{host}/#/c/{ev['checkin_code']}")


# ---- add to calendar --------------------------------------------------------

def _ics_text(value: str) -> str:
    """A TEXT value, escaped as iCalendar reads it (RFC 5545 §3.3.11)."""
    value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return "\\n".join(value.splitlines())


def _ics_fold(line: str) -> str:
    """A content line folded at 75 octets (RFC 5545 §3.1), never inside a character."""
    parts = [""]
    for ch in line:
        if len((parts[-1] + ch).encode()) > 75:
            parts.append(" ")
        parts[-1] += ch
    return "\r\n".join(parts)


@router.get("/events/{event_id}/calendar.ics")
def event_calendar(event_id: int, request: Request):
    """The event as a calendar entry: its project's name, its place and time, and a link to
    its page. No session: a phone's calendar opens the link itself, and the name and place
    are on the project's shared link already (app/main.py project_card)."""
    ev = db.query_one(
        "SELECT e.starts_at, e.expected_minutes, e.location_text, p.title "
        "FROM events e JOIN projects p ON p.id = e.project_id WHERE e.id = %s", (event_id,))
    if ev is None:
        raise api_error(404, "not_found")
    host = request.headers.get("host", "")
    link = f"{request.url.scheme}://{host}/#/events/{event_id}"

    def utc(t: datetime) -> str:
        return t.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Active Impact//EN", "BEGIN:VEVENT",
        f"UID:event-{event_id}@{host}",
        f"DTSTAMP:{utc(datetime.now(timezone.utc))}",
        f"DTSTART:{utc(ev['starts_at'])}",
        f"DTEND:{utc(ev['starts_at'] + timedelta(minutes=ev['expected_minutes']))}",
        f"SUMMARY:{_ics_text(ev['title'])}",
        f"LOCATION:{_ics_text(ev['location_text'])}",
        f"URL:{link}",
        f"DESCRIPTION:{link}",
        "END:VEVENT", "END:VCALENDAR",
    ]
    return Response(
        "".join(_ics_fold(line) + "\r\n" for line in lines),
        media_type="text/calendar",
        headers={"Content-Disposition": f'inline; filename="event-{event_id}.ics"'},
    )


# ---- roster -----------------------------------------------------------------

@router.get("/events/{event_id}/roster")
def roster(event_id: int, user: dict = Depends(current_user)):
    """Every check-in at the event, not a page of them: the lead screen and the printed
    roster are the whole of who came (one event's people, as Who's coming is)."""
    _require_leader(event_id, user["id"])
    rows = db.query(
        "SELECT p.*, u.display_name, w.version AS waiver_version FROM participations p "
        "JOIN users u ON u.id = p.user_id "
        "JOIN waivers w ON w.id = p.waiver_id WHERE p.event_id = %s "
        "ORDER BY p.checked_in_at DESC, p.id DESC",
        (event_id,),
    )
    participations = [
        {
            "id": r["id"],
            "user": {"id": r["user_id"], "display_name": r["display_name"]},  # user_brief's shape
            "checked_in_at": r["checked_in_at"],
            "checked_out_at": r["checked_out_at"],
            "minutes": r["minutes"],
            "tokens_awarded": r["tokens_awarded"],
            "tokens_held": r["tokens_held"],
            # Checked out by the app at the planned end, as nobody tapped (tokens.auto_checkout).
            "auto_checked_out": r["auto_checked_out"],
            "attested": bool(r["attested"]),  # verified by a peer scan vs self-reported
            # The waiver they agreed to: checking in is the agreement (I6), so its
            # moment is checked_in_at.
            "waiver_version": r["waiver_version"],
        }
        for r in rows
    ]
    checked_in_count = db.query_one(
        "SELECT COUNT(*) AS c FROM participations "
        "WHERE event_id = %s AND checked_out_at IS NULL",
        (event_id,),
    )["c"]
    return {
        "participations": participations,
        "checked_in_count": int(checked_in_count),
    }


def _lead(event_id: int, user: dict = Depends(current_user)) -> dict:
    return _require_leader(event_id, user["id"])


def _still_leads(token: str | None, project_id: int) -> bool:
    """Whether this session is still unexpired and its person still leads the project."""
    me = session_user(token)
    return me is not None and is_leader(project_id, me["id"])


@router.get("/events/{event_id}/roster/stream", response_class=EventSourceResponse)
async def roster_stream(
    event_id: int, event: dict = Depends(_lead),
    authorization: str | None = Header(default=None),
):
    """Leader. Server-sent events: ``roster`` once on connect, then once each time
    the event's participations or RSVPs change (app/live.py). The lead screen then fetches
    the roster; between changes only a keepalive comment goes by. Each time it asks again
    whether this session leads the event, and ends once it does not (signed out, or taken
    off the project), as the page's stream ends once its session is gone; a database that
    cannot answer ends it with a line in the log."""
    token = bearer(authorization)
    async for _ in live.changes("roster", event_id):
        try:
            if not await asyncio.to_thread(_still_leads, token, event["project_id"]):
                return
        except psycopg.Error as e:
            log.warning("a roster stream could not ask who leads, so it ends: %s",
                        str(e).splitlines()[0])
            return
        yield ServerSentEvent(event="roster", data=event_id)
