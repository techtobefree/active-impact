"""What the fourth simulation's people hit (sim run 20261212-061138), each said where it bites.

1. An event's date says its day of the week (Ken read "Dec 12" and planned his bus by it).
2. Who's coming names a project's organizer as one, with no Leader switch: Rosa saw "Leader",
   unchecked, on her own row and could not tell whether she counted as one.
"""
from __future__ import annotations

import re

from app import db
from tests.test_plain_words import CLEANUP, _phone_guest
from tests.test_rsvp import first_event, make_project


def test_an_events_date_says_its_day_of_the_week(phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    ev = first_event(make_project(rosa, title=CLEANUP))
    db.query("UPDATE events SET starts_at = '2027-01-09T15:00Z' WHERE id = %s", (ev["id"],))
    phone.goto(f"/#/events/{ev['id']}")
    expect(phone.locator("#view .tag", has_text="🗓")).to_have_text(
        re.compile(r"🗓 Sat, Jan 9, 2027, \d{1,2}:00\s[AP]M"))


def test_whos_coming_names_the_organizer_and_offers_leader_for_the_rest(register, phone):
    from playwright.sync_api import expect

    rosa, me = _phone_guest(phone)
    ev = first_event(make_project(rosa, title=CLEANUP))
    june, _j, _ = register("june", display_name="June Whitaker")
    for who in (rosa, june):
        assert who.post(f"/api/events/{ev['id']}/rsvp").status_code == 200
    rsvps = rosa.get(f"/api/events/{ev['id']}/rsvps").json()
    assert {r["user"]["display_name"]: r["is_organizer"] for r in rsvps} == {
        me["display_name"]: True, "June Whitaker": False}

    phone.goto(f"/#/events/{ev['id']}/lead")
    label = phone.locator("#view .section-label", has_text="Who's coming (2)")
    expect(label).to_be_visible()
    rows = label.locator("xpath=following-sibling::*[1]")

    def row(name):
        return rows.locator(":scope > .row", has=phone.get_by_role("link", name=name, exact=True))

    expect(row(me["display_name"])).to_contain_text("Organizer")
    expect(row(me["display_name"]).get_by_role("checkbox")).to_have_count(0)
    expect(row("June Whitaker").get_by_role("checkbox", name="Leader")).to_have_count(1)
    expect(row("June Whitaker")).not_to_contain_text("Organizer")
