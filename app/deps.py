"""Shared FastAPI dependencies and error helper.

Errors are FastAPI-native: HTTPException(status, detail=code) serializes to
{"detail": "<snake_case_code>"} exactly as the API contract specifies.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import HTTPException, Query
from pydantic import AfterValidator


def api_error(status: int, code: str) -> HTTPException:
    """Build a {"detail": code} error. Raise the return value."""
    return HTTPException(status_code=status, detail=code)


def _in_reach(t: datetime) -> datetime:
    if not 2000 <= t.year <= 2100:
        raise ValueError("pick a year from 2000 to 2100")
    return t


# Every moment a person sends us (an event's start, an offer's end). One at either end of the
# calendar was stored, then failed every list that read it: the hour taken off a start, or the
# shift to another zone, left Python's years.
When = Annotated[datetime, AfterValidator(_in_reach)]


@dataclass
class Page:
    limit: int
    offset: int


def pagination(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Page:
    """Shared list pagination: ?limit (default 50, max 100) & ?offset."""
    return Page(limit=limit, offset=offset)
