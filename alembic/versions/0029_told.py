"""The news an event's own rows are to people (SOCIAL.md S20, S21).

events.starts_moved_at, starts_was, place_moved_at, called_off_at: whoever said they are coming
is told, since a student who needs the hours otherwise turns up to nobody (human, 12-24): when
the start last changed and what it was, when the place last changed, and when a close came
before the start. All NULL on every event made before. And whoever leads an event hears who
said they are coming, from the rsvp's activity row.

The bell's count reads rsvps, events and project_leaders from here on, so each wakes an open
page's stream (0022's rule): an event's news, everyone who said they are coming; an activity,
whoever leads its event too.

GUARDED like 0002-0028: the columns are a no-op on a fresh create_all database, and the
triggers are idempotent.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: Union[str, None] = "0028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = ("starts_moved_at", "starts_was", "place_moved_at", "called_off_at")


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    for column in _COLUMNS:
        if not _has_column("events", column):
            op.add_column("events", sa.Column(column, sa.TIMESTAMP(timezone=True)))
    op.execute(
        "CREATE OR REPLACE FUNCTION notify_bell_going() RETURNS trigger AS $$ "
        "BEGIN "
        "  PERFORM pg_notify('bell', r.user_id::text) FROM rsvps r WHERE r.event_id = NEW.id; "
        "  RETURN NULL; "
        "END $$ LANGUAGE plpgsql"
    )
    op.execute(
        "CREATE OR REPLACE FUNCTION notify_bell_leaders() RETURNS trigger AS $$ "
        "BEGIN "
        "  PERFORM pg_notify('bell', pl.user_id::text) FROM events e "
        "    JOIN project_leaders pl ON pl.project_id = e.project_id "
        "   WHERE e.id IN (NEW.event_id, OLD.event_id); "
        "  PERFORM pg_notify('bell', r.user_id::text) FROM rsvps r "
        "   WHERE r.event_id IN (NEW.event_id, OLD.event_id) AND r.is_leader; "
        "  RETURN NULL; "
        "END $$ LANGUAGE plpgsql"
    )
    op.execute("DROP TRIGGER IF EXISTS activities_notify_bell_leaders ON activities")
    op.execute(
        "CREATE TRIGGER activities_notify_bell_leaders AFTER INSERT OR UPDATE OR DELETE "
        "ON activities FOR EACH ROW EXECUTE FUNCTION notify_bell_leaders()"
    )
    for table, when, function in (
        ("events", "UPDATE OF starts_moved_at, place_moved_at, called_off_at", "notify_bell_going()"),
        ("rsvps", "INSERT OR UPDATE OR DELETE", "notify_bell('user_id')"),
        ("project_leaders", "INSERT OR UPDATE OR DELETE", "notify_bell('user_id')"),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_notify_bell ON {table}")
        op.execute(
            f"CREATE TRIGGER {table}_notify_bell AFTER {when} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}"
        )


def downgrade() -> None:
    for table in ("events", "rsvps", "project_leaders"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_notify_bell ON {table}")
    op.execute("DROP TRIGGER IF EXISTS activities_notify_bell_leaders ON activities")
    op.execute("DROP FUNCTION IF EXISTS notify_bell_going()")
    op.execute("DROP FUNCTION IF EXISTS notify_bell_leaders()")
    for column in _COLUMNS:
        if _has_column("events", column):
            op.drop_column("events", column)
