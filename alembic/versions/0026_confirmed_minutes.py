"""logged_hours.confirmed_minutes: the hours the supervisor confirmed, which may be fewer or more
than the person logged (human's walk as Linda, 12-20: confirm or silence were her only answers)

The person's own number stays in minutes, as they typed it; NULL until confirmed. A row
confirmed before this is backfilled with its logged minutes, the only number it was confirmed as.

GUARDED like 0002-0025: a no-op on a fresh create_all database.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: Union[str, None] = "0025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if _has_column("logged_hours", "confirmed_minutes"):
        return
    op.add_column("logged_hours", sa.Column("confirmed_minutes", sa.Integer))
    op.create_check_constraint("confirmed_minutes_in_a_day", "logged_hours",
                               "confirmed_minutes BETWEEN 1 AND 1440")
    op.execute("UPDATE logged_hours SET confirmed_minutes = minutes WHERE confirmed_at IS NOT NULL")


def downgrade() -> None:
    if _has_column("logged_hours", "confirmed_minutes"):
        op.drop_column("logged_hours", "confirmed_minutes")
