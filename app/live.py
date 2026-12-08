"""Live: a lead screen hears each check-in and check-out as it commits (F4).

Postgres says when an event's participations or RSVPs change: triggers NOTIFY
channel 'roster' with the event id (migrations 0018, 0019), whatever path made the
change. One
thread per process holds one connection that LISTENs, and wakes the streams open
on that event (GET /events/{id}/roster/stream, server-sent events). Nothing polls:
a stream sends only when something happened, and a keepalive comment otherwise.

A wake carries no data. The screen fetches the roster it already knows how to
read, so the roster endpoint stays its one source.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time

import psycopg

from app import db

log = logging.getLogger("live")

CHANNEL = "roster"

# event id -> the streams open on it, each (its loop, its asyncio.Event).
_streams: dict[int, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
_lock = threading.Lock()
_listening = threading.Event()
_thread: threading.Thread | None = None


def _wake(event_id: int | None) -> None:
    """Wake the streams on one event, or on all of them (None)."""
    with _lock:
        streams = [s for eid, ss in _streams.items() if event_id in (None, eid) for s in ss]
    for loop, changed in streams:
        try:
            loop.call_soon_threadsafe(changed.set)
        except RuntimeError:   # that loop has closed: its stream is going too
            pass


def _listen() -> None:
    while True:
        try:
            with psycopg.connect(db.DATABASE_URL, autocommit=True) as conn:
                conn.execute(f"LISTEN {CHANNEL}")
                _wake(None)   # whatever changed while nobody was listening
                _listening.set()
                for note in conn.notifies():
                    _wake(int(note.payload))
        except Exception:
            log.exception("the roster listener lost Postgres; listening again")
        time.sleep(1)


def listen() -> None:
    """Start this process's listener, once, and wait (briefly) until it listens, so
    a stream opened now misses nothing that commits after it."""
    global _thread
    with _lock:
        if _thread is None:
            _thread = threading.Thread(target=_listen, name="roster-listener", daemon=True)
            _thread.start()
    _listening.wait(5)


async def changes(event_id: int):
    """Yield once at once (the screen catches up), then once per change to the
    event's participations or RSVPs; changes that come together are one."""
    sub = (asyncio.get_running_loop(), asyncio.Event())
    with _lock:
        _streams.setdefault(event_id, set()).add(sub)
    try:
        while True:
            yield
            await sub[1].wait()
            sub[1].clear()
    finally:
        with _lock:
            streams = _streams[event_id]
            streams.discard(sub)
            if not streams:
                del _streams[event_id]
