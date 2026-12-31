"""SQLAlchemy ORM models — the schema source of truth.

The schema is defined here and evolved over time with Alembic migrations
(`alembic revision --autogenerate -m "..."` → review → `alembic upgrade head`).
The initial migration builds these tables; the app's runtime queries currently
run through the psycopg layer in app/db.py, but these models are the canonical
schema and are available for ORM queries.

Mirrors docs/design/DOMAIN.md. Note: Alembic autogenerate is reliable for
column/table changes but cannot always diff partial/expression indexes or CHECK
constraints — hand-check generated migrations for those (normal practice).
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    Double,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    Text,
    TIMESTAMP,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Stable constraint/index names so Alembic autogenerate produces clean diffs.
_NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

TS = TIMESTAMP(timezone=True)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=_NAMING)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    # email/password_hash are NULLABLE: a guest is a users row with both NULL
    # (email IS NULL ⇔ guest -- SERVICE_LOG.md §4). Real accounts require both,
    # enforced in the auth handlers, not the columns. The unique lower(email)
    # index is unaffected -- Postgres treats NULLs as distinct, so guests coexist.
    email: Mapped[str | None] = mapped_column(Text, nullable=True)  # lowercased, private -- never in public shapes
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)  # bcrypt
    display_name: Mapped[str] = mapped_column(Text, nullable=False)  # public identity (1-60 chars, non-unique)
    # False only for a guest still under the name made up for it: the app asks it
    # for its own before it acts where others see (public/name.js). Any name put
    # through PATCH /me, the made-up one kept included, is chosen.
    name_chosen: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    bio: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    balance: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")  # cached ledger sum
    # My permanent, opaque, public handle -- the only thing my personal QR carries
    # (CHECKIN_PROOF.md §3/§4). Same generator as events.checkin_code. Minted with
    # the row (guest or real) and never reissued; it survives a guest ATTACH (same
    # row gains credentials) and dies with the guest row on a MERGE.
    qr_token: Mapped[str] = mapped_column(Text, nullable=False, unique=True)  # secrets.token_urlsafe(8)
    # Notifications are DERIVED from this watermark (SOCIAL.md S6): unread =
    # notifiable activity from my followees after it. No fan-out table exists, so
    # the badge can never disagree with the list it opens.
    notifications_seen_at: Mapped[datetime | None] = mapped_column(TS)
    notify_activity: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    updated_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("balance >= 0", name="balance_nonneg"),
        Index("idx_users_email", text("lower(email)"), unique=True),
    )


class AppKey(Base):
    """Small key/value for things the app mints for ITSELF, as opposed to config
    (which is env). Today: the VAPID pair (PUSH.md P1).

    Generated on first use and kept here because push keys must be STABLE -- they
    are baked into every subscription a browser holds, so regenerating them
    silently breaks every device. The database is the one place that already
    survives restarts, redeploys and restores.
    """
    __tablename__ = "app_keys"
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())


class PushSubscription(Base):
    """One row per DEVICE (PUSH.md P2): the push service's endpoint for that
    browser, plus the two keys it gave us to encrypt to.

    ``endpoint`` is UNIQUE across all users on purpose -- a phone handed to
    somebody else who signs in re-points the subscription instead of carrying on
    notifying its previous owner.
    """
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    p256dh: Mapped[str] = mapped_column(Text, nullable=False)  # the device's public key
    auth: Mapped[str] = mapped_column(Text, nullable=False)    # the device's auth secret
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (Index("idx_push_subscriptions_user", "user_id"),)


class Session(Base):
    __tablename__ = "sessions"
    token: Mapped[str] = mapped_column(Text, primary_key=True)  # secrets.token_hex(32)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TS, nullable=False)  # now() + 400 days, moved on as it is used
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (Index("idx_sessions_user", "user_id"),)


class Project(Base):
    """The persistent SERVICE PROJECT. It has many events (occurrences).

    A project keeps its organizers (project_leaders), versioned waivers, images,
    and follows. The event-specific fields (schedule/location/code/status) live on
    ``events`` -- a project is now the durable umbrella, an event is one session.
    """
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    # Who can come, as every listing a parent or teen meets says it: the youngest age, and the age under which a volunteer comes with an adult.
    # NULL: the organizer has not said (min_age) or no one needs an adult (adult_under).
    min_age: Mapped[int | None] = mapped_column(SmallInteger)
    adult_under: Mapped[int | None] = mapped_column(SmallInteger)
    updated_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        Index("idx_projects_owner", "owner_id"),
        CheckConstraint("min_age BETWEEN 1 AND 99", name="min_age_an_age"),
        CheckConstraint("adult_under BETWEEN 2 AND 99 AND adult_under > COALESCE(min_age, 0)",
                        name="adult_under_above_min_age"),
    )


class Event(Base):
    """An occurrence of a service project -- a specific dated/located session.

    Owns what used to live on the project: ``starts_at``, ``expected_minutes``,
    ``location_text``, ``checkin_code`` (unique), and the ``open|completed``
    ``status``. ``is_over`` is a per-EVENT property (completed OR now() past
    starts_at + expected_minutes). participations and rsvps hang off an event.
    """
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(TS, nullable=False)
    expected_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    location_text: Mapped[str] = mapped_column(Text, nullable=False)  # free text; geocoding deferred
    # Where the event actually is (FEED.md F5). NULL until a leader pins it or the
    # first matched record's GPS bootstraps it. Only used to answer "which event is
    # this photo from?"; a NULL simply means this event never matches by distance.
    lat: Mapped[float | None] = mapped_column(Double)
    lon: Mapped[float | None] = mapped_column(Double)
    # The shared place this address refers to (LOCATIONS.md L2). location_text
    # stays the display snapshot; this is the identity, so renaming a venue never
    # rewrites the wording on a past event's page.
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="open")
    checkin_code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)  # secrets.token_urlsafe(6)
    # News to whoever said they are coming (SOCIAL.md S20): when the start last changed and
    # what it was before, when the place last changed, and when a close called it off (before
    # the start, nobody checked in).
    starts_moved_at: Mapped[datetime | None] = mapped_column(TS)
    starts_was: Mapped[datetime | None] = mapped_column(TS)
    place_moved_at: Mapped[datetime | None] = mapped_column(TS)
    called_off_at: Mapped[datetime | None] = mapped_column(TS)
    # How many volunteers the organizer said this one needs; NULL: not said. No cap.
    volunteers_needed: Mapped[int | None] = mapped_column(SmallInteger)
    updated_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("expected_minutes > 0", name="expected_minutes_pos"),
        CheckConstraint("status IN ('open', 'completed')", name="status_valid"),
        CheckConstraint("volunteers_needed BETWEEN 1 AND 9999", name="volunteers_needed_a_count"),
        Index("idx_events_project", "project_id"),
        Index("idx_events_starts", "starts_at"),
        Index("idx_events_location", "location_id"),
    )


class Location(Base):
    """A remembered address (LOCATIONS.md). Created only as a side effect of an
    event being scheduled there -- there is no "add a location" flow.

    ``norm`` is the matching key (lowercased, whitespace collapsed, edge
    punctuation stripped) and is UNIQUE, so the same place typed two ways is one
    row. ``label`` keeps the FIRST spelling, which is what suggestions offer back.
    ``lat``/``lon`` are learned from events and photos and never overwritten, so
    the second event at a venue starts out knowing where it is.
    """
    __tablename__ = "locations"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False)  # as first typed
    norm: Mapped[str] = mapped_column(Text, nullable=False, unique=True)  # matching key
    lat: Mapped[float | None] = mapped_column(Double)
    lon: Mapped[float | None] = mapped_column(Double)
    updated_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())


class ProjectLeader(Base):
    __tablename__ = "project_leaders"
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    added_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    # Who made them an organizer, whom they are told of (S24); NULL: whoever started the project,
    # and every organizer from before it was kept.
    added_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (Index("idx_leaders_user", "user_id"),)


class Rsvp(Base):
    __tablename__ = "rsvps"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    # Event-leader DESIGNATION -- a pure flag with no powers yet. Distinct from
    # project_leaders (organizers). Toggled by the organizer (am_leader).
    is_leader: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        UniqueConstraint("event_id", "user_id", name="event_user"),
        Index("idx_rsvps_user", "user_id"),
    )


class UserFollow(Base):
    """Person -> person (SOCIAL.md S1). Deliberately NOT the project ``follows``
    table wearing a second hat: same English word, different object, and every
    query that touched either would have to disambiguate forever.

    Carries no powers -- it decides whose activity reaches my Following feed and
    my notifications, nothing else.
    """
    __tablename__ = "user_follows"
    id: Mapped[int] = mapped_column(primary_key=True)
    follower_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    followee_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("follower_id <> followee_id", name="not_self"),
        UniqueConstraint("follower_id", "followee_id", name="uq_user_follows"),
        Index("idx_user_follows_followee", "followee_id"),
    )


class Block(Base):
    """"This person may not see my activity" (SOCIAL.md S4).

    A one-way visibility mute that deliberately LEAVES the follow in place: a blocked
    person stays a follower and can be unblocked.
    Nothing here ever writes user_follows.
    """
    __tablename__ = "blocks"
    id: Mapped[int] = mapped_column(primary_key=True)
    blocker_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)  # me
    blocked_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)  # them
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("blocker_id <> blocked_id", name="not_self"),
        UniqueConstraint("blocker_id", "blocked_id", name="uq_blocks"),
        Index("idx_blocks_blocked", "blocked_id"),
    )


class Invite(Base):
    """"Come to this" — a DIRECTED message, not public activity (SOCIAL.md S13).

    Creates no ``activities`` row and appears in no feed: activity answers "what
    did this person do", while an invite is addressed to exactly one person.
    Unique per (project, inviter, invitee), so re-tapping re-notifies nobody --
    but two different people inviting you is two pieces of news (S16).
    """
    __tablename__ = "invites"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    # Which OCCURRENCE, when the invitation came from an event page: "come on
    # Saturday" is a different message from "come to this project", so they are
    # different invitations. NULL = the project as a whole.
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("events.id", ondelete="CASCADE"))
    inviter_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    invitee_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("inviter_id <> invitee_id", name="not_self"),
        # Two PARTIAL uniques rather than one over a nullable column: Postgres
        # treats NULLs as distinct, so a plain UNIQUE would let the same
        # project-level invitation be inserted over and over. Same pattern as
        # idx_participations_open / idx_claims_pending.
        Index("idx_invites_project_unique", "project_id", "inviter_id", "invitee_id",
              unique=True, postgresql_where=text("event_id IS NULL")),
        Index("idx_invites_event_unique", "event_id", "inviter_id", "invitee_id",
              unique=True, postgresql_where=text("event_id IS NOT NULL")),
        Index("idx_invites_invitee", "invitee_id", "id"),
    )


class Activity(Base):
    """An append-only PUBLIC projection of something someone did (SOCIAL.md S2).

    Written in the same tx as the action, exactly like audit_log -- but kept
    separate from it on purpose (S3): an audit row is a reporting record and must
    never be reshaped for display, while an activity row is public and is DELETED
    with its subject, so a feed never points at something that is gone.
    """
    __tablename__ = "activities"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # logged|rsvp|checked_in|created_project|scheduled_event
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("events.id", ondelete="CASCADE"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    record_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("service_records.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint(
            "kind IN ('logged', 'rsvp', 'checked_in', 'created_project', 'scheduled_event')",
            name="kind_valid"),
        Index("idx_activities_user", "user_id", "id"),
        Index("idx_activities_created", "created_at"),
    )


class Follow(Base):
    __tablename__ = "follows"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        UniqueConstraint("user_id", "project_id", name="uq_follow"),
        Index("idx_follows_project", "project_id"),
    )


class Waiver(Base):
    __tablename__ = "waivers"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)  # immutable once created
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (UniqueConstraint("project_id", "version", name="project_version"),)


class Participation(Base):
    __tablename__ = "participations"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    waiver_id: Mapped[int] = mapped_column(ForeignKey("waivers.id"), nullable=False)  # the signed version
    checked_in_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    checked_out_at: Mapped[datetime | None] = mapped_column(TS)
    minutes: Mapped[int | None] = mapped_column(Integer)  # half-up elapsed
    tokens_awarded: Mapped[int | None] = mapped_column(Integer)  # what was minted, from capped minutes
    # Worked out at check-out but not minted: nobody a leader scanned vouched for the hours
    # (serializers.BACKED). A leader's scan later moves it to tokens_awarded (tokens.release_held).
    tokens_held: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Did anyone else's QR corroborate this? false = ASSERTED (the button, the event
    # code); true = ATTESTED (a peer scan). Pinned to THIS participation, so a
    # sighting today never vouches for a shift closed last week. CHECKIN_PROOF.md I15.
    attested: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # Checked out by the app, not a person: still open once its event had run to the
    # mint cap, so it closed as of the planned end (tokens.auto_checkout, OVERVIEW.md D6b).
    auto_checked_out: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("minutes >= 0", name="minutes_nonneg"),
        CheckConstraint("tokens_awarded >= 0", name="tokens_nonneg"),
        CheckConstraint("tokens_held >= 0", name="tokens_held_nonneg"),
        # One OPEN participation per (event, user); re-check-in after checkout is fine.
        Index("idx_participations_open", "event_id", "user_id",
              unique=True, postgresql_where=text("checked_out_at IS NULL")),
        Index("idx_participations_user", "user_id"),
        Index("idx_participations_event", "event_id"),
    )


class Attestation(Base):
    """An append-only SIGHTING: "scanner reports subject's personal QR was in front
    of them, at this event" (CHECKIN_PROOF.md §5).

    One row is evidence about BOTH people, and it keeps its direction so
    who-reported-whom survives any later dispute. The UNIQUE makes a re-scan a
    no-op rather than a 409 -- two people meeting twice at one event is one fact.
    A scan never creates a participation for the SUBJECT; that would forge their
    waiver signature (I14).
    """
    __tablename__ = "attestations"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    scanner_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)  # who scanned (the reporter)
    subject_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)  # whose code was scanned
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        # Explicit full names: a UniqueConstraint keeps its literal name (the
        # naming convention's "uq" key has no %(constraint_name)s), so model and
        # migration 0009 must spell it identically or they diverge. The CHECK does
        # go through the convention -> ck_attestations_not_self.
        CheckConstraint("scanner_user_id <> subject_user_id", name="not_self"),
        UniqueConstraint("event_id", "scanner_user_id", "subject_user_id",
                         name="uq_attestations_event_scanner_subject"),
        Index("idx_attestations_event", "event_id"),
        Index("idx_attestations_subject", "subject_user_id"),
    )


class TokenEntry(Base):
    __tablename__ = "token_entries"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    from_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # NULL = system mint
    to_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))    # NULL = burned
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    participation_id: Mapped[int | None] = mapped_column(ForeignKey("participations.id", ondelete="SET NULL"))
    claim_id: Mapped[int | None] = mapped_column(ForeignKey("catalog_claims.id", ondelete="SET NULL"))
    catalog_item_id: Mapped[int | None] = mapped_column(ForeignKey("catalog_items.id", ondelete="SET NULL"))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_pos"),
        # 'spend' is pre-T12 history: redemption burns now, it does not pay.
        CheckConstraint("kind IN ('earn', 'tip', 'spend', 'burn')", name="kind_valid"),
        # The token's two doors: no payer means minted, no payee means burned.
        CheckConstraint("(kind = 'burn') = (to_user_id IS NULL)", name="burn_has_no_payee"),
        Index("idx_entries_to", "to_user_id", "id"),
        Index("idx_entries_from", "from_user_id", "id"),
    )


class CatalogItem(Base):
    __tablename__ = "catalog_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    poster_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    price_tokens: Mapped[int | None] = mapped_column(Integer)  # offers: required (0 ok); needs: NULL
    quantity: Mapped[int | None] = mapped_column(Integer)  # NULL = unlimited; reaches 0 -> auto-closed
    # NULL = open until closed; past it the clock closes it (catalog.close_ended)
    open_until: Mapped[datetime | None] = mapped_column(TS)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    updated_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("price_tokens >= 0", name="price_nonneg"),
        CheckConstraint("quantity >= 0", name="quantity_nonneg"),
        CheckConstraint("status IN ('active', 'closed')", name="status_valid"),
        CheckConstraint(
            "(kind = 'need' AND price_tokens IS NULL) OR (kind = 'offer' AND price_tokens IS NOT NULL)",
            name="kind_price",
        ),
        Index("idx_catalog_kind", "kind", "created_at"),
        Index("idx_catalog_poster", "poster_id"),
        Index("idx_catalog_open_until", "open_until",
              postgresql_where=text("status = 'active' AND open_until IS NOT NULL")),
    )


class CatalogClaim(Base):
    __tablename__ = "catalog_claims"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("catalog_items.id", ondelete="CASCADE"), nullable=False)
    claimant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    price_tokens: Mapped[int] = mapped_column(Integer, nullable=False)  # snapshot at claim time
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="redeemed")
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (
        CheckConstraint("price_tokens >= 0", name="price_nonneg"),
        # Inserted 'redeemed' and never updated (T11). The other two are pre-T11
        # history, kept readable; no code writes them.
        CheckConstraint("status IN ('redeemed', 'declined', 'canceled')", name="status_valid"),
        Index("idx_claims_claimant", "claimant_id"),
        Index("idx_claims_item", "item_id"),
    )


class AuditLog(Base):
    """Append-only audit log — one immutable row per check-in / check-out.

    Written in the SAME tx as the state change it records (via app/audit.log),
    so a log row can never exist without its change or vice-versa. Rows are never
    updated or deleted; they are the source of truth for later reporting. Carries
    both the ``event_id`` (the occurrence) and the ``project_id`` (its umbrella,
    set to event.project_id when logging) for event- and project-level reporting.

    (Renamed from the old ``Event``/``events`` audit model — the name ``events``
    now belongs to the service-project occurrence table above.)
    """
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)  # 'check_in' | 'check_out' | 'token_release'
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # who performed it
    subject_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # the volunteer it is about
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("events.id", ondelete="SET NULL"))
    participation_id: Mapped[int | None] = mapped_column(ForeignKey("participations.id", ondelete="SET NULL"))
    minutes: Mapped[int | None] = mapped_column(Integer)
    tokens: Mapped[int | None] = mapped_column(Integer)
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        Index("idx_audit_log_type", "type", "created_at"),
        Index("idx_audit_log_project", "project_id"),
        Index("idx_audit_log_subject", "subject_user_id"),
    )


class Image(Base):
    __tablename__ = "images"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    entity: Mapped[str] = mapped_column(Text, nullable=False)  # 'project' | 'catalog_item' | 'event' | 'service_record'
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    bytes: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("entity IN ('project', 'catalog_item', 'event', 'service_record')", name="entity_valid"),
        CheckConstraint("content_type IN ('image/jpeg', 'image/png', 'image/webp')", name="content_type_valid"),
        CheckConstraint("size > 0 AND size <= 10485760", name="size_bounds"),  # 10 MB
        Index("idx_images_entity", "entity", "entity_id"),
    )


# ---- service log (anonymous-first social log) -------------------------------
# A standalone layer (SERVICE_LOG.md): one record = one photo + one caption,
# authored by whoever you currently are (guest or real). It touches no tokens,
# participations, projects, or the ledger. Its photo reuses the polymorphic
# images table (entity='service_record'); cheers/reports drive light moderation.


class ServiceRecord(Base):
    """A single logged act of service: one photo + one caption, logged AT an event.

    ``event_id`` is the merge of the two feeds (FEED.md F1): the server resolves
    which event this happened at from the author's check-in / RSVP / GPS + time
    (app/matching.py), and the event's project card then carries the photo.
    NULL means nothing matched -- the record is the author's own log entry until
    they attach it. Never rejected, never lost.
    """
    __tablename__ = "service_records"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)  # author (guest or real)
    caption: Mapped[str] = mapped_column(Text, nullable=False)  # 1-280 chars (validated in the handler)
    hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")  # moderation (§9)
    # SET NULL, never CASCADE: deleting an event must not delete the photos people
    # took there -- they fall back to unattached, like a record that never matched.
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("events.id", ondelete="SET NULL"))
    # The author's position at log time. A MATCHING INPUT ONLY -- no read shape
    # ever serves these (FEED.md F6). A caption is public; coordinates are not.
    lat: Mapped[float | None] = mapped_column(Double)
    lon: Mapped[float | None] = mapped_column(Double)
    # How event_id was chosen: explicit|checked_in|participated|rsvp|nearby|NULL.
    # Kept so the guess can be audited and tuned; never served.
    match_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        Index("idx_service_records_created", text("created_at DESC")),
        Index("idx_service_records_user", "user_id"),
        Index("idx_service_records_event", "event_id", text("created_at DESC")),
    )


class Cheer(Base):
    """One 🙌 per user per record. Toggle = insert / delete."""
    __tablename__ = "cheers"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    record_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("service_records.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        # UNIQUE also provides the (record_id, user_id) composite index the feed
        # counts + the auto-hide DISTINCT count read through.
        UniqueConstraint("record_id", "user_id", name="uq_cheer"),
    )


class Report(Base):
    """Moderation-light: N=3 distinct reporters auto-hide a record (§9)."""
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    record_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("service_records.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)  # reporter
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        UniqueConstraint("record_id", "user_id", name="uq_report"),
    )


# ---- hours served anywhere (DOMAIN.md § Logged hours) ----------------------------------
# Service at a place no event of ours is (a library, a school), logged by the person who
# served and confirmed by their supervisor there, from a link and with no account. It goes
# on the person's own record (My service) and nowhere public, and earns no tokens: those
# stay a leader's scan at an event (serializers.BACKED).


class LoggedHours(Base):
    """One stretch of service elsewhere, as the person logged it, and who confirmed it.

    ``confirm_token`` is the link's key: whoever holds it may confirm once, and see it after.
    The confirmer's name, title, organization and phone are what the record shows, for
    whoever accepts the hours to check with them; ``confirmer_user_id`` is the app's guest
    or account on the phone they confirmed from, if any, so a project they post later counts.
    """
    __tablename__ = "logged_hours"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    served_on: Mapped[date] = mapped_column(Date, nullable=False)
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    organization: Mapped[str] = mapped_column(Text, nullable=False)  # where: the library, the school
    what: Mapped[str] = mapped_column(Text, nullable=False)
    reflection: Mapped[str | None] = mapped_column(Text)  # hers, for a school that asks one; not the supervisor's to see
    supervisor: Mapped[str] = mapped_column(Text, nullable=False)  # their name, as the person typed it
    supervisor_contact: Mapped[str | None] = mapped_column(Text)  # an email or a phone, if she has one; the owner's eyes only
    confirm_token: Mapped[str] = mapped_column(Text, nullable=False, unique=True)  # secrets.token_urlsafe(18)
    confirmed_at: Mapped[datetime | None] = mapped_column(TS)
    confirmed_minutes: Mapped[int | None] = mapped_column(Integer)  # the hours the supervisor confirmed; minutes stays the person's
    confirmer_name: Mapped[str | None] = mapped_column(Text)
    confirmer_title: Mapped[str | None] = mapped_column(Text)
    confirmer_organization: Mapped[str | None] = mapped_column(Text)
    confirmer_phone: Mapped[str | None] = mapped_column(Text)
    confirmer_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(TS, nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("minutes BETWEEN 1 AND 1440", name="minutes_in_a_day"),
        CheckConstraint("confirmed_minutes BETWEEN 1 AND 1440", name="confirmed_minutes_in_a_day"),
        Index("idx_logged_hours_user", "user_id", text("served_on DESC")),
    )
