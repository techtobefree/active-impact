"""Time on a phone: the event's own clock and the night the clocks change.

The server's time is instants (TIMESTAMPTZ, now(), minutes added as minutes), so the
day an event falls on, midnight, a month's or a year's end and the clocks changing
change nothing there. A phone says those instants in its own zone (OVERVIEW.md D20),
and the leader's Edit event form turns one into a wall-clock time and back: on the
night the clocks fall back an hour comes twice, and a time in the second one read
back is the first.
"""
from __future__ import annotations

import contextlib

from app import db
from tests.conftest import _chrome_page
from tests.test_plain_words import _phone_guest
from tests.test_rsvp import first_event, make_project

# Chicago falls back at 2:00 on 1 November 2026: 1:30 comes at 06:30Z, then again at 07:30Z.
SECOND_ONE_THIRTY = "2026-11-01T07:30:00+00:00"


@contextlib.contextmanager
def _phone_in(live_server, zone):
    with _chrome_page(live_server, "", viewport={"width": 390, "height": 844},
                      is_mobile=True, has_touch=True, timezone_id=zone) as page:
        yield page


def test_editing_an_events_place_keeps_its_start_on_the_night_the_clocks_fall_back(live_server):
    """Rosa's overnight shift starts at the second 1:30 of that night. She corrects only
    its place, on her phone in Chicago: it still starts when it did, as does one at an
    ordinary time, to the second."""
    with _phone_in(live_server, "America/Chicago") as phone:
        from playwright.sync_api import expect

        rosa, _me = _phone_guest(phone)
        shift = first_event(make_project(rosa, title="Night shelter", expected_minutes=480))
        db.query("UPDATE events SET starts_at = %s WHERE id = %s", (SECOND_ONE_THIRTY, shift["id"]))
        day = first_event(make_project(rosa, title="Creek cleanup"))
        for ev, place in ((shift, "Shelter, side door"), (day, "Creek, north end")):
            before = db.query_one("SELECT starts_at FROM events WHERE id = %s", (ev["id"],))["starts_at"]
            phone.goto(f"/#/events/{ev['id']}/lead")
            phone.get_by_role("button", name="Edit event").click()
            phone.get_by_label("Location").fill(place)
            phone.get_by_role("button", name="Save event").click()
            expect(phone.locator("main")).to_contain_text(place)
            row = db.query_one("SELECT starts_at, location_text FROM events WHERE id = %s", (ev["id"],))
            assert (row["location_text"], row["starts_at"]) == (place, before)


def test_my_service_says_each_check_in_by_the_phones_clock_across_midnight_and_the_clocks(live_server):
    """Ken served the night the clocks fell back (3h 35m, while the wall clock moved 2h 35m),
    the night they sprang forward (1h, 1:30 to 3:30) and New Year's Eve past midnight.
    My service says each at the event's day, its check-out on the next day with that day,
    the time served as it was, on his phone in Chicago; in Tokyo each by Tokyo's clock."""
    served = (  # (starts_at, planned, checked in, checked out, minutes, tokens)
        ("2026-11-01T05:30Z", 180, "2026-11-01T05:25Z", "2026-11-01T09:00Z", 215, 4),
        ("2026-03-08T07:30Z", 120, "2026-03-08T07:30Z", "2026-03-08T08:30Z", 60, 1),
        ("2026-01-01T04:00Z", 240, "2026-01-01T03:55Z", "2026-01-01T07:20Z", 205, 3),
    )
    said = {
        "America/Chicago": [
            ("Sun, Nov 1, 2026", "Checked in 12:25 AM, checked out 3:00 AM", "3h 35m of service · ＋4"),
            ("Sun, Mar 8, 2026", "Checked in 1:30 AM, checked out 3:30 AM", "1h of service · ＋1"),
            ("Wed, Dec 31, 2025", "Checked in 9:55 PM, checked out Thu, Jan 1, 2026, 1:20 AM", "3h 25m of service · ＋3"),
        ],
        "Asia/Tokyo": [
            ("Sun, Nov 1, 2026", "Checked in 2:25 PM, checked out 6:00 PM", "3h 35m of service · ＋4"),
            ("Sun, Mar 8, 2026", "Checked in 4:30 PM, checked out 5:30 PM", "1h of service · ＋1"),
            ("Thu, Jan 1, 2026", "Checked in 12:55 PM, checked out 4:20 PM", "3h 25m of service · ＋3"),
        ],
    }
    for zone, cards in said.items():
        db.query("TRUNCATE participations, events, projects, sessions, users RESTART IDENTITY CASCADE")
        with _phone_in(live_server, zone) as phone:
            from playwright.sync_api import expect

            ken, k = _phone_guest(phone)
            for i, (starts, planned, came, left, minutes, tokens) in enumerate(served):
                ev = first_event(make_project(ken, title=f"Shift {i}", expected_minutes=planned))
                db.query("UPDATE events SET starts_at = %s WHERE id = %s", (starts, ev["id"]))
                db.query(
                    "INSERT INTO participations(event_id, user_id, waiver_id, checked_in_at, "
                    "checked_out_at, minutes, tokens_awarded) SELECT %s, %s, w.id, %s, %s, %s, %s "
                    "FROM waivers w JOIN events e ON e.project_id = w.project_id WHERE e.id = %s",
                    (ev["id"], k["id"], came, left, minutes, tokens, ev["id"]))
            phone.goto("/#/me")
            for i, (day, times, time_served) in enumerate(cards):
                card = phone.locator(".service .card", has_text=f"Shift {i}")
                expect(card).to_have_count(1)
                text = card.inner_text().replace(" ", " ")
                assert f"🗓 {day}" in text and times in text and time_served in text, (zone, text)
