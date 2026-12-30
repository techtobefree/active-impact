"""Images: base64 upload, authenticated streaming, and hard delete.

Photos live in Postgres as BYTEA (OVERVIEW.md D11). Uploads are base64-in-JSON
and only the owning entity's leader/poster may attach one; the decoded payload is
capped at 10 MB. Reads require auth (D12) and stream the raw bytes with a private
cache header; the frontend fetches with Bearer and builds a blob URL. Delete is a
hard delete -- nothing references image rows.

See docs/design/API.md § Images and DOMAIN.md (images table).
"""
from __future__ import annotations

import base64
import binascii
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from app import db
from app.auth import current_user
from app.deps import api_error

router = APIRouter()

ALLOWED_CONTENT_TYPES = ("image/jpeg", "image/png", "image/webp")
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB decoded (OVERVIEW.md Constants)
# Every photo together. They live in the database, each backup holds them all, and the server's disk
# is other apps' too, while anyone can start a project and put photos on it without end.
MAX_STORED_BYTES = 500 * 1024 * 1024


# ---- request body -----------------------------------------------------------

class ImageUpload(BaseModel):
    entity: Literal["project", "catalog_item", "event", "service_record"]
    entity_id: int
    content_type: str
    data_base64: str
    is_primary: bool = False


# ---- helpers ----------------------------------------------------------------

def decode_image_payload(content_type: str, data_base64: str) -> bytes:
    """Validate content-type, base64-decode, and enforce the 10 MB cap and the room in all.

    The single source of truth for image-payload gating, shared by POST /images
    and the one-shot service-record create (records.py) so both apply the same
    checks. Raises api_error(422 bad_content_type, empty included / 413 image_too_large / 507
    photos_full); returns the decoded bytes.
    """
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise api_error(422, "bad_content_type")
    try:
        data = base64.b64decode(data_base64)
    except (binascii.Error, ValueError):
        raise api_error(422, "bad_content_type")
    if not data:   # no image at all (the table's CHECK: size > 0)
        raise api_error(422, "bad_content_type")
    if len(data) > MAX_IMAGE_BYTES:
        raise api_error(413, "image_too_large")
    if db.query_one("SELECT COALESCE(SUM(size), 0) AS n FROM images")["n"] + len(data) > MAX_STORED_BYTES:
        raise api_error(507, "photos_full")
    return data


def _may_manage(entity: str, entity_id: int, user_id: int) -> bool:
    """True if user leads the project / posts the catalog item / authored the
    service record the image is on."""
    if entity == "project":
        return db.query_one(
            "SELECT 1 FROM project_leaders WHERE project_id = %s AND user_id = %s",
            (entity_id, user_id),
        ) is not None
    if entity == "event":
        # A user may manage an event's images iff they lead the event's project.
        return db.query_one(
            "SELECT 1 FROM project_leaders pl JOIN events e "
            "ON e.project_id = pl.project_id WHERE e.id = %s AND pl.user_id = %s",
            (entity_id, user_id),
        ) is not None
    if entity == "service_record":
        # A record's images belong to its author (SERVICE_LOG.md §8).
        return db.query_one(
            "SELECT 1 FROM service_records WHERE id = %s AND user_id = %s",
            (entity_id, user_id),
        ) is not None
    # catalog_item
    return db.query_one(
        "SELECT 1 FROM catalog_items WHERE id = %s AND poster_id = %s",
        (entity_id, user_id),
    ) is not None


def _get_image(image_id: int) -> dict | None:
    return db.query_one("SELECT * FROM images WHERE id = %s", (image_id,))


# ---- upload -----------------------------------------------------------------

@router.post("/images", status_code=201)
def upload_image(body: ImageUpload, user: dict = Depends(current_user)):
    # Only the owning entity's leader/poster may attach an image (covers a
    # missing entity too -- nobody manages a project/item that doesn't exist).
    if not _may_manage(body.entity, body.entity_id, user["id"]):
        code = "not_a_leader" if body.entity in ("project", "event") else "not_yours"
        raise api_error(403, code)

    data = decode_image_payload(body.content_type, body.data_base64)

    with db.tx() as c:
        has_primary = c.execute(
            "SELECT 1 FROM images WHERE entity = %s AND entity_id = %s "
            "AND is_primary = true",
            (body.entity, body.entity_id),
        ).fetchone() is not None
        # Force-set primary, or become primary automatically when none exists yet.
        make_primary = body.is_primary or not has_primary
        if make_primary and has_primary:
            c.execute(
                "UPDATE images SET is_primary = false "
                "WHERE entity = %s AND entity_id = %s AND is_primary = true",
                (body.entity, body.entity_id),
            )
        row = c.execute(
            "INSERT INTO images(entity, entity_id, content_type, bytes, size, "
            "uploaded_by, is_primary) VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "RETURNING id",
            (
                body.entity,
                body.entity_id,
                body.content_type,
                data,  # psycopg3 adapts a bytes object to BYTEA
                len(data),
                user["id"],
                make_primary,
            ),
        ).fetchone()
    return {"id": row["id"]}


# ---- set primary (cover) ----------------------------------------------------

@router.post("/images/{image_id}/primary")
def set_primary(image_id: int, user: dict = Depends(current_user)):
    """Make this image the entity's cover; unset the others, in one tx.

    Only the owning entity's leader/poster may set the cover (reuses _may_manage).
    """
    row = _get_image(image_id)
    if not row:
        raise api_error(404, "not_found")
    if not _may_manage(row["entity"], row["entity_id"], user["id"]):
        code = "not_a_leader" if row["entity"] in ("project", "event") else "not_yours"
        raise api_error(403, code)
    with db.tx() as c:
        c.execute(
            "UPDATE images SET is_primary = (id = %s) "
            "WHERE entity = %s AND entity_id = %s",
            (image_id, row["entity"], row["entity_id"]),
        )
    return {"id": image_id, "entity": row["entity"],
            "entity_id": row["entity_id"], "is_primary": True}


# ---- stream (auth required) -------------------------------------------------

@router.get("/images/{image_id}")
def get_image(image_id: int, user: dict = Depends(current_user)):
    row = _get_image(image_id)
    if not row:
        raise api_error(404, "not_found")
    if row["entity"] == "service_record":
        # A record's photo answers as the record does: 404 once reports have hidden it.
        from app.records import _visible_record  # records imports this module
        _visible_record(row["entity_id"])
    return Response(
        content=bytes(row["bytes"]),
        media_type=row["content_type"],
        headers={"Cache-Control": "private, max-age=86400"},
    )


# ---- delete -----------------------------------------------------------------

@router.delete("/images/{image_id}", status_code=204)
def delete_image(image_id: int, user: dict = Depends(current_user)):
    row = _get_image(image_id)
    if not row:
        raise api_error(404, "not_found")
    allowed = row["uploaded_by"] == user["id"] or _may_manage(
        row["entity"], row["entity_id"], user["id"]
    )
    if not allowed:
        raise api_error(403, "not_yours")
    with db.tx() as c:
        c.execute("DELETE FROM images WHERE id = %s", (image_id,))
    return Response(status_code=204)
