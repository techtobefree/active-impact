"""events.moved_at, events.called_off_at: whoever said they are coming is told (SOCIAL.md S20),
since a student who needs the hours otherwise turns up to nobody (human, 12-24): when the time
or place last changed, and when a close came before the start. Both NULL on every event made
before.

The bell's count reads rsvps, events and project_leaders from here on, so each wakes an open
page's stream (0022's rule): an event's news, everyone who said they are coming.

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


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if not _has_column("events", "moved_at"):
        op.add_column("events", sa.Column("moved_at", sa.TIMESTAMP(timezone=True)))
        op.add_column("events", sa.Column("called_off_at", sa.TIMESTAMP(timezone=True)))
    op.execute(
        "CREATE OR REPLACE FUNCTION notify_bell_going() RETURNS trigger AS $$ "
        "BEGIN "
        "  PERFORM pg_notify('bell', r.user_id::text) FROM rsvps r WHERE r.event_id = NEW.id; "
        "  RETURN NULL; "
        "END $$ LANGUAGE plpgsql"
    )
    for table, when, function in (
        ("events", "UPDATE OF moved_at, called_off_at", "notify_bell_going()"),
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
    op.execute("DROP FUNCTION IF EXISTS notify_bell_going()")
    if _has_column("events", "moved_at"):
        op.drop_column("events", "called_off_at")
        op.drop_column("events", "moved_at")
