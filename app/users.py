"""Users: /me and public profiles + stats.

GET /api/me returns the private self view (includes email + balance); PATCH
/api/me edits display_name/bio and bumps updated_at; GET /api/me/participations
is where I served; GET /api/users/{user_id} returns the public profile with
volunteer stats (no email, no balance).
See API.md § Users.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, field_validator

from app import db, projects, serializers, social
from app.auth import bearer, current_user, keep
from app.deps import api_error
from app.serializers import me_shape, user_public

router = APIRouter()


class MeUpdate(BaseModel):
    display_name: str | None = None
    bio: str | None = None
    notify_activity: bool | None = None  # the bell's on/off switch (SOCIAL.md S7)

    @field_validator("display_name")
    @classmethod
    def _v_display(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not (1 <= len(v) <= 60):
            raise ValueError("display name must be 1-60 characters")
        return v

    @field_validator("bio")
    @classmethod
    def _v_bio(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if len(v) > 10000:
            raise ValueError("bio must be at most 10000 characters")
        return v


@router.get("/me")
def get_me(request: Request, response: Response, user: dict = Depends(current_user),
           authorization: str | None = Header(default=None)):
    """Private self view -- includes balance. The page asks it each time it opens, so the
    session's cookie is set here too (auth.keep): a session made before there was one gets
    it, and each visit gives it its full life again."""
    keep(request, response, bearer(authorization))
    return me_shape(user)


@router.patch("/me")
def update_me(body: MeUpdate, user: dict = Depends(current_user)):
    """Update display_name and/or bio, bumping updated_at. Returns me_shape."""
    # Only apply fields the client actually sent (and that aren't null) -- both
    # columns are NOT NULL, so an omitted or explicit-null field is a no-op.
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if not fields:
        return me_shape(user)
    # Keys come from MeUpdate's fixed field set, never raw user input -> safe to
    # interpolate into the SET clause; values stay parameterized.
    sets = ", ".join(f"{k} = %s" for k in fields)
    if "display_name" in fields:
        sets += ", name_chosen = true"   # put, even the made-up one kept: chosen (F8)
    params = list(fields.values()) + [user["id"]]
    with db.tx() as c:
        row = c.execute(
            f"UPDATE users SET {sets}, updated_at = now() WHERE id = %s RETURNING *",
            params,
        ).fetchone()
    return me_shape(row)


@router.get("/me/organized")
def my_organized(since: datetime, user: dict = Depends(current_user)):
    """What was served at the events of the projects I organize that started at ``since`` or
    later: how many people, me apart, and their minutes."""
    return db.query_one(
        "SELECT COUNT(DISTINCT p.user_id) AS people, COALESCE(SUM(p.minutes), 0) AS minutes "
        "FROM project_leaders pl JOIN events e ON e.project_id = pl.project_id "
        "JOIN participations p ON p.event_id = e.id "
        "WHERE pl.user_id = %s AND p.user_id <> pl.user_id AND p.checked_out_at IS NOT NULL "
        "AND e.starts_at >= %s", (user["id"], since))


@router.get("/me/participations")
def my_participations(user: dict = Depends(current_user)):
    """Where I served (G3): each of my check-ins, newest first, as the roster has it.

    The participation row itself, its times, minutes and tokens, as the roster and
    the wallet read them (never worked out a second way); its event as a record
    carries it, and where it was; who verified it and when, the leader whose scan backs
    it and the scan's time (serializers.VERIFIER), or null; and who organized it, the
    project's organizers as its page names them.
    """
    rows = db.query(
        "SELECT p.id, p.event_id, p.checked_in_at, p.checked_out_at, p.minutes, "
        "       p.tokens_awarded, p.tokens_held, p.auto_checked_out, e.project_id, "
        f"      e.location_text, {serializers.LEADS} AS leads, v.id AS verifier_id, "
        "       v.display_name AS verifier_name, vf.at AS verified_at "
        "FROM participations p JOIN events e ON e.id = p.event_id "
        f"LEFT JOIN LATERAL {serializers.VERIFIER} vf ON true "
        "LEFT JOIN users v ON v.id = vf.id "
        "WHERE p.user_id = %s ORDER BY p.checked_in_at DESC, p.id DESC",
        (user["id"],),
    )
    events = serializers.record_event_maps([r["event_id"] for r in rows])
    led = projects.leaders_maps(list({r["project_id"] for r in rows}))
    return [
        {
            "id": r["id"],
            "checked_in_at": r["checked_in_at"],
            "checked_out_at": r["checked_out_at"],
            "minutes": r["minutes"],
            "tokens_awarded": r["tokens_awarded"],
            "tokens_held": r["tokens_held"],
            "auto_checked_out": r["auto_checked_out"],
            "leads": r["leads"],
            "verified_by": r["verifier_id"] and {"id": r["verifier_id"], "display_name": r["verifier_name"],
                                                 "at": r["verified_at"]},
            "event": {**events[r["event_id"]], "location_text": r["location_text"]},
            "leaders": led[r["project_id"]],
        }
        for r in rows
    ]


@router.get("/users/{user_id}")
def get_user(user_id: int, user: dict = Depends(current_user)):
    """Public profile + stats + MY relationship to them (SOCIAL.md §4).

    The social state is assembled here rather than inside ``user_public`` so the
    serializers stay a leaf module -- they are imported by app/activity.py, which
    app/social.py imports in turn.
    """
    row = db.query_one("SELECT * FROM users WHERE id = %s", (user_id,))
    if not row:
        raise api_error(404, "not_found")
    shape = user_public(row)
    shape["is_following"] = social.is_following(user["id"], user_id)
    shape["is_blocked"] = social.is_blocked(user["id"], user_id)
    shape["follower_count"] = social.follower_count(user_id)
    shape["following_count"] = social.following_count(user_id)
    return shape
