"""Active Impact API assembly.

The FastAPI app serves the JSON API under /api and the no-build PWA from
public/. Routers are included first; StaticFiles is mounted last at / so the API
always wins and every other path falls through to the static shell.
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Header
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles

from app import db, live, social
from app.auth import bearer, current_user
from app.tokens import InsufficientBalance, auto_checkout
from app.auth import router as auth_router
from app.users import router as users_router
from app.projects import router as projects_router
from app.events import router as events_router
from app.checkin import router as checkin_router
from app.scan import router as scan_router
from app.tokens import router as tokens_router
from app.catalog import router as catalog_router
from app.images import router as images_router
from app.records import router as records_router
from app.locations import router as locations_router
from app.social import router as social_router
from app.push import router as push_router
from app.invites import router as invites_router

PUBLIC = Path(__file__).resolve().parent.parent / "public"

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
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app = FastAPI(title="Active Impact")


@app.exception_handler(InsufficientBalance)
async def _insufficient_balance(request, exc):
    """The ledger's overdraft guard surfaces uniformly as 409."""
    return JSONResponse({"detail": "insufficient_balance"}, status_code=409)


api = APIRouter(prefix="/api")


@api.get("/version")
def version():
    """Build token — the PWA reloads open tabs when this changes (fresh code)."""
    return {"version": VERSION}


@api.get("/me/stream", response_class=EventSourceResponse)
async def page_stream(
    user: dict = Depends(current_user), authorization: str | None = Header(default=None)
):
    """An open page's stream (G7), for any session, a guest's too: ``version``, the build,
    on connect; then ``unread``, the bell's count, on connect and each time it changes
    for me (app/live.py's 'bell'). Between, only a keepalive comment. Once my session is
    gone it ends, at its next count. The page holds it only while someone looks at it."""
    token = bearer(authorization)
    await asyncio.to_thread(live.listen)
    yield ServerSentEvent(event="version", data=VERSION)
    sent = None
    async for _ in live.changes("bell", user["id"]):
        count = await asyncio.to_thread(social.bell, token)
        if count is None:
            return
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
# requests first checks out the check-ins forgotten past their event's end
# (tokens.auto_checkout), so nothing it reads is still open that should not be.
for _domain in (auth_router, users_router, projects_router, events_router, checkin_router,
                scan_router, tokens_router, catalog_router, images_router, records_router,
                locations_router, social_router, push_router, invites_router):
    api.include_router(_domain, dependencies=[Depends(auto_checkout)])

app.include_router(api)

# The PWA. html=True serves index.html at /. Hash routing means the browser only
# ever requests / from the server, so no SPA fallback route is needed.
app.mount("/", NoCacheStatic(directory=str(PUBLIC), html=True), name="static")
