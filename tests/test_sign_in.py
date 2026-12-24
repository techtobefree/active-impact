"""Signing in reads as signing in, and is easy to find from Me (F7's neighbour, F8).

The app is always signed in as someone (a guest until they save an account), so
signing in is POST /auth/convert from the guest you are: it brings what the guest
did into the account. Asked as a sign-in (``sign_in: true``) it only ever signs
in: an email with no account is refused, never made into a new account. Me shows
a Sign in of its own beside Create account, under its own heading, and the
sign-out screen (#/login) opens on it. No password reset: the app sends no mail.
"""
from __future__ import annotations

from app import db


def _bearer(token):
    return {"Authorization": "Bearer " + token}


def _guest(api):
    g = api.post("/api/auth/guest").json()
    return g["token"], g["user"]


# ---- the API ------------------------------------------------------------------

def test_signing_in_brings_the_guest_into_the_account(api, register):
    _c, ken, _t = register("ken_in", password="right-pass")
    token, guest = _guest(api)
    r = api.post("/api/auth/convert", headers=_bearer(token), json={
        "email": "ken_in@test.local", "password": "right-pass", "sign_in": True})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["id"] == ken["id"]
    assert db.query_one("SELECT 1 AS x FROM users WHERE id=%s", (guest["id"],)) is None


def test_signing_in_with_an_email_that_has_no_account_makes_none(api):
    token, guest = _guest(api)
    r = api.post("/api/auth/convert", headers=_bearer(token), json={
        "email": "nobody@test.local", "password": "whatever", "sign_in": True})
    assert r.status_code == 401 and r.json()["detail"] == "invalid_credentials"
    assert db.query_one("SELECT COUNT(*) AS c FROM users WHERE email IS NOT NULL")["c"] == 0
    assert api.get("/api/me", headers=_bearer(token)).json()["is_guest"] is True


def test_signing_in_with_a_wrong_password_is_refused(api, register):
    register("ken_wrong", password="right-pass")
    token, _g = _guest(api)
    r = api.post("/api/auth/convert", headers=_bearer(token), json={
        "email": "ken_wrong@test.local", "password": "wrong-pass", "sign_in": True})
    assert r.status_code == 401 and r.json()["detail"] == "invalid_credentials"


def test_a_password_reset_by_hand_lets_its_owner_back_in(api, register):
    from app.reset_password import reset

    ken, _k, _t = register("ken_forgot", password="forgotten-one")
    new = reset(" Ken_Forgot@test.local ")
    assert new and ken.get("/api/me").status_code == 401      # signed out everywhere

    token, _g = _guest(api)
    sign_in = lambda pw: api.post("/api/auth/convert", headers=_bearer(token), json={  # noqa: E731
        "email": "ken_forgot@test.local", "password": pw, "sign_in": True})
    assert sign_in("forgotten-one").status_code == 401
    assert sign_in(new).status_code == 200
    assert reset("nobody@test.local") is None


# ---- on a screen ------------------------------------------------------------------

def _open_me(phone):
    phone.goto("/#/me")
    phone.wait_for_function("localStorage.getItem('ai_token')")


def test_me_has_a_sign_in_that_reads_as_signing_in(register, phone):
    from playwright.sync_api import expect

    register("ken_me", password="right-pass")
    _open_me(phone)
    phone.get_by_role("button", name="Sign in", exact=True).click()

    form = phone.locator("form", has=phone.locator("[name=password]"))
    expect(phone.get_by_role("heading", name="Sign in", exact=True)).to_be_visible()
    expect(phone.get_by_role("heading", name="Create account")).to_have_count(0)
    expect(form.locator("[name=display_name]")).to_have_count(0)

    form.locator("[name=email]").fill("ken_me@test.local")
    form.locator("[name=password]").fill("wrong-pass")
    form.get_by_role("button", name="Sign in").click()
    expect(form).to_contain_text("Wrong email or password.")
    expect(form).to_contain_text("Forgot your password? Write to hello@sidekick.center")
    expect(phone.get_by_role("heading", name="Sign in", exact=True)).to_be_visible()

    form.locator("[name=password]").fill("right-pass")
    form.get_by_role("button", name="Sign in").click()
    expect(phone.get_by_text("ken_me@test.local")).to_be_visible()


def test_sign_up_says_the_name_is_public_and_an_account_how_to_be_removed(phone):
    """Human's walk as Priya, a student who wants out (12-24): sign-up never said the page her
    name heads is one anyone can open, and nothing said how to have an account removed."""
    from playwright.sync_api import expect

    _open_me(phone)
    form = phone.locator("form", has=phone.locator("[name=password]"))
    expect(form).to_contain_text("Your name is on your public page, which anyone can open.")
    form.locator("[name=email]").fill("priya@test.local")
    form.locator("[name=password]").fill("right-pass")
    form.get_by_role("button", name="Create account").click()
    expect(phone.locator("#view")).to_contain_text(
        "To have your account removed, write to hello@sidekick.center from your account’s email.")


def test_create_account_with_an_email_that_has_one_says_to_sign_in(register, phone):
    from playwright.sync_api import expect

    register("ken_taken", password="right-pass")
    _open_me(phone)
    form = phone.locator("form", has=phone.locator("[name=password]"))
    form.locator("[name=email]").fill("ken_taken@test.local")
    form.locator("[name=password]").fill("wrong-pass")
    form.get_by_role("button", name="Create account").click()
    expect(form).to_contain_text("already has an account")
    expect(form).not_to_contain_text("Wrong email or password")


def test_the_sign_in_link_opens_on_sign_in(phone):
    from playwright.sync_api import expect

    phone.goto("/#/login")
    phone.wait_for_function("localStorage.getItem('ai_token')")
    expect(phone.get_by_role("heading", name="Sign in", exact=True)).to_be_visible()
