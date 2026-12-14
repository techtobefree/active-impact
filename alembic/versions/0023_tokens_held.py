"""tokens wait for a leader's scan: participations.tokens_held

A check-out works the tokens out as ever, but mints them only when a leader of the event
has scanned the person (serializers.BACKED); otherwise they are held here, and a leader's
scan later releases them (tokens.release_held). tokens_awarded stays what was minted.
Existing rows: nothing is held, every one minted as it closed.

GUARDED like 0002-0021: a no-op on a fresh create_all database.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-14
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: Union[str, None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if _has_column("participations", "tokens_held"):
        return
    op.add_column("participations", sa.Column(
        "tokens_held", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.create_check_constraint("tokens_held_nonneg", "participations", "tokens_held >= 0")


def downgrade() -> None:
    if _has_column("participations", "tokens_held"):
        op.drop_constraint("tokens_held_nonneg", "participations", type_="check")
        op.drop_column("participations", "tokens_held")
