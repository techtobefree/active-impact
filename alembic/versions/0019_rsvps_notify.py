"""an RSVP, made or taken back, tells the lead screen too (F5)

The lead screen's Who's coming redraws when the roster stream wakes (0018, which
NOTIFYs on participations). An RSVP made or taken back changes Who's coming, so
rsvps NOTIFYs the same channel with the same function.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0019"
down_revision: Union[str, None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS rsvps_notify_roster ON rsvps")
    op.execute(
        "CREATE TRIGGER rsvps_notify_roster "
        "AFTER INSERT OR UPDATE OR DELETE ON rsvps "
        "FOR EACH ROW EXECUTE FUNCTION notify_roster()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS rsvps_notify_roster ON rsvps")
