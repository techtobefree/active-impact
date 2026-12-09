"""Offline (FRONTEND.md: shell opens, API calls fail, ONE "You're offline" message, never a
silent Loading…): a volunteer in a park with no signal opens the app from the home screen.

1. Started offline on any route, from the service worker's cache: the app's shell, and once,
   in plain words, that it is offline. Back online, the screen it was opening, by itself.
2. Gone offline with the app open, a tap says the same.
3. A half-typed form outlives all of it.
"""
from __future__ import annotations

import re

from tests.conftest import choose_name
from tests.test_event_side import PAVILION
from tests.test_known_name import _tomorrow
from tests.test_plain_words import CLEANUP
from tests.test_rsvp import first_event, make_project

OFFLINE = "You're offline. Check your connection."


def _cached(phone):
    """Online once, so the service worker holds the shell (as on a phone that opened it before)."""
    phone.wait_for_function("navigator.serviceWorker && navigator.serviceWorker.controller", timeout=15_000)


def test_started_offline_on_any_route_it_says_so_once_and_opens_the_screen_when_back(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(creek)
    choose_name(phone, "June Whitaker")
    _cached(phone)

    view = phone.locator("#view")
    for path, then in ((f"/#/projects/{creek['id']}", phone.get_by_role("heading", name=CLEANUP)),
                       (f"/#/events/{ev['id']}", phone.get_by_role("heading", name=CLEANUP)),
                       ("/#/", phone.locator("#view a.card", has_text=CLEANUP)),
                       ("/#/catalog", phone.get_by_role("button", name="Offers")),
                       ("/#/wallet", view.get_by_text("Nothing in your ledger yet.")),
                       ("/#/me", view.get_by_text("June Whitaker").first)):
        phone.goto(path)
        expect(then).to_be_visible()
        phone.context.set_offline(True)
        phone.reload()
        # The shell, and the words, once; never the page's own Loading… left standing.
        expect(view).to_contain_text(OFFLINE)
        expect(phone.get_by_text(OFFLINE).filter(visible=True), path).to_have_count(1)
        expect(phone.get_by_text("Loading…")).to_have_count(0)
        expect(phone.get_by_role("navigation")).to_be_visible()
        # Back online: what it was opening, with nothing tapped.
        phone.context.set_offline(False)
        expect(then).to_be_visible()
        expect(phone).to_have_url(re.compile(re.escape(path) + "$"))
        expect(phone.get_by_text(OFFLINE)).to_have_count(0)


def test_gone_offline_with_the_app_open_a_tap_says_so_and_the_screen_comes_back(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    choose_name(phone, "June Whitaker")
    phone.goto("/#/")
    card = phone.locator("#view a.card", has_text=CLEANUP)
    expect(card).to_be_visible()
    phone.context.set_offline(True)

    # A button: the words, and the screen as it was.
    card.get_by_role("button", name="RSVP").click()
    expect(phone.get_by_text(OFFLINE).filter(visible=True)).to_have_count(1)
    expect(card.get_by_role("button", name="RSVP")).to_be_enabled()
    # A screen it has to fetch: the words, once.
    phone.get_by_role("link", name="Catalog").click()
    expect(phone.locator("#view")).to_contain_text(OFFLINE)
    phone.get_by_role("link", name="Home").click()
    expect(phone.locator("#view")).to_contain_text(OFFLINE)
    expect(phone.locator("#view").get_by_text(OFFLINE).filter(visible=True)).to_have_count(1)
    # Back online: Home, by itself.
    phone.context.set_offline(False)
    expect(phone.locator("#view a.card", has_text=CLEANUP)).to_be_visible()
    assert creek


def test_a_half_typed_form_outlives_going_offline_and_back(register, phone):
    from playwright.sync_api import expect

    choose_name(phone, "June Whitaker")
    _cached(phone)
    # Typing a new project, the connection drops: Create says so, and keeps every word.
    phone.goto("/#/projects/new")
    phone.get_by_label("Title").fill("Pease Park trail day")
    phone.locator("[name=location_text]").fill("Pease Park, Kingsbury St")
    phone.locator("[name=starts_at]").fill(_tomorrow()[:11] + "09:00")
    phone.context.set_offline(True)
    phone.get_by_role("button", name="Create project").click()
    expect(phone.get_by_text(OFFLINE).filter(visible=True).first).to_be_visible()
    phone.context.set_offline(False)
    phone.wait_for_timeout(1500)
    expect(phone.get_by_label("Title")).to_have_value("Pease Park trail day")

    # Started offline on Me, an email typed into Sign in: back online, Me stays as it is.
    phone.goto("/#/me")
    expect(phone.locator("#view").get_by_text("June Whitaker").first).to_be_visible()
    phone.context.set_offline(True)
    phone.reload()
    expect(phone.locator("#view")).to_contain_text(OFFLINE)
    phone.get_by_role("button", name="Sign in", exact=True).click()
    phone.locator("form", has=phone.locator("[name=password]")).locator("[name=email]").fill("june@test.local")
    phone.context.set_offline(False)
    phone.wait_for_timeout(1500)
    expect(phone.locator("form", has=phone.locator("[name=password]")).locator("[name=email]")).to_have_value(
        "june@test.local")
