"""Pytest harness: a real Postgres test database, truncated between tests.

Point tests at another DB via TEST_DATABASE_URL; one run at a time holds each
(_hold_test_db). The app pool binds to the same URL, so requests hit the test DB.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

os.environ.setdefault(
    "TEST_DATABASE_URL", "postgres://postgres:postgres@localhost:5433/impact_test"
)
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

import psycopg  # noqa: E402
import pytest  # noqa: E402


_parts = urlsplit(os.environ["DATABASE_URL"])
_DBNAME = _parts.path.lstrip("/")
_ADMIN = urlunsplit((_parts.scheme, _parts.netloc, "/postgres", "", ""))


def _hold_test_db() -> psycopg.Connection:
    """One run at a time on a test database: every test empties its tables, so a second run on
    the same one empties them under the first, which fails for nothing (4 false failures,
    2026-12-10). The run holds an advisory lock named for its database until its process ends,
    and a run that finds it held refuses to start, saying which holds it. The lock is on the
    server's postgres database, as some tests cut every connection to the test database."""
    me = f"pytest on {_DBNAME}, pid {os.getpid()}"
    conn = psycopg.connect(_ADMIN, autocommit=True, application_name=me)
    key = "tests on " + _DBNAME
    if not conn.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (key,)).fetchone()[0]:
        holder = conn.execute(
            "SELECT application_name FROM pg_locks JOIN pg_stat_activity USING (pid) "
            "WHERE locktype = 'advisory' AND granted AND objid = hashtext(%s)::oid", (key,)
        ).fetchone()
        print(f"{_DBNAME} is in use by another test run ({holder[0] if holder else 'ending'}): "
              "wait for it to end, or give this run its own database (TEST_DATABASE_URL)",
              file=sys.stderr)
        raise SystemExit(3)
    return conn


_held = _hold_test_db()  # held till the run ends


def _ensure_test_db() -> None:
    with psycopg.connect(_ADMIN, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname=%s", (_DBNAME,)
        ).fetchone()
        if not exists:
            # Force UTF-8 (matches the postgres:16-alpine prod image) regardless of
            # the cluster's default encoding, so text columns decode to str.
            conn.execute(
                f'CREATE DATABASE "{_DBNAME}" TEMPLATE template0 '
                "ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C'"
            )


_ensure_test_db()

from app import db as _db  # noqa: E402

_db.init()  # before the app is imported: alembic's logging setup disables the loggers there are

from fastapi.testclient import TestClient  # noqa: E402
from app import auth  # noqa: E402
from app.main import app  # noqa: E402

# A password's hash at bcrypt's least cost, as test suites do (Rails' min_cost, Devise's
# stretches): production's 12 took 1.7 to 3.8 s a sign-in on a busy box, against a page's 5 s
# waits. A hash made at any cost still checks (its cost is in it).
auth.BCRYPT_ROUNDS = 4


# Child-first order so RESTART IDENTITY CASCADE is clean. audit_log is the renamed
# append-only log; events is the new occurrence table (participations/rsvps hang
# off it); follows stays project-scoped.
_TABLES = [
    "invites", "push_subscriptions", "activities", "blocks", "user_follows",
    "cheers", "reports", "service_records",
    "locations",
    "audit_log", "token_entries", "catalog_claims", "catalog_items", "participations",
    "rsvps", "waivers", "follows", "events", "project_leaders", "projects", "images",
    "sessions", "users",
]


@pytest.fixture(autouse=True)
def _clean():
    _db.query("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
    auth._wrong.clear()  # wrong passwords tried, kept by the process (app/auth.py)
    yield


@pytest.fixture
def api():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def register(api):
    """Return a factory: register(name) -> (authed_client, user, token).

    Builds email f"{name}@test.local" and defaults display_name to the name,
    so call sites keep passing short handles.
    """
    def _register(name="alice", password="password123", display_name=None):
        body = {
            "email": f"{name}@test.local",
            "password": password,
            "display_name": display_name or name,
        }
        r = api.post("/api/auth/register", json=body)
        r.raise_for_status()
        data = r.json()
        api.cookies.clear()  # ``api`` stays a stranger, whom no session's cookie gives back
        client = TestClient(app)
        client.headers.update({"Authorization": "Bearer " + data["token"]})
        return client, data["user"], data["token"]

    return _register


def check_in(client, path, headers=None):
    """POST a check-in as a person makes one: having read the waiver its landing (the
    path without its last segment) shows, and agreed to that one (API.md § Check-in)."""
    landing = client.get(path.rsplit("/", 1)[0], headers=headers)
    body = {"waiver_id": landing.json()["waiver"]["id"]} if landing.status_code == 200 else None
    return client.post(path, json=body, headers=headers)


def leader_scans(leader, person, event_id):
    """A leader of the event scans ``person``'s personal code there, as the confirm screen
    does (the leader signs the waiver and is checked in): the sighting that backs the
    person's hours, so they earn tokens (tokens.py BACKED, CHECKIN_PROOF.md P9). ``person``
    is the client of whoever's code it is."""
    qr = person.get("/api/me").json()["qr_token"]
    r = check_in(leader, f"/api/scan/{qr}/{event_id}/confirm")
    assert r.status_code == 201, r.text
    return r


def leader_saw(event_id, leader_user, person_user):
    """The sighting alone, by SQL: ``leader_user`` (a leader of the event) has scanned
    ``person_user`` there, without the scanner being checked in as a scan does (leader_scans),
    for a test whose roster, cards or counts the leader's own check-in would change."""
    _db.query("INSERT INTO attestations(event_id, scanner_user_id, subject_user_id) VALUES (%s, %s, %s)",
              (event_id, leader_user["id"], person_user["id"]))


def back_in_sql(project_id, event_id, leader_id, scanned_id):
    """For a test that builds its rows by SQL: ``leader_id`` leads the project and has a
    sighting of ``scanned_id`` at the event, so ``leader_id``'s own hours there are backed
    (a leader who scanned someone was there: serializers.BACKED)."""
    _db.query("INSERT INTO project_leaders(project_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
              (project_id, leader_id))
    _db.query("INSERT INTO attestations(event_id, scanner_user_id, subject_user_id) VALUES (%s, %s, %s)",
              (event_id, leader_id, scanned_id))


def choose_name(page, name):
    """The page's guest puts its own name, as the app asks it the first time it acts
    where others see (F8, tests/test_known_name.py), so a test about something else
    starts past that ask. Opens the app if it is not open yet."""
    if page.url == "about:blank" or not page.evaluate("localStorage.getItem('ai_token')"):
        page.goto("/#/")
        page.wait_for_function("localStorage.getItem('ai_token')")
    page.evaluate("""async (name) => {
      const r = await fetch('/api/me', { method: 'PATCH', body: JSON.stringify({ display_name: name }),
        headers: { 'Content-Type': 'application/json',
                   Authorization: 'Bearer ' + localStorage.getItem('ai_token') } });
      localStorage.setItem('ai_user', JSON.stringify(await r.json()));
    }""", name)


def soon():
    """A start for an event a test checks in to: ten minutes from now, so check-in is
    open (CHECKIN_OPENS_BEFORE) and the event is not over."""
    return (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()


@pytest.fixture
def live_server():
    """The app on a real loopback port, on the test database: for what a TestClient
    cannot do, a stream that never ends (it waits for a response to end) and a
    browser."""
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "the test server did not start"
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


CHROME = shutil.which("google-chrome")


_RUNNING_PW: list = []


@contextlib.contextmanager
def _playwright():
    """Playwright's driver, started once per thread: a second phone opened while the first is
    still open (a supervisor's, beside the volunteer's) shares it, as its sync API cannot be
    started again inside itself."""
    if _RUNNING_PW:
        yield _RUNNING_PW[-1]
        return
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        _RUNNING_PW.append(pw)
        try:
            yield pw
        finally:
            _RUNNING_PW.pop()


@contextlib.contextmanager
def _chrome_page(base_url, init_script, device=None, **context):
    """A fresh headless Chrome with one page on ``base_url``, as ``device`` (one of
    Playwright's) or ``context``: nothing stored, its own guest once the app opens.
    Skipped where there is no Chrome."""
    if not CHROME:
        pytest.skip("no Chrome here")
    with _playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, headless=True)
        if device:
            context = {k: v for k, v in pw.devices[device].items() if k != "default_browser_type"}
        ctx = browser.new_context(**context, base_url=base_url)
        ctx.add_init_script(init_script)
        page = ctx.new_page()
        page.set_default_timeout(10_000)
        yield page
        browser.close()


@pytest.fixture
def phone(live_server):
    """A newcomer's phone (390 wide, touch) on live_server. Counts each time a page asks
    for the location, in ``window.__located``."""
    with _chrome_page(
        live_server,
        "window.__located = 0;"
        "if (navigator.geolocation) for (const f of ['getCurrentPosition', 'watchPosition']) {"
        "  const real = navigator.geolocation[f].bind(navigator.geolocation);"
        "  navigator.geolocation[f] = (...a) => { window.__located++; return real(...a); };"
        "}",
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
    ) as page:
        yield page


@pytest.fixture
def iphone(live_server):
    """An iPhone 14 in Safari, the sim's iPhone (Playwright's descriptor: the 390 by 664
    of page Safari's bars leave, touch, its user agent) on live_server. Safari in a tab
    has no Web Push at all, so there is no PushManager."""
    with _chrome_page(live_server, "delete window.PushManager;", device="iPhone 14") as page:
        yield page
