"""My service (G3): a volunteer's own record of where they served, on their Me page.

Ken needs his hours on record for his instructor: his name, and under it each event he
served at, with the project, the date and place, when he checked in and out, the hours,
the tokens, which leader's scan verified them and who led it, on one screen he can hold up,
screenshot or print. The hours and tokens are the
roster's and the wallet's own, read from the same participation row, never worked out a
second way. Who led it is the project's organizers, as its page names them.
"""
from __future__ import annotations

import re

from app import db
from tests.conftest import choose_name, leader_saw
from tests.test_plain_words import CLEANUP, _event_code_check_in, _phone_guest
from tests.test_rsvp import first_event, make_project

PAVILION = "Govalle Park pavilion"


def _served(rosa, ken, minutes=182, title=CLEANUP):
    """Rosa's event, Ken checked in there by its code ``minutes`` ago, then out himself.
    Rosa leads it and has scanned him (the sighting alone, her own check-in would be a
    row of hers), so his hours earn."""
    ev = first_event(make_project(rosa, title=title, location_text=PAVILION))
    _event_code_check_in(ken, ev)
    leader_saw(ev["id"], rosa.get("/api/me").json(), ken.get("/api/me").json())
    part = db.query_one(
        "UPDATE participations SET checked_in_at = now() - make_interval(mins => %s) "
        "WHERE event_id = %s RETURNING id", (minutes, ev["id"]))
    r = ken.post(f"/api/participations/{part['id']}/checkout")
    assert r.status_code == 200, r.text
    return ev


def test_my_participations_are_the_rosters_rows_and_the_wallets(register):
    rosa, rosa_me, _ = register("rosa", display_name="Rosa Delgado")
    ken, _k, _ = register("ken", display_name="Ken Okafor")
    june, june_me, _ = register("june", display_name="June Whitaker")
    ev = _served(rosa, ken)
    pid = db.query_one("SELECT project_id FROM events WHERE id = %s", (ev["id"],))["project_id"]
    assert rosa.post(f"/api/projects/{pid}/leaders", json={"email": "june@test.local"}).status_code == 201

    r = ken.get("/api/me/participations")
    assert r.status_code == 200, r.text
    [mine] = r.json()
    [row] = rosa.get(f"/api/events/{ev['id']}/roster").json()["participations"]
    [earned] = [e for e in ken.get("/api/tokens/ledger").json() if e["kind"] == "earn"]
    for k in ("id", "checked_in_at", "checked_out_at", "minutes", "tokens_awarded", "auto_checked_out"):
        assert mine[k] == row[k], k
    assert (mine["minutes"], mine["tokens_awarded"]) == (earned["minutes"], earned["amount"]) == (182, 3)
    assert mine["event"] == {"id": ev["id"], "project_id": pid, "project_title": CLEANUP,
                             "starts_at": ev["starts_at"], "location_text": PAVILION}
    assert mine["leaders"] == [{"id": rosa_me["id"], "display_name": "Rosa Delgado"},
                               {"id": june_me["id"], "display_name": "June Whitaker"}]

    # Still checked in somewhere else: listed first, nothing earned yet.
    planting = first_event(make_project(june, title="Shoal Creek planting"))
    _event_code_check_in(ken, planting)
    now, then = ken.get("/api/me/participations").json()
    assert (now["event"]["id"], now["checked_out_at"], now["minutes"], now["tokens_awarded"]) == (
        planting["id"], None, None, None)
    assert now["leaders"] == [{"id": june_me["id"], "display_name": "June Whitaker"}]
    assert then["id"] == mine["id"]

    # Only my own: Rosa served nowhere, and Ken's are not hers.
    assert rosa.get("/api/me/participations").json() == []


def _session(phone, token, user):
    """The phone signed in as this person, as the app keeps a session."""
    phone.evaluate("([t, u]) => { localStorage.setItem('ai_token', t);"
                   " localStorage.setItem('ai_user', JSON.stringify(u)); }", [token, user])


def _service_card(phone):
    """The first card under My service, whole once its rows have come."""
    card = phone.locator("#view .service .card").first
    card.wait_for()
    return card


def test_kens_me_has_his_name_and_under_it_each_event_he_served_at(register, phone):
    """As the roster and the wallet have it, to the minute; a guest's Me and an account's."""
    from playwright.sync_api import expect

    rosa, rosa_me, rosa_token = register("rosa", display_name="Rosa Delgado")
    ken, _ken_me = _phone_guest(phone)
    choose_name(phone, "Ken Okafor")
    # Before he has served anywhere, nothing of it.
    phone.goto("/#/me")
    expect(phone.locator("#view")).to_contain_text("My log")
    expect(phone.locator("#view")).not_to_contain_text("My service")
    ev = _served(rosa, ken)

    phone.goto("/#/")
    phone.goto("/#/me")
    root = phone.locator("#view > .stack")
    card = _service_card(phone)
    # Under his name: the card with his name, the account card (a guest's is kept on this
    # browser only), then his service, before anything else.
    expect(root.locator(":scope > :nth-child(1)")).to_contain_text("Ken Okafor")
    expect(root.locator(":scope > :nth-child(2)")).to_contain_text("Create an account to save your service")
    expect(root.locator(":scope > :nth-child(3)")).to_contain_text("My service")
    expect(phone.locator("#view")).to_contain_text("A time short, say after a late scan?")
    me_text = card.inner_text()
    assert CLEANUP in me_text, me_text
    assert "3h 2m of service · ＋3 🪙" in me_text, me_text
    assert "Organized by Rosa Delgado" in me_text, me_text
    got = re.search(r"Checked in (.+?), checked out (.+)", me_text)
    assert got, me_text
    t_in, t_out = got[1].strip(), got[2].strip()
    assert card.get_by_role("link", name=CLEANUP).get_attribute("href") == f"#/events/{ev['id']}"

    # The wallet's row for that check-in: the same time served, earned at the time he checked out.
    phone.goto("/#/wallet")
    wallet = phone.locator("#view .card", has_text="Earned")
    expect(wallet).to_contain_text("3h 2m of service")
    expect(wallet).to_contain_text("+3 🪙")
    assert t_out in wallet.inner_text(), (t_out, wallet.inner_text())

    # Rosa's roster row for him: the same check-in and check-out, to the minute.
    _session(phone, rosa_token, rosa_me)
    phone.goto(f"/#/events/{ev['id']}/lead")
    roster = phone.locator("#view .card", has_text="Agreed to waiver")
    expect(roster).to_contain_text("Ken Okafor")
    roster_text = roster.inner_text()
    assert re.search(rf"checked in [^\n]*{re.escape(t_in)}", roster_text), (t_in, roster_text)
    assert re.search(rf"Checked out [^\n]*{re.escape(t_out)} · 3h 2m · ＋3 🪙", roster_text), (t_out, roster_text)

    # His account, made from that guest: the same, under his name.
    r = ken.post("/api/auth/convert", json={"email": "ken@test.local", "password": "longhorns23"})
    assert r.status_code == 200, r.text
    _session(phone, r.json()["token"], r.json()["user"])
    phone.goto("/#/")
    phone.goto("/#/me")
    expect(root.locator(":scope > :nth-child(1)")).to_contain_text("ken@test.local")
    expect(root.locator(":scope > :nth-child(2)")).to_contain_text("My service")
    assert _service_card(phone).inner_text() == me_text


def test_each_event_on_the_record_says_where_it_was_and_who_verified_its_hours(register, phone):
    """What makes the record worth more than a paper log: whoever reads
    Ken's printout sees where each event was and which leader's scan verified his hours there,
    or that none has yet. A leader's own hours are verified by her scans of the people there
    (serializers.BACKED), and her record says so."""
    from playwright.sync_api import expect

    rosa, rosa_me, rosa_token = register("rosa", display_name="Rosa Delgado")
    june, _june_me, _ = register("june", display_name="June Whitaker")
    ken, _ken_me = _phone_guest(phone)
    ev = _served(rosa, ken)                    # Rosa scanned him there
    _event_code_check_in(rosa, ev)             # and was there herself
    planting = first_event(make_project(june, title="Shoal Creek planting",
                                        location_text="Shoal Creek trailhead"))
    _event_code_check_in(ken, planting)        # where no leader has scanned him

    now, then = ken.get("/api/me/participations").json()
    who = lambda row: row["verified_by"] and {k: row["verified_by"][k] for k in ("id", "display_name")}
    assert (then["event"]["location_text"], who(then)) == (
        PAVILION, {"id": rosa_me["id"], "display_name": "Rosa Delgado"})
    assert (now["event"]["location_text"], now["verified_by"]) == ("Shoal Creek trailhead", None)
    [hers] = rosa.get("/api/me/participations").json()
    assert who(hers) == {"id": rosa_me["id"], "display_name": "Rosa Delgado"}

    phone.goto("/#/me")
    cards = phone.locator("#view .service .card")
    expect(cards).to_have_count(2)
    expect(cards.nth(0)).to_contain_text("📍 Shoal Creek trailhead")
    expect(cards.nth(0)).to_contain_text("Not yet verified by a leader's scan")
    expect(cards.nth(1)).to_contain_text(f"📍 {PAVILION}")
    expect(cards.nth(1)).to_contain_text("✓ Verified by Rosa Delgado's scan at ")

    _session(phone, rosa_token, rosa_me)
    phone.goto("/#/")
    phone.goto("/#/me")
    expect(_service_card(phone)).to_contain_text("✓ Verified as a leader there, by scanning a volunteer at ")


def test_twice_at_one_event_is_one_event_with_each_check_in(register, phone):
    """In, out, back in, out again: one card for the event, each check-in on it, oldest first."""
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, _me = _phone_guest(phone)
    ev = _served(rosa, ken, minutes=200)
    db.query("UPDATE participations SET checked_in_at = checked_in_at - interval '2 hours', "
             "checked_out_at = checked_out_at - interval '2 hours' WHERE event_id = %s", (ev["id"],))
    _event_code_check_in(ken, ev)
    second = db.query_one(
        "UPDATE participations SET checked_in_at = now() - interval '60 minutes' "
        "WHERE event_id = %s AND checked_out_at IS NULL RETURNING id", (ev["id"],))
    assert ken.post(f"/api/participations/{second['id']}/checkout").status_code == 200

    phone.goto("/#/me")
    cards = phone.locator("#view .service .card")
    expect(cards).to_have_count(1)
    text = cards.first.inner_text()
    assert text.count(CLEANUP) == 1 and text.count("Organized by Rosa Delgado") == 1, text
    assert text.count("Checked in") == 2, text
    first, then = text.index("3h 20m of service · ＋3 🪙"), text.index("1h of service · ＋1 🪙")
    assert first < then, text


def _many(user_id, leader_id, n):
    """``n`` check-ins of the user's, each at an event of its own project, all checked out."""
    db.query(
        "WITH p AS (INSERT INTO projects(owner_id, title) "
        "  SELECT %(l)s, 'Project ' || g FROM generate_series(1, %(n)s) g RETURNING id), "
        "pl AS (INSERT INTO project_leaders(project_id, user_id) SELECT id, %(l)s FROM p), "
        "w AS (INSERT INTO waivers(project_id, version, text) SELECT id, 1, 'w' FROM p RETURNING id, project_id), "
        "e AS (INSERT INTO events(project_id, starts_at, expected_minutes, location_text, checkin_code) "
        "  SELECT id, now() - make_interval(days => id::int), 120, 'Somewhere', 'code' || id FROM p "
        "  RETURNING id, project_id, starts_at) "
        "INSERT INTO participations(event_id, user_id, waiver_id, checked_in_at, checked_out_at, "
        "  minutes, tokens_awarded) "
        "SELECT e.id, %(u)s, w.id, e.starts_at, e.starts_at + interval '2 hours', 120, 2 "
        "FROM e JOIN w ON w.project_id = e.project_id",
        {"u": user_id, "l": leader_id, "n": n},
    )


def test_two_hundred_check_ins(register, phone, monkeypatch):
    """The queries do not grow with them, and Me shows the newest few above the rest of Me."""
    from playwright.sync_api import expect

    _rosa, rosa_me, _ = register("rosa", display_name="Rosa Delgado")
    june, june_me, _ = register("june", display_name="June Whitaker")
    ken, ken_me = _phone_guest(phone)
    _many(june_me["id"], rosa_me["id"], 1)
    _many(ken_me["id"], rosa_me["id"], 200)

    calls = []
    real = db.query
    monkeypatch.setattr(db, "query", lambda *a, **k: calls.append(a[0]) or real(*a, **k))

    def count(client):
        calls.clear()
        r = client.get("/api/me/participations")
        assert r.status_code == 200, r.text
        return len(r.json()), len(calls)

    (one, one_calls), (many, many_calls) = count(june), count(ken)
    assert (one, many) == (1, 200)
    assert many_calls == one_calls, (one_calls, many_calls)
    monkeypatch.undo()

    phone.goto("/#/me")
    cards = phone.locator("#view .service .card:visible")
    expect(cards).to_have_count(3)
    more = phone.get_by_role("button", name="Show all 200")
    expect(more).to_be_visible()
    more.click()
    expect(cards).to_have_count(200)
    expect(more).to_have_count(0)


# ---- what an adviser or a court clerk checks ------------

def test_each_verified_line_says_when_the_scan_was_and_who_organized_it(register, phone):
    """Who confirmed the hours, how, and when: the leader's scan and its time, beside the
    leader's name, as an adviser checks a line ("like 12 hours on a school day"); and who
    organized it, the court log's agency, by the name the project's page gives them."""
    from playwright.sync_api import expect

    rosa, rosa_me, rosa_token = register("rosa", display_name="Rosa Delgado")
    ken, _ken_me = _phone_guest(phone)
    ev = _served(rosa, ken)
    _event_code_check_in(rosa, ev)
    seen = db.query_one("SELECT created_at FROM attestations WHERE event_id = %s", (ev["id"],))["created_at"]

    [mine] = ken.get("/api/me/participations").json()
    assert mine["verified_by"]["id"] == rosa_me["id"]
    from datetime import datetime
    assert datetime.fromisoformat(mine["verified_by"]["at"]) == seen
    [hers] = rosa.get("/api/me/participations").json()
    assert datetime.fromisoformat(hers["verified_by"]["at"]) == seen   # her own scan of Ken

    phone.goto("/#/me")
    card = _service_card(phone)
    expect(card).to_contain_text("Organized by Rosa Delgado")
    expect(card).not_to_contain_text("Led by")
    when = phone.evaluate("(iso) => new Date(iso).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})",
                          mine["verified_by"]["at"])
    assert re.search(rf"✓ Verified by Rosa Delgado's scan at [^\n]*{re.escape(when)}", card.inner_text()), card.inner_text()

    _session(phone, rosa_token, rosa_me)
    phone.goto("/#/")
    phone.goto("/#/me")
    assert re.search(rf"✓ Verified as a leader there, by scanning a volunteer at [^\n]*{re.escape(when)}",
                     _service_card(phone).inner_text())


def test_a_sample_record_before_any_hours(phone):
    """A student asks her adviser, and a person their court clerk, before logging an hour:
    the home's "a record they can print" and Me with no hours lead to a sample of it, drawn
    by My service's own cards from made-up rows, said to be a sample on the screen and on
    the paper, and asking the server for no one's hours."""
    from playwright.sync_api import expect

    asked = []
    phone.on("request", lambda r: asked.append(r.url))
    phone.goto("/")
    phone.locator(".empty").get_by_role("link", name="See a sample record").click()
    expect(phone.locator("#view")).to_contain_text("A sample record")
    assert phone.evaluate("location.hash") == "#/me/sample"
    cards = phone.locator("#view .service .card")
    expect(cards).to_have_count(3)   # the two events, and between them hours served elsewhere
    newer, older = cards.nth(0).inner_text(), cards.nth(2).inner_text()
    assert "✓ Confirmed by Linda Diaz, Youth Services Librarian" in cards.nth(1).inner_text()
    assert "Not yet verified by a leader's scan" in newer, newer
    assert "🪙 wait" not in newer and "scan your code" not in newer.replace("by scanning your code", ""), newer
    assert "1h of service" in newer and "＋" not in newer, newer
    assert re.search(r"✓ Verified by \w+ \w+'s scan at \d{1,2}:\d\d", older), older
    assert "2h of service · ＋2 🪙" in older, older
    assert "Organized by" in newer and "Organized by" in older
    assert not any("/me/participations" in u for u in asked), asked

    # Whoever must accept the hours reads it here too: the app does not check who confirms.
    expect(phone.locator("#view")).to_contain_text("Active Impact does not check who confirms")

    phone.emulate_media(media="print")
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    assert lines[0] == "A sample record", lines
    assert "made-up" in lines[1], lines
    phone.emulate_media(media="screen")

    # Me with no hours yet: the same way to it.
    phone.goto("/#/me")
    link = phone.locator("#view").get_by_role("link", name="See a sample record")
    expect(link).to_be_visible()
    expect(phone.locator("#view")).not_to_contain_text("My service")


# ---- what Maya and her adviser still met ---------------

def _unverified(leader, person, minutes, title="Shoal Creek planting", days_ago=0):
    """The leader's event, the person checked in there by its code ``minutes`` before its
    check-out, no leader's scan; the event and all of it moved ``days_ago`` back."""
    ev = first_event(make_project(leader, title=title, location_text="Shoal Creek trailhead"))
    _event_code_check_in(person, ev)
    part = db.query_one(
        "UPDATE participations SET checked_in_at = now() - make_interval(mins => %s) "
        "WHERE event_id = %s RETURNING id", (minutes, ev["id"]))
    assert person.post(f"/api/participations/{part['id']}/checkout").status_code == 200
    db.query("UPDATE events SET starts_at = starts_at - make_interval(days => %s) WHERE id = %s",
             (days_ago, ev["id"]))
    db.query("UPDATE participations SET checked_in_at = checked_in_at - make_interval(days => %s), "
             "checked_out_at = checked_out_at - make_interval(days => %s) WHERE event_id = %s",
             (days_ago, days_ago, ev["id"]))
    return ev


def test_her_page_says_how_much_of_her_time_a_leaders_scan_verified(register, phone):
    """The adviser types the printout's address to check its total, and counts only hours a
    leader verified: the page says them beside all served, so the two match."""
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    june, _j, _ = register("june", display_name="June Whitaker")
    ken, ken_me = _phone_guest(phone)
    _served(rosa, ken)                       # 3h 2m, Rosa's scan
    _unverified(june, ken, 60)               # 1h, no leader's scan

    prof = june.get(f"/api/users/{ken_me['id']}").json()
    assert (prof["minutes_volunteered"], prof["minutes_verified"]) == (242, 182), prof
    assert register("nobody")[0].get(f"/api/users/{ken_me['id']}").json()["minutes_verified"] == 182

    phone.goto(f"/#/u/{ken_me['id']}")
    expect(phone.locator("#view")).to_contain_text("⏱ 4h 2m served at events, 3h 2m of it verified by a leader's scan")


def test_a_stranger_reads_her_hours_and_projects_on_her_page_and_no_tokens(register, phone, live_server):
    """Her honor society's adviser opens her link signed out: a chapter
    counts no service paid for in money or goods, so another person's view of her page says
    her hours and projects, not the tokens she earned nor how they are earned. Her own keeps both."""
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, ken_me = _phone_guest(phone)
    _served(rosa, ken)                       # 3h 2m, Rosa's scan: 3 tokens
    phone.goto(f"/#/u/{ken_me['id']}")
    expect(phone.locator("#view")).to_contain_text("🪙 3 earned")
    expect(phone.locator("#view")).to_contain_text("Each check-in earns 1 🪙 an hour")

    for size in ({"width": 390, "height": 844}, {"width": 1280, "height": 720}):
        adviser = phone.context.browser.new_context(base_url=live_server, viewport=size)
        page = adviser.new_page()
        page.set_default_timeout(10_000)
        page.goto(f"/#/u/{ken_me['id']}")
        view = page.locator("#view")
        expect(view).to_contain_text("⏱ 3h 2m served at events, 3h 2m of it verified by a leader's scan · 📋 1 project")
        expect(view).not_to_contain_text("🪙")
        expect(view).not_to_contain_text("earn")
        expect(page.get_by_role("button", name="Tip tokens")).to_be_visible()
        # The adviser did not choose us: who is asking, and whom to write to, at the foot.
        expect(view.get_by_role("link", name="hello@sidekick.center")).to_be_visible()
        adviser.close()


def test_an_unverified_line_says_a_leader_can_still_verify_it_by_her_code_on_its_page(register, phone):
    """Food drive ended two days ago, her 25 minutes there hold no tokens, and no leader
    scanned her. A leader of it can still verify them by scanning her code (scan.py
    _back_after): her record says so with a way to the event, whose page shows her code
    for it; on paper the line is only that it is not yet verified."""
    from playwright.sync_api import expect

    june, _j, _ = register("june", display_name="June Whitaker")
    ken, ken_me = _phone_guest(phone)
    ev = _unverified(june, ken, 25, title="Food drive sorting", days_ago=2)
    [mine] = ken.get("/api/me/participations").json()
    assert (mine["tokens_held"], mine["verified_by"]) == (0, None)

    phone.goto("/#/me")
    card = _service_card(phone)
    expect(card).to_contain_text("Not yet verified by a leader's scan. A leader of it can still verify "
                                 "these hours by scanning your code, on its page.")
    phone.emulate_media(media="print")
    text = card.inner_text()
    assert "Not yet verified by a leader's scan" in text and "can still" not in text, text
    phone.emulate_media(media="screen")

    card.get_by_role("link", name="its page").click()
    assert phone.evaluate("location.hash") == f"#/events/{ev['id']}"
    code = phone.locator("#view details").filter(has_text="Show my code")
    expect(code.locator("summary")).to_contain_text("Your hours here are not yet verified.")
    code.locator("summary").click()
    expect(code).to_contain_text("Hold this up for a leader of this event: their scan verifies your hours.")
    expect(code).not_to_contain_text("tokens")      # her 25 minutes hold none

    # And a leader's scan of it does.
    qr = ken.get("/api/me").json()["qr_token"]
    assert june.post(f"/api/scan/{qr}/{ev['id']}/confirm").status_code == 201
    [mine] = ken.get("/api/me/participations").json()
    assert mine["verified_by"]["display_name"] == "June Whitaker"
    phone.reload()
    expect(phone.locator("#view")).not_to_contain_text("Show my code")


def test_a_persons_activity_says_what_they_did_with_its_day_once(register, phone):
    """On anyone's page a stranger reads a check-in as its verb says, with no "📍 here" pill
    that tells them nothing, and an event a week back says its day once."""
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, ken_me = _phone_guest(phone)
    ev = _served(rosa, ken)
    starts_at = db.query_one("UPDATE events SET starts_at = starts_at - interval '8 days' WHERE id = %s "
                             "RETURNING starts_at", (ev["id"],))["starts_at"].isoformat()
    db.query("UPDATE activities SET created_at = created_at - interval '8 days' WHERE event_id = %s", (ev["id"],))

    phone.goto(f"/#/u/{ken_me['id']}")
    line = phone.locator("#view article.activity").filter(has_text="checked in at")
    expect(line).to_have_count(1)
    day = phone.evaluate("(iso) => new Intl.DateTimeFormat([], {weekday: 'short', year: 'numeric', "
                         "month: 'short', day: 'numeric'}).format(new Date(iso))", starts_at)
    text = line.inner_text()
    assert text.count(day) == 1 and "📍" not in text, text


def test_the_paper_totals_the_hours_and_has_a_line_to_sign_under_each_unverified_event(register, phone):
    """Maya's adviser reads the paper: the hours served in all and of them verified at the top,
    a line for a leader of each event not yet verified to sign for it (her form has one for
    each activity), none under the verified one, and no instruction to Maya with a coin on it."""
    from playwright.sync_api import expect

    june, _j, _ = register("june", display_name="June Whitaker")
    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ken, _k = _phone_guest(phone)
    choose_name(phone, "Ken Okafor")
    _served(rosa, ken, minutes=60, title="Garden day")                      # verified, 1h
    _unverified(june, ken, 60, title="Food drive sorting", days_ago=1)       # 1h, no scan
    _unverified(rosa, ken, 30, title="Tool library shift", days_ago=2)       # 30m, no scan
    phone.goto("/#/")
    phone.goto("/#/me")
    expect(phone.locator("#view .service .card:visible")).to_have_count(3)

    phone.emulate_media(media="print")
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    phone.emulate_media(media="screen")
    assert lines[:3] == ["Ken Okafor", "MY SERVICE", "⏱ 2h 30m served, 1h of it verified by a leader's scan"], lines
    signs = [ln for ln in lines if "to sign" in ln]
    assert signs == ["For a leader of Food drive sorting (June Whitaker) to sign:",
                     "For a leader of Tool library shift (Rosa Delgado) to sign:"], signs
    assert not any("🪙 wait" in ln or "wait for a leader" in ln for ln in lines), lines
    # The verified event's hours alone: the adviser does not know the coin.
    assert "1h of service" in lines and not any("🪙" in ln for ln in lines), lines
    for title in ("Food drive sorting", "Tool library shift"):          # the block is inside its card
        card = phone.locator("#view .service .card", has_text=title)
        assert card.locator(".signed-by").count() == 1
    assert phone.locator("#view .service .card", has_text="Garden day").locator(".signed-by").count() == 0

    # The screen has the total, and none of the blocks.
    expect(phone.locator("#view .service")).to_contain_text("⏱ 2h 30m served, 1h of it verified by a leader's scan")
    expect(phone.locator("#view .signed-by:visible")).to_have_count(0)
    expect(phone.locator("#view .service .card", has_text="Garden day")).to_contain_text("1h of service · ＋1 🪙")
