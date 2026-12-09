"""An RSVP says it took, and can be taken back (F5).

RSVP is how people say they are coming, and the organizer's Who's coming is built
on it. After the tap the button itself says you are going; tapping it offers to
take the RSVP back (DELETE /events/{id}/rsvp), which takes you off Who's coming
and takes its "RSVP'd" news out of the feed and the bell. Someone who has checked
in came: there is nothing to cancel.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from tests.conftest import check_in, choose_name
from tests.test_rsvp import first_event, make_project


def _tomorrow():
    return (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()


def _coming(owner, eid):
    return {r["user"]["id"] for r in owner.get(f"/api/events/{eid}/rsvps").json()}


# ---- the API ------------------------------------------------------------------

def test_an_rsvp_can_be_taken_back(register):
    owner, _o, _ = register("rosa_cancel")
    june, ju, _ = register("june_cancel")
    eid = first_event(make_project(owner, starts_at=_tomorrow()))["id"]

    assert june.post(f"/api/events/{eid}/rsvp").json()["my_rsvp"] is not None
    assert ju["id"] in _coming(owner, eid)

    r = june.delete(f"/api/events/{eid}/rsvp")
    assert r.status_code == 200, r.text
    assert r.json()["my_rsvp"] is None
    assert ju["id"] not in _coming(owner, eid)
    # Taking back what is not there is a shrug, as the RSVP itself is.
    assert june.delete(f"/api/events/{eid}/rsvp").status_code == 200


def test_a_cancelled_rsvp_takes_its_news_with_it(register):
    owner, _o, _ = register("rosa_news")
    june, ju, _ = register("june_news")
    ken, _k, _ = register("ken_news")
    eid = first_event(make_project(owner, starts_at=_tomorrow()))["id"]
    assert ken.post(f"/api/users/{ju['id']}/follow").status_code in (200, 201)

    june.post(f"/api/events/{eid}/rsvp")
    kinds = lambda rows: [a["kind"] for a in rows]  # noqa: E731
    assert kinds(ken.get("/api/feed/following").json()) == ["rsvp"]
    assert ken.get("/api/notifications").json()["unread"] == 1

    june.delete(f"/api/events/{eid}/rsvp")
    assert "rsvp" not in kinds(ken.get("/api/feed/following").json())
    assert "rsvp" not in kinds(ken.get(f"/api/users/{ju['id']}/activity").json())
    assert ken.get("/api/notifications").json()["unread"] == 0


def test_someone_who_checked_in_has_nothing_to_cancel(register):
    owner, _o, _ = register("rosa_came")
    june, ju, _ = register("june_came")
    eid = first_event(make_project(owner))["id"]   # check-in open now
    assert check_in(june, f"/api/events/{eid}/checkin").status_code == 200

    r = june.delete(f"/api/events/{eid}/rsvp")
    assert r.status_code == 409 and r.json()["detail"] == "already_checked_in"
    assert ju["id"] in _coming(owner, eid)

    # Checked out again, she still came.
    part = june.get(f"/api/events/{eid}").json()["my_open_participation"]
    assert june.post(f"/api/participations/{part['id']}/checkout").status_code == 200
    assert june.delete(f"/api/events/{eid}/rsvp").status_code == 409
    assert ju["id"] in _coming(owner, eid)


# ---- the button, in a browser ---------------------------------------------------

GOING = re.compile("Going")


def test_the_button_says_you_are_going_and_takes_it_back(register, phone):
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_button")
    eid = first_event(make_project(owner, starts_at=_tomorrow()))["id"]
    choose_name(phone, "June")
    phone.goto(f"/#/events/{eid}")
    phone.get_by_role("button", name="RSVP", exact=True).click()

    going = phone.get_by_role("button", name=GOING)
    expect(going).to_be_visible()
    assert len(_coming(owner, eid)) == 1

    phone.once("dialog", lambda d: d.accept())
    going.click()
    expect(phone.get_by_role("button", name="RSVP", exact=True)).to_be_visible()
    assert _coming(owner, eid) == set()


def test_once_checkin_opens_you_are_still_going_and_can_check_in(register, phone):
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_open")
    eid = first_event(make_project(owner))["id"]   # check-in open now
    choose_name(phone, "June")
    phone.goto(f"/#/events/{eid}")
    phone.get_by_role("button", name="RSVP", exact=True).click()
    expect(phone.get_by_role("button", name="Check in", exact=True)).to_be_visible()
    expect(phone.get_by_role("button", name=GOING)).to_be_visible()
