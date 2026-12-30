"""What a walk through the app as a new person met, each where it is.

An organizer's first sight of New service project is its form, and the waiver's template
note sits by the Waiver field, not above the Title. An event's length is planned in hours,
as people plan, and sent as the minutes the API keeps. Log a service with no event on
anywhere says so at once, asking nobody's location for a find that cannot come. An offer's
price is said by what it does for the offerer. The feed's tabs keep their words off their
edges at phone width. Me says who runs the app and how to reach them.
"""
from __future__ import annotations

from app import db as _db
from tests.conftest import choose_name
from tests.test_rsvp import make_project


def test_the_waiver_note_sits_by_the_waiver_not_above_the_title(register, phone):
    from playwright.sync_api import expect

    phone.goto("/#/projects/new")
    note = phone.get_by_text("Leaving the waiver blank uses our standard template")
    expect(note).to_be_visible()
    assert phone.locator(".banner").count() == 0
    title = phone.get_by_label("Title").bounding_box()
    waiver = phone.get_by_label("Waiver").bounding_box()
    assert note.bounding_box()["y"] > max(title["y"], waiver["y"])


def test_an_event_is_planned_in_hours(phone):
    import re

    from playwright.sync_api import expect

    choose_name(phone, "Rosa Diaz")
    phone.goto("/#/projects/new")
    phone.get_by_label("Title").fill("Creek cleanup")
    phone.get_by_label("Location").fill("Govalle Park")
    phone.get_by_label("Starts at").fill("2031-06-07T10:00")
    hours = phone.get_by_label("How long (hours)")
    expect(hours).to_have_value("2")
    hours.fill("1.5")
    phone.get_by_role("button", name="Create project").click()
    expect(phone).to_have_url(re.compile(r"/#/projects/\d+$"))
    pid = int(phone.evaluate("location.hash.split('/')[2]"))
    assert _db.query("SELECT expected_minutes FROM events WHERE project_id = %s", (pid,)) == [
        {"expected_minutes": 90}]


def test_log_a_service_with_no_event_on_says_so_at_once(register, phone):
    from playwright.sync_api import expect

    phone.goto("/#/log")
    expect(phone.get_by_text("No event is on now")).to_be_visible(timeout=3000)
    expect(phone.get_by_text("It will be on your public page.")).to_be_visible()
    # A photo and a name, before they are posted: who will see them.
    expect(phone.locator("#view")).to_contain_text("Anyone who opens the app can see it, under the name ")
    assert phone.evaluate("window.__located") == 0


def test_log_a_service_still_asks_where_you_are_when_an_event_is_on(register, phone):
    from datetime import datetime, timedelta, timezone

    owner, _o, _ = register("rosa_on")
    make_project(owner, starts_at=(datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat())
    phone.goto("/#/log")
    phone.wait_for_function("window.__located > 0")


def test_an_offers_price_is_said_by_what_it_does_for_the_offerer(register, phone):
    from playwright.sync_api import expect

    phone.goto("/#/catalog/new")
    expect(phone.get_by_text("A price in tokens keeps it for people who have served")).to_be_visible()


def test_the_feeds_tabs_keep_their_words_off_their_edges_at_phone_width(register, phone):
    make_project(register("tab_owner")[0])     # the tabs show once something is posted
    phone.goto("/")
    phone.get_by_role("button", name="Following").wait_for()
    # each tab's words, measured, against its own box: a hand's breadth of room each side
    room = phone.evaluate("""() => [...document.querySelectorAll('.tabs .act')].map((b) => {
        const r = document.createRange(); r.selectNodeContents(b);
        const t = r.getBoundingClientRect(), o = b.getBoundingClientRect();
        return Math.min(t.left - o.left, o.right - t.right);
    })""")
    assert len(room) == 4 and min(room) >= 6, room


def test_me_says_who_runs_the_app_and_how_to_reach_them(register, phone):
    from playwright.sync_api import expect

    phone.goto("/#/me")
    expect(phone.get_by_text("Active Impact (sidekick.center) is a non-profit")).to_be_visible()
    expect(phone.get_by_role("link", name="hello@sidekick.center")).to_have_attribute(
        "href", "mailto:hello@sidekick.center")
