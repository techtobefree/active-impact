"""Canonical read shapes, shared so every module emits identical JSON.

See docs/design/DOMAIN.md § Standard read shapes. These run supplementary
queries via the read pool; callers pass an already-fetched primary row.

A project CARD now embeds one relevant EVENT (occurrence). Per-event turnout
(checked_in_count, came_count, minutes_volunteered) and per-user action state
(my_rsvp, my_open_participation, my_minutes_here) are batched by event id via
``event_state_maps`` so the feed has no N+1.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app import db
from app.handles import made_up


def user_brief(uid: int | None) -> dict | None:
    """Public identity: id + display name only. Emails are private -- never here."""
    if uid is None:
        return None
    return db.query_one(
        "SELECT id, display_name FROM users WHERE id=%s", (uid,)
    )


def user_follower_count(user_id: int) -> int:
    """How many people follow this person (SOCIAL.md). Lives here, not in
    app/social.py, so me_shape can carry it: serializers is the leaf module every
    other one imports."""
    return int(db.query_one(
        "SELECT COUNT(*) AS c FROM user_follows WHERE followee_id = %s", (user_id,)
    )["c"])


def user_following_count(user_id: int) -> int:
    return int(db.query_one(
        "SELECT COUNT(*) AS c FROM user_follows WHERE follower_id = %s", (user_id,)
    )["c"])


def me_shape(row: dict) -> dict:
    """Private self view -- the ONLY shape that carries the email (and balance).

    ``is_guest`` (email IS NULL -- SERVICE_LOG.md §4) lets the UI show the "create
    an account to save your history" nudge. A guest's email serializes as JSON
    null; it is never emitted as the string "None".
    """
    shape = {k: row[k] for k in ("id", "email", "display_name", "bio", "balance", "created_at")}
    shape["is_guest"] = row["email"] is None
    # Whether this name is one they chose: a guest under the name made up for it
    # is asked for its own before it acts where others see (public/name.js).
    shape["name_chosen"] = bool(row["name_chosen"])
    # Hours served elsewhere are never logged under a made-up name, chosen or not.
    shape["name_made_up"] = made_up(row["display_name"])
    # Whether the bell counts anything (SOCIAL.md S7). Private view only -- how I
    # want to be nudged is nobody else's business.
    shape["notify_activity"] = bool(row["notify_activity"])
    # My own follow counts: the profile card labels its tabs with them and uses
    # them to decide whether a "See more" belongs under the first 100.
    shape["follower_count"] = user_follower_count(row["id"])
    shape["following_count"] = user_following_count(row["id"])
    # My personal QR handle. PRIVATE view only -- a code is handed out by its
    # owner (they show it), never scraped off a public profile (CHECKIN_PROOF.md §3).
    shape["qr_token"] = row["qr_token"]
    return shape


def user_public(row: dict) -> dict:
    """Public profile + volunteer stats. Email and balance are intentionally omitted."""
    uid = row["id"]
    # Their time served, and of it what a leader's scan verified (BACKED), as My service's
    # printout says each line: whoever checks the paper against this page counts the second.
    minutes = db.query_one(
        f"SELECT COALESCE(SUM(minutes),0) AS m, COALESCE(SUM(minutes) FILTER (WHERE {BACKED}),0) AS v "
        "FROM participations p WHERE user_id=%s AND checked_out_at IS NOT NULL",
        (uid,),
    )
    earned = db.query_one(
        "SELECT COALESCE(SUM(amount),0) AS a FROM token_entries "
        "WHERE to_user_id=%s AND kind='earn'",
        (uid,),
    )["a"]
    # projects_joined counts distinct PROJECTS across the events I participated in.
    joined = db.query_one(
        "SELECT COUNT(DISTINCT e.project_id) AS c FROM participations p "
        "JOIN events e ON e.id = p.event_id "
        "WHERE p.user_id=%s AND p.checked_out_at IS NOT NULL",
        (uid,),
    )["c"]
    # What a giver gave (T5: a business is paid in the public tally): each claim on their
    # offers, free ones too, which retire no token.
    given = db.query_one(
        "SELECT COUNT(*) AS c FROM catalog_claims cc JOIN catalog_items ci ON ci.id = cc.item_id "
        "WHERE ci.poster_id = %s AND cc.status = 'redeemed'",
        (uid,),
    )["c"]
    return {
        "id": uid,
        "display_name": row["display_name"],
        "bio": row["bio"],
        "created_at": row["created_at"],
        "minutes_volunteered": int(minutes["m"]),
        "minutes_verified": int(minutes["v"]),
        "tokens_earned": int(earned),
        "projects_joined": int(joined),
        "given": int(given),
    }


def cover_image_maps(entity: str, entity_ids: list[int]) -> dict[int, int]:
    """Each entity's cover, its primary image, else the first by id: {entity_id: image id}
    for those with one, in one query however many."""
    if not entity_ids:
        return {}
    return {
        r["entity_id"]: r["id"]
        for r in db.query(
            "SELECT DISTINCT ON (entity_id) entity_id, id FROM images "
            "WHERE entity = %s AND entity_id = ANY(%s) "
            "ORDER BY entity_id, is_primary DESC, id ASC",
            (entity, entity_ids),
        )
    }


def cover_image_id(entity: str, entity_id: int) -> int | None:
    return cover_image_maps(entity, [entity_id]).get(entity_id)


def follower_count_maps(project_ids: list[int]) -> dict[int, int]:
    """Each project's follower count, in one query however many."""
    counts = {
        r["project_id"]: int(r["c"])
        for r in db.query(
            "SELECT project_id, COUNT(*) AS c FROM follows WHERE project_id = ANY(%s) "
            "GROUP BY project_id",
            (project_ids,),
        )
    }
    return {pid: counts.get(pid, 0) for pid in project_ids}


def follower_count(project_id: int) -> int:
    return follower_count_maps([project_id])[project_id]


def project_state_maps(project_ids: list[int]) -> dict[int, dict]:
    """Batch what project_card overlays onto a project row (no N+1, as event_state_maps):
    {project_id: {cover_image_id, follower_count}}."""
    covers = cover_image_maps("project", project_ids)
    followers = follower_count_maps(project_ids)
    return {
        pid: {"cover_image_id": covers.get(pid), "follower_count": followers[pid]}
        for pid in project_ids
    }


# ---- events (occurrences) ---------------------------------------------------

# An event's planned end, and whether it is over: completed, or now() past that end. SQL
# over the alias ``e``, every query's that asks (``{IS_OVER} AS is_over``).
PLANNED_END = "e.starts_at + make_interval(mins => e.expected_minutes)"


def leads_sql(event: str, user: str) -> str:
    """SQL: whether this user leads this event (two column expressions): an organizer of its
    project (project_leaders) or an RSVP made its leader (rsvps.is_leader)."""
    return (
        "(EXISTS (SELECT 1 FROM events le JOIN project_leaders pl ON pl.project_id = le.project_id "
        f"        WHERE le.id = {event} AND pl.user_id = {user}) "
        f" OR EXISTS (SELECT 1 FROM rsvps lr WHERE lr.event_id = {event} "
        f"            AND lr.user_id = {user} AND lr.is_leader))"
    )


# A sighting (alias a) BACKS a participation (alias p) when it is at its event, a leader of the
# event its scanner and the person its subject or that scanner: a leader who scanned someone
# there was there. A participation with one is BACKED; only a backed participation earns tokens
# (tokens.py). Its VERIFIER is the scan that backs it, the first of a leader's scans of the
# person, else the person's own first scan of someone there as a leader: its scanner (``id``)
# and its time (``at``), a LATERAL subquery (My service names them).
_BACKS = (
    "a.event_id = p.event_id AND (a.subject_user_id = p.user_id OR a.scanner_user_id = p.user_id) "
    f"AND {leads_sql('a.event_id', 'a.scanner_user_id')}"
)
BACKED = f"EXISTS (SELECT 1 FROM attestations a WHERE {_BACKS})"
VERIFIER = (f"(SELECT a.scanner_user_id AS id, a.created_at AS at FROM attestations a WHERE {_BACKS} "
            "ORDER BY a.subject_user_id = p.user_id DESC, a.created_at, a.id LIMIT 1)")
# A participation's person LEADS its event, so her own scan of anyone there backs it (BACKED):
# each of my participations the app gets says it (``leads``), and the app tells a leader to
# scan a volunteer's code for her tokens where it tells a volunteer to show hers.
LEADS = leads_sql("p.event_id", "p.user_id")


def backing(c, participation_id: int) -> dict:
    """Whether this check-in is BACKED now and its person LEADS its event, in the caller's tx
    (what a check-in's, a scan's and a check-out's answer say): {backed, leads}."""
    return c.execute(f"SELECT {BACKED} AS backed, {LEADS} AS leads FROM participations p "
                     "WHERE p.id = %s", (participation_id,)).fetchone()


IS_OVER = f"(e.status = 'completed' OR now() > {PLANNED_END})"


def event_is_over(event: dict) -> bool:
    """Per-EVENT: IS_OVER. Uses the ``is_over`` column when the row was selected with
    it; otherwise asks it of the row's own values with one query.
    """
    if "is_over" in event and event["is_over"] is not None:
        return bool(event["is_over"])
    r = db.query_one(
        f"SELECT {IS_OVER} AS over FROM (SELECT %s AS status, %s::timestamptz AS starts_at, "
        "%s::int AS expected_minutes) e",
        (event["status"], event["starts_at"], event["expected_minutes"]),
    )
    return bool(r["over"])


# A check-in is made at the event: it opens this long before the start, in time for
# whoever comes early to set up, and closes when the event is over (event_is_over).
CHECKIN_OPENS_BEFORE = timedelta(hours=1)


def checkin_opens_at(event: dict) -> datetime:
    """When check-in opens for this event (projects.agreed_waiver_id enforces it)."""
    return event["starts_at"] - CHECKIN_OPENS_BEFORE


def event_state_maps(event_ids: list[int], user_id: int) -> dict[int, dict]:
    """Batch per-event/per-user action state for a set of event ids (no N+1).

    Returns {event_id: {cover_image_id, checked_in_count, came_count, minutes_volunteered, going_count,
    record_count, records, my_rsvp, my_open_participation, my_checkouts,
    my_minutes_here, am_leader}} -- exactly the fields event_card overlays onto an event row.

    Turnout: ``checked_in_count`` is who is here now; ``came_count`` everyone who
    checked in, each person once; ``minutes_volunteered`` their finished time
    together (what someone still here has done is not finished yet). ``going_count``
    is who RSVPed, Who's coming's count, said before check-in opens; ``am_leader``
    whether I lead the event's project, so its leader's screens link to that list.
    """
    if not event_ids:
        return {}
    record_map = event_record_maps(event_ids, user_id)
    covers = cover_image_maps("event", event_ids)
    turnout = {
        r["event_id"]: {
            "checked_in_count": int(r["here"]),
            "came_count": int(r["came"]),
            "minutes_volunteered": int(r["m"]),
        }
        for r in db.query(
            "SELECT event_id, COUNT(*) FILTER (WHERE checked_out_at IS NULL) AS here, "
            "COUNT(DISTINCT user_id) AS came, COALESCE(SUM(minutes), 0) AS m "
            "FROM participations WHERE event_id = ANY(%s) GROUP BY event_id",
            (event_ids,),
        )
    }
    nobody = {"checked_in_count": 0, "came_count": 0, "minutes_volunteered": 0}
    going = {
        r["event_id"]: int(r["n"])
        for r in db.query(
            "SELECT event_id, COUNT(*) AS n FROM rsvps WHERE event_id = ANY(%s) GROUP BY event_id",
            (event_ids,),
        )
    }
    leading = {
        r["id"]
        for r in db.query(
            "SELECT e.id FROM events e JOIN project_leaders pl ON pl.project_id = e.project_id "
            "WHERE pl.user_id = %s AND e.id = ANY(%s)",
            (user_id, event_ids),
        )
    }
    rsvp_map = {
        r["event_id"]: {"is_leader": r["is_leader"]}
        for r in db.query(
            "SELECT event_id, is_leader FROM rsvps "
            "WHERE user_id=%s AND event_id = ANY(%s)",
            (user_id, event_ids),
        )
    }
    open_map = {
        r["event_id"]: {
            "id": r["id"],
            "checked_in_at": r["checked_in_at"],
            # false = asserted ("I say I was here"), true = a peer scan
            # corroborated it (CHECKIN_PROOF.md §1).
            "attested": bool(r["attested"]),
            # a leader's scan backs it, so its hours earn tokens at check-out (BACKED)
            "backed": r["backed"],
            "leads": r["leads"],
        }
        for r in db.query(
            f"SELECT DISTINCT ON (event_id) event_id, id, checked_in_at, attested, {BACKED} AS backed, "
            f"{LEADS} AS leads "
            "FROM participations p "
            "WHERE user_id=%s AND checked_out_at IS NULL AND event_id = ANY(%s) "
            "ORDER BY event_id",
            (user_id, event_ids),
        )
    }
    # Who could scan an open check-in no leader's scan backs yet (and its person does not lead):
    # the event's leaders (its project's organizers and who the organizer made leader there)
    # who are checked in there now, or all of them when none is, so Check out can say whom to
    # show her code to first. An empty list for one that is backed or leads.
    for o in open_map.values():
        o["leaders"] = []
    asking = [e for e, o in open_map.items() if not o["backed"] and not o["leads"]]
    if asking:
        found: dict[int, list[dict]] = {}
        for r in db.query(
            "SELECT l.event_id, u.id, u.display_name, EXISTS (SELECT 1 FROM participations q "
            "WHERE q.event_id = l.event_id AND q.user_id = u.id AND q.checked_out_at IS NULL) AS here "
            "FROM (SELECT e.id AS event_id, pl.user_id FROM events e "
            "JOIN project_leaders pl ON pl.project_id = e.project_id "
            "UNION SELECT event_id, user_id FROM rsvps WHERE is_leader) l "
            "JOIN users u ON u.id = l.user_id WHERE l.event_id = ANY(%s) ORDER BY u.id",
            (asking,),
        ):
            found.setdefault(r["event_id"], []).append(r)
        for e, people in found.items():
            there = [p for p in people if p["here"]]
            open_map[e]["leaders"] = [{"id": p["id"], "display_name": p["display_name"]}
                                      for p in (there or people)]
    # My check-outs here, oldest first: when, how long, the tokens, whether the app did it
    # at the planned end as I had not (tokens.auto_checkout), and whether a leader's scan
    # backs it (BACKED), so the screen of an event that is over can say what I did there and
    # show my code for a leader to verify what is not yet.
    checkouts_map: dict[int, list[dict]] = {}
    for r in db.query(
        "SELECT event_id, id, checked_out_at, minutes, tokens_awarded, tokens_held, auto_checked_out, "
        f"{LEADS} AS leads, {BACKED} AS backed FROM participations p "
        "WHERE user_id=%s AND checked_out_at IS NOT NULL AND event_id = ANY(%s) "
        "ORDER BY checked_out_at, id",
        (user_id, event_ids),
    ):
        checkouts_map.setdefault(r.pop("event_id"), []).append(r)
    minutes_map = {
        r["event_id"]: r["m"]
        for r in db.query(
            "SELECT event_id, COALESCE(SUM(minutes),0) AS m FROM participations "
            "WHERE user_id=%s AND checked_out_at IS NOT NULL AND event_id = ANY(%s) "
            "GROUP BY event_id",
            (user_id, event_ids),
        )
    }
    return {
        eid: {
            "cover_image_id": covers.get(eid),
            **turnout.get(eid, nobody),
            "going_count": going.get(eid, 0),
            "my_rsvp": rsvp_map.get(eid),
            "my_open_participation": open_map.get(eid),
            "my_checkouts": checkouts_map.get(eid, []),
            "my_minutes_here": int(minutes_map.get(eid, 0)),
            "am_leader": eid in leading,
            **record_map[eid],
        }
        for eid in event_ids
    }


def event_state(event_id: int, user_id: int) -> dict:
    """Single-event convenience wrapper over event_state_maps."""
    return event_state_maps([event_id], user_id)[event_id]


def event_card(event: dict | None, state: dict) -> dict | None:
    """Per-EVENT read shape embedded in project cards / detail.

    ``event`` is an events row (ideally selected with ``... AS is_over``);
    ``state`` supplies checked_in_count + the my_* fields (from ``event_state`` /
    ``event_state_maps``). Returns None for a null event (a project with none).
    """
    if event is None:
        return None
    st = state
    return {
        "id": event["id"],
        "starts_at": event["starts_at"],
        "location_text": event["location_text"],
        "expected_minutes": event["expected_minutes"],
        "status": event["status"],
        "is_over": event_is_over(event),
        "called_off": event["called_off_at"] is not None,
        "checkin_opens_at": checkin_opens_at(event),
        "cover_image_id": st["cover_image_id"],
        # Turnout: who is here now, and who came and their hours together.
        "checked_in_count": int(st["checked_in_count"]),
        "came_count": st["came_count"],
        "minutes_volunteered": st["minutes_volunteered"],
        # Who is going: Who's coming's count, the leader's link to it; and of how many, if said.
        "going_count": st["going_count"],
        "volunteers_needed": event["volunteers_needed"],
        "am_leader": st["am_leader"],
        # What people logged here. The FEED (F3): the two newest photos ride along
        # on the card, so a project scrolls past with its own event's pictures.
        "record_count": int(st["record_count"]),
        "records": st["records"],
        "my_rsvp": st["my_rsvp"],
        "my_open_participation": st["my_open_participation"],
        "my_checkouts": st["my_checkouts"],
        "my_minutes_here": st["my_minutes_here"],
    }


def event_detail(event: dict | None, state: dict, am_leader: bool) -> dict | None:
    """event_card plus the leader-only checkin_code -- the per-event detail shape.

    Used inside project detail and returned by POST /projects/{id}/events and the
    event-scoped endpoints.
    """
    card = event_card(event, state)
    if card is not None:
        eid = event["id"]
        # The only shape that serves coordinates, so a leader can see and correct
        # what a record's GPS will be matched against (FEED.md F6).
        card["lat"] = event["lat"]
        card["lon"] = event["lon"]
        card["image_ids"] = [
            r["id"]
            for r in db.query(
                "SELECT id FROM images WHERE entity='event' AND entity_id=%s "
                "ORDER BY id",
                (eid,),
            )
        ]
        if am_leader:
            card["checkin_code"] = event["checkin_code"]
    return card


def who_can_come(min_age: int | None, adult_under: int | None) -> str | None:
    """Who can come, in the line every listing a parent or teen meets leads with: "Ages 12 and
    up, under 16 with an adult". None when the organizer has said neither."""
    if min_age is None and adult_under is None:
        return None
    line = f"Ages {min_age} and up" if min_age is not None else "All ages"
    return line + (f", under {adult_under} with an adult" if adult_under is not None else "")


def ages(project: dict) -> dict:
    """A project's ages, the numbers and their line, as its detail and its card carry them."""
    return {"min_age": project["min_age"], "adult_under": project["adult_under"],
            "who_can_come": who_can_come(project["min_age"], project["adult_under"])}


def project_card(project: dict, event: dict | None, state: dict) -> dict:
    """Feed card: the durable project + ONE embedded event_card (or null).

    ``event`` is the already-assembled event_card dict for the relevant occurrence
    (soonest not-over for `upcoming`, most-recent for `past`), or None; ``state``
    is the project's from ``project_state_maps``.
    """
    return {
        "id": project["id"],
        "title": project["title"],
        **ages(project),
        "cover_image_id": state["cover_image_id"],
        "follower_count": state["follower_count"],
        "event": event,
    }


def item_card(row: dict) -> dict:
    iid = row["id"]
    return {
        "id": iid,
        "kind": row["kind"],
        "title": row["title"],
        "price_tokens": row["price_tokens"],
        "quantity": row["quantity"],
        "open_until": row["open_until"],
        "status": row["status"],
        "cover_image_id": cover_image_id("catalog_item", iid),
        "poster": user_brief(row["poster_id"]),
        "created_at": row["created_at"],
    }


# ---- service log (records) --------------------------------------------------

def record_cheer_maps(record_ids: list[int], user_id: int) -> dict[int, dict]:
    """Batch cheer_count + i_cheered for a set of record ids (no N+1, like the
    event feed). Returns {record_id: {cheer_count, i_cheered}}."""
    if not record_ids:
        return {}
    counts = {
        r["record_id"]: r["c"]
        for r in db.query(
            "SELECT record_id, COUNT(*) AS c FROM cheers "
            "WHERE record_id = ANY(%s) GROUP BY record_id",
            (record_ids,),
        )
    }
    mine = {
        r["record_id"]
        for r in db.query(
            "SELECT record_id FROM cheers WHERE user_id = %s AND record_id = ANY(%s)",
            (user_id, record_ids),
        )
    }
    return {
        rid: {"cheer_count": int(counts.get(rid, 0)), "i_cheered": rid in mine}
        for rid in record_ids
    }


def record_event_maps(event_ids: list[int]) -> dict[int, dict]:
    """Batch the event summary a record_card carries, and my participations
    (users.my_participations): which event, whose project."""
    ids = [e for e in dict.fromkeys(event_ids) if e is not None]
    if not ids:
        return {}
    return {
        r["id"]: {
            "id": r["id"],
            "project_id": r["project_id"],
            "project_title": r["project_title"],
            "starts_at": r["starts_at"],
        }
        for r in db.query(
            "SELECT e.id, e.project_id, e.starts_at, p.title AS project_title "
            "FROM events e JOIN projects p ON p.id = e.project_id WHERE e.id = ANY(%s)",
            (ids,),
        )
    }


def record_card(
    record: dict, author: dict, cheer: dict, photo_image_id: int | None,
    event: dict | None = None,
) -> dict:
    """The feed/detail read shape for a service record.

    ``author`` must carry ``email`` (to derive ``is_guest``) -- the email itself
    is NEVER exposed, and neither are the record's ``lat``/``lon``/``match_reason``
    (FEED.md F6: a caption is public, coordinates are not). ``cheer`` is one entry
    from record_cheer_maps; ``event`` one from record_event_maps (None = the
    record matched nothing and is its author's own log entry).
    """
    return {
        "id": record["id"],
        "author": {
            "id": author["id"],
            "display_name": author["display_name"],
            "is_guest": author["email"] is None,
        },
        "caption": record["caption"],
        "photo_image_id": photo_image_id,
        "created_at": record["created_at"],
        "cheer_count": int(cheer["cheer_count"]),
        "i_cheered": bool(cheer["i_cheered"]),
        "event": event,
    }


def record_cards(rows: list[dict], user_id: int) -> list[dict]:
    """Assemble record_cards for a set of service_records rows, fully batched.

    The one place authors, cheers, photos and events are gathered -- used by the
    record feed, an event's feed, and the project cards' embedded photos, so all
    three emit identical JSON with no N+1.
    """
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    authors = {
        a["id"]: a
        for a in db.query(
            "SELECT id, display_name, email FROM users WHERE id = ANY(%s)",
            (list({r["user_id"] for r in rows}),),
        )
    }
    cheer = record_cheer_maps(ids, user_id)
    photos = cover_image_maps("service_record", ids)
    events = record_event_maps([r["event_id"] for r in rows])
    return [
        record_card(
            r, authors[r["user_id"]], cheer[r["id"]], photos.get(r["id"]),
            events.get(r["event_id"]),
        )
        for r in rows
    ]


def event_record_maps(event_ids: list[int], user_id: int) -> dict[int, dict]:
    """Batch each event's photo count + its newest few records (FEED.md F3/F6).

    Returns {event_id: {record_count, records}} where ``records`` holds at most
    ``FEED_RECORDS_PER_EVENT`` record_cards, newest-first. Hidden records are
    excluded from both -- three reports and a photo leaves every surface (F-I9).
    """
    from app.matching import FEED_RECORDS_PER_EVENT

    if not event_ids:
        return {}
    counts = {
        r["event_id"]: r["c"]
        for r in db.query(
            "SELECT event_id, COUNT(*) AS c FROM service_records "
            "WHERE event_id = ANY(%s) AND hidden = false GROUP BY event_id",
            (event_ids,),
        )
    }
    top = db.query(
        "SELECT * FROM (SELECT s.*, row_number() OVER ("
        "  PARTITION BY s.event_id ORDER BY s.created_at DESC, s.id DESC) AS rn "
        "FROM service_records s WHERE s.event_id = ANY(%s) AND s.hidden = false) t "
        "WHERE t.rn <= %s ORDER BY t.event_id, t.rn",
        (event_ids, FEED_RECORDS_PER_EVENT),
    )
    cards = record_cards(top, user_id)
    by_event: dict[int, list] = {}
    for row, card in zip(top, cards):
        by_event.setdefault(row["event_id"], []).append(card)
    return {
        eid: {"record_count": int(counts.get(eid, 0)), "records": by_event.get(eid, [])}
        for eid in event_ids
    }
