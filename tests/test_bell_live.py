"""The server tells an open page what changed; no page asks on a timer (G7).

A page holds one stream while someone is looking at it, GET /api/me/stream: the build
it is talking to, and the bell's count each time it changes for that person. The
triggers (migration 0022) wake a person's streams on any change to a row the bell
reads; the stream counts, and writes only a count that differs from the last it sent.
A new deploy reaches an open page as its stream comes back to the new server.
"""
from __future__ import annotations

import contextlib
import socket
import threading
import time

import httpx2
import pytest

from app import db, live
from tests.test_rsvp import first_event, make_project


# The stream never ends, so the server half runs on a real server (conftest's live_server).

def _events(lines):
    """(name, data) of each server-sent event, skipping keepalive comments."""
    name = data = None
    for line in lines:
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data = line.split(":", 1)[1].strip()
        elif line == "" and name:
            yield name, data
            name = data = None


def _open(h, token):
    return h.stream("GET", "/api/me/stream", headers={"Authorization": "Bearer " + token})


def _unread(events):
    name, data = next(events)
    assert name == "unread", (name, data)
    return int(data)


def _event(owner):
    return first_event(make_project(owner))["id"]


def test_the_page_stream_says_the_build_then_the_bell_on_connect(api, live_server):
    """A guest has the bell, so a guest's page has the stream too."""
    from app.main import VERSION

    guest = api.post("/api/auth/guest").json()["token"]
    with httpx2.Client(base_url=live_server, timeout=5) as h, _open(h, guest) as s:
        assert s.status_code == 200
        assert s.headers["content-type"].startswith("text/event-stream")
        events = _events(s.iter_lines())
        assert next(events) == ("version", f'"{VERSION}"')
        assert _unread(events) == 0


def test_the_stream_speaks_only_when_the_count_changed(register, live_server):
    """Following June and her new project wake Ken's stream (the triggers wake wide), but
    his count is still 0, so nothing is sent: the next word is her RSVP's 1."""
    ken, _k, token = register("ken_bell")
    june, ju, _ = register("june_bell")
    rosa, _r, _ = register("rosa_bell")
    eid = _event(rosa)

    with httpx2.Client(base_url=live_server, timeout=5) as h, _open(h, token) as s:
        events = _events(s.iter_lines())
        assert next(events)[0] == "version"
        assert _unread(events) == 0
        assert ken.post(f"/api/users/{ju['id']}/follow").status_code == 200
        make_project(june)                                    # created_project: not on the bell
        assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
        assert _unread(events) == 1


def test_each_source_of_the_bell_and_each_thing_that_hides_one_moves_the_stream(register, live_server):
    hector, hu, token = register("hector_bell")
    denise, _d, _ = register("denise_bell")
    rosa, ru, _ = register("rosa_bell2")
    june, ju, _ = register("june_bell2")
    item = hector.post("/api/catalog", json={"kind": "offer", "title": "Bread", "price_tokens": 0}).json()
    pid = make_project(rosa)["id"]
    eid = _event(denise)
    assert hector.post(f"/api/users/{ru['id']}/follow").status_code == 200
    assert hector.post(f"/api/users/{ju['id']}/follow").status_code == 200

    with httpx2.Client(base_url=live_server, timeout=5) as h, _open(h, token) as s:
        events = _events(s.iter_lines())
        assert next(events)[0] == "version"
        assert _unread(events) == 0

        assert denise.post(f"/api/catalog/{item['id']}/claim").status_code == 201
        assert _unread(events) == 1                           # a claim on my offer
        r = rosa.post(f"/api/projects/{pid}/invite", json={"user_ids": [hu["id"]]})
        assert r.status_code == 200, r.text
        assert _unread(events) == 2                           # an invitation to me
        assert hector.post("/api/notifications/seen").status_code == 200
        assert _unread(events) == 0                           # the watermark
        assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
        assert _unread(events) == 1                           # someone I follow
        assert hector.patch("/api/me", json={"notify_activity": False}).status_code == 200
        assert _unread(events) == 0                           # the switch
        assert hector.patch("/api/me", json={"notify_activity": True}).status_code == 200
        assert _unread(events) == 1
        assert june.post(f"/api/users/{hu['id']}/block").status_code == 200
        assert _unread(events) == 0                           # she blocked me


def test_a_leaders_open_page_hears_who_is_coming(register, live_server):
    """SOCIAL.md S21: the rsvp of someone they do not follow moves the organizer's bell."""
    rosa, _r, token = register("rosa_lead_bell")
    june, _j, _ = register("june_lead_bell")
    eid = _event(rosa)
    with httpx2.Client(base_url=live_server, timeout=5) as h, _open(h, token) as s:
        events = _events(s.iter_lines())
        assert next(events)[0] == "version"
        assert _unread(events) == 0
        assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
        assert _unread(events) == 1
        assert june.delete(f"/api/events/{eid}/rsvp").status_code == 200
        assert _unread(events) == 0


def test_a_stream_whose_session_is_gone_ends_when_it_next_counts(register, live_server):
    ken, _k, token = register("ken_gone")
    with httpx2.Client(base_url=live_server, timeout=5) as h, _open(h, token) as s:
        events = _events(s.iter_lines())
        assert next(events)[0] == "version"
        assert _unread(events) == 0
        assert ken.post("/api/auth/logout").status_code == 204
        assert list(events) == []                             # it ended, and said nothing


def test_an_open_stream_holds_no_thread_and_no_database_connection(register, live_server):
    tokens = [register(f"many_{i}")[2] for i in range(6)]

    def held():
        return threading.active_count(), db.query_one(
            "SELECT COUNT(*) AS c FROM pg_stat_activity WHERE datname = current_database()")["c"]

    with httpx2.Client(base_url=live_server, timeout=5) as h, contextlib.ExitStack() as open_:
        for i, token in enumerate(tokens):
            events = _events(open_.enter_context(_open(h, token)).iter_lines())
            assert next(events)[0] == "version"
            assert _unread(events) == 0
            if i == 0:
                one = held()
        threads, conns = held()                               # six open, and no more held
        assert threads <= one[0] and conns <= one[1]          # than with one


def test_every_table_the_bell_reads_wakes_it(register, monkeypatch):
    """What the stream counts reads these tables, as Postgres plans it; each has a trigger
    that NOTIFYs 'bell'. A source added to the bell that reads a table no trigger wakes
    fails here, by the table's name, rather than leaving open pages silently stale."""
    from app import social

    _c, _u, token = register("reader_bell")
    said = []
    real = db.query

    def query(sql, params=None):
        said.append((sql, params))
        return real(sql, params)

    monkeypatch.setattr(db, "query", query)
    assert social.bell(token) == 0
    monkeypatch.setattr(db, "query", real)

    def relations(plan):
        if isinstance(plan, dict):
            if "Relation Name" in plan:
                yield plan["Relation Name"]
            for v in plan.values():
                yield from relations(v)
        elif isinstance(plan, list):
            for v in plan:
                yield from relations(v)

    read = {t for sql, params in said
            for t in relations(db.query_one("EXPLAIN (FORMAT JSON) " + sql, params)["QUERY PLAN"])}
    assert {"activities", "invites", "catalog_claims", "sessions"} <= read
    wakes = {r["t"] for r in db.query(
        "SELECT DISTINCT c.relname AS t FROM pg_trigger tg "
        "JOIN pg_class c ON c.oid = tg.tgrelid JOIN pg_proc p ON p.oid = tg.tgfoid "
        "WHERE NOT tg.tgisinternal AND p.prosrc LIKE %s", ("%'bell'%",))}
    assert read - wakes == set(), f"the bell reads {sorted(read - wakes)}, which wake no one"


# ---- what the hunt found (G7) -------------------------------------------------

def test_a_wake_costs_the_same_however_many_pages_are_open(monkeypatch):
    """5,000 followers RSVP's wakes, none of them with a page open: the listener looks each
    up, rather than going through every open page for each (2,000 open took 1.5 s)."""
    import asyncio

    loop = asyncio.new_event_loop()
    monkeypatch.setattr(live, "_streams", {("bell", i): {(loop, asyncio.Event())} for i in range(2000)})
    start = time.perf_counter()
    for k in range(5000):
        live._wake(("bell", 10**6 + k))
    assert time.perf_counter() - start < 0.15
    loop.close()


def test_a_count_that_fails_says_nothing_and_ends_with_one_line(register, live_server, monkeypatch, caplog):
    """The page resets its backoff when the server speaks. Had the build gone first, a count
    that keeps failing (the pool empty, the database down) would bring every page back
    within a second, for ever: so the stream speaks only once it has counted."""
    import psycopg

    from app import social

    def down(token):
        raise psycopg.OperationalError("connection is lost")

    monkeypatch.setattr(social, "bell", down)
    _c, _u, token = register("ken_down")
    with httpx2.Client(base_url=live_server, timeout=5) as h, _open(h, token) as s:
        assert list(_events(s.iter_lines())) == []
    lines = [r for r in caplog.records if r.name == "live"]
    assert [r.levelname for r in lines] == ["WARNING"], lines
    assert "connection is lost" in lines[0].getMessage() and not lines[0].exc_info


def test_a_connection_postgres_dropped_is_never_handed_out():
    """Postgres restarted, or dropped its connections: the pool checks one before handing it
    out, so no request (and no stream's count) gets one that is dead."""
    import psycopg

    db.query("SELECT 1")
    with psycopg.connect(db.DATABASE_URL, autocommit=True) as c:
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                  "WHERE datname = current_database() AND pid <> pg_backend_pid()")
    assert db.query("SELECT 1 AS one") == [{"one": 1}]


def test_open_streams_live_through_postgres_dropping_its_connections(register, live_server):
    """The listener comes back and wakes every stream (whatever changed meanwhile); each
    counts on a good connection, says nothing new, and goes on."""
    import psycopg

    ken, _k, token = register("ken_restart")
    june, ju, _ = register("june_restart")
    eid = _event(register("rosa_restart")[0])
    assert ken.post(f"/api/users/{ju['id']}/follow").status_code == 200
    with httpx2.Client(base_url=live_server, timeout=8) as h, _open(h, token) as s:
        events = _events(s.iter_lines())
        assert next(events)[0] == "version"
        assert _unread(events) == 0
        with psycopg.connect(db.DATABASE_URL, autocommit=True) as c:
            c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                      "WHERE datname = current_database() AND pid <> pg_backend_pid()")
        _wait(lambda: live._listening.is_set(), 5)
        time.sleep(1.5)                                       # the listener is back
        assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
        assert _unread(events) == 1


def test_a_wake_of_every_open_page_counts_two_at_a_time(register, live_server, monkeypatch):
    """The listener back from losing Postgres wakes every open page; a person many follow
    RSVPs. Their counts queue and go two at a time, so the pool and the CPU stay free for
    ordinary requests (500 woken at once had held the feed for 4 s)."""
    import asyncio

    from app import social

    real, calls, running, most = social.bell, [], [0], [0]
    lock = threading.Lock()

    def bell(token):
        with lock:
            calls.append(token)
            running[0] += 1
            most[0] = max(most[0], running[0])
        try:
            time.sleep(0.02)
            return real(token)
        finally:
            with lock:
                running[0] -= 1

    monkeypatch.setattr(social, "bell", bell)
    tokens = [register(f"woken_{i}")[2] for i in range(30)]
    ready, held = threading.Event(), {}

    async def hold():
        held["loop"], held["stop"], seen = asyncio.get_running_loop(), asyncio.Event(), [0]
        async with httpx2.AsyncClient(base_url=live_server, timeout=20) as h:
            async def page(token):
                async with h.stream("GET", "/api/me/stream",
                                    headers={"Authorization": "Bearer " + token}) as s:
                    first = True
                    async for line in s.aiter_lines():
                        if first and line.startswith("event: unread"):
                            first, seen[0] = False, seen[0] + 1
                            if seen[0] == len(tokens):
                                ready.set()
            pages = [asyncio.create_task(page(t)) for t in tokens]
            await held["stop"].wait()
            for p in pages:
                p.cancel()
            await asyncio.gather(*pages, return_exceptions=True)

    holder = threading.Thread(target=asyncio.run, args=(hold(),))
    holder.start()
    try:
        assert ready.wait(30)
        calls.clear()
        most[0] = 0
        live._wake(None)
        _wait(lambda: len(calls) == len(tokens), 10)
        _wait(lambda: running[0] == 0)
        assert most[0] <= 2, most[0]
    finally:
        if "loop" in held:
            held["loop"].call_soon_threadsafe(held["stop"].set)
        holder.join(10)


def test_the_listener_says_once_that_it_lost_postgres_and_once_that_it_has_it_again(monkeypatch, caplog):
    """An outage was a traceback a second (9 for 8 s down) and no word of the end."""
    import psycopg

    live.listen()
    real, refused = psycopg.connect, [3]

    def connect(*a, **k):
        if refused[0]:
            refused[0] -= 1
            raise psycopg.OperationalError("connection refused")
        return real(*a, **k)

    def lines():
        return [r for r in caplog.records if r.name == "live"]

    monkeypatch.setattr(psycopg, "connect", connect)
    db.query("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
             "WHERE datname = current_database() AND query LIKE 'LISTEN%%'")
    _wait(lambda: any("has Postgres again" in r.getMessage() for r in lines()), 10)  # once it lands
    said = lines()
    assert [(r.levelname, r.exc_info is None) for r in said] == [("WARNING", True), ("WARNING", True)], said
    assert "lost Postgres" in said[0].getMessage() and "has Postgres again" in said[1].getMessage()


# ---- in a browser ------------------------------------------------------------

def _uid(page):
    return page.evaluate("JSON.parse(localStorage.getItem('ai_user')).id")


def _wait(cond, seconds=5):
    deadline = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.05)


def _listening(uid):
    return ("bell", uid) in live._streams


def _guest_open(page, path="/#/"):
    """Open the app as its own guest, and wait for the bell's count to be on it."""
    page.goto(path)
    page.locator("#bell[data-count]").wait_for(state="attached")
    return _uid(page)


def _follow(page, uid):
    page.evaluate("""async (uid) => {
      const r = await fetch(`/api/users/${uid}/follow`, { method: 'POST',
        headers: { Authorization: 'Bearer ' + localStorage.getItem('ai_token') } });
      if (!r.ok) throw new Error(String(r.status));
    }""", uid)


def test_an_open_page_asks_the_server_nothing_on_a_timer(phone):
    phone.clock.install()
    _guest_open(phone)
    asked = []
    phone.on("request", lambda r: asked.append(r.url) if "/api/" in r.url else None)
    phone.clock.run_for(5 * 60_000)                           # five minutes on the page
    phone.wait_for_timeout(300)
    assert asked == []


def test_the_bell_lights_while_the_page_is_open_when_someone_i_follow_rsvps(register, phone):
    from playwright.sync_api import expect

    june, ju, _ = register("june_lights")
    rosa, _r, _ = register("rosa_lights")
    eid = _event(rosa)
    _guest_open(phone)
    _follow(phone, ju["id"])

    bell = phone.locator("#bell")
    expect(bell).to_have_accessible_name("Notifications")
    assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
    expect(bell).to_have_class("icon-btn bell has-unread", timeout=2000)
    expect(bell).to_have_attribute("data-count", "1")
    # In words too: a screen reader, and the sim's look, hear what the dot shows.
    expect(bell).to_have_accessible_name("Notifications, 1 new")


VISIBILITY = """
  let hidden = false;
  Object.defineProperty(Document.prototype, 'hidden', { get: () => hidden });
  Object.defineProperty(Document.prototype, 'visibilityState',
    { get: () => (hidden ? 'hidden' : 'visible') });
  window.__setHidden = (h) => { hidden = h; document.dispatchEvent(new Event('visibilitychange')); };
"""


def test_a_hidden_page_holds_no_stream_and_catches_up_when_seen_again(register, phone):
    from playwright.sync_api import expect

    june, ju, _ = register("june_hidden")
    rosa, _r, _ = register("rosa_hidden")
    eid = _event(rosa)
    phone.context.add_init_script(VISIBILITY)
    phone.clock.install()
    uid = _guest_open(phone)
    _follow(phone, ju["id"])

    phone.evaluate("__setHidden(true)")
    _wait(lambda: not _listening(uid))
    assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
    asked = []
    phone.on("request", lambda r: asked.append(r.url) if "/api/" in r.url else None)
    phone.clock.run_for(60 * 60_000)                         # hidden an hour: it asks nothing
    assert asked == [] and not _listening(uid)

    phone.evaluate("__setHidden(false)")
    _wait(lambda: _listening(uid))
    bell = phone.locator("#bell")
    expect(bell).to_have_class("icon-btn bell has-unread", timeout=2000)
    expect(bell).to_have_attribute("data-count", "1")


def test_signing_out_closes_the_pages_stream_and_opens_the_new_guests(register, phone):
    _c, user, token = register("ken_out", display_name="Ken")
    _guest_open(phone)                                        # booted: its guest is made
    phone.evaluate("([t, u]) => { localStorage.setItem('ai_token', t); localStorage.setItem('ai_user', JSON.stringify(u)); }",
                   [token, user])
    phone.goto("/#/me")
    _wait(lambda: _listening(user["id"]))

    phone.get_by_role("button", name="Sign out").click()
    phone.wait_for_url("**/#/login")
    _wait(lambda: not _listening(user["id"]))
    guest = _uid(phone)
    assert guest != user["id"]
    _wait(lambda: _listening(guest))


def test_two_tabs_one_hidden_hold_one_stream(phone):
    phone.context.add_init_script(VISIBILITY)
    uid = _guest_open(phone)
    other = phone.context.new_page()
    other.goto("/#/catalog")
    other.locator("#bell[data-count]").wait_for(state="attached")
    _wait(lambda: len(live._streams.get(("bell", uid), ())) == 2)
    other.evaluate("__setHidden(true)")
    _wait(lambda: len(live._streams.get(("bell", uid), ())) == 1)
    other.evaluate("__setHidden(false)")
    _wait(lambda: len(live._streams.get(("bell", uid), ())) == 2)


def _account_form(page, mode, email, password="password123"):
    page.goto("/#/register" if mode == "create" else "/#/login")
    page.locator("input[name=email]").fill(email)
    page.locator("input[name=password]").fill(password)
    page.get_by_role("button", name="Create account" if mode == "create" else "Sign in").click()
    page.wait_for_url("**/#/")


def test_a_guest_who_makes_an_account_or_signs_in_holds_that_accounts_one_stream(register, phone):
    """Making an account keeps the person (a new session): one stream, theirs. Signing in to
    an old account merges the guest away: its stream ends, and the account's is the one open."""
    guest = _guest_open(phone)
    _account_form(phone, "create", "made@test.local")
    _wait(lambda: len(live._streams.get(("bell", guest), ())) == 1)
    _wait(lambda: sorted(k for k in live._streams if k[0] == "bell") == [("bell", guest)])

    _c, old, _t = register("old_account")
    phone.goto("/#/me")
    phone.get_by_role("button", name="Sign out").click()     # a fresh guest, on Sign in
    phone.wait_for_url("**/#/login")
    _wait(lambda: phone.evaluate("JSON.parse(localStorage.getItem('ai_user')).id") != guest)
    second = _uid(phone)
    _wait(lambda: _listening(second))
    _account_form(phone, "signin", "old_account@test.local")
    _wait(lambda: not _listening(second))
    _wait(lambda: len(live._streams.get(("bell", old["id"]), ())) == 1)
    assert db.query_one("SELECT 1 FROM users WHERE id = %s", (second,)) is None   # merged away


# ---- a deploy reaches an open page ------------------------------------------

@pytest.fixture
def deployable(monkeypatch):
    """The app on a loopback port that a test restarts as a deploy does: the server goes
    away (cutting each stream), and comes back on the same port with a new build."""
    import uvicorn

    from app import main

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    running = {}

    def start():
        server = uvicorn.Server(uvicorn.Config(
            main.app, host="127.0.0.1", port=port, log_level="warning",
            timeout_graceful_shutdown=1))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        _wait(lambda: server.started, 10)
        running.update(server=server, thread=thread)

    def stop():
        running["server"].should_exit = True
        running["thread"].join(10)

    def deploy(version):
        stop()
        time.sleep(0.5)                                       # down a moment, as a deploy is
        monkeypatch.setattr(main, "VERSION", version)
        start()

    start()
    yield f"http://127.0.0.1:{port}", deploy
    stop()


def test_a_new_build_reloads_an_open_page_and_a_typed_form_holds_it_to_the_next_screen(deployable):
    from tests.conftest import _chrome_page

    base, deploy = deployable
    # The page's reconnect waits a random part of its backoff (api.js watch), up to 8 s by
    # the fourth try on a loaded box: here a fixed tenth of it, so the reload comes in time.
    with _chrome_page(base, "Math.random = () => 0.1;", viewport={"width": 390, "height": 844}) as page:
        _guest_open(page)
        page.evaluate("window.__loaded = true")
        deploy("build-2")
        page.wait_for_function("!window.__loaded", timeout=6000)   # reloaded on the new build

        _guest_open(page, "/#/catalog/new")
        page.locator("#view input").first.fill("half typed")
        page.evaluate("window.__loaded = true")
        told = lambda r: r.url.endswith("/api/me/stream") and r.status == 200  # noqa: E731
        with page.expect_response(told, timeout=8000):       # the new server has told it
            deploy("build-3")
        page.wait_for_timeout(500)
        assert page.evaluate("window.__loaded") is True        # what they typed is still there
        page.evaluate("location.hash = '#/me'")
        page.wait_for_function("!window.__loaded", timeout=3000)
