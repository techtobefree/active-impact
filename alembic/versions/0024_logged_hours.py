"""logged_hours: hours served anywhere, confirmed by the supervisor's tap

Service at a place no event of ours is, logged by the person and confirmed from a link by
their supervisor there, with no account (DOMAIN.md § Logged hours). No tokens.

GUARDED like 0002-0023: a no-op on a fresh create_all database.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-19
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: Union[str, None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.TIMESTAMP(timezone=True)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("logged_hours"):
        return
    op.create_table(
        "logged_hours",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("served_on", sa.Date(), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.Column("organization", sa.Text(), nullable=False),
        sa.Column("what", sa.Text(), nullable=False),
        sa.Column("supervisor", sa.Text(), nullable=False),
        sa.Column("supervisor_contact", sa.Text(), nullable=False),
        sa.Column("confirm_token", sa.Text(), nullable=False),
        sa.Column("confirmed_at", TS, nullable=True),
        sa.Column("confirmer_name", sa.Text(), nullable=True),
        sa.Column("confirmer_title", sa.Text(), nullable=True),
        sa.Column("confirmer_organization", sa.Text(), nullable=True),
        sa.Column("confirmer_phone", sa.Text(), nullable=True),
        sa.Column("confirmer_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("minutes BETWEEN 1 AND 1440", name="ck_logged_hours_minutes_in_a_day"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"],
                                name="fk_logged_hours_user_id_users", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["confirmer_user_id"], ["users.id"],
                                name="fk_logged_hours_confirmer_user_id_users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_logged_hours"),
        sa.UniqueConstraint("confirm_token", name="uq_logged_hours_confirm_token"),
    )
    op.create_index("idx_logged_hours_user", "logged_hours", ["user_id", sa.text("served_on DESC")])


def downgrade() -> None:
    if _has_table("logged_hours"):
        op.drop_table("logged_hours")
