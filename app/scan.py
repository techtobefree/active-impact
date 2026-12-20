"""Peer check-in — the ATTESTED layer (docs/design/CHECKIN_PROOF.md).

Everything in app/checkin.py and app/events.py records what somebody *says*: they
tap a button, or they hold a phone up to a sign. This module records what somebody
*else's code* corroborates.

A person's QR is a plain URL — ``{scheme}://{host}/#/s/{qr_token}/{event_id}`` — a
person and an event, nothing more (P2/P3). It is deliberately **static**: printable,
pin-it-to-the-wall, no nonce and no expiry (P5). Scanning it drives:

- ``GET  /api/events/{id}/my-qr.svg``            the code I show other people
- ``GET  /api/scan/{qr_token}/{event_id}``          resolve a scanned code
- ``POST /api/scan/{qr_token}/{event_id}/confirm``  the peer check-in

One confirmed scan writes ONE sighting — ``attestations(event, scanner, subject)``
— and that single row is evidence about **both** people, attributed to the
scanner. What it does *not* do is sign the subject's waiver: the scanner agrees on
their own device and gets a participation, while the subject's is only *upgraded*
if they already made one themselves (I14). A sighting that arrives first is kept
and upgrades them the moment they do check in (§5.4).
"""
from __future__ import annotations

import io

import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Depends, Request, Response

from app import activity, audit, db, push, serializers
from app.auth import current_user
from app.deps import api_error
from app.projects import Agreement, agreed_waiver_id, current_waiver
from app.tokens import check_out_elsewhere, release_held

router = APIRouter()

# ---- the QR payload ---------------------------------------------------------

def qr_svg(url: str) -> Response:
    """A plain URL as a QR code, which any phone's camera opens (D5): every code the app shows."""
    buf = io.BytesIO()
    qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    return Response(content=buf.getvalue(), media_type="image/svg+xml")


def personal_qr_url(scheme: str, host: str, qr_token: str, event_id: int) -> str:
    """A person + an event. The project is derivable from the event, so it is not
    carried twice (P2), and nothing identifying is in the code itself (§4)."""
    return f"{scheme}://{host}/#/s/{qr_token}/{event_id}"


# ---- shared with the asserted check-in paths --------------------------------

def has_attestation(event_id: int, user_id: int) -> bool:
    """Was this person *seen* at this event, in either direction?

    Scanning somebody is as much evidence that you were there as being scanned,
    so both roles count. app/events.py and app/checkin.py call this at insert
    time, which is what lets a sighting recorded BEFORE someone checks in still
    land on their participation (P8 / §5.4).
    """
    return db.query_one(
        "SELECT 1 FROM attestations WHERE event_id = %s "
        "AND (subject_user_id = %s OR scanner_user_id = %s) LIMIT 1",
        (event_id, user_id, user_id),
    ) is not None


def attested_user_ids(event_id: int) -> set[int]:
    """Everyone *seen* at this event, in either direction (has_attestation's rule), at once:
    Who's coming flags each of them without a query a person."""
    return {r["u"] for r in db.query(
        "SELECT subject_user_id AS u FROM attestations WHERE event_id = %s "
        "UNION SELECT scanner_user_id FROM attestations WHERE event_id = %s",
        (event_id, event_id),
    )}


def _mark_open_attested(c, event_id: int, user_id: int) -> None:
    """Flip a still-OPEN participation to attested. A closed one is left alone —
    today's sighting must not vouch for a shift that ended last week (I15)."""
    c.execute(
        "UPDATE participations SET attested = true "
        "WHERE event_id = %s AND user_id = %s AND checked_out_at IS NULL",
        (event_id, user_id),
    )


# ---- helpers ----------------------------------------------------------------

def _event(event_id: int) -> dict | None:
    """The event a scanned code names, open or over: a code shown at an event that is over
    resolves, so its screen can say so; the gate refuses checking in there (I11)."""
    return db.query_one(
        f"SELECT *, {serializers.IS_OVER} AS is_over FROM events e WHERE e.id = %s", (event_id,)
    )


def _user_by_qr(qr_token: str) -> dict | None:
    return db.query_one(
        "SELECT id, display_name FROM users WHERE qr_token = %s", (qr_token,)
    )


def _resolve(qr_token: str, event_id: int) -> tuple[dict, dict]:
    """(person, event) for a scanned code, or 404 when either half is unknown, or the person
    is not going to that event: a code is shown only for an event its person goes to (§5.2),
    so their token with another event's id typed in is no code. To the volunteer that is one
    story, this code doesn't work. An event that is over is known."""
    person = _user_by_qr(qr_token)
    event = _event(event_id) if person else None
    if not person or not event or not _is_attending(event_id, person["id"]):
        raise api_error(404, "invalid_qr")
    return person, event


def _attested_between(event_id: int, scanner_id: int, subject_id: int) -> bool:
    return db.query_one(
        "SELECT 1 FROM attestations WHERE event_id = %s "
        "AND scanner_user_id = %s AND subject_user_id = %s",
        (event_id, scanner_id, subject_id),
    ) is not None


def _backs_after(event: dict, scanner_id: int, subject_id: int) -> bool:
    """Once the event is over its codes check no one in, but a leader of it (serializers.BACKED's:
    an organizer of its project or an RSVP made its leader) who scans someone who checked in
    there still backs them: what their check-outs hold waits for a leader's scan (tokens_held)
    for as long as it is held, and the app tells them so."""
    return scanner_id != subject_id and serializers.event_is_over(event) and db.query_one(
        "SELECT 1 FROM participations WHERE event_id = %s AND user_id = %s "
        "AND (EXISTS (SELECT 1 FROM project_leaders WHERE project_id = %s AND user_id = %s) "
        "     OR EXISTS (SELECT 1 FROM rsvps WHERE event_id = %s AND user_id = %s AND is_leader)) "
        "LIMIT 1",
        (event["id"], subject_id, event["project_id"], scanner_id, event["id"], scanner_id),
    ) is not None


def _is_attending(event_id: int, user_id: int) -> bool:
    """RSVP'd or checked in — who may show a code for this event (§5.2)."""
    return db.query_one(
        "SELECT 1 FROM rsvps WHERE event_id = %s AND user_id = %s "
        "UNION ALL "
        "SELECT 1 FROM participations WHERE event_id = %s AND user_id = %s "
        "LIMIT 1",
        (event_id, user_id, event_id, user_id),
    ) is not None


# ---- the code I show other people -------------------------------------------

@router.get("/events/{event_id}/my-qr.svg")
def my_event_qr(event_id: int, request: Request, user: dict = Depends(current_user)):
    """My personal QR for this event. Any attendee — this is not a leader tool.

    Origin follows the same rule as the event QR: ``request.url.scheme`` + Host,
    so it is https behind Caddy and honestly http://<ip>:8000 on the dev LAN.
    """
    if not db.query_one("SELECT 1 FROM events WHERE id = %s", (event_id,)):
        raise api_error(404, "not_found")
    if not _is_attending(event_id, user["id"]):
        raise api_error(403, "not_attending")
    return qr_svg(personal_qr_url(
        request.url.scheme, request.headers.get("host", ""), user["qr_token"], event_id
    ))


# ---- resolve a scanned personal QR ------------------------------------------

@router.get("/scan/{qr_token}/{event_id}")
def resolve(qr_token: str, event_id: int, user: dict = Depends(current_user)):
    """Resolve a scanned code -> who it is, which event, and the waiver to sign.

    Scanning your own code resolves fine and is flagged ``is_self`` — the UI can
    then say something kind instead of showing a dead end. Only *confirming* it
    is refused (409 ``self_scan``). ``can_back``: the event is over, and a confirm now
    would back this person, not seen by me yet (_backs_after).
    """
    person, event = _resolve(qr_token, event_id)
    seen = _attested_between(event["id"], user["id"], person["id"])
    pid = event["project_id"]
    project = db.query_one("SELECT * FROM projects WHERE id = %s", (pid,))
    state = serializers.event_state(event["id"], user["id"])
    event_card = serializers.event_card(event, state)
    return {
        "person": person,
        "is_self": person["id"] == user["id"],
        "event": event_card,
        "project": serializers.project_card(
            project, event_card, serializers.project_state_maps([pid])[pid]
        ),
        "waiver": current_waiver(pid),
        "my_open_participation": state["my_open_participation"],
        "already_attested": seen,
        "can_back": not seen and _backs_after(event, user["id"], person["id"]),
    }


# ---- confirm = the peer check-in --------------------------------------------

@router.post("/scan/{qr_token}/{event_id}/confirm", status_code=201)
def confirm(
    qr_token: str, event_id: int, body: Agreement | None = None,
    user: dict = Depends(current_user),
):
    """Record the sighting and check the scanner in — one transaction (§5.3).

    Idempotent by construction: the attestation UNIQUE absorbs a re-scan and the
    participation INSERT targets the partial unique index, so tapping twice is a
    shrug rather than a 409. Two people meeting twice at one event is one fact.
    """
    person, event = _resolve(qr_token, event_id)
    if person["id"] == user["id"]:
        raise api_error(409, "self_scan")
    if _backs_after(event, user["id"], person["id"]):
        return _back_after(event, user["id"], person)
    waiver_id = agreed_waiver_id(event, body)

    pid = event["project_id"]
    me, subject = user["id"], person["id"]

    announced = False
    with db.tx() as c:
        # 1. The sighting itself — append-only, direction preserved (P6).
        c.execute(
            "INSERT INTO attestations(event_id, scanner_user_id, subject_user_id) "
            "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (event_id, me, subject),
        )
        # 2. Both parties belong on the organizer's list now.
        c.execute(
            "INSERT INTO rsvps(event_id, user_id) VALUES (%s, %s), (%s, %s) "
            "ON CONFLICT (event_id, user_id) DO NOTHING",
            (event_id, me, event_id, subject),
        )
        # 3. The SCANNER is agreeing right now, on their own device, to the waiver
        #    the confirm screen showed them: this insert IS their signature (I6).
        #    Targeting the partial unique index makes "already checked in" a
        #    no-op instead of a race. Checked in elsewhere, they leave there now.
        closed = check_out_elsewhere(c, me, event_id)
        row = c.execute(
            "INSERT INTO participations(event_id, user_id, waiver_id, attested) "
            "VALUES (%s, %s, %s, true) "
            "ON CONFLICT (event_id, user_id) WHERE checked_out_at IS NULL DO NOTHING "
            "RETURNING *",
            (event_id, me, waiver_id),
        ).fetchone()
        if row is None:
            # They were already on site (button or code) — upgrade, don't duplicate.
            _mark_open_attested(c, event_id, me)
            row = c.execute(
                "SELECT * FROM participations WHERE event_id = %s AND user_id = %s "
                "AND checked_out_at IS NULL",
                (event_id, me),
            ).fetchone()
        else:
            audit.log(
                c, "check_in", actor_user_id=me, subject_user_id=me,
                project_id=pid, event_id=event_id, participation_id=row["id"],
                meta={"via": "scan", "attested_by": subject},
            )
            # Only the SCANNER checked in here. The subject agreed to nothing on
            # their own device (I14), so announcing them would be putting words in
            # their mouth — their participation is only ever upgraded, never made.
            activity.record(c, "checked_in", me, event_id=event_id, project_id=pid)
            announced = True
        # 4. The SUBJECT is present, but has agreed to nothing here — only ever
        #    upgrade an existing participation, never create one (I14).
        _mark_open_attested(c, event_id, subject)
        # 5. A leader's scan backs the subject, and the scanner when the scanner leads: each
        #    closed check-in here still holding tokens releases them now (tokens.release_held;
        #    who is backed is serializers.BACKED, so a scan by someone who leads nothing frees none).
        release_held(c, event_id, [me, subject], actor_user_id=me)
        backing = serializers.backing(c, row["id"])
        # 6. The sighting goes in the append-only trail on its own account, so the
        #    record survives even when neither side's participation changed.
        audit.log(
            c, "attest", actor_user_id=me, subject_user_id=subject,
            project_id=pid, event_id=event_id,
        )

    if announced:
        push.announce_activity(user, "checked_in", event_id)   # after the commit (P5)
    return {"participation": row | {"checked_out_elsewhere": closed, **backing}, "person": person, "attested": True}


def _back_after(event: dict, me: int, person: dict) -> dict:
    """A leader's scan once the event is over (_backs_after): the sighting, and what it releases
    of both people's held tokens there (tokens.release_held), checking no one in. ``released``:
    the tokens it gave the person scanned."""
    with db.tx() as c:
        c.execute(
            "INSERT INTO attestations(event_id, scanner_user_id, subject_user_id) "
            "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (event["id"], me, person["id"]),
        )
        released = release_held(c, event["id"], [me, person["id"]], actor_user_id=me)
        audit.log(
            c, "attest", actor_user_id=me, subject_user_id=person["id"],
            project_id=event["project_id"], event_id=event["id"],
        )
    return {
        "participation": None, "person": person, "attested": True,
        "released": sum(r["tokens_awarded"] for r in released if r["user_id"] == person["id"]),
    }
