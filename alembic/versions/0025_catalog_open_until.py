"""catalog_items.open_until: an offer open until a time its giver picks

After it nobody can claim it, as when its giver closes it (T6: their control is the listing,
bound by a time as by a quantity): the clock closes it, catalog.close_ended, run first in
every API request as tokens.auto_checkout is. NULL: open until closed, as every listing was.

GUARDED like 0002-0024: a no-op on a fresh create_all database.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-19
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: Union[str, None] = "0024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if _has_column("catalog_items", "open_until"):
        return
    op.add_column("catalog_items", sa.Column("open_until", sa.TIMESTAMP(timezone=True)))
    op.create_index("idx_catalog_open_until", "catalog_items", ["open_until"],
                    postgresql_where=sa.text("status = 'active' AND open_until IS NOT NULL"))


def downgrade() -> None:
    if _has_column("catalog_items", "open_until"):
        op.drop_index("idx_catalog_open_until", table_name="catalog_items")
        op.drop_column("catalog_items", "open_until")
