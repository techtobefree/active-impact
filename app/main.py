"""Active Impact API assembly.

The FastAPI app serves the JSON API under /api and the no-build PWA from
public/. Routers are included first; StaticFiles is mounted last at / so the API
always wins and every other path falls through to the static shell.
"""
from __future__ import annotations

import asyncio
import html
import logging
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from app import access, db, live, social
from app.serializers import IS_OVER, who_can_come
from app.auth import bearer, current_user
from app.tokens import InsufficientBalance, auto_checkout
from app.auth import router as auth_router
from app.users import router as users_router
from app.projects import router as projects_router
from app.events import router as events_router
from app.checkin import router as checkin_router
from app.scan import router as scan_router
from app.tokens import router as tokens_router
from app.catalog import close_ended, router as catalog_router
from app.images import router as images_router
from app.records import router as records_router
from app.locations import router as locations_router
from app.social import router as social_router
from app.push import router as push_router
from app.invites import router as invites_router
from app.hours import router as hours_router

PUBLIC = Path(__file__).resolve().parent.parent / "public"
log = logging.getLogger("live")

# The pages' streams count their bells here, two at a time. A wake of every open page (a
# person many follow RSVPs, the listener back from losing Postgres) queues here, holding no
# thread and no connection, and leaves the pool and the CPU to ordinary requests: 500 pages
# woken at once, counting on every thread there was, held the feed for 4 s.
_counting = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bell")

# The build: the commit deploy.sh shipped (VERSION, docker-compose.prod.yml), else when this process
# started (dev). An open page hears it from its stream (/api/me/stream) and reloads on a new one.
VERSION = os.environ.get("VERSION") or str(int(time.time()))


class NoCacheStatic(StaticFiles):
    """Static files that must be revalidated on every load.

    The PWA's own service worker handles offline/perf caching (cache-first, bumped
    by version). At the HTTP layer we send `Cache-Control: no-cache` so browsers
    always revalidate and pick up new app code immediately after a deploy — no
    stale bundle when the service worker isn't active (first visit / dev / update).
    """

    async def get_response(self, path, scope):
        try:
            resp = await super().get_response(path, scope)
        except HTTPException as e:
            # A page's path that is no file, a link with its # dropped (/projects/1): the app, at
            # that route (/#/projects/1), whose own screen for a route it does not know takes the
            # rest. Not the API's, nor a file's (a name with a dot), which stay 404.
            last = path.rsplit("/", 1)[-1]
            if e.status_code != 404 or path.split("/", 1)[0] == "api" or "." in last:
                raise
            return RedirectResponse("/#/" + path)
        resp.headers["Cache-Control"] = "no-cache"
        if path.startswith(".well-known/"):
            # Public discovery documents, read by other sites' scripts: NIP-05 asks a domain to
            # serve nostr.json with this, else a Nostr app in a browser cannot verify _@ its domain.
            resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp


app = FastAPI(title="Active Impact")
app.add_middleware(access.AccessLog)
if os.environ.get("ACCESS_LOG"):
    access.to_file(os.environ["ACCESS_LOG"])


@app.exception_handler(InsufficientBalance)
async def _insufficient_balance(request, exc):
    """The ledger's overdraft guard surfaces uniformly as 409."""
    return JSONResponse({"detail": "insufficient_balance"}, status_code=409)


@app.exception_handler(psycopg.errors.NumericValueOutOfRange)
async def _out_of_range(request, exc):
    """A number past what its column holds (a price past 2^31) is bad input, refused where it
    reaches the database, which alone knows each column's size: once for every body."""
    return JSONResponse({"detail": "out_of_range"}, status_code=422)


def _finite(value) -> bool:
    """No NaN or Infinity anywhere in a body as Python parsed it."""
    if isinstance(value, dict):
        return all(_finite(v) for v in value.values())
    if isinstance(value, list):
        return all(_finite(v) for v in value)
    return not isinstance(value, float) or math.isfinite(value)


async def standard_json(request: Request):
    """Every body is JSON as the standard has it (RFC 8259), which has no NaN or Infinity, though
    Python's parser takes both (and a number too big for a double as Infinity). One in a field
    that refused it went to a 422 that could not be written, as it echoes the input; one in a field
    that took it, on to a column. Each was a 500. Refused here once for every body, as FastAPI
    refuses a body that is not JSON."""
    if "json" not in (request.headers.get("content-type") or ""):
        return
    try:
        body = await request.json()  # as FastAPI read it, kept on the request
    except ValueError:
        return  # no JSON at all: the route's own reading says so, if it reads one
    if not _finite(body):
        raise RequestValidationError([{
            "type": "json_invalid", "loc": ("body", 0), "msg": "JSON decode error", "input": {},
            "ctx": {"error": "NaN and Infinity are not JSON"}}])


api = APIRouter(prefix="/api")


@api.get("/version")
def version():
    """Build token — the PWA reloads open tabs when this changes (fresh code)."""
    return {"version": VERSION}


@api.get("/me/stream", response_class=EventSourceResponse)
async def page_stream(
    user: dict = Depends(current_user), authorization: str | None = Header(default=None)
):
    """An open page's stream (G7), for any session, a guest's too: on connect, once it has
    counted, ``version`` (the build) and ``unread`` (the bell's count); then ``unread`` each
    time it changes for me (app/live.py's 'bell'). Between, only a keepalive comment. Once
    my session is gone it ends at its next count; a count that fails ends it with a line in
    the log. The page holds it only while someone looks at it."""
    token = bearer(authorization)
    sent = None
    async for _ in live.changes("bell", user["id"]):
        try:
            count = await asyncio.get_running_loop().run_in_executor(_counting, social.bell, token)
        except psycopg.Error as e:   # the pool empty, the database down: the page comes back
            log.warning("a page's stream could not count its bell, so it ends: %s",
                        str(e).splitlines()[0])
            return
        if count is None:
            return
        if sent is None:   # it speaks once it has counted: the page's backoff resets on it
            yield ServerSentEvent(event="version", data=VERSION)
        if count != sent:
            sent = count
            yield ServerSentEvent(event="unread", data=count)


@api.get("/health")
def health():
    """Liveness + DB probe. Target of the compose healthcheck and smoke test."""
    try:
        db.query("SELECT 1")
        return {"ok": True, "db": True}
    except Exception:
        return JSONResponse({"ok": False, "db": False}, status_code=503)


# Each module owns full sub-paths (no per-router prefix) so cross-cutting paths
# like /participations and /claims can live with their domain module. Each of their
# requests first has its body be JSON (standard_json), then checks out the check-ins
# forgotten past their event's end (tokens.auto_checkout) and closes the offers past their
# open_until (catalog.close_ended), so nothing it reads is still open that should not be.
for _domain in (auth_router, users_router, projects_router, events_router, checkin_router,
                scan_router, tokens_router, catalog_router, images_router, records_router,
                locations_router, social_router, push_router, invites_router, hours_router):
    api.include_router(_domain, dependencies=[Depends(standard_json), Depends(auto_checkout),
                                              Depends(close_ended)])

app.include_router(api)

@app.get("/projects/{project_id:int}", include_in_schema=False)
def project_card(project_id: int):
    """A project's shared link: the app's page, its card (og: lines) the project's name, and its
    next event's place (its latest's, all over) and who can come before its description, so a text
    or a post shows what, where and for whom (human's student walk, and their MLK Day walk, 12-20). The page opens the app at the project (its
    script); the card's day is in the sender's words, by Share, as only their phone knows their
    time zone. No such project: the app at that route, which says so."""
    p = db.query_one(
        f"""SELECT p.title, p.description, p.min_age, p.adult_under, e.location_text FROM projects p
            LEFT JOIN LATERAL (SELECT e.location_text FROM events e WHERE e.project_id = p.id
                               ORDER BY {IS_OVER}, CASE WHEN NOT {IS_OVER} THEN e.starts_at END,
                                        e.starts_at DESC LIMIT 1) e ON true
            WHERE p.id = %s""", (project_id,))
    if p is None:
        return RedirectResponse(f"/#/projects/{project_id}")
    about = " ".join(p["description"].split())
    if len(about) > 200:
        about = about[:199].rsplit(" ", 1)[0] + "…"
    words = ". ".join(w for w in ((p["location_text"] or "").strip(),
                                  who_can_come(p["min_age"], p["adult_under"]), about) if w)
    page = (PUBLIC / "index.html").read_text()
    site = re.search(r'<meta property="og:url" content="([^"]*)"', page)[1]
    for prop, value in (("og:title", p["title"]), ("og:description", words or None),
                        ("og:url", f"{site}projects/{project_id}")):
        if value:
            page = re.sub(rf'(<meta property="{prop}" content=")[^"]*', lambda m: m[1] + html.escape(value),
                          page, count=1)
    return HTMLResponse(page, headers={"Cache-Control": "no-cache"})


# The PWA. html=True serves index.html at /. Hash routing means the browser asks the server
# for / alone; a link with its # dropped (/projects/1) is sent to the app at that route
# (NoCacheStatic).
app.mount("/", NoCacheStatic(directory=str(PUBLIC), html=True), name="static")
