"""logged_hours: a reflection, a contact she may not have, and the bell told when it is confirmed

What students who must prove service hours complain of in what their schools use (human's walk
as a junior with NHS hours, 12-20): some schools take hours only with a reflection
(logged_hours.reflection, hers, NULL when none); beside a supervisor on shift whose number she
does not have, she shows them the link's code, so supervisor_contact may be NULL; and her bell
counts her hours confirmed, so the bell's trigger (0022's notify_bell) wakes on logged_hours.

The columns GUARDED like 0002-0027 (a no-op on a fresh create_all database); the trigger
idempotent, as 0022's are, so a fresh database has it too.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: Union[str, None] = "0027"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if not _has_column("logged_hours", "reflection"):
        op.add_column("logged_hours", sa.Column("reflection", sa.Text))
        op.alter_column("logged_hours", "supervisor_contact", nullable=True)
    op.execute("DROP TRIGGER IF EXISTS logged_hours_notify_bell ON logged_hours")
    op.execute("CREATE TRIGGER logged_hours_notify_bell AFTER INSERT OR UPDATE OR DELETE "
               "ON logged_hours FOR EACH ROW EXECUTE FUNCTION notify_bell('user_id')")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS logged_hours_notify_bell ON logged_hours")
    if _has_column("logged_hours", "reflection"):
        op.drop_column("logged_hours", "reflection")
        op.execute("UPDATE logged_hours SET supervisor_contact = '' WHERE supervisor_contact IS NULL")
        op.alter_column("logged_hours", "supervisor_contact", nullable=False)
