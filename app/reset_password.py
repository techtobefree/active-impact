"""A forgotten password, reset by hand: its owner wrote to hello@sidekick.center from their
account's address, as the failed sign-in asks. On the server:

    docker compose -f docker-compose.prod.yml exec -T app python -m app.reset_password <email>

Prints the new password, which goes in a reply to the account's own address and nowhere
else (whoever wrote may not be who they say). Signs the account out everywhere.
"""
from __future__ import annotations

import secrets
import sys

from app import audit, db
from app.auth import _hash_password


def reset(email: str) -> str | None:
    """The account's new password, or None where no account has this email."""
    password = secrets.token_urlsafe(9)
    with db.tx() as c:
        user = c.execute("UPDATE users SET password_hash = %s WHERE lower(email) = %s RETURNING id",
                         (_hash_password(password), email.strip().lower())).fetchone()
        if not user:
            return None
        c.execute("DELETE FROM sessions WHERE user_id = %s", (user["id"],))
        audit.log(c, "password_reset", subject_user_id=user["id"])
    return password


if __name__ == "__main__":
    new = reset(sys.argv[1]) if len(sys.argv) == 2 else None
    if new is None:
        sys.exit("no account has that email (usage: python -m app.reset_password <email>)")
    print(new)
