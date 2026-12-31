"""Who made someone an organizer (SOCIAL.md S24).

project_leaders.added_by: whoever added them, so their bell and phone can say so. NULL on a
project's starter and on every organizer from before, who are told nothing. The bell reads
project_leaders already and 0029 wakes it on that table.

GUARDED like 0002-0030: a no-op on a fresh create_all database.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-31
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: Union[str, None] = "0030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if not _has_column("project_leaders", "added_by"):
        op.add_column("project_leaders", sa.Column(
            "added_by", sa.BigInteger, sa.ForeignKey("users.id", ondelete="SET NULL")))


def downgrade() -> None:
    if _has_column("project_leaders", "added_by"):
        op.drop_column("project_leaders", "added_by")
