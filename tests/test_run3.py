"""What the third simulation's people hit (sim run 20261209-162955), each said where it bites.

1. Checked out, the event still on, the check-in screen (a code's, the event's own, a peer's
   scan) says first how the check-out went, as the event's page does; its button is Check in
   again; and Open event goes on to the event's page, where Post a photo here is.
2. Once check-in opens, Check in is offered to someone who did not RSVP too, over RSVP; the
   card for a browser with no scanner says which code to point the camera at.
3. A guest is one browser: where a guest finds nothing of theirs (the wallet's empty ledger, Me
   with no service) and under a failed sign-in, one line says what a guest did on another phone
   or browser is kept there, and how to bring it here; the same line whatever was typed. Doing
   what it says brings the hours and tokens to the second device.
4. Before check-in opens an event says how many are going, and to its leader that is a link to
   Who's coming on the lead screen. The count rides in the list's own queries.
5. A page path that is no file and not the API lands in the app at the same route.
6. The catalog: a choice is said, not only coloured (aria-pressed), as are the feed's tabs; a
   claim's confirm says the name the giver will see; the giver's own listing has Edit closed.
"""
from __future__ import annotations

import re

from app import db
from tests.conftest import choose_name
from tests.test_event_side import PAVILION, TIME, _lines
from tests.test_known_name import _tomorrow
from tests.test_my_service import _session
from tests.test_own_side import _check_in_by_code
from tests.test_plain_words import CLEANUP, _phone_guest
from tests.test_rsvp import first_event, make_project

THERE = ("What you did as a guest on another phone or browser is kept there. "
         "Create the account there, on Me, then sign in here and it comes with you.")


def _there(scope):
    return scope.locator(".kept-there")


# ---- 1. the check-in screen after a check-out ---------------------------------------

def test_the_check_in_screen_after_a_check_out_says_how_it_went_and_goes_on_to_the_event(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, _k, _ = register("ken", display_name="Ken Okafor")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    assert ken.post(f"/api/events/{ev['id']}/rsvp").status_code == 200
    ken_qr = ken.get("/api/me").json()["qr_token"]
    _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    _check_in_by_code(phone, ev, 100, leader=_r)
    phone.get_by_role("button", name="Check out").click()
    phone.get_by_text("Checked out. Thanks for showing up!").wait_for()

    went = re.compile(rf"^You checked out at {TIME}: 1h 40m, ＋2 tokens\.$")
    for path in (f"/#/c/{ev['checkin_code']}", f"/#/events/{ev['id']}/checkin", f"/#/s/{ken_qr}/{ev['id']}"):
        phone.goto(path)
        phone.reload()   # opened afresh, as June opened the code again (the first is where she is)
        card = phone.locator("#view .card", has=phone.get_by_role("button", name="Check in again"))
        expect(card).to_have_count(1)
        assert went.match(_lines(card)[0]), (path, _lines(card))
        expect(phone.get_by_role("button", name=re.compile("I agree|Confirm"))).to_have_count(0)
        card.get_by_role("link", name="Open event").click()
        expect(phone).to_have_url(re.compile(rf"#/events/{ev['id']}$"))
        expect(phone.get_by_role("link", name="＋ Post a photo here")).to_be_visible()

    # Check in again checks her in again.
    phone.goto(f"/#/c/{ev['checkin_code']}")
    phone.get_by_role("button", name="Check in again").click()
    expect(phone.get_by_text("You're checked in")).to_be_visible()


# ---- 2. check in for who did not RSVP --------------------------------------------------

def test_once_check_in_opens_someone_who_did_not_rsvp_is_offered_check_in_over_rsvp(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(creek)
    make_project(rosa, title="Food bank sort", starts_at=_tomorrow())
    _phone_guest(phone)
    choose_name(phone, "June Whitaker")

    for path, card in ((f"/#/events/{ev['id']}", "#view section.card"),
                       (f"/#/projects/{creek['id']}", "#view section.card"),
                       ("/#/", f"#view a.card:has-text('{CLEANUP}')")):
        phone.goto(path)
        cell = phone.locator(card, has=phone.locator(".action-cell")).first.locator(".action-cell")
        expect(cell.get_by_role("button")).to_have_text(["Check in", "RSVP"])
    # Not open yet: RSVP alone.
    tomorrow = phone.locator("#view a.card", has_text="Food bank sort").locator(".action-cell")
    expect(tomorrow.get_by_role("button")).to_have_text(["RSVP"])

    # No scanner here: Check in goes to the event's own check-in.
    phone.goto(f"/#/events/{ev['id']}")
    phone.get_by_role("button", name="Check in", exact=True).click()
    expect(phone).to_have_url(re.compile(rf"#/events/{ev['id']}/checkin$"))
    phone.get_by_role("button", name="I agree, check me in").click()
    expect(phone.get_by_text("You're checked in")).to_be_visible()

    # The card for a browser with no scanner says which code.
    phone.goto("/#/scan")
    expect(phone.locator("#view")).to_contain_text(
        "Point it at the event's code, on its sign or the organizer's phone,")
    expect(phone.locator("#view")).to_contain_text("On the event page you can also tap Check in directly.")


# ---- 3. a guest on a second device ------------------------------------------------------

def _sign_in(page, email, password):
    form = page.locator("form", has=page.locator("[name=password]"))
    form.locator("[name=email]").fill(email)
    form.locator("[name=password]").fill(password)
    form.get_by_role("button", name="Sign in").click()
    return form


def test_a_guest_on_a_second_device_is_told_where_its_service_is_and_doing_so_brings_it(register, phone, live_server):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    # Ken's phone, a guest: checked in, checked out, 2h 44m and 3 tokens.
    _phone_guest(phone)
    choose_name(phone, "Ken Okafor")
    _check_in_by_code(phone, ev, 164, leader=_r)
    phone.get_by_role("button", name="Check out").click()
    phone.get_by_text("Checked out. Thanks for showing up!").wait_for()

    # His laptop: a new guest. Nothing of his, and the line where he finds nothing.
    laptop = phone.context.browser.new_context(base_url=live_server, viewport={"width": 1280, "height": 720})
    lap = laptop.new_page()
    lap.set_default_timeout(10_000)
    lap.goto("/#/wallet")
    lap.wait_for_function("localStorage.getItem('ai_token')")
    expect(lap.locator("#view")).to_contain_text("Nothing in your ledger yet.")
    expect(_there(lap.locator("#view"))).to_have_text(THERE)
    lap.goto("/#/me")
    expect(lap.locator("#view .section-label", has_text="My service")).to_have_count(0)
    expect(_there(lap.locator("#view"))).to_have_text(THERE)

    # A sign-in that fails, his email no account yet: on Me the line already shows, so the
    # failure adds none (once a screen); on the sign-in screen, where none shows, it adds it.
    lap.get_by_role("button", name="Sign in", exact=True).click()
    form = _sign_in(lap, "ken@test.local", "nursing2026")
    expect(form).to_contain_text("Wrong email or password.")
    expect(_there(lap.locator("#view"))).to_have_count(1)
    lap.goto("/#/login")
    lap.get_by_role("button", name="Sign in", exact=True).click()
    form = _sign_in(lap, "ken@test.local", "nursing2026")
    expect(form).to_contain_text("Wrong email or password.")
    expect(_there(form)).to_have_text(THERE)
    expect(_there(lap.locator("#view"))).to_have_count(1)

    # He does what it says: the account on the phone, on Me.
    phone.goto("/#/me")
    acct = phone.locator("form", has=phone.locator("[name=password]"))
    acct.locator("[name=email]").fill("ken@test.local")
    acct.locator("[name=password]").fill("nursing2026")
    acct.get_by_role("button", name="Create account").click()
    expect(phone.get_by_text("ken@test.local")).to_be_visible()

    # A wrong password now his email has an account: the same words, nothing more, once.
    lap.goto("/#/me")
    lap.get_by_role("button", name="Sign in", exact=True).click()
    form = _sign_in(lap, "ken@test.local", "wrong-pass")
    expect(form).to_contain_text("Wrong email or password.")
    expect(_there(lap.locator("#view"))).to_have_text(THERE)

    # Then signs in here, and it comes with him: his hours on Me, his tokens in the wallet.
    form.locator("[name=password]").fill("nursing2026")
    form.get_by_role("button", name="Sign in").click()
    expect(lap.get_by_text("ken@test.local")).to_be_visible()
    service = lap.locator("#view .service .card").first
    expect(service).to_contain_text(CLEANUP)
    expect(service).to_contain_text("2h 44m of service · ＋3 🪙")
    lap.goto("/#/wallet")
    expect(lap.locator("#view")).to_contain_text("🪙 3")
    expect(lap.locator("#view .card", has_text=f"at {CLEANUP}")).to_contain_text("2h 44m of service")
    expect(_there(lap.locator("#view"))).to_have_count(0)
    laptop.close()


# ---- 4. who is going, before the day -----------------------------------------------------

def test_the_lists_carry_how_many_are_going_in_their_own_queries(register, monkeypatch):
    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    people = [register(f"v{i}")[0] for i in range(3)]
    projects = [make_project(rosa, title=f"Cleanup {n}", starts_at=_tomorrow()) for n in range(4)]
    for n, p in enumerate(projects):
        for v in people[:n]:
            assert v.post(f"/api/events/{first_event(p)['id']}/rsvp").status_code == 200

    feed = {c["title"]: c["event"]["going_count"] for c in people[0].get("/api/projects?scope=upcoming").json()}
    assert feed == {f"Cleanup {n}": n for n in range(4)}, feed
    assert rosa.get(f"/api/projects/{projects[2]['id']}").json()["events"][0]["going_count"] == 2
    assert rosa.get(f"/api/events/{first_event(projects[3])['id']}").json()["going_count"] == 3

    # The leader is known on each card, for the link; the count is asked once for the list.
    leads = {c["title"]: c["event"]["am_leader"] for c in rosa.get("/api/projects?scope=upcoming").json()}
    assert set(leads.values()) == {True}, leads
    assert not any(c["event"]["am_leader"] for c in people[0].get("/api/projects?scope=upcoming").json())
    calls = []
    for f in ("query", "query_one"):
        real = getattr(db, f)
        monkeypatch.setattr(db, f, lambda *a, _real=real, **k: calls.append(a[0]) or _real(*a, **k))

    def rsvp_queries(limit):
        calls.clear()
        assert len(rosa.get(f"/api/projects?scope=upcoming&limit={limit}").json()) == limit
        return len([q for q in calls if "rsvps" in q])

    assert rsvp_queries(1) == rsvp_queries(4)


def test_before_check_in_opens_an_event_says_how_many_are_going_and_its_leader_finds_them(register, phone):
    from playwright.sync_api import expect

    rosa, rosa_me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION, starts_at=_tomorrow())
    ev = first_event(creek)
    quiet = make_project(rosa, title="Food bank sort", starts_at=_tomorrow())
    june, june_me, june_token = register("june", display_name="June Whitaker")
    ken, _k, _ = register("ken", display_name="Ken Okafor")
    for v in (june, ken):
        assert v.post(f"/api/events/{ev['id']}/rsvp").status_code == 200

    # Her project, her event's page and Home: 2 going, a link to Who's coming.
    for path, card in ((f"/#/projects/{creek['id']}", "#view section.card"),
                       (f"/#/events/{ev['id']}", "#view section.card"),
                       ("/#/", f"#view a.card:has-text('{CLEANUP}')")):
        phone.goto(path)
        going = phone.locator(card).locator(".meta .tag", has_text="👥")
        expect(going.first).to_have_text("👥 2 going")
        expect(going.first.get_by_role("link", name="2 going")).to_have_attribute(
            "href", f"#/events/{ev['id']}/lead/coming")
    phone.goto("/#/")
    expect(phone.locator("#view a.card", has_text="Food bank sort").locator(".meta")).to_contain_text(
        "👥 No one going yet")

    phone.goto(f"/#/projects/{creek['id']}")
    phone.get_by_role("link", name="2 going").click()
    expect(phone).to_have_url(re.compile(rf"#/events/{ev['id']}/lead/coming$"))
    who = phone.locator("#view .section-label", has_text="Who's coming (2)")
    expect(who).to_be_in_viewport()
    expect(phone.locator("#view section.card", has_text="June Whitaker")).to_contain_text("Ken Okafor")

    # To June, going and not leading: the count, no link.
    _session(phone, june_token, june_me)
    phone.goto(f"/#/events/{ev['id']}")
    going = phone.locator("#view .meta .tag", has_text="👥").first
    expect(going).to_have_text("👥 2 going")
    expect(going.get_by_role("link")).to_have_count(0)
    assert quiet  # its card, read above


# ---- 5. a link without its # -----------------------------------------------------------

def test_a_page_path_without_its_hash_lands_in_the_app_at_that_route(api):
    for path in ("/projects/1", "/events/3/lead", "/c/zYr89CpS"):
        r = api.get(path, follow_redirects=False)
        assert r.status_code in (302, 307), (path, r.status_code, r.text)
        assert r.headers["location"] == "/#" + path, (path, r.headers["location"])
    # The API's own stay as they are, as does a file that is not there.
    r = api.get("/api/projects/x/nope")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
    assert api.get("/nope.js", follow_redirects=False).status_code == 404
    assert api.get("/").status_code == 200


def test_a_link_without_its_hash_opens_the_project(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    phone.goto(f"/projects/{creek['id']}")
    expect(phone).to_have_url(re.compile(rf"/#/projects/{creek['id']}$"))
    expect(phone.get_by_role("heading", name=CLEANUP)).to_be_visible()
    # A route the app does not know: its own screen for one, Home.
    phone.goto("/nowhere/at/all")
    expect(phone).to_have_url(re.compile(r"/#/$"))


# ---- 6. the catalog ----------------------------------------------------------------------

def test_a_choice_is_said_and_not_only_coloured(register, phone):
    from playwright.sync_api import expect

    make_project(register("tab_owner")[0])     # the feed's tabs show once something is posted
    _phone_guest(phone)
    phone.goto("/#/catalog/new")
    expect(phone.get_by_role("button", pressed=True)).to_have_text(["🎁 Offer"])
    expect(phone.get_by_role("button", name="🙏 Need")).to_have_attribute("aria-pressed", "false")
    phone.get_by_role("button", name="🙏 Need").click()
    expect(phone.get_by_role("button", pressed=True)).to_have_text(["🙏 Need"])

    phone.goto("/#/catalog")
    expect(phone.get_by_role("button", pressed=True)).to_have_text(["Offers"])
    phone.get_by_role("button", name="Needs").click()
    expect(phone.get_by_role("button", pressed=True)).to_have_text(["Needs"])

    phone.goto("/#/")
    expect(phone.get_by_role("button", pressed=True)).to_have_text(["Upcoming"])
    for tab in ("Following", "Past", "Mine"):
        expect(phone.get_by_role("button", name=tab, exact=True)).to_have_attribute("aria-pressed", "false")
    phone.get_by_role("button", name="Past", exact=True).click()
    expect(phone.get_by_role("button", pressed=True)).to_have_text(["Past"])


def test_a_claims_confirm_says_the_name_the_giver_will_see(register, phone):
    from playwright.sync_api import expect

    hector, _h, _ = register("hector", display_name="Hector Ruiz")
    item = hector.post("/api/catalog", json={"kind": "offer", "title": "Day-old bread", "price_tokens": 0})
    assert item.status_code == 201, item.text
    _client, me = _phone_guest(phone)
    made_up = me["display_name"]
    phone.goto(f"/#/catalog/{item.json()['id']}")
    phone.get_by_role("button", name="Claim (free)").click()
    with phone.expect_event("dialog") as asked:
        phone.get_by_role("button", name=f"Keep {made_up}").click()
    assert asked.value.message == (f"Claim this for free?\n\nHector Ruiz will be told it's yours to "
                                   f"collect, and will see you as {made_up}."), asked.value.message
    asked.value.dismiss()
    expect(phone.get_by_role("button", name="Claim (free)")).to_be_enabled()


def test_the_givers_own_listing_has_its_edit_form_closed_behind_edit(phone):
    from playwright.sync_api import expect

    hector, _me = _phone_guest(phone)
    choose_name(phone, "Hector Ruiz")
    item = hector.post("/api/catalog", json={"kind": "offer", "title": "Day-old bread", "price_tokens": 0,
                                            "quantity": 2})
    assert item.status_code == 201, item.text
    phone.goto(f"/#/catalog/{item.json()['id']}")
    expect(phone.get_by_text("Nobody has claimed this yet.")).to_be_visible()
    expect(phone.locator("#view form")).to_have_count(0)
    expect(phone.get_by_role("button", name="Close listing")).to_be_visible()

    phone.get_by_role("button", name="Edit listing").click()
    form = phone.locator("#view form")
    expect(form.get_by_label("Title")).to_have_value("Day-old bread")
    phone.get_by_role("button", name="Cancel").click()
    expect(phone.locator("#view form")).to_have_count(0)

    phone.get_by_role("button", name="Edit listing").click()
    form.get_by_label("Title").fill("Day-old bread and conchas")
    form.get_by_role("button", name="Save changes").click()
    expect(phone.get_by_role("heading", name="Day-old bread and conchas")).to_be_visible()
    expect(phone.locator("#view form")).to_have_count(0)
