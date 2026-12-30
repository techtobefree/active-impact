"""An iPhone with the app on its Home Screen: the camera opens a code in Safari,
never in that app, and Safari's sign-in is its own.

1. There the scanner card does not promise that Active Impact opens here: it says the camera opens
   Safari, and how to check in without leaving.
2. A check-in screen met by a guest offers Sign in first, before a name is asked, and comes back.
"""
from __future__ import annotations

import re

from tests.conftest import choose_name
from tests.test_event_side import PAVILION
from tests.test_plain_words import CLEANUP, _phone_guest
from tests.test_rsvp import first_event, make_project

HOME_SCREEN_APP = """
Object.defineProperty(navigator, 'standalone', { get: () => true });
Object.defineProperty(navigator, 'userAgent', { get: () =>
  'Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148' });
delete window.BarcodeDetector;
"""


def test_the_scanner_card_in_an_iphones_home_screen_app_says_the_camera_opens_safari(phone):
    from playwright.sync_api import expect

    phone.add_init_script(HOME_SCREEN_APP)
    phone.goto("/#/scan")
    view = phone.locator("#view")
    expect(view).to_contain_text("Your iPhone's camera opens our codes in Safari, not in this app.")
    expect(view).to_contain_text("open the event here and tap Check in, then show your code to the leader.")
    expect(view).not_to_contain_text("open right here")


def test_a_guest_at_a_check_in_screen_is_offered_sign_in_first_and_comes_back_to_it(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, _k, _ = register("ken", display_name="Ken Okafor")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    assert ken.post(f"/api/events/{ev['id']}/rsvp").status_code == 200   # a code is shown only by who is going
    ken_qr = ken.get("/api/me").json()["qr_token"]
    _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    offer = phone.locator("#view").get_by_role("link", name="Sign in first")

    for path in (f"/#/events/{ev['id']}/checkin", f"/#/s/{ken_qr}/{ev['id']}", f"/#/c/{ev['checkin_code']}"):
        phone.goto(path)
        expect(phone.locator("#view")).to_contain_text("Have an account?")
        expect(offer).to_have_count(1)

    offer.click()
    expect(phone.locator("#view")).to_contain_text("Your check-in code was scanned. Sign in or create your account")
    form = phone.locator("form", has=phone.locator("[name=password]"))
    form.locator("[name=email]").fill("ken@test.local")
    form.locator("[name=password]").fill("password123")
    form.get_by_role("button", name="Sign in").click()

    # Back on the code he scanned, signed in: the waiver, the button, no more offer.
    expect(phone).to_have_url(re.compile(rf"#/c/{ev['checkin_code']}$"))
    expect(phone.get_by_role("button", name="I agree, check me in")).to_be_visible()
    expect(offer).to_have_count(0)
