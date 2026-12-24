"""News to whoever is coming (SOCIAL.md S20): an event moved or called off, in the bell and on
the phone. Derived from the event and their RSVP, like the bell's other sources; without it a
volunteer turns up to nobody.
"""
from __future__ import annotations

from app import db, push, serializers

# Who a change of an event is news to: whoever had said they were coming before it,
# the project's organizers, who make it, apart. ``r`` their RSVP, ``e`` its event.
_NEWS_AT = "COALESCE(e.called_off_at, e.moved_at)"
_NEWS = (
    f"FROM rsvps r JOIN events e ON e.id = r.event_id AND {_NEWS_AT} > r.created_at "
    "WHERE NOT EXISTS (SELECT 1 FROM project_leaders pl "
    "                  WHERE pl.project_id = e.project_id AND pl.user_id = r.user_id)"
)


def news_for(user_id: int, limit: int, offset: int) -> list[dict]:
    """My events moved or called off since I said I was coming, newest first, as
    notification cards (catalog.news_for's shape): one an event, its latest. Nobody is
    named: the card says what became of the event."""
    rows = db.query(
        f"SELECT e.id, e.location_text, {_NEWS_AT} AS at, e.called_off_at IS NOT NULL AS off {_NEWS} "
        "AND r.user_id = %s ORDER BY at DESC, e.id DESC LIMIT %s OFFSET %s",
        (user_id, limit, offset))
    events = serializers.record_event_maps([r["id"] for r in rows])
    return [{"id": f"event-{r['id']}", "kind": "called_off" if r["off"] else "moved",
             "actor": None, "created_at": r["at"], "record": None,
             "event": {**events[r["id"]], "location_text": r["location_text"]},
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


def tell(event_id: int, body: str) -> None:
    """Buzz the phones of everyone this change is news to, after its commit (P5)."""
    title = db.query_one("SELECT p.title FROM events e JOIN projects p ON p.id = e.project_id "
                         "WHERE e.id = %s", (event_id,))["title"]
    for r in db.query(f"SELECT r.user_id {_NEWS} AND e.id = %s", (event_id,)):
        push.send_to(r["user_id"], {"title": title, "body": body, "url": f"#/events/{event_id}"})
