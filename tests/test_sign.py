"""The sign (G3): the leader's screen of an event, printed, is one clean page to pin up.

Rosa wants the event's check-in code on paper at the pavilion. Printing her screen of the
event (#/events/:id/lead), from its Print sign button or the browser's own Print, gives one
page: the project's name, the date and place, the code large and the words that tell a
stranger what to do with it, and nothing else of the screen.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from tests.conftest import choose_name
from tests.test_plain_words import CLEANUP, _phone_guest
from tests.test_rsvp import first_event, make_project

PAVILION = "Govalle Park pavilion"
WORDS = [
    "Here to help? Scan this code with your phone's camera to check in.",
    "Leaving? Scan it again to check out.",
]
INCH = 96   # CSS px


def _pages(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page\b", pdf))


def test_the_leaders_screen_prints_as_one_page_sign(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))

    phone.goto(f"/#/events/{ev['id']}/lead")
    code = phone.get_by_role("img", name="Check-in QR code")
    expect(code).to_be_visible()
    phone.wait_for_function("document.querySelector('.qr img').naturalWidth > 0")

    # Its way: a button on the screen that opens the phone's Print.
    phone.evaluate("() => { window.__printed = 0; window.print = () => { window.__printed++; }; }")
    phone.get_by_role("button", name="Print sign").click()
    assert phone.evaluate("window.__printed") == 1

    # As it prints: the name, the date and place, the code, the words, and nothing else.
    phone.emulate_media(media="print")
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    assert len(lines) == 5, lines
    assert {CLEANUP, f"📍 {PAVILION}", *WORDS} <= set(lines), lines
    [when] = [ln for ln in lines if ln.startswith("🗓 ")]
    assert re.fullmatch(r"🗓 .+ \d{1,2}:\d{2}\s?[AP]M", when), when
    # Top to bottom: the name, where, when, the code large, the words under it.
    box = code.bounding_box()
    assert box["width"] >= 4.5 * INCH and box["height"] >= 4.5 * INCH, box
    top = [phone.get_by_text(t, exact=True).bounding_box()["y"]
           for t in (CLEANUP, f"📍 {PAVILION}", when)]
    words = phone.get_by_text(WORDS[0]).bounding_box()["y"]
    assert top == sorted(top) and top[-1] < box["y"] < box["y"] + box["height"] < words, (top, box, words)

    # One page, on letter paper and on A4.
    assert _pages(phone.pdf(format="Letter")) == 1
    assert _pages(phone.pdf(format="A4")) == 1

    # On the screen the words are not there: the leader holds the code up as before.
    phone.emulate_media(media="screen")
    expect(phone.get_by_text(WORDS[0])).to_be_hidden()
    expect(phone.locator("#nav")).to_be_visible()


def test_an_event_over_offers_no_sign(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    start = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    over = first_event(make_project(rosa, title="Old Hall sort", starts_at=start, expected_minutes=60))
    live = first_event(make_project(rosa, title=CLEANUP))

    phone.goto(f"/#/events/{live['id']}/lead")
    expect(phone.get_by_role("button", name="Print sign")).to_be_visible()
    phone.goto(f"/#/events/{over['id']}/lead")
    expect(phone.locator("main")).to_contain_text("This event is over")
    expect(phone.get_by_role("button", name="Print sign")).to_have_count(0)
