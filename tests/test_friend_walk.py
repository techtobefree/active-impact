"""Telling a friend or an adviser, and the friend's way in (a walk at 390 by 844, 12-23)."""
from __future__ import annotations

from app.projects import DEFAULT_WAIVER
from tests.conftest import choose_name, soon
from tests.test_my_service import _session
from tests.test_plain_words import CLEANUP, _event_code_check_in, _phone_guest
from tests.test_rsvp import first_event, make_project

PLACE = "Govalle Park pavilion"
STARTS = "2031-01-02T16:00:00+00:00"

# The share sheet, kept instead of shown.
SHEET = "() => { window.__shared = null; navigator.share = async (d) => { window.__shared = d; }; }"


def _share(page, button):
    page.evaluate(SHEET)
    button.click()
    page.wait_for_function("window.__shared")
    return page.evaluate("window.__shared")


def test_invite_with_no_one_to_invite_offers_the_link_to_send(register, phone, live_server):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PLACE, starts_at=STARTS)
    ev = first_event(creek)
    for path, button in ((f"/#/events/{ev['id']}", "Invite people"), (f"/#/projects/{creek['id']}", "Invite")):
        phone.goto(path)
        phone.reload()
        phone.get_by_role("button", name=button, exact=True).click()
        nobody = phone.locator(".nobody-to-invite")
        expect(nobody).to_contain_text("Send them the link")
        sent = _share(phone, nobody.get_by_role("button", name="Share", exact=True))
        assert sent["url"] == f"{live_server}/projects/{creek['id']}", sent
        assert PLACE in sent["text"], sent


def test_the_link_says_i_am_going_once_i_am(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PLACE, starts_at=STARTS)
    june, _ = _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    phone.goto(f"/#/projects/{creek['id']}")
    share = phone.get_by_role("button", name="Share", exact=True)
    expect(share).to_be_visible()
    text = _share(phone, share)["text"]
    assert PLACE in text and "going" not in text, text

    # Going, by her tap on this page: the same button says so, with no reload.
    phone.get_by_role("button", name="RSVP", exact=True).click()
    expect(phone.get_by_role("button", name="✓ Going", exact=True)).to_be_visible()
    text = _share(phone, share)["text"]
    assert text.startswith(f"I'm going to {CLEANUP}, ") and text.endswith(f" at {PLACE}. Come?"), text


def test_my_page_has_a_link_to_send(register, phone, live_server):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP))
    priya, user, token = register("priya", display_name="Priya Raman")
    _event_code_check_in(priya, ev)
    phone.goto("/#/")
    phone.wait_for_function("localStorage.getItem('ai_token')")   # its own guest first
    _session(phone, token, user)
    mine = f"{live_server}/#/u/{user['id']}"

    for path in ("/#/me", f"/#/u/{user['id']}"):
        phone.goto(path)
        phone.reload()
        button = phone.get_by_role("button", name="🔗 Share my page", exact=True)
        expect(button).to_be_visible()
        assert _share(phone, button)["url"] == mine

    # Not on another person's page.
    phone.goto(f"/#/u/{rosa.get('/api/me').json()['id']}")
    expect(phone.locator("h1", has_text="Rosa Delgado")).to_be_visible()
    expect(phone.get_by_role("button", name="🔗 Share my page", exact=True)).to_have_count(0)


def test_one_project_and_one_follower_are_said_as_one(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP))
    priya, user, _t = register("priya", display_name="Priya Raman")
    _event_code_check_in(priya, ev)
    # A project counts on her page once she has checked out of it.
    done = priya.get(f"/api/events/{ev['id']}").json()["my_open_participation"]["id"]
    assert priya.post(f"/api/participations/{done}/checkout").status_code == 200
    assert rosa.post(f"/api/users/{user['id']}/follow").status_code == 200
    phone.goto(f"/#/u/{user['id']}")
    view = phone.locator("#view")
    expect(view).to_contain_text("📋 1 project")
    expect(view).to_contain_text("1 follower")
    assert "1 projects" not in view.inner_text() and "1 followers" not in view.inner_text()


def test_the_checked_in_screen_holds_my_code(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP))
    _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    phone.goto(f"/#/c/{ev['checkin_code']}")
    phone.reload()
    phone.get_by_role("button", name="I agree, check me in", exact=True).click()
    expect(phone.locator("#view")).to_contain_text("Show your code to a leader")
    phone.get_by_text("Show my code").click()
    expect(phone.get_by_role("img", name="My personal check-in QR code")).to_be_visible()


def test_the_volunteer_agrees_to_no_note_meant_for_the_organizer(register, phone):
    from playwright.sync_api import expect

    for note in ("Placeholder", "legal advice", "before running real events"):
        assert note not in DEFAULT_WAIVER
    # The organizer is told, where the box is: making the project, and editing it.
    priya, user, token = register("priya", display_name="Priya Raman")
    creek = make_project(priya, title=CLEANUP)
    phone.goto("/#/")
    phone.wait_for_function("localStorage.getItem('ai_token')")   # its own guest first
    _session(phone, token, user)
    phone.goto("/#/projects/new")
    phone.reload()
    expect(phone.locator("#view")).to_contain_text("not legal advice")
    # A parent's waiver pasted in: the organizer learns here, before posting, who taps it, and
    # that the project shows to everyone at once (MLK Day run 12-24).
    expect(phone.locator("#view")).to_contain_text(
        "Each volunteer taps I agree for themselves: no parent's signature is collected.")
    expect(phone.locator("#view")).to_contain_text("Anyone can see it as soon as you create it.")
    phone.goto(f"/#/projects/{creek['id']}")
    phone.get_by_role("button", name="Edit project", exact=True).click()
    expect(phone.locator("#view")).to_contain_text("not legal advice")


def test_a_newcomers_first_screen_of_a_project_has_its_rsvp_uncovered(register, phone, iphone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PLACE, starts_at=STARTS,
                         description="Sort canned goods for the winter pantry. Gloves are provided.")
    for page in (phone, iphone):
        for path in (f"/projects/{creek['id']}", "/#/"):
            page.goto(path)
            expect(page.get_by_role("button", name="RSVP", exact=True).first).to_be_visible()
            # What is at each corner and the middle of RSVP is RSVP itself, where it is on
            # the first screen at all.
            covered = page.evaluate(
                """() => {
                  const b = [...document.querySelectorAll('#view button')].find((x) => x.textContent === 'RSVP');
                  const r = b.getBoundingClientRect();
                  return [[r.left + 4, r.top + 4], [r.right - 4, r.top + 4], [r.left + r.width / 2, r.top + r.height / 2],
                          [r.right - 4, r.bottom - 4], [r.left + 4, r.bottom - 4]]
                    .filter(([x, y]) => y < innerHeight)
                    .map(([x, y]) => document.elementFromPoint(x, y))
                    .filter((hit) => hit !== b && !b.contains(hit))
                    .map((hit) => (hit && (hit.id || hit.className || hit.tagName)) || 'nothing');
                }""")
            assert covered == [], (path, page.viewport_size, covered)
