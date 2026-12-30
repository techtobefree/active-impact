"""What is typed stays on the phone until it is sent or cancelled.

A newcomer half fills a form, taps the coin to read what a token is (the form speaks of them),
comes back by the app's own taps, and every box was empty, with nothing to say so (found on a walk,
12-30). Every form keeps what is typed, never a password: across a tap away, Back, a reload and a
dropped tab. A box left as it came is not kept, so a default (today's date) stays the day's own.
"""
from __future__ import annotations

import re
from datetime import date

from playwright.sync_api import expect

from tests.conftest import choose_name

KEPT = "What you typed before is still here."


def _nav(page, tab):
    page.locator(f"#nav a[data-tab={tab}]").click()


def _to_new_project(page):
    _nav(page, "home")
    page.get_by_role("link", name="New service project").click()
    expect(page.get_by_role("heading", name="New service project")).to_be_visible()


def _box(page, label):
    return page.get_by_label(label, exact=False)


def test_a_half_filled_project_is_still_there_however_she_left(phone):
    phone.goto("/#/projects/new")
    _box(phone, "Title").fill("Sidewalk sweep")
    _box(phone, "Description").fill("Bring gloves.")
    _box(phone, "Location").fill("Elm and 3rd")
    expect(phone.get_by_text(KEPT)).to_have_count(0)

    def still_there(page):
        expect(_box(page, "Title")).to_have_value("Sidewalk sweep")
        expect(_box(page, "Description")).to_have_value("Bring gloves.")
        expect(_box(page, "Location")).to_have_value("Elm and 3rd")
        expect(page.get_by_text(KEPT)).to_be_visible()

    phone.get_by_role("link", name="Wallet").click()   # what is a token? The coin, below
    expect(phone.get_by_role("heading", name="Give tokens")).to_be_visible()
    _to_new_project(phone)
    still_there(phone)
    phone.reload()
    still_there(phone)
    _nav(phone, "wallet")
    expect(phone.get_by_role("heading", name="Give tokens")).to_be_visible()
    phone.go_back()
    still_there(phone)

    other = phone.context.new_page()             # the tab dropped, the app opened again
    other.goto("/#/projects/new")
    still_there(other)
    other.close()

    # The name asked at Create, and she backs out: nothing is sent, so all is still kept.
    _box(phone, "Starts at").fill("2031-01-18T10:00")
    phone.get_by_role("button", name="Create project").click()
    phone.get_by_role("button", name="Cancel").click()
    _nav(phone, "wallet")
    _to_new_project(phone)
    still_there(phone)
    expect(_box(phone, "Starts at")).to_have_value("2031-01-18T10:00")

    # Sent: the next project starts empty.
    choose_name(phone, "Dana Whitmore")
    phone.get_by_role("button", name="Create project").click()
    expect(phone).to_have_url(re.compile(r"/#/projects/\d+$"))
    _to_new_project(phone)
    expect(_box(phone, "Title")).to_have_value("")
    expect(_box(phone, "Location")).to_have_value("")
    expect(phone.get_by_text(KEPT)).to_have_count(0)


def test_logged_hours_are_kept_and_start_over_drops_them(phone):
    phone.goto("/#/hours/new")
    typed = {"Where you served": "City library", "What you did": "Shelved returns",
             "Reflection": "I learned the stacks.", "Your supervisor": "Linda Diaz",
             "Their email or phone": "801-555-0134"}
    for label, words in typed.items():
        _box(phone, label).fill(words)
    today = date.today().isoformat()
    _nav(phone, "home")
    phone.get_by_role("link", name="Log those hours").click()
    for label, words in typed.items():
        expect(_box(phone, label)).to_have_value(words)
    # The button says what Save leads to, by the contact kept; a date left alone is not kept.
    expect(phone.get_by_role("button", name="Save, then send the link")).to_be_visible()
    assert "served_on" not in phone.evaluate("localStorage.getItem('ai_typed')")

    # One tap wiped the whole form (found on a walk, 12-30): it asks first, and No keeps it all.
    phone.once("dialog", lambda d: d.dismiss())
    phone.get_by_role("button", name="Start over").click()
    for label, words in typed.items():
        expect(_box(phone, label)).to_have_value(words)
    said = []
    phone.once("dialog", lambda d: (said.append(d.message), d.accept()))
    phone.get_by_role("button", name="Start over").click()
    assert said == ["Clear what you typed?"]
    for label in typed:
        expect(_box(phone, label)).to_have_value("")
    expect(_box(phone, "Date")).to_have_value(today)
    expect(phone.get_by_role("button", name="Save, then show the code")).to_be_visible()
    expect(phone.get_by_text(KEPT)).to_have_count(0)
    phone.reload()
    expect(_box(phone, "Where you served")).to_have_value("")
    expect(phone.get_by_text(KEPT)).to_have_count(0)


def test_a_catalog_post_and_a_log_caption_are_kept(phone):
    choose_name(phone, "Ken Okafor")   # the floating ＋ is there once a guest has a name
    phone.goto("/#/catalog/new")
    _box(phone, "Title").fill("Sourdough loaf")
    _box(phone, "Description").fill("Back door, weekdays.")
    _box(phone, "Price").fill("2")
    phone.get_by_role("button", name="Need").click()          # Offer to Need and back keeps them
    expect(_box(phone, "Title")).to_have_value("Sourdough loaf")
    phone.get_by_role("button", name="Offer").click()
    expect(_box(phone, "Price")).to_have_value("2")
    _nav(phone, "wallet")
    _nav(phone, "catalog")
    phone.get_by_role("button", name="Post").click()
    expect(_box(phone, "Title")).to_have_value("Sourdough loaf")
    expect(_box(phone, "Description")).to_have_value("Back door, weekdays.")
    expect(_box(phone, "Price")).to_have_value("2")

    _nav(phone, "home")
    phone.locator("#fab-log").click()
    _box(phone, "Caption").fill("Raked the Lins' yard")
    _nav(phone, "home")
    phone.locator("#fab-log").click()
    expect(_box(phone, "Caption")).to_have_value("Raked the Lins' yard")
    expect(phone.get_by_text("260 left")).to_be_visible()
    expect(phone.get_by_text("Add a photo to post.")).to_be_visible()
    phone.get_by_role("link", name="Cancel").click()
    phone.locator("#fab-log").click()
    expect(_box(phone, "Caption")).to_have_value("")


def test_create_account_keeps_the_email_and_name_never_the_password(phone):
    phone.goto("/#/me")
    _box(phone, "Email").fill("rosa@kept.test")
    _box(phone, "Your name (optional)").fill("Rosa Kim")
    _box(phone, "Password").fill("sourdough-secret-9")
    _nav(phone, "home")
    _nav(phone, "me")
    expect(_box(phone, "Email")).to_have_value("rosa@kept.test")
    expect(_box(phone, "Your name (optional)")).to_have_value("Rosa Kim")
    expect(_box(phone, "Password")).to_have_value("")
    assert "sourdough-secret-9" not in phone.evaluate("JSON.stringify({ ...localStorage })")

    _box(phone, "Password").fill("sourdough-secret-9")
    phone.get_by_role("button", name="Create account").click()
    expect(phone.get_by_role("button", name="Sign out")).to_be_visible()
    assert "rosa@kept.test" not in (phone.evaluate("localStorage.getItem('ai_typed')") or "")

    # Signing out forgets what she typed: the next person at this phone reads none of it.
    phone.goto("/#/projects/new")
    _box(phone, "Title").fill("Rosa's secret project")
    _nav(phone, "me")
    phone.get_by_role("button", name="Sign out").click()
    expect(phone).to_have_url(re.compile(r"/#/login$"))
    _to_new_project(phone)
    expect(_box(phone, "Title")).to_have_value("")


def test_cancel_on_an_edit_forgets_and_a_tap_away_does_not(phone):
    choose_name(phone, "Dana Whitmore")
    phone.goto("/#/projects/new")
    _box(phone, "Title").fill("Park day")
    _box(phone, "Location").fill("Liberty Park")
    _box(phone, "Starts at").fill("2031-01-18T10:00")
    phone.get_by_role("button", name="Create project").click()
    expect(phone).to_have_url(re.compile(r"/#/projects/\d+$"))
    project = phone.url

    def edit():
        phone.get_by_role("button", name="Edit project").click()
        expect(phone.get_by_role("heading", name="Edit project")).to_be_visible()

    edit()
    _box(phone, "Title").fill("Park day, rain or shine")
    _nav(phone, "wallet")
    phone.goto(project)
    edit()
    expect(_box(phone, "Title")).to_have_value("Park day, rain or shine")
    phone.get_by_role("button", name="Cancel").click()
    edit()
    expect(_box(phone, "Title")).to_have_value("Park day")
    expect(phone.get_by_text(KEPT)).to_have_count(0)
