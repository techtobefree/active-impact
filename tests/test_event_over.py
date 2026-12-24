"""What an event that is over says, and the address (F13), each as a person meets it.

The code of an event its leader closed is the right code of an event that is over: the
screen it opens says so, with the person's own check-outs there (when, how long, the
tokens, by the app or not), as an event over by time does, and checking in stays refused
(I11); a person's code there the same. An event over says Ended, and only that, where it
said "open" or "completed" beside it. The leader's screen of an event over offers no
"Check in yourself", and holds up a code only while someone still there can check out with
it. Going back to the feed keeps its search and its tab. The address opens the phone's
own maps, an iPhone's and an Android phone's.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app import db
from tests.conftest import _chrome_page, check_in, leader_saw
from tests.test_plain_words import CLEANUP, _event_code_check_in, _phone_guest
from tests.test_rsvp import first_event, make_project

PAVILION = "Govalle Park pavilion"


def _at(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


def _qr_token(client):
    return client.get("/api/me").json()["qr_token"]


def _came_and_closed(rosa, ken, minutes=95):
    """Rosa's cleanup, Ken checked in there ``minutes`` ago by its code, then Rosa closes it."""
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    _event_code_check_in(ken, ev)
    # Rosa leads it and has scanned Ken, so his hours earn (the sighting alone: her own
    # check-in would be a second row at the event).
    leader_saw(ev["id"], rosa.get("/api/me").json(), ken.get("/api/me").json())
    db.query("UPDATE participations SET checked_in_at = now() - make_interval(mins => %s) "
             "WHERE event_id = %s", (minutes, ev["id"]))
    assert rosa.post(f"/api/events/{ev['id']}/close").status_code == 200
    return ev


# ---- 1. the code of a closed event says it is over -----------------------------------

def test_a_closed_events_code_resolves_as_over_with_my_check_out(register):
    rosa, _r, _ = register("rosa")
    ken, _k, _ = register("ken")
    ev = _came_and_closed(rosa, ken)

    r = ken.get(f"/api/checkin/{ev['checkin_code']}")
    assert r.status_code == 200, r.text
    got = r.json()["event"]
    assert (got["status"], got["is_over"], got["my_open_participation"]) == ("completed", True, None)
    [out] = got["my_checkouts"]
    assert (out["minutes"], out["tokens_awarded"], out["auto_checked_out"]) == (95, 2, False)
    assert out["checked_out_at"]

    # Checking in stays refused, as the event is over (I11): not as a code we don't know.
    june, _j, _ = register("june")
    assert june.get(f"/api/checkin/{ev['checkin_code']}").json()["event"]["my_checkouts"] == []
    r = check_in(june, f"/api/checkin/{ev['checkin_code']}/agree")
    assert r.status_code == 409 and r.json()["detail"] == "event_over", r.text
    assert db.query_one("SELECT count(*) AS n FROM participations")["n"] == 1
    # A code nobody has is still that.
    r = june.get("/api/checkin/no-such-code")
    assert r.status_code == 404 and r.json()["detail"] == "invalid_code"


def test_a_persons_code_at_a_closed_event_resolves_as_over(register):
    rosa, _r, _ = register("rosa")
    ken, _k, _ = register("ken")
    ev = _came_and_closed(rosa, ken)
    ana, _a, _ = register("ana")

    path = f"/api/scan/{_qr_token(ken)}/{ev['id']}"
    r = ana.get(path)
    assert r.status_code == 200, r.text
    assert r.json()["event"]["is_over"] and r.json()["person"]["display_name"] == "ken"
    r = check_in(ana, path + "/confirm")
    assert r.status_code == 409 and r.json()["detail"] == "event_over", r.text
    assert db.query_one("SELECT count(*) AS n FROM attestations")["n"] == 1   # Rosa's, no new one
    # Ken scanning his own code there hears what he earned.
    [out] = ken.get(path).json()["event"]["my_checkouts"]
    assert out["tokens_awarded"] == 2

    r = ana.get(f"/api/scan/no-such-token/{ev['id']}")
    assert r.status_code == 404 and r.json()["detail"] == "invalid_qr"


def test_kens_phone_on_a_closed_events_code_says_it_is_over_and_what_he_earned(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    ken, _me = _phone_guest(phone)
    ev = _came_and_closed(rosa, ken)

    phone.goto(f"/#/c/{ev['checkin_code']}")
    view = phone.locator("#view")
    expect(view).to_contain_text("This event is over")
    text = view.inner_text()
    assert "didn't work" not in text, text
    assert re.search(r"Checked out .+: 1h 35m, ＋2 tokens\.", text), text
    assert "by the app" not in text, text
    assert phone.get_by_role("button", name=re.compile("I agree")).count() == 0

    # Someone else's code there, June's, who RSVPed and never came: over, check-in closed.
    june, june_u, _ = register("june")
    db.query("INSERT INTO rsvps(event_id, user_id) VALUES (%s, %s)", (ev["id"], june_u["id"]))
    phone.goto(f"/#/s/{_qr_token(june)}/{ev['id']}")
    expect(view).to_contain_text("This event is over")
    text = view.inner_text()
    assert "didn't work" not in text and "Checking in with" not in text, text
    assert phone.get_by_role("button", name=re.compile("Confirm")).count() == 0


def test_the_screen_of_an_event_over_asks_no_one_to_agree_by_checking_in(register, phone):
    """Under the waiver, "By checking in you agree" only where one still can check in."""
    from playwright.sync_api import expect

    rosa, rosa_u, _ = register("rosa")
    ken, _me = _phone_guest(phone)
    closed = _came_and_closed(rosa, ken)
    # Rosa was going, so her code is shown there (CHECKIN_PROOF.md §5.2).
    db.query("INSERT INTO rsvps(event_id, user_id) VALUES (%s, %s)", (closed["id"], rosa_u["id"]))
    live = first_event(make_project(rosa, title="Shoal Creek planting"))
    over = first_event(make_project(rosa, title="Old Hall sort", starts_at=_at(hours=-5),
                                    expected_minutes=60))
    agree = "By checking in you agree to the waiver above."
    view = phone.locator("#view")

    phone.goto(f"/#/events/{live['id']}/checkin")
    expect(view).to_contain_text(agree)
    for screen in (f"/#/c/{closed['checkin_code']}", f"/#/s/{_qr_token(rosa)}/{closed['id']}",
                   f"/#/events/{over['id']}/checkin"):
        phone.goto("/#/")
        expect(view).not_to_contain_text("Volunteer waiver")
        phone.goto(screen)
        expect(view).to_contain_text("This event is over")
        expect(view).to_contain_text("Volunteer waiver")
        expect(view).not_to_contain_text(agree)


# ---- 2. an event over says Ended, and only that ----------------------------------------

def _pills(phone, where):
    cell = phone.locator(f"{where} .action-cell").first
    cell.locator(".pill").first.wait_for()
    return cell.locator(".pill").all_inner_texts()


def test_an_event_that_is_over_says_ended_and_nothing_beside_it_says_otherwise(register, phone):
    rosa, _r, _ = register("rosa")
    ken, _me = _phone_guest(phone)
    done = make_project(rosa, title="Old Hall sort", starts_at=_at(hours=-5), expected_minutes=60)
    closed = _came_and_closed(rosa, ken)

    phone.goto(f"/#/events/{first_event(done)['id']}")
    assert _pills(phone, "main") == ["Ended"]
    phone.goto(f"/#/projects/{done['id']}")
    assert _pills(phone, "main") == ["Ended"]
    phone.goto("/#/")
    phone.get_by_role("button", name="Past").click()
    phone.locator("a.card", has_text="Old Hall sort").wait_for()
    assert _pills(phone, 'a.card:has-text("Old Hall sort")') == ["Ended"]

    # Closed by its leader, where Ken came: Ended, and his hours there.
    phone.goto(f"/#/events/{closed['id']}")
    assert _pills(phone, "main") == ["Ended", "🎉 1h 35m"]


# ---- 3. the leader's screen of an event over --------------------------------------------

def test_the_leaders_screen_of_an_event_over_offers_no_check_in(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    ken, _k, _ = register("ken")
    live = first_event(make_project(rosa, title="Shoal Creek planting"))
    over = first_event(make_project(rosa, title="Old Hall sort", starts_at=_at(hours=-5),
                                    expected_minutes=60))
    late = first_event(make_project(rosa, title=CLEANUP, expected_minutes=120))
    _event_code_check_in(ken, late)
    # Over by its planned time (2 hours), and Ken still there, short of the cap (4 hours).
    db.query("UPDATE events SET starts_at = now() - interval '150 minutes' WHERE id = %s", (late["id"],))
    closed = _came_and_closed(rosa, register("june")[0])   # June: checking in Ken there checks him out here

    code = phone.get_by_role("img", name="Check-in QR code")
    yourself = phone.get_by_role("link", name=re.compile("yourself"))

    phone.goto(f"/#/events/{live['id']}/lead")
    expect(code).to_be_visible()
    expect(yourself).to_have_text("Check in yourself")
    expect(phone.get_by_role("button", name="Regenerate code")).to_be_visible()
    expect(phone.get_by_role("button", name="Call off event")).to_be_visible()   # not started, nobody in

    # Over with no one there: nothing left to close, closed or over by time both read Ended.
    for ev in (over, closed):
        phone.goto(f"/#/events/{ev['id']}/lead")
        expect(phone.locator("main")).to_contain_text("This event is over, so check-in is closed.")
        expect(code).to_have_count(0)
        expect(yourself).to_have_count(0)
        expect(phone.get_by_role("button", name="Regenerate code")).to_have_count(0)
        expect(phone.locator("main")).not_to_contain_text("Share the QR")
        expect(phone.get_by_role("button", name="Close event")).to_have_count(0)

    # Someone still there can check out with the code, so it stays; no check-in with it.
    phone.goto(f"/#/events/{late['id']}/lead")
    expect(code).to_be_visible()
    expect(phone.locator("main")).to_contain_text("Anyone still here can scan it to check out.")
    expect(yourself).to_have_count(0)
    expect(phone.get_by_role("button", name="Regenerate code")).to_have_count(0)
    expect(phone.get_by_role("button", name="Close event")).to_be_visible()     # it checks Ken out

    # Rosa checked in herself: the link says what it does now.
    _event_code_check_in(rosa, live)
    phone.goto(f"/#/events/{live['id']}/lead")
    expect(code).to_be_visible()
    expect(yourself).to_have_text("Check out yourself")
    expect(phone.get_by_role("button", name="Close event")).to_be_visible()      # somebody is in


def test_an_event_over_keeps_its_code_whoever_asks_for_a_new_one(register):
    """The lead screen hides Regenerate once the event is over, but one left open across
    the end still has it: the server refuses it as it refuses an invite there, and the
    code stays the one anyone still there checks out with. Over by its leader or by time."""
    rosa, _r, _ = register("rosa")
    ken, _k, _ = register("ken")
    late = first_event(make_project(rosa, title="Shoal Creek planting", expected_minutes=120))
    _event_code_check_in(ken, late)
    db.query("UPDATE events SET starts_at = now() - interval '150 minutes' WHERE id = %s", (late["id"],))
    closed = _came_and_closed(rosa, ken)

    for ev in (late, closed):
        r = rosa.post(f"/api/events/{ev['id']}/code/regenerate")
        assert (r.status_code, r.json().get("detail")) == (409, "event_over"), r.text
        assert rosa.get(f"/api/events/{ev['id']}").json()["checkin_code"] == ev["checkin_code"]


def test_the_leaders_screen_reads_as_opened_fresh_once_the_last_one_here_checks_out(register, phone):
    """Live (the roster stream): the code held up is never redrawn while someone here may scan
    it to check out; once no one is, the screen reads as an event over opened fresh does."""
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    ken, _k, _ = register("ken")
    june, _j, _ = register("june")
    late = first_event(make_project(rosa, title=CLEANUP, expected_minutes=120))
    for person in (ken, june):
        _event_code_check_in(person, late)
    # Over by its planned time (2 hours), both still there, short of the cap (4 hours).
    db.query("UPDATE events SET starts_at = now() - interval '150 minutes' WHERE id = %s", (late["id"],))
    ken_part, june_part = (db.query_one(
        "SELECT p.id FROM participations p JOIN users u ON u.id = p.user_id "
        "WHERE p.event_id = %s AND u.display_name = %s", (late["id"], who))["id"] for who in ("ken", "june"))
    main = phone.locator("main")
    code = phone.get_by_role("img", name="Check-in QR code")
    close = phone.get_by_role("button", name="Close event")

    phone.goto(f"/#/events/{late['id']}/lead")
    expect(code).to_be_visible()
    expect(close).to_be_visible()
    phone.evaluate("() => { window.__code = document.querySelector('.qr img'); }")

    # Ken checks out, June is still here: the roster follows, the code stays as it is.
    assert ken.post(f"/api/participations/{ken_part}/checkout").status_code == 200
    expect(main.locator(".card", has_text="ken").filter(has_text="Checked out")).to_be_visible()
    assert phone.evaluate("() => document.querySelector('.qr img') === window.__code")
    expect(main).to_contain_text("Anyone still here can scan it to check out.")
    expect(close).to_be_visible()

    # June checks out, the last one here: as opened fresh.
    assert june.post(f"/api/participations/{june_part}/checkout").status_code == 200
    expect(main).to_contain_text("This event is over, so check-in is closed.")
    expect(main).not_to_contain_text("Anyone still here")
    expect(code).to_have_count(0)
    expect(main).not_to_contain_text(late["checkin_code"])
    expect(close).to_have_count(0)
    expect(main).to_contain_text("Roster · 2 came")


# ---- 4. back on the feed, its search and its tab ----------------------------------------

def test_back_to_the_feed_keeps_its_search_and_its_tab(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    for title in (CLEANUP, "Shoal Creek planting"):
        make_project(rosa, title=title)
    for title in ("Old Hall sort", "Old Hall supper"):
        make_project(rosa, title=title, starts_at=_at(hours=-5), expected_minutes=60)
    search = phone.get_by_placeholder("Search projects")
    cards = phone.locator("#view a.card")

    phone.goto("/#/")
    expect(cards).to_have_count(2)
    search.fill("Govalle")
    expect(cards).to_have_count(1)
    cards.first.locator("h3").click()
    phone.wait_for_url(re.compile(r"#/projects/\d+$"))
    phone.go_back()
    expect(search).to_have_value("Govalle")
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text(CLEANUP)

    phone.get_by_role("button", name="Past").click()
    search.fill("supper")
    expect(cards).to_have_count(1)
    cards.first.locator("h3").click()
    phone.wait_for_url(re.compile(r"#/projects/\d+$"))
    phone.go_back()
    expect(phone.get_by_role("button", name="Past")).to_have_class(re.compile(r"\bprimary\b"))
    expect(search).to_have_value("supper")
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text("Old Hall supper")

    # Home, tapped from elsewhere, is the feed afresh.
    cards.first.locator("h3").click()
    phone.wait_for_url(re.compile(r"#/projects/\d+$"))
    phone.locator("#nav a[data-tab=home]").click()
    expect(search).to_have_value("")
    expect(phone.get_by_role("button", name="Upcoming")).to_have_class(re.compile(r"\bprimary\b"))


# ---- 5. the address opens the phone's maps ------------------------------------------------

MAPS = {
    "iPhone 14": "https://maps.apple.com/?q=Govalle%20Park%20pavilion",
    "Pixel 7": "https://www.google.com/maps/search/?api=1&query=Govalle%20Park%20pavilion",
}


def test_the_address_opens_the_phones_maps_on_an_iphone_and_an_android_phone(register, live_server):
    """On the event's page, the project's, the check-in screen and the leader's, the address is
    a link to the phone's maps. On the feed the whole card is the link to its project, so there
    the address is its words, and a tap on them opens the project (a sim tap on a card's middle
    met the address)."""
    from playwright.sync_api import expect

    rosa, _r, rosa_token = register("rosa")
    detail = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(detail)
    for device, url in MAPS.items():
        with _chrome_page(live_server, "", device=device) as page:
            opened = []
            # Answered, not aborted: Chrome reloads a tab whose request failed, a second opening
            # the full run's load let in before this loop ended (12-20).
            page.context.route(re.compile(r"^https://(maps\.apple\.com|www\.google\.com)/"),
                               lambda route: (opened.append(route.request.url), route.fulfill(body="maps")))
            page.goto("/#/")    # its own guest first, then Rosa's session in its place
            page.wait_for_function("localStorage.getItem('ai_token')")
            page.evaluate("t => { localStorage.setItem('ai_token', t); localStorage.removeItem('ai_user'); }",
                          rosa_token)
            address = page.get_by_role("link", name=PAVILION, exact=True)
            for screen in (f"/#/projects/{detail['id']}", f"/#/events/{ev['id']}/lead",
                           f"/#/c/{ev['checkin_code']}", f"/#/events/{ev['id']}"):
                page.goto(screen)
                page.reload()
                expect(address).to_have_attribute("href", url)
                expect(address).to_have_attribute("target", "_blank")
            # The event's page stays where it is; the maps open beside it.
            address.click()
            page.wait_for_timeout(300)
            assert opened == [url], (device, opened)
            assert page.url.endswith(f"/#/events/{ev['id']}"), (device, page.url)

            page.goto("/#/")
            card = page.locator("a.card", has_text=CLEANUP)
            expect(card).to_contain_text(PAVILION)
            expect(address).to_have_count(0)
            card.get_by_text(PAVILION).click()
            page.wait_for_url(re.compile(rf"#/projects/{detail['id']}$"))
            assert opened == [url], (device, opened)
