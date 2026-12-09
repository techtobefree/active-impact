"""the bell says when it may have changed (G7)

An open page's stream (GET /api/me/stream) sends its person's bell count each time
it changes, and nothing between. A trigger on each table the count reads NOTIFYs
channel 'bell' with the id of each person whose count the row could move:
activities, the actor's followers (before and after: a guest's merge re-points
one); catalog_claims, the offer's poster; and on every table, each person the row
names. They wake wide and filter nothing: the stream counts, and sends only a
count that differs from the last it sent, so the bell's rules live in the count
alone. tests/test_bell_live.py fails when the count reads a table none of these
wake. Postgres delivers each at commit, repeats within one folded.

Idempotent (CREATE OR REPLACE, DROP ... IF EXISTS), as 0018 is.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0022"
down_revision: Union[str, None] = "0021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# table -> (function, its arguments): the people its rows name, by column.
TRIGGERS = {
    "users": ("notify_bell", "'id'"),
    "sessions": ("notify_bell", "'user_id'"),
    "user_follows": ("notify_bell", "'follower_id', 'followee_id'"),
    "blocks": ("notify_bell", "'blocker_id', 'blocked_id'"),
    "invites": ("notify_bell", "'invitee_id', 'inviter_id'"),
    "catalog_items": ("notify_bell", "'poster_id'"),
    "catalog_claims": ("notify_bell_poster", ""),
    "activities": ("notify_bell_followers", ""),
}


def upgrade() -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION notify_bell() RETURNS trigger AS $$ "
        "DECLARE col text; who text; "
        "BEGIN "
        "  FOREACH col IN ARRAY TG_ARGV LOOP "
        "    IF TG_OP <> 'INSERT' THEN who := to_jsonb(OLD) ->> col; "
        "      IF who IS NOT NULL THEN PERFORM pg_notify('bell', who); END IF; END IF; "
        "    IF TG_OP <> 'DELETE' THEN who := to_jsonb(NEW) ->> col; "
        "      IF who IS NOT NULL THEN PERFORM pg_notify('bell', who); END IF; END IF; "
        "  END LOOP; "
        "  RETURN NULL; "
        "END $$ LANGUAGE plpgsql"
    )
    op.execute(
        "CREATE OR REPLACE FUNCTION notify_bell_followers() RETURNS trigger AS $$ "
        "BEGIN "
        "  PERFORM pg_notify('bell', f.follower_id::text) FROM user_follows f "
        "   WHERE f.followee_id IN (NEW.user_id, OLD.user_id); "
        "  RETURN NULL; "
        "END $$ LANGUAGE plpgsql"
    )
    op.execute(
        "CREATE OR REPLACE FUNCTION notify_bell_poster() RETURNS trigger AS $$ "
        "BEGIN "
        "  PERFORM pg_notify('bell', i.poster_id::text) FROM catalog_items i "
        "   WHERE i.id IN (NEW.item_id, OLD.item_id); "
        "  PERFORM pg_notify('bell', COALESCE(NEW.claimant_id, OLD.claimant_id)::text); "
        "  RETURN NULL; "
        "END $$ LANGUAGE plpgsql"
    )
    for table, (function, args) in TRIGGERS.items():
        op.execute(f"DROP TRIGGER IF EXISTS {table}_notify_bell ON {table}")
        op.execute(
            f"CREATE TRIGGER {table}_notify_bell "
            f"AFTER INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}({args})"
        )


def downgrade() -> None:
    for table in TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_notify_bell ON {table}")
    for function in ("notify_bell", "notify_bell_followers", "notify_bell_poster"):
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
