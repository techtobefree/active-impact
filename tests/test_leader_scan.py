"""Tokens need a leader's scan (the founder, 2026-12-14: "Yes, require a leader's scan for tokens.").

A check-in by the button or the event's code is attendance, and its tokens wait until a
leader of the event scans that person (tokens.BACKED). Check-out works the hours out as
ever; unbacked, it holds the tokens on the participation (tokens_held) and mints none, and a
leader's scan later releases them, once.
"""
from __future__ import annotations

from app import db, tokens
from tests.conftest import check_in, leader_scans
from tests.test_rsvp import first_event, make_project


def _setup(register, expected_minutes=120):
    rosa, _r, _ = register("rosa")           # the organizer
    ev = first_event(make_project(rosa, expected_minutes=expected_minutes))
    ana, ana_u, _ = register("ana")
    return rosa, ev, ana, ana_u


def _here_for(minutes, event_id, user_id):
    """Ana has been checked in ``minutes``: the event started then, and so did she."""
    db.query("UPDATE events SET starts_at = now() - make_interval(mins => %s) WHERE id = %s",
             (minutes + 5, event_id))
    db.query("UPDATE participations SET checked_in_at = now() - make_interval(mins => %s) "
             "WHERE event_id = %s AND user_id = %s AND checked_out_at IS NULL",
             (minutes, event_id, user_id))


def _self_in(client, ev):
    r = check_in(client, f"/api/events/{ev['id']}/checkin")
    assert r.status_code == 200, r.text
    return r.json()["my_open_participation"]["id"]


def _balance(uid):
    return db.query_one("SELECT balance FROM users WHERE id=%s", (uid,))["balance"]


def _part(pid):
    return db.query_one("SELECT * FROM participations WHERE id = %s", (pid,))


def _earns(uid):
    return db.query("SELECT * FROM token_entries WHERE to_user_id = %s AND kind = 'earn'", (uid,))


def test_self_checkin_then_checkout_holds_the_tokens(register):
    _rosa, ev, ana, ana_u = _setup(register)
    pid = _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    r = ana.post(f"/api/participations/{pid}/checkout")
    assert r.status_code == 200, r.text
    assert r.json()["tokens_awarded"] == 0 and r.json()["tokens_held"] == 2
    assert _balance(ana_u["id"]) == 0 and _earns(ana_u["id"]) == []
    assert _part(pid)["minutes"] == 90   # the hours are worked out as ever


def test_a_leaders_scan_before_checkout_makes_checkout_mint(register):
    rosa, ev, ana, ana_u = _setup(register)
    pid = _self_in(ana, ev)
    leader_scans(rosa, ana, ev["id"])
    _here_for(90, ev["id"], ana_u["id"])
    r = ana.post(f"/api/participations/{pid}/checkout")
    assert r.json()["tokens_awarded"] == 2 and r.json()["tokens_held"] == 0
    assert _balance(ana_u["id"]) == 2


def test_a_leaders_scan_after_checkout_releases_once(register):
    rosa, ev, ana, ana_u = _setup(register)
    pid = _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    ana.post(f"/api/participations/{pid}/checkout")
    assert _balance(ana_u["id"]) == 0
    leader_scans(rosa, ana, ev["id"])
    p = _part(pid)
    assert p["tokens_awarded"] == 2 and p["tokens_held"] == 0
    assert _balance(ana_u["id"]) == 2
    entry, = _earns(ana_u["id"])
    assert entry["participation_id"] == pid and entry["amount"] == 2
    leader_scans(rosa, ana, ev["id"])   # a repeated scan mints nothing more
    assert _balance(ana_u["id"]) == 2 and len(_earns(ana_u["id"])) == 1
    audited = db.query("SELECT * FROM audit_log WHERE participation_id = %s AND tokens = 2", (pid,))
    assert [a["type"] for a in audited] == ["token_release"]


def test_release_is_guarded_against_a_double_release(register):
    rosa, ev, ana, ana_u = _setup(register)
    pid = _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    ana.post(f"/api/participations/{pid}/checkout")
    leader_scans(rosa, ana, ev["id"])
    with db.tx() as c:
        assert tokens.release_held(c, ev["id"], [ana_u["id"]]) == []
    assert _balance(ana_u["id"]) == 2


def test_a_peers_scan_does_not_back(register):
    _rosa, ev, ana, ana_u = _setup(register)
    ben, _b, _ = register("ben")
    pid = _self_in(ana, ev)
    _self_in(ben, ev)
    leader_scans(ben, ana, ev["id"])      # ben leads nothing
    _here_for(90, ev["id"], ana_u["id"])
    r = ana.post(f"/api/participations/{pid}/checkout")
    assert r.json()["tokens_awarded"] == 0 and r.json()["tokens_held"] == 2
    leader_scans(ben, ana, ev["id"])
    assert _balance(ana_u["id"]) == 0


def test_an_rsvp_leader_backs(register):
    rosa, ev, ana, ana_u = _setup(register)
    ben, ben_u, _ = register("ben")
    ben.post(f"/api/events/{ev['id']}/rsvp")
    r = rosa.post(f"/api/events/{ev['id']}/rsvps/{ben_u['id']}/leader", json={"is_leader": True})
    assert r.status_code == 200, r.text
    pid = _self_in(ana, ev)
    leader_scans(ben, ana, ev["id"])
    _here_for(90, ev["id"], ana_u["id"])
    assert ana.post(f"/api/participations/{pid}/checkout").json()["tokens_awarded"] == 2


def test_a_leader_who_scanned_someone_is_backed(register):
    rosa, ev, ana, ana_u = _setup(register)
    rosa_u = rosa.get("/api/me").json()
    _self_in(ana, ev)
    leader_scans(rosa, ana, ev["id"])     # rosa is checked in by her own scan
    rosa_pid = db.query_one("SELECT id FROM participations WHERE user_id = %s",
                            (rosa_u["id"],))["id"]
    _here_for(90, ev["id"], rosa_u["id"])
    r = rosa.post(f"/api/participations/{rosa_pid}/checkout")
    assert r.json()["tokens_awarded"] == 2
    assert _balance(rosa_u["id"]) == 2


def test_a_scan_releases_the_leaders_own_held_tokens(register):
    rosa, ev, ana, ana_u = _setup(register)
    rosa_u = rosa.get("/api/me").json()
    pid = _self_in(rosa, ev)              # the leader checks herself in by the button
    _here_for(90, ev["id"], rosa_u["id"])
    rosa.post(f"/api/participations/{pid}/checkout")
    assert _part(pid)["tokens_held"] == 2 and _balance(rosa_u["id"]) == 0
    _self_in(ana, ev)
    leader_scans(rosa, ana, ev["id"])     # she scans someone: she was there
    assert _part(pid)["tokens_held"] == 0 and _balance(rosa_u["id"]) == 2


def test_event_close_holds_for_the_unbacked(register):
    rosa, ev, ana, ana_u = _setup(register)
    ben, ben_u, _ = register("ben")
    pa, pb = _self_in(ana, ev), _self_in(ben, ev)
    leader_scans(rosa, ben, ev["id"])
    _here_for(90, ev["id"], ana_u["id"])
    _here_for(90, ev["id"], ben_u["id"])
    assert rosa.post(f"/api/events/{ev['id']}/close").status_code == 200
    assert (_part(pa)["tokens_awarded"], _part(pa)["tokens_held"]) == (0, 2)
    assert (_part(pb)["tokens_awarded"], _part(pb)["tokens_held"]) == (2, 0)


def test_auto_checkout_holds_for_the_unbacked(register):
    _rosa, ev, ana, ana_u = _setup(register, expected_minutes=60)
    pid = _self_in(ana, ev)
    db.query("UPDATE events SET starts_at = now() - interval '3 hours' WHERE id = %s", (ev["id"],))
    db.query("UPDATE participations SET checked_in_at = now() - interval '170 minutes' WHERE id = %s",
             (pid,))
    tokens.auto_checkout()
    p = _part(pid)
    assert p["checked_out_at"] is not None and p["auto_checked_out"]
    assert p["tokens_awarded"] == 0 and p["tokens_held"] > 0
    assert _balance(ana_u["id"]) == 0


def test_checking_in_elsewhere_holds_the_unbacked_checkout(register):
    rosa, ev, ana, ana_u = _setup(register)
    other = first_event(make_project(rosa, title="Other"))
    pid = _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    _self_in(ana, other)
    p = _part(pid)
    assert p["checked_out_at"] is not None
    assert p["tokens_awarded"] == 0 and p["tokens_held"] == 2


def test_a_merged_guest_keeps_held_tokens_with_the_participation(register):
    rosa, ev, ana, ana_u = _setup(register)
    pid = _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    ana.post(f"/api/participations/{pid}/checkout")
    acct, acct_u, _ = register("acct")
    with db.tx() as c:
        from app import auth
        auth._merge(c, ana_u["id"], acct_u["id"])
    assert _part(pid)["user_id"] == acct_u["id"] and _part(pid)["tokens_held"] == 2
    leader_scans(rosa, acct, ev["id"])
    assert _balance(acct_u["id"]) == 2


# ---- on the leader's phone: each code scanned backs its person -------------------------

def test_a_leader_backs_every_volunteer_she_scans_on_her_phone(register, phone):
    """Rosa leads the cleanup. She scans Ana's code and confirms, which checks her in, her own
    check-in attested by it; then Ben's: his screen still offers Confirm, and it backs him, as
    the first backed Ana. Ana's code again has nothing left to confirm."""
    from playwright.sync_api import expect
    from tests.test_auto_checkout import _checks_in, _on_his_phone

    rosa, ev, ana, _ana_u = _setup(register)
    rosa_token = rosa.headers["Authorization"].split()[1]
    ben, _ben_u, _ = register("ben")
    _self_in(ana, ev)
    _self_in(ben, ev)
    code = lambda who: f"#/s/{who.get('/api/me').json()['qr_token']}/{ev['id']}"   # noqa: E731
    confirm = "Confirm, we're both here"

    _on_his_phone(phone, rosa, rosa_token)
    _checks_in(phone, code(ana), confirm)
    phone.goto("/" + code(ben))
    expect(phone.locator("#view")).to_contain_text("Checking in with ben")
    expect(phone.get_by_role("button", name=confirm)).to_be_visible()
    assert "signs the waiver" not in phone.inner_text("#view")   # she signed it with Ana's
    phone.get_by_role("button", name=confirm).click()
    phone.get_by_text("You're checked in").wait_for()
    assert ben.get(f"/api/events/{ev['id']}").json()["my_open_participation"]["backed"] is True

    phone.goto("/" + code(ana))
    expect(phone.locator("#view")).to_contain_text("Checking in with ana")
    assert "You're checked in" in phone.inner_text("#view")
    assert phone.get_by_role("button", name=confirm).count() == 0


# ---- once the event is over, a leader's scan still backs ----------------------------------

def _closed_holding(register):
    """Rosa closed the cleanup: Ana's 90 minutes hold their 2 tokens, as no leader scanned her."""
    rosa, ev, ana, ana_u = _setup(register)
    pid = _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    assert rosa.post(f"/api/events/{ev['id']}/close").status_code == 200
    assert _part(pid)["tokens_held"] == 2
    return rosa, ev, ana, ana_u, pid


def _scan(client, person, ev):
    return f"/api/scan/{person.get('/api/me').json()['qr_token']}/{ev['id']}"


def test_a_leaders_scan_after_close_releases_and_checks_no_one_in(register):
    rosa, ev, ana, ana_u, pid = _closed_holding(register)
    rosa_u = rosa.get("/api/me").json()
    assert rosa.get(_scan(rosa, ana, ev)).json()["can_back"] is True
    r = rosa.post(_scan(rosa, ana, ev) + "/confirm")     # no waiver: she checks in to nothing
    assert r.status_code == 201, r.text
    assert r.json()["released"] == 2 and r.json()["participation"] is None
    assert (_part(pid)["tokens_awarded"], _part(pid)["tokens_held"]) == (2, 0)
    assert _balance(ana_u["id"]) == 2
    assert db.query("SELECT 1 FROM participations WHERE user_id = %s", (rosa_u["id"],)) == []
    assert rosa.get(_scan(rosa, ana, ev)).json()["can_back"] is False   # seen: nothing left
    assert rosa.post(_scan(rosa, ana, ev) + "/confirm").status_code == 201
    assert _balance(ana_u["id"]) == 2 and len(_earns(ana_u["id"])) == 1


def test_after_the_event_only_a_leader_backs_and_only_who_came(register):
    rosa, ev, ana, ana_u = _setup(register)
    ben, ben_u, _ = register("ben")                       # came too, and leads nothing
    june, june_u, _ = register("june")                    # going, and never came
    pid = _self_in(ana, ev)
    _self_in(ben, ev)
    june.post(f"/api/events/{ev['id']}/rsvp")
    _here_for(90, ev["id"], ana_u["id"])
    _here_for(90, ev["id"], ben_u["id"])
    assert rosa.post(f"/api/events/{ev['id']}/close").status_code == 200
    for scanner, person in ((ben, ana), (rosa, june)):
        assert scanner.get(_scan(scanner, person, ev)).json()["can_back"] is False
        r = scanner.post(_scan(scanner, person, ev) + "/confirm")
        assert r.status_code == 409 and r.json()["detail"] == "event_over"
    assert _part(pid)["tokens_held"] == 2 and _balance(ana_u["id"]) == 0
    assert db.query("SELECT 1 FROM attestations WHERE event_id = %s", (ev["id"],)) == []


def test_after_close_her_code_is_on_her_event_page_and_his_scan_backs_her(register, phone):
    """Ana's 2 tokens wait for a leader's scan after Rosa closed the cleanup: her event page
    still shows her code, and Rosa's phone on it offers Confirm, which releases them."""
    from playwright.sync_api import expect
    from tests.test_auto_checkout import _on_his_phone

    rosa, ev, ana, ana_u, _pid = _closed_holding(register)
    token = lambda c: c.headers["Authorization"].split()[1]   # noqa: E731
    view = phone.locator("#view")

    _on_his_phone(phone, ana, token(ana))
    phone.goto(f"/#/events/{ev['id']}")
    expect(view).to_contain_text("Your hours here are not yet verified.")
    phone.get_by_text("Show my code").click()
    phone.locator("#view .qr img[src^='blob:']").wait_for()

    _on_his_phone(phone, rosa, token(rosa))
    phone.goto("/#/s/" + _scan(rosa, ana, ev).split("/api/scan/")[1])
    expect(view).to_contain_text("ana's code")
    phone.get_by_role("button", name="Confirm, ana was here").click()
    expect(view).to_contain_text("ana's hours here are backed: ＋2 tokens")
    assert _balance(ana_u["id"]) == 2


def test_while_it_is_on_her_code_says_a_leaders_scan_earns_her_tokens(register, phone):
    """Run 5's June: checked in, the event page's Show my code said it was not needed, and
    checked out while the cleanup went on, '1 token waits for a leader to scan your code' sat
    over a code that still said so. What her code is for follows her state, the card in place."""
    from playwright.sync_api import expect
    from tests.test_auto_checkout import _on_his_phone

    rosa, ev, ana, ana_u = _setup(register, expected_minutes=180)
    _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    _on_his_phone(phone, ana, ana.headers["Authorization"].split()[1])
    phone.goto(f"/#/events/{ev['id']}")
    code = phone.locator("#view details", has_text="Show my code")
    expect(code.locator("summary")).to_contain_text(
        "Show your code to a leader: their scan verifies your hours and releases your tokens.")
    expect(code).not_to_contain_text("Not needed to check in yourself")
    code.locator("summary").click()
    expect(code).to_contain_text("Hold this up for a leader of this event to verify your hours and "
                                 "release your tokens, or for someone arriving: scanning it checks you both in.")

    phone.get_by_role("button", name="Check out", exact=True).click()
    phone.locator("dialog.code-first").get_by_role("button", name="Check out").click()   # her code first
    expect(phone.locator("#view")).to_contain_text(
        "unverified until a leader scans your code, which releases 2 tokens")
    expect(code).to_have_attribute("open", "")              # the same card, still held up
    expect(code.locator("summary")).to_contain_text("Your hours here are not yet verified.")
    expect(code).to_contain_text("Hold this up for a leader of this event: their scan verifies your "
                                 "hours and releases your tokens.")


# ---- a leader is told to scan, a volunteer to show her code ----------------------------------

def test_each_check_in_says_whether_its_person_leads_the_event(register):
    """Run 5's Rosa, the organizer, checked herself in by the button, and her 4 tokens waited
    'for a leader to scan your code': what backs a leader is her own scan of anyone there
    (serializers.BACKED). So each of my check-ins says whether I lead its event (``leads``:
    an organizer of its project or an RSVP made its leader), wherever the app gets it: the
    event's, the check-in's, the check-out's, the scan's and My service's."""
    rosa, ev, ana, ana_u = _setup(register)
    rosa_u = rosa.get("/api/me").json()
    ben, ben_u, _ = register("ben")
    ben.post(f"/api/events/{ev['id']}/rsvp")
    rosa.post(f"/api/events/{ev['id']}/rsvps/{ben_u['id']}/leader", json={"is_leader": True})
    pid = _self_in(rosa, ev)
    mine = lambda who: who.get(f"/api/events/{ev['id']}").json()   # noqa: E731
    assert mine(rosa)["my_open_participation"]["leads"] is True
    _self_in(ana, ev)
    assert mine(ana)["my_open_participation"]["leads"] is False
    code = ev["checkin_code"]
    agreed = check_in(ben, f"/api/checkin/{code}/agree").json()
    assert agreed["leads"] is True and agreed["backed"] is False
    scanned = leader_scans(ben, ana, ev["id"]).json()["participation"]
    assert scanned["leads"] is True and scanned["backed"] is True

    _here_for(90, ev["id"], rosa_u["id"])
    out = rosa.post(f"/api/participations/{pid}/checkout").json()
    assert out["tokens_held"] == 2 and out["leads"] is True
    assert mine(rosa)["my_checkouts"][0]["leads"] is True
    assert rosa.get("/api/me/participations").json()[0]["leads"] is True
    assert ana.get("/api/me/participations").json()[0]["leads"] is False


def test_a_leader_is_told_to_scan_a_volunteers_code_for_her_tokens(register, phone):
    """Rosa leads the cleanup and checks herself in by the button: her code card says her own
    scan of a volunteer's code earns her hours tokens, as does her check-out, and My service
    after it, where a volunteer's say a leader's scan of her code does."""
    from playwright.sync_api import expect
    from tests.test_auto_checkout import _on_his_phone

    rosa, ev, _ana, _ana_u = _setup(register, expected_minutes=180)
    rosa_u = rosa.get("/api/me").json()
    _self_in(rosa, ev)
    _here_for(90, ev["id"], rosa_u["id"])
    _on_his_phone(phone, rosa, rosa.headers["Authorization"].split()[1])
    phone.goto(f"/#/events/{ev['id']}")
    code = phone.locator("#view details", has_text="Show my code")
    expect(code.locator("summary")).to_contain_text(
        "Scan a volunteer's code so your hours earn tokens.")
    expect(code).not_to_contain_text("Show your code to a leader")

    phone.get_by_role("button", name="Check out", exact=True).click()
    expect(phone.locator("#view")).to_contain_text("2 tokens wait for you to scan a volunteer's code")
    expect(code.locator("summary")).to_contain_text("2 tokens wait for you to scan a volunteer's code.")
    code.locator("summary").click()
    expect(code).to_contain_text("Your scan of anyone who came releases them")
    phone.goto("/#/me")
    expect(phone.locator("#view")).to_contain_text("2 🪙 wait for you to scan a volunteer's code")
    assert "for a leader to scan your code" not in phone.inner_text("#view")


def test_the_check_in_screen_says_her_tokens_come_once_a_leader_has_scanned_her(register, phone):
    """Ana checked herself in by the button: her check-in screen said 'Your tokens come when you
    check out', untrue till a leader scans her code. It says so, and plainly once one has; Rosa,
    who leads the event, checked in by the button too, is told it waits on her own scan of a
    volunteer's code, and plainly once she has scanned Ana's."""
    from playwright.sync_api import expect
    from tests.test_auto_checkout import _on_his_phone

    rosa, ev, ana, _ana_u = _setup(register)
    view, checkin = phone.locator("#view"), f"/#/events/{ev['id']}/checkin"
    _self_in(rosa, ev)
    _self_in(ana, ev)
    for who, waits_on in ((rosa, "you have scanned a volunteer's code"),
                          (ana, "a leader has scanned your code")):
        _on_his_phone(phone, who, who.headers["Authorization"].split()[1])
        phone.goto(checkin)
        expect(view).to_contain_text(f"Your tokens come when you check out and {waits_on}, 1 🪙 an hour.")

    leader_scans(rosa, ana, ev["id"])
    for who in (ana, rosa):
        _on_his_phone(phone, who, who.headers["Authorization"].split()[1])
        phone.goto(checkin)
        expect(view).to_contain_text("Your tokens come when you check out, 1 🪙 an hour.")


# ---- Check out opens her code first when no leader has scanned her ---------------------------

def test_the_open_participation_names_the_leaders_who_could_scan_her(register):
    """Ana is checked in and no leader has scanned her: her open participation says who could,
    the leaders checked in there now, or all of them when none is. Backed, or a leader herself,
    it names no one."""
    rosa, ev, ana, _ana_u = _setup(register)
    rosa_u = rosa.get("/api/me").json()
    ben, ben_u, _ = register("ben")
    mine = lambda who: who.get(f"/api/events/{ev['id']}").json()["my_open_participation"]   # noqa: E731
    _self_in(ana, ev)
    assert mine(ana)["leaders"] == [{"id": rosa_u["id"], "display_name": "rosa"}]

    ben.post(f"/api/events/{ev['id']}/rsvp")
    assert rosa.post(f"/api/events/{ev['id']}/rsvps/{ben_u['id']}/leader", json={"is_leader": True}).status_code == 200
    names = lambda: sorted(l["display_name"] for l in mine(ana)["leaders"])   # noqa: E731
    assert names() == ["ben", "rosa"]                       # neither is here: both could

    _self_in(ben, ev)
    assert names() == ["ben"]                               # one is here: him
    assert mine(ben)["leaders"] == []                       # he leads: his own scan backs him

    leader_scans(ben, ana, ev["id"])
    assert mine(ana)["leaders"] == []                       # scanned: nobody is asked
    assert ana.get("/api/me/participations").status_code == 200


def test_check_out_opens_her_code_first_when_no_leader_has_scanned_her(register, phone):
    """Maya at the garden, Ana still there: Check out, on the event's page and on Home's card,
    opens her code first, who to show it to, and Check out below it. Close keeps her in; a
    scan, then Check out in the dialog, mints her tokens."""
    from playwright.sync_api import expect
    from tests.test_auto_checkout import _on_his_phone
    from tests.conftest import leader_saw

    rosa, ev, ana, ana_u = _setup(register, expected_minutes=180)
    rosa_u = rosa.get("/api/me").json()
    pid = _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    _on_his_phone(phone, ana, ana.headers["Authorization"].split()[1])
    dialog = phone.locator("dialog.code-first")
    out = phone.get_by_role("button", name="Check out", exact=True)

    phone.goto(f"/#/events/{ev['id']}")
    out.click()
    expect(dialog).to_contain_text("rosa hasn't scanned you yet")
    expect(dialog).to_contain_text("Show this before you go: their scan verifies your hours and releases your tokens.")
    expect(dialog.locator("img[src^='blob:']")).to_be_visible()
    expect(dialog).to_contain_text("ana")
    assert _part(pid)["checked_out_at"] is None           # opened, not checked out
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_have_count(0)
    assert _part(pid)["checked_out_at"] is None

    phone.goto("/#/")                                     # Home's card, the same
    out.first.click()
    expect(dialog).to_contain_text("rosa hasn't scanned you yet")
    leader_saw(ev["id"], rosa_u, ana_u)                   # Rosa scans her, as the dialog is open
    dialog.get_by_role("button", name="Check out").click()
    expect(phone.locator("#toast")).to_contain_text("＋2 tokens")
    assert _part(pid)["tokens_awarded"] == 2 and _balance(ana_u["id"]) == 2


def test_check_out_opens_no_code_when_a_leader_scanned_her_since_the_screen_was_drawn(register, phone):
    from playwright.sync_api import expect
    from tests.test_auto_checkout import _on_his_phone
    from tests.conftest import leader_saw

    rosa, ev, ana, ana_u = _setup(register, expected_minutes=180)
    pid = _self_in(ana, ev)
    _here_for(90, ev["id"], ana_u["id"])
    _on_his_phone(phone, ana, ana.headers["Authorization"].split()[1])
    phone.goto(f"/#/events/{ev['id']}")
    expect(phone.get_by_role("button", name="Check out", exact=True)).to_be_visible()
    leader_saw(ev["id"], rosa.get("/api/me").json(), ana_u)
    phone.get_by_role("button", name="Check out", exact=True).click()
    expect(phone.locator("#toast")).to_contain_text("＋2 tokens")
    assert phone.locator("dialog.code-first").count() == 0
    assert _part(pid)["tokens_awarded"] == 2


def test_the_check_in_screens_check_out_opens_her_code_first_too(register, phone):
    from playwright.sync_api import expect
    from tests.test_auto_checkout import _on_his_phone

    rosa, ev, ana, ana_u = _setup(register, expected_minutes=180)
    pid = _self_in(ana, ev)
    _on_his_phone(phone, ana, ana.headers["Authorization"].split()[1])
    phone.goto(f"/#/events/{ev['id']}/checkin")
    phone.get_by_role("button", name="Check out", exact=True).click()
    dialog = phone.locator("dialog.code-first")
    expect(dialog).to_contain_text("rosa hasn't scanned you yet")
    assert _part(pid)["checked_out_at"] is None
    dialog.get_by_role("button", name="Check out").click()
    expect(phone.locator("#view")).to_contain_text("Checked out. Thanks for showing up!")
    assert _part(pid)["checked_out_at"] is not None
