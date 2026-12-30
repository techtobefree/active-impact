"""Public activity: what someone did, for the people who follow them (SOCIAL.md).

Three actions are public (S2): ``logged`` a service, ``rsvp``'d to an event, and
``checked_in``. Each writes ONE ``activities`` row inside the same transaction as
the action itself, so a feed item can never exist without its action, nor an
action without its item.

Kept separate from ``app/audit.py`` on purpose (S3): an audit row is a reporting
record that must never be reshaped for display, while an activity row is public
and is deleted with its subject.

**The visibility rule lives here, once** (§3): *someone I have blocked never sees
my activity*. Every read of this table -- a profile, the Following feed, the
notification count -- goes through ``VISIBLE_TO``, because a rule enforced in
three places is a rule that will one day be enforced in two.
"""
from __future__ import annotations

from app import db, serializers

# Kinds worth a notification (S7): somebody turning up somewhere. A logged photo
# is ambient -- it shows in the feed without pinging anyone.
NOTIFIABLE = ("rsvp", "checked_in")

# The one visibility clause. Binds ONE param: the viewer's id. Written as a
# fragment so every caller composes the identical rule.
VISIBLE_TO = (
    "NOT EXISTS (SELECT 1 FROM blocks b "
    "            WHERE b.blocker_id = a.user_id AND b.blocked_id = %s)"
)


def news_to(viewer: str) -> str:
    """SQL over an activity's columns ``a`` (user_id, kind, event_id): whether it is news to
    ``viewer`` (a column or parameter), in the bell and on the phone alike (P4). What somebody
    they follow did; and, to whoever leads an event, that somebody said they are coming to it
    (S21), unless they blocked that person. Never from someone who blocked them."""
    return (
        f"(EXISTS (SELECT 1 FROM user_follows f WHERE f.follower_id = {viewer} AND f.followee_id = a.user_id) "
        f" OR (a.kind = 'rsvp' AND a.user_id <> {viewer} "
        f"     AND {serializers.leads_sql('a.event_id', viewer)} "
        f"     AND NOT EXISTS (SELECT 1 FROM blocks m WHERE m.blocker_id = {viewer} AND m.blocked_id = a.user_id))) "
        f"AND {VISIBLE_TO % viewer}"
    )


def for_bell(viewer_id: int, limit: int, offset: int) -> list[dict]:
    """The activity the bell lists (S7's kinds), newest first, one line an event and kind (S23):
    its latest, with ``others`` how many other people's news it stands for."""
    return db.query(
        "SELECT * FROM (SELECT p.*, COUNT(*) OVER w - 1 AS others, "
        "    ROW_NUMBER() OVER (w ORDER BY p.created_at DESC, p.id DESC) AS nth "
        "  FROM (SELECT DISTINCT ON (a.kind, a.event_id, a.user_id) a.* FROM activities a "   # a person once
        f"       WHERE a.kind = ANY(%(kinds)s) AND {news_to('%(viewer)s')} "
        "        ORDER BY a.kind, a.event_id, a.user_id, a.created_at DESC, a.id DESC) p "
        "  WINDOW w AS (PARTITION BY p.kind, p.event_id)) g "
        "WHERE nth = 1 ORDER BY created_at DESC, id DESC LIMIT %(limit)s OFFSET %(offset)s",
        {"kinds": list(NOTIFIABLE), "viewer": viewer_id, "limit": limit, "offset": offset})


def record(c, kind: str, user_id: int, *, event_id=None, project_id=None, record_id=None) -> None:
    """Append one activity row inside the caller's tx. Never updated, but re-pointed
    when a guest merges into its account (auth._merge), and deleted with its subject
    (S-I5: ``retract``).

    The project is derived from the event when the caller has not already got it
    to hand, so no call site has to look it up just to fill in a column.
    """
    c.execute(
        "INSERT INTO activities(user_id, kind, event_id, project_id, record_id) "
        "VALUES (%s, %s, %s, "
        "        COALESCE(%s, (SELECT project_id FROM events WHERE id = %s)), %s)",
        (user_id, kind, event_id, project_id, event_id, record_id),
    )


def retract(c, kind: str, user_id: int, *, event_id: int) -> None:
    """Delete what an action that was taken back said, inside the caller's tx (S-I5):
    a cancelled RSVP's news leaves the feed, the person's page and the bell, which
    counts from this table."""
    c.execute(
        "DELETE FROM activities WHERE kind = %s AND user_id = %s AND event_id = %s",
        (kind, user_id, event_id),
    )


# ---- reads ------------------------------------------------------------------

def _rows(where: str, params: list, limit: int, offset: int) -> list[dict]:
    return db.query(
        f"SELECT a.* FROM activities a WHERE {where} "
        "ORDER BY a.created_at DESC, a.id DESC LIMIT %s OFFSET %s",
        params + [limit, offset],
    )


def by_user(user_id: int, viewer_id: int, limit: int, offset: int) -> list[dict]:
    """One person's activity, as seen by ``viewer_id`` (their page).

    A viewer they have blocked sees an empty stream -- not an error, not a
    "you are blocked" banner: it simply looks like there is nothing to see.
    """
    return _rows(f"a.user_id = %s AND {VISIBLE_TO}", [user_id, viewer_id], limit, offset)


def following(viewer_id: int, limit: int, offset: int, q: str | None = None) -> list[dict]:
    """Everything the people I follow have done. Never my own (S-I6).

    ``q`` matches the person or the project they did it at -- the home screen's
    search box stays put on every tab, so it has to mean something on this one.
    Applied AFTER the visibility rule, never instead of it: a filter must not
    become a hole.
    """
    where = (
        "a.user_id IN (SELECT followee_id FROM user_follows WHERE follower_id = %s) "
        f"AND {VISIBLE_TO}"
    )
    params = [viewer_id, viewer_id]
    if q:
        where += (
            " AND (EXISTS (SELECT 1 FROM users au WHERE au.id = a.user_id "
            "              AND au.display_name ILIKE %s)"
            "   OR EXISTS (SELECT 1 FROM projects ap WHERE ap.id = a.project_id "
            "              AND ap.title ILIKE %s))"
        )
        like = f"%{q}%"
        params += [like, like]
    return _rows(where, params, limit, offset)


def unread_count(viewer: dict) -> int:
    """The bell's lines with something new since I last opened it (S6, S23).

    Derived, never stored: no fan-out table to backfill, and the badge cannot
    disagree with the list it opens.
    """
    row = db.query_one(
        "SELECT COUNT(DISTINCT (a.kind, a.event_id)) AS c FROM activities a "
        f"WHERE a.kind = ANY(%(kinds)s) AND {news_to('%(viewer)s')} "
        "AND (%(seen)s::timestamptz IS NULL OR a.created_at > %(seen)s::timestamptz)",
        {"kinds": list(NOTIFIABLE), "viewer": viewer["id"], "seen": viewer["notifications_seen_at"]})
    return int(row["c"])


def cards(rows: list[dict], viewer_id: int) -> list[dict]:
    """activity_card[] for a set of rows, fully batched (no N+1).

    A ``logged`` activity embeds its whole record_card, so the Following feed
    shows the photo itself rather than a sentence about a photo.
    """
    if not rows:
        return []
    actors = {
        a["id"]: a
        for a in db.query(
            "SELECT id, display_name, email FROM users WHERE id = ANY(%s)",
            (list({r["user_id"] for r in rows}),),
        )
    }
    events = serializers.record_event_maps([r["event_id"] for r in rows])
    record_ids = [r["record_id"] for r in rows if r["record_id"] is not None]
    records = {}
    if record_ids:
        recs = db.query(
            "SELECT * FROM service_records WHERE id = ANY(%s) AND hidden = false",
            (record_ids,),
        )
        records = {r["id"]: c for r, c in zip(recs, serializers.record_cards(recs, viewer_id))}
    return [
        {
            "id": r["id"],
            "kind": r["kind"],
            "actor": {
                "id": actors[r["user_id"]]["id"],
                "display_name": actors[r["user_id"]]["display_name"],
                "is_guest": actors[r["user_id"]]["email"] is None,
            },
            "created_at": r["created_at"],
            "event": events.get(r["event_id"]),
            "record": records.get(r["record_id"]),
            "others": r.get("others", 0),
        }
        for r in rows
    ]
