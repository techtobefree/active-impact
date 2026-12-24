"""Catalog items (offers/needs) and the claim that redeems one.

An offer is a standing, priced good/service (0 = free); a need is unpriced and
receives tips, not claims. Only active, in-quantity offers can be claimed.

**A claim has no lifecycle** (T11). Claiming *is* the redemption: one transaction
snapshots the price, burns it, decrements quantity, auto-closes at 0, and writes
the claim already settled. There is nothing to accept, decline or cancel,
because a listing is binding until the poster withdraws it (T6) -- a poster who
could refuse an individual would hold a veto the domain says they do not have.

**The tokens are destroyed, not paid** (T12). The poster's return is the burn
itself: a public record that this much service was honoured here (T5).

**An offer can be open until a time** its poster picks (``open_until``): day-old bread
goes at 7. Past it the clock closes it (close_ended), as Close listing would.

**A claim is news for the poster** (SOCIAL.md S18): who claimed what, in their
bell and on their phone, so they know to set it aside. It is addressed to them
like an invite, never public activity, and derived from the claim itself.

See docs/design/API.md § Catalog and DOMAIN.md (invariants I7, I8, I10).
"""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator

from app import db, push, serializers, tokens
from app.auth import current_user
from app.deps import Page, When, api_error, pagination

router = APIRouter()
log = logging.getLogger(__name__)


# ---- request bodies ---------------------------------------------------------

class CatalogCreate(BaseModel):
    kind: Literal["offer", "need"]
    title: str
    description: str | None = None
    price_tokens: int | None = Field(default=None, ge=0)
    quantity: int | None = Field(default=None, gt=0)
    open_until: When | None = None

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str) -> str:
        v = v.strip()
        if not (1 <= len(v) <= 120):
            raise ValueError("title must be 1-120 characters")
        return v

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 10000:
            raise ValueError("description too long")
        return v


class CatalogUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    price_tokens: int | None = Field(default=None, ge=0)
    quantity: int | None = Field(default=None, gt=0)
    open_until: When | None = None
    status: Literal["active", "closed"] | None = None

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not (1 <= len(v) <= 120):
            raise ValueError("title must be 1-120 characters")
        return v

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 10000:
            raise ValueError("description too long")
        return v


# ---- helpers ----------------------------------------------------------------

def close_ended() -> None:
    """Close every offer whose open_until has come, as its poster's Close listing would.

    Runs first in every API request beside tokens.auto_checkout (app/main.py), so whatever
    a request reads is already past it, on the database's clock (a sim world's jumps hold).
    One statement over idx_catalog_open_until; it never takes the request down with it."""
    try:
        with db.tx() as c:
            c.execute(
                "UPDATE catalog_items SET status = 'closed', updated_at = now() "
                "WHERE status = 'active' AND open_until <= now()"
            )
    except Exception:
        log.exception("could not close the offers past their open_until")


def _ended(c, when) -> bool:
    """A listing could not be open until ``when``: it has come, on the database's clock."""
    return when is not None and c.execute("SELECT %s::timestamptz <= now() AS e", (when,)).fetchone()["e"]


def _get_item(item_id: int) -> dict | None:
    return db.query_one("SELECT * FROM catalog_items WHERE id = %s", (item_id,))


def claim_brief(claim: dict) -> dict:
    """A claim on its own (claimant + the price that was burned for it)."""
    return {
        "id": claim["id"],
        "item_id": claim["item_id"],
        "claimant": serializers.user_brief(claim["claimant_id"]),
        "price_tokens": claim["price_tokens"],
        "status": claim["status"],
        "created_at": claim["created_at"],
        "decided_at": claim["decided_at"],
    }


def claim_full(claim: dict, item_row: dict) -> dict:
    """A claim with its item card -- covers both counterparties (poster + claimant)."""
    out = claim_brief(claim)
    out["item"] = serializers.item_card(item_row)
    return out


def _item_detail(row: dict, user: dict) -> dict:
    """item_card + description, image_ids, my_claim, and the poster's burn tally."""
    iid = row["id"]
    out = serializers.item_card(row)
    out["description"] = row["description"]
    out["image_ids"] = [
        r["id"]
        for r in db.query(
            "SELECT id FROM images WHERE entity = 'catalog_item' AND entity_id = %s "
            "ORDER BY id",
            (iid,),
        )
    ]
    # The viewer's most recent claim. Nothing to prefer by status any more:
    # every claim is settled, so the newest one is the live proof.
    mine = db.query_one(
        "SELECT * FROM catalog_claims WHERE item_id = %s AND claimant_id = %s "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (iid, user["id"]),
    )
    out["my_claim"] = claim_brief(mine) if mine else None
    if row["poster_id"] == user["id"]:
        # What the poster gets instead of payment (T5). Two separate truths, on
        # purpose: the count comes from the claims, the tokens from the ledger --
        # pre-T12 redemptions were paid rather than burned, and this must not
        # quietly recount them as burns.
        out["redeemed_count"] = int(
            db.query_one(
                "SELECT COUNT(*) AS c FROM catalog_claims "
                "WHERE item_id = %s AND status = 'redeemed'",
                (iid,),
            )["c"]
        )
        out["burned_tokens"] = int(
            db.query_one(
                "SELECT COALESCE(SUM(amount), 0) AS s FROM token_entries "
                "WHERE kind = 'burn' AND catalog_item_id = %s",
                (iid,),
            )["s"]
        )
    return out


# ---- catalog items ----------------------------------------------------------

@router.get("/catalog")
def list_catalog(
    kind: str | None = Query(default=None),
    q: str | None = Query(default=None),
    mine: bool = Query(default=False),
    poster: int | None = Query(default=None),
    status: str = Query(default="active"),
    page: Page = Depends(pagination),
    user: dict = Depends(current_user),
):
    """item_card[] for a filter, newest first, paginated."""
    where = ["status = %s"]
    params: list = [status]
    if kind:
        where.append("kind = %s")
        params.append(kind)
    if mine or poster is not None:
        where.append("poster_id = %s")
        params.append(user["id"] if mine else poster)
    if q:
        where.append("(title ILIKE %s OR description ILIKE %s)")
        like = f"%{q}%"
        params += [like, like]
    sql = (
        "SELECT * FROM catalog_items WHERE "
        + " AND ".join(where)
        + " ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s"
    )
    params += [page.limit, page.offset]
    rows = db.query(sql, params)
    return [serializers.item_card(r) for r in rows]


@router.post("/catalog", status_code=201)
def create_catalog(body: CatalogCreate, user: dict = Depends(current_user)):
    # Every offer is priced (0 = free); a need is never priced.
    if body.kind == "offer" and body.price_tokens is None:
        raise api_error(422, "price_required")
    if body.kind == "need" and body.price_tokens is not None:
        raise api_error(422, "price_on_need")
    with db.tx() as c:
        if _ended(c, body.open_until):
            raise api_error(422, "open_until_past")
        row = c.execute(
            "INSERT INTO catalog_items"
            "(poster_id, kind, title, description, price_tokens, quantity, open_until) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (
                user["id"],
                body.kind,
                body.title,
                body.description or "",
                body.price_tokens,
                body.quantity,
                body.open_until,
            ),
        ).fetchone()
    return _item_detail(row, user)


@router.get("/catalog/{item_id}")
def get_catalog(item_id: int, user: dict = Depends(current_user)):
    row = _get_item(item_id)
    if not row:
        raise api_error(404, "not_found")
    return _item_detail(row, user)


@router.patch("/catalog/{item_id}")
def update_catalog(
    item_id: int, body: CatalogUpdate, user: dict = Depends(current_user)
):
    row = _get_item(item_id)
    if not row:
        raise api_error(404, "not_found")
    if row["poster_id"] != user["id"]:
        raise api_error(403, "not_yours")

    data = body.model_dump(exclude_unset=True)
    # Drop explicit nulls for NOT NULL columns so {"title": null} is a no-op, not a 500.
    data = {k: v for k, v in data.items() if not (k in ("title", "description", "status") and v is None)}
    # Guard the item's kind/price invariant so a bad edit can't hit the DB CHECK.
    if "price_tokens" in data:
        if row["kind"] == "need" and data["price_tokens"] is not None:
            raise api_error(422, "price_on_need")
        if row["kind"] == "offer" and data["price_tokens"] is None:
            raise api_error(422, "price_required")

    if not data:
        return _item_detail(row, user)

    sets = ", ".join(f"{k} = %s" for k in data)
    params = list(data.values()) + [item_id]
    with db.tx() as c:
        # An offer with none left is closed (I10): open, a claim on it could take none.
        # Read under the claims' row lock, so a last unit claimed meanwhile counts.
        now = c.execute(
            "SELECT quantity, status, open_until FROM catalog_items WHERE id = %s FOR UPDATE",
            (item_id,),
        ).fetchone()
        if data.get("status", now["status"]) == "active":
            if data.get("quantity", now["quantity"]) == 0:
                raise api_error(409, "quantity_exhausted")
            # Open again, or still, only with its time ahead (or none).
            if _ended(c, data.get("open_until", now["open_until"])):
                raise api_error(422, "open_until_past")
        c.execute(
            f"UPDATE catalog_items SET {sets}, updated_at = now() WHERE id = %s",
            params,
        )
    return _item_detail(_get_item(item_id), user)


# ---- claims -----------------------------------------------------------------

@router.post("/catalog/{item_id}/claim", status_code=201)
def create_claim(item_id: int, user: dict = Depends(current_user)):
    """Claim = redeem. One transaction, settled when it returns.

    Every check that guards the settlement is re-run INSIDE the row lock: the
    cheap ones above it only save a round trip. Two people going for the last
    unit at once both pass the first read; only one gets past `FOR UPDATE`.
    """
    item = _get_item(item_id)
    if not item:
        raise api_error(404, "not_found")
    if item["kind"] != "offer":
        raise api_error(409, "not_claimable")
    if item["poster_id"] == user["id"]:
        raise api_error(409, "own_item")
    if item["status"] != "active":
        raise api_error(409, "item_closed")

    with db.tx() as c:
        it = c.execute(
            "SELECT * FROM catalog_items WHERE id = %s FOR UPDATE", (item_id,)
        ).fetchone()
        # Withdrawn, the last unit went to somebody else while we read, or its time came
        # since this request's close_ended.
        if it["status"] != "active" or _ended(c, it["open_until"]):
            raise api_error(409, "item_closed")

        # decided_at is stamped at insert: there is no later moment to stamp it.
        claim = c.execute(
            "INSERT INTO catalog_claims"
            "(item_id, claimant_id, price_tokens, status, decided_at) "
            "VALUES (%s, %s, %s, 'redeemed', now()) RETURNING *",
            (item_id, user["id"], it["price_tokens"]),
        ).fetchone()

        # The price as it stands right now -- a later edit never reprices this.
        # Too poor to redeem rolls the whole thing back: no claim, no decrement.
        if it["price_tokens"] > 0:
            tokens.burn(
                c, user["id"], it["price_tokens"],
                claim_id=claim["id"], catalog_item_id=it["id"],
            )

        if it["quantity"] is not None:
            new_q = it["quantity"] - 1
            # Auto-close when the last unit goes (I10); 0 is stored truthfully.
            c.execute(
                "UPDATE catalog_items SET quantity = %s, status = %s, updated_at = now() "
                "WHERE id = %s",
                (new_q, "closed" if new_q == 0 else it["status"], it["id"]),
            )

    # After the commit (P5): the poster hears who claimed what.
    if db.query_one(f"SELECT 1 {_HEARD_CLAIMS} AND cc.id = %s", (it["poster_id"], claim["id"])):
        push.send_to(it["poster_id"], {
            "title": user["display_name"],
            "body": f"claimed {it['title']}",
            "url": f"#/catalog/{item_id}",
        })
    return claim_full(claim, _get_item(item_id))


@router.get("/claims")
def list_claims(
    role: str = Query(default="claimant"),
    status: str | None = Query(default=None),
    page: Page = Depends(pagination),
    user: dict = Depends(current_user),
):
    """What I redeemed (claimant, default) or what was redeemed from me (poster)."""
    params: list = [user["id"]]
    if role == "poster":
        sql = (
            "SELECT cc.* FROM catalog_claims cc "
            "JOIN catalog_items ci ON ci.id = cc.item_id "
            "WHERE ci.poster_id = %s"
        )
    else:  # claimant (default)
        sql = "SELECT cc.* FROM catalog_claims cc WHERE cc.claimant_id = %s"
    if status:
        sql += " AND cc.status = %s"
        params.append(status)
    sql += " ORDER BY cc.created_at DESC, cc.id DESC LIMIT %s OFFSET %s"
    params += [page.limit, page.offset]
    rows = db.query(sql, params)
    return [claim_full(r, _get_item(r["item_id"])) for r in rows]


# ---- as a notification source (S18) -----------------------------------------

# The claims on one poster's offers that are news to them, for the phone, the bell and its count.
# Not a claimant they have blocked (S15: a block means stop reaching me): the claim still stands,
# as the offer's page and /claims show. Binds one param: the poster's id.
_HEARD_CLAIMS = (
    "FROM catalog_claims cc JOIN catalog_items ci ON ci.id = cc.item_id "
    "WHERE ci.poster_id = %s AND NOT EXISTS (SELECT 1 FROM blocks b "
    "  WHERE b.blocker_id = ci.poster_id AND b.blocked_id = cc.claimant_id)"
)

def news_for(user_id: int, limit: int, offset: int) -> list[dict]:
    """Claims on my offers, newest first, as notification cards.

    Shaped like an activity_card so one renderer draws it: ``kind`` is
    ``claimed``, the actor is the claimant, and ``item`` is what they claimed.
    """
    rows = db.query(
        "SELECT h.id, h.created_at, h.item_id, h.title, "
        "       u.id AS actor_id, u.display_name, u.email "
        f"FROM (SELECT cc.id, cc.created_at, cc.claimant_id, ci.id AS item_id, ci.title {_HEARD_CLAIMS}) h "
        "JOIN users u ON u.id = h.claimant_id "
        "ORDER BY h.created_at DESC, h.id DESC LIMIT %s OFFSET %s",
        (user_id, limit, offset),
    )
    return [
        {
            "id": f"claim-{r['id']}",
            "kind": "claimed",
            "actor": {
                "id": r["actor_id"],
                "display_name": r["display_name"],
                "is_guest": r["email"] is None,
            },
            "created_at": r["created_at"],
            "event": None,
            "record": None,
            "project": None,
            "item": {"id": r["item_id"], "title": r["title"]},
        }
        for r in rows
    ]


def unread_count(user: dict) -> int:
    """Claims on my offers since I last opened the bell: the one watermark."""
    row = db.query_one(
        f"SELECT COUNT(*) AS c {_HEARD_CLAIMS} "
        "AND (%s::timestamptz IS NULL OR cc.created_at > %s::timestamptz)",
        (user["id"], user["notifications_seen_at"], user["notifications_seen_at"]),
    )
    return int(row["c"])


# There is no accept, decline or cancel. Claiming already settled it (T11), and
# an accepted claim's tokens are gone (T12) -- there is no undo to offer either
# side. The poster's control is PATCH status='closed', which is forward-only.
