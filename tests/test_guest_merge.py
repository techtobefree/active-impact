"""A guest merges into the account it turns out to be (intent.md, One feed;
docs/issues/GUEST_MERGE_FK.md).

Built from the schema, not from a list: every column whose foreign key points at
users is read from Postgres, the guest is given a row in each, and the merge must
leave none behind, lose none and double none. A table added later that points at
users fails here until the guest is given a row in it, and so until the merge
carries it.
"""
import base64

from fastapi.testclient import TestClient

from app import db
from app.main import app
from tests.conftest import check_in, soon

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00").decode()


def _client(token):
    c = TestClient(app)
    c.headers.update({"Authorization": "Bearer " + token})
    return c


def _guest(api):
    data = api.post("/api/auth/guest").json()
    return _client(data["token"]), data["user"]


def _user_columns():
    """Every (table, column) whose foreign key points at users.id."""
    return [(r["t"], r["col"]) for r in db.query(
        "SELECT k.conrelid::regclass::text AS t, a.attname AS col "
        "FROM pg_constraint k "
        "JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = ANY(k.conkey) "
        "WHERE k.contype = 'f' AND k.confrelid = 'users'::regclass ORDER BY 1, 2")]


def _counts(uid):
    return {(t, col): db.query_one(f"SELECT count(*) AS n FROM {t} WHERE {col} = %s",
                                   (uid,))["n"]
            for t, col in _user_columns()}


def _project(client, title, minutes=60):
    r = client.post("/api/projects", json={
        "title": title, "location_text": "The Park", "starts_at": soon(),
        "expected_minutes": minutes})
    assert r.status_code == 201, r.text
    return r.json()


def _merge(guest, email):
    return guest.post("/api/auth/convert",
                      json={"email": email, "password": "password123"})


def _ledger_sum(uid):
    return db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN to_user_id = %s THEN amount ELSE 0 END), 0) "
        "     - COALESCE(SUM(CASE WHEN from_user_id = %s THEN amount ELSE 0 END), 0) AS s "
        "FROM token_entries", (uid, uid))["s"]


def test_a_guest_with_something_everywhere_merges_whole(api, register):
    lead, _, _ = register("lead")
    june, june_user, _ = register("june")
    omar, omar_user, _ = register("omar")
    p = _project(lead, "Park cleanup")
    ev = p["events"][0]["id"]
    guest, g = _guest(api)
    me = lambda c: c.get("/api/me").json()  # noqa: E731

    # Omar has something to tip with and something to redeem.
    check_in(omar, f"/api/events/{ev}/checkin")
    db.query("UPDATE participations SET checked_in_at = now() - interval '2 hours' "
             "WHERE user_id = %s", (omar_user["id"],))
    pid = omar.get(f"/api/events/{ev}").json()["my_open_participation"]["id"]
    assert omar.post(f"/api/participations/{pid}/checkout").status_code == 200
    mug = omar.post("/api/catalog", json={"kind": "offer", "title": "Mug",
                                          "price_tokens": 1}).json()
    rec = omar.post("/api/service_records", json={
        "caption": "Omar's bags", "content_type": "image/png", "data_base64": PNG}).json()

    # June's phone guest: RSVPs, signs the waiver and checks in, earns, spends.
    assert guest.post(f"/api/events/{ev}/rsvp").status_code == 200
    assert check_in(guest, f"/api/events/{ev}/checkin").status_code == 200
    db.query("UPDATE participations SET checked_in_at = now() - interval '2 hours' "
             "WHERE user_id = %s", (g["id"],))
    gp = guest.get(f"/api/events/{ev}").json()["my_open_participation"]["id"]
    assert guest.post(f"/api/participations/{gp}/checkout").status_code == 200
    assert guest.post("/api/tokens/tip", json={"to_user_id": omar_user["id"],
                                               "amount": 1}).status_code == 201
    assert omar.post("/api/tokens/tip", json={"to_user_id": g["id"],
                                              "amount": 1}).status_code == 201
    assert guest.post(f"/api/catalog/{mug['id']}/claim").status_code == 201
    assert guest.post("/api/catalog", json={"kind": "need",
                                            "title": "Gloves"}).status_code == 201
    assert guest.post("/api/service_records", json={
        "caption": "Six bags", "content_type": "image/png", "data_base64": PNG,
        "event_id": ev}).status_code == 201
    assert guest.post(f"/api/service_records/{rec['id']}/cheer").status_code == 200
    assert guest.post(f"/api/service_records/{rec['id']}/report").status_code == 204
    assert guest.post(f"/api/projects/{p['id']}/follow").status_code == 200
    assert guest.post(f"/api/users/{omar_user['id']}/follow").status_code == 200
    assert omar.post(f"/api/users/{g['id']}/follow").status_code == 200
    # Invites before blocks: nobody can invite someone who has blocked them.
    assert guest.post(f"/api/projects/{p['id']}/invite",
                      json={"user_ids": [omar_user["id"]]}).json() == {"invited": 1}
    assert omar.post(f"/api/projects/{p['id']}/invite",
                     json={"user_ids": [g["id"]]}).json() == {"invited": 1}
    assert guest.post(f"/api/users/{omar_user['id']}/block").status_code == 200
    assert omar.post(f"/api/users/{g['id']}/block").status_code == 200
    assert check_in(guest, f"/api/scan/{me(omar)['qr_token']}/{ev}/confirm").status_code == 201
    assert check_in(omar, f"/api/scan/{me(guest)['qr_token']}/{ev}/confirm").status_code == 201
    assert guest.post("/api/push/subscribe", json={
        "endpoint": "https://push.example/june-phone", "p256dh": "k",
        "auth": "a"}).status_code == 201
    _project(guest, "Beach cleanup")

    guest_had = _counts(g["id"])
    empty = [f"{t}.{col}" for (t, col), n in guest_had.items() if n == 0]
    assert not empty, f"give the guest a row in {empty}, so the merge is shown to carry it"
    june_had = _counts(june_user["id"])
    balance = me(june)["balance"] + me(guest)["balance"]
    assert me(guest)["balance"] > 0

    r = _merge(guest, "june@test.local")
    assert r.status_code == 200, r.text
    assert r.json()["user"]["id"] == june_user["id"]
    assert r.json()["user"]["balance"] == balance

    # The guest is gone and nothing points at it.
    assert db.query_one("SELECT 1 FROM users WHERE id = %s", (g["id"],)) is None
    assert {k: n for k, n in _counts(g["id"]).items() if n} == {}
    # Everything it had is June's: nothing lost. Its sessions end with it, and the
    # phone holds the one new session the merge hands back.
    expected = {k: june_had[k] + guest_had[k] for k in guest_had}
    expected[("sessions", "user_id")] = june_had[("sessions", "user_id")] + 1
    assert _counts(june_user["id"]) == expected

    # Her wallet: the guest's tokens and history are hers, and the ledger agrees (I1).
    june = _client(r.json()["token"])
    assert me(june)["balance"] == balance == _ledger_sum(june_user["id"])
    assert {e["kind"] for e in june.get("/api/tokens/ledger").json()} == {"earn", "tip", "burn"}
    # The roster names June for the shift the guest worked.
    roster = lead.get(f"/api/events/{ev}/roster").json()["participations"]
    assert {x["user"]["id"] for x in roster} == {june_user["id"], omar_user["id"]}


def test_what_both_already_had_is_kept_once(api, register):
    lead, _, _ = register("lead")
    june, june_user, _ = register("june")
    omar, omar_user, _ = register("omar")
    p = _project(lead, "Park cleanup")
    ev = p["events"][0]["id"]
    guest, g = _guest(api)
    j = june_user["id"]

    # Both checked in at the same event, the guest first.
    assert check_in(guest, f"/api/events/{ev}/checkin").status_code == 200
    db.query("UPDATE participations SET checked_in_at = now() - interval '20 minutes' "
             "WHERE user_id = %s", (g["id"],))
    assert check_in(june, f"/api/events/{ev}/checkin").status_code == 200
    first = db.query_one("SELECT checked_in_at FROM participations WHERE user_id = %s",
                         (g["id"],))["checked_in_at"]
    for c in (guest, june):
        assert c.post(f"/api/events/{ev}/rsvp").status_code == 200
        assert c.post(f"/api/projects/{p['id']}/follow").status_code == 200
        assert c.post(f"/api/users/{omar_user['id']}/follow").status_code == 200
        assert c.post(f"/api/users/{omar_user['id']}/block").status_code == 200
        assert c.post(f"/api/projects/{p['id']}/invite",
                      json={"user_ids": [omar_user["id"]]}).json() == {"invited": 1}
    # And rows between the two of them, which would have June name herself.
    assert guest.post(f"/api/users/{j}/follow").status_code == 200
    assert june.post(f"/api/users/{g['id']}/block").status_code == 200
    assert june.post(f"/api/projects/{p['id']}/invite",
                     json={"user_ids": [g["id"]]}).json() == {"invited": 1}
    qr = guest.get("/api/me").json()["qr_token"]
    assert check_in(june, f"/api/scan/{qr}/{ev}/confirm").status_code == 201

    r = _merge(guest, "june@test.local")
    assert r.status_code == 200, r.text

    one = lambda sql: db.query_one(sql, (j,))["n"]  # noqa: E731
    assert one("SELECT count(*) AS n FROM rsvps WHERE user_id = %s") == 1
    assert one("SELECT count(*) AS n FROM follows WHERE user_id = %s") == 1
    assert one("SELECT count(*) AS n FROM user_follows WHERE follower_id = %s") == 1
    assert one("SELECT count(*) AS n FROM blocks WHERE blocker_id = %s") == 1
    assert one("SELECT count(*) AS n FROM invites WHERE inviter_id = %s") == 1
    assert db.query_one("SELECT count(*) AS n FROM attestations")["n"] == 0
    # One person, one shift: the earlier check-in stands.
    open_rows = db.query("SELECT checked_in_at FROM participations "
                         "WHERE user_id = %s AND checked_out_at IS NULL", (j,))
    assert [x["checked_in_at"] for x in open_rows] == [first]
