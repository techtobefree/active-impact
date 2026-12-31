"""Auth: register / login / logout and the current_user dependency.

Real email+password with bcrypt; login mints an opaque bearer token stored in the
sessions table (instant revocation, nothing signed), which lasts 400 days from its
last use. The page keeps it in localStorage and sends it as a header; a cookie holds
it too, read only to give it back to a page whose storage was emptied, and to end it
at sign-out. See docs/design/API.md § Auth and OVERVIEW.md D3.
"""
from __future__ import annotations

import re
import secrets
import time

import bcrypt
import psycopg
from fastapi import APIRouter, Cookie, Depends, Header, Request, Response
from pydantic import BaseModel, field_validator

from app import db
from app.deps import api_error
from app.serializers import me_shape

router = APIRouter()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EMAIL_MAX = 254
SESSION_DAYS = 400  # from a session's last use; 400 is the longest a browser keeps a cookie
SESSION_TTL = f"{SESSION_DAYS} days"
COOKIE = "ai_session"
COOKIE_PATH = "/api/auth"  # sent to /auth alone, so no other route can be moved by another site
BCRYPT_ROUNDS = 12  # bcrypt's own default; the tests lower it to its least (tests/conftest.py)
WRONG_MAX, WRONG_SECONDS = 10, 15 * 60  # wrong passwords one address may try for one email
# (address, email) -> how many, since when. The process's own, as it is the only one; a ship clears it.
_wrong: dict[tuple[str, str], tuple[int, float]] = {}


def normalize_email(v: str) -> str:
    """Lowercase + trim, then validate shape and length. Raises ValueError."""
    v = v.strip().lower()
    if len(v) > EMAIL_MAX:
        raise ValueError(f"email must be at most {EMAIL_MAX} characters")
    if not EMAIL_RE.match(v):
        raise ValueError("invalid email address")
    return v


def _hash_password(password: str) -> str:
    # bcrypt caps at 72 bytes; truncate defensively so multibyte input can't error.
    return bcrypt.hashpw(password.encode("utf-8")[:72], bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def _check_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode("utf-8")[:72], hashed.encode())


def _sign_in_check(request: Request, email: str, password: str, user: dict | None) -> None:
    """401 unless ``password`` opens ``user``, the account under ``email`` (none: None). Past
    WRONG_MAX wrong ones from one address, 429 for WRONG_SECONDS from the first, the password
    unread: nobody guesses one by trying many. Per address, so a stranger's guesses lock out nobody."""
    key = (request.client.host if request.client else "-", email[:EMAIL_MAX])  # login takes any length
    now = time.monotonic()
    n, since = _wrong.get(key, (0, now))
    if now - since >= WRONG_SECONDS:
        n, since = 0, now
    if n >= WRONG_MAX:
        raise api_error(429, "too_many_tries")
    if len(_wrong) > 10_000:  # a flood of made-up emails holds no more memory than this
        _wrong.clear()
    _wrong[key] = (n + 1, since)  # counted before the check, so guesses sent at once count too
    if not user or not _check_password(password, user["password_hash"]):
        raise api_error(401, "invalid_credentials")
    _wrong.pop(key, None)


def _new_session(c, user_id: int) -> str:
    token = secrets.token_hex(32)
    c.execute(
        "INSERT INTO sessions(token, user_id, expires_at) "
        "VALUES (%s, %s, now() + %s::interval)",
        (token, user_id, SESSION_TTL),
    )
    return token


def keep(request: Request, response: Response, token: str) -> None:
    """The session's token in a cookie the server sets and no script reads or clears:
    what /auth/guest gives the session back by once the page's storage is empty (Safari
    empties it after 7 days of browsing without a visit)."""
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, path=COOKIE_PATH,
                        httponly=True, samesite="lax", secure=request.url.scheme == "https")


def bearer(authorization: str | None) -> str | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return authorization[7:].strip() or None


# Auto handles for guest accounts: "Adjective Animal" (SERVICE_LOG.md §4.1),
# picked with secrets.choice. Non-unique by design -- a rare collision is fine.
_HANDLE_ADJECTIVES = (
    "Kind", "Brave", "Sunny", "Gentle", "Bright", "Bold",
    "Calm", "Merry", "Swift", "Wise", "Warm", "Noble",
)
_HANDLE_ANIMALS = (
    "Otter", "Fox", "Heron", "Panda", "Robin", "Koala",
    "Wren", "Lynx", "Finch", "Hare", "Deer", "Crane",
)


def _new_handle() -> str:
    return f"{secrets.choice(_HANDLE_ADJECTIVES)} {secrets.choice(_HANDLE_ANIMALS)}"


def new_qr_token() -> str:
    """The permanent opaque handle a personal QR carries (CHECKIN_PROOF.md §3/P4).

    Same generator and shape as ``events.checkin_code``. Minted with the row --
    guests included, since a guest can be scanned like anyone else -- and never
    reissued: a printed code has to keep working.
    """
    return secrets.token_urlsafe(8)


class RegisterIn(BaseModel):
    email: str
    password: str
    display_name: str

    @field_validator("email")
    @classmethod
    def _norm_email(cls, v: str) -> str:
        return normalize_email(v)

    @field_validator("password")
    @classmethod
    def _check_password_len(cls, v: str) -> str:
        if not (1 <= len(v) <= 72):
            raise ValueError("password must be 1-72 characters")
        return v

    @field_validator("display_name")
    @classmethod
    def _norm_display(cls, v: str) -> str:
        v = v.strip()
        if not (1 <= len(v) <= 60):
            raise ValueError("display name must be 1-60 characters")
        return v


class LoginIn(BaseModel):
    email: str
    password: str


class GuestIn(BaseModel):
    """``fresh``: the page was signed out, so the cookie's session is not to be given back."""
    fresh: bool = False


class ConvertIn(BaseModel):
    """Attach-or-merge a guest into a real account. Reuses RegisterIn's rules:
    email regex/lowercase/length and password 1-72; display_name is optional.
    ``sign_in`` asks for the merge only: an email with no account is refused,
    never made into a new one."""
    email: str
    password: str
    display_name: str | None = None
    sign_in: bool = False

    @field_validator("email")
    @classmethod
    def _norm_email(cls, v: str) -> str:
        return normalize_email(v)

    @field_validator("password")
    @classmethod
    def _check_password_len(cls, v: str) -> str:
        if not (1 <= len(v) <= 72):
            raise ValueError("password must be 1-72 characters")
        return v

    @field_validator("display_name")
    @classmethod
    def _norm_display(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not (1 <= len(v) <= 60):
            raise ValueError("display name must be 1-60 characters")
        return v


def session_user(token: str) -> dict | None:
    """The user row of an unexpired session's token, else None. Used, the session lasts
    SESSION_TTL from now (written once a day at most)."""
    return db.query_one(
        "WITH slid AS (UPDATE sessions SET expires_at = now() + %(ttl)s::interval "
        "  WHERE token = %(token)s AND expires_at > now() "
        "  AND expires_at < now() + %(ttl)s::interval - interval '1 day') "
        "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token = %(token)s AND s.expires_at > now()",
        {"token": token, "ttl": SESSION_TTL},
    )


def current_user(authorization: str | None = Header(default=None)) -> dict:
    """Resolve a bearer token -> unexpired session -> user row. Injected everywhere."""
    token = bearer(authorization)
    if not token:
        raise api_error(401, "auth_required")
    row = session_user(token)
    if not row:
        raise api_error(401, "invalid_token")
    return row


@router.post("/auth/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response):
    try:
        with db.tx() as c:
            user = c.execute(
                "INSERT INTO users(email, password_hash, display_name, qr_token) "
                "VALUES (%s, %s, %s, %s) RETURNING *",
                (body.email, _hash_password(body.password), body.display_name,
                 new_qr_token()),
            ).fetchone()
            token = _new_session(c, user["id"])
    except psycopg.errors.UniqueViolation:
        raise api_error(409, "email_taken")
    keep(request, response, token)
    return {"token": token, "user": me_shape(user)}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    email = body.email.strip().lower()
    user = db.query_one("SELECT * FROM users WHERE lower(email) = %s", (email,))
    _sign_in_check(request, email, body.password, user)
    with db.tx() as c:
        # Opportunistic cleanup of this user's expired sessions (D19).
        c.execute(
            "DELETE FROM sessions WHERE user_id = %s AND expires_at <= now()",
            (user["id"],),
        )
        token = _new_session(c, user["id"])
    keep(request, response, token)
    return {"token": token, "user": me_shape(user)}


@router.post("/auth/guest", status_code=201)
def guest(request: Request, response: Response, body: GuestIn | None = None,
          authorization: str | None = Header(default=None),
          ai_session: str | None = Cookie(default=None)):
    """Silently create an anonymous account + session (SERVICE_LOG.md §4).

    Idempotent-ish: a still-valid bearer token, else the cookie's (unless ``fresh``),
    returns that same session's {token, user} instead of minting another guest -- so a
    reload, or a page whose storage was emptied, never spawns a spare guest.
    """
    for token in (bearer(authorization), None if body and body.fresh else ai_session):
        if token and (row := session_user(token)):
            keep(request, response, token)
            return {"token": token, "user": me_shape(row)}
    with db.tx() as c:
        user = c.execute(
            "INSERT INTO users(email, password_hash, display_name, name_chosen, qr_token) "
            "VALUES (NULL, NULL, %s, false, %s) RETURNING *",
            (_new_handle(), new_qr_token()),
        ).fetchone()
        new_token = _new_session(c, user["id"])
    keep(request, response, new_token)
    return {"token": new_token, "user": me_shape(user)}


@router.post("/auth/convert")
def convert(body: ConvertIn, request: Request, response: Response,
            user: dict = Depends(current_user)):
    """Attach-or-merge the current GUEST into a real account (D7 / §4).

    - Only a guest (email IS NULL) may convert; a real account -> 409 not_a_guest.
    - email FREE  -> set email/password_hash(+display_name) on this same row; it
      becomes a real account (same id, same records). Returns a fresh session, and
      the guest's own sessions end (a guest token opens no account).
    - email TAKEN -> verify the existing account's password; on match, MERGE
      everything of the guest's into it (one tx, _merge), retire the guest, and
      return a NEW session for the EXISTING account. Mismatch -> 401.
    - sign_in: only the MERGE. An email with no account -> 401, as a wrong
      password is, so a mistyped sign-in never makes an account.
    """
    if user["email"] is not None:
        raise api_error(409, "not_a_guest")
    guest_id = user["id"]
    existing = db.query_one(
        "SELECT * FROM users WHERE lower(email) = %s", (body.email,)
    )

    if existing is None and not body.sign_in:
        # ATTACH: this guest row gains credentials and becomes real (same id). Its sessions
        # proved only the guest, so they go, as in the merge; the device gets a new one.
        try:
            with db.tx() as c:
                c.execute("DELETE FROM sessions WHERE user_id = %s", (guest_id,))
                if body.display_name:
                    row = c.execute(
                        "UPDATE users SET email = %s, password_hash = %s, "
                        "display_name = %s, name_chosen = true, updated_at = now() "
                        "WHERE id = %s RETURNING *",
                        (body.email, _hash_password(body.password), body.display_name, guest_id),
                    ).fetchone()
                else:
                    row = c.execute(
                        "UPDATE users SET email = %s, password_hash = %s, "
                        "updated_at = now() WHERE id = %s RETURNING *",
                        (body.email, _hash_password(body.password), guest_id),
                    ).fetchone()
                token = _new_session(c, guest_id)
        except psycopg.errors.UniqueViolation:
            # Lost a race for an email that was free at SELECT time.
            raise api_error(409, "email_taken")
        keep(request, response, token)
        return {"token": token, "user": me_shape(row)}

    # MERGE: prove ownership of the existing account, then hand it everything.
    _sign_in_check(request, body.email, body.password, existing)
    with db.tx() as c:
        _merge(c, guest_id, existing["id"])
        token = _new_session(c, existing["id"])
        merged = c.execute("SELECT * FROM users WHERE id = %s", (existing["id"],)).fetchone()
    keep(request, response, token)
    return {"token": token, "user": me_shape(merged)}


# Every column that points at users, with what makes a guest's row ("g") one the
# account already has ("a"): such a row goes, and the rest become the account's.
# tests/test_guest_merge.py reads the columns from the schema, so one missing
# here fails there. sessions and token_entries are handled in _merge itself.
_CARRY = (
    ("service_records", "user_id", None),
    ("logged_hours", "user_id", None),
    ("logged_hours", "confirmer_user_id", None),
    ("cheers", "user_id", "a.record_id = g.record_id"),
    ("reports", "user_id", "a.record_id = g.record_id"),
    ("images", "uploaded_by", None),
    ("activities", "user_id", None),
    ("push_subscriptions", "user_id", None),
    ("projects", "owner_id", None),
    ("project_leaders", "user_id", "a.project_id = g.project_id"),
    ("project_leaders", "added_by", None),
    ("follows", "user_id", "a.project_id = g.project_id"),
    ("rsvps", "user_id", "a.event_id = g.event_id"),
    ("participations", "user_id", None),
    ("catalog_items", "poster_id", None),
    ("catalog_claims", "claimant_id", None),
    ("audit_log", "actor_user_id", None),
    ("audit_log", "subject_user_id", None),
    ("user_follows", "follower_id", "a.followee_id = g.followee_id"),
    ("user_follows", "followee_id", "a.follower_id = g.follower_id"),
    ("blocks", "blocker_id", "a.blocked_id = g.blocked_id"),
    ("blocks", "blocked_id", "a.blocker_id = g.blocker_id"),
    ("invites", "inviter_id", "a.invitee_id = g.invitee_id AND a.project_id = g.project_id "
                              "AND a.event_id IS NOT DISTINCT FROM g.event_id"),
    ("invites", "invitee_id", "a.inviter_id = g.inviter_id AND a.project_id = g.project_id "
                              "AND a.event_id IS NOT DISTINCT FROM g.event_id"),
    ("attestations", "scanner_user_id",
     "a.event_id = g.event_id AND a.subject_user_id = g.subject_user_id"),
    ("attestations", "subject_user_id",
     "a.event_id = g.event_id AND a.scanner_user_id = g.scanner_user_id"),
)

# Tables that refuse a row naming one person twice: a row between the guest and
# the account (the guest followed the account, the account scanned the guest)
# would have the account name itself, so it goes.
_BETWEEN = (
    ("user_follows", "follower_id", "followee_id"),
    ("blocks", "blocker_id", "blocked_id"),
    ("invites", "inviter_id", "invitee_id"),
    ("attestations", "scanner_user_id", "subject_user_id"),
)


def _merge(c, guest_id: int, account_id: int) -> None:
    """The guest turns out to be this account: everything it has becomes the
    account's, once, and the guest is gone. One tx, the caller's."""
    from app import tokens  # tokens imports this module

    ids = {"g": guest_id, "a": account_id}
    # Its sessions proved only the guest; the caller hands the device a new one. A sign-in
    # of the same guest sent twice waits here, on the session the other one deletes, and
    # then finds the guest merged already: nothing is left to carry.
    c.execute("DELETE FROM sessions WHERE user_id = %(g)s", ids)
    if not c.execute("SELECT 1 FROM users WHERE id = %(g)s", ids).fetchone():
        return
    for table, x, y in _BETWEEN:
        c.execute(f"DELETE FROM {table} WHERE ({x}, {y}) IN ((%(g)s, %(a)s), (%(a)s, %(g)s))", ids)
    # One person checked in twice at one event: the earlier check-in stands.
    c.execute(
        "DELETE FROM participations p WHERE p.user_id IN (%(g)s, %(a)s) "
        "AND p.checked_out_at IS NULL AND EXISTS (SELECT 1 FROM participations q "
        "  WHERE q.user_id IN (%(g)s, %(a)s) AND q.user_id <> p.user_id "
        "  AND q.event_id = p.event_id AND q.checked_out_at IS NULL "
        "  AND (q.checked_in_at, q.id) < (p.checked_in_at, p.id))",
        ids,
    )
    for table, col, same in _CARRY:
        if same:
            c.execute(f"DELETE FROM {table} g WHERE g.{col} = %(g)s AND EXISTS "
                      f"(SELECT 1 FROM {table} a WHERE a.{col} = %(a)s AND {same})", ids)
        c.execute(f"UPDATE {table} SET {col} = %(a)s WHERE {col} = %(g)s", ids)
    tokens.merge(c, guest_id, account_id)
    c.execute("DELETE FROM users WHERE id = %(g)s", ids)


@router.post("/auth/logout", status_code=204)
def logout(authorization: str | None = Header(default=None),
           ai_session: str | None = Cookie(default=None)):
    for token in {bearer(authorization), ai_session} - {None}:
        db.query("DELETE FROM sessions WHERE token = %s", (token,))
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, path=COOKIE_PATH)
    return response
