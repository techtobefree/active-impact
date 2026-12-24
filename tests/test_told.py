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
from tests.conftest import choose_name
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
    return got["unread"], [(i["kind"], i["project"] and i["project"]["title"]) for i in got["items"]]


def test_a_new_time_or_place_reaches_whoever_is_coming(register):
    rosa, june, _ju, eid, _t = _going(register)
    ken, _k, _ = register("ken_told")
    assert _bell(june) == (0, [])

    later = _later(3)
    assert rosa.patch(f"/api/events/{eid}", json={"starts_at": later}).status_code == 200
    assert _bell(june) == (1, [("moved", "Beach Cleanup")])
    item = june.get("/api/notifications").json()["items"][0]
    assert item["event"]["id"] == eid
    assert datetime.fromisoformat(item["event"]["starts_at"]) == datetime.fromisoformat(later)
    # Not the organizer who moved it, nor someone who never said they were coming.
    assert _bell(rosa)[1] == [] and _bell(ken) == (0, [])

    june.post("/api/notifications/seen")
    rosa.patch(f"/api/events/{eid}", json={"location_text": "The Pier"})
    assert _bell(june) == (1, [("moved", "Beach Cleanup")])   # one line an event, its latest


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
    assert r.status_code == 200 and r.json()["called_off"] is True
    assert june.get(f"/api/events/{eid}").json()["called_off"] is True
    assert _bell(june) == (1, [("called_off", "Beach Cleanup")])


def test_closing_once_it_has_started_is_not_calling_it_off(register):
    rosa, june, _ju, eid, _t = _going(register)
    db.query("UPDATE events SET starts_at = now() - interval '1 minute' WHERE id = %s", (eid,))
    r = rosa.post(f"/api/events/{eid}/close")
    assert r.json()["called_off"] is False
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
    assert sent[0]["body"].startswith("New time or place")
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
