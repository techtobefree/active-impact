"""What the second simulation's people hit on their own side (sim run 20261209-104241,
findings 1, 2, 3, 5, 6, 7 and 8), each said where it bites.

1. A guest is this one browser (SERVICE_LOG D2): its ✓ Going and its check-out say that
   what it did is kept on this phone or browser only, a tap from the account card, which on
   a guest's Me sits right under the name; once a screen, under the first of several ✓ Going.
   Nothing of it for someone signed in.
2. The name ask's example is no person's name.
3. Logging a service says it is a photo and a few words, and My log's empty line is true
   beside My service.
4. My service prints as the person's record: the name, each event, nothing else of the app.
5. The wallet says how tokens are given: to a need in the Catalog, to a person from their
   page, each a tap away.
6. The catalog's post form says who sees a need and under what name, asks an offer for the
   pickup day, and says what Quantity counts.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app import db
from tests.conftest import choose_name, leader_saw
from tests.test_known_name import _tomorrow
from tests.test_my_service import PAVILION, _served, _service_card, _session
from tests.test_plain_words import CLEANUP, _phone_guest
from tests.test_rsvp import first_event, make_project
from tests.test_sign import INCH, _fills, _pages

KEPT = "Kept on this phone or browser only."
LOG_IS = "a photo and a few words"
FULL_NAME = re.compile(r"\b[A-Z][a-z]+ [A-Z][a-z]+\b")   # "June Whitaker", "Jordan Kay"


def _kept(scope):
    return scope.locator(".kept-here")


def _project_of(ev):
    return db.query_one("SELECT project_id FROM events WHERE id = %s", (ev["id"],))["project_id"]


def _signed_in(phone, register, name="june"):
    """The phone, signed in to an account of its own. The app's own guest is made first
    (_phone_guest waits for it): its boot mints the guest after the page has loaded, and an
    account put in before that lands would be overwritten by it, the phone left a guest."""
    _client, me, token = register(name, display_name="June Whitaker")
    _phone_guest(phone)
    _session(phone, token, me)
    return me


# ---- 1. a guest is this browser -----------------------------------------------------

def test_a_guests_going_says_it_is_kept_on_this_browser_a_tap_from_the_account_card(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION, starts_at=_tomorrow()))
    _phone_guest(phone)
    choose_name(phone, "June Whitaker")

    # Before an RSVP, nothing of it.
    phone.goto(f"/#/events/{ev['id']}")
    expect(phone.get_by_role("button", name="RSVP", exact=True)).to_be_visible()
    expect(phone.get_by_text(KEPT)).to_have_count(0)

    # Her RSVP: under ✓ Going, the line, on the event page, on the project page and on Home.
    phone.get_by_role("button", name="RSVP", exact=True).click()
    head = phone.locator("#view section.card").first
    expect(head.get_by_role("button", name="✓ Going")).to_be_visible()
    expect(_kept(head)).to_have_text(re.compile(
        r"^Kept on this phone or browser only\. Create an account to have it on your other phones and computers\.$"))
    phone.goto(f"/#/projects/{_project_of(ev)}")
    row = phone.locator("#view section.card", has=phone.get_by_role("button", name="✓ Going"))
    expect(_kept(row)).to_contain_text(KEPT)
    phone.goto("/#/")
    card = phone.locator("#view a.card", has_text=CLEANUP)
    expect(_kept(card)).to_contain_text(KEPT)

    # A tap from the account card: the line's link opens Me, the card right under her name.
    _kept(card).get_by_role("link", name="Create an account").click()
    expect(phone).to_have_url(re.compile(r"#/me$"))
    root = phone.locator("#view > .stack")
    expect(root.locator(":scope > :nth-child(1)")).to_contain_text("June Whitaker")
    expect(root.locator(":scope > :nth-child(2)")).to_contain_text("Create an account to save your service")


def test_a_guest_going_to_several_is_told_once_a_screen_under_the_first(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION, starts_at=_tomorrow())
    for days in (7, 14):   # the creek again, the next two weeks
        r = rosa.post(f"/api/projects/{creek['id']}/events", json={
            "location_text": PAVILION, "expected_minutes": 120,
            "starts_at": (datetime.now(timezone.utc) + timedelta(days=1 + days)).isoformat()})
        assert r.status_code == 201, r.text
    others = [make_project(rosa, title=t, starts_at=_tomorrow())
              for t in ("Meals on Wheels packing", "Dog walking at the shelter")]
    client, _me = _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    dates = [e["id"] for e in rosa.get(f"/api/projects/{creek['id']}").json()["events"]]
    for ev in dates + [first_event(p)["id"] for p in others]:
        assert client.post(f"/api/events/{ev}/rsvp").status_code == 200

    # Home, three projects she is going to; the creek's page, three dates: the line once each.
    for path, card in (("/#/", "#view a.card"), (f"/#/projects/{creek['id']}", "#view section.card")):
        phone.goto(path)
        phone.reload()
        going = phone.locator(card, has=phone.get_by_role("button", name="✓ Going"))
        expect(going).to_have_count(3)
        expect(phone.locator(".kept-here:visible")).to_have_count(1)
        expect(_kept(going.first)).to_be_visible()


def test_a_guests_logged_hours_say_so_on_the_page_save_leads_to(phone):
    from playwright.sync_api import expect

    client, _me = _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    r = client.post("/api/hours", json={"organization": "Orem Library", "what": "Shelving",
                                        "served_on": datetime.now(timezone.utc).date().isoformat(),
                                        "minutes": 120, "supervisor": "Linda Ortiz"})
    assert r.status_code == 201, r.text

    phone.goto(f"/#/hours/{r.json()['id']}")
    expect(_kept(phone.locator("#view"))).to_have_text(re.compile(
        r"^Kept on this phone or browser only\. Create an account to have it on your other phones and computers\.$"))


def test_an_account_holders_going_says_nothing_of_it(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, starts_at=_tomorrow()))
    _signed_in(phone, register)
    phone.goto(f"/#/events/{ev['id']}")
    phone.get_by_role("button", name="RSVP", exact=True).click()
    expect(phone.get_by_role("button", name="✓ Going")).to_be_visible()
    for path in (f"/#/events/{ev['id']}", f"/#/projects/{_project_of(ev)}", "/#/"):
        phone.goto(path)
        expect(phone.get_by_role("button", name="✓ Going").first).to_be_visible()
        expect(phone.get_by_text(KEPT)).to_have_count(0)


def _check_in_by_code(phone, ev, minutes, leader=None):
    """The phone checks in at the event's code, ``minutes`` ago as the server has it. With
    ``leader`` (a leader of the event's user), that leader has scanned this person there, so the
    hours earn tokens (the sighting alone: the leader's own check-in would be a row of theirs)."""
    phone.goto(f"/#/c/{ev['checkin_code']}")
    phone.get_by_role("button", name="I agree, check me in").click()
    phone.get_by_text("You're checked in").wait_for()
    db.query("UPDATE participations SET checked_in_at = now() - make_interval(mins => %s) "
             "WHERE event_id = %s", (minutes, ev["id"]))
    if leader:
        leader_saw(ev["id"], leader, phone.evaluate("JSON.parse(localStorage.getItem('ai_user'))"))


def test_a_guests_check_out_says_it_beside_the_hours_and_tokens(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP))
    _phone_guest(phone)
    choose_name(phone, "Ken Okafor")
    _check_in_by_code(phone, ev, 164, leader=_r)
    phone.get_by_role("button", name="Check out").click()
    done = phone.locator("#view .card", has_text="Checked out. Thanks for showing up!")
    expect(done).to_contain_text("2h 44m of service: ＋3 tokens added to your wallet.")
    expect(_kept(done)).to_contain_text(KEPT)
    lines = [ln.strip() for ln in done.inner_text().splitlines() if ln.strip()]
    # Beside them, after the rule from the one to the other (tests/test_event_side.py).
    assert lines.index(next(ln for ln in lines if ln.startswith(KEPT))) == \
        lines.index("2h 44m of service: ＋3 tokens added to your wallet.") + 2, lines

    # And on the same screen once the event is over: each check-out, then the line.
    db.query("UPDATE events SET status = 'completed' WHERE id = %s", (ev["id"],))
    phone.reload()
    over = phone.locator("#view .card", has_text="This event is over. Thanks for coming!")
    expect(over).to_contain_text("2h 44m, ＋3 tokens.")
    expect(_kept(over)).to_contain_text(KEPT)


def test_an_account_holders_check_out_says_nothing_of_it(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP))
    _signed_in(phone, register, "ken")
    _check_in_by_code(phone, ev, 164, leader=_r)
    phone.get_by_role("button", name="Check out").click()
    expect(phone.get_by_text("＋3 tokens added to your wallet.")).to_be_visible()
    expect(phone.get_by_text(KEPT)).to_have_count(0)


def test_a_guests_me_has_the_account_card_right_under_the_name_above_my_service(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, _me = _phone_guest(phone)
    choose_name(phone, "Ken Okafor")
    _served(rosa, ken)
    phone.goto("/#/")
    phone.goto("/#/me")
    _service_card(phone)
    root = phone.locator("#view > .stack")
    expect(root.locator(":scope > :nth-child(1)")).to_contain_text("Ken Okafor")
    expect(root.locator(":scope > :nth-child(2)")).to_contain_text("Create an account to save your service")
    expect(root.locator(":scope > :nth-child(3)")).to_contain_text("My service")


# ---- 2. the name ask's example ------------------------------------------------------

def test_no_name_box_shows_a_persons_name_as_its_example(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, starts_at=_tomorrow()))
    _phone_guest(phone)
    phone.goto(f"/#/events/{ev['id']}")
    phone.get_by_role("button", name="RSVP", exact=True).click()
    asked = phone.get_by_role("dialog").get_by_label("Your name")
    expect(asked).to_be_visible()
    placeholders = [asked.get_attribute("placeholder")]
    phone.get_by_role("dialog").get_by_role("button", name="Cancel").click()

    phone.goto("/#/register")
    placeholders.append(phone.get_by_label("Your name (optional)").get_attribute("placeholder"))
    for p in placeholders:
        assert p and not FULL_NAME.search(p), placeholders


# ---- 3. logging a service is a photo and a few words --------------------------------

def test_log_a_service_says_it_is_a_photo_and_a_few_words_and_my_log_is_true_beside_my_service(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, _me = _phone_guest(phone)
    choose_name(phone, "Ken Okafor")
    ev = _served(rosa, ken)
    phone.reload()   # the name was set behind the page's back

    # The ＋ over the feed and a project, by its name.
    for path in ("/#/", f"/#/projects/{_project_of(ev)}"):
        phone.goto(path)
        fab = phone.get_by_role("link", name=re.compile(r"^Log a service"))
        expect(fab).to_be_visible()
        assert LOG_IS in fab.get_attribute("aria-label"), fab.get_attribute("aria-label")
        assert "📷" in fab.inner_text()

    # Me's My log, beside My service: what it is, and an empty line that is true.
    phone.goto("/#/me")
    _service_card(phone)
    log = phone.locator("#view .stack", has=phone.get_by_text("My log", exact=True)).last
    expect(log).to_contain_text("A photo and a few words about service you did")
    expect(log).to_contain_text("You haven't posted a photo of your service yet.")
    expect(phone.locator("#view")).not_to_contain_text("You haven't logged any service yet.")

    # The log screen itself says so.
    phone.goto("/#/log")
    expect(phone.locator("#view")).to_contain_text("Snap a photo of an act of service and add a caption.")


# ---- 4. My service prints ------------------------------------------------------------

def test_my_service_prints_as_the_record_the_name_and_every_event_and_nothing_else(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, _me = _phone_guest(phone)
    choose_name(phone, "Ken Okafor")
    titles = [f"{CLEANUP} {n}" for n in range(1, 5)]      # four: more than Me shows at first
    for t in titles:
        _served(rosa, ken, title=t)
    phone.evaluate("() => localStorage.setItem('ai_theme', 'dark')")
    phone.goto("/#/")
    phone.goto("/#/me")
    _service_card(phone)
    expect(phone.locator("#view .service .card:visible")).to_have_count(3)

    # Its way: a button on My service that opens the browser's Print.
    phone.evaluate("() => { window.__printed = 0; window.print = () => { window.__printed++; }; }")
    phone.get_by_role("button", name="🖨 Print or save as PDF").click()
    assert phone.evaluate("window.__printed") == 1
    assert phone.title() == "Ken Okafor volunteer hours"  # the name a PDF of it is saved as

    # As it prints, on a letter page's printable area: his name, My service, each of the four
    # events with its date and place, in and out, hours (no tokens: the reader does not know the
    # coin), the leader whose scan verified them and when, and who organized it;
    # then lines for a leader to sign, as a court's or a school's form asks, his page's address,
    # open to anyone, to check the paper against, and where it comes
    # from (tests/test_event_side.py); nothing else of the app.
    phone.set_viewport_size({"width": round(7.3 * INCH), "height": round(9.8 * INCH)})
    phone.emulate_media(media="print")
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    assert lines[:2] == ["Ken Okafor", "MY SERVICE"], lines
    # The hours served in all come first, under MY SERVICE, for whoever adds them up for a form.
    assert lines[2] == "⏱ 12h 8m served, 12h 8m of it verified by a leader's scan", lines
    events, tail = lines[3:3 + 4 * 6], lines[3 + 4 * 6:]
    for i, title in enumerate(reversed(titles)):            # newest first, as on the screen
        title_line, when, times, served, verified, led = events[6 * i:6 * i + 6]
        assert title_line == title, lines
        assert re.fullmatch(r"🗓 \w{3}, \w{3} \d{1,2}, \d{4} · 📍 Govalle Park pavilion", when), when
        assert re.fullmatch(r"Checked in .+, checked out .+", times), times
        assert served == "3h 2m of service", served
        assert re.fullmatch(r"✓ Verified by Rosa Delgado's scan at .+", verified), verified
        assert led == "Organized by Rosa Delgado", led
    # Every event is verified, so there is no line to sign.
    assert re.fullmatch(rf"Ken Okafor's page, open to anyone, with their hours served at events and verified: 127\.0\.0\.1:\d+/#/u/{_me['id']}",
                        tail[0]), tail
    assert re.fullmatch(r"Active Impact · 127\.0\.0\.1:\d+ · printed \w{3}, \w{3} \d{1,2}, \d{4}", tail[1]), tail
    assert len(tail) == 2, tail
    assert not any("to sign" in ln for ln in lines), lines
    for word in ("Create an account", "Print", "Show all", "Home", "Wallet", "My log", "Kept on"):
        assert not any(word in ln for ln in lines), (word, lines)

    # Black on white, even in Dark mode with the browser's backgrounds on; one page for four.
    for backgrounds in (False, True):
        pdf = phone.pdf(format="Letter", print_background=backgrounds)
        assert _pages(pdf) == 1
        assert _fills(pdf) <= {(0.0, 0.0, 0.0), (1.0, 1.0, 1.0)}, (backgrounds, _fills(pdf))

    # On the screen, Me as it was.
    phone.set_viewport_size({"width": 390, "height": 844})
    phone.emulate_media(media="screen")
    expect(phone.locator("#view .service .card:visible")).to_have_count(3)
    expect(phone.locator("#nav")).to_be_visible()


# ---- 5. the wallet says how tokens are given ----------------------------------------

def test_the_wallet_says_how_tokens_are_given_each_a_tap_away(register, phone):
    from playwright.sync_api import expect

    denise, _d, _ = register("denise", display_name="Denise Carter")
    r = denise.post("/api/catalog", json={"kind": "need", "title": "Lunches until payday"})
    assert r.status_code == 201, r.text
    _phone_guest(phone)
    phone.goto("/#/wallet")
    give = phone.locator("#view section.card", has=phone.get_by_role("heading", name="Give tokens"))
    expect(give).to_contain_text("Give them to someone who registered a need.")
    expect(give).to_contain_text("To tip a person, tap their name anywhere in the app, then Tip tokens on their page.")
    # The email box stays, for people who know each other's.
    expect(phone.get_by_label("To (email)")).to_be_visible()

    # A need, a tap away: the Catalog opened on Needs.
    give.get_by_role("link", name="🙏 Needs in the Catalog").click()
    expect(phone).to_have_url(re.compile(r"#/catalog/needs$"))
    expect(phone.get_by_role("button", name="Needs")).to_have_class(re.compile(r"\bprimary\b"))
    expect(phone.locator("#view")).to_contain_text("Lunches until payday")
    # Its tabs say which in the address, so Back finds the one left.
    phone.get_by_role("button", name="Offers").click()
    expect(phone).to_have_url(re.compile(r"#/catalog$"))


# ---- 6. the catalog's post form -----------------------------------------------------

def test_the_post_form_says_who_sees_a_need_the_pickup_day_and_what_quantity_counts(register, phone):
    from playwright.sync_api import expect

    _phone_guest(phone)
    choose_name(phone, "Denise Carter")
    phone.goto("/#/catalog/new")

    # An offer: when and where to pick it up, the day too; what Quantity counts.
    desc = phone.get_by_label("Description")
    expect(desc).to_have_attribute("placeholder", re.compile(r"When and where to pick it up, the day too"))
    assert "contact" not in desc.get_attribute("placeholder")
    expect(phone.locator("#view")).to_contain_text(
        "How many times it can be claimed. Each claim takes one, and it closes when none are left.")
    # Its description asks where to pick it up: who reads that is said first.
    expect(phone.locator("#view")).to_contain_text(
        "Anyone who opens the app can see it, under the name Denise Carter. Free unless you set a price.")

    # A need: before it is posted, who will see it and under what name, and how people give.
    phone.get_by_role("button", name="🙏 Need").click()
    expect(phone.locator("#view")).to_contain_text(
        "Anyone who opens the app can see it, under the name Denise Carter. "
        "People give to it by tipping tokens on it, which come to you.")
    placeholder = phone.get_by_label("Description").get_attribute("placeholder")
    assert "contact" not in placeholder.lower() and placeholder, placeholder
    expect(phone.get_by_label("Quantity (optional)")).to_have_count(0)
    # Tokens cannot shovel a walk: the example asks for what they can get, and someone who
    # needs hands is sent to a service project, whose form says who sees where it is.
    expect(phone.get_by_label("Title")).to_have_attribute("placeholder", "Need groceries this week")
    hands = ("Need people to come and help (snow, a move)? Post a service project with a day and "
             "place, so they can say they're coming.")
    expect(phone.locator("#view")).to_contain_text(hands)
    phone.get_by_role("button", name="🎁 Offer").click()
    expect(phone.get_by_role("link", name="Post a service project")).to_have_count(0)
    phone.get_by_role("button", name="🙏 Need").click()
    phone.get_by_role("link", name="Post a service project").click()
    expect(phone).to_have_url(re.compile(r"#/projects/new$"))
    expect(phone.locator("#view")).to_contain_text("Anyone can see this, even a home address.")


def test_post_from_the_needs_tab_opens_on_need(phone):
    # Someone posting a need from Needs had to notice Offer was chosen (found on a walk, 12-30).
    from playwright.sync_api import expect

    _phone_guest(phone)
    need = phone.get_by_role("button", name="🙏 Need")
    offer = phone.get_by_role("button", name="🎁 Offer")
    post = phone.get_by_role("button", name="＋ Post")
    phone.goto("/#/catalog")
    post.click()
    expect(offer).to_have_attribute("aria-pressed", "true")
    phone.go_back()
    phone.get_by_role("button", name="Needs").click()
    post.click()
    expect(need).to_have_attribute("aria-pressed", "true")
    expect(phone.get_by_label("Price")).to_have_count(0)
    phone.get_by_label("Title").fill("Groceries this week")
    # The choice is in the address, as the list's tabs are: a reload keeps it, with what is typed.
    offer.click()
    phone.reload()
    expect(offer).to_have_attribute("aria-pressed", "true")
    need.click()
    phone.reload()
    expect(need).to_have_attribute("aria-pressed", "true")
    expect(phone.get_by_label("Title")).to_have_value("Groceries this week")


def test_the_edit_form_says_what_quantity_counts_too(register, phone):
    from playwright.sync_api import expect

    _hector, _me = _phone_guest(phone)
    choose_name(phone, "Hector Ruiz")
    r = _hector.post("/api/catalog", json={"kind": "offer", "title": "Pan del dia", "price_tokens": 0,
                                           "quantity": 4})
    assert r.status_code == 201, r.text
    phone.goto(f"/#/catalog/{r.json()['id']}")
    phone.get_by_role("button", name="Edit listing").click()
    expect(phone.get_by_label("Quantity (optional)")).to_have_value("4")
    expect(phone.locator("#view")).to_contain_text("How many times it can be claimed.")
