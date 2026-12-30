"""What an organizer with SignUpGenius open in the other tab looks for (found on a walk, 12-30).

Theirs says nobody needs an account to sign up, though its organizer must make one, and takes how
many are needed. Ours asks one of neither, and says so by "Create project" and in the home's pitch
(For parents says it of the volunteer); and an event may say how many volunteers it needs, so
"3 going" reads "3 of 12 going". No cap: nobody is turned away.
"""
from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.conftest import choose_name, soon
from tests.test_rsvp import make_project


def test_an_event_says_how_many_it_needs_and_takes_more(register):
    owner, _o, _ = register("kit_lead")
    detail = make_project(owner, volunteers_needed=2)
    ev = detail["events"][0]
    assert ev["volunteers_needed"] == 2
    card = next(c for c in owner.get("/api/projects").json() if c["id"] == detail["id"])
    assert card["event"]["volunteers_needed"] == 2

    for name in ("ana", "ben", "cal"):            # the third of two is not turned away
        person, _u, _t = register(name)
        assert person.post(f"/api/events/{ev['id']}/rsvp").status_code == 200
    assert owner.get(f"/api/events/{ev['id']}").json()["going_count"] == 3

    later = owner.post(f"/api/projects/{detail['id']}/events", json={
        "location_text": "Gym", "starts_at": soon(), "expected_minutes": 60}).json()
    assert later["volunteers_needed"] is None     # each event its own, unsaid unless said

    # An edit keeps what it does not send; null clears it.
    r = owner.patch(f"/api/events/{ev['id']}", json={"location_text": "Hall"})
    assert r.status_code == 200 and r.json()["volunteers_needed"] == 2
    r = owner.patch(f"/api/events/{ev['id']}", json={"volunteers_needed": None})
    assert r.status_code == 200 and r.json()["volunteers_needed"] is None
    # What an event must have is not cleared by a null, which crashed on it.
    r = owner.patch(f"/api/events/{ev['id']}",
                    json={"starts_at": None, "location_text": None, "expected_minutes": None})
    assert r.status_code == 200 and r.json()["location_text"] == "Hall"


def test_a_number_that_says_nothing_is_refused(register):
    owner, _o, _ = register("count_lead")
    eid = make_project(owner)["events"][0]["id"]
    for bad in (0, -1, 10000, 2.5):
        body = {"title": "T", "location_text": "Here", "starts_at": soon(),
                "expected_minutes": 120, "volunteers_needed": bad}
        for r in (owner.post("/api/projects", json=body),
                  owner.patch(f"/api/events/{eid}", json={"volunteers_needed": bad})):
            assert r.status_code == 422, (bad, r.text)
            assert r.json()["detail"][0]["loc"][-1] == "volunteers_needed", (bad, r.text)


def test_the_organizer_says_how_many_and_a_volunteer_reads_of_how_many(register, phone):
    choose_name(phone, "Dana Whitmore")
    phone.goto("/#/projects/new")
    by_create = phone.locator("#view form")
    expect(by_create).to_contain_text(
        "Neither you nor your volunteers need an account or app: they tap your link and give a name.")
    phone.get_by_label("Title").fill("Winter kits")
    phone.get_by_label("Location").fill("Ward building, gym")
    phone.get_by_label("Starts at").fill("2031-01-18T10:00")
    phone.get_by_label("How many volunteers do you need?").fill("12")
    phone.get_by_role("button", name="Create project").click()
    expect(phone).to_have_url(re.compile(r"/#/projects/\d+$"))
    expect(phone.locator("#view")).to_contain_text("0 of 12 going")
    phone.get_by_role("button", name="RSVP").click()
    expect(phone.locator("#view")).to_contain_text("1 of 12 going")

    phone.goto("/")
    expect(phone.locator("#view a.card", has_text="Winter kits")).to_contain_text("1 of 12 going")

    # Edit event: the number as it stands, changed, then cleared.
    phone.locator("#view a.card h3", has_text="Winter kits").click()
    phone.get_by_role("link", name="Open event").click()
    phone.get_by_role("link", name="Manage").click()
    need = phone.get_by_label("How many volunteers do you need?")
    phone.get_by_role("button", name="Edit event").click()
    expect(need).to_have_value("12")
    need.fill("1")
    phone.get_by_role("button", name="Save event").click()
    expect(phone.locator("#view")).to_contain_text("1 of 1 going")
    phone.get_by_role("button", name="Edit event").click()
    need.fill("")
    phone.get_by_role("button", name="Save event").click()
    expect(phone.locator("#view")).to_contain_text("1 going")
    expect(phone.locator("#view")).not_to_contain_text(" of 1 going")


def test_past_the_number_both_are_said(register, phone):
    owner, _o, _ = register("over_lead")
    detail = make_project(owner, volunteers_needed=1, starts_at="2031-01-18T16:00:00Z")
    for name in ("dee", "eli"):
        person, _u, _t = register(name)
        person.post(f"/api/events/{detail['events'][0]['id']}/rsvp")
    phone.goto(f"/#/projects/{detail['id']}")
    expect(phone.locator("#view")).to_contain_text("2 going · 1 needed")


def test_nobody_is_asked_for_an_account_where_she_decides(api, phone):
    said = "No account or app, for you or them."
    main = api.get("/").text.split('<main id="view">')[1].split("</main>")[0]
    assert said in " ".join(re.sub(r"<!--.*?-->|<[^>]+>", " ", main, flags=re.S).split())
    phone.goto("/")
    expect(phone.locator(".empty")).to_contain_text(said)
    parents = " ".join(api.get("/for-parents/").text.split())
    assert "as themselves, on their own phone, under their own name" in parents
    assert "on their own account" not in parents
