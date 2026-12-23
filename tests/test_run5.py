"""What the fifth simulation's people hit (sim run 20261217-021723), each said where it bites;
its findings on tokens are tests/test_leader_scan.py's.

1. A leader who checks herself in by her lead screen's Check in yourself has her way back to
   the event's code on the check-in screen: Rosa stayed on it, no code there, and texted the
   group to scan her phone.
"""
from __future__ import annotations

from tests.conftest import choose_name
from tests.test_plain_words import CLEANUP, _phone_guest
from tests.test_rsvp import first_event, make_project


def test_a_leader_checked_in_by_check_in_yourself_has_her_way_back_to_the_events_code(phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP))
    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.get_by_role("link", name="Check in yourself").click()
    phone.get_by_role("button", name="I agree, check me in").click()
    expect(phone.locator("#view")).to_contain_text("You're checked in")
    back = phone.get_by_role("link", name="Show the check-in code")
    expect(back).to_have_attribute("href", f"#/events/{ev['id']}/lead")
    back.click()
    expect(phone.get_by_role("img", name="Check-in QR code")).to_be_visible()
    expect(phone.get_by_role("link", name="Check out yourself")).to_be_visible()

    phone.context.clear_cookies()                   # a volunteer's check-in screen has none
    phone.evaluate("() => localStorage.clear()")
    _phone_guest(phone)
    phone.goto(f"/#/c/{ev['checkin_code']}")
    expect(phone.get_by_role("button", name="I agree, check me in")).to_be_visible()
    assert phone.get_by_role("link", name="Show the check-in code").count() == 0
