"""Auto-checkout (G2): someone who forgets to check out.

A check-in still open once its event has run to the mint cap (tokens.MINT_CAP times
its planned time, when it can earn no more) is checked out by the app as of the
planned end: its tokens by the same rule as any check-out (tokens_for), a row in the
ledger and the audit log like any other, once. Until then a person's own Check out
counts to their tap, as ever. The clock is the database's now(), so each test moves
the event (and the check-in with it) into the past instead of waiting.
"""
from __future__ import annotations

import json
import re
import threading

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from tests.conftest import check_in, leader_saw
from tests.test_rsvp import first_event, make_project


def _event_with(register, *names, expected_minutes=120):
    """Rosa's project and its event; each of ``names`` checked in there by its button.
    Returns (rosa's client, the event, {name: (client, user, participation id)})."""
    rosa, rosa_user, _ = register("rosa")
    ev = first_event(make_project(rosa, expected_minutes=expected_minutes))
    people = {}
    for name in names:
        client, user, _t = register(name)
        r = check_in(client, f"/api/events/{ev['id']}/checkin")
        assert r.status_code == 200, r.text
        leader_saw(ev["id"], rosa_user, user)    # Rosa leads it and has scanned them: their hours earn
        people[name] = (client, user, r.json()["my_open_participation"]["id"])
    return rosa, ev, people


def _started(event_id, minutes_ago, came=None):
    """The event started ``minutes_ago``. Each open check-in there moves with it, to
    ``came[name]`` minutes after the start (5 when unnamed), so its credited minutes
    are exact."""
    db.query("UPDATE events SET starts_at = now() - make_interval(mins => %s) WHERE id = %s",
             (minutes_ago, event_id))
    for name, after in {None: 5, **(came or {})}.items():
        db.query("UPDATE participations p SET checked_in_at = e.starts_at + make_interval(mins => %s) "
                 "FROM events e, users u WHERE e.id = p.event_id AND u.id = p.user_id "
                 "AND p.event_id = %s AND p.checked_out_at IS NULL "
                 "AND (%s::text IS NULL OR u.display_name = %s)", (after, event_id, name, name))


def _end(event_id):
    return db.query_one("SELECT starts_at + make_interval(mins => expected_minutes) AS t "
                        "FROM events WHERE id = %s", (event_id,))["t"]


def _part(pid):
    return db.query_one("SELECT * FROM participations WHERE id = %s", (pid,))


def _earned(pid):
    return db.query("SELECT amount FROM token_entries WHERE participation_id = %s AND kind = 'earn'",
                    (pid,))


def _check_outs(pid):
    return db.query("SELECT actor_user_id, minutes, tokens FROM audit_log "
                    "WHERE participation_id = %s AND type = 'check_out'", (pid,))


def test_a_forgotten_check_in_is_checked_out_at_the_planned_end(register):
    """Ken checks in 5 minutes after the start of a 2-hour event and never checks out;
    nobody closes it. Once the event has run past twice its planned time his wallet
    has his 1h 55m to the planned end (2 tokens) and the roster has him out then, by
    the app, not here now."""
    rosa, ev, people = _event_with(register, "ken")
    ken, k, pid = people["ken"]
    _started(ev["id"], 250)                      # past 2 x 120

    me = ken.get("/api/me").json()
    assert me["balance"] == 2
    [entry] = ken.get("/api/tokens/ledger").json()
    assert (entry["kind"], entry["amount"], entry["minutes"]) == ("earn", 2, 115)

    roster = rosa.get(f"/api/events/{ev['id']}/roster").json()
    assert roster["checked_in_count"] == 0
    [row] = roster["participations"]
    assert row["auto_checked_out"] is True
    assert (row["minutes"], row["tokens_awarded"]) == (115, 2)
    assert _part(pid)["checked_out_at"] == _end(ev["id"])
    # In the audit log like any other check-out, done by nobody: the app.
    assert _check_outs(pid) == [{"actor_user_id": None, "minutes": 115, "tokens": 2}]

    # His own screen says so afterwards: no Check out, the time it closed and what it earned.
    mine = ken.get(f"/api/events/{ev['id']}").json()
    assert mine["my_open_participation"] is None
    [auto] = mine["my_checkouts"]
    assert (auto["minutes"], auto["tokens_awarded"], auto["auto_checked_out"]) == (115, 2, True)


def test_until_the_cap_nothing_closes_and_a_tap_counts_to_the_tap(register):
    """The event runs long: an hour past its planned end Ken is still checked in, and
    Ana's own tap counts to her tap, as it always has. Once the event has run to twice
    its planned time Ken is out, as of the planned end."""
    rosa, ev, people = _event_with(register, "ken", "ana")
    ken, _k, ken_pid = people["ken"]
    ana, _a, ana_pid = people["ana"]
    _started(ev["id"], 180)                      # planned end + 60

    assert rosa.get(f"/api/events/{ev['id']}/roster").json()["checked_in_count"] == 2
    assert ken.get(f"/api/events/{ev['id']}").json()["my_open_participation"]["id"] == ken_pid
    assert _part(ken_pid)["checked_out_at"] is None

    r = ana.post(f"/api/participations/{ana_pid}/checkout")
    assert r.status_code == 200, r.text
    assert (r.json()["minutes"], r.json()["tokens_awarded"]) == (175, 3)   # to her tap
    assert r.json()["auto_checked_out"] is False

    _started(ev["id"], 239)                      # a minute short of 2 x 120
    assert ken.get(f"/api/events/{ev['id']}").json()["my_open_participation"]["id"] == ken_pid

    _started(ev["id"], 241)                      # the event has run to twice its planned time
    roster = rosa.get(f"/api/events/{ev['id']}/roster").json()
    assert roster["checked_in_count"] == 0
    by_id = {p["id"]: p for p in roster["participations"]}
    assert (by_id[ken_pid]["auto_checked_out"], by_id[ken_pid]["minutes"]) == (True, 115)
    assert (by_id[ana_pid]["auto_checked_out"], by_id[ana_pid]["minutes"]) == (False, 175)
    assert _part(ken_pid)["checked_out_at"] == _end(ev["id"])


def test_a_leader_who_makes_a_running_event_longer_moves_both(register):
    """At 200 minutes into a 2-hour event still going, Rosa makes it 3 hours. Ken, who
    forgot, is not closed at 240 minutes but at 360, and as of the new planned end."""
    rosa, ev, people = _event_with(register, "ken")
    ken, _k, pid = people["ken"]
    _started(ev["id"], 200)
    r = rosa.patch(f"/api/events/{ev['id']}", json={"expected_minutes": 180})
    assert r.status_code == 200, r.text

    _started(ev["id"], 300)                      # past 2 x 120, short of 2 x 180
    assert ken.get(f"/api/events/{ev['id']}").json()["my_open_participation"]["id"] == pid

    _started(ev["id"], 370)                      # past 2 x 180
    assert ken.get("/api/me").json()["balance"] == 3
    p = _part(pid)
    assert (p["checked_out_at"], p["minutes"], p["auto_checked_out"]) == (_end(ev["id"]), 175, True)


def test_a_late_tap_or_a_close_racing_it_mints_once(register):
    """Three hours after the planned end (past twice the planned time) Ken taps Check
    out from home, Rosa closes the event and both their phones open the app, all at
    once. One check-out, as of the planned end: 1h 55m, 2 tokens (to his tap it would
    have been the 4-hour cap, 4 tokens)."""
    rosa, ev, people = _event_with(register, "ken")
    ken, k, pid = people["ken"]
    _started(ev["id"], 300)

    def as_(client):
        c = TestClient(app)
        c.headers.update({"Authorization": client.headers["Authorization"]})
        return c

    calls = {
        "tap": lambda: as_(ken).post(f"/api/participations/{pid}/checkout"),
        "close": lambda: as_(rosa).post(f"/api/events/{ev['id']}/close"),
        "ken_opens": lambda: as_(ken).get("/api/me"),
        "rosa_opens": lambda: as_(rosa).get(f"/api/events/{ev['id']}/roster"),
    }
    start, answers = threading.Barrier(len(calls)), {}

    def run(name):
        start.wait()
        answers[name] = calls[name]()

    threads = [threading.Thread(target=run, args=(n,)) for n in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert all(a.status_code in (200, 409) for a in answers.values()), \
        {n: (a.status_code, a.text) for n, a in answers.items()}
    assert answers["tap"].status_code == 409
    assert answers["tap"].json()["detail"] == "already_checked_out"
    assert answers["close"].status_code == 200
    assert [e["amount"] for e in _earned(pid)] == [2]
    assert ken.get("/api/me").json()["balance"] == 2
    assert len(_check_outs(pid)) == 1
    p = _part(pid)
    assert (p["checked_out_at"], p["minutes"], p["auto_checked_out"]) == (_end(ev["id"]), 115, True)


def test_a_late_arrival_is_credited_from_their_check_in(register):
    """Ken came by bus 50 minutes into a 2-hour event and forgot to check out: 70
    minutes, from his check-in to the planned end, not the event's two hours."""
    _rosa, ev, people = _event_with(register, "ken")
    ken, _k, pid = people["ken"]
    _started(ev["id"], 250, came={"ken": 50})

    assert ken.get("/api/me").json()["balance"] == 1
    p = _part(pid)
    assert (p["minutes"], p["tokens_awarded"], p["auto_checked_out"]) == (70, 1, True)


def test_an_event_moved_before_the_check_in_credits_nothing(register):
    """Rosa moves the event earlier after Ken checked in, so its planned end is before
    his check-in and twice its time is past: he is out at his check-in with nothing,
    and the app goes on answering."""
    rosa, ev, people = _event_with(register, "ken")
    ken, _k, pid = people["ken"]
    db.query("UPDATE events SET starts_at = now() - interval '5 hours' WHERE id = %s", (ev["id"],))

    assert ken.get("/api/me").status_code == 200
    p = _part(pid)
    assert (p["checked_out_at"], p["minutes"], p["tokens_awarded"], p["auto_checked_out"]) == (
        p["checked_in_at"], 0, 0, True)
    assert _earned(pid) == []


def test_the_check_in_screen_says_so_before_and_after(register, phone):
    """On the check-in screen, the moment Ken is checked in it says what happens if he
    forgets; once the event has run to twice its planned time, the same screen says it
    was done for him, as of the planned end, and what it earned."""
    from tests.test_plain_words import _phone_guest

    rosa, _r, _ = register("rosa")
    ev = first_event(make_project(rosa, expected_minutes=120))
    ken, _me = _phone_guest(phone)
    assert check_in(ken, f"/api/events/{ev['id']}/checkin").status_code == 200
    leader_saw(ev["id"], _r, _me)

    phone.goto(f"/#/events/{ev['id']}/checkin")
    phone.get_by_text("You're checked in").wait_for()
    before = phone.locator("#view").inner_text()
    assert "If you forget to check out" in before and "the event's planned end" in before

    _started(ev["id"], 250)
    phone.reload()
    phone.get_by_text("This event is over").wait_for()
    after = phone.locator("#view").inner_text()
    assert "You hadn't checked out, so the app did it for you at" in after
    assert "the event's planned end: 1h 55m, ＋2 tokens." in after
    assert phone.get_by_role("button", name="Check out").count() == 0


# ---- auto-checkout never takes a request down with it -------------------------

def test_a_row_that_fails_to_close_does_not_fail_every_request(register, phone, tmp_path):
    """Ken's forgotten check-in cannot be closed (its ledger insert fails: here a trigger
    says no, standing in for a row another change left odd). Ana's, as overdue, still
    closes; Ken's stays open, nothing half-done; and everyone else's app goes on: June
    signs in and opens it, and a newcomer's phone opens Home. Mended, Ken's closes."""
    rosa, ev, people = _event_with(register, "ken", "ana")
    ken, _k, ken_pid = people["ken"]
    _ana, ana_user, ana_pid = people["ana"]
    june, _j, _ = register("june")
    _started(ev["id"], 250)
    db.query(f"""
        CREATE FUNCTION refuse_ken() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'the ledger refuses participation %%', NEW.participation_id; END $$;
        CREATE TRIGGER refuse_ken BEFORE INSERT ON token_entries FOR EACH ROW
        WHEN (NEW.participation_id = {ken_pid}) EXECUTE FUNCTION refuse_ken();""")
    try:
        phone.goto("/#/")
        try:
            phone.get_by_text("Upcoming", exact=True).first.wait_for()
        finally:
            phone.screenshot(path=tmp_path / "home.png")   # what the newcomer sees
            seen = phone.locator("body").inner_text()
        assert "Something went wrong" not in seen, seen

        r = june.post("/api/auth/login", json={"email": "june@test.local", "password": "password123"})
        assert r.status_code == 200, r.text
        assert june.get("/api/me").status_code == 200

        assert (_part(ana_pid)["auto_checked_out"], [e["amount"] for e in _earned(ana_pid)]) == (True, [2])
        assert _part(ken_pid)["checked_out_at"] is None
        assert (_earned(ken_pid), _check_outs(ken_pid)) == ([], [])
        assert ken.get("/api/me").json()["balance"] == 0
    finally:
        db.query("DROP TRIGGER refuse_ken ON token_entries; DROP FUNCTION refuse_ken();")

    # Mended, the next request checks Ken out like any other.
    assert ken.get("/api/me").json()["balance"] == 2
    assert _part(ken_pid)["auto_checked_out"] is True


def test_an_event_of_two_billion_minutes_does_not_fail_every_request(register):
    """An event as long as an int holds, someone checked in: the API plans none past 12
    hours now (projects.MAX_EVENT_MINUTES), but the column holds any int, so one made
    before that rule still can be. Twice that is past what an int holds; the sweep must
    not overflow on it: June's app goes on, and Ken's forgotten check-in at another
    event is still checked out."""
    rosa, ev, people = _event_with(register, "ken")
    ken, _k, pid = people["ken"]
    long = first_event(make_project(rosa))
    db.query("UPDATE events SET expected_minutes = 2000000000 WHERE id = %s", (long["id"],))
    assert check_in(rosa, f"/api/events/{long['id']}/checkin").status_code == 200
    _started(ev["id"], 250)
    june, _j, _ = register("june")
    r = june.get("/api/me")
    assert r.status_code == 200, r.text
    assert (_part(pid)["auto_checked_out"], ken.get("/api/me").json()["balance"]) == (True, 2)


def test_checking_in_at_another_event_checks_out_of_the_one_left_without_a_tap(register):
    """Ken left the creek cleanup (9 to 12) at 10:30 without checking out, and checks in
    at the food drive at 11. Left open, the cleanup would be credited to its planned end,
    12, and 11 to 12 minted twice: nobody is at two events at once. Checking in there checks
    him out of the cleanup as of then, as his own tap would, by each way in: the event's
    button, its code, a peer's code."""
    from tests.test_rsvp import make_project as project

    rosa, cleanup, people = _event_with(register, "ken", expected_minutes=180)
    ken, k, pid = people["ken"]
    _started(cleanup["id"], 120)                 # 9:00 start, Ken came 9:05; it is 11:00
    june, _j, _ = register("june")
    drives = [first_event(project(rosa, title=f"Food drive {i}")) for i in range(3)]
    assert check_in(june, f"/api/events/{drives[2]['id']}/checkin").status_code == 200
    ways_in = [
        lambda ev: check_in(ken, f"/api/events/{ev['id']}/checkin"),
        lambda ev: check_in(ken, f"/api/checkin/{ev['checkin_code']}/agree"),
        lambda ev: check_in(ken, f"/api/scan/{june.get('/api/me').json()['qr_token']}/{ev['id']}/confirm"),
    ]
    earlier = pid
    for ev, way_in in zip(drives, ways_in):
        assert way_in(ev).status_code in (200, 201)
        out = _part(earlier)
        assert out["checked_out_at"] is not None and out["auto_checked_out"] is False, ev["id"]
        assert len(_check_outs(earlier)) == 1
        earlier = db.query_one("SELECT id FROM participations WHERE user_id = %s "
                               "AND checked_out_at IS NULL", (k["id"],))["id"]
    assert (_part(pid)["minutes"], [e["amount"] for e in _earned(pid)]) == (115, [2])
    _started(cleanup["id"], 400)                 # long past the cleanup's cap: nothing more
    assert ken.get("/api/me").json()["balance"] == 2
    assert db.query_one("SELECT count(*) AS n FROM participations WHERE user_id = %s "
                        "AND checked_out_at IS NULL", (k["id"],))["n"] == 1


def test_checking_in_elsewhere_after_the_planned_end_credits_the_planned_end_as_forgetting_does(register):
    """Ken checked in at the 9-to-12 cleanup at 9:05, forgot to check out, and checks in at
    the food drive at 2 PM. That proves he forgot there, not that he stayed: the cleanup is
    credited to its planned end, 2h 55m and 3 tokens, the row the app's as auto-checkout's
    is (G2), where as of now it was 4h 55m and 5."""
    from tests.test_rsvp import make_project as project

    rosa, cleanup, people = _event_with(register, "ken", expected_minutes=180)
    ken, k, pid = people["ken"]
    _started(cleanup["id"], 300)                 # 9:00 start, Ken came 9:05; it is 2 PM
    drive = first_event(project(rosa, title="Food drive"))
    assert check_in(ken, f"/api/events/{drive['id']}/checkin").status_code == 200
    out = _part(pid)
    assert (out["checked_out_at"], out["auto_checked_out"]) == (_end(cleanup["id"]), True)
    assert (out["minutes"], [e["amount"] for e in _earned(pid)]) == (175, [3])
    assert _check_outs(pid) == [{"actor_user_id": None, "minutes": 175, "tokens": 3}]
    assert ken.get("/api/me").json()["balance"] == 3


def _on_his_phone(phone, client, token):
    """The phone signed in as this account, its first screen drawn. The app's own guest comes
    first, or its sign-up, still on the way, would write over this account's token."""
    phone.goto("/#/")
    phone.wait_for_function("localStorage.getItem('ai_token')")
    phone.evaluate("([t, u]) => { localStorage.setItem('ai_token', t); localStorage.setItem('ai_user', u); }",
                   [token, json.dumps(client.get("/api/me").json())])
    phone.reload()
    phone.wait_for_function("document.querySelector('#view').children.length"
                            " && !document.querySelector('#view .spinner')")


def _checks_in(phone, route, button="I agree, check me in"):
    """Check in on the phone at ``route``; the lines under "You're checked in"."""
    phone.goto("/" + route)
    phone.get_by_role("button", name=button).click()
    phone.get_by_text("You're checked in").wait_for()
    return phone.locator("#view .banner ~ p.elsewhere").all_inner_texts()


AT = r"at (\w{3}, \w{3} \d{1,2}, \d{4}, )?\d{1,2}:\d{2} [AP]M"       # a time today, or a date and time


def test_his_balance_on_the_phone_counts_what_checking_in_elsewhere_paid(register, phone):
    """Ken forgot the 9-to-12 cleanup and checks in at the food drive at 2 PM on his phone:
    the cleanup pays its 3 tokens then, so the app bar and Me say 3 when he is checked in,
    as after a check-out, not the 0 the page kept from before."""
    rosa, _r, _ = register("rosa")
    ken, k, token = register("ken")
    cleanup = first_event(make_project(rosa, title="Creek cleanup", expected_minutes=180))
    assert check_in(ken, f"/api/events/{cleanup['id']}/checkin").status_code == 200
    leader_saw(cleanup["id"], _r, k)
    _started(cleanup["id"], 300)
    drive = first_event(make_project(rosa, title="Food drive"))
    _on_his_phone(phone, ken, token)
    _checks_in(phone, f"#/events/{drive['id']}/checkin")
    assert phone.inner_text("#balance") == "🪙 3" and phone.is_visible("#balance")   # she has some now
    phone.goto("/#/me")
    phone.get_by_text("Creek cleanup").wait_for()
    assert "Balance\n🪙 3" in phone.inner_text("#view")


@pytest.mark.parametrize("minutes_ago, says", [
    (120, rf"Creek cleanup: You checked out {AT}: 1h 55m, ＋2 tokens\."),
    (300, rf"Creek cleanup: You hadn't checked out, so the app did it for you {AT}, "
          r"the event's planned end: 2h 55m, ＋3 tokens\."),
], ids=["at 11 AM", "at 2 PM"])
def test_checking_in_says_under_youre_checked_in_what_it_checked_him_out_of(register, phone, minutes_ago, says):
    """Ken checked in at the 9-to-12 cleanup at 9:05 and checks in at the food drive. The app
    checks him out of the cleanup as he does (G2: when the app acts on someone's hours it says
    so there): under "You're checked in", the cleanup, when and its tokens, at 11 AM in the
    words of a check-out, at 2 PM in the over screen's words for the app's."""
    rosa, _r, _ = register("rosa")
    ken, k, token = register("ken")
    cleanup = first_event(make_project(rosa, title="Creek cleanup", expected_minutes=180))
    assert check_in(ken, f"/api/events/{cleanup['id']}/checkin").status_code == 200
    leader_saw(cleanup["id"], _r, k)
    _started(cleanup["id"], minutes_ago)
    drive = first_event(make_project(rosa, title="Food drive"))
    _on_his_phone(phone, ken, token)
    [line] = _checks_in(phone, f"#/events/{drive['id']}/checkin")
    assert re.fullmatch(says, line), line


def test_each_way_in_says_what_it_checked_him_out_of_and_a_first_check_in_says_nothing(register, phone):
    """June, checked in nowhere else, reads no such line. Ken goes from the forgotten cleanup to
    drive A by its code, to drive B by June's code, to drive C by its button: each check-in
    names the one it closed."""
    rosa, _r, _ = register("rosa")
    june, _j, june_token = register("june")
    ken, k, ken_token = register("ken")
    cleanup = first_event(make_project(rosa, title="Creek cleanup", expected_minutes=180))
    assert check_in(ken, f"/api/events/{cleanup['id']}/checkin").status_code == 200
    leader_saw(cleanup["id"], _r, k)
    _started(cleanup["id"], 300)
    a, b, c = (first_event(make_project(rosa, title=f"Drive {x}")) for x in "ABC")

    _on_his_phone(phone, june, june_token)
    assert _checks_in(phone, f"#/events/{b['id']}/checkin") == []
    june_qr = june.get("/api/me").json()["qr_token"]

    _on_his_phone(phone, ken, ken_token)
    [line] = _checks_in(phone, f"#/c/{a['checkin_code']}")
    assert line.startswith("Creek cleanup: You hadn't checked out, so the app did it for you"), line
    [line] = _checks_in(phone, f"#/s/{june_qr}/{b['id']}", "Confirm, we're both here")
    assert re.fullmatch(rf"Drive A: You checked out {AT}: 0m, ＋0 tokens\.", line), line
    [line] = _checks_in(phone, f"#/events/{c['id']}/checkin")
    assert re.fullmatch(rf"Drive B: You checked out {AT}: 0m, ＋0 tokens\.", line), line
