"""What a heaviest user finds a year in: an organizer who has run many events.

1. Print roster before the day lists who said they are coming, a box each to tick at the door,
   then blank ruled rows for walk-ins; once over, the paper holds only who came.
2. "Add event" opens with the last one's place, hours and how many.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app import db
from tests.conftest import choose_name
from tests.test_event_side import CLEANUP, PAVILION, _checked_in, _print_roster
from tests.test_plain_words import _phone_guest
from tests.test_rsvp import first_event, make_project


def _paper(phone):
    """The printed page's lines, and the rows of its list of who is still coming."""
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    return lines, phone.locator(".roster-coming tbody tr").all_inner_texts()


def _walk_in_rows(phone):
    """The blank rows a walk-in writes on: each ruled and tall enough for a name."""
    rows = phone.locator(".roster-walk-ins tbody tr")
    for n in range(rows.count()):
        assert rows.nth(n).inner_text().strip() == ""
        assert rows.nth(n).bounding_box()["height"] >= 20
        assert rows.nth(n).locator("td").evaluate("td => getComputedStyle(td).borderBottomStyle") == "solid"
    return rows.count()


def _print_again(phone, ev):
    phone.evaluate("window.dispatchEvent(new Event('afterprint'))")
    phone.set_viewport_size({"width": 390, "height": 844})
    phone.emulate_media(media="screen")
    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.reload()
    phone.locator("#view .section-label", has_text="Who's coming (").wait_for()
    _print_roster(phone)
    return _paper(phone)


def test_the_roster_printed_before_the_day_lists_who_is_coming_a_box_each(register, phone):
    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    june, _j, _ = register("june", display_name="June Whitaker")
    ana, _a, _ = register("ana", display_name="ana Ruiz")
    for who in (june, ana):
        assert who.post(f"/api/events/{ev['id']}/rsvp").status_code in (200, 201)

    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.locator("#view .section-label", has_text="Who's coming (2)").wait_for()
    _print_roster(phone)
    lines, rows = _paper(phone)
    assert lines[:2] == [CLEANUP, f"📍 {PAVILION}"], lines
    assert "Said they are coming (2)" in lines, lines
    assert [r.strip() for r in rows] == ["ana Ruiz", "June Whitaker"], rows   # by name, to find one
    assert "No one has checked in." not in lines, lines
    boxes = phone.locator(".roster-coming tbody tr .tick")
    assert boxes.count() == 2
    assert all(boxes.nth(n).bounding_box()["width"] >= 10 for n in range(2))
    # After the names, lines for who did not say.
    assert _walk_in_rows(phone) == 5
    assert lines.index("Walk-ins") > lines.index("June Whitaker"), lines

    # On the day June has checked in: she is on the check-ins, Ana still to tick.
    _checked_in(june, ev, 5)
    lines, rows = _print_again(phone, ev)
    assert [r.strip() for r in rows] == ["ana Ruiz"], rows
    assert "Said they are coming, not checked in (1)" in lines, lines
    assert any(ln.startswith("June Whitaker\t") for ln in lines), lines
    assert _walk_in_rows(phone) == 5

    # Over: only who came.
    db.query("UPDATE participations SET checked_out_at = now(), minutes = 30, tokens_awarded = 1")
    db.query("UPDATE events SET status = 'completed' WHERE id = %s", (ev["id"],))
    lines, rows = _print_again(phone, ev)
    assert rows == [] and not any("ana Ruiz" in ln or "coming" in ln for ln in lines), lines
    assert _walk_in_rows(phone) == 0 and "Walk-ins" not in lines, lines


def test_add_event_opens_with_the_last_ones_place_hours_and_how_many(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text="Old Hall", expected_minutes=60)
    later = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    r = rosa.post(f"/api/projects/{creek['id']}/events", json={
        "location_text": PAVILION, "starts_at": later, "expected_minutes": 150, "volunteers_needed": 12})
    assert r.status_code == 201, r.text

    phone.goto(f"/#/projects/{creek['id']}")
    phone.get_by_role("button", name="＋ Add event").click()
    form = phone.locator("form", has=phone.get_by_role("heading", name="Add event"))
    expect(form.get_by_label("Location")).to_have_value(PAVILION)
    expect(form.get_by_label("How long (hours)")).to_have_value("2.5")
    expect(form.get_by_label("How many volunteers do you need?")).to_have_value("12")
    expect(form.get_by_label("Starts at")).to_have_value("")   # the one thing that is new
