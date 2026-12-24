"""Regression tests for the adversarial-review findings.

- Concurrent/double checkout must mint exactly once (the blocker).
- Tip with a bad catalog_item_id -> 404, not a 500 FK violation.
- PATCH catalog with an explicit null NOT-NULL field -> no-op, not a 500.
"""
import threading

from app import db, tokens
from tests.conftest import back_in_sql, soon


def _balance(uid):
    return db.query_one("SELECT balance FROM users WHERE id=%s", (uid,))["balance"]


def _open_participation(user_id, minutes_ago, expected_minutes=90, code="rev-code", scanned_id=None):
    """A backdated OPEN participation (+ its project/event/waiver) via direct SQL. It is
    BACKED (it earns at check-out) when ``scanned_id`` is a second user its person, leading
    the project, has scanned."""
    with db.tx() as c:
        pr = c.execute(
            "INSERT INTO projects(owner_id,title) VALUES (%s,'P') RETURNING id",
            (user_id,),
        ).fetchone()
        ev = c.execute(
            "INSERT INTO events(project_id,starts_at,expected_minutes,location_text,checkin_code) "
            "VALUES (%s, now(), %s, 'L', %s) RETURNING id",
            (pr["id"], expected_minutes, code),
        ).fetchone()
        w = c.execute(
            "INSERT INTO waivers(project_id,version,text) VALUES (%s,1,'w') RETURNING id",
            (pr["id"],),
        ).fetchone()
        part = c.execute(
            "INSERT INTO participations(event_id,user_id,waiver_id,checked_in_at) "
            "VALUES (%s,%s,%s, now() - make_interval(mins => %s)) RETURNING id, checked_in_at",
            (ev["id"], user_id, w["id"], minutes_ago),
        ).fetchone()
    if scanned_id:
        back_in_sql(pr["id"], ev["id"], user_id, scanned_id)
    return {"id": part["id"], "user_id": user_id, "checked_in_at": part["checked_in_at"],
            "expected_minutes": expected_minutes, "event_id": ev["id"], "project_id": pr["id"]}


def test_double_checkout_does_not_double_mint(register):
    _c, u, _t = register("revdbl")
    _cs, su, _ = register("revdblscanned")
    p = _open_participation(u["id"], 90, code="rev-code-1", scanned_id=su["id"])
    with db.tx() as c:
        assert tokens.do_checkout(c, dict(p)) is not None
    with db.tx() as c:
        assert tokens.do_checkout(c, dict(p)) is None   # guarded: second mints nothing
    e = db.query_one(
        "SELECT COUNT(*) AS c, COALESCE(SUM(amount),0) AS s "
        "FROM token_entries WHERE participation_id=%s AND kind='earn'", (p["id"],))
    assert e["c"] == 1 and int(e["s"]) == 2
    assert _balance(u["id"]) == 2                        # not 4


def test_concurrent_checkout_mints_once(register):
    _c, u, _t = register("revrace")
    _cs, su, _ = register("revracescanned")
    p = _open_participation(u["id"], 90, code="rev-code-2", scanned_id=su["id"])
    results = []

    def worker():
        with db.tx() as c:
            results.append("minted" if tokens.do_checkout(c, dict(p)) else "noop")

    t1, t2 = threading.Thread(target=worker), threading.Thread(target=worker)
    t1.start(); t2.start(); t1.join(); t2.join()
    assert sorted(results) == ["minted", "noop"]         # exactly one winner
    e = db.query_one(
        "SELECT COUNT(*) AS c FROM token_entries WHERE participation_id=%s AND kind='earn'", (p["id"],))
    assert e["c"] == 1
    assert _balance(u["id"]) == 2


def test_checkout_endpoint_second_call_409(register):
    client, u, _t = register("revapi")
    _cs, su, _ = register("revapiscanned")
    p = _open_participation(u["id"], 90, code="rev-code-3", scanned_id=su["id"])
    r1 = client.post(f"/api/participations/{p['id']}/checkout")
    assert r1.status_code == 200 and r1.json()["tokens_awarded"] == 2
    r2 = client.post(f"/api/participations/{p['id']}/checkout")
    assert r2.status_code == 409 and r2.json()["detail"] == "already_checked_out"
    assert _balance(u["id"]) == 2


def test_tip_bad_catalog_item_id_is_404_not_500(register):
    ca, a, _ = register("revtipa")
    _cb, b, _ = register("revtipb")
    with db.tx() as c:
        tokens.mint(c, a["id"], 5)
    r = ca.post("/api/tokens/tip",
                json={"to_email": "revtipb@test.local", "amount": 1, "catalog_item_id": 999999})
    assert r.status_code == 404
    assert _balance(a["id"]) == 5 and _balance(b["id"]) == 0   # nothing moved


def test_patch_catalog_null_field_is_noop_not_500(register):
    client, _u, _ = register("revedit")
    item = client.post("/api/catalog",
                       json={"kind": "offer", "title": "Original", "price_tokens": 5}).json()
    r = client.patch(f"/api/catalog/{item['id']}", json={"title": None})
    assert r.status_code == 200
    assert r.json()["title"] == "Original"


def test_i2_ledger_written_only_by_tokens_module():
    """I2 (structural): only app/tokens.py may write token_entries or users.balance."""
    import pathlib

    app_dir = pathlib.Path(__file__).resolve().parent.parent / "app"
    offenders = []
    for f in sorted(app_dir.glob("*.py")):
        if f.name == "tokens.py":
            continue
        src = f.read_text().lower()
        if "insert into token_entries" in src:
            offenders.append(f"{f.name}: inserts token_entries")
        if "set balance" in src:  # e.g. "UPDATE users SET balance = balance + ..."
            offenders.append(f"{f.name}: writes users.balance")
    assert not offenders, offenders


def test_a_year_at_either_end_is_refused_not_stored(register):
    """Such a date was stored, then failed every list that read it: the hour before a start, or
    the shift to another zone, left Python's years. Only SQL undid it."""
    ca, _u, _ = register("revdate")
    event = {"location_text": "L", "expected_minutes": 60, "starts_at": soon()}
    project = ca.post("/api/projects", json={"title": "P", **event}).json()
    pid, eid = project["id"], project["events"][0]["id"]
    need = {"kind": "need", "title": "N"}
    item = ca.post("/api/catalog", json=need).json()
    takes_a_date = (
        (ca.post, "/api/projects", {"title": "P", **event}, "starts_at"),
        (ca.post, f"/api/projects/{pid}/events", event, "starts_at"),
        (ca.patch, f"/api/events/{eid}", {}, "starts_at"),
        (ca.post, "/api/catalog", need, "open_until"),
        (ca.patch, f"/api/catalog/{item['id']}", {}, "open_until"),
    )
    for when in ("9999-12-31T23:59:59-12:00", "0001-01-01T00:00:00Z"):
        for send, path, body, field in takes_a_date:
            r = send(path, json={**body, field: when})
            assert r.status_code == 422, (path, when, r.status_code)
            assert r.json()["detail"][0]["loc"] == ["body", field], r.text
    for path in ("/api/projects", "/api/catalog", f"/api/events/{eid}"):
        assert ca.get(path).status_code == 200, path
