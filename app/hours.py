"""Hours served anywhere, confirmed by the supervisor's tap (DOMAIN.md § Logged hours).

A person logs service done where no event of ours is (a library, a school): the day, the
hours, what they did, a reflection if their school asks one, and who supervised them there,
with an email or a phone if they have one. They send that person the link (their own text or
mail, from My service: the app mails no one), or, standing beside them, show its code for their
phone's camera, and the supervisor opens it, needing no account, and confirms once the hours
they saw (the person's, or fewer or more), with their name, title, organization and phone,
which the person's record then shows, for whoever accepts the hours to check with them; the
person's bell and phone say so. The person's own record only, on no public page, and no
tokens: those stay a leader's scan at an event (serializers.BACKED). The app cannot know that
whoever opens the link is the supervisor, and the printed record says it does not check
(public/views/profile.js).

See docs/design/API.md § Logged hours.
"""
from __future__ import annotations

import re
import secrets
from datetime import date

from fastapi import APIRouter, Depends, Header, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, field_validator

from app import db, push
from app.auth import bearer, current_user, session_user
from app.deps import api_error
from app.scan import qr_svg

router = APIRouter()

WHAT_MAX = 280
REFLECTION_MAX = 2000      # a school's reflection runs a paragraph or two
RATE_LIMIT_PER_HOUR = 20   # as a service record's spam floor (app/records.py)
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_PHONE = re.compile(r"[0-9+().\-\s]*(?:(?:ext|x)\.?\s*\d+)?", re.I)


def _text(v: str, most: int, what: str) -> str:
    v = v.strip()
    if not (1 <= len(v) <= most):
        raise ValueError(f"{what} must be 1-{most} characters")
    return v


def _optional(v: str | None) -> str | None:
    """Left blank is not given."""
    return (v or "").strip() or None


def _is_phone(v: str) -> bool:
    return _PHONE.fullmatch(v) is not None and 7 <= sum(ch.isdigit() for ch in v) <= 20


class HoursIn(BaseModel):
    served_on: date
    minutes: int
    organization: str
    what: str
    reflection: str | None = None
    supervisor: str
    supervisor_contact: str | None = None   # none when she stands beside them and shows the code

    @field_validator("minutes")
    @classmethod
    def _v_minutes(cls, v: int) -> int:
        return _in_a_day(v)

    @field_validator("organization")
    @classmethod
    def _v_org(cls, v: str) -> str:
        return _text(v, 120, "where you served")

    @field_validator("what")
    @classmethod
    def _v_what(cls, v: str) -> str:
        return _text(v, WHAT_MAX, "what you did")

    @field_validator("reflection")
    @classmethod
    def _v_reflection(cls, v: str | None) -> str | None:
        v = _optional(v)
        return v and _text(v, REFLECTION_MAX, "your reflection")

    @field_validator("supervisor")
    @classmethod
    def _v_supervisor(cls, v: str) -> str:
        return _text(v, 60, "your supervisor's name")

    @field_validator("supervisor_contact")
    @classmethod
    def _v_contact(cls, v: str | None) -> str | None:
        v = _optional(v)
        if v is None:
            return None
        v = _text(v, 120, "their email or phone")
        if not (_EMAIL.fullmatch(v) or _is_phone(v)):
            raise ValueError("give their email or phone number")
        return v


def _in_a_day(v: int) -> int:
    if not (1 <= v <= 24 * 60):
        raise ValueError("hours must be more than 0 and at most 24")
    return v


class ConfirmIn(BaseModel):
    name: str
    title: str
    organization: str
    phone: str
    minutes: int | None = None   # the hours they saw; none: the hours as logged

    @field_validator("minutes")
    @classmethod
    def _v_minutes(cls, v: int | None) -> int | None:
        return v if v is None else _in_a_day(v)

    @field_validator("name")
    @classmethod
    def _v_name(cls, v: str) -> str:
        return _text(v, 60, "your name")

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str) -> str:
        return _text(v, 80, "your title")

    @field_validator("organization")
    @classmethod
    def _v_org(cls, v: str) -> str:
        return _text(v, 120, "the organization")

    @field_validator("phone")
    @classmethod
    def _v_phone(cls, v: str) -> str:
        v = _text(v, 40, "your phone")
        if not _is_phone(v):
            raise ValueError("give a phone number")
        return v


def _confirmed(r: dict) -> dict | None:
    return r["confirmed_at"] and {"name": r["confirmer_name"], "title": r["confirmer_title"],
                                  "organization": r["confirmer_organization"],
                                  "phone": r["confirmer_phone"], "minutes": r["confirmed_minutes"],
                                  "at": r["confirmed_at"]}


def _mine(r: dict) -> dict:
    """The owner's shape: everything, the link's key included."""
    return {"id": r["id"], "served_on": r["served_on"], "minutes": r["minutes"],
            "organization": r["organization"], "what": r["what"], "reflection": r["reflection"],
            "supervisor": r["supervisor"],
            "supervisor_contact": r["supervisor_contact"], "confirm_token": r["confirm_token"],
            "created_at": r["created_at"], "confirmed": _confirmed(r)}


def _by_token(token: str) -> dict:
    row = db.query_one(
        "SELECT h.*, u.display_name FROM logged_hours h JOIN users u ON u.id = h.user_id "
        "WHERE h.confirm_token = %s", (token,))
    if not row:
        raise api_error(404, "not_found")
    return row


def _viewer(authorization: str | None) -> dict | None:
    """Whoever's phone this is, if the app has met it: no account is needed here."""
    token = bearer(authorization)
    return session_user(token) if token else None


@router.post("/hours", status_code=201)
def log_hours(body: HoursIn, user: dict = Depends(current_user)):
    """Log hours served elsewhere. 429 rate_limited past the per-hour cap."""
    # The database's now(), as every other now in the app (the sim's clock moves it). A day
    # ahead of it is taken: the person's own today, east of UTC.
    last = db.query_one("SELECT (now() AT TIME ZONE 'UTC')::date + 1 AS day")["day"]
    if body.served_on > last:
        raise RequestValidationError([{"type": "value_error", "loc": ("body", "served_on"),
                                       "msg": "the day served can't be in the future"}])
    recent = db.query_one(
        "SELECT COUNT(*) AS c FROM logged_hours "
        "WHERE user_id = %s AND created_at > now() - interval '1 hour'", (user["id"],))["c"]
    if recent >= RATE_LIMIT_PER_HOUR:
        raise api_error(429, "rate_limited")
    with db.tx() as c:
        row = c.execute(
            "INSERT INTO logged_hours (user_id, served_on, minutes, organization, what, reflection, "
            "supervisor, supervisor_contact, confirm_token) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (user["id"], body.served_on, body.minutes, body.organization, body.what,
             body.reflection, body.supervisor, body.supervisor_contact, secrets.token_urlsafe(18)),
        ).fetchone()
    return _mine(row)


@router.get("/me/hours")
def my_hours(user: dict = Depends(current_user)):
    """My hours logged elsewhere, the latest day first."""
    rows = db.query("SELECT * FROM logged_hours WHERE user_id = %s "
                    "ORDER BY served_on DESC, id DESC", (user["id"],))
    return [_mine(r) for r in rows]


@router.get("/hours/{hours_id}/qr.svg")
def hours_qr(hours_id: int, request: Request, user: dict = Depends(current_user)):
    """The link as a code, for the supervisor beside her to scan with their phone's camera,
    which opens the confirm page there. Hers alone; another's is not found. Its origin is the
    check-in codes' (scan.py): the request's scheme and Host."""
    r = db.query_one("SELECT confirm_token FROM logged_hours WHERE id = %s AND user_id = %s",
                     (hours_id, user["id"]))
    if not r:
        raise api_error(404, "not_found")
    host = request.headers.get("host", "")
    return qr_svg(f"{request.url.scheme}://{host}/#/confirm/{r['confirm_token']}")


@router.delete("/hours/{hours_id}", status_code=204)
def delete_hours(hours_id: int, user: dict = Depends(current_user)):
    """Mine to take back, confirmed or not; another's is not found."""
    with db.tx() as c:
        gone = c.execute("DELETE FROM logged_hours WHERE id = %s AND user_id = %s RETURNING id",
                         (hours_id, user["id"])).fetchone()
    if not gone:
        raise api_error(404, "not_found")


@router.get("/hours/confirm/{token}")
def confirm_view(token: str, authorization: str | None = Header(default=None)):
    """What the link shows its holder: whose hours, and whether they are confirmed. Never
    the supervisor's contact. ``mine`` is the entry's id on its owner's own phone, else null."""
    r = _by_token(token)
    viewer = _viewer(authorization)
    return {"person": {"id": r["user_id"], "display_name": r["display_name"]},
            "served_on": r["served_on"], "minutes": r["minutes"], "organization": r["organization"],
            "what": r["what"], "supervisor": r["supervisor"],
            "mine": r["id"] if viewer and viewer["id"] == r["user_id"] else None,
            "confirmed": _confirmed(r)}


@router.post("/hours/confirm/{token}")
def confirm(token: str, body: ConfirmIn, authorization: str | None = Header(default=None)):
    """Confirm, once, as the supervisor, the hours they saw (none given: as logged).
    403 own_hours from the owner's own session; 409 already_confirmed after the first."""
    r = _by_token(token)
    viewer = _viewer(authorization)
    if viewer and viewer["id"] == r["user_id"]:
        raise api_error(403, "own_hours")
    with db.tx() as c:
        done = c.execute(
            "UPDATE logged_hours SET confirmed_at = now(), confirmed_minutes = COALESCE(%s, minutes), "
            "confirmer_name = %s, confirmer_title = %s, confirmer_organization = %s, "
            "confirmer_phone = %s, confirmer_user_id = %s "
            "WHERE id = %s AND confirmed_at IS NULL RETURNING *",
            (body.minutes, body.name, body.title, body.organization, body.phone,
             viewer and viewer["id"], r["id"]),
        ).fetchone()
    if not done:
        raise api_error(409, "already_confirmed")
    # After the commit: her phone hears it, as her bell does (news_for).
    push.send_to(r["user_id"], {"title": body.name, "url": "#/me",
                                "body": f"confirmed your hours at {r['organization']}"})
    return confirm_view(token, authorization)


# ---- as a notification source (SOCIAL.md S19) --------------------------------

def news_for(user_id: int, limit: int, offset: int) -> list[dict]:
    """Confirmations of my hours, newest first, as notification cards (catalog.news_for's
    shape): the confirmer by the name they gave, who is no one's page here."""
    rows = db.query(
        "SELECT id, organization, confirmed_minutes, confirmer_name, confirmed_at FROM logged_hours "
        "WHERE user_id = %s AND confirmed_at IS NOT NULL "
        "ORDER BY confirmed_at DESC, id DESC LIMIT %s OFFSET %s", (user_id, limit, offset))
    return [{"id": f"hours-{r['id']}", "kind": "confirmed",
             "actor": {"id": None, "display_name": r["confirmer_name"], "is_guest": True},
             "created_at": r["confirmed_at"], "event": None, "record": None, "project": None,
             "item": None,
             "hours": {"id": r["id"], "organization": r["organization"],
                       "minutes": r["confirmed_minutes"]}}
            for r in rows]


def unread_count(user: dict) -> int:
    """My hours confirmed since I last opened the bell: the one watermark."""
    row = db.query_one(
        "SELECT COUNT(*) AS c FROM logged_hours WHERE user_id = %s AND confirmed_at IS NOT NULL "
        "AND (%s::timestamptz IS NULL OR confirmed_at > %s::timestamptz)",
        (user["id"], user["notifications_seen_at"], user["notifications_seen_at"]))
    return int(row["c"])
