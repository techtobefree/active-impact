"""Whoever said they are coming is told when the event moves or is called off (S20).

Without it a student who needs the hours turns up to nobody (human, 12-24). The news is
in the bell and on the phone: a changed time or place as "moved", a close before the
start as "called off", which the event then says of itself. Only what happened after
their RSVP is news to them, and the project's organizers, who make the change, are told
nothing.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from playwright.sync_api import expect

from app import db, push
from tests.conftest import check_in, choose_name, soon
from tests.test_claim_news import _FAKE_PUSH
from tests.test_invites import _fresh_pool, _restore_pool  # noqa: F401 - pushes run in a pool
from tests.test_rsvp import first_event, make_project


def _later(days=1):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def _going(register, **project):
    """Rosa's project tomorrow and June, who said she is coming."""
    rosa, _r, _ = register("rosa_told")
    june, ju, token = register("june_told")
    p = make_project(rosa, starts_at=_later(), **project)
    eid = first_event(p)["id"]
    assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
    return rosa, june, ju, eid, token


def _bell(client):
    got = client.get("/api/notifications").json()
    return got["unread"], [(i["kind"], i.get("project") and i["project"]["title"]) for i in got["items"]]


def test_a_new_time_or_place_reaches_whoever_is_coming(register):
    rosa, june, _ju, eid, _t = _going(register)
    ken, _k, _ = register("ken_told")
    assert _bell(june) == (0, [])

    was = june.get(f"/api/events/{eid}").json()["starts_at"]
    later = _later(3)
    r = rosa.patch(f"/api/events/{eid}", json={"starts_at": later})
    assert r.status_code == 200 and r.json()["told"] == 1     # the organizer's screen says so
    assert _bell(june) == (1, [("moved", "Beach Cleanup")])
    item = june.get("/api/notifications").json()["items"][0]
    assert item["event"]["id"] == eid
    assert datetime.fromisoformat(item["event"]["starts_at"]) == datetime.fromisoformat(later)
    # What became new, and when it was to start before.
    assert (item["moved"]["time"], item["moved"]["place"]) == (True, False)
    assert datetime.fromisoformat(item["moved"]["was_starts_at"]) == datetime.fromisoformat(was)
    # Not the organizer who moved it (June's rsvp is all hers says), nor someone who never said
    # they were coming.
    assert _bell(rosa)[1] == [("rsvp", None)] and _bell(ken) == (0, [])

    june.post("/api/notifications/seen")
    rosa.patch(f"/api/events/{eid}", json={"location_text": "The Pier"})
    assert _bell(june) == (1, [("moved", "Beach Cleanup")])   # one line an event, its latest
    # Both since she said she is coming, so it says both, with the old time still.
    moved = june.get("/api/notifications").json()["items"][0]["moved"]
    assert (moved["time"], moved["place"]) == (True, True)
    assert datetime.fromisoformat(moved["was_starts_at"]) == datetime.fromisoformat(was)


def test_the_organizer_hears_who_is_coming(register, live_server):
    rosa, _r, _ = register("rosa_told")
    june, ju, _ = register("june_told")
    ken, ku, _ = register("ken_told")
    p = make_project(rosa, starts_at=_later())
    eid = first_event(p)["id"]
    assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
    assert _bell(rosa) == (1, [("rsvp", None)])
    item = rosa.get("/api/notifications").json()["items"][0]
    assert (item["actor"]["id"], item["event"]["id"]) == (ju["id"], eid)
    assert _bell(ken) == (0, [])                   # nobody else's news
    # One she follows is still one line.
    rosa.post(f"/api/users/{ju['id']}/follow")
    assert _bell(rosa) == (1, [("rsvp", None)])
    # Taken back, it leaves the bell.
    june.delete(f"/api/events/{eid}/rsvp")
    assert _bell(rosa) == (0, [])
    # Someone made to lead this one event hears of it too, not of their own.
    assert ken.post(f"/api/events/{eid}/rsvp").status_code == 200
    rosa.post(f"/api/events/{eid}/rsvps/{ku['id']}/leader", json={"is_leader": True})
    june.post(f"/api/events/{eid}/rsvp")
    assert _bell(ken) == (1, [("rsvp", None)])
    # A block either way ends it (her following june, which is its own news, apart).
    rosa.delete(f"/api/users/{ju['id']}/follow")
    assert rosa.post(f"/api/users/{ju['id']}/block").status_code == 200
    assert _bell(rosa) == (1, [("rsvp", None)])    # ken's, not june's
    assert [i["actor"]["id"] for i in rosa.get("/api/notifications").json()["items"]] == [ku["id"]]
    june.post(f"/api/users/{ku['id']}/block")
    assert _bell(ken) == (0, [])


def test_saving_the_same_time_and_place_tells_nobody(register):
    rosa, june, _ju, eid, _t = _going(register)
    ev = rosa.get(f"/api/events/{eid}").json()
    assert rosa.patch(f"/api/events/{eid}", json={
        "starts_at": ev["starts_at"], "location_text": ev["location_text"] + " ",
        "expected_minutes": 60, "lat": 40.0, "lon": -111.0}).status_code == 200
    assert _bell(june) == (0, [])


def test_closing_before_the_start_calls_it_off(register):
    rosa, june, _ju, eid, _t = _going(register)
    assert june.get(f"/api/events/{eid}").json()["called_off"] is False
    r = rosa.post(f"/api/events/{eid}/close")
    assert r.status_code == 200 and r.json()["called_off"] is True and r.json()["told"] == 1
    assert june.get(f"/api/events/{eid}").json()["called_off"] is True
    assert _bell(june) == (1, [("called_off", "Beach Cleanup")])


def test_closing_once_it_has_started_is_not_calling_it_off(register):
    rosa, june, _ju, eid, _t = _going(register)
    db.query("UPDATE events SET starts_at = now() - interval '1 minute' WHERE id = %s", (eid,))
    r = rosa.post(f"/api/events/{eid}/close")
    assert r.json()["called_off"] is False
    assert _bell(june) == (0, [])


def test_closing_early_once_someone_is_checked_in_is_not_calling_it_off(register):
    """Check-in opens before the start: an event somebody is at was not called off."""
    rosa, _r, _ = register("rosa_early")
    june, _j, _ = register("june_early")
    p = make_project(rosa, starts_at=soon())
    ev = first_event(p)
    assert june.post(f"/api/events/{ev['id']}/rsvp").status_code == 200
    check_in(june, f"/api/checkin/{ev['checkin_code']}/agree")
    r = rosa.post(f"/api/events/{ev['id']}/close")
    assert r.json()["called_off"] is False and r.json()["told"] == 0
    assert _bell(june) == (0, [])


def test_only_what_happened_since_i_said_i_am_coming_is_news(register):
    rosa, june, _ju, eid, _t = _going(register)
    ken, _k, _ = register("ken_late")
    rosa.patch(f"/api/events/{eid}", json={"starts_at": _later(3)})
    ken.post(f"/api/events/{eid}/rsvp")          # he saw the new time when he said it
    assert _bell(ken) == (0, [])
    assert june.delete(f"/api/events/{eid}/rsvp").status_code == 200
    assert _bell(june) == (0, [])                # not coming: not her news


def test_tidying_an_event_already_over_tells_nobody(register):
    rosa, june, _ju, eid, _t = _going(register)
    db.query("UPDATE events SET starts_at = now() - interval '3 days' WHERE id = %s", (eid,))
    assert rosa.patch(f"/api/events/{eid}", json={"location_text": "The Pier"}).status_code == 200
    assert _bell(june) == (0, [])


def test_the_organizers_phone_buzzes(monkeypatch, register):
    sent = []
    monkeypatch.setattr(push, "_deliver", lambda sub, payload, *a: sent.append((sub["endpoint"][-4:], payload)))
    rosa, _r, _ = register("rosa_buzz")
    june, _j, _ = register("june_buzz", display_name="June")
    rosa.post("/api/push/subscribe", json={
        "endpoint": "https://fcm.googleapis.com/fcm/send/rosa", "p256dh": "k", "auth": "a"})
    eid = first_event(make_project(rosa, starts_at=_later()))["id"]
    june.post(f"/api/events/{eid}/rsvp")
    push._pool.shutdown(wait=True)
    assert sent == [("rosa", {"title": "June", "body": "is going to Beach Cleanup",
                              "url": f"#/events/{eid}"})]


def test_their_phone_buzzes(monkeypatch, register):
    sent = []
    monkeypatch.setattr(push, "_deliver", lambda sub, payload, *a: sent.append(payload))
    rosa, june, _ju, eid, _t = _going(register)
    june.post("/api/push/subscribe", json={
        "endpoint": "https://fcm.googleapis.com/fcm/send/june", "p256dh": "k", "auth": "a"})
    rosa.patch(f"/api/events/{eid}", json={"location_text": "The Pier"})
    rosa.post(f"/api/events/{eid}/close")
    push._pool.shutdown(wait=True)
    assert [(p["title"], p["url"]) for p in sent] == [
        ("Beach Cleanup", f"#/events/{eid}"), ("Beach Cleanup", f"#/events/{eid}")]
    assert sent[0]["body"].startswith("New place")
    assert sent[1]["body"].startswith("Called off")


def test_junes_phone_says_it_was_called_off(register, phone):
    rosa, june, _ju, eid, token = _going(register)

    # Rosa's screen says what the button does before the start.
    _c, _u, leader = register("lee_told")
    db.query("INSERT INTO project_leaders(project_id, user_id) "
             "SELECT project_id, %s FROM events WHERE id = %s", (_u["id"], eid))
    choose_name(phone, "Lee")
    phone.evaluate("t => localStorage.setItem('ai_token', t)", leader)
    phone.evaluate("localStorage.removeItem('ai_user')")
    phone.goto(f"/#/events/{eid}/lead")
    phone.reload()
    said = []
    phone.on("dialog", lambda d: (said.append(d.message), d.accept()))
    phone.get_by_role("button", name="Call off event").click()
    expect(phone.locator("#view")).to_contain_text("Called off")
    assert "everyone who said they are coming" in said[0]

    phone.evaluate("t => localStorage.setItem('ai_token', t)", token)
    phone.evaluate("localStorage.removeItem('ai_user')")
    phone.goto("/#/notifications")
    phone.reload()
    expect(phone.locator("#view")).to_contain_text("Beach Cleanup was called off")
    phone.locator("#view").get_by_role("link", name="Beach Cleanup").click()
    expect(phone.locator("#view")).to_contain_text("Called off")
    expect(phone.locator("#view")).not_to_contain_text("Ended")
    expect(phone.locator("#view")).not_to_contain_text("null")


def test_the_screens_say_it(register, phone):
    """A new time on June's card, with the old one and what to do about her calendar; under
    her ✓ Going, the way to be told on her phone; on Rosa's screen, that June was told."""
    rosa, _r, leader = register("rosa_screen")
    eid = first_event(make_project(rosa, starts_at=_later()))["id"]
    phone.context.grant_permissions(["notifications"])
    phone.context.add_init_script(_FAKE_PUSH)
    choose_name(phone, "June")
    token = phone.evaluate("localStorage.getItem('ai_token')")
    phone.goto(f"/#/events/{eid}")
    phone.get_by_role("button", name="RSVP", exact=True).click()
    ask = phone.get_by_role("button", name="🔔 Tell me if it moves or is called off")
    ask.click()
    expect(ask).to_have_count(0)                             # on: nothing more to ask
    assert db.query_one("SELECT COUNT(*) AS c FROM push_subscriptions")["c"] == 1

    phone.evaluate("t => localStorage.setItem('ai_token', t)", leader)
    phone.evaluate("localStorage.removeItem('ai_user')")
    phone.goto(f"/#/events/{eid}/lead")
    phone.reload()
    phone.get_by_role("button", name="Edit event").click()
    phone.get_by_label("Location").fill("The Pier")
    phone.get_by_role("button", name="Save event").click()
    expect(phone.locator("body")).to_contain_text("Saved. 1 person coming was told")

    phone.evaluate("t => localStorage.setItem('ai_token', t)", token)
    phone.evaluate("localStorage.removeItem('ai_user')")
    phone.goto("/#/notifications")
    phone.reload()
    expect(phone.locator("#view")).to_contain_text("Beach Cleanup has a new place")
    expect(phone.locator("#view")).to_contain_text("Your calendar doesn’t change by itself.")
    expect(phone.get_by_role("link", name="📅 Add the new place to your calendar")).to_be_visible()
    expect(phone.locator("#view")).to_contain_text("an event I’m going to changes or is called off")
