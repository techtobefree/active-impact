"""Service projects: the durable umbrella + its events (occurrences).

A PROJECT is the persistent thing (title, description, organizers, versioned
waivers, images, follows). Each time it actually runs it is an EVENT with its own
date, place, check-in code, and open/completed status (see app/events.py). Project
creation seeds the owner as a leader, waiver version 1, and the FIRST event.

Leaders manage the project (edit, co-leaders, add events) and every event under
it. The per-occurrence surface (rsvp, check-in, roster, close, QR, code) lives in
app/events.py. See docs/design/API.md § Projects and DOMAIN.md.
"""
from __future__ import annotations

import secrets
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Query, Response
from pydantic import AfterValidator, BaseModel, Field, ValidationInfo, field_validator

from app import activity, db, locations, push, serializers
from app.auth import current_user
from app.deps import Page, When, api_error, pagination

router = APIRouter()

# Placeholder waiver — deliberately NOT legal advice. Project owners are expected
# to replace it with something appropriate before running real events. The volunteer
# agrees to these words, so that note is the organizer's, said where they edit it
# (public/views/projects.js WAIVER_HINT), never part of the text.
DEFAULT_WAIVER = (
    "By checking in to this project you acknowledge that you are volunteering at "
    "your own risk, release the organizers and Active Impact from liability for "
    "any injury or loss, and agree to follow the safety instructions of the "
    "project leaders."
)

# An event still live FOR THE CALLER (alias ``e``; one %s, their user id): not
# over, or over while they are still checked in, so their feed keeps the card
# that offers their Check out.
_LIVE_FOR_ME = (
    f"(NOT {serializers.IS_OVER} OR EXISTS (SELECT 1 FROM participations op "
    "WHERE op.event_id = e.id AND op.user_id = %s AND op.checked_out_at IS NULL))"
)


# ---- request bodies ---------------------------------------------------------

# The longest an event is planned for: a long day's shift. The mint cap credits up to
# twice the planned time (tokens.MINT_CAP), so one check-in is never credited more than
# the 24 hours of a day; longer service is more than one event.
MAX_EVENT_MINUTES = 12 * 60


def planned_minutes(v: int) -> int:
    if v <= 0:
        raise ValueError("expected minutes must be greater than 0")
    if v > MAX_EVENT_MINUTES:
        raise ValueError(f"an event is planned for at most {MAX_EVENT_MINUTES // 60} hours "
                         f"({MAX_EVENT_MINUTES} minutes); longer service is more than one event")
    return v


# The type of every body's expected_minutes.
PlannedMinutes = Annotated[int, AfterValidator(planned_minutes)]

# How many volunteers an event needs, when its organizer says: no cap, nobody is turned away.
Needed = Annotated[int, Field(ge=1, le=9999)]

# Who can come (serializers.who_can_come): an age a person is, in years.
Age = Annotated[int, Field(ge=1, le=99)]


class Ages(BaseModel):
    """Who can come: the youngest age who can come and the age under which a volunteer comes
    with an adult, each optional (null clears one on an edit)."""
    min_age: Age | None = None
    adult_under: Age | None = None

    @field_validator("adult_under")
    @classmethod
    def _v_adult(cls, v: int | None, info: ValidationInfo) -> int | None:
        """An adult needed under an age no one under may come at says nothing: refused."""
        low = info.data.get("min_age")
        if v is not None and low is not None and v <= low:
            raise ValueError(f"must be above the youngest age ({low}), or left blank")
        return v


class ProjectCreate(Ages):
    """Create a project AND its first event in one call."""
    title: str
    description: str | None = None
    waiver_text: str | None = None
    # first event
    location_text: str
    starts_at: When
    expected_minutes: PlannedMinutes
    volunteers_needed: Needed | None = None
    lat: locations.Latitude | None = None  # optional: where the event actually is (FEED.md F5)
    lon: locations.Longitude | None = None

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str) -> str:
        v = v.strip()
        if not (1 <= len(v) <= 120):
            raise ValueError("title must be 1-120 characters")
        return v

    @field_validator("location_text")
    @classmethod
    def _v_location(cls, v: str) -> str:
        v = v.strip()
        if not (1 <= len(v) <= 200):
            raise ValueError("location must be 1-200 characters")
        return v

    @field_validator("description", "waiver_text")
    @classmethod
    def _v_long_text(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 10000:
            raise ValueError("text too long")
        return v


class ProjectUpdate(Ages):
    """Edit the durable project: title, description, ages, waiver.

    Event-specific fields (schedule, location, code, status) are edited per event,
    not here.
    """
    title: str | None = None
    description: str | None = None
    waiver_text: str | None = None

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not (1 <= len(v) <= 120):
            raise ValueError("title must be 1-120 characters")
        return v

    @field_validator("description", "waiver_text")
    @classmethod
    def _v_long_text(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 10000:
            raise ValueError("text too long")
        return v


class EventCreate(BaseModel):
    """Add another occurrence of an existing project."""
    location_text: str
    starts_at: When
    expected_minutes: PlannedMinutes
    volunteers_needed: Needed | None = None
    lat: locations.Latitude | None = None  # optional: where it actually is (FEED.md F5)
    lon: locations.Longitude | None = None

    @field_validator("location_text")
    @classmethod
    def _v_location(cls, v: str) -> str:
        v = v.strip()
        if not (1 <= len(v) <= 200):
            raise ValueError("location must be 1-200 characters")
        return v


class AddLeaderIn(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def _norm(cls, v: str) -> str:
        return v.strip().lower()


# ---- helpers ----------------------------------------------------------------

def new_code() -> str:
    return secrets.token_urlsafe(6)


def _get_project(project_id: int) -> dict | None:
    return db.query_one("SELECT * FROM projects WHERE id = %s", (project_id,))


def is_leader(project_id: int, user_id: int) -> bool:
    return db.query_one(
        "SELECT 1 FROM project_leaders WHERE project_id = %s AND user_id = %s",
        (project_id, user_id),
    ) is not None


def leaders(project_id: int) -> list[dict]:
    return leaders_maps([project_id])[project_id]


def leaders_maps(project_ids: list[int]) -> dict[int, list[dict]]:
    """Each project's organizers ({id, display_name}, user_brief's shape), in the order
    they were added: one query for any number of projects."""
    by_project: dict[int, list[dict]] = {pid: [] for pid in project_ids}
    for r in db.query(
        "SELECT pl.project_id, u.id, u.display_name FROM project_leaders pl "
        "JOIN users u ON u.id = pl.user_id WHERE pl.project_id = ANY(%s) "
        "ORDER BY pl.added_at, pl.user_id",
        (list(by_project),),
    ):
        by_project[r.pop("project_id")].append(r)
    return by_project


def current_waiver(project_id: int) -> dict | None:
    return db.query_one(
        "SELECT id, version, text FROM waivers WHERE project_id = %s "
        "ORDER BY version DESC LIMIT 1",
        (project_id,),
    )


class Agreement(BaseModel):
    """The body of every check-in: the id of the waiver the person was shown on the
    check-in screen and tapped I agree to."""
    waiver_id: int | None = None


def agreed_waiver_id(event: dict, agreement: Agreement | None) -> int:
    """The gate of every check-in: the event's button, its code, a person's code.

    A check-in is the person's own signature, made at the event:
    scanning the code and tapping I agree signs the waiver. So it is refused
    once the event is over, before check-in opens (serializers.checkin_opens_at),
    without the waiver they agreed to, and when that waiver is no longer the
    project's. Returns its id, which the participation pins (I6). ``event`` is an
    events row selected with ``is_over``.
    """
    if serializers.event_is_over(event):
        raise api_error(409, "event_over")
    early = db.query_one(
        "SELECT now() < %s AS early", (serializers.checkin_opens_at(event),)
    )["early"]
    if early:
        raise api_error(409, "checkin_not_open")
    waiver_id = agreement.waiver_id if agreement else None
    if waiver_id is None:
        raise api_error(422, "waiver_not_agreed")
    if waiver_id != current_waiver(event["project_id"])["id"]:
        raise api_error(409, "waiver_changed")
    return waiver_id


def _is_following(project_id: int, user_id: int) -> bool:
    return db.query_one(
        "SELECT 1 FROM follows WHERE project_id = %s AND user_id = %s",
        (project_id, user_id),
    ) is not None


def insert_event(c, project_id: int, location_text: str, starts_at, expected_minutes: int,
                 lat: float | None = None, lon: float | None = None,
                 volunteers_needed: int | None = None) -> dict:
    """Insert one event (occurrence) with a fresh check-in code, status 'open'.

    The address is remembered as a ``location`` (LOCATIONS.md) and, when that
    venue already knows where it is, this event inherits its coordinates -- so
    photos logged there attach themselves with nobody touching a map.
    """
    location_id, lat, lon = locations.apply_to_event(c, location_text, lat, lon)
    return c.execute(
        "INSERT INTO events(project_id, location_text, location_id, starts_at, "
        "expected_minutes, lat, lon, checkin_code, volunteers_needed, status) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'open') RETURNING *",
        (project_id, location_text, location_id, starts_at, expected_minutes,
         lat, lon, new_code(), volunteers_needed),
    ).fetchone()


def _events_for_project(project_id: int) -> list[dict]:
    """All events of a project, each with an is_over flag, chronological."""
    return db.query(
        f"SELECT *, {serializers.IS_OVER} AS is_over FROM events e "
        "WHERE e.project_id = %s ORDER BY e.starts_at, e.id",
        (project_id,),
    )


def _detail(project_row: dict, user_id: int) -> dict:
    """Full project detail: durable fields + its events (upcoming ASC, then past DESC)."""
    pid = project_row["id"]
    am_leader = is_leader(pid, user_id)

    image_ids = [
        r["id"]
        for r in db.query(
            "SELECT id FROM images WHERE entity = 'project' AND entity_id = %s "
            "ORDER BY id",
            (pid,),
        )
    ]

    events = _events_for_project(pid)
    state = serializers.event_state_maps([e["id"] for e in events], user_id)
    upcoming = sorted(
        (e for e in events if not e["is_over"]), key=lambda e: (e["starts_at"], e["id"])
    )
    past = sorted(
        (e for e in events if e["is_over"]),
        key=lambda e: (e["starts_at"], e["id"]),
        reverse=True,
    )
    event_details = [
        serializers.event_detail(e, state[e["id"]], am_leader)
        for e in (*upcoming, *past)
    ]
    cover = serializers.cover_image_id("project", pid)

    return {
        "id": pid,
        "title": project_row["title"],
        "description": project_row["description"],
        **serializers.ages(project_row),
        "owner": serializers.user_brief(project_row["owner_id"]),
        "leaders": leaders(pid),
        "image_ids": image_ids,
        "cover_image_id": cover,
        "primary_image_id": cover,
        "waiver": current_waiver(pid),
        "am_leader": am_leader,
        "is_following": _is_following(pid, user_id),
        "follower_count": serializers.follower_count(pid),
        "events": event_details,
    }


# ---- list -------------------------------------------------------------------

@router.get("/projects")
def list_projects(
    scope: str = Query("upcoming"),
    q: str | None = Query(default=None),
    page: Page = Depends(pagination),
    user: dict = Depends(current_user),
):
    """project_card[] for a scope, each embedding ONE relevant event.

    - upcoming (default): projects with >=1 event live for me (_LIVE_FOR_ME: not
      over, or over while I am still checked in); card shows the SOONEST of them;
      ordered by that event ASC.
    - past: projects with NO event live for me; card shows the most-recent event
      (or null); ordered by that event DESC.
    - mine: projects I lead OR have an rsvp/participation in. Card prefers the
      soonest event live for me, else the most recent; ordered by that event: the live
      ones first, soonest first, then the ended ones, newest first.
    """
    uid = user["id"]
    params: list = []

    if scope == "mine":
        base = f"""
            SELECT p.id AS project_id, ce.event_id AS event_id
            FROM projects p
            LEFT JOIN LATERAL (
                SELECT e.id AS event_id, e.starts_at, {_LIVE_FOR_ME} AS live
                FROM events e WHERE e.project_id = p.id
                ORDER BY {_LIVE_FOR_ME} DESC,
                         CASE WHEN {_LIVE_FOR_ME} THEN e.starts_at END ASC NULLS LAST,
                         e.starts_at DESC, e.id DESC
                LIMIT 1
            ) ce ON true
            WHERE (
                p.id IN (SELECT project_id FROM project_leaders WHERE user_id = %s)
                OR p.id IN (SELECT e2.project_id FROM events e2
                            JOIN participations pa ON pa.event_id = e2.id
                            WHERE pa.user_id = %s)
                OR p.id IN (SELECT e2.project_id FROM events e2
                            JOIN rsvps r ON r.event_id = e2.id WHERE r.user_id = %s)
            )
        """
        params += [uid, uid, uid, uid, uid, uid]
        order = ("ORDER BY ce.live DESC NULLS LAST, CASE WHEN ce.live THEN ce.starts_at END, "
                 "ce.starts_at DESC NULLS LAST, p.id DESC")
    elif scope == "past":
        base = f"""
            SELECT p.id AS project_id, pe.event_id AS event_id
            FROM projects p
            LEFT JOIN LATERAL (
                SELECT e.id AS event_id, e.starts_at FROM events e
                WHERE e.project_id = p.id ORDER BY e.starts_at DESC, e.id DESC LIMIT 1
            ) pe ON true
            WHERE NOT EXISTS (
                SELECT 1 FROM events e WHERE e.project_id = p.id AND {_LIVE_FOR_ME}
            )
        """
        params += [uid]
        order = "ORDER BY pe.starts_at DESC NULLS LAST, p.id DESC"
    else:  # upcoming
        base = f"""
            SELECT p.id AS project_id, se.event_id AS event_id
            FROM projects p
            JOIN LATERAL (
                SELECT e.id AS event_id, e.starts_at FROM events e
                WHERE e.project_id = p.id AND {_LIVE_FOR_ME}
                ORDER BY e.starts_at ASC, e.id ASC LIMIT 1
            ) se ON true
            WHERE true
        """
        params += [uid]
        order = "ORDER BY se.starts_at ASC, p.id ASC"

    if q:
        base += (
            " AND (p.title ILIKE %s OR p.description ILIKE %s OR EXISTS ("
            "SELECT 1 FROM events eq WHERE eq.project_id = p.id "
            "AND eq.location_text ILIKE %s))"
        )
        like = f"%{q}%"
        params += [like, like, like]

    sql = base + " " + order + " LIMIT %s OFFSET %s"
    params += [page.limit, page.offset]
    rows = db.query(sql, params)
    if not rows:
        return []

    proj_ids = [r["project_id"] for r in rows]
    event_ids = [r["event_id"] for r in rows if r["event_id"] is not None]

    proj_map = {
        p["id"]: p
        for p in db.query("SELECT * FROM projects WHERE id = ANY(%s)", (proj_ids,))
    }
    event_map = {
        e["id"]: e
        for e in db.query(
            f"SELECT *, {serializers.IS_OVER} AS is_over FROM events e WHERE e.id = ANY(%s)",
            (event_ids,),
        )
    } if event_ids else {}
    state = serializers.event_state_maps(event_ids, uid)
    proj_state = serializers.project_state_maps(proj_ids)

    cards = []
    for r in rows:
        eid = r["event_id"]
        ev = event_map.get(eid) if eid is not None else None
        ev_card = serializers.event_card(ev, state[eid]) if ev is not None else None
        pid = r["project_id"]
        cards.append(serializers.project_card(proj_map[pid], ev_card, proj_state[pid]))
    return cards


# ---- create -----------------------------------------------------------------

@router.post("/projects", status_code=201)
def create_project(body: ProjectCreate, user: dict = Depends(current_user)):
    """Create a project + owner-leader + waiver v1 + the FIRST event, in one tx."""
    waiver_text = (
        body.waiver_text
        if (body.waiver_text and body.waiver_text.strip())
        else DEFAULT_WAIVER
    )
    with db.tx() as c:
        proj = c.execute(
            "INSERT INTO projects(owner_id, title, description, min_age, adult_under) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (user["id"], body.title, body.description or "", body.min_age, body.adult_under),
        ).fetchone()
        pid = proj["id"]
        c.execute(
            "INSERT INTO project_leaders(project_id, user_id) VALUES (%s, %s)",
            (pid, user["id"]),
        )
        c.execute(
            "INSERT INTO waivers(project_id, version, text) VALUES (%s, 1, %s)",
            (pid, waiver_text),
        )
        ev = insert_event(c, pid, body.location_text, body.starts_at, body.expected_minutes,
                          body.lat, body.lon, body.volunteers_needed)
        # Starting a project is the most visible thing an organizer does — and it
        # announces the first event too, so scheduling that one is not news again.
        activity.record(c, "created_project", user["id"], event_id=ev["id"], project_id=pid)
    return _detail(_get_project(pid), user["id"])


# ---- who can come, as it will read ------------------------------------------

@router.get("/projects/who-can-come")
def who_can_come_line(ages: Annotated[Ages, Query()]):
    """The line ages will read as, refused as a create refuses them: New and Edit project say it
    under the ages as they are typed."""
    return {"who_can_come": serializers.who_can_come(ages.min_age, ages.adult_under)}


# ---- detail -----------------------------------------------------------------

@router.get("/projects/{project_id}")
def get_project(project_id: int, user: dict = Depends(current_user)):
    row = _get_project(project_id)
    if not row:
        raise api_error(404, "not_found")
    return _detail(row, user["id"])


# ---- edit -------------------------------------------------------------------

@router.patch("/projects/{project_id}")
def update_project(
    project_id: int, body: ProjectUpdate, user: dict = Depends(current_user)
):
    row = _get_project(project_id)
    if not row:
        raise api_error(404, "not_found")
    if not is_leader(project_id, user["id"]):
        raise api_error(403, "not_a_leader")

    data = body.model_dump(exclude_unset=True)
    set_fields = {
        k: v for k, v in data.items()
        if k != "waiver_text" and (v is not None or k in ("min_age", "adult_under"))
    }
    new_waiver = data.get("waiver_text")
    # The ages as they will stand, a field not sent kept: an adult under the youngest says nothing.
    low, adult = (set_fields.get(k, row[k]) for k in ("min_age", "adult_under"))
    if low is not None and adult is not None and adult <= low:
        raise api_error(422, "adult_under_not_above_min_age")

    with db.tx() as c:
        if set_fields:
            sets = ", ".join(f"{k} = %s" for k in set_fields)
            params = list(set_fields.values()) + [project_id]
            c.execute(
                f"UPDATE projects SET {sets}, updated_at = now() WHERE id = %s",
                params,
            )
        if new_waiver is not None and new_waiver.strip():
            cur = c.execute(
                "SELECT version, text FROM waivers WHERE project_id = %s "
                "ORDER BY version DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            # I5: never mutate an existing waiver row -- a changed text inserts n+1.
            if cur is None or new_waiver != cur["text"]:
                next_version = (cur["version"] + 1) if cur else 1
                c.execute(
                    "INSERT INTO waivers(project_id, version, text) "
                    "VALUES (%s, %s, %s)",
                    (project_id, next_version, new_waiver),
                )

    return _detail(_get_project(project_id), user["id"])


# ---- add an event -----------------------------------------------------------

@router.post("/projects/{project_id}/events", status_code=201)
def add_event(
    project_id: int, body: EventCreate, user: dict = Depends(current_user)
):
    """Leader: schedule another occurrence of this project. Returns event_detail."""
    row = _get_project(project_id)
    if not row:
        raise api_error(404, "not_found")
    if not is_leader(project_id, user["id"]):
        raise api_error(403, "not_a_leader")
    with db.tx() as c:
        ev = insert_event(
            c, project_id, body.location_text, body.starts_at, body.expected_minutes,
            body.lat, body.lon, body.volunteers_needed,
        )
        activity.record(c, "scheduled_event", user["id"], event_id=ev["id"], project_id=project_id)
    state = serializers.event_state(ev["id"], user["id"])
    return serializers.event_detail(ev, state, am_leader=True)


# ---- leaders ----------------------------------------------------------------

@router.post("/projects/{project_id}/leaders", status_code=201)
def add_leader(
    project_id: int, body: AddLeaderIn, user: dict = Depends(current_user)
):
    row = _get_project(project_id)
    if not row:
        raise api_error(404, "not_found")
    if not is_leader(project_id, user["id"]):
        raise api_error(403, "not_a_leader")
    target = db.query_one(
        "SELECT id FROM users WHERE lower(email) = %s", (body.email,)
    )
    if not target:
        raise api_error(404, "user_not_found")
    try:
        with db.tx() as c:
            c.execute(
                "INSERT INTO project_leaders(project_id, user_id, added_by) VALUES (%s, %s, %s)",
                (project_id, target["id"], user["id"]),
            )
    except psycopg.errors.UniqueViolation:
        raise api_error(409, "already_leader")
    # After the commit: their phone hears it if their bell does (the same rule).
    if db.query_one(f"SELECT 1 {_ADDED} AND pl.project_id = %s AND pl.user_id = %s",
                    (project_id, target["id"])):
        push.send_to(target["id"], {"title": user["display_name"], "url": f"#/projects/{project_id}",
                                    "body": f"made you an organizer of {row['title']}"})
    return leaders(project_id)


@router.delete("/projects/{project_id}/leaders/{user_id}", status_code=204)
def remove_leader(
    project_id: int, user_id: int, user: dict = Depends(current_user)
):
    row = _get_project(project_id)
    if not row:
        raise api_error(404, "not_found")
    if not is_leader(project_id, user["id"]):
        raise api_error(403, "not_a_leader")
    target = db.query_one("SELECT id FROM users WHERE id = %s", (user_id,))
    if not target:
        raise api_error(404, "user_not_found")
    if target["id"] == row["owner_id"]:
        raise api_error(409, "cannot_remove_owner")
    with db.tx() as c:
        cur = c.execute(
            "DELETE FROM project_leaders WHERE project_id = %s AND user_id = %s",
            (project_id, target["id"]),
        )
        removed = cur.rowcount
    if not removed:
        raise api_error(404, "not_found")
    return Response(status_code=204)


# ---- as a notification source (SOCIAL.md S24) -------------------------------

# Whom someone else made an organizer, unless they blocked that person (S15: a block means
# "stop reaching me"). ``pl`` their row, ``u`` who added them.
_ADDED = (
    "FROM project_leaders pl JOIN users u ON u.id = pl.added_by "
    "WHERE pl.added_by <> pl.user_id AND NOT EXISTS (SELECT 1 FROM blocks b "
    "  WHERE b.blocker_id = pl.user_id AND b.blocked_id = pl.added_by)"
)


def news_for(user_id: int, limit: int, offset: int) -> list[dict]:
    """The projects someone made me an organizer of, newest first, as notification cards
    (catalog.news_for's shape). Derived from the organizer's row, so one removed is gone."""
    rows = db.query(
        "SELECT added.*, p.title FROM (SELECT pl.project_id, pl.added_at, u.id AS actor_id, "
        f"  u.display_name, u.email {_ADDED} AND pl.user_id = %s) added "
        "JOIN projects p ON p.id = added.project_id "
        "ORDER BY added.added_at DESC, p.id DESC LIMIT %s OFFSET %s", (user_id, limit, offset))
    return [{"id": f"organizer-{r['project_id']}", "kind": "organizer",
             "actor": {"id": r["actor_id"], "display_name": r["display_name"],
                       "is_guest": r["email"] is None},
             "created_at": r["added_at"], "event": None, "record": None,
             "project": {"id": r["project_id"], "title": r["title"]}, "item": None}
            for r in rows]


def unread_count(user: dict) -> int:
    """Those since I last opened the bell: the one watermark."""
    row = db.query_one(
        f"SELECT COUNT(*) AS c {_ADDED} AND pl.user_id = %s "
        "AND (%s::timestamptz IS NULL OR pl.added_at > %s::timestamptz)",
        (user["id"], user["notifications_seen_at"], user["notifications_seen_at"]))
    return int(row["c"])


# ---- follow (project-scoped) ------------------------------------------------

@router.post("/projects/{project_id}/follow")
def follow_project(project_id: int, user: dict = Depends(current_user)):
    """Follow a project. Idempotent (ON CONFLICT DO NOTHING). Returns fresh count."""
    row = _get_project(project_id)
    if not row:
        raise api_error(404, "not_found")
    with db.tx() as c:
        c.execute(
            "INSERT INTO follows(project_id, user_id) VALUES (%s, %s) "
            "ON CONFLICT (user_id, project_id) DO NOTHING",
            (project_id, user["id"]),
        )
    return {
        "is_following": True,
        "follower_count": serializers.follower_count(project_id),
    }


@router.delete("/projects/{project_id}/follow")
def unfollow_project(project_id: int, user: dict = Depends(current_user)):
    """Unfollow a project. Idempotent. Returns 200 with the fresh follower count."""
    row = _get_project(project_id)
    if not row:
        raise api_error(404, "not_found")
    with db.tx() as c:
        c.execute(
            "DELETE FROM follows WHERE project_id = %s AND user_id = %s",
            (project_id, user["id"]),
        )
    return {
        "is_following": False,
        "follower_count": serializers.follower_count(project_id),
    }
