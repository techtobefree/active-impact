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

import httpx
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
    with httpx.Client(base_url=live_server, timeout=5) as h, _open(h, guest) as s:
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

    with httpx.Client(base_url=live_server, timeout=5) as h, _open(h, token) as s:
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

    with httpx.Client(base_url=live_server, timeout=5) as h, _open(h, token) as s:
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


def test_a_stream_whose_session_is_gone_ends_when_it_next_counts(register, live_server):
    ken, _k, token = register("ken_gone")
    with httpx.Client(base_url=live_server, timeout=5) as h, _open(h, token) as s:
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

    with httpx.Client(base_url=live_server, timeout=5) as h, contextlib.ExitStack() as open_:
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

    assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
    bell = phone.locator("#bell")
    expect(bell).to_have_class("icon-btn bell has-unread", timeout=2000)
    expect(bell).to_have_attribute("data-count", "1")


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
    uid = _guest_open(phone)
    _follow(phone, ju["id"])

    phone.evaluate("__setHidden(true)")
    _wait(lambda: not _listening(uid))
    assert june.post(f"/api/events/{eid}/rsvp").status_code == 200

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
    with _chrome_page(base, "", viewport={"width": 390, "height": 844}) as page:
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
