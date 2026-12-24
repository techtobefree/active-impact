"""PUSH.md — Web Push: subscriptions, keys, and who a buzz reaches.

The transport itself (ECDH + AES-GCM to a real push service) is pywebpush's job
and is not re-tested here. What IS ours, and what these cover: the keys are
stable, a device registers exactly once, a dead subscription is dropped, and
**the people who get pushed are exactly the people the bell counts** — the one
rule that must not drift between the two transports.
"""
import pytest

from app import db, push

from tests.test_events import make_project
from tests.test_feed_matching import _now_event
from tests.conftest import check_in


def _sub(client, endpoint="https://fcm.googleapis.com/fcm/send/abc", p256dh="key-abc", auth="auth-abc"):
    return client.post("/api/push/subscribe", json={
        "endpoint": endpoint, "p256dh": p256dh, "auth": auth,
    })


# ---- keys (P-I1) ------------------------------------------------------------

def test_the_vapid_key_is_minted_once_and_stays_put(register):
    """Every subscription a browser holds is bound to this key: if it changed,
    every device would go silent without a word."""
    client, _, _ = register("ana")
    first = client.get("/api/push/key").json()["public_key"]
    second = client.get("/api/push/key").json()["public_key"]
    assert first and first == second
    # …and it survives a fresh read of the module's state, because it is in the DB.
    assert push.keys()[1] == first
    assert db.query_one("SELECT count(*) AS c FROM app_keys")["c"] == 2


def test_the_public_key_is_a_usable_application_server_key(register):
    """base64url of an uncompressed P-256 point: 65 bytes -> 87 chars, no padding."""
    client, _, _ = register("ana")
    key = client.get("/api/push/key").json()["public_key"]
    assert len(key) == 87
    assert "=" not in key and "+" not in key and "/" not in key


# ---- subscribing (P-I4) -----------------------------------------------------

def test_subscribe_then_status_then_unsubscribe(register):
    client, _, _ = register("ana")
    assert client.get("/api/push/status?endpoint=https://fcm.googleapis.com/fcm/send/abc").json() == {
        "subscribed": False}
    assert _sub(client).status_code == 201
    assert client.get("/api/push/status?endpoint=https://fcm.googleapis.com/fcm/send/abc").json() == {
        "subscribed": True}
    r = client.post("/api/push/unsubscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/abc"})
    assert r.json() == {"subscribed": False}
    assert client.get("/api/push/status?endpoint=https://fcm.googleapis.com/fcm/send/abc").json() == {
        "subscribed": False}


def test_subscribing_twice_is_one_device(register):
    client, _, _ = register("ana")
    _sub(client)
    _sub(client, p256dh="rotated", auth="rotated")
    rows = db.query("SELECT * FROM push_subscriptions")
    assert len(rows) == 1
    assert rows[0]["p256dh"] == "rotated"     # the newest keys win


def test_a_shared_phone_moves_to_whoever_signs_in(register):
    """P-I4: the endpoint IS the device. It must never keep notifying its
    previous owner after somebody else signs in on it."""
    ana, ana_u, _ = register("ana")
    ben, ben_u, _ = register("ben")
    _sub(ana, endpoint="https://fcm.googleapis.com/fcm/send/phone")
    _sub(ben, endpoint="https://fcm.googleapis.com/fcm/send/phone")
    rows = db.query("SELECT user_id FROM push_subscriptions")
    assert [r["user_id"] for r in rows] == [ben_u["id"]]


def test_one_person_can_have_several_devices(register):
    client, user, _ = register("ana")
    _sub(client, endpoint="https://fcm.googleapis.com/fcm/send/phone")
    _sub(client, endpoint="https://fcm.googleapis.com/fcm/send/laptop")
    assert db.query_one("SELECT count(*) AS c FROM push_subscriptions")["c"] == 2


# ---- an endpoint is on a browser's push service, or is none -----------------

def test_a_device_subscribes_on_its_browsers_push_service(register):
    client, _, _ = register("ana")
    for endpoint in ("https://fcm.googleapis.com/fcm/send/abc",           # Chrome, Android
                     "https://updates.push.services.mozilla.com/wpush/v2/abc",  # Firefox
                     "https://web.push.apple.com/QGuQyavXutnMH",            # Safari
                     "https://wns2-par02p.notify.windows.com/w/?token=abc"):  # Edge
        assert _sub(client, endpoint=endpoint).status_code == 201, endpoint
    assert db.query_one("SELECT count(*) AS c FROM push_subscriptions")["c"] == 4


def test_an_endpoint_on_no_push_service_is_refused(register):
    """The app POSTs to every endpoint it holds: one anyone could name would have the box post
    to any address, its own private ones included."""
    client, _, _ = register("ana")
    for endpoint in ("http://127.0.0.1:8000/api/auth/guest", "https://169.254.169.254/latest",
                     "https://localhost/push", "https://10.0.0.5/push",
                     "http://fcm.googleapis.com/fcm/send/abc",             # not https
                     "https://fcm.googleapis.com:8443/fcm/send/abc",       # not its port
                     "https://fcm.googleapis.com.evil.example/fcm/send/abc",
                     "https://evil.example/fcm.googleapis.com",
                     "https://push.apple.com/abc",                         # no host of Apple's
                     "https://evil.example\\x.push.apple.com/abc",
                     "https://me@fcm.googleapis.com/fcm/send/abc",
                     "https://evil.example\\@fcm.googleapis.com/fcm/send/abc",
                     "fcm.googleapis.com/fcm/send/abc", ""):
        r = _sub(client, endpoint=endpoint)
        assert r.status_code == 422, endpoint
    assert db.query_one("SELECT count(*) AS c FROM push_subscriptions")["c"] == 0


def test_a_stored_endpoint_on_no_push_service_is_sent_nothing(monkeypatch, register):
    """A row stored before the rule (or put there by hand) never gets the box's POST."""
    sent = []
    monkeypatch.setattr(push, "webpush", lambda **kw: sent.append(kw["subscription_info"]))
    _, ana_u, _ = register("ana")
    with db.tx() as c:
        c.execute("INSERT INTO push_subscriptions(user_id, endpoint, p256dh, auth) "
                  "VALUES (%s, 'http://127.0.0.1:8000/api/auth/guest', 'k', 'a')", (ana_u["id"],))
    push._deliver({"endpoint": "http://127.0.0.1:8000/api/auth/guest", "p256dh": "k", "auth": "a"},
                  {"title": "t"}, "pem", "https://example.test")
    push._deliver({"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "p256dh": "k",
                   "auth": "a"}, {"title": "t"}, "pem", "https://example.test")
    assert [s["endpoint"] for s in sent] == ["https://fcm.googleapis.com/fcm/send/abc"]


def test_a_world_names_its_own_push_service(monkeypatch, register):
    """The sim's world is its people's push service, at a loopback address: the one setting it
    sets (PUSH_SERVICE) makes that one more, and nothing else; production never sets it."""
    client, _, _ = register("ana")
    assert _sub(client, endpoint="http://127.0.0.1:5555/push/abc").status_code == 422
    monkeypatch.setenv("PUSH_SERVICE", "http://127.0.0.1:5555")
    assert _sub(client, endpoint="http://127.0.0.1:5555/push/abc").status_code == 201
    assert _sub(client, endpoint="http://127.0.0.1:5556/push/abc").status_code == 422
    assert _sub(client, endpoint="https://fcm.googleapis.com/fcm/send/abc").status_code == 201


def test_unsubscribing_someone_elses_device_does_nothing(register):
    ana, _, _ = register("ana")
    ben, _, _ = register("ben")
    _sub(ana, endpoint="https://fcm.googleapis.com/fcm/send/ana-phone")
    ben.post("/api/push/unsubscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/ana-phone"})
    assert db.query_one("SELECT count(*) AS c FROM push_subscriptions")["c"] == 1


# ---- who gets buzzed (P-I2) -------------------------------------------------

def test_followers_devices_are_the_recipients(register):
    ana, ana_u, _ = register("ana")
    ben, ben_u, _ = register("ben")
    ben.post(f"/api/users/{ana_u['id']}/follow")
    _sub(ben, endpoint="https://fcm.googleapis.com/fcm/send/ben")
    assert [s["endpoint"] for s in push.recipients(ana_u["id"], "rsvp", None)] == ["https://fcm.googleapis.com/fcm/send/ben"]


def test_a_stranger_is_not_a_recipient(register):
    ana, ana_u, _ = register("ana")
    ben, _, _ = register("ben")
    _sub(ben, endpoint="https://fcm.googleapis.com/fcm/send/ben")     # subscribed, but follows nobody
    assert push.recipients(ana_u["id"], "rsvp", None) == []


def test_i_am_never_buzzed_by_my_own_actions(register):
    ana, ana_u, _ = register("ana")
    _sub(ana, endpoint="https://fcm.googleapis.com/fcm/send/ana")
    assert push.recipients(ana_u["id"], "rsvp", None) == []


def test_notifications_off_means_no_buzz(register):
    """One switch governs both transports (P7) — the bell and the phone."""
    ana, ana_u, _ = register("ana")
    ben, ben_u, _ = register("ben")
    ben.post(f"/api/users/{ana_u['id']}/follow")
    _sub(ben, endpoint="https://fcm.googleapis.com/fcm/send/ben")
    ben.patch("/api/me", json={"notify_activity": False})
    assert push.recipients(ana_u["id"], "rsvp", None) == []


def test_a_blocked_follower_is_never_buzzed(register):
    """P-I2: the buzz obeys the same block the badge does."""
    ana, ana_u, _ = register("ana")
    ben, ben_u, _ = register("ben")
    ben.post(f"/api/users/{ana_u['id']}/follow")
    _sub(ben, endpoint="https://fcm.googleapis.com/fcm/send/ben")
    ana.post(f"/api/users/{ben_u['id']}/block")
    assert push.recipients(ana_u["id"], "rsvp", None) == []


def test_push_recipients_match_the_bell_exactly(register):
    """The invariant that matters most: a badge and a buzz that disagree would be
    a bug nobody could explain."""
    ana, ana_u, _ = register("ana")
    watchers = []
    for name in ("ben", "cara", "dee"):
        c, u, _ = register(name)
        c.post(f"/api/users/{ana_u['id']}/follow")
        _sub(c, endpoint=f"https://fcm.googleapis.com/fcm/send/{name}")
        watchers.append((name, c, u))
    # dee turns notifications off; cara gets blocked.
    watchers[2][1].patch("/api/me", json={"notify_activity": False})
    ana.post(f"/api/users/{watchers[1][2]['id']}/block")

    p, ev = _now_event(ana)
    check_in(ana, f"/api/events/{ev['id']}/checkin")

    buzzed = {s["endpoint"].rsplit("/", 1)[-1] for s in push.recipients(ana_u["id"], "rsvp", None)}
    belled = {name for name, c, _ in watchers
              if c.get("/api/notifications").json()["unread"] > 0}
    assert buzzed == belled == {"ben"}


# ---- delivery (P-I3, P-I5) --------------------------------------------------

def test_a_dead_subscription_is_deleted(monkeypatch, register):
    """404/410 means the browser threw it away. Drop it rather than failing on it
    forever -- self-healing, with no cron."""
    from pywebpush import WebPushException

    client, _, _ = register("ana")
    _sub(client, endpoint="https://fcm.googleapis.com/fcm/send/dead")

    class Gone:
        status_code = 410

    def boom(**kwargs):
        raise WebPushException("gone", response=Gone())

    monkeypatch.setattr(push, "webpush", boom)
    push._deliver(
        {"endpoint": "https://fcm.googleapis.com/fcm/send/dead", "p256dh": "x", "auth": "y"},
        {"title": "t"}, "pem", "https://example.test",
    )
    assert db.query_one("SELECT count(*) AS c FROM push_subscriptions")["c"] == 0


def test_a_transient_failure_keeps_the_subscription(monkeypatch, register):
    from pywebpush import WebPushException

    client, _, _ = register("ana")
    _sub(client, endpoint="https://fcm.googleapis.com/fcm/send/flaky")

    class Down:
        status_code = 503

    def boom(**kwargs):
        raise WebPushException("service down", response=Down())

    monkeypatch.setattr(push, "webpush", boom)
    push._deliver(
        {"endpoint": "https://fcm.googleapis.com/fcm/send/flaky", "p256dh": "x", "auth": "y"},
        {"title": "t"}, "pem", "https://example.test",
    )
    assert db.query_one("SELECT count(*) AS c FROM push_subscriptions")["c"] == 1


def test_checking_in_still_works_when_push_is_broken(monkeypatch, register):
    """P-I5: a push must never fail the action that caused it."""
    ana, ana_u, _ = register("ana")
    ben, _, _ = register("ben")
    ben.post(f"/api/users/{ana_u['id']}/follow")
    _sub(ben, endpoint="https://fcm.googleapis.com/fcm/send/ben")

    def explode(*a, **kw):
        raise RuntimeError("push service on fire")

    monkeypatch.setattr(push, "recipients", explode)
    p, ev = _now_event(ana)
    r = check_in(ana, f"/api/events/{ev['id']}/checkin")
    assert r.status_code == 200
    assert r.json()["my_open_participation"] is not None


def test_a_notification_says_who_did_what_and_where(monkeypatch, register):
    sent = []
    monkeypatch.setattr(push, "_deliver",
                        lambda sub, payload, pem, subject: sent.append(payload))
    ana, ana_u, _ = register("ana", display_name="Ana Fields")
    ben, _, _ = register("ben")
    ben.post(f"/api/users/{ana_u['id']}/follow")
    _sub(ben, endpoint="https://fcm.googleapis.com/fcm/send/ben")

    p = make_project(ana, title="Riverside Cleanup")
    ev = p["events"][0]["id"]
    ana.post(f"/api/events/{ev}/rsvp")
    push._pool.shutdown(wait=True)          # the fan-out runs off the request path

    assert sent == [{
        "title": "Ana Fields",
        "body": "is going to Riverside Cleanup",
        "url": f"#/events/{ev}",
    }]


def test_a_push_reaches_the_device_encrypted_to_its_keys(monkeypatch, register):
    """The real send, end to end but for the push service: pywebpush, signed with the app's
    own stored key, posts to the device's endpoint, and only that device's keys open it.
    (Every send failed once, the stored PEM refused by py_vapid, with nothing but a log line.)"""
    import base64
    import json
    import os
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import http_ece
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    device, secret = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    got = []

    class PushService(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append((self.headers["Crypto-Key"], http_ece.decrypt(
                body, private_key=device, auth_secret=secret,
                version=self.headers["Content-Encoding"])))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *_):
            pass

    service = ThreadingHTTPServer(("127.0.0.1", 0), PushService)
    threading.Thread(target=service.serve_forever, daemon=True).start()
    monkeypatch.setenv("PUSH_SERVICE", f"http://127.0.0.1:{service.server_port}")  # as a world's
    try:
        register("ana")
        public = push.keys()[1]
        push._deliver({
            "endpoint": f"http://127.0.0.1:{service.server_port}/push/1",
            "p256dh": b64(device.public_key().public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)),
            "auth": b64(secret),
        }, {"title": "Ana Fields", "body": "is going to Riverside Cleanup"}, push._signer(),
            push._subject())
    finally:
        service.shutdown()
    [(signed, plain)] = got
    assert f"p256ecdsa={public}" in signed  # VAPID: the key browsers subscribed with
    assert json.loads(plain) == {"title": "Ana Fields", "body": "is going to Riverside Cleanup"}


@pytest.fixture(autouse=True)
def _fresh_pool():
    """Each test that shuts the pool down gets a working one back."""
    yield
    from concurrent.futures import ThreadPoolExecutor
    if push._pool._shutdown:
        push._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="push")
