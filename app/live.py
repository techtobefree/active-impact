"""Live: the server tells an open screen what changed, as it commits (F4, G7).

Postgres says what changed, whatever path made the change: triggers NOTIFY a
channel with the id of what changed.

- 'roster', an event id: its participations or RSVPs changed (migrations 0018,
  0019). The lead screen's stream wakes (GET /events/{id}/roster/stream).
- 'bell', a user id: a row that person's bell count reads changed (0022). Their
  open pages' stream wakes (GET /me/stream), counts, and sends the count only if
  it moved.

One thread per process holds one connection that LISTENs, and wakes the streams
open on that id. Nothing polls: a stream sends only when something happened, and
a keepalive comment otherwise; it holds no thread and no connection while it waits.

A wake carries no data. The stream reads what it sends from that thing's one source.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time

import psycopg

from app import db

log = logging.getLogger("live")

CHANNELS = ("roster", "bell")

# (channel, id) -> the streams open on it, each (its loop, its asyncio.Event).
_streams: dict[tuple[str, int], set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
_lock = threading.Lock()
_listening = threading.Event()
_thread: threading.Thread | None = None


def _wake(key: tuple[str, int] | None) -> None:
    """Wake the streams on one (channel, id), or on all of them (None)."""
    with _lock:
        if key is None:
            streams = [s for ss in _streams.values() for s in ss]
        else:   # one look-up, however many pages are open (5,000 followers, 5,000 wakes)
            streams = list(_streams.get(key, ()))
    for loop, changed in streams:
        try:
            loop.call_soon_threadsafe(changed.set)
        except RuntimeError:   # that loop has closed: its stream is going too
            pass


def _listen() -> None:
    lost = None   # since when this listener has been without Postgres
    while True:
        try:
            with psycopg.connect(db.DATABASE_URL, autocommit=True) as conn:
                for channel in CHANNELS:
                    conn.execute(f"LISTEN {channel}")
                if lost is not None:
                    log.warning("the live listener has Postgres again, after %.0f s",
                                time.monotonic() - lost)
                    lost = None
                _wake(None)   # whatever changed while nobody was listening
                _listening.set()
                for note in conn.notifies():
                    _wake((note.channel, int(note.payload)))
        except psycopg.Error as e:   # an outage says so once, not each second of it
            if lost is None:
                lost = time.monotonic()
                log.warning("the live listener lost Postgres (%s); trying again each second",
                            str(e).splitlines()[0])
        except Exception:
            log.exception("the live listener failed; listening again")
        time.sleep(1)


def listen() -> None:
    """Start this process's listener, once, and wait (briefly) until it listens, so
    a stream opened now misses nothing that commits after it."""
    global _thread
    with _lock:
        if _thread is None:
            _thread = threading.Thread(target=_listen, name="live-listener", daemon=True)
            _thread.start()
    _listening.wait(5)


async def changes(channel: str, key: int):
    """Yield once at once (the screen catches up), then once per change on
    (channel, key); changes that come together are one. The listener listens first."""
    await asyncio.to_thread(listen)
    sub = (asyncio.get_running_loop(), asyncio.Event())
    with _lock:
        _streams.setdefault((channel, key), set()).add(sub)
    try:
        while True:
            yield
            await sub[1].wait()
            sub[1].clear()
    finally:
        with _lock:
            streams = _streams[(channel, key)]
            streams.discard(sub)
            if not streams:
                del _streams[(channel, key)]
