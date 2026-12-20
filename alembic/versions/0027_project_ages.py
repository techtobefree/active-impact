"""projects.min_age, projects.adult_under: who can come, as every listing a parent or teen meets
leads with it (human's MLK Day walk, 12-20): the youngest age, and the age under which a
volunteer comes with an adult. Both NULL on every project made before: its organizer never said.

GUARDED like 0002-0026: a no-op on a fresh create_all database.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: Union[str, None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if _has_column("projects", "min_age"):
        return
    op.add_column("projects", sa.Column("min_age", sa.SmallInteger))
    op.add_column("projects", sa.Column("adult_under", sa.SmallInteger))
    op.create_check_constraint("min_age_an_age", "projects", "min_age BETWEEN 1 AND 99")
    op.create_check_constraint("adult_under_above_min_age", "projects",
                               "adult_under BETWEEN 2 AND 99 AND adult_under > COALESCE(min_age, 0)")


def downgrade() -> None:
    if _has_column("projects", "min_age"):
        op.drop_column("projects", "adult_under")
        op.drop_column("projects", "min_age")
