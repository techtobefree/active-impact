"""Hours served anywhere, confirmed by the supervisor's tap (human's idea, prime's yes 12-19).

Maya must prove 20 hours to her honor society; 14 of them she served at the city library,
which no app lists. She logs them on My service, with the day, the hours, what she did and
who supervised her, and sends that person the link. Linda, the youth librarian, opens it,
needing no account, and taps to confirm, giving her name, title, organization and phone;
the line on Maya's record then shows them, for the adviser to check with a call. Tokens
stay a leader's scan at an event (prime 12-14): logged hours earn none, and they are
Maya's own record, on no public page.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from fastapi.testclient import TestClient

from app import db
from app.main import app
from tests.conftest import _chrome_page, choose_name
from tests.test_my_service import _served, _service_card
from tests.test_plain_words import _phone_guest

LIBRARY = "Salt Lake City Public Library"
SHELVED = "Shelved returns and read to kids at story time"


def _logged(client, **over):
    body = {"served_on": (date.today() - timedelta(days=2)).isoformat(), "minutes": 180,
            "organization": LIBRARY, "what": SHELVED, "supervisor": "Linda Diaz",
            "supervisor_contact": "ldiaz@slcpl.org", **over}
    return client.post("/api/hours", json=body)


LINDA = {"name": "Linda Diaz", "title": "Youth Services Librarian", "organization": LIBRARY,
         "phone": "801-555-0134"}


def test_maya_logs_hours_and_her_supervisor_confirms_them_with_a_tap_and_no_account(register):
    maya, maya_me, _ = register("maya", display_name="Maya Torres")
    r = _logged(maya)
    assert r.status_code == 201, r.text
    entry = r.json()
    token = entry.pop("confirm_token")
    assert re.fullmatch(r"[A-Za-z0-9_-]{20,}", token), token
    assert entry["confirmed"] is None
    assert {k: entry[k] for k in ("minutes", "organization", "what", "supervisor", "supervisor_contact")} == {
        "minutes": 180, "organization": LIBRARY, "what": SHELVED, "supervisor": "Linda Diaz",
        "supervisor_contact": "ldiaz@slcpl.org"}
    assert maya.get("/api/me/hours").json() == [{**entry, "confirm_token": token}]

    # Linda's phone: no account, no session at all.
    linda = TestClient(app)
    seen = linda.get(f"/api/hours/confirm/{token}")
    assert seen.status_code == 200, seen.text
    assert seen.json() == {"person": {"id": maya_me["id"], "display_name": "Maya Torres"},
                           "served_on": entry["served_on"], "minutes": 180, "organization": LIBRARY,
                           "what": SHELVED, "supervisor": "Linda Diaz", "mine": None, "confirmed": None}
    done = linda.post(f"/api/hours/confirm/{token}", json=LINDA)
    assert done.status_code == 200, done.text
    confirmed = done.json()["confirmed"]
    assert {k: confirmed[k] for k in LINDA} == LINDA and confirmed["at"]
    assert confirmed["minutes"] == 180            # the hours she logged, as Linda gave none

    # On Maya's record, and on the link for whoever opens it again; once only.
    [mine] = maya.get("/api/me/hours").json()
    assert mine["confirmed"] == confirmed
    assert linda.get(f"/api/hours/confirm/{token}").json()["confirmed"] == confirmed
    again = linda.post(f"/api/hours/confirm/{token}", json={**LINDA, "name": "Someone Else"})
    assert again.status_code == 409 and again.json()["detail"] == "already_confirmed"
    assert maya.get("/api/me/hours").json()[0]["confirmed"] == confirmed


def test_linda_confirms_the_hours_she_saw_when_maya_logged_more(register):
    """Human's walk as Linda (12-20): Maya wrote 3h for 2h, and Linda's only answers were
    confirm or silence. She confirms the hours she saw; Maya's own number is kept beside it."""
    maya, _me, _ = register("maya", display_name="Maya Torres")
    entry = _logged(maya).json()
    link = f"/api/hours/confirm/{entry['confirm_token']}"
    linda = TestClient(app)
    for bad in (0, 24 * 60 + 1):
        r = linda.post(link, json={**LINDA, "minutes": bad})
        assert r.status_code == 422, (bad, r.text)
    done = linda.post(link, json={**LINDA, "minutes": 120})
    assert done.status_code == 200, done.text
    assert (done.json()["minutes"], done.json()["confirmed"]["minutes"]) == (180, 120)
    [mine] = maya.get("/api/me/hours").json()
    assert (mine["minutes"], mine["confirmed"]["minutes"]) == (180, 120)


def test_no_one_confirms_their_own_hours(register):
    maya, _me, _ = register("maya", display_name="Maya Torres")
    entry = _logged(maya).json()
    link = f"/api/hours/confirm/{entry['confirm_token']}"
    # Opened on her own phone, the link says it is hers and names the entry to send.
    assert maya.get(link).json()["mine"] == entry["id"]
    r = maya.post(link, json=LINDA)
    assert r.status_code == 403 and r.json()["detail"] == "own_hours"
    assert maya.get("/api/me/hours").json()[0]["confirmed"] is None


def test_a_confirmer_with_the_apps_guest_is_remembered_to_see_if_they_come_back_and_post(api, register):
    """Worked if confirmers come back and post: whoever confirms on a phone the app has met
    is kept with the confirmation, so a project they post later counts."""
    maya, _me, _ = register("maya", display_name="Maya Torres")
    entry = _logged(maya).json()
    guest = api.post("/api/auth/guest").json()
    linda = TestClient(app)
    linda.headers.update({"Authorization": "Bearer " + guest["token"]})
    assert linda.get(f"/api/hours/confirm/{entry['confirm_token']}").json()["mine"] is None
    assert linda.post(f"/api/hours/confirm/{entry['confirm_token']}", json=LINDA).status_code == 200
    row = db.query_one("SELECT confirmer_user_id FROM logged_hours WHERE id = %s", (entry["id"],))
    assert row["confirmer_user_id"] == guest["user"]["id"]


def test_logged_hours_earn_no_tokens_and_are_maya_s_alone(register):
    maya, maya_me, _ = register("maya", display_name="Maya Torres")
    ken, _k, _ = register("ken", display_name="Ken Okafor")
    entry = _logged(maya).json()
    assert TestClient(app).post(f"/api/hours/confirm/{entry['confirm_token']}", json=LINDA).status_code == 200

    me = maya.get("/api/me").json()
    assert me["balance"] == 0
    assert maya.get("/api/tokens/ledger").json() == []
    public = ken.get(f"/api/users/{maya_me['id']}").json()
    assert public["minutes_volunteered"] == 0
    assert ken.get("/api/me/hours").json() == []
    assert ken.delete(f"/api/hours/{entry['id']}").status_code == 404
    assert len(maya.get("/api/me/hours").json()) == 1

    # Hers to take back, confirmed or not; its link then finds nothing.
    assert maya.delete(f"/api/hours/{entry['id']}").status_code == 204
    assert maya.get("/api/me/hours").json() == []
    assert TestClient(app).get(f"/api/hours/confirm/{entry['confirm_token']}").status_code == 404


def test_newest_first_and_what_is_refused(register):
    maya, _me, _ = register("maya", display_name="Maya Torres")
    today = date.today()
    for days in (9, 1, 30):
        assert _logged(maya, served_on=(today - timedelta(days=days)).isoformat()).status_code == 201
    assert [h["served_on"] for h in maya.get("/api/me/hours").json()] == [
        (today - timedelta(days=d)).isoformat() for d in (1, 9, 30)]

    for bad in ({"served_on": (today + timedelta(days=2)).isoformat()}, {"minutes": 0},
                {"minutes": 24 * 60 + 1}, {"organization": "  "}, {"what": "x" * 281},
                {"supervisor": ""}, {"supervisor_contact": "Linda"}, {"supervisor_contact": "555"}):
        r = _logged(maya, **bad)
        assert r.status_code == 422, (bad, r.text)
    # A phone number is a contact as much as an email is.
    assert _logged(maya, supervisor_contact="(801) 555-0134").status_code == 201

    token = maya.get("/api/me/hours").json()[0]["confirm_token"]
    linda = TestClient(app)
    for bad in ({"phone": ""}, {"phone": "call me"}, {"title": ""}, {"name": " "}, {"organization": ""}):
        r = linda.post(f"/api/hours/confirm/{token}", json={**LINDA, **bad})
        assert r.status_code == 422, (bad, r.text)
    assert linda.get("/api/hours/confirm/not-a-real-link").status_code == 404
    assert linda.post("/api/hours/confirm/not-a-real-link", json=LINDA).status_code == 404


# ---- on the phone -----------------------------------------------------------------

def test_maya_logs_on_my_service_sends_the_link_and_linda_confirms_on_her_phone(live_server, phone):
    """From Me with no hours: the way to log, the form, the link to send; Linda's phone opens
    it and confirms; Maya's My service shows the confirmed line on the screen and printed."""
    from playwright.sync_api import expect

    _phone_guest(phone)
    choose_name(phone, "Maya Torres")
    phone.goto("/#/me")
    phone.get_by_role("link", name="＋ Log hours served elsewhere").click()
    expect(phone).to_have_url(re.compile(r"#/hours/new$"))
    expect(phone.locator("#view")).to_contain_text("earn no 🪙")
    phone.get_by_label("Where you served").fill(LIBRARY)
    phone.get_by_label("What you did").fill(SHELVED)
    phone.get_by_label("Hours").fill("3.5")
    phone.get_by_label("Your supervisor there").fill("Linda Diaz")
    phone.get_by_label("Their email or phone").fill("ldiaz@slcpl.org")
    phone.get_by_role("button", name="Save, then send the link").click()

    # The link to send, by her own mail to the address she gave.
    expect(phone).to_have_url(re.compile(r"#/hours/\d+$"))
    email = phone.get_by_role("link", name="✉ Email it to ldiaz@slcpl.org")
    expect(email).to_be_visible()
    href = email.get_attribute("href")
    assert href.startswith("mailto:ldiaz@slcpl.org?"), href
    link = phone.locator("#view input.link").input_value()
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/#/confirm/[A-Za-z0-9_-]{20,}", link), link
    assert link.replace(":", "%3A").replace("/", "%2F").replace("#", "%23") in href, href

    # Before Linda confirms, My service says it waits on her.
    phone.goto("/#/me")
    card = _service_card(phone)
    expect(card).to_contain_text(LIBRARY)
    expect(card).to_contain_text("3h 30m of service")
    expect(card).to_contain_text("Not yet confirmed by Linda Diaz")

    # Linda's phone, the app never opened there before.
    with _chrome_page(live_server, "", viewport={"width": 390, "height": 844}, is_mobile=True,
                      has_touch=True) as linda:
        linda.goto("/#" + link.split("/#", 1)[1])
        view = linda.locator("#view")
        expect(view).to_contain_text("Maya Torres logged 3h 30m of service at " + LIBRARY)
        expect(view).to_contain_text(SHELVED)
        expect(linda.get_by_label("Your name")).to_have_value("Linda Diaz")
        expect(linda.get_by_label("Organization")).to_have_value(LIBRARY)
        linda.get_by_label("Your title").fill("Youth Services Librarian")
        linda.get_by_label("Your phone").fill("801-555-0134")
        linda.get_by_role("button", name="✓ Confirm these hours").click()
        expect(view).to_contain_text("You confirmed 3h 30m. Thank you, Linda Diaz.")
        # Met the app: a way to post the library's own next project.
        expect(linda.get_by_role("link", name="Post a project")).to_have_attribute("href", "#/projects/new")

    phone.goto("/#/")
    phone.goto("/#/me")
    card = _service_card(phone)
    expect(card).to_contain_text(
        f"✓ Confirmed by Linda Diaz, Youth Services Librarian, {LIBRARY}, 801-555-0134, on ")

    # Printed: the entry with its confirmation, none of the buttons.
    phone.emulate_media(media="print")
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    assert lines[:4] == ["Maya Torres", "MY SERVICE",
                         "⏱ 3h 30m served elsewhere, 3h 30m of it confirmed by a supervisor", LIBRARY], lines
    assert re.fullmatch(r"🗓 \w{3}, \w{3} \d{1,2}, \d{4}", lines[4]), lines
    assert lines[5:7] == [SHELVED, "3h 30m of service"], lines
    assert lines[7].startswith("✓ Confirmed by Linda Diaz, Youth Services Librarian"), lines
    for word in ("Log hours", "Send the link", "Delete", "Print"):
        assert not any(word in ln for ln in lines), (word, lines)


PANTRY = "Westside Food Pantry"


def test_jess_logs_pantry_hours_linda_confirms_two_of_three_and_the_paper_holds(register, live_server, phone):
    """Human's walk as Jess, a student whose adviser counts hours, and Linda, the pantry's
    coordinator (12-20). Me says before any entry that hours served elsewhere go there too; a
    phone typed as bare digits reads as a phone; Linda confirms the hours she saw, two of the
    three Jess wrote; and the paper asks no signature under Linda's confirmation and points to
    no page for hours that are on none, until an event's hours are on it too."""
    from playwright.sync_api import expect

    jess, me = _phone_guest(phone)
    choose_name(phone, "Jess Ortiz")
    phone.goto("/#/me")
    expect(phone.locator("#view")).to_contain_text(
        "Your hours show here, on a record you can print, once you check in at an event or log hours "
        "you served elsewhere.")
    phone.get_by_role("link", name="＋ Log hours served elsewhere").click()
    phone.get_by_label("Where you served").fill(PANTRY)
    phone.get_by_label("What you did").fill("Sorted cans and stocked shelves")
    phone.get_by_label("Hours").fill("3")
    phone.get_by_label("Your supervisor there").fill("Linda Park")
    phone.get_by_label("Their email or phone").fill("5155550142")
    phone.get_by_role("button", name="Save, then send the link").click()
    text = phone.get_by_role("link", name="💬 Text it to 515-555-0142")
    expect(text).to_have_attribute("href", re.compile(r"^sms:5155550142\?"))
    link = phone.locator("#view input.link").input_value()

    with _chrome_page(live_server, "", viewport={"width": 390, "height": 844}, is_mobile=True,
                      has_touch=True) as linda:
        linda.goto("/#" + link.split("/#", 1)[1])
        hours = linda.get_by_label("Hours")
        expect(hours).to_have_value("3")
        hours.fill("2")
        linda.get_by_label("Your title").fill("Volunteer coordinator")
        linda.get_by_label("Your phone").fill("5155550142")
        linda.get_by_role("button", name="✓ Confirm these hours").click()
        # What went on the record, the two she typed, not the three Jess wrote above it.
        expect(linda.locator("#view")).to_contain_text("You confirmed 2h. Thank you, Linda Park.")

    phone.goto("/#/")
    phone.goto("/#/me")
    card = _service_card(phone)
    expect(card).to_contain_text("2h of service (logged as 3h)")
    expect(card).to_contain_text(
        f"✓ Confirmed by Linda Park, Volunteer coordinator, {PANTRY}, 515-555-0142, on ")

    def printed():
        phone.emulate_media(media="print")
        lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
        phone.emulate_media(media="screen")
        return lines

    # Hours served elsewhere alone: nothing left blank to sign, and no page that holds none of them.
    lines = printed()
    assert lines[-2].startswith("✓ Confirmed by Linda Park"), lines
    assert lines[-1].startswith("Active Impact · "), lines
    assert not any("to sign" in ln or "open to anyone" in ln for ln in lines), lines

    # An event of ours on it too: lines for its leader to sign, and her page for its hours,
    # which says those served elsewhere are not on it.
    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    _served(rosa, jess)
    phone.goto("/#/")
    phone.goto("/#/me")
    expect(phone.locator("#view .service .card")).to_have_count(2)
    lines = printed()
    assert not any("to sign" in ln for ln in lines), lines   # Rosa's event is verified: nothing to sign
    assert lines[2].startswith("⏱ 3h 2m served at events, 3h 2m of it verified by a leader's scan"), lines
    assert lines[3].startswith("⏱ 2h served elsewhere, 2h of it confirmed by a supervisor"), lines
    tail = lines[lines.index(next(ln for ln in lines if "page, open to anyone" in ln)):]
    assert re.fullmatch(rf"Jess Ortiz's page, open to anyone, with their hours served at events and verified: "
                        rf"127\.0\.0\.1:\d+/#/u/{me['id']}", tail[0]), tail
    assert tail[1] == ("Hours served elsewhere are on no page: whoever confirmed them is named above, "
                       "with their phone."), tail
