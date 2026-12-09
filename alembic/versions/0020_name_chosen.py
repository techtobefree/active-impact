"""a guest's made-up name is not one they chose (F8)

A guest starts with a name the app made up for it (auth._new_handle). The first
time it does something others will see as its own, the app says that name and asks
for theirs, once (public/name.js). users.name_chosen records the answer: false only
for a guest still under its made-up name, true once a name is put through PATCH
/me, even the made-up one kept.

Existing rows: an account chose its name when it registered; a guest has chosen
one when its name is no longer one the app could have made up.

GUARDED like 0002-0019: a no-op on a fresh create_all database.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: Union[str, None] = "0019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    from app.auth import _HANDLE_ADJECTIVES, _HANDLE_ANIMALS

    if _has_column("users", "name_chosen"):
        return
    op.add_column("users", sa.Column(
        "name_chosen", sa.Boolean(), server_default=sa.text("true"), nullable=False))
    made_up = [f"{a} {b}" for a in _HANDLE_ADJECTIVES for b in _HANDLE_ANIMALS]
    op.get_bind().execute(
        sa.text("UPDATE users SET name_chosen = false "
                "WHERE email IS NULL AND display_name = ANY(:made_up)"),
        {"made_up": made_up},
    )


def downgrade() -> None:
    if _has_column("users", "name_chosen"):
        op.drop_column("users", "name_chosen")
