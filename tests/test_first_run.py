"""Opening the app lands on Home (F6).

A first visit to the bare address opens Home, the one feed (intent.md, "One
feed"), and Home asks for nobody's location as it opens: only something the
person does that needs it asks (logging a service, pinning an event). A link to
a project, an event or a check-in still opens what it names. Before any project is
posted, Home says what the app does, for an organizer and for a volunteer: a note
or a post sends a visitor there first.
"""
from __future__ import annotations

import re

from tests.test_rsvp import first_event, make_project


def test_a_first_visit_opens_home_without_asking_where_you_are(register, phone):
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_home")
    title = make_project(owner)["title"]

    phone.goto("/")
    expect(phone).to_have_url(re.compile(r"/#/$"))
    expect(phone.get_by_text(title).first).to_be_visible()
    phone.wait_for_timeout(1000)   # anything Home would ask, it has asked by now
    assert phone.evaluate("window.__located") == 0


def test_a_first_visit_to_a_link_opens_what_it_names(register, phone):
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_links")
    detail = make_project(owner, waiver_text="Wear gloves at the creek.")
    pid, ev = detail["id"], first_event(detail)
    code = owner.get(f"/api/events/{ev['id']}").json()["checkin_code"]

    for link, shows in [
        (f"/#/projects/{pid}", "Open event"),
        (f"/#/events/{ev['id']}", "Post a photo here"),
        (f"/#/c/{code}", "Wear gloves at the creek."),
    ]:
        phone.goto("/#/")
        phone.evaluate("localStorage.clear()")   # a newcomer again, on a fresh load
        phone.goto("about:blank")
        phone.goto(link)
        expect(phone.get_by_text(shows).first).to_be_visible()
        assert phone.evaluate("location.hash") == link[1:]


def test_a_first_visit_before_any_project_says_what_the_app_does(phone):
    from playwright.sync_api import expect

    phone.goto("/")
    empty = phone.locator(".empty")
    for says in ["Organizers post a service project with a time and place.",
                 "Volunteers RSVP, check in at the site by QR code",
                 "hours on a record they can print, with hours they serve elsewhere, confirmed by a supervisor's tap.",
                 "No projects yet. Post the first one."]:
        expect(empty).to_contain_text(says)

    phone.get_by_placeholder("Search projects").fill("zzz")   # a search that finds nothing is not a first visit
    expect(empty).to_have_text("No projects yet. Post the first one.")
