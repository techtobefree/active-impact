"""The simulation's ground (sim/README.md): a world of its own (a database on the dev Postgres with
the world's clock, the real app on a loopback port), people acting in it through act, and time
moved for the app and the browsers together. The browsers are the installed Chrome, those tests
skipped where there is none. Ported from Lit's tests/test_sim.py."""
import asyncio
import json
import re
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx2
import psycopg
import pytest

from sim import people, world as W
from sim.people import ActError
from sim.world import DAY
from tests.conftest import CHROME

browser = pytest.mark.skipif(not CHROME, reason="no Chrome here")
CARDS = {
    "rosa": "---\nname: Rosa Delgado\nemail: rosa@example.com\ndevice: iphone\n---\nRosa organizes.",
    "ken": "---\nname: Ken Okafor\nemail: ken@example.com\ndevice: android\n"
           "timezone: America/New_York\n---\nKen volunteers.",
    "june": "---\nname: June Whitaker\nemail: june@example.com\ndevice: desktop\n---\nJune reads.",
}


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


def test_hours_served_on_the_worlds_today_are_taken(world):
    """The day served is judged by the database's clock, as every other now in the app is (the
    MLK Day run: each January shift was refused as in the future)."""
    world.advance(40)
    today = date.fromtimestamp(world.clock())
    with httpx2.Client(base_url=world.base) as c:
        token = c.post("/api/auth/guest", json={"fresh": True}).json()["token"]

        def log(day):
            return c.post("/api/hours", headers={"Authorization": f"Bearer {token}"}, json={
                "served_on": day.isoformat(), "minutes": 120, "organization": "Cedar Bend library",
                "what": "shelving books", "supervisor": "Mrs. Delaney"})

        assert log(today).status_code == 201, log(today).text
        r = log(today + timedelta(days=3))
        assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "served_on"], r.text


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


def test_time_moves_to_a_time_exactly(world, monkeypatch, capsys):
    """To a time, as --at takes it: there to the second however long the world has run, and
    said as that time however long its pages take to reload, so a check of the time holds on a
    slow box (sim/smoke). A time already past moves nothing."""
    monkeypatch.setattr("sim.act.ROOT", world.root)
    ten = datetime.fromtimestamp(world.clock() + DAY, ZoneInfo(people.TIMEZONE)).replace(
        hour=10, minute=0, second=0, microsecond=0)
    real = world.people.reload

    async def slow(keep=()):
        await real(keep)
        await asyncio.sleep(61)  # the pages take over a minute to reload

    monkeypatch.setattr(world.people, "reload", slow)
    began = time.time()
    assert W.main(["advance", ten.strftime("%Y-%m-%dT%H:%M")]) == 0
    ended = time.time()
    assert "(10:00 AM in America/Chicago)" in capsys.readouterr().out
    monkeypatch.setattr(world.people, "reload", real)
    moved = ten.timestamp() - world.clock.offset  # the real moment its clock read 10:00
    assert began <= moved <= ended - 61  # before the pages' minute, which it then ran on through
    assert_the_apps_clock_is_the_worlds(world)
    before, offset = world.now(), world.clock.offset
    assert W.main(["advance", ten.strftime("%Y-%m-%dT%H:%M")]) == 0  # past now: nothing moves
    assert world.clock.offset == offset
    out = capsys.readouterr().out
    assert any(f"world time is now {t}\n" in out for t in (before, world.now()))


def assert_the_apps_clock_is_the_worlds(w):
    """The app's now(), read from the world's database, is the world's clock at that moment:
    exact, however long the database takes to answer."""
    before = w.clock()
    assert before <= w.db_now() <= w.clock()


def test_a_world_begins_at_the_time_it_is_given(tmp_path):
    """A run begins at its first event's time, on the cast's clock unless the time says, and
    runs on from it in real seconds while it starts, however long that takes."""
    at = W.when("2026-12-09T08:30")
    assert at == datetime(2026, 12, 9, 8, 30, tzinfo=ZoneInfo("America/Chicago")).timestamp()
    assert W.when("2026-12-09T08:30+00:00") == at - 6 * 3600
    w = W.World(tmp_path, cast_in(tmp_path / "cast"), start=at)
    assert abs(w.began - at) < 1
    assert w.now() == "Wed Dec 09 2026 14:30 UTC (8:30 AM in America/Chicago)"
    offset = w.clock.offset
    w.start()
    try:
        assert w.clock.offset == offset
        assert_the_apps_clock_is_the_worlds(w)
        before, status = w.now(), w.status()
        assert any(f"World time: {t}\n" in status for t in (before, w.now()))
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
    act(world, person, "type", "Email", c.email)
    act(world, person, "type", "Your name (optional)", c.name)
    act(world, person, "type", "Password", password)
    assert act(world, person, "click", "Create account") == 'shows: "Account saved 🎉"'


@browser
def test_each_on_the_device_their_card_says(world):
    sizes = {}
    for p in ("rosa", "ken", "june"):
        act(world, p, "goto", "/#/projects")
        sizes[p] = world.evaluate(p, "() => [innerWidth, navigator.maxTouchPoints > 0]")
    assert sizes == {"rosa": [390, True], "ken": [412, True], "june": [1280, False]}
    assert "iPhone" in world.evaluate("rosa", "() => navigator.userAgent")
    assert "Android" in world.evaluate("ken", "() => navigator.userAgent")
    # an iPhone's Safari made so on every page, its first blank one too, with no error of the sim's
    assert "ServiceWorkerRegistration" not in (world.dir / "log.jsonl").read_text()


@browser
def test_a_request_cancelled_as_the_page_reloads_is_no_problem(world):
    """Time passed reloads a page as its person picks it up, and the browser cancels what was
    still on its way, as it does: the side log keeps problems, and that is none (run 1 logged two). The request
    is held unanswered till then, and answered after, so no route is left waiting on the
    world's loop (one never answered was the suite's last line: "Task was destroyed but it is
    pending")."""
    import asyncio
    act(world, "ken", "goto", "/#/projects")
    ctx, held = world.people.all["ken"].ctx, []
    world.call(ctx.route("**/api/hang", lambda route: held.append(route)))
    world.evaluate("ken", "() => { fetch('/api/hang'); }")
    for _ in range(50):
        if held:
            break
        time.sleep(0.1)
    world.advance(hours=1)
    act(world, "ken", "look")  # picked up: the page reloads
    world.call(held[0].abort())  # cancelled by the reload already: answered, it ends
    world.call(ctx.unroute("**/api/hang"))
    assert "/api/hang" not in (world.dir / "log.jsonl").read_text()

    async def routes_waiting():
        return [t for t in asyncio.all_tasks() if "_on_route" in repr(t.get_coro())]
    assert world.call(routes_waiting()) == []


@browser
def test_a_page_lies_as_it_was_left_till_its_person_picks_it_up(world):
    """Run 5's Rosa held her code up at 9:20 and her turn ended; the clock's move to Ken's 9:21
    reloaded her page, which closed its card, and his camera saw an event page. Time passed
    reloads a page as its person next picks the phone up (a command of theirs), not before:
    what a camera pointed at it sees till then is as they left it."""
    act(world, "rosa", "goto", "/#/projects")
    world.evaluate("rosa", "() => { window.__left = true; }")
    world.advance(hours=1)
    assert world.evaluate("rosa", "() => window.__left") is True
    act(world, "rosa", "look")
    assert world.evaluate("rosa", "() => window.__left") is None


@browser
def test_a_browsers_clock_is_the_worlds(world):
    """The page reads the time too ("3m ago", a start in the past): its clock is the world's,
    on the person's own timezone, and moves with advance."""
    act(world, "ken", "goto", "/#/projects")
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
        act(w, "rosa", "type", "Title", "Spring cleanup")
        act(w, "rosa", "type", "Location", "Govalle Park")
        act(w, "rosa", "type", "Starts at", "2026-12-09 09:00")
        assert act(w, "rosa", "click", "Create project") == "now at /#/projects/1"
        # With no event on anywhere the log screen asks nobody where they are (human's walk 12-19).
        assert "wants to know your location" not in act(w, "rosa", "click", "Log a service")
        act(w, "rosa", "click", "Choose")
        assert "Nothing is happening near you right now." in act(w, "rosa", "look")
        w.advance(1)
        # A day later her event is on: the screen, picked up again, asks where she is to pick
        # between the events on (Home never does); she is at no place.
        assert "wants to know your location" in act(w, "rosa", "look")
        act(w, "rosa", "press", "Enter")
        act(w, "rosa", "click", "Choose")
        assert re.search(r'button "Spring cleanup Wed, Dec 9, 2026, 9:00 AM', act(w, "rosa", "look"))
        act(w, "rosa", "click", "Home")
        act(w, "rosa", "click", "New service project")
        act(w, "rosa", "type", "Starts at", "2026-12-08 20:00")  # still ahead on the real clock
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
    act(world, "june", "goto", "/#/projects")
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
        act(world, p, "goto", "/#/projects")
    assert world.evaluate("ken", read) == [world.base + "/#/c/abc123"]
    assert world.evaluate("rosa", read) is None


# Where a person is, what their camera sees, their photos, what they copy

def test_a_place_is_a_name_and_a_position(tmp_path):
    f = tmp_path / "places.md"
    f.write_text("# Places\n\nWords, not a place.\n- Govalle Park: 30.25770, -97.69810\n"
                 "- the pantry: 30.2, -97.7\n")
    assert people.places(f) == {"Govalle Park": (30.2577, -97.6981), "the pantry": (30.2, -97.7)}
    assert "Shoal Creek Greenbelt" in people.places()


def test_the_worlds_photos_are_made_once_and_each_says_what_it_shows():
    set = people.photos()
    assert len(set) >= 3
    for ph in set:
        assert (people.PHOTOS / ph["file"]).stat().st_size and ph["shows"]
        assert (people.PHOTOS / ph["file"]).with_suffix(".svg").exists()  # what it was made from


def by_hand(world, monkeypatch, capsys, *argv):
    monkeypatch.setattr("sim.act.ROOT", world.root)
    from sim import act as A
    code = A.main(list(argv))
    out = capsys.readouterr()
    return code, (out.out + out.err).strip()


LOCATE = """() => { window.__got = undefined; navigator.geolocation.getCurrentPosition(
  (p) => { window.__got = [p.coords.latitude, p.coords.longitude]; },
  (e) => { window.__got = e.code; }); }"""


def located(world, person):
    for _ in range(50):
        got = world.evaluate(person, "() => window.__got")
        if got is not None:
            return got
        time.sleep(0.1)


@browser
def test_a_person_is_at_a_place_once_they_let_the_page_know(world, monkeypatch, capsys):
    """A scenario's "at Govalle Park": their phone gives the place's position, once they answer
    the browser yes. No is the page's refusal, and nowhere is no position; the browser keeps the
    answer, as it does."""
    assert by_hand(world, monkeypatch, capsys, "ken", "place", "govalle") == (
        0, "Ken is at Govalle Park")
    code, out = by_hand(world, monkeypatch, capsys, "ken", "place", "Mars")
    assert code == 1 and "no place 'Mars'" in out and "Shoal Creek Greenbelt" in out
    assert by_hand(world, monkeypatch, capsys, "ken", "place") == (0, "Ken is at Govalle Park")
    act(world, "ken", "goto", "/#/projects")
    world.evaluate("ken", LOCATE)
    assert "wants to know your location" in act(world, "ken", "look")
    with pytest.raises(ActError, match="answer the pop-up first"):
        act(world, "ken", "click", "Me")
    act(world, "ken", "press", "Enter")
    assert located(world, "ken") == [30.2577, -97.6981]
    by_hand(world, monkeypatch, capsys, "ken", "place", "Shoal Creek Greenbelt")
    world.evaluate("ken", LOCATE)  # asked once
    assert located(world, "ken") == [30.2858, -97.7516]

    by_hand(world, monkeypatch, capsys, "june", "place", "Zilker Park")
    act(world, "june", "goto", "/#/projects")
    world.evaluate("june", LOCATE)
    act(world, "june", "press", "Escape")
    assert located(world, "june") == 1  # PERMISSION_DENIED
    world.evaluate("june", LOCATE)
    assert located(world, "june") == 1

    act(world, "rosa", "goto", "/#/projects")
    world.evaluate("rosa", LOCATE)
    act(world, "rosa", "press", "Enter")
    assert located(world, "rosa") == 2  # at no place of the world: POSITION_UNAVAILABLE


@browser
def test_share_copies_and_paste_texts_what_was_copied(world):
    """Run 3's Rosa pasted with nothing copied, and her whole text was refused: a phone pastes
    nothing and sends the rest."""
    assert act(world, "june", "text", "ken", "look: {paste} ok?") == (
        "sent to Ken Okafor (nothing was copied, so nothing was pasted)")
    assert world.inbox("ken")[-1]["body"] == "look: ok?"
    with pytest.raises(ActError, match="nothing was sent: the text is empty"):
        act(world, "june", "text", "ken", "{paste}")
    act(world, "june", "goto", "/#/projects")
    world.evaluate("june", "() => navigator.clipboard.writeText(location.origin + '/#/projects/9')")
    assert act(world, "june", "text", "ken", "look: {paste}") == "sent to Ken Okafor"
    assert world.inbox("ken")[-1]["body"] == f"look: {world.base}/#/projects/9"


def put_away(world, person):
    world.evaluate(person, "() => document.getElementById('held-code')?.remove()")


def show_code(world, person, link):
    """Their screen shows a QR of `link`, big, as a code held up does."""
    import io

    import qrcode
    import qrcode.image.svg
    buf = io.BytesIO()
    qrcode.make(link, image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    world.evaluate(person, """() => {
      const d = document.createElement('div');
      d.id = 'held-code';
      d.style = 'position:fixed;inset:0;background:#fff;display:grid;place-items:center;z-index:99';
      d.innerHTML = %s.replace(/width="[^"]*" height="[^"]*"/, 'width="300" height="300"');
      document.body.append(d);
    }""" % json.dumps(buf.getvalue().decode()))


@browser
def test_an_iphones_camera_app_opens_the_link_in_a_code_it_is_pointed_at(world):
    act(world, "june", "goto", "/#/projects")
    show_code(world, "june", world.base + "/#/c/abc123")
    said = act(world, "rosa", "scan", "june")
    assert said.startswith("the camera app read a link; tapped, it opened\nnow at /#/c/abc123")
    put_away(world, "june")
    assert act(world, "rosa", "scan", "june") == "the camera app finds no code on June's screen"
    with pytest.raises(ActError, match="that is your own phone"):
        act(world, "rosa", "scan", "rosa")
    with pytest.raises(ActError, match="no one called Bob"):
        act(world, "rosa", "scan", "Bob")
    with pytest.raises(ActError, match="scan points a phone's camera: use phone first"):
        act(world, "june", "scan", "rosa")


@browser
def test_an_android_phones_scanner_reads_the_screen_its_camera_is_pointed_at(world):
    """The app's own scanner (Android: BarcodeDetector) asks for the camera once; the camera shows
    what it is pointed at, and the app reads the code there."""
    act(world, "june", "goto", "/#/projects")
    show_code(world, "june", world.base + "/#/c/abc123")
    act(world, "ken", "goto", "/#/projects")
    assert "wants to use your camera" in act(world, "ken", "click", "Scan a code to check in")
    act(world, "ken", "press", "Enter")
    screen = act(world, "ken", "look")  # the scanner over the whole screen, and nothing under it
    assert "Point at the event's code, on its sign or the organizer's phone" in screen and "Point your camera at" not in screen
    assert act(world, "ken", "scan", "june") == "now at /#/c/abc123"
    act(world, "ken", "click", "Scan a code to check in")  # the camera's answer is kept, and
    assert "Point at the event's code" in act(world, "ken", "look")  # it shows the room, not the code
    put_away(world, "june")
    assert act(world, "ken", "scan", "june") == (
        "the camera shows June's screen; the app has read nothing from it")
    act(world, "ken", "click", "Cancel")


@browser
def test_a_photo_is_picked_from_the_worlds_set_and_read_by_what_it_shows(world):
    act(world, "june", "goto", "/#/log")
    act(world, "june", "press", "Escape")  # where are you? no
    with pytest.raises(ActError, match="no photo picker is open"):
        act(world, "june", "photo", "tree")
    picker = act(world, "june", "click", "Add a photo")
    assert "the photo picker is open" in picker and "- a young tree just planted" in picker
    with pytest.raises(ActError, match="pick a photo: photo <what it shows>"):
        act(world, "june", "press", "Enter")
    with pytest.raises(ActError, match='no one photo shows "trash bag"'):
        act(world, "june", "photo", "trash bag")  # the bags, and the creek's one bag
    act(world, "june", "photo", "the tree")
    screen = act(world, "june", "look")
    assert "[photo: a young tree just planted in fresh dark soil" in screen
    assert re.search(r'file "📷 Change photo" \(a photo picked\)', screen)
    act(world, "june", "click", "Change photo")
    act(world, "june", "press", "Escape")  # closed with nothing picked: as it was
    assert "[photo: a young tree" in act(world, "june", "look")


@browser
def post_project(world, person, title, where, hours_ahead=1) -> str:
    """A project with its first event some hours ahead of the world's time; says where it is."""
    act(world, person, "click", "Home")
    act(world, person, "click", "New service project")
    at = datetime.fromtimestamp(world.clock() + hours_ahead * 3600, ZoneInfo("America/Chicago"))
    act(world, person, "type", "Title", title)
    act(world, person, "type", "Location", where)
    act(world, person, "type", "Starts at", at.strftime("%Y-%m-%d %H:%M"))
    said = act(world, person, "click", "Create project")
    if said == "ok":  # a guest is asked its name first
        act(world, person, "type", "Your name", people.card(world.cast, person).name)
        said = act(world, person, "click", "Use this name")
    assert re.match(r"now at /#/projects/\d+", said), said
    return said.removeprefix("now at ")


def leading(world, title, where="Govalle Park"):
    """Rosa, signed up once in this world, posts a project: where it is."""
    if not sql(world, "SELECT 1 FROM users WHERE email = 'rosa@example.com'"):
        register(world, "rosa")
    return post_project(world, "rosa", title, where)


@browser
def test_a_sign_is_in_the_world_once_its_leader_printed_it(world):
    """Run 2's Ken scanned the sign of an event whose leader, with no printer, never printed one.
    Until the lead screen's Print sign prints it there is none: whoever looks for it is told so,
    and to scan the leader's screen, as at a pavilion with no sign up. Printed, it is the page
    as it printed, and a camera app reads it."""
    leading(world, "Pantry sort", "the food pantry")
    with pytest.raises(ActError, match='no sign for "Gala"'):
        act(world, "ken", "scan", "sign", "Gala")
    event, code = sql(world, "SELECT e.id, e.checkin_code FROM events e JOIN projects p "
                             "ON p.id = e.project_id WHERE p.title = 'Pantry sort'")[0]
    act(world, "ken", "goto", "/#/projects")
    assert act(world, "ken", "scan", "sign", "pantry") == (
        "there is no sign posted for Pantry sort: no one has printed one. Its leader can show "
        'you the code on their phone: scan "Rosa Delgado"')
    act(world, "rosa", "goto", f"/#/events/{event}/lead")
    sheet = act(world, "rosa", "click", "Print sign")
    assert re.fullmatch(r'the print sheet is open, the page as it will print:\n"Pantry sort / .*'
                        r"Here to help\? Scan this code with your phone's camera to check in\..*"
                        r'"\npress Enter to Print on a printer you have to hand, click "Save as '
                        r'PDF" to save it in Files on this iPhone, or press Escape to Cancel',
                        sheet), sheet
    assert act(world, "rosa", "look") == sheet
    assert act(world, "rosa", "press", "Escape") == "ok"  # canceled: nothing printed
    act(world, "rosa", "click", "Print sign")
    assert act(world, "rosa", "click", "Save as PDF") == (
        'saved as a PDF, "Pantry sort sign.pdf", in Files on this iPhone')
    assert act(world, "ken", "scan", "sign", "pantry").startswith("there is no sign posted")
    act(world, "rosa", "click", "Print sign")
    assert act(world, "rosa", "click", "Save as PDF") == (
        'saved as a PDF, "Pantry sort sign 2.pdf", in Files on this iPhone')  # as Files names it
    act(world, "rosa", "click", "Print sign")
    assert act(world, "rosa", "press", "Enter") == "printed on paper: the page is in your hand"
    kept = sorted((world.dir / "prints").glob("rosa-*.png"))
    assert len(kept) == 3  # each printed or saved, as it printed: no canceled one
    said = act(world, "ken", "scan", "sign", "pantry")
    assert said.startswith(f"the camera app read a link; tapped, it opened\nnow at /#/c/{code}")
    assert "I agree" in act(world, "ken", "look")


@browser
def test_someone_scanned_holds_up_the_code_on_their_page(world):
    """Run 4's Rosa left her lead screen at Who's coming (her 👥 going opens it there), the event's
    code above it, off the screen, and her turn was over: Ken's camera saw names only. Someone
    asked for their code holds it up: a scan sees the check-in code on their page."""
    leading(world, "Bike repair", "the library")
    event, code = sql(world, "SELECT e.id, e.checkin_code FROM events e JOIN projects p "
                             "ON p.id = e.project_id WHERE p.title = 'Bike repair'")[0]
    act(world, "rosa", "goto", f"/#/events/{event}/lead/coming")
    in_view = """() => { const r = document.querySelector('img[alt="Check-in QR code"]')
                          .getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight }"""
    assert not world.evaluate("rosa", in_view)  # as she left it
    act(world, "ken", "goto", "/#/projects")
    said = act(world, "ken", "scan", "Rosa Delgado")
    assert said.startswith(f"the camera app read a link; tapped, it opened\nnow at /#/c/{code}"), said


@browser
def test_a_guest_leading_is_known_by_the_browser_that_is_them(world):
    """Run 3's Rosa led as a guest, with no email, and the sign's lookup knew its leaders by email
    alone: it crashed, and June, at the pavilion, could not check in. A leader is whoever of the
    cast a browser is signed in as, a guest too."""
    assert not sql(world, "SELECT 1 FROM users WHERE email = 'june@example.com'")
    act(world, "june", "goto", "/")
    post_project(world, "june", "Bake sale", "the church hall")
    act(world, "ken", "goto", "/#/projects")
    assert act(world, "ken", "scan", "sign", "bake") == (
        "there is no sign posted for Bake sale: no one has printed one. Its leader can show "
        'you the code on their phone: scan "June Whitaker"')


@browser
def test_a_print_sheet_saves_a_pdf_where_the_device_keeps_files():
    """Run 3's Ken "saw only a printed message", and Rosa "couldn't tell how to get that to the
    church office": the line named a file of the sim's. A print sheet offers a printer or Save as
    PDF, and says where the PDF goes, as each device does."""
    for device, files in (("iphone", "Files on this iPhone"), ("android", "Downloads on this "
                          "phone"), ("desktop", "Downloads on this computer")):
        sheet = people.PrintSheet("Your service record", people.PrintSheet.FILES[device], None)
        assert people.shows(sheet) == (
            'the print sheet is open, the page as it will print:\n"Your service record"\npress '
            'Enter to Print on a printer you have to hand, click "Save as PDF" to save it in '
            f"{files}, or press Escape to Cancel")


@browser
def test_a_group_text_takes_one_share_to_everyone_of_the_cast_on_it(world, monkeypatch):
    """Run 3's Rosa, with a group text of about forty, could text her share sheet's link to one
    person at a time, and every run ranked it against the app. A group text the scenario names is
    one a person on it texts and shares into, as on a phone: those of the cast on it get it, as
    from the group, the rest outside the cast are in the side log; one they are not on is no one
    they can text."""
    monkeypatch.setattr(world.people, "groups", {
        "Creek crew": people.Group("Creek crew", ("rosa", "june", "ken"), "about forty more"),
        "Book club": people.Group("Book club", ("june", "ken"), "")})
    link = world.base + leading(world, "Creek day").replace("/#/", "/")  # Share sends it without its #
    sheet = act(world, "rosa", "click", "Share")
    assert sheet.endswith('text <name> "<your words>" sends it to them with the link (a group '
                          'text too, by its name: "Creek crew"); press Enter to Copy the link, or '
                          "Escape to close it")
    assert act(world, "rosa", "text", "Creek", "crew", "Hi all! Saturday 9-12 - Rosa") == (
        'sent to the group "Creek crew"')
    assert act(world, "rosa", "look").startswith("page: /#/projects/")  # shared, it closed
    body = f"Hi all! Saturday 9-12 - Rosa {link}"
    assert re.search(rf'- \(new\) Rosa Delgado in "Creek crew", \w+ \d+ [\d:]+ [AP]M: '
                     rf'"{re.escape(body)}"', act(world, "june", "texts"))
    texted = lambda person: [m for m in world.inbox(person) if m["kind"] == "text"]  # noqa: E731
    got = texted("ken")[-1]
    assert (got["from"], got["group"], got["body"]) == ("Rosa Delgado", "Creek crew", body)
    assert re.search(r'- you in "Creek crew", .*: "Hi all!', act(world, "rosa", "texts"))
    assert body not in [m["body"] for m in texted("rosa")]  # her own is not told back
    log = [json.loads(x) for x in (world.dir / "log.jsonl").read_text().splitlines()]
    sent = [x for x in log if x["kind"] == "text" and x["to"] == "Creek crew"][-1]
    assert (sent["cast"], sent["outside"], sent["body"]) == (["june", "ken"], "about forty more",
                                                              body)
    assert act(world, "june", "text", "Creek crew", "See you there!") == (
        'sent to the group "Creek crew"')  # whoever is on it answers into it
    assert texted("rosa")[-1]["body"] == texted("ken")[-1]["body"] == "See you there!"
    assert act(world, "rosa", "text", "Book club", "hi") == "sent to Book club"  # not on it
    assert texted("june") == [] and texted("ken") == []


@browser
def test_a_phones_share_opens_its_share_sheet_to_text_or_copy_the_link(world):
    """Run 2's Rosa saw only "Link copied": Chrome here has no navigator.share, where a phone's
    browser opens its share sheet. A phone's here does: the title and the link, texted to
    someone with their words or copied. A desktop's Chrome on Linux still copies it."""
    project = leading(world, "Creek cleanup")
    link = world.base + project.replace("/#/", "/")  # Share sends it without its #, for its card
    sheet = act(world, "rosa", "click", "Share")
    assert sheet == ('the share sheet is open:\n"Creek cleanup"\n' + link + "\n"
                     'text <name> "<your words>" sends it to them with the link; press Enter '
                     "to Copy the link, or Escape to close it")
    assert act(world, "rosa", "look") == sheet
    with pytest.raises(ActError, match="answer the pop-up first"):
        act(world, "rosa", "click", "Follow")
    assert act(world, "rosa", "text", "Ken", "Cleanup Saturday, come?") == "sent to Ken Okafor"
    assert world.inbox("ken")[-1]["body"] == f"Cleanup Saturday, come? {link}"
    assert act(world, "rosa", "look").startswith("page: /#/projects/")  # shared, it closed
    act(world, "rosa", "click", "Share")
    assert act(world, "rosa", "press", "Enter") == "ok"  # Copy
    act(world, "rosa", "text", "Ken", "{paste}")
    assert world.inbox("ken")[-1]["body"] == link
    act(world, "rosa", "click", "Share")
    assert act(world, "rosa", "press", "Escape") == "ok"  # closed: the app says nothing
    act(world, "june", "goto", project)
    assert act(world, "june", "click", "Share") == 'shows: "Link copied"'


def test_a_date_and_time_said_as_a_person_says_it_is_what_the_picker_sets():
    """What a person gives a date and time picker, in their own words, as the box holds it; a
    date with no year is the next one; a time alone keeps the date already picked."""
    now = datetime(2026, 12, 9, 8, 30, tzinfo=ZoneInfo("America/Chicago")).timestamp()
    tz = "America/Chicago"

    def said(text, kind="datetime-local", was=""):
        return people.picked(text, kind, now, tz, was)
    assert said("Saturday, December 12 at 9 am") == "2026-12-12T09:00"
    assert said("Dec 12, 2026, 9:00 AM") == "2026-12-12T09:00"
    assert said("Sat, Dec 12, 2026, 9:00 AM") == "2026-12-12T09:00"  # as look shows it
    assert said("12/12/2026 9:30 PM") == "2026-12-12T21:30"
    assert said("2026-12-12 09:00") == "2026-12-12T09:00"
    assert said("January 9, 10am") == "2027-01-09T10:00"  # the next January 9
    assert said("12 December 2026, 14:15") == "2026-12-12T14:15"
    assert said("tomorrow at noon") == "2026-12-10T12:00"
    assert said("Saturday 9am") == "2026-12-12T09:00"
    assert said("9:30 am", was="2026-12-12T09:00") == "2026-12-12T09:30"
    assert said("Dec 19", was="2026-12-12T09:00") == "2026-12-19T09:00"
    assert said("Dec 19", kind="date") == "2026-12-19"
    assert said("1:30 pm", kind="time") == "13:30"
    with pytest.raises(ActError, match='a date and a time, as "Sat, Dec 12, 2026, 9:00 AM"'):
        said("9:30 am")
    with pytest.raises(ActError, match="a date and a time"):
        said("sometime next week")
    with pytest.raises(ActError, match="a date and a time"):
        said("Dec 32 9am")


@browser
def test_a_date_and_time_box_is_a_picker_read_and_set_as_a_person_does(world):
    """Run 2's Rosa read the start as a box to type a technical format into, with no example. A
    person gets a picker: look shows a date and time to pick, as they read one, and type takes
    it as they would say it."""
    act(world, "june", "goto", "/#/projects/new")
    assert re.search(r'\[e\d+\] date and time picker "Starts at" \(empty\)',
                     act(world, "june", "look"))
    act(world, "june", "type", "Starts at", "Saturday, January 9, 2027 at 9 am")
    assert re.search(r'\[e\d+\] date and time picker "Starts at" \(= "Sat, Jan 9, 2027, '
                     r'9:00 AM"[,)]', act(world, "june", "look"))
    assert world.evaluate("june", "() => document.querySelector('[type=datetime-local]')"
                                  ".value") == "2027-01-09T09:00"
    act(world, "june", "type", "Starts at", "10:30 am")
    assert '(= "Sat, Jan 9, 2027, 10:30 AM"' in act(world, "june", "look")
    with pytest.raises(ActError, match="nothing set: this picker takes a date and a time"):
        act(world, "june", "type", "Starts at", "whenever suits")


@browser
def test_a_switch_beside_its_words_is_one_control(world):
    """Me's Dark mode: a checkbox hidden under a switch, labelled by its words and by the switch
    around it, is one checkbox to a screen reader (Chrome's accessibility tree), so one to look."""
    act(world, "june", "goto", "/#/me")
    screen = act(world, "june", "look")
    assert screen.count('checkbox "Dark mode"') == 1, screen
    tree = world.call(world.people.all["june"].page.locator("body").aria_snapshot())
    assert tree.count('checkbox "Dark mode"') == 1, tree
    act(world, "june", "click", "Dark mode")
    assert 'checkbox "Dark mode" (checked' in act(world, "june", "look")
    act(world, "june", "click", "Dark mode")


@browser
def test_a_wait_is_minutes_of_the_worlds_time_on_a_screen_held_open(world, monkeypatch):
    """wait 15: they sit and watch up to 15 minutes of the world's time (a run lets it pass at
    once while no one else is acting: sim/run.py). The world says whom, till when; time passing
    leaves their page as it is, held open, and ends the wait."""
    import threading
    monkeypatch.setattr(world.people, "wait_s", 30)
    act(world, "june", "goto", "/#/me")
    world.evaluate("june", "() => { window.__held = true; }")
    waited = []
    watching = threading.Thread(target=lambda: waited.append(act(world, "june", "wait", "15")))
    watching.start()
    for _ in range(50):
        if world.waiting(["june"]):
            break
        time.sleep(0.1)
    until = world.waiting(["june"])
    assert abs(until - (world.clock() + 15 * 60)) < 5
    assert world.waiting(["june", "ken"]) is None  # Ken is not waiting
    world.advance_to(until, keep=["june"])
    watching.join(15)
    assert waited == ["nothing on the screen changed in 15 min"]
    assert world.evaluate("june", "() => window.__held") is True  # not reloaded
    assert world.waiting(["june"]) is None
    with pytest.raises(ActError, match="wait <minutes>: how long they would sit and watch"):
        act(world, "june", "wait", "a while")



@browser
def test_a_wait_ends_where_the_turns_time_does(world, monkeypatch):
    """A run gives a turn till the person's own next line (sim/run.py): a wait that would sit
    past it ends there, and says the turn goes no further."""
    import threading
    monkeypatch.setattr(world.people, "wait_s", 30)
    monkeypatch.setitem(world.people.ends, "june", world.clock() + 5 * 60)
    act(world, "june", "goto", "/#/me")
    waited = []
    watching = threading.Thread(target=lambda: waited.append(act(world, "june", "wait", "15")))
    watching.start()
    for _ in range(50):
        if world.waiting(["june"]):
            break
        time.sleep(0.1)
    until = world.waiting(["june"])
    assert until == world.people.ends["june"]
    world.advance_to(until, keep=["june"])
    watching.join(15)
    assert waited == ["nothing on the screen changed in 5 min. This turn ends here: stop and "
                      "write your diary."]

# What reaches their phone: the world is everyone's push service

def test_the_push_service_opens_what_is_sent_to_an_endpoint_it_made():
    """The app's real send (pywebpush, VAPID-signed) to an endpoint of the world's: decrypted
    with the keys the world holds, for the browser it was made for; once unsubscribed, 410."""
    import asyncio

    from py_vapid import Vapid01
    from pywebpush import WebPushException, webpush

    from sim.push import PushService

    async def run():
        got = asyncio.Queue()
        service = PushService(lambda owner, data: got.put((owner, data)))
        signer = Vapid01()
        signer.generate_keys()
        sub = service.subscribe("ken's phone", "the app's key")
        send = lambda: webpush(  # noqa: E731
            {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
            data=json.dumps({"title": "Rosa Delgado"}), vapid_private_key=signer,
            vapid_claims={"sub": "https://localhost"}, timeout=5)
        try:
            assert (await asyncio.to_thread(send)).status_code == 201
            owner, data = await asyncio.wait_for(got.get(), 5)
            assert (owner, json.loads(data)) == ("ken's phone", {"title": "Rosa Delgado"})
            service.unsubscribe(sub["endpoint"])
            with pytest.raises(WebPushException) as gone:
                await asyncio.to_thread(send)
            assert gone.value.response.status_code == 410
        finally:
            service.close()
    asyncio.run(run())


@browser
def test_a_follower_gets_the_buzz_on_android_and_on_an_iphone_once_installed(tmp_path):
    """The done-check: Ken (Android) follows Rosa and allows notifications; Rosa RSVPs; his
    lock screen shows it, wait wakes on it, and tapping it opens the event. June on an iPhone
    can't in Safari (the app says to add it to the Home Screen); installed, signed in afresh
    there and allowed, she gets the next one. June at her desk says no, and gets nothing."""
    import threading

    w = start(tmp_path, cast_in(tmp_path / "cast"))
    try:
        register(w, "rosa")
        project = post_project(w, "rosa", "Govalle Park creek cleanup", "Govalle Park", 48)
        rosa = int(sql(w, "SELECT id FROM users WHERE email = 'rosa@example.com'")[0][0])

        def notify_me(person, allow=True):
            act(w, person, "goto", f"/#/u/{rosa}")
            if 'button "Follow"' in act(w, person, "look"):
                act(w, person, "click", "Follow")
                if 'button "Use this name"' in act(w, person, "look"):   # a guest is asked its name first
                    act(w, person, "type", "Your name", people.card(w.cast, person).name)
                    act(w, person, "click", "Use this name")
            act(w, person, "click", "Notifications")
            # the card names the device as the app sees it (ui.js deviceWord): June at her desk, a computer
            where = "phone" if w.evaluate(person, "() => matchMedia('(pointer: coarse)').matches") else "computer"
            assert "wants to send you notifications" in act(
                w, person, "click", f"Notify me on this {where}")
            return act(w, person, "press", "Enter" if allow else "Escape")

        act(w, "ken", "goto", project)
        assert notify_me("ken") == 'shows: "Notifications on 🔔"'
        register(w, "june")
        assert notify_me("june", allow=False) == 'shows: "Your browser blocked notifications."'
        assert act(w, "ken", "notifications") == "no notifications"

        waited = []
        waiting = threading.Thread(target=lambda: waited.append(act(w, "ken", "wait")))
        waiting.start()
        time.sleep(1)
        act(w, "rosa", "goto", project)
        act(w, "rosa", "click", "RSVP")
        waiting.join(15)
        # His phone buzzes, and the bell on the screen he is on says it (its stream, G7):
        # wait wakes on whichever comes first.
        assert waited and (waited[0] == "a notification came: notifications shows it"
                           or 'link "Notifications, 1 new"' in waited[0]), waited
        deadline = time.monotonic() + w.people.load_s
        while (lock := act(w, "ken", "notifications")) == "no notifications":
            assert time.monotonic() < deadline, "the notification never came"
            time.sleep(0.2)
        assert re.fullmatch(r"notifications, newest first:\n1\. \(new\) \w+ \d+ [\d:]+ [AP]M, "
                            r"Rosa Delgado: is going to Govalle Park creek cleanup", lock), lock
        assert "(new)" not in act(w, "ken", "notifications")
        assert act(w, "ken", "tap", "1") == "now at /#/events/1"
        assert act(w, "ken", "notifications") == "no notifications"
        assert act(w, "june", "notifications") == "no notifications"
        with pytest.raises(ActError, match="install is an iPhone's Add to Home Screen"):
            act(w, "ken", "install")

        w.call(w.by_hand("use", "june", ["phone"]))  # her iPhone, in Safari
        act(w, "june", "goto", "/#/notifications")
        assert "add Active Impact to your Home Screen first" in act(w, "june", "look")
        assert w.evaluate("june", "() => ['PushManager' in window, 'Notification' in window, "
                                  "matchMedia('(display-mode: standalone)').matches]") == [
            False, False, False]
        said = act(w, "june", "install")
        assert said.startswith("Active Impact is on the Home Screen; opened from there")
        assert w.evaluate("june", "() => ['PushManager' in window, navigator.standalone, "
                                  "matchMedia('(display-mode: standalone)').matches]") == [
            True, True, True]
        if "wants to know your location" in said:  # a first open logs
            act(w, "june", "press", "Enter")
        with pytest.raises(ActError, match="on the Home Screen already"):
            act(w, "june", "install")
        act(w, "june", "click", "Me")
        assert "browsing as a guest" in act(w, "june", "look")  # its storage is not Safari's
        act(w, "june", "type", "Email", "june@example.com")
        act(w, "june", "type", "Password", "password123")
        act(w, "june", "click", "Create account")  # signs her in
        assert notify_me("june") == 'shows: "Notifications on 🔔"'
        act(w, "june", "click", "Home")
        second = post_project(w, "rosa", "Boggy Creek trail cleanup", "Boggy Creek", 72)
        act(w, "rosa", "goto", second)
        act(w, "rosa", "click", "RSVP")
        deadline = time.monotonic() + w.people.load_s  # the sim's longest wait: 10 s ran out at load 25
        while "Boggy Creek" not in act(w, "june", "notifications"):
            assert time.monotonic() < deadline, "the notification never came"
            time.sleep(0.2)
        assert act(w, "june", "tap", "1") == "now at /#/events/2"
        got, deadline = [], time.monotonic() + w.people.load_s  # his push may come after hers
        while not got:  # a run's next turn: what reached his phone since, told once
            assert time.monotonic() < deadline, "Ken's notification never came"
            time.sleep(0.2)
            got = w.inbox("ken")
        assert [(m["kind"], m["on"]) for m in got] == [("notification", "phone")]
        assert got[0]["body"] == "Rosa Delgado: is going to Boggy Creek trail cleanup"
        assert w.inbox("ken") == []
        assert "Boggy Creek trail cleanup" in act(w, "ken", "notifications")
    finally:
        stop(w)



@browser
def test_an_account_saved_slowly_says_so(world):
    """At load 25 (12-20, main alone) Create account outlasted the 4 s the sim waited on a request
    in flight and read "ok", the account saved. An action answered in place now waits on its
    request as long as on a page it opened, load_s, as Lit's sim does (lit 65571af)."""
    act(world, "june", "goto", "/")
    ctx, url = world.people.all["june"].ctx, world.base + "/api/auth/convert"

    async def held(route):  # the app answering 5.5 s late, as a loaded box does
        await asyncio.sleep(5.5)
        try:
            await route.continue_()
        except Exception:  # the page left meanwhile
            pass
    world.call(ctx.route(url, held))
    try:
        register(world, "june")
    finally:
        world.call(ctx.unroute(url, held))
