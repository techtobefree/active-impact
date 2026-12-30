"""M1: registration, login, sessions, the current_user guard.

Auth is email + password; display_name is required at registration and is the
only public identity. Uses /api/tokens/ledger as a representative guarded
endpoint for the auth dependency (register/login responses already carry the
user, so no /me needed).
"""
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app import auth, db
from app.main import app


def test_register_returns_token_and_user(api):
    r = api.post("/api/auth/register", json={
        "email": "  Alice@Example.COM ", "password": "password123",
        "display_name": "Alice A"})
    assert r.status_code == 201
    data = r.json()
    assert data["token"]
    u = data["user"]
    assert u["email"] == "alice@example.com"      # trimmed + lowercased
    assert u["display_name"] == "Alice A"
    assert u["balance"] == 0
    assert "password_hash" not in u
    assert "username" not in u


def test_register_requires_display_name(api):
    r = api.post("/api/auth/register",
                 json={"email": "bob@example.com", "password": "password123"})
    assert r.status_code == 422


def test_duplicate_email_409(api):
    body = {"email": "carol@example.com", "password": "password123",
            "display_name": "Carol"}
    api.post("/api/auth/register", json=body)
    r = api.post("/api/auth/register", json=body)
    assert r.status_code == 409
    assert r.json()["detail"] == "email_taken"


def test_email_case_insensitive_duplicate(api):
    api.post("/api/auth/register", json={
        "email": "Dave@example.com", "password": "password123",
        "display_name": "Dave"})
    r = api.post("/api/auth/register", json={
        "email": "dave@EXAMPLE.com", "password": "password123",
        "display_name": "Dave 2"})
    assert r.status_code == 409
    assert r.json()["detail"] == "email_taken"


def test_display_names_need_not_be_unique(api):
    """Known MVP tradeoff: two accounts may share a display name."""
    r1 = api.post("/api/auth/register", json={
        "email": "sam1@example.com", "password": "password123",
        "display_name": "Sam"})
    r2 = api.post("/api/auth/register", json={
        "email": "sam2@example.com", "password": "password123",
        "display_name": "Sam"})
    assert r1.status_code == 201 and r2.status_code == 201


def test_login_ok_and_bad(api):
    api.post("/api/auth/register", json={
        "email": "erin@example.com", "password": "password123",
        "display_name": "Erin"})
    ok = api.post("/api/auth/login",
                  json={"email": "ERIN@Example.com", "password": "password123"})
    assert ok.status_code == 200 and ok.json()["token"]
    assert ok.json()["user"]["email"] == "erin@example.com"
    bad = api.post("/api/auth/login",
                   json={"email": "erin@example.com", "password": "wrongpass1"})
    assert bad.status_code == 401 and bad.json()["detail"] == "invalid_credentials"


def test_a_password_is_hashed_at_bcrypts_12_and_in_the_tests_at_its_least(api):
    """Production's cost is its own, read from no setting; the tests lower it (conftest), so
    a sign-in takes milliseconds however busy the box, not seconds against a page's waits."""
    api.post("/api/auth/register", json={
        "email": "cost@example.com", "password": "password123", "display_name": "Cost"})
    assert db.query_one("SELECT password_hash FROM users")["password_hash"].startswith("$2b$04$")
    app = subprocess.run(
        [sys.executable, "-c", "from app import auth; print(auth._hash_password('x')[:7])"],
        cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True, check=True)
    assert app.stdout == "$2b$12$\n"


def test_login_unknown_user_same_error(api):
    r = api.post("/api/auth/login",
                 json={"email": "ghost@example.com", "password": "password123"})
    assert r.status_code == 401 and r.json()["detail"] == "invalid_credentials"


def test_guard_requires_token(api):
    r = api.get("/api/tokens/ledger")
    assert r.status_code == 401 and r.json()["detail"] == "auth_required"


def test_logout_revokes_token(register):
    client, _user, token = register("frank")
    assert client.get("/api/tokens/ledger").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204
    # Old token now rejected.
    assert client.get("/api/tokens/ledger").status_code == 401


def test_expired_session_rejected(register):
    client, _user, token = register("grace")
    db.query("UPDATE sessions SET expires_at = now() - interval '1 day' WHERE token = %s", (token,))
    r = client.get("/api/tokens/ledger")
    assert r.status_code == 401 and r.json()["detail"] == "invalid_token"


def test_validation_bounds(api):
    def reg(email, password="password123", display_name="Val"):
        return api.post("/api/auth/register", json={
            "email": email, "password": password, "display_name": display_name})

    # malformed emails -> 422
    assert reg("no-at-sign.example.com").status_code == 422
    assert reg("no-domain@").status_code == 422
    assert reg("@no-local.example.com").status_code == 422
    assert reg("no-tld@example").status_code == 422
    assert reg("white space@example.com").status_code == 422
    assert reg("two@@example.com").status_code == 422
    # over 254 chars -> 422
    assert reg("x" * 250 + "@e.com").status_code == 422
    # 254 chars exactly is accepted
    local = "x" * (254 - len("@example.com"))
    assert reg(f"{local}@example.com").status_code == 201
    # password bounds: empty is rejected, a single character is now accepted
    assert reg("emptypw@example.com", password="").status_code == 422
    assert reg("onecharpw@example.com", password="x").status_code == 201
    assert reg("longpw@example.com", password="x" * 73).status_code == 422
    # display_name bounds: blank and >60 are rejected, 60 exactly is fine
    assert reg("dn1@example.com", display_name="   ").status_code == 422
    assert reg("dn2@example.com", display_name="x" * 61).status_code == 422
    assert reg("dn3@example.com", display_name="x" * 60).status_code == 201


# ---- a session kept: used, it lasts 400 days from then; its cookie outlives the page's storage

def _days_left(token):
    return db.query_one("SELECT extract(epoch FROM expires_at - now()) / 86400 AS days "
                        "FROM sessions WHERE token = %s", (token,))["days"]


def _cookie(response):
    [cookie] = [v for v in response.headers.get_list("set-cookie") if v.startswith("ai_session=")]
    return cookie


def _alive(token):
    return db.query_one("SELECT 1 FROM sessions WHERE token = %s", (token,)) is not None


def test_a_session_used_lasts_400_days_from_then(register):
    client, _user, token = register("heidi")
    assert 399 < _days_left(token) <= 400
    db.query("UPDATE sessions SET expires_at = now() + interval '2 days' WHERE token = %s", (token,))
    assert client.get("/api/tokens/ledger").status_code == 200
    assert 399 < _days_left(token) <= 400


def test_the_session_is_kept_in_a_cookie_no_script_reads(api):
    guest = api.post("/api/auth/guest")
    cookie = _cookie(guest)
    for part in (f"ai_session={guest.json()['token']};", "HttpOnly", "SameSite=lax",
                 "Path=/api/auth", f"Max-Age={400 * 86400}"):
        assert part in cookie
    assert "Secure" not in cookie                                   # over http, as here
    assert "Secure" in _cookie(TestClient(app, base_url="https://testserver").post("/api/auth/guest"))


def test_a_guest_whose_storage_was_emptied_gets_her_session_back(api):
    """No bearer, the cookie still sent: the same guest, not a new one. An expired one is not
    given back, and a page that was signed out asks for a fresh one."""
    first = api.post("/api/auth/guest").json()
    assert api.post("/api/auth/guest").json() == first

    fresh = api.post("/api/auth/guest", json={"fresh": True}).json()
    assert fresh["user"]["id"] != first["user"]["id"]
    assert api.post("/api/auth/guest").json() == fresh

    db.query("UPDATE sessions SET expires_at = now() - interval '1 day' WHERE token = %s",
             (fresh["token"],))
    assert api.post("/api/auth/guest").json()["user"]["id"] != fresh["user"]["id"]


def test_me_gives_the_cookie_to_a_session_made_before_there_was_one(register, api):
    client, _user, token = register("ivan")
    assert f"ai_session={token};" in _cookie(client.get("/api/me"))
    client.headers.pop("Authorization")
    assert client.post("/api/auth/guest").json()["token"] == token


def test_each_way_into_an_account_puts_its_session_in_the_cookie(api):
    body = {"email": "judy@example.com", "password": "password123"}
    registered = api.post("/api/auth/register", json={**body, "display_name": "Judy"})
    assert f"ai_session={registered.json()['token']};" in _cookie(registered)
    signed_in = api.post("/api/auth/login", json=body)
    assert f"ai_session={signed_in.json()['token']};" in _cookie(signed_in)
    for email in ("kim@example.com", "judy@example.com"):          # made, then merged into Judy's
        guest = api.post("/api/auth/guest", json={"fresh": True}).json()
        r = api.post("/api/auth/convert", json={**body, "email": email},
                     headers={"Authorization": "Bearer " + guest["token"]})
        assert r.status_code == 200, r.text
        assert f"ai_session={r.json()['token']};" in _cookie(r)


def test_signing_out_ends_the_cookies_session_too(api):
    body = {"email": "lee@example.com", "password": "password123"}
    token = api.post("/api/auth/register", json={**body, "display_name": "Lee"}).json()["token"]
    r = api.post("/api/auth/logout", headers={"Authorization": "Bearer " + token})
    assert r.status_code == 204
    assert 'ai_session="";' in _cookie(r) and "Max-Age=0" in _cookie(r)
    assert not _alive(token)

    token = api.post("/api/auth/login", json=body).json()["token"]
    assert api.post("/api/auth/logout").status_code == 204          # the page's storage already gone
    assert not _alive(token)


def test_guessing_a_password_stops_after_ten(api, register, monkeypatch):
    """Ten wrong passwords from one address for one email, then that pair is refused unread for
    15 minutes, at sign-in and at the guest's merge alike; another email is not held back."""
    now = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    register("alice")
    register("bob")
    wrong = {"email": "alice@test.local", "password": "nope"}
    right = {"email": "alice@test.local", "password": "password123"}
    for _ in range(9):
        assert api.post("/api/auth/login", json=wrong).status_code == 401
    assert api.post("/api/auth/login", json=right).status_code == 200  # a success starts over
    api.cookies.clear()
    for _ in range(10):
        assert api.post("/api/auth/login", json=wrong).status_code == 401

    r = api.post("/api/auth/login", json=right)
    assert r.status_code == 429 and r.json()["detail"] == "too_many_tries"
    token = api.post("/api/auth/guest").json()["token"]
    r = api.post("/api/auth/convert", json={**right, "sign_in": True},
                 headers={"Authorization": "Bearer " + token})
    assert r.status_code == 429 and r.json()["detail"] == "too_many_tries"
    r = api.post("/api/auth/login", json={"email": "bob@test.local", "password": "password123"})
    assert r.status_code == 200

    now[0] += 15 * 60
    assert api.post("/api/auth/login", json=right).status_code == 200
