"""The simulation's ground (sim/README.md): a world of its own (a database on the dev Postgres with
the world's clock, the real app on a loopback port), people acting in it through act, and time
moved for the app and the browsers together. The browsers are the installed Chrome, those tests
skipped where there is none. Ported from Lit's tests/test_sim.py."""
import json
import re
import shutil
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg
import pytest

from sim import people, world as W
from sim.people import ActError

CHROME = shutil.which("google-chrome")
browser = pytest.mark.skipif(not CHROME, reason="no Chrome here")
CARDS = {
    "rosa": "---\nname: Rosa Delgado\nemail: rosa@example.com\ndevice: iphone\n---\nRosa organizes.",
    "ken": "---\nname: Ken Okafor\nemail: ken@example.com\ndevice: android\n"
           "timezone: America/New_York\n---\nKen volunteers.",
    "june": "---\nname: June Whitaker\nemail: june@example.com\ndevice: desktop\n---\nJune reads.",
}
DAY = 86400


def cast_in(path):
    path.mkdir()
    for key, text in CARDS.items():
        (path / f"{key}.md").write_text(text)
    return path


# Cards

def test_a_card_is_its_front_matter_and_who_they_are(tmp_path):
    cast = cast_in(tmp_path / "cast")
    rosa = people.card(cast, "rosa")
    assert (rosa.name, rosa.email, rosa.device, rosa.timezone) == (
        "Rosa Delgado", "rosa@example.com", "iphone", "America/Chicago")
    assert rosa.about == "Rosa organizes."
    ken = people.card(cast, "ken")
    assert (ken.device, ken.timezone) == ("android", "America/New_York")
    assert people.card(cast, "june").device == "desktop"


def test_a_card_names_its_device(tmp_path):
    """The device decides the scanner and push (an iPhone has no in-app scanner), so it is
    never guessed."""
    cast = tmp_path / "cast"
    cast.mkdir()
    (cast / "lee.md").write_text("---\nname: Lee Park\n---\nLee helps.")
    with pytest.raises(ActError, match="lee.md: device is iphone, android or desktop, not ''"):
        people.card(cast, "lee")
    (cast / "lee.md").write_text("---\nname: Lee Park\ndevice: phone\n---\nLee helps.")
    with pytest.raises(ActError, match="not 'phone'"):
        people.card(cast, "lee")


def test_no_card_names_the_known(tmp_path):
    cast = cast_in(tmp_path / "cast")
    with pytest.raises(ActError, match="no card for bob .*Known: june, ken, rosa"):
        people.card(cast, "bob")
    with pytest.raises(ActError, match="no card"):
        people.card(cast, "../rosa")


# The world

def start(root, cast, at=None):
    return W.World(root, cast, start=at).start()


def stop(w):
    w.stop()
    W.drop_db(w.db)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("sim")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SIM_WAIT_S", "3")
        w = start(root, cast_in(root / "cast"))
    yield w
    stop(w)


def sql(w, query, *args):
    with psycopg.connect(w.clock.url) as c:
        return c.execute(query, args).fetchall()


def test_a_world_is_its_own(world):
    """Its own database on the dev Postgres, never the dev app's `impact`; the app on a loopback
    port the system picks, never the dev app's :8000."""
    assert world.dir.parent == world.root
    assert re.fullmatch(r"sim_\d{8}_\d{6}(_\d+)?", world.db)
    assert world.clock.url.endswith("/" + world.db)
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+", world.base) and not world.base.endswith(":8000")
    state = json.loads((world.root / "world.json").read_text())
    assert (state["base"], state["dir"], state["db"]) == (world.base, str(world.dir), world.db)
    assert sql(world, "select current_database()") == [(world.db,)]


def test_the_migrations_land_in_public_and_their_defaults_read_the_worlds_clock(world):
    """The clock schema sits on the search path before the migrations run, after public: the
    tables still land in public, and a column's default now() is the world's."""
    public = {t for (t,) in sql(world, "select tablename from pg_tables where schemaname = 'public'")}
    assert {"users", "projects", "events", "participations", "alembic_version"} <= public
    assert sql(world, "select tablename from pg_tables where schemaname = 'clock'") == [("ahead",)]
    with psycopg.connect(world.clock.url) as c:
        c.execute("SET search_path = pg_catalog")
        assert c.execute(
            "select pg_get_expr(adbin, adrelid) from pg_attrdef d join pg_attribute a "
            "on a.attrelid = d.adrelid and a.attnum = d.adnum "
            "where adrelid = 'public.participations'::regclass and attname = 'checked_in_at'"
        ).fetchone()[0] == "clock.now()"


def test_the_apps_now_moves_with_advance(world):
    assert abs(world.db_now() - world.clock()) < 5
    before = world.clock()
    world.advance(1)
    assert abs(world.clock() - before - DAY) < 5
    assert abs(world.db_now() - world.clock()) < 5
    with pytest.raises(ValueError):
        world.advance(0)


def test_time_moves_by_hours_too(world, monkeypatch, capsys):
    before = world.clock()
    world.advance(hours=3)
    assert abs(world.db_now() - before - 3 * 3600) < 5
    monkeypatch.setattr("sim.act.ROOT", world.root)
    assert W.main(["advance", "2h"]) == 0
    assert abs(world.db_now() - before - 5 * 3600) < 5
    assert capsys.readouterr().out.startswith("world time is now ")
    assert W.main(["advance", "2m"]) == 2
    assert "advance <n>d | <n>h" in capsys.readouterr().err


def test_a_world_begins_at_the_time_it_is_given(tmp_path):
    """A run begins at its first event's time, on the cast's clock unless the time says."""
    at = W.when("2026-12-09T08:30")
    assert at == datetime(2026, 12, 9, 8, 30, tzinfo=ZoneInfo("America/Chicago")).timestamp()
    assert W.when("2026-12-09T08:30+00:00") == at - 6 * 3600
    w = start(tmp_path, cast_in(tmp_path / "cast"), at)
    try:
        assert abs(w.began - at) < 1  # and runs on in real seconds while it starts
        assert abs(w.db_now() - w.clock()) < 5
        assert "World time: Wed Dec 09 2026 14:30 UTC (8:30 AM in America/Chicago)" in w.status()
    finally:
        stop(w)


# A person

def act(world, person, *args):
    return world.act(person, *args)


def register(world, person, password="password123"):
    """Their account, made on the Me page from the guest the app opens as."""
    c = people.card(world.cast, person)
    act(world, person, "goto", "/")
    act(world, person, "click", "Me")
    act(world, person, "type", "you@example.com", c.email)
    act(world, person, "type", "e.g. Jordan Kay", c.name)
    act(world, person, "type", "your password", password)
    assert act(world, person, "click", "Create account") == 'shows: "Account saved 🎉"'


@browser
def test_each_on_the_device_their_card_says(world):
    sizes = {}
    for p in ("rosa", "ken", "june"):
        act(world, p, "goto", "/")
        sizes[p] = world.evaluate(p, "() => [innerWidth, navigator.maxTouchPoints > 0]")
    assert sizes == {"rosa": [390, True], "ken": [412, True], "june": [1280, False]}
    assert "iPhone" in world.evaluate("rosa", "() => navigator.userAgent")
    assert "Android" in world.evaluate("ken", "() => navigator.userAgent")


@browser
def test_a_browsers_clock_is_the_worlds(world):
    """The page reads the time too ("3m ago", a start in the past): its clock is the world's,
    on the person's own timezone, and moves with advance."""
    act(world, "ken", "goto", "/")
    page = lambda: world.evaluate("ken", "() => [Date.now() / 1000, Intl.DateTimeFormat()"  # noqa: E731
                                  ".resolvedOptions().timeZone]")
    now, tz = page()
    assert abs(now - world.clock()) < 5 and tz == "America/New_York"
    world.advance(1)
    now, _ = page()
    assert abs(now - world.clock()) < 5
    time.sleep(1.5)  # and runs on in real seconds
    assert page()[0] - now > 1


@browser
def test_an_event_tomorrow_is_live_a_day_later(tmp_path):
    """The done-check: a person on a phone makes a project whose event is tomorrow at 9 am; a
    day later, at 9:30, the log screen offers it as an event going on now, as the server's clock
    and the browser's say, and the form calls the evening before in the past."""
    w = start(tmp_path, cast_in(tmp_path / "cast"), W.when("2026-12-08T09:30"))
    try:
        register(w, "rosa")
        act(w, "rosa", "click", "Home")
        assert act(w, "rosa", "click", "New service project") == "now at /#/projects/new"
        screen = act(w, "rosa", "look")
        title = re.search(r"Title\n\[(e\d+)\]", screen)[1]
        starts = re.search(r"\[(e\d+)\] datetime-local", screen)[1]
        act(w, "rosa", "type", title, "Spring cleanup")
        act(w, "rosa", "type", "Where to meet", "Govalle Park")
        act(w, "rosa", "type", starts, "2026-12-09 09:00")
        assert act(w, "rosa", "click", "Create project") == "now at /#/projects/1"
        act(w, "rosa", "click", "Log a service")
        act(w, "rosa", "click", "Choose")
        assert "Nothing is happening near you right now." in act(w, "rosa", "look")
        w.advance(1)
        act(w, "rosa", "click", "Choose")
        assert re.search(r'button "Spring cleanup Dec 9, 2026, 9:00 AM', act(w, "rosa", "look"))
        act(w, "rosa", "click", "Home")
        act(w, "rosa", "click", "New service project")
        starts = re.search(r"\[(e\d+)\] datetime-local", act(w, "rosa", "look"))[1]
        act(w, "rosa", "type", starts, "2026-12-08 20:00")  # still ahead on the real clock
        act(w, "rosa", "click", "Create project")
        assert "This start time is in the past" in act(w, "rosa", "look")
    finally:
        stop(w)


@browser
def test_a_link_out_of_the_world_does_not_open(world):
    with pytest.raises(ActError, match="that link doesn't open. Active Impact is at http://127"):
        act(world, "june", "goto", "https://example.com/")


@browser
def test_a_control_is_named_by_its_words_an_icon_before_them_aside(world):
    act(world, "june", "goto", "/")
    assert act(world, "june", "click", "Me") == "now at /#/me"


@browser
def test_a_ref_gone_from_the_screen_does_nothing(world):
    act(world, "june", "goto", "/#/me")
    ref = re.search(r"\[(e\d+)\] button \"Create account\"", act(world, "june", "look"))[1]
    act(world, "june", "click", "Home")
    with pytest.raises(ActError, match=f"{ref} is not on the screen now as you saw it"):
        act(world, "june", "click", ref)


@browser
def test_a_refusal_refuses_the_rest_of_its_line(world):
    with pytest.raises(ActError, match="nothing on screen called"):
        world.act("june", "click", "No such button", line="a line")
    with pytest.raises(ActError, match='"click No such button" before it on this command line'):
        world.act("june", "look", line="a line")
    assert world.act("june", "look", line="another line").startswith("page: ")


@browser
def test_a_text_reaches_one_of_the_cast_and_is_told_once(world):
    assert act(world, "rosa", "text", "Ken", "Cleanup Saturday 9am, come?") == "sent to Ken Okafor"
    assert world.inbox("ken")[0]["body"] == "Cleanup Saturday 9am, come?"
    assert world.inbox("ken") == []
    assert re.search(r'- Rosa Delgado, \w+ \d+ [\d:]+ [AP]M: "Cleanup Saturday 9am, come\?"',
                     act(world, "ken", "texts"))


@browser
def test_by_hand_a_person_takes_up_a_device_and_their_screen_is_shot(world, monkeypatch, capsys):
    monkeypatch.setattr("sim.act.ROOT", world.root)
    from sim import act as A
    assert A.main(["june", "use", "phone"]) == 0
    assert capsys.readouterr().out.strip() == "on their phone, nothing open"
    assert "iPhone" in world.evaluate("june", "() => navigator.userAgent")  # a desktop card's phone
    assert A.main(["june", "use", "desktop"]) == 0
    assert capsys.readouterr().out.strip().startswith("on their desktop, at /#/")
    assert A.main(["june", "shot", "june-desk"]) == 0
    assert (world.dir / "shots" / "june-desk.png").exists()


@browser
def test_an_android_phone_reads_a_qr_in_the_page_and_an_iphone_cannot(world):
    """The app's scanner reads a QR with the browser's BarcodeDetector (public/scan.js): Android's
    Chrome has one, an iPhone has none and is told to use its camera app. Here Chrome on Linux has
    none, so an Android phone gets the sim's, its reader from the world's own address."""
    import io

    import qrcode
    import qrcode.image.svg
    buf = io.BytesIO()
    qrcode.make(world.base + "/#/c/abc123", image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    read = """async () => {
      if (!window.BarcodeDetector) return null;
      const img = new Image();
      img.src = 'data:image/svg+xml;base64,' + btoa(%s);
      await img.decode();
      const c = document.createElement('canvas');
      c.width = c.height = 400;
      const g = c.getContext('2d');
      g.fillStyle = '#fff'; g.fillRect(0, 0, 400, 400); g.drawImage(img, 0, 0, 400, 400);
      return (await new BarcodeDetector({ formats: ['qr_code'] }).detect(c)).map((b) => b.rawValue);
    }""" % json.dumps(buf.getvalue().decode())
    for p in ("ken", "rosa"):
        act(world, p, "goto", "/")
    assert world.evaluate("ken", read) == [world.base + "/#/c/abc123"]
    assert world.evaluate("rosa", read) is None
