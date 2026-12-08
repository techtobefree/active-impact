"""the roster says when it changes (F4)

A trigger on participations NOTIFYs channel 'roster' with the event id on every
insert, update or delete: a check-in, a check-out, a scan's upgrade, a close, a
guest's merge, whichever path made it. Postgres delivers it when the transaction
commits and folds repeats within one, so closing an event is one notice.
app/live.py listens and tells the lead screens open on that event.

Idempotent (CREATE OR REPLACE, DROP ... IF EXISTS), so it runs as-is on a fresh
database after 0001's create_all.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0018"
down_revision: Union[str, None] = "0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION notify_roster() RETURNS trigger AS $$ "
        "BEGIN "
        "  PERFORM pg_notify('roster', COALESCE(NEW.event_id, OLD.event_id)::text); "
        "  RETURN NULL; "
        "END $$ LANGUAGE plpgsql"
    )
    op.execute("DROP TRIGGER IF EXISTS participations_notify_roster ON participations")
    op.execute(
        "CREATE TRIGGER participations_notify_roster "
        "AFTER INSERT OR UPDATE OR DELETE ON participations "
        "FOR EACH ROW EXECUTE FUNCTION notify_roster()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS participations_notify_roster ON participations")
    op.execute("DROP FUNCTION IF EXISTS notify_roster()")
