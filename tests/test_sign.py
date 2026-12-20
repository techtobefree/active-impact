"""The sign (G3): the leader's screen of an event, printed, is one clean page to pin up.

Rosa wants the event's check-in code on paper at the pavilion. Printing her screen of the
event (#/events/:id/lead), from its Print sign button or the browser's own Print, gives one
page: the project's name, the date and place, the code large and the words that tell a
stranger what to do with it, and nothing else of the screen.
"""
from __future__ import annotations

import re
import zlib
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
    # Saved as a PDF, the file takes the page's title: while it prints, the title names it.
    assert phone.title() == f"{CLEANUP} sign"

    # As it prints, on a letter page's printable area (8.5 by 11 less .6 inch margins): the
    # name, the date and place, the code, the words, and nothing else.
    phone.set_viewport_size({"width": round(7.3 * INCH), "height": round(9.8 * INCH)})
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
    phone.set_viewport_size({"width": 390, "height": 844})
    phone.emulate_media(media="screen")
    expect(phone.get_by_text(WORDS[0])).to_be_hidden()
    expect(phone.locator("#nav")).to_be_visible()


def test_a_long_name_and_address_still_print_on_one_page_with_the_code_whole(register, phone):
    """120 characters each: the code gives up size, never the page or its whole."""
    rosa, _me = _phone_guest(phone)
    title = ("Govalle Park and Boggy Creek greenbelt cleanup with the parish youth group, "
             "the neighbors, and anyone who brings their gloves")[:120]
    place = ("Govalle Park, 5200 Bolm Rd, Austin, TX 78721: the pavilion by the creek, past "
             "the playground, look for the green canopy tents")[:120]
    assert (len(title), len(place)) == (120, 120)
    ev = first_event(make_project(rosa, title=title, location_text=place))
    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.wait_for_function("document.querySelector('.qr img') && "
                            "document.querySelector('.qr img').naturalWidth > 0")
    phone.emulate_media(media="print")
    assert _pages(phone.pdf(format="Letter")) == 1
    assert _pages(phone.pdf(format="A4")) == 1
    # On a letter page's printable area (8.5 by 11 less .6 inch margins): all of it, the code
    # whole and still large.
    phone.set_viewport_size({"width": round(7.3 * INCH), "height": round(9.8 * INCH)})
    box = phone.get_by_role("img", name="Check-in QR code").bounding_box()
    assert box["width"] >= 3 * INCH and abs(box["width"] - box["height"]) < 2, box
    last = phone.get_by_text(WORDS[1]).bounding_box()
    assert last["y"] + last["height"] <= 9.8 * INCH, last
    assert box["y"] >= phone.get_by_text(place).bounding_box()["y"], box


def test_print_sign_waits_for_the_code(register, phone):
    """Tapped before the code has come (a slow phone), the sign is printed once it has."""
    rosa, _me = _phone_guest(phone)
    ev = first_event(make_project(rosa, title=CLEANUP))
    held = []
    phone.route("**/qr.svg", lambda route: held.append(route))
    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.get_by_role("button", name="Print sign").wait_for()
    phone.evaluate("() => { window.__printed = []; window.print = () => {"
                   " window.__printed.push(document.querySelector('.qr img').naturalWidth); }; }")
    phone.get_by_role("button", name="Print sign").click()
    phone.wait_for_timeout(300)
    assert phone.evaluate("window.__printed") == []
    held[0].continue_()
    phone.wait_for_function("window.__printed.length === 1")
    assert phone.evaluate("window.__printed")[0] > 0


def _fills(pdf: bytes) -> set[tuple]:
    """Every fill color the PDF paints with (its content streams' rg operators)."""
    fills = set()
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            data = zlib.decompress(m.group(1))
        except zlib.error:
            continue
        fills |= {tuple(round(float(x), 3) for x in f)
                  for f in re.findall(rb"([\d.]+) ([\d.]+) ([\d.]+) rg\b", data)}
    return fills


def test_with_dark_mode_on_the_sign_is_black_on_white_paper(register, phone):
    """Even printed with the browser's background graphics on: no dark page around it."""
    rosa, _me = _phone_guest(phone)
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    phone.evaluate("() => localStorage.setItem('ai_theme', 'dark')")
    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.reload()
    phone.wait_for_function("document.querySelector('.qr img') && "
                            "document.querySelector('.qr img').naturalWidth > 0")
    assert phone.evaluate("document.documentElement.dataset.theme") == "dark"
    phone.emulate_media(media="print")
    for backgrounds in (False, True):
        pdf = phone.pdf(format="Letter", print_background=backgrounds)
        assert _pages(pdf) == 1
        assert _fills(pdf) <= {(0.0, 0.0, 0.0), (1.0, 1.0, 1.0)}, (backgrounds, _fills(pdf))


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
