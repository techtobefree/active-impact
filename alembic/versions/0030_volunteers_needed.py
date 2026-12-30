"""events.volunteers_needed: how many volunteers the organizer said this one needs, shown beside
who is going ("3 of 12 going"). NULL: not said, as on every event made before. No cap.

GUARDED like 0002-0029: a no-op on a fresh create_all database.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: Union[str, None] = "0029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if _has_column("events", "volunteers_needed"):
        return
    op.add_column("events", sa.Column("volunteers_needed", sa.SmallInteger))
    op.create_check_constraint("volunteers_needed_a_count", "events",
                               "volunteers_needed BETWEEN 1 AND 9999")


def downgrade() -> None:
    if _has_column("events", "volunteers_needed"):
        op.drop_column("events", "volunteers_needed")
