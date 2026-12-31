"""Hours served anywhere, confirmed by the supervisor's tap.

Maya must prove 20 hours to her honor society; 14 of them she served at the city library,
which no app lists. She logs them on My service, with the day, the hours, what she did and
who supervised her, and sends that person the link. Linda, the youth librarian, opens it,
needing no account, and taps to confirm, giving her name, title, organization and phone;
the line on Maya's record then shows them, for the adviser to check with a call. Tokens
stay a leader's scan at an event (serializers.BACKED): logged hours earn none, and they are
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
    """Maya wrote 3h for 2h, and Linda's only answers were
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
    # What a student from a search reads first: her hours, not coins or events she has not met.
    expect(phone.locator("#view")).to_contain_text("Log your service hours")
    expect(phone.locator("#view")).to_contain_text("for whoever must accept them, and are on no public page")
    expect(phone.locator("#view")).not_to_contain_text("🪙 (")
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
        # They did not choose us: what to do if it is wrong, and who is asking, at the foot.
        foot = linda.locator("#view > .stack > :last-child")
        expect(foot).to_contain_text("Not right? Tell Maya Torres.")
        expect(foot.get_by_role("link", name="hello@sidekick.center")).to_be_visible()
        linda.get_by_label("Your title").fill("Youth Services Librarian")
        linda.get_by_label("Your phone").fill("801-555-0134")
        linda.get_by_role("button", name="✓ Confirm these hours").click()
        expect(view).to_contain_text("You confirmed 3h 30m. Thank you, Linda Diaz.")
        # Met the app: what it would do for the library's own next shift, what that costs and who sees it.
        expect(view).to_contain_text("Do volunteers help you often? Post your next shift or service day, "
                                     "free and with no account")
        expect(view).to_contain_text("Anyone can see what you post.")
        expect(linda.get_by_role("link", name="Post a shift or service day")).to_have_attribute(
            "href", "#/projects/new")
        expect(foot).to_contain_text("Not right? Tell Maya Torres.")  # still under it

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
    # A school's form wants a drawn signature, which her tap is not: lines to sign under it.
    assert lines[8] == f"For Linda Diaz at {LIBRARY} to sign:", lines
    for word in ("Log hours", "Send the link", "Delete", "Print"):
        assert not any(word in ln for ln in lines), (word, lines)


PANTRY = "Westside Food Pantry"


def test_jess_logs_pantry_hours_linda_confirms_two_of_three_and_the_paper_holds(register, live_server, phone):
    """Jess, a student whose adviser counts hours, and Linda, the pantry's
    coordinator. Me says before any entry that hours served elsewhere go there too; a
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

    def printed():
        phone.emulate_media(media="print")
        lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
        phone.emulate_media(media="screen")
        return lines

    # A school that wants a signature has where to get one, before any tap too.
    sign = f"For Linda Park at {PANTRY} to sign:"
    phone.goto("/#/me")
    expect(phone.locator("#view .service .card")).to_have_count(1)
    lines = printed()
    assert lines[lines.index("Not yet confirmed by Linda Park") + 1] == sign, lines
    expect(phone.locator("#view .signed-by:visible")).to_have_count(0)   # the paper's alone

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

    # Hours served elsewhere alone: lines for Linda to sign under her tap, which draws no
    # signature, and no page that holds none of them. The app cannot know that whoever opened
    # the link is Linda, and says so under her.
    lines = printed()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("✓ Confirmed by Linda Park"))
    assert lines[at + 1] == sign, lines
    assert lines[-2] == ("Active Impact does not check who confirms hours served elsewhere: "
                         "their name and phone are above, to call."), lines
    assert lines[-1].startswith("Active Impact · "), lines
    assert not any("open to anyone" in ln or "served in all" in ln for ln in lines), lines

    # An event of ours on it too: lines for its leader to sign, and her page for its hours,
    # which says those served elsewhere are not on it.
    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    _served(rosa, jess)
    phone.goto("/#/")
    phone.goto("/#/me")
    expect(phone.locator("#view .service .card")).to_have_count(2)
    lines = printed()
    assert [ln for ln in lines if "to sign" in ln] == [sign], lines   # Rosa's event is verified
    # Served both ways, the one total first: the number a school's form counts.
    assert lines[2] == "⏱ 5h 2m served in all", lines
    assert lines[3].startswith("⏱ 3h 2m served at events, 3h 2m of it verified by a leader's scan"), lines
    assert lines[4].startswith("⏱ 2h served elsewhere, 2h of it confirmed by a supervisor"), lines
    tail = lines[lines.index(next(ln for ln in lines if "page, open to anyone" in ln)):]
    assert re.fullmatch(rf"Jess Ortiz's page, open to anyone, with their hours served at events and verified: "
                        rf"127\.0\.0\.1:\d+/#/u/{me['id']}", tail[0]), tail
    assert tail[1] == ("Hours served elsewhere are on no page. Active Impact does not check who "
                       "confirms them: their name and phone are above, to call."), tail


# ---- what students who must prove hours complain of (a junior with NHS hours):
# ---- confirmed on the spot, room for a reflection, and told when it is confirmed

REFLECTION = "I learned how much a pantry runs on people who show up every week."


def test_on_the_spot_she_needs_no_contact_and_her_code_is_the_link(register):
    """Kenzie stands beside whoever is on shift, whose number she does not have: she logs with
    none, and her phone shows a code that their phone's camera opens as the link."""
    from app import scan

    kenzie, _me, _ = register("kenzie", display_name="Kenzie Hale")
    for none in ({"supervisor_contact": None}, {"supervisor_contact": "  "}):
        r = _logged(kenzie, **none)
        assert r.status_code == 201, (none, r.text)
        assert r.json()["supervisor_contact"] is None
    bare = {"served_on": date.today().isoformat(), "minutes": 120, "organization": PANTRY,
            "what": "Stocked shelves", "supervisor": "Dana Cole"}
    assert kenzie.post("/api/hours", json=bare).json()["supervisor_contact"] is None

    entry = kenzie.get("/api/me/hours").json()[0]
    code = kenzie.get(f"/api/hours/{entry['id']}/qr.svg")
    assert code.status_code == 200 and code.headers["content-type"].startswith("image/svg+xml")
    assert code.content == scan.qr_svg(f"http://testserver/#/confirm/{entry['confirm_token']}").body
    other, _o, _ = register("other")
    assert other.get(f"/api/hours/{entry['id']}/qr.svg").status_code == 404


def test_a_reflection_goes_on_her_record_and_not_to_her_supervisor(register):
    """Some schools take hours only with a reflection (x2VOL's reviews): an optional one, kept
    as she wrote it, hers alone; the supervisor confirms the hours."""
    maya, _me, _ = register("maya", display_name="Maya Torres")
    entry = _logged(maya, reflection=REFLECTION).json()
    assert entry["reflection"] == REFLECTION
    assert _logged(maya).json()["reflection"] is None
    assert _logged(maya, reflection=" \n ").json()["reflection"] is None
    assert _logged(maya, reflection="x" * 2001).status_code == 422
    assert "reflection" not in TestClient(app).get(f"/api/hours/confirm/{entry['confirm_token']}").json()


def test_her_bell_and_her_phone_say_when_linda_confirms(register, monkeypatch):
    """Without it a student with a deadline opens Me every day to check (r/tjhsst)."""
    from app import push

    sent = []
    monkeypatch.setattr(push, "send_to", lambda uid, payload: sent.append((uid, payload)))
    maya, maya_me, _ = register("maya", display_name="Maya Torres")
    entry = _logged(maya).json()
    assert maya.get("/api/notifications").json() == {"unread": 0, "items": []}

    linda = TestClient(app)
    linda.post(f"/api/hours/confirm/{entry['confirm_token']}", json={**LINDA, "minutes": 150})
    bell = maya.get("/api/notifications").json()
    assert bell["unread"] == 1
    [item] = bell["items"]
    assert item["kind"] == "confirmed" and item["created_at"]
    assert item["actor"] == {"id": None, "display_name": "Linda Diaz", "is_guest": True}
    assert item["hours"] == {"id": entry["id"], "organization": LIBRARY, "minutes": 150}
    assert sent == [(maya_me["id"], {"title": "Linda Diaz",
                                     "body": f"confirmed your hours at {LIBRARY}", "url": "#/me"})]
    assert maya.post("/api/notifications/seen").status_code == 200
    assert maya.get("/api/notifications").json()["unread"] == 0
    # Taken back, it is gone from her bell too.
    assert maya.delete(f"/api/hours/{entry['id']}").status_code == 204
    assert maya.get("/api/notifications").json()["items"] == []


def test_kenzie_confirmed_on_the_spot_her_bell_rings_and_her_reflection_prints(live_server, phone):
    """Sunday at the pantry: Kenzie logs her hours with a reflection and no contact, shows Dana
    the code on her phone, Dana's phone opens it and confirms, and Kenzie's own page, open all
    along, rings its bell; her record prints the reflection under what she did."""
    from playwright.sync_api import expect

    _phone_guest(phone)
    choose_name(phone, "Kenzie Hale")
    phone.goto("/#/hours/new")
    phone.get_by_label("Where you served").fill(PANTRY)
    phone.get_by_label("What you did").fill("Sorted cans and stocked shelves")
    phone.get_by_label("Reflection").fill(REFLECTION)
    phone.get_by_label("Hours").fill("2")
    phone.get_by_label("Your supervisor there").fill("Dana Cole")
    # Her contact blank, as Dana is beside her: the button says the code.
    contact = phone.get_by_label("Their email or phone")
    contact.fill("dana@")
    expect(phone.get_by_role("button", name="Save, then send the link")).to_be_visible()
    contact.fill("")
    phone.get_by_role("button", name="Save, then show the code").click()

    expect(phone).to_have_url(re.compile(r"#/hours/\d+$"))
    view = phone.locator("#view")
    expect(view).to_contain_text("With Dana Cole now? Show them a code")
    expect(view).to_contain_text("They scan it with their phone's camera and confirm there, with no account.")
    code = phone.get_by_role("img", name="The code that opens the link")
    expect(code).to_be_visible()
    expect(code).to_have_attribute("src", re.compile(r"^blob:"))
    expect(phone.get_by_role("link", name=re.compile("Email it|Text it"))).to_have_count(0)
    link = phone.locator("#view input.link").input_value()

    # What the code says, opened on Dana's phone (the camera's part is the phone's own).
    with _chrome_page(live_server, "", viewport={"width": 390, "height": 844}, is_mobile=True,
                      has_touch=True) as dana:
        dana.goto("/#" + link.split("/#", 1)[1])
        dana.get_by_label("Your title").fill("Shift lead")
        expect(dana.locator("#view")).to_contain_text(  # why a student's app asks her number
            "Needed, so the school can check these hours with you. A work or front desk number is fine.")
        dana.get_by_label("Your phone").fill("5155550177")
        dana.get_by_role("button", name="✓ Confirm these hours").click()
        expect(dana.locator("#view")).to_contain_text("You confirmed 2h. Thank you, Dana Cole.")

    bell = phone.locator("#bell")
    expect(bell).to_have_attribute("data-count", "1")
    bell.click()
    expect(view).to_contain_text(f"Dana Cole confirmed 2h of your service at {PANTRY}")
    view.get_by_role("link", name=PANTRY).click()
    expect(phone).to_have_url(re.compile(r"#/me$"))
    card = _service_card(phone)
    expect(card).to_contain_text("✓ Confirmed by Dana Cole, Shift lead")

    phone.emulate_media(media="print")
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    at = lines.index("Sorted cans and stocked shelves")
    assert lines[at + 1] == "Reflection: " + REFLECTION, lines


def test_a_confirmed_shift_has_a_way_off_her_record_that_asks_once(live_server, phone):
    """Priya, a student who wants out: a confirmed library shift had no
    button at all, so a wrong or unwanted one printed for good."""
    from playwright.sync_api import expect

    maya, _me = _phone_guest(phone)
    entry = _logged(maya).json()
    assert TestClient(app).post(f"/api/hours/confirm/{entry['confirm_token']}", json=LINDA).status_code == 200
    phone.goto("/#/me")
    card = _service_card(phone)
    expect(card).to_contain_text("✓ Confirmed by Linda Diaz")

    asked = []
    phone.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    card.get_by_role("button", name="Delete").click()
    assert asked == ["Delete these hours? Linda Diaz's confirmation goes with them."]
    assert len(maya.get("/api/me/hours").json()) == 1

    phone.once("dialog", lambda d: d.accept())
    card.get_by_role("button", name="Delete").click()
    expect(phone.locator("#view")).to_contain_text("Your hours show here")
    assert maya.get("/api/me/hours").json() == []


def test_a_weekly_shift_is_logged_again_with_only_the_date_and_hours(live_server, phone):
    """A student with a signed paper log: every entry was typed from a
    blank form, a weekly library volunteer retyping the library, the work and the librarian for
    each date, and nothing said the paper signature does not carry over until the record printed
    "Not yet confirmed"."""
    from playwright.sync_api import expect

    signed = ("Already signed on paper? Keep that sheet for your school. Here, hours read "
              "confirmed once your supervisor taps Confirm on their phone.")
    maya, _me = _phone_guest(phone)
    choose_name(phone, "Maya Torres")
    phone.goto("/community-service-hours/")
    expect(phone.locator("body")).to_contain_text(signed)
    phone.get_by_role("link", name="Log hours").click()
    expect(phone.locator("#view")).to_contain_text(signed)

    phone.get_by_label("Where you served").fill(LIBRARY)
    phone.get_by_label("What you did").fill(SHELVED)
    phone.get_by_label("Reflection").fill(REFLECTION)
    phone.get_by_label("Date").fill((date.today() - timedelta(days=7)).isoformat())
    phone.get_by_label("Hours").fill("3")
    phone.get_by_label("Your supervisor there").fill("Linda Diaz")
    phone.get_by_label("Their email or phone").fill("ldiaz@slcpl.org")
    phone.get_by_role("button", name="Save, then send the link").click()
    expect(phone).to_have_url(re.compile(r"#/hours/\d+$"))

    def again_form():
        """Who and where as the last one; the date today's, and the hours and reflection, each
        shift's own, left to type."""
        expect(phone).to_have_url(re.compile(r"#/hours/new/\d+$"))
        for label, value in (("Where you served", LIBRARY), ("What you did", SHELVED),
                             ("Your supervisor there", "Linda Diaz"),
                             ("Their email or phone", "ldiaz@slcpl.org"), ("Reflection", ""),
                             ("Hours", ""), ("Date", date.today().isoformat())):
            expect(phone.get_by_label(label)).to_have_value(value)
        expect(phone.get_by_role("button", name="Save, then send the link")).to_be_visible()

    phone.get_by_role("link", name="Log another shift").click()
    again_form()
    phone.get_by_label("Hours").fill("2")
    phone.get_by_role("button", name="Save, then send the link").click()
    expect(phone).to_have_url(re.compile(r"#/hours/\d+$"))
    both = maya.get("/api/me/hours").json()
    assert [(h["minutes"], h["organization"], h["what"], h["supervisor"], h["supervisor_contact"],
             h["reflection"]) for h in both] == [
        (120, LIBRARY, SHELVED, "Linda Diaz", "ldiaz@slcpl.org", None),
        (180, LIBRARY, SHELVED, "Linda Diaz", "ldiaz@slcpl.org", REFLECTION)]

    # A week on, from the record: each entry offers the same, and none of it prints.
    phone.goto("/#/me")
    cards = phone.locator("#view .service .card")
    expect(cards).to_have_count(2)
    cards.nth(1).get_by_role("link", name="Log another shift").click()
    expect(phone).to_have_url(re.compile(rf"#/hours/new/{both[1]['id']}$"))
    again_form()
    phone.goto("/#/me")
    expect(cards).to_have_count(2)
    phone.emulate_media(media="print")
    assert "another shift" not in phone.locator("body").inner_text()


def test_my_own_page_says_why_hours_served_elsewhere_are_not_on_it(register, phone):
    """MLK Day run (12-24): Amara had logged 6h elsewhere, and her own page told her she had
    not logged anything."""
    from playwright.sync_api import expect

    client, me = _phone_guest(phone)
    choose_name(phone, "Amara Okonkwo")
    assert _logged(client).status_code == 201
    phone.goto(f"/#/u/{me['id']}")
    view = phone.locator("#view")
    expect(view).to_contain_text(
        "No posts, sign-ups or check-ins yet. Hours logged for service elsewhere are only on "
        "your record, in Me.")
    expect(view).not_to_contain_text("You haven't logged")
