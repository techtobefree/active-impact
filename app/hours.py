"""Hours served anywhere, confirmed by the supervisor's tap (DOMAIN.md § Logged hours).

A person logs service done where no event of ours is (a library, a school): the day, the
hours, what they did, and who supervised them there with an email or a phone. They send that
person the link (their own text or mail, from My service: the app mails no one), and the
supervisor opens it, needing no account, and confirms once the hours they saw (the person's,
or fewer or more), with their name, title, organization and phone, which the person's record
then shows, for whoever accepts the hours to check with them. The person's own record only, on no public page, and no tokens: those
stay a leader's scan at an event (prime 12-14).

See docs/design/API.md § Logged hours.
"""
from __future__ import annotations

import re
import secrets
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, field_validator

from app import db
from app.auth import bearer, current_user, session_user
from app.deps import api_error

router = APIRouter()

WHAT_MAX = 280
RATE_LIMIT_PER_HOUR = 20   # as a service record's spam floor (app/records.py)
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_PHONE = re.compile(r"[0-9+().\-\s]*(?:(?:ext|x)\.?\s*\d+)?", re.I)


def _text(v: str, most: int, what: str) -> str:
    v = v.strip()
    if not (1 <= len(v) <= most):
        raise ValueError(f"{what} must be 1-{most} characters")
    return v


def _is_phone(v: str) -> bool:
    return _PHONE.fullmatch(v) is not None and 7 <= sum(ch.isdigit() for ch in v) <= 20


class HoursIn(BaseModel):
    served_on: date
    minutes: int
    organization: str
    what: str
    supervisor: str
    supervisor_contact: str

    @field_validator("served_on")
    @classmethod
    def _v_day(cls, v: date) -> date:
        # A day ahead of the server's: the person's own today, east of UTC.
        if v > datetime.now(timezone.utc).date() + timedelta(days=1):
            raise ValueError("the day served can't be in the future")
        return v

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

    @field_validator("supervisor")
    @classmethod
    def _v_supervisor(cls, v: str) -> str:
        return _text(v, 60, "your supervisor's name")

    @field_validator("supervisor_contact")
    @classmethod
    def _v_contact(cls, v: str) -> str:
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
            "organization": r["organization"], "what": r["what"], "supervisor": r["supervisor"],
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
    recent = db.query_one(
        "SELECT COUNT(*) AS c FROM logged_hours "
        "WHERE user_id = %s AND created_at > now() - interval '1 hour'", (user["id"],))["c"]
    if recent >= RATE_LIMIT_PER_HOUR:
        raise api_error(429, "rate_limited")
    with db.tx() as c:
        row = c.execute(
            "INSERT INTO logged_hours (user_id, served_on, minutes, organization, what, "
            "supervisor, supervisor_contact, confirm_token) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (user["id"], body.served_on, body.minutes, body.organization, body.what,
             body.supervisor, body.supervisor_contact, secrets.token_urlsafe(18)),
        ).fetchone()
    return _mine(row)


@router.get("/me/hours")
def my_hours(user: dict = Depends(current_user)):
    """My hours logged elsewhere, the latest day first."""
    rows = db.query("SELECT * FROM logged_hours WHERE user_id = %s "
                    "ORDER BY served_on DESC, id DESC", (user["id"],))
    return [_mine(r) for r in rows]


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
    return confirm_view(token, authorization)
