"""Impact-token ledger -- the sacred core.

This module is the ONLY code permitted to write token_entries or users.balance
(invariant I2). Every movement goes through mint(), transfer() or burn(), each
called inside a db.tx() so the ledger row and the balance update commit together.

The token has exactly two doors: it is minted for service and burned on
redemption (TOKEN_ONCHAIN.md T1). transfer() is not a door -- a tip hands one
between people without changing how many exist.

See docs/design/DOMAIN.md § Token accounting.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator, model_validator

from app import audit, db, serializers
from app.auth import current_user
from app.deps import Page, api_error, pagination

router = APIRouter()
log = logging.getLogger(__name__)

TOKENS_PER_HOUR = 1
# The mint cap: a check-in is credited at most this many times its event's planned
# minutes (D7). Once the event has run that long a check-in can earn no more, so
# auto-checkout closes the ones still open then (D6b).
MINT_CAP = 2


class InsufficientBalance(Exception):
    """Raised by transfer()/burn() when the payer cannot cover the amount (-> 409)."""


# ---- checkout math (half-up integers; NEVER Python round(), which is banker's) ----

def elapsed_minutes(seconds: float) -> int:
    """Whole minutes elapsed, rounded half-up."""
    return (int(seconds) + 30) // 60


def tokens_for(minutes: int, expected_minutes: int) -> int:
    """Tokens for a participation: nearest hour half-up, capped at MINT_CAP x expected."""
    credited = min(minutes, MINT_CAP * expected_minutes)
    return ((credited + 30) // 60) * TOKENS_PER_HOUR


# ---- ledger primitives (the only writers of token_entries / users.balance) ----

def mint(c, to_user_id: int, amount: int, participation_id: int | None = None,
         note: str | None = None) -> dict:
    """System -> user (kind 'earn'). Caller ensures amount > 0."""
    c.execute("UPDATE users SET balance = balance + %s WHERE id = %s", (amount, to_user_id))
    return c.execute(
        "INSERT INTO token_entries(from_user_id, to_user_id, amount, kind, participation_id, note) "
        "VALUES (NULL, %s, %s, 'earn', %s, %s) RETURNING *",
        (to_user_id, amount, participation_id, note),
    ).fetchone()


def _debit(c, from_user_id: int, amount: int) -> None:
    """Take tokens off a balance, or refuse. The guard is the WHERE clause: only
    the statement that matches a row has taken anything, so two concurrent
    spenders of the same last token cannot both win."""
    debited = c.execute(
        "UPDATE users SET balance = balance - %s WHERE id = %s AND balance >= %s RETURNING id",
        (amount, from_user_id, amount),
    ).fetchone()
    if not debited:
        raise InsufficientBalance()


def transfer(c, from_user_id: int, to_user_id: int, amount: int, kind: str,
             claim_id: int | None = None, catalog_item_id: int | None = None,
             note: str | None = None) -> dict:
    """user -> user (kind 'tip'). Supply is unchanged; it just changes hands.

    ('spend' remains readable in old rows: before T12, redeeming an offer paid
    the poster. It burns now, so nothing writes that kind any more.)
    """
    _debit(c, from_user_id, amount)
    c.execute("UPDATE users SET balance = balance + %s WHERE id = %s", (amount, to_user_id))
    return c.execute(
        "INSERT INTO token_entries(from_user_id, to_user_id, amount, kind, claim_id, catalog_item_id, note) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
        (from_user_id, to_user_id, amount, kind, claim_id, catalog_item_id, note),
    ).fetchone()


def burn(c, from_user_id: int, amount: int, claim_id: int | None = None,
         catalog_item_id: int | None = None, note: str | None = None) -> dict:
    """user -> nobody (kind 'burn'). The tokens stop existing (T12).

    Deliberately NOT transfer(to_user_id=poster): the poster is credited with the
    deed, never the tokens (T4). Paying them would recycle the token and let one
    hour of service be honoured twice -- and then outstanding supply would no
    longer mean "service done, not yet honoured", which is the only thing it is
    for. There is no credit half of this function, and there must never be one.
    """
    _debit(c, from_user_id, amount)
    return c.execute(
        "INSERT INTO token_entries(from_user_id, to_user_id, amount, kind, claim_id, catalog_item_id, note) "
        "VALUES (%s, NULL, %s, 'burn', %s, %s, %s) RETURNING *",
        (from_user_id, amount, claim_id, catalog_item_id, note),
    ).fetchone()


def merge(c, guest_id: int, account_id: int) -> None:
    """A guest turns out to be this account (auth.convert's MERGE): its entries
    become the account's, and so does its balance.

    The one write to token_entries that is not an append (I2): no amount, kind or
    row changes, only whose they are, because the two were one person all along.
    The balance moves with them, so I1 holds for the account: its in minus out,
    over both sets of entries, is the two balances added.
    """
    ids = {"g": guest_id, "a": account_id}
    c.execute("UPDATE token_entries SET from_user_id = %(a)s WHERE from_user_id = %(g)s", ids)
    c.execute("UPDATE token_entries SET to_user_id = %(a)s WHERE to_user_id = %(g)s", ids)
    c.execute("UPDATE users SET balance = balance + "
              "(SELECT balance FROM users WHERE id = %(g)s) WHERE id = %(a)s", ids)
    c.execute("UPDATE users SET balance = 0 WHERE id = %(g)s", ids)


def do_checkout(c, participation: dict, actor_user_id: int | None = None,
                at=None) -> dict | None:
    """Close an OPEN participation and mint its tokens, in the caller's tx.

    ``participation`` must carry: id, checked_in_at, expected_minutes,
    event_id, project_id (expected_minutes/event_id come from the participation's
    event; project_id is the event's project -- callers join to supply them).
    ``actor_user_id`` is who performed the checkout (self, or a leader/closer).
    ``at`` is when the time ran to, for the app's check-out only (auto_checkout's and
    check_out_elsewhere's: the event's planned end, which marks the row auto_checked_out);
    a person's check-out runs to now.
    Returns the updated row, or None if it was already checked out by a racing
    request (the guarded UPDATE matched no row). Used by the checkout endpoint,
    event close and auto_checkout.

    On the REAL transition (and only then) appends a 'check_out' row to the audit
    log in the same tx -- never on the already-checked-out (None) path.
    """
    out_at = at or c.execute("SELECT now() AS now").fetchone()["now"]
    seconds = (out_at - participation["checked_in_at"]).total_seconds()
    minutes = elapsed_minutes(seconds)
    # Rounded on the person's time at the event, not on each check-in: one leader's scan backs
    # them all, and in and out every half hour paid a token each. This one is due what the total
    # earns, less what the earlier ones were given.
    before = c.execute(
        "SELECT COALESCE(SUM(minutes), 0)::int AS minutes, "
        "       COALESCE(SUM(tokens_awarded + tokens_held), 0)::int AS tokens "
        "FROM participations WHERE event_id = %s AND user_id = %s AND id <> %s "
        "AND checked_out_at IS NOT NULL",
        (participation["event_id"], participation["user_id"], participation["id"]),
    ).fetchone()
    tokens = max(0, tokens_for(before["minutes"] + minutes, participation["expected_minutes"])
                 - before["tokens"])
    # Atomic transition: only the request that flips checked_out_at from NULL
    # mints. Without the `AND checked_out_at IS NULL` guard, a double-tap,
    # self-vs-leader, checkout-vs-close or any of them vs auto_checkout race would
    # each mint again for one participation (free money; violates I4 / "tokens set
    # once at checkout").
    row = c.execute(
        "UPDATE participations SET checked_out_at = %s, minutes = %s, tokens_awarded = 0, "
        "tokens_held = %s, auto_checked_out = %s WHERE id = %s AND checked_out_at IS NULL "
        "RETURNING *",
        (out_at, minutes, tokens, at is not None, participation["id"]),
    ).fetchone()
    if row is None:
        return None  # already checked out by a concurrent request
    # The tokens are held first and released at once when a leader's sighting backs the person
    # (release_held), which mints them to whose check-in it is as it closes (row), not as the
    # caller read it: a guest who signed in meanwhile made it the account's (auth._merge).
    # A leader's scan whose transaction overlaps this check-out sees neither side's uncommitted
    # row, so the tokens may stay held until a leader scans the person again (the person sees
    # "tokens wait for a leader to scan your code"); the guard lets only one release mint.
    if tokens > 0:
        release_held(c, row["event_id"], [row["user_id"]], audited=False)
        row = c.execute("SELECT * FROM participations WHERE id = %s", (row["id"],)).fetchone()
    # Audit the real transition ONLY (never on the None path). A 0-minute /
    # 0-token checkout still logs -- the row records that it happened. Carries the
    # occurrence (event_id) and its project (project_id) for later reporting.
    audit.log(
        c, "check_out", actor_user_id=actor_user_id, subject_user_id=row["user_id"],
        project_id=participation["project_id"], event_id=participation["event_id"],
        participation_id=row["id"], minutes=minutes, tokens=row["tokens_awarded"],
    )
    return row


def release_held(c, event_id: int, user_ids: list[int], actor_user_id: int | None = None,
                 audited: bool = True) -> list[dict]:
    """Mint the tokens held on these people's CLOSED check-ins at this event that a leader's
    sighting now backs (serializers.BACKED), in the caller's tx. Each is moved from held to
    awarded by a guarded UPDATE (``tokens_held > 0``), so a repeated scan, or a check-out
    racing a scan, mints it once. Returns the rows it released, each audited as a
    'token_release' like a check-out's mint (``audited`` false for do_checkout, whose own
    'check_out' row says it). An open check-in needs nothing: it mints at
    check-out, backed by then."""
    released = c.execute(
        "UPDATE participations p SET tokens_awarded = p.tokens_held, tokens_held = 0 "
        "FROM events e WHERE e.id = p.event_id AND p.event_id = %s AND p.user_id = ANY(%s) "
        f"AND p.checked_out_at IS NOT NULL AND p.tokens_held > 0 AND {serializers.BACKED} "
        "RETURNING p.*, e.project_id",
        (event_id, user_ids),
    ).fetchall()
    for row in released:
        mint(c, row["user_id"], row["tokens_awarded"], participation_id=row["id"])
        if audited:
            audit.log(
                c, "token_release", actor_user_id=actor_user_id, subject_user_id=row["user_id"],
                project_id=row["project_id"], event_id=event_id, participation_id=row["id"],
                minutes=row["minutes"], tokens=row["tokens_awarded"],
            )
    return released


# The open check-ins and when each would run to untapped: the planned end, or the check-in
# if that came later (an event moved earlier), so it is never negative.
_OPEN = (
    "SELECT p.id, p.user_id, p.checked_in_at, p.event_id, e.project_id, e.expected_minutes, pr.title, "
    f"       GREATEST(p.checked_in_at, {serializers.PLANNED_END}) AS ends_at, "
    "       now() AS now "
    "FROM participations p JOIN events e ON e.id = p.event_id JOIN projects pr ON pr.id = e.project_id "
    "WHERE p.checked_out_at IS NULL "
)


def check_out_elsewhere(c, user_id: int, event_id: int) -> list[dict]:
    """One check-in open at a time, as a time clock has it: checking in at this event
    checks the person out of any other they are still checked in at, in the caller's tx.
    Nobody is at two events at once. It proves they left, not when: before that event's
    planned end, as of now, as their own tap there would; after it, they forgot, so the
    planned end, the app's, as auto_checkout's. Returns each it closed as an event's
    my_checkouts gives it, with its title, for the check-in to say (G2: the app says so
    where it acts on someone's hours)."""
    # One of this person's check-ins at a time: two sent at once each read no other open and put
    # in its own. An advisory lock, not their users row, which a check-out locks after its
    # participation (mint): locked first here, the two would deadlock.
    c.execute("SELECT pg_advisory_xact_lock(hashtext('check-in'), %s)", (user_id,))
    closed = []
    for part in c.execute(_OPEN + "AND p.user_id = %s AND p.event_id <> %s ORDER BY p.id",
                          (user_id, event_id)).fetchall():
        if part["now"] < part["ends_at"]:
            row = do_checkout(c, part, actor_user_id=user_id)
        else:
            row = do_checkout(c, part, at=part["ends_at"])
        if row:
            closed.append({k: row[k] for k in ("id", "event_id", "checked_out_at", "minutes",
                                               "tokens_awarded", "tokens_held", "auto_checked_out")}
                          | {"title": part["title"]})
    return closed


def auto_checkout() -> None:
    """Check out every check-in still open once its event has run to MINT_CAP times its
    planned time, when it can earn no more (OVERVIEW.md D6b): what a person who forgot
    to tap Check out, under a leader who never closed, would otherwise be for ever.
    Nobody tapped, so it is credited to the planned end (starts_at + expected_minutes),
    the best known; until the cap a person's own tap counts to the tap, as ever.

    Runs first in every API request (app/main.py), so whatever a request reads is
    already past it, and the clock is the database's now(): no timer, nothing for a
    client to poll, and a sim world's jumps (sim/world advance) hold. A leader who
    makes the event longer moves both the planned end and the cap. One query over the
    open check-ins (idx_participations_open), the people at an event right now; each
    found is closed in its own tx by do_checkout, which mints it once against any
    racing tap, close or other request. Its time runs to ends_at (_OPEN); actor: nobody,
    the app.

    It never takes the request down with it: a check-in that fails to close (its tx
    rolled back, nothing half-done) is logged and left open, the others still close,
    and the request goes on, so one odd row cannot make every request, sign-in
    included, answer 500. The cap is an interval times MINT_CAP, not minutes times it,
    so the longest event an int holds cannot overflow the query for everyone.
    """
    try:
        overdue = db.query(
            _OPEN + "AND now() > e.starts_at + make_interval(mins => e.expected_minutes) * %s "
            "ORDER BY p.id",
            (MINT_CAP,),
        )
    except Exception:
        log.exception("auto-checkout could not look for forgotten check-ins")
        return
    for part in overdue:
        try:
            with db.tx() as c:
                do_checkout(c, part, at=part["ends_at"])
        except Exception:
            log.exception("auto-checkout could not check out participation %s", part["id"])


# ---- API ----

def entry_out(entry: dict, me_id: int) -> dict:
    """Ledger row from a viewer's perspective (direction + resolved counterparty),
    with what it was for: the event an earning was at and its minutes, or the
    catalog item a burn or a tip was for (``entries``).

    A burn falls out correctly without a special case: no recipient means it is
    never "in", and the counterparty resolves to null because there genuinely
    isn't one. The client names the item instead.
    """
    direction = "in" if entry["to_user_id"] == me_id else "out"
    other = entry["from_user_id"] if direction == "in" else entry["to_user_id"]
    return {
        "id": entry["id"],
        "amount": entry["amount"],
        "kind": entry["kind"],
        "direction": direction,
        "note": entry["note"],
        "created_at": entry["created_at"],
        "counterparty": serializers.user_brief(other),
        "participation_id": entry["participation_id"],
        "catalog_item_id": entry["catalog_item_id"],
        "claim_id": entry["claim_id"],
        "event": ({"id": entry["event_id"], "project_title": entry["project_title"]}
                  if entry["event_id"] is not None else None),
        "minutes": entry["minutes"],
        "item": ({"id": entry["catalog_item_id"], "title": entry["item_title"]}
                 if entry["item_title"] is not None else None),
        "sender_blocked": entry["sender_blocked"] if direction == "in" else None,
    }


def entries(where: str, params: tuple, page: Page | None = None) -> list[dict]:
    """Ledger rows, newest first, each joined to what it was for (entry_out).

    ``sender_blocked`` is set on a tip whose note is from someone who does not follow
    its receiver: whether the receiver has blocked them, the Block that Wallet puts
    on that row (a follower is blocked from the followers list). Null on the rest."""
    limit = " LIMIT %s OFFSET %s" if page else ""
    return db.query(
        "SELECT t.*, pa.event_id, pa.minutes, pr.title AS project_title, ci.title AS item_title, "
        "       CASE WHEN t.kind = 'tip' AND btrim(t.note) <> '' AND NOT EXISTS (SELECT 1 FROM user_follows f "
        "                 WHERE f.follower_id = t.from_user_id AND f.followee_id = t.to_user_id) "
        "            THEN EXISTS (SELECT 1 FROM blocks b "
        "                 WHERE b.blocker_id = t.to_user_id AND b.blocked_id = t.from_user_id) "
        "       END AS sender_blocked "
        "FROM token_entries t "
        "LEFT JOIN participations pa ON pa.id = t.participation_id "
        "LEFT JOIN events e ON e.id = pa.event_id "
        "LEFT JOIN projects pr ON pr.id = e.project_id "
        "LEFT JOIN catalog_items ci ON ci.id = t.catalog_item_id "
        f"WHERE {where} ORDER BY t.id DESC{limit}",
        params + ((page.limit, page.offset) if page else ()),
    )


class TipIn(BaseModel):
    """Recipient is EITHER a user id (profile/need-page buttons) OR an email
    (the wallet free-form field) -- exactly one. Responses never echo the email."""
    to_user_id: int | None = None
    to_email: str | None = None
    amount: int = Field(ge=1)
    note: str | None = None
    catalog_item_id: int | None = None

    @field_validator("to_email")
    @classmethod
    def _norm(cls, v: str | None) -> str | None:
        return v.strip().lower() if v is not None else None

    @field_validator("note")
    @classmethod
    def _note_len(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 10000:
            raise ValueError("note too long")
        return v

    @model_validator(mode="after")
    def _exactly_one_recipient(self):
        if (self.to_user_id is None) == (self.to_email is None):
            raise ValueError("exactly one of to_user_id or to_email is required")
        return self


@router.get("/tokens/ledger")
def ledger(page: Page = Depends(pagination), user: dict = Depends(current_user)):
    rows = entries("t.from_user_id = %s OR t.to_user_id = %s", (user["id"], user["id"]), page)
    return [entry_out(e, user["id"]) for e in rows]


@router.post("/tokens/tip", status_code=201)
def tip(body: TipIn, user: dict = Depends(current_user)):
    if body.to_user_id is not None:
        to = db.query_one("SELECT id FROM users WHERE id = %s", (body.to_user_id,))
    else:
        to = db.query_one("SELECT id FROM users WHERE lower(email) = %s", (body.to_email,))
    if not to:
        raise api_error(404, "user_not_found")
    if to["id"] == user["id"]:
        raise api_error(409, "cannot_tip_self")
    from app import social  # social imports catalog, which imports this module
    if social.is_blocked(to["id"], user["id"]):   # a tip's note reaches them (S15)
        raise api_error(409, "cannot_tip")
    if body.catalog_item_id is not None and not db.query_one(
        "SELECT 1 FROM catalog_items WHERE id = %s", (body.catalog_item_id,)
    ):
        raise api_error(404, "not_found")
    with db.tx() as c:
        entry = transfer(
            c, user["id"], to["id"], body.amount, "tip",
            catalog_item_id=body.catalog_item_id, note=body.note,
        )
    return entry_out(entries("t.id = %s", (entry["id"],))[0], user["id"])
