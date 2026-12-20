"""Who can come, on a project (human's MLK Day walk as a student and a youth group's leader, 12-20).

Every listing a parent or a teen meets leads with ages: "ages 12 and up, under 16 with an adult",
"16 and up", "13 to 15 with a guardian". Two numbers say each: the youngest who can come
(min_age) and the age under which a volunteer comes with an adult (adult_under), both optional.
New service project and Edit project ask them; the project's page, its card on Home and its
shared link say them in one line (who_can_come), under its name.
"""
from __future__ import annotations

import re

from tests.conftest import choose_name
from tests.test_first_run import _Head
from tests.test_rsvp import make_project


def test_a_project_says_who_can_come_in_one_line(register, api):
    owner, _o, _ = register("youth_lead")
    p = make_project(owner, title="Winter kit assembly", location_text="Ward building, gym",
                     description="Hygiene kits for the shelter.", min_age=12, adult_under=16)
    assert (p["min_age"], p["adult_under"], p["who_can_come"]) == (
        12, 16, "Ages 12 and up, under 16 with an adult")

    card = next(c for c in owner.get("/api/projects").json() if c["id"] == p["id"])
    assert card["who_can_come"] == "Ages 12 and up, under 16 with an adult"

    head = _Head(api.get(f"/projects/{p['id']}").text)
    assert head.meta["og:description"] == (
        "Ward building, gym. Ages 12 and up, under 16 with an adult. Hygiene kits for the shelter.")

    for ages, line in [({"min_age": 16}, "Ages 16 and up"),
                       ({"adult_under": 18}, "All ages, under 18 with an adult"),
                       ({}, None)]:
        assert make_project(owner, **ages)["who_can_come"] == line


def test_ages_that_say_nothing_are_refused(register):
    owner, _o, _ = register("ages_lead")
    for ages, field in [({"min_age": 0}, "min_age"), ({"min_age": 100}, "min_age"),
                        ({"min_age": 16, "adult_under": 16}, "adult_under"),
                        ({"min_age": 16, "adult_under": 12}, "adult_under")]:
        r = owner.post("/api/projects", json={"title": "T", "location_text": "Here",
                                              "starts_at": "2031-01-18T16:00:00Z",
                                              "expected_minutes": 120, **ages})
        assert r.status_code == 422, (ages, r.text)
        assert r.json()["detail"][0]["loc"][-1] == field, (ages, r.text)

    # An edit is held to the ages the project keeps; null clears one.
    pid = make_project(owner, min_age=12, adult_under=16)["id"]
    r = owner.patch(f"/api/projects/{pid}", json={"adult_under": 10})
    assert r.status_code == 422 and r.json()["detail"] == "adult_under_not_above_min_age"
    r = owner.patch(f"/api/projects/{pid}", json={"min_age": None})
    assert r.status_code == 200 and r.json()["who_can_come"] == "All ages, under 16 with an adult"
    r = owner.patch(f"/api/projects/{pid}", json={"title": "Renamed"})
    assert r.json()["adult_under"] == 16   # a field not sent is kept


def test_the_line_as_it_will_read_from_the_numbers_typed_so_far(api):
    """Human's walk as a youth leader (12-20 11:21): the hint under the ages was a fixed example,
    "12 and 16", still there when she typed 12 and 18. The server says her own line from what she
    has typed, refusing what a create refuses, so the form shows what parents will read."""
    def line(**ages):
        return api.get("/api/projects/who-can-come", params=ages)
    assert line(min_age=12, adult_under=18).json() == {
        "who_can_come": "Ages 12 and up, under 18 with an adult"}
    assert line(adult_under=18).json() == {"who_can_come": "All ages, under 18 with an adult"}
    assert line().json() == {"who_can_come": None}
    for ages, field in [({"min_age": 0}, "min_age"), ({"min_age": 12, "adult_under": 12}, "adult_under")]:
        r = line(**ages)
        assert r.status_code == 422 and r.json()["detail"][0]["loc"][-1] == field, (ages, r.text)


def test_an_organizer_says_who_can_come_and_a_parent_reads_it_first(register, phone):
    from playwright.sync_api import expect

    choose_name(phone, "Dana Whitmore")
    phone.goto("/#/projects/new")
    phone.get_by_label("Title").fill("MLK Day winter kits")
    hint = phone.locator("#view form div:has(> [name=adult_under]) > .hint")
    expect(hint).to_have_text("Parents and teens look for this first: it shows under your project's name.")
    # As she types, her own line, as parents will read it.
    phone.get_by_label("Youngest age who can come").fill("12")
    expect(hint).to_have_text('Parents and teens read, under its name: "Ages 12 and up"')
    phone.get_by_label("With an adult if under").fill("18")
    expect(hint).to_have_text('Parents and teens read, under its name: "Ages 12 and up, under 18 with an adult"')
    phone.get_by_label("With an adult if under").fill("12")
    expect(hint).to_have_text("Must be above the youngest age (12), or left blank")
    phone.get_by_label("With an adult if under").fill("16")
    expect(hint).to_have_text('Parents and teens read, under its name: "Ages 12 and up, under 16 with an adult"')
    phone.get_by_label("Location").fill("Ward building, gym")
    phone.get_by_label("Starts at").fill("2031-01-18T10:00")
    phone.get_by_role("button", name="Create project").click()
    expect(phone).to_have_url(re.compile(r"/#/projects/\d+$"))
    line = phone.locator("#view .who-can-come").first
    expect(line).to_have_text("Ages 12 and up, under 16 with an adult")
    # Under the project's name, before what it is about.
    assert phone.evaluate("""() => { const h = document.querySelector('#view h1');
        return !!(h.compareDocumentPosition(document.querySelector('#view .who-can-come'))
                  & Node.DOCUMENT_POSITION_FOLLOWING); }""")

    phone.goto("/")
    card = phone.locator("#view a.card", has_text="MLK Day winter kits")
    expect(card.locator(".who-can-come")).to_have_text("Ages 12 and up, under 16 with an adult")

    # Edit: the youngest age cleared, all ages may come, the young with an adult.
    card.click()
    phone.get_by_role("button", name="Edit project").click()
    expect(phone.get_by_label("Youngest age who can come")).to_have_value("12")
    expect(hint).to_have_text('Parents and teens read, under its name: "Ages 12 and up, under 16 with an adult"')
    phone.get_by_label("Youngest age who can come").fill("")
    expect(hint).to_have_text('Parents and teens read, under its name: "All ages, under 16 with an adult"')
    phone.get_by_role("button", name="Save changes").click()
    expect(phone.locator("#view .who-can-come").first).to_have_text("All ages, under 16 with an adult")
