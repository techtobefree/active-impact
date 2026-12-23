"""Coming back a week after a cleanup.

1. Nothing kept the next event she is going to in her week: under ✓ Going, wherever it shows,
   "Add to calendar", its name, place, time and link.
2. The ended event she came to gave no way on to the next: it names its organizers, with Follow
   beside each, as an organizer invites only those who follow them or whom they follow
   (SOCIAL.md S12).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from tests.conftest import _chrome_page, choose_name
from tests.test_my_service import _session
from tests.test_plain_words import CLEANUP, _event_code_check_in, _phone_guest
from tests.test_rsvp import first_event, make_project

PAVILION = "Govalle Park, pavilion; east side"
STARTS = "2031-01-02T16:00:00+00:00"


def _unfold(text):
    return text.replace("\r\n ", "").split("\r\n")


def test_an_event_is_served_as_a_calendar_entry(register, api):
    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    title = "Pantry sort, and a very long name that has to fold: canned goods, dry goods, produce"
    ev = first_event(make_project(rosa, title=title, location_text=PAVILION, starts_at=STARTS,
                                  expected_minutes=150))
    # No session: a phone's calendar opens the link itself.
    r = api.get(f"/api/events/{ev['id']}/calendar.ics")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "text/calendar; charset=utf-8"
    assert f'filename="event-{ev["id"]}.ics"' in r.headers["content-disposition"]
    assert all(len(line.encode()) <= 75 for line in r.text.split("\r\n"))
    lines = _unfold(r.text)
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-2:] == ["END:VCALENDAR", ""]
    for line in (
        "VERSION:2.0", "BEGIN:VEVENT", f"UID:event-{ev['id']}@testserver",
        "DTSTART:20310102T160000Z", "DTEND:20310102T183000Z",
        r"SUMMARY:Pantry sort\, and a very long name that has to fold: canned goods\, dry goods\, produce",
        r"LOCATION:Govalle Park\, pavilion\; east side",
        f"URL:http://testserver/#/events/{ev['id']}",
        f"DESCRIPTION:http://testserver/#/events/{ev['id']}", "END:VEVENT",
    ):
        assert line in lines, (line, lines)
    assert api.get("/api/events/999999/calendar.ics").status_code == 404


def test_add_to_calendar_is_under_going_wherever_it_shows(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION, starts_at=STARTS)
    ev = first_event(creek)
    june, _ = _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    link = phone.get_by_role("link", name="📅 Add to calendar", exact=True)

    phone.goto(f"/#/events/{ev['id']}")
    expect(phone.get_by_role("button", name="RSVP", exact=True)).to_be_visible()
    expect(link).to_have_count(0)   # nothing to keep until she is going
    assert june.post(f"/api/events/{ev['id']}/rsvp").status_code == 200

    for path in ("/#/", f"/#/projects/{creek['id']}", f"/#/events/{ev['id']}"):
        phone.goto(path)
        phone.reload()
        expect(link).to_have_attribute("href", f"/api/events/{ev['id']}/calendar.ics")
        # It hands over the file and leaves her where she is, the Home card (a link) not followed.
        with phone.expect_download() as got:
            link.click()
        assert got.value.suggested_filename == f"event-{ev['id']}.ics"
        assert phone.url.endswith(path), (path, phone.url)


def test_an_android_phone_adds_it_to_google_calendar(register, live_server):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION, starts_at=STARTS,
                                  expected_minutes=150))
    with _chrome_page(live_server, "", device="Pixel 7") as android:
        june, _ = _phone_guest(android)
        assert june.post(f"/api/events/{ev['id']}/rsvp").status_code == 200
        android.goto(f"/#/events/{ev['id']}")
        link = android.get_by_role("link", name="📅 Add to calendar", exact=True)
        expect(link).to_have_attribute("target", "_blank")
        url = urlsplit(link.get_attribute("href"))
    assert (url.netloc, url.path) == ("calendar.google.com", "/calendar/render")
    assert {k: v[0] for k, v in parse_qs(url.query).items()} == {
        "action": "TEMPLATE", "text": CLEANUP, "location": PAVILION,
        "dates": "20310102T160000Z/20310102T183000Z",
        "details": f"{live_server}/#/events/{ev['id']}"}


def test_an_ended_event_i_came_to_offers_to_follow_its_organizer(register, phone):
    from playwright.sync_api import expect

    ana, ana_me, ana_token = register("ana", display_name="Ana Ruiz")
    creek = make_project(ana, title=CLEANUP)
    ev = first_event(creek)
    june, june_me = _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    follow_words = "Follow Ana Ruiz so they can invite you to the next one."
    follow = phone.get_by_role("button", name="Follow", exact=True)

    # While it is on: she is there, nothing about the next one yet.
    _event_code_check_in(june, ev)
    phone.goto(f"/#/events/{ev['id']}")
    expect(phone.get_by_role("button", name="Check out")).to_be_visible()
    expect(phone.get_by_text(follow_words)).to_have_count(0)

    assert ana.post(f"/api/events/{ev['id']}/close").status_code == 200
    phone.reload()
    card = phone.locator("#view section.card", has_text="Ana Ruiz")
    expect(card.get_by_role("link", name="Ana Ruiz")).to_have_attribute("href", f"#/u/{ana_me['id']}")
    expect(card).to_contain_text(follow_words)
    follow.click()
    expect(card.get_by_role("button", name="✓ Following")).to_be_visible()
    expect(card).to_contain_text("Ana Ruiz can invite you to the next one.")
    # And Ana can: June is in her follow graph now.
    later = ana.post(f"/api/projects/{creek['id']}/events", json={
        "location_text": PAVILION, "expected_minutes": 120, "starts_at": STARTS}).json()
    people = ana.get(f"/api/events/{later['id']}/invitable").json()
    assert [p["id"] for p in people] == [june_me["id"]]

    # Someone who did not come is offered nothing, nor the organizer on their own event.
    _ken, ken_me, ken_token = register("ken", display_name="Ken Okafor")
    for token, me in ((ken_token, ken_me), (ana_token, ana_me)):
        _session(phone, token, me)
        phone.goto(f"/#/events/{ev['id']}")
        phone.reload()
        expect(phone.locator("#view .pill", has_text="Ended")).to_be_visible()
        expect(phone.get_by_text("invite you to the next one")).to_have_count(0)


def test_a_guest_keeps_her_hours_when_the_iphone_empties_the_pages_storage(iphone):
    """Safari empties a site's storage, her token with it, after 7 days of browsing without a
    visit; the session's cookie, which the server set and no script can read, gives it back.
    Signed out, she stays out, however the sign-out went."""
    from playwright.sync_api import expect

    june, me = _phone_guest(iphone)
    r = june.post("/api/hours", json={
        "served_on": "2026-01-02", "minutes": 120, "organization": "Salt Lake City Public Library",
        "what": "Shelved returns", "supervisor": "Linda Diaz", "supervisor_contact": "ld@slcpl.org"})
    assert r.status_code == 201, r.text

    iphone.evaluate("() => localStorage.clear()")
    iphone.reload()
    iphone.wait_for_function("localStorage.getItem('ai_token')")
    assert iphone.evaluate("JSON.parse(localStorage.getItem('ai_user')).id") == me["id"]
    iphone.goto("/#/me")
    expect(iphone.locator("#view")).to_contain_text("Salt Lake City Public Library")


def test_a_sign_out_with_no_signal_does_not_come_back_at_the_next_open(register, phone):
    """Offline, the sign-out reaches no server, so the cookie stays: the page remembers it
    signed out and asks for a fresh guest."""
    from playwright.sync_api import expect

    _c, account, _t = register("mo", display_name="Mo")
    _phone_guest(phone)
    phone.goto("/#/login")
    phone.locator("input[name=email]").fill("mo@test.local")
    phone.locator("input[name=password]").fill("password123")
    phone.get_by_role("button", name="Sign in").click()
    phone.wait_for_url("**/#/")
    phone.goto("/#/me")
    expect(phone.get_by_role("button", name="Sign out")).to_be_visible()

    phone.context.set_offline(True)
    phone.get_by_role("button", name="Sign out").click()
    phone.wait_for_url("**/#/login")
    phone.context.set_offline(False)
    phone.goto("about:blank")
    phone.goto("/#/")
    phone.wait_for_function("localStorage.getItem('ai_token')")
    assert phone.evaluate("JSON.parse(localStorage.getItem('ai_user')).id") != account["id"]
