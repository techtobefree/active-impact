"""News to whoever is coming (SOCIAL.md S20): an event moved or called off, in the bell and on
the phone. Derived from the event and their RSVP, like the bell's other sources; without it a
volunteer turns up to nobody.
"""
from __future__ import annotations

from app import db, push, serializers

# Who a change of an event is news to: whoever had said they were coming before it,
# the project's organizers, who make it, apart. ``r`` their RSVP, ``e`` its event.
_NEWS_AT = "COALESCE(e.called_off_at, GREATEST(e.starts_moved_at, e.place_moved_at))"
_NEWS = (
    f"FROM rsvps r JOIN events e ON e.id = r.event_id AND {_NEWS_AT} > r.created_at "
    "WHERE NOT EXISTS (SELECT 1 FROM project_leaders pl "
    "                  WHERE pl.project_id = e.project_id AND pl.user_id = r.user_id)"
)


def news_for(user_id: int, limit: int, offset: int) -> list[dict]:
    """My events moved or called off since I said I was coming, newest first, as
    notification cards (catalog.news_for's shape): one an event, its latest. Nobody is
    named: the card says what became of the event, and of a move, ``moved``: whether its
    time and its place became new since I said it, and when it was to start before."""
    rows = db.query(
        "SELECT e.id, e.location_text, e.expected_minutes, e.starts_was, "
        f"{_NEWS_AT} AS at, e.called_off_at IS NOT NULL AS off, "
        "COALESCE(e.starts_moved_at > r.created_at, false) AS new_time, "
        f"COALESCE(e.place_moved_at > r.created_at, false) AS new_place {_NEWS} "
        "AND r.user_id = %s ORDER BY at DESC, e.id DESC LIMIT %s OFFSET %s",
        (user_id, limit, offset))
    events = serializers.record_event_maps([r["id"] for r in rows])
    return [{"id": f"event-{r['id']}", "kind": "called_off" if r["off"] else "moved",
             "actor": None, "created_at": r["at"], "record": None,
             "event": {**events[r["id"]], "location_text": r["location_text"],
                       "expected_minutes": r["expected_minutes"]},
             "moved": None if r["off"] else {
                 "time": r["new_time"], "place": r["new_place"],
                 "was_starts_at": r["starts_was"] if r["new_time"] else None},
             "project": {"id": events[r["id"]]["project_id"], "title": events[r["id"]]["project_title"]},
             "item": None}
            for r in rows]


def unread_count(user: dict) -> int:
    """Those since I last opened the bell: the one watermark."""
    row = db.query_one(
        f"SELECT COUNT(*) AS c {_NEWS} AND r.user_id = %s "
        f"AND (%s::timestamptz IS NULL OR {_NEWS_AT} > %s::timestamptz)",
        (user["id"], user["notifications_seen_at"], user["notifications_seen_at"]))
    return int(row["c"])


def tell(event_id: int, body: str) -> int:
    """Buzz the phones of everyone this change is news to, after its commit (P5). How many
    people that is, whose bells have it, for the organizer's screen to say."""
    title = db.query_one("SELECT p.title FROM events e JOIN projects p ON p.id = e.project_id "
                         "WHERE e.id = %s", (event_id,))["title"]
    told = db.query(f"SELECT r.user_id {_NEWS} AND e.id = %s", (event_id,))
    for r in told:
        push.send_to(r["user_id"], {"title": title, "body": body, "url": f"#/events/{event_id}"})
    return len(told)
