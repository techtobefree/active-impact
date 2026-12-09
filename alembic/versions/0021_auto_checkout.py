"""a check-in its person forgot is checked out by the app, at the planned end (G2)

participations.auto_checked_out: true when the app checked this one out because it
was still open once its event had run to the mint cap (tokens.auto_checkout), so the
person's screen and the leader's roster can say it closed at the planned end and
nobody tapped. Existing rows: every one was checked out by a person.

GUARDED like 0002-0020: a no-op on a fresh create_all database.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: Union[str, None] = "0020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if _has_column("participations", "auto_checked_out"):
        return
    op.add_column("participations", sa.Column(
        "auto_checked_out", sa.Boolean(), server_default=sa.text("false"), nullable=False))


def downgrade() -> None:
    if _has_column("participations", "auto_checked_out"):
        op.drop_column("participations", "auto_checked_out")
