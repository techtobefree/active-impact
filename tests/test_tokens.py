"""The sacred core: checkout math, ledger primitives, tipping, invariants.

Covers I1 (balance == ledger sum), I2 (append-only), I9 (guarded transfer),
and I12 (checkout math boundaries + mint cap).
"""
import threading

import pytest

from app import db, events, tokens
from tests.conftest import check_in, leader_saw
from tests.test_events import make_project


# ---- I12: checkout math boundaries + cap ------------------------------------

@pytest.mark.parametrize("minutes,expected_tokens", [
    (29, 0), (30, 1), (89, 1), (90, 2), (150, 3), (0, 0),
])
def test_tokens_for_boundaries(minutes, expected_tokens):
    # expected_minutes large so the cap never binds here.
    assert tokens.tokens_for(minutes, expected_minutes=100000) == expected_tokens


def test_mint_cap_binds():
    # 600 elapsed minutes at 120 expected -> credited capped at 240 -> 4 tokens.
    assert tokens.tokens_for(600, expected_minutes=120) == 4


def test_elapsed_minutes_half_up():
    assert tokens.elapsed_minutes(29 * 60) == 29
    assert tokens.elapsed_minutes(30 * 60) == 30
    assert tokens.elapsed_minutes(29 * 60 + 30) == 30   # half rounds up


def test_not_python_round():
    # Guard the exact banker's-rounding trap the design warns about.
    assert round(30 / 60) == 0           # what we must NOT do
    assert tokens.tokens_for(30, 100000) == 1  # what we do


# ---- ledger primitives + invariants -----------------------------------------

def _balance(uid):
    return db.query_one("SELECT balance FROM users WHERE id=%s", (uid,))["balance"]


def _ledger_balance(uid):
    incoming = db.query_one(
        "SELECT COALESCE(SUM(amount),0) AS s FROM token_entries WHERE to_user_id=%s", (uid,))["s"]
    outgoing = db.query_one(
        "SELECT COALESCE(SUM(amount),0) AS s FROM token_entries WHERE from_user_id=%s", (uid,))["s"]
    return int(incoming) - int(outgoing)


def test_mint_updates_balance_and_ledger(register):
    _c, user, _t = register("mia")
    with db.tx() as c:
        tokens.mint(c, user["id"], 5)
    assert _balance(user["id"]) == 5
    assert _ledger_balance(user["id"]) == 5   # I1


def test_transfer_moves_tokens_and_conserves(register):
    _ca, a, _ta = register("ann")
    _cb, b, _tb = register("ben")
    with db.tx() as c:
        tokens.mint(c, a["id"], 10)
    with db.tx() as c:
        tokens.transfer(c, a["id"], b["id"], 4, "tip")
    assert _balance(a["id"]) == 6 and _balance(b["id"]) == 4
    assert _ledger_balance(a["id"]) == 6 and _ledger_balance(b["id"]) == 4   # I1


def test_burn_destroys_tokens_with_no_recipient(register):
    """T12: the out door. One debit, no credit -- the supply is smaller after."""
    _ca, a, _ta = register("burna")
    with db.tx() as c:
        tokens.mint(c, a["id"], 10)
    with db.tx() as c:
        entry = tokens.burn(c, a["id"], 4)
    assert entry["kind"] == "burn"
    assert entry["from_user_id"] == a["id"] and entry["to_user_id"] is None
    assert _balance(a["id"]) == 6
    assert _ledger_balance(a["id"]) == 6   # I1: a burn is an out with no in
    supply = db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN kind='earn' THEN amount ELSE -amount END),0) AS s "
        "FROM token_entries WHERE kind IN ('earn','burn')")["s"]
    assert int(supply) == 6                # I1b


def test_burn_beyond_balance_changes_nothing(register):
    _ca, a, _ta = register("burnb")
    with db.tx() as c:
        tokens.mint(c, a["id"], 3)
    with pytest.raises(tokens.InsufficientBalance):
        with db.tx() as c:
            tokens.burn(c, a["id"], 5)     # I9, same guard as transfer
    assert _balance(a["id"]) == 3
    assert db.query_one("SELECT COUNT(*) AS c FROM token_entries WHERE kind='burn'")["c"] == 0


def test_insufficient_balance_changes_nothing(register):
    _ca, a, _ta = register("ada")
    _cb, b, _tb = register("boo")
    with db.tx() as c:
        tokens.mint(c, a["id"], 3)
    with pytest.raises(tokens.InsufficientBalance):
        with db.tx() as c:
            tokens.transfer(c, a["id"], b["id"], 5, "tip")   # I9
    assert _balance(a["id"]) == 3 and _balance(b["id"]) == 0
    # No spend/tip entry was written.
    assert db.query_one("SELECT COUNT(*) AS c FROM token_entries WHERE kind='tip'")["c"] == 0


def test_concurrent_transfers_only_one_succeeds(register):
    _ca, a, _ta = register("race_a")
    _cb, b, _tb = register("race_b")
    with db.tx() as c:
        tokens.mint(c, a["id"], 100)
    results = []

    def worker():
        try:
            with db.tx() as c:
                tokens.transfer(c, a["id"], b["id"], 100, "tip")
            results.append("ok")
        except tokens.InsufficientBalance:
            results.append("fail")

    t1, t2 = threading.Thread(target=worker), threading.Thread(target=worker)
    t1.start(); t2.start(); t1.join(); t2.join()
    assert sorted(results) == ["fail", "ok"]         # atomic guard holds
    assert _balance(a["id"]) == 0 and _balance(b["id"]) == 100
    assert _ledger_balance(a["id"]) == 0             # I1 after contention


# ---- tip endpoint -----------------------------------------------------------

def test_tip_by_email_happy_path(register):
    ca, a, _ta = register("tipa")
    _cb, b, _tb = register("tipb", display_name="Tip B")
    with db.tx() as c:
        tokens.mint(c, a["id"], 5)
    r = ca.post("/api/tokens/tip",
                json={"to_email": "tipb@test.local", "amount": 3, "note": "thanks"})
    assert r.status_code == 201
    body = r.json()
    assert body["direction"] == "out" and body["amount"] == 3
    # Counterparty is the public identity only -- never the email.
    assert body["counterparty"] == {"id": b["id"], "display_name": "Tip B"}
    assert "email" not in body["counterparty"]
    assert _balance(a["id"]) == 2 and _balance(b["id"]) == 3


def test_tip_by_user_id_happy_path(register):
    ca, a, _ta = register("tipc")
    _cb, b, _tb = register("tipd", display_name="Tip D")
    with db.tx() as c:
        tokens.mint(c, a["id"], 5)
    r = ca.post("/api/tokens/tip", json={"to_user_id": b["id"], "amount": 2})
    assert r.status_code == 201
    body = r.json()
    assert body["direction"] == "out" and body["amount"] == 2
    assert body["counterparty"] == {"id": b["id"], "display_name": "Tip D"}
    assert _balance(a["id"]) == 3 and _balance(b["id"]) == 2


def test_tip_exactly_one_recipient_422(register):
    ca, a, _ta = register("one")
    _cb, b, _tb = register("two")
    with db.tx() as c:
        tokens.mint(c, a["id"], 5)
    # Neither recipient field -> 422.
    assert ca.post("/api/tokens/tip", json={"amount": 1}).status_code == 422
    # Both recipient fields -> 422.
    assert ca.post("/api/tokens/tip", json={
        "to_user_id": b["id"], "to_email": "two@test.local", "amount": 1,
    }).status_code == 422
    assert _balance(a["id"]) == 5 and _balance(b["id"]) == 0   # nothing moved


def test_tip_insufficient(register):
    ca, a, _ta = register("poor")
    _cb, b, _tb = register("rich")
    r = ca.post("/api/tokens/tip", json={"to_email": "rich@test.local", "amount": 1})
    assert r.status_code == 409 and r.json()["detail"] == "insufficient_balance"


def test_tip_self_and_unknown_and_bad_amount(register):
    ca, a, _ta = register("solo")
    with db.tx() as c:
        tokens.mint(c, a["id"], 5)
    # cannot_tip_self via both recipient forms
    assert ca.post("/api/tokens/tip", json={"to_email": "solo@test.local", "amount": 1}).status_code == 409
    assert ca.post("/api/tokens/tip", json={"to_user_id": a["id"], "amount": 1}).status_code == 409
    # unknown recipient via both forms
    assert ca.post("/api/tokens/tip", json={"to_email": "nobody@test.local", "amount": 1}).status_code == 404
    assert ca.post("/api/tokens/tip", json={"to_user_id": 999999, "amount": 1}).status_code == 404
    # bad amount
    assert ca.post("/api/tokens/tip", json={"to_email": "solo@test.local", "amount": 0}).status_code == 422


def test_someone_i_blocked_cannot_tip_me(register):
    """A tip carries a note, which its receiver reads in Wallet: a block means "stop reaching
    me", as with invites."""
    ana, a, _ta = register("tipana")
    ben, b, _tb = register("tipben")
    with db.tx() as c:
        tokens.mint(c, a["id"], 5)
        tokens.mint(c, b["id"], 5)
    assert ana.post(f"/api/users/{b['id']}/block").status_code == 200
    for to in [{"to_user_id": a["id"]}, {"to_email": "tipana@test.local"}]:
        r = ben.post("/api/tokens/tip", json={**to, "amount": 1, "note": "where do you live"})
        assert r.status_code == 409 and r.json()["detail"] == "cannot_tip", r.text
    assert _balance(a["id"]) == 5 and _balance(b["id"]) == 5
    assert [row["kind"] for row in ana.get("/api/tokens/ledger").json()] == ["earn"]
    # One way only: she may still thank him, and unblocked he may tip her again.
    assert ana.post("/api/tokens/tip", json={"to_user_id": b["id"], "amount": 1}).status_code == 201
    ana.delete(f"/api/users/{b['id']}/block")
    assert ben.post("/api/tokens/tip", json={"to_user_id": a["id"], "amount": 1}).status_code == 201


def test_a_note_from_someone_not_following_me_can_be_blocked(register):
    """I can block a follower from my followers list. A stranger's tip carries words I could not
    otherwise stop: my ledger's row says whether I have blocked them, and Wallet puts Block on it."""
    ana, a, _ta = register("noteana")
    ben, b, _tb = register("noteben")
    with db.tx() as c:
        tokens.mint(c, b["id"], 5)

    def give(**extra):
        r = ben.post("/api/tokens/tip", json={"to_user_id": a["id"], "amount": 1, **extra})
        assert r.status_code == 201, r.text
        assert r.json()["sender_blocked"] is None   # never on the sender's own row

    def newest():
        return ana.get("/api/tokens/ledger").json()[0]["sender_blocked"]

    give(note="where do you live")
    assert newest() is False
    ana.post(f"/api/users/{b['id']}/block")
    assert newest() is True
    ana.delete(f"/api/users/{b['id']}/block")
    give()                  # no words, nothing to stop
    assert newest() is None
    give(note="   ")
    assert newest() is None
    ben.post(f"/api/users/{a['id']}/follow")   # a follower is blocked from the followers list
    give(note="hello again")
    assert newest() is None


def test_ledger_lists_entries(register):
    ca, a, _ta = register("led")
    _cb, b, _tb = register("led2")
    with db.tx() as c:
        tokens.mint(c, a["id"], 5)
    ca.post("/api/tokens/tip", json={"to_email": "led2@test.local", "amount": 2})
    rows = ca.get("/api/tokens/ledger").json()
    kinds = {row["kind"] for row in rows}
    assert "earn" in kinds and "tip" in kinds
    assert rows[0]["created_at"]  # newest first, well-formed
    # No ledger row ever exposes an email.
    for row in rows:
        assert row["counterparty"] is None or "email" not in row["counterparty"]


def test_short_stints_at_an_event_are_rounded_together(register):
    """One scan backs every check-in a person makes at an event. Rounded one at a time, each half
    hour paid a token, so in and out ten times in five hours paid ten."""
    lead, lu, _ = register("stintlead")
    ben, bu, _ = register("stintben")
    eid = make_project(lead, expected_minutes=180)["events"][0]["id"]
    leader_saw(eid, lu, bu)
    paid = []
    for _ in range(3):
        part = check_in(ben, f"/api/events/{eid}/checkin").json()
        db.query("UPDATE participations SET checked_in_at = now() - interval '30 minutes' "
                 "WHERE user_id = %s AND checked_out_at IS NULL", (bu["id"],))
        r = ben.post(f"/api/participations/{part['my_open_participation']['id']}/checkout")
        assert r.status_code == 200, r.text
        paid.append(r.json()["tokens_awarded"])
    assert paid == [1, 0, 1]          # 30, 60 and 90 minutes in all: 1, 1 and 2 tokens
    assert _balance(bu["id"]) == 2


def test_two_check_ins_sent_at_once_leave_one_open(register, monkeypatch):
    """Each read that no other check-in was open and put in its own: one person at two events,
    earning at both."""
    lead, _lu, _ = register("racelead")
    ben, bu, _ = register("raceben")
    eids = [make_project(lead, title=t)["events"][0]["id"] for t in ("A", "B")]
    both, real = threading.Barrier(2), events.check_out_elsewhere

    def look_then_wait_for_the_other(c, user_id, event_id):
        closed = real(c, user_id, event_id)
        try:
            both.wait(timeout=5)     # both have looked before either puts its row in
        except threading.BrokenBarrierError:
            pass                     # the other is held back till this one is in
        return closed

    monkeypatch.setattr(events, "check_out_elsewhere", look_then_wait_for_the_other)
    answers = []
    sent = [threading.Thread(target=lambda e=e: answers.append(
        check_in(ben, f"/api/events/{e}/checkin").status_code)) for e in eids]
    for t in sent:
        t.start()
    for t in sent:
        t.join()
    # One may be told the other has already taken its place; neither crashes.
    assert len(answers) == 2 and set(answers) <= {200, 409}
    rows = db.query("SELECT checked_out_at FROM participations WHERE user_id = %s", (bu["id"],))
    assert len(rows) == 2
    assert [r["checked_out_at"] for r in rows].count(None) == 1
