"""Social: following people, their activity, blocking, notifications (SOCIAL.md).

Person -> person. Following decides whose activity reaches my feed and my
notifications and nothing else; blocking is a one-way visibility mute that
deliberately LEAVES the follow in place (S4): a blocked person stays a follower
and can be unblocked.

Every activity read here goes through ``app/activity.py``, which owns the single
visibility rule. Notifications are derived from a watermark, so there is no
fan-out table and the badge cannot disagree with the list it opens.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app import activity, auth, catalog, db, hours, invites, projects, serializers, told
from app.auth import current_user
from app.deps import Page, api_error, pagination

router = APIRouter()


# ---- helpers ----------------------------------------------------------------

def _require_user(user_id: int) -> dict:
    row = db.query_one("SELECT id FROM users WHERE id = %s", (user_id,))
    if not row:
        raise api_error(404, "not_found")
    return row


# The counts live in serializers (the leaf) so me_shape can use them too.
follower_count = serializers.user_follower_count
following_count = serializers.user_following_count


def is_following(follower_id: int, followee_id: int) -> bool:
    return db.query_one(
        "SELECT 1 FROM user_follows WHERE follower_id = %s AND followee_id = %s",
        (follower_id, followee_id),
    ) is not None


def is_blocked(blocker_id: int, blocked_id: int) -> bool:
    return db.query_one(
        "SELECT 1 FROM blocks WHERE blocker_id = %s AND blocked_id = %s",
        (blocker_id, blocked_id),
    ) is not None


def person_cards(rows: list[dict], viewer_id: int) -> list[dict]:
    """person_card[] -- identity plus MY relationship to each of them, batched.

    ``is_following`` = do I follow them; ``is_blocked`` = have I blocked them
    (the flag the followers list needs to render Block vs Unblock). Never an email.
    """
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    followed = {
        f["followee_id"] for f in db.query(
            "SELECT followee_id FROM user_follows WHERE follower_id = %s AND followee_id = ANY(%s)",
            (viewer_id, ids),
        )
    }
    blocked = {
        b["blocked_id"] for b in db.query(
            "SELECT blocked_id FROM blocks WHERE blocker_id = %s AND blocked_id = ANY(%s)",
            (viewer_id, ids),
        )
    }
    return [
        {
            "id": r["id"],
            "display_name": r["display_name"],
            "is_guest": r["email"] is None,
            "is_following": r["id"] in followed,
            "is_blocked": r["id"] in blocked,
        }
        for r in rows
    ]


# ---- follow -----------------------------------------------------------------

@router.post("/users/{user_id}/follow")
def follow(user_id: int, user: dict = Depends(current_user)):
    """Follow a person. Idempotent, like every other follow in the app."""
    _require_user(user_id)
    if user_id == user["id"]:
        raise api_error(409, "cannot_follow_self")
    with db.tx() as c:
        c.execute(
            "INSERT INTO user_follows(follower_id, followee_id) VALUES (%s, %s) "
            "ON CONFLICT (follower_id, followee_id) DO NOTHING",
            (user["id"], user_id),
        )
    return {"is_following": True, "follower_count": follower_count(user_id)}


@router.delete("/users/{user_id}/follow")
def unfollow(user_id: int, user: dict = Depends(current_user)):
    _require_user(user_id)
    with db.tx() as c:
        c.execute(
            "DELETE FROM user_follows WHERE follower_id = %s AND followee_id = %s",
            (user["id"], user_id),
        )
    return {"is_following": False, "follower_count": follower_count(user_id)}


# How the two lists may be ordered. An unknown value falls back to `recent`
# rather than erroring: a stale client should get a sane list, not a 422.
_ORDER = {
    "recent": "f.created_at DESC, f.id DESC",
    "name": "lower(u.display_name) ASC, u.id ASC",
}


@router.get("/users/{user_id}/followers")
def followers(
    user_id: int,
    sort: str = Query("recent"),
    page: Page = Depends(pagination),
    user: dict = Depends(current_user),
):
    """Who follows this person. Newest first by default; `?sort=name` for the
    full-list page. On my own list every row carries ``is_blocked`` -- this is
    the screen the Block control lives on."""
    _require_user(user_id)
    rows = db.query(
        "SELECT u.id, u.display_name, u.email FROM user_follows f "
        "JOIN users u ON u.id = f.follower_id WHERE f.followee_id = %s "
        f"ORDER BY {_ORDER.get(sort, _ORDER['recent'])} LIMIT %s OFFSET %s",
        (user_id, page.limit, page.offset),
    )
    return person_cards(rows, user["id"])


@router.get("/users/{user_id}/following")
def following(
    user_id: int,
    sort: str = Query("recent"),
    since: datetime | None = Query(default=None),
    page: Page = Depends(pagination),
    user: dict = Depends(current_user),
):
    """Whom this person follows. On my own list, with ``since``, each card also says
    ``minutes_since``: what they served at events that started then or later."""
    _require_user(user_id)
    rows = db.query(
        "SELECT u.id, u.display_name, u.email FROM user_follows f "
        "JOIN users u ON u.id = f.followee_id WHERE f.follower_id = %s "
        f"ORDER BY {_ORDER.get(sort, _ORDER['recent'])} LIMIT %s OFFSET %s",
        (user_id, page.limit, page.offset),
    )
    cards = person_cards(rows, user["id"])
    if since and user_id == user["id"]:
        _add_minutes(cards, user["id"], since)
    return cards


def _add_minutes(cards: list[dict], viewer_id: int, since: datetime) -> None:
    """``minutes_since`` on each card, but of nobody who has blocked the viewer."""
    ids = [c["id"] for c in cards]
    served = {r["user_id"]: r["m"] for r in db.query(
        "SELECT p.user_id, SUM(p.minutes) AS m FROM participations p JOIN events e ON e.id = p.event_id "
        "WHERE p.user_id = ANY(%s) AND p.checked_out_at IS NOT NULL AND e.starts_at >= %s "
        "GROUP BY p.user_id", (ids, since))}
    blocked_by = {r["blocker_id"] for r in db.query(
        "SELECT blocker_id FROM blocks WHERE blocked_id = %s AND blocker_id = ANY(%s)", (viewer_id, ids))}
    for c in cards:
        if c["id"] not in blocked_by:
            c["minutes_since"] = served.get(c["id"], 0)


# ---- block ------------------------------------------------------------------

@router.post("/users/{user_id}/block")
def block(user_id: int, user: dict = Depends(current_user)):
    """Stop this person seeing what I do. Their follow is deliberately untouched
    (S4/S-I3): they remain a follower."""
    _require_user(user_id)
    if user_id == user["id"]:
        raise api_error(409, "cannot_block_self")
    with db.tx() as c:
        c.execute(
            "INSERT INTO blocks(blocker_id, blocked_id) VALUES (%s, %s) "
            "ON CONFLICT (blocker_id, blocked_id) DO NOTHING",
            (user["id"], user_id),
        )
    return {"is_blocked": True}


@router.delete("/users/{user_id}/block")
def unblock(user_id: int, user: dict = Depends(current_user)):
    """Let them see my activity again -- everything comes back exactly (S-I4),
    because blocking only ever filtered reads; nothing was deleted."""
    _require_user(user_id)
    with db.tx() as c:
        c.execute(
            "DELETE FROM blocks WHERE blocker_id = %s AND blocked_id = %s",
            (user["id"], user_id),
        )
    return {"is_blocked": False}


# ---- activity ---------------------------------------------------------------

@router.get("/users/{user_id}/activity")
def user_activity(
    user_id: int, page: Page = Depends(pagination), user: dict = Depends(current_user)
):
    """One person's activity -- their page IS this list. A viewer they blocked
    gets an empty stream: no error, no banner, simply nothing to see."""
    _require_user(user_id)
    rows = activity.by_user(user_id, user["id"], page.limit, page.offset)
    return activity.cards(rows, user["id"])


@router.get("/users/{user_id}/upcoming")
def user_upcoming(user_id: int, user: dict = Depends(current_user)):
    """What this person is doing now and next — their CURRENT status.

    Sits above their history on their page: it is current, so it is read first. An event they are
    checked into right now comes with ``is_here_now``; the rest are what they have
    said they are going to, soonest first. Over events drop off by themselves.

    Same visibility rule as everything else: someone they blocked sees nothing.
    """
    _require_user(user_id)
    if is_blocked(user_id, user["id"]):
        return []
    rows = db.query(
        "SELECT e.id AS event_id, e.project_id, e.starts_at, e.location_text, "
        "       p.title AS project_title, "
        "       EXISTS (SELECT 1 FROM participations pa WHERE pa.event_id = e.id "
        "               AND pa.user_id = %s AND pa.checked_out_at IS NULL) AS is_here_now "
        "FROM events e JOIN projects p ON p.id = e.project_id "
        f"WHERE NOT {serializers.IS_OVER} "
        "  AND (EXISTS (SELECT 1 FROM rsvps r WHERE r.event_id = e.id AND r.user_id = %s) "
        "    OR EXISTS (SELECT 1 FROM participations pa2 WHERE pa2.event_id = e.id "
        "               AND pa2.user_id = %s)) "
        "ORDER BY e.starts_at ASC, e.id ASC LIMIT 10",
        (user_id, user_id, user_id),
    )
    return [
        {
            "event_id": r["event_id"],
            "project_id": r["project_id"],
            "project_title": r["project_title"],
            "starts_at": r["starts_at"],
            "location_text": r["location_text"],
            "is_here_now": bool(r["is_here_now"]),
        }
        for r in rows
    ]


@router.get("/feed/following")
def following_feed(
    q: str | None = Query(default=None),
    page: Page = Depends(pagination),
    user: dict = Depends(current_user),
):
    """The Following tab: what the people I follow have done. Never my own.

    ``q`` filters by person or project, so the home screen's search box means
    something here too rather than disappearing when the tab changes.
    """
    rows = activity.following(user["id"], page.limit, page.offset, q=q)
    return activity.cards(rows, user["id"])


# ---- notifications ----------------------------------------------------------

@router.get("/notifications")
def notifications(
    page: Page = Depends(pagination), user: dict = Depends(current_user)
):
    """Notifiable activity from my followees + how much of it is new.

    ``unread`` is derived from my watermark (S6), so it always agrees with the
    list below it -- there is nothing to keep in sync because there is no second
    copy of anything.
    """
    # Invitations (S14), claims on my offers (S18), confirmations of my hours (S19) and being
    # made an organizer (S24) are addressed to me rather than done by somebody I follow, so they
    # are sources of their own -- merged here, newest first, sharing the one watermark so the badge stays a single
    # honest number. A page of the merge lies within each source's newest
    # offset + limit, never at each source's own offset (that skipped the rest).
    n = page.offset + page.limit
    rows = activity.for_bell(user["id"], n, 0)
    items = sorted(
        activity.cards(rows, user["id"])
        + invites.for_user(user["id"], n, 0)
        + catalog.news_for(user["id"], n, 0)
        + hours.news_for(user["id"], n, 0)
        + told.news_for(user["id"], n, 0)
        + projects.news_for(user["id"], n, 0),
        key=lambda i: i["created_at"], reverse=True,
    )[page.offset:n]
    return {"unread": unread_count(user), "items": items}


def unread_count(user: dict) -> int:
    """The bell's one number: what is new since my watermark, over its six sources. The
    switch is off: nothing is unread."""
    if not user["notify_activity"]:
        return 0
    return (activity.unread_count(user) + invites.unread_count(user)
            + catalog.unread_count(user) + hours.unread_count(user)
            + told.unread_count(user) + projects.unread_count(user))


def bell(token: str) -> int | None:
    """The bell's count for a session's person, read afresh (their watermark, their
    switch), or None once the session is gone: what an open page's stream sends
    (main.py). Each table it reads wakes that stream (migration 0022)."""
    user = auth.session_user(token)
    return None if user is None else unread_count(user)


@router.post("/notifications/seen")
def mark_seen(user: dict = Depends(current_user)):
    """Everything up to now is read. The items stay readable -- seen is a
    watermark, not a delete."""
    with db.tx() as c:
        c.execute(
            "UPDATE users SET notifications_seen_at = now() WHERE id = %s", (user["id"],)
        )
    return {"unread": 0}
