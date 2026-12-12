"""The leader's roster tells the organizer what happened (F4).

The organizer runs the event from the lead screen. Its roster hears each check-in
and check-out as it commits (GET /events/{id}/roster/stream, server-sent events,
no polling); each row says the person agreed to the waiver and which version; and
an event's count is who is here now while it is live, and how many came and their
hours together once it is over (never "0 checked in").
"""
from __future__ import annotations

import httpx2
import pytest

from app import db
from tests.conftest import check_in
from tests.test_rsvp import _make_event_over, first_event, make_project


# The stream never ends, so these run on a real server (conftest's live_server):
# a TestClient waits for a response to end.

def _next_event(lines) -> str:
    """The name of the next server-sent event, skipping keepalive comments."""
    for line in lines:
        if line.startswith("event:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError("the stream ended")


def test_the_roster_stream_says_when_someone_checks_in_and_out(register, live_server):
    owner, _o, token = register("rosa_stream")
    ken, _k, _ = register("ken_stream")
    eid = first_event(make_project(owner))["id"]

    with httpx2.Client(base_url=live_server, timeout=5) as h:
        with h.stream("GET", f"/api/events/{eid}/roster/stream",
                      headers={"Authorization": "Bearer " + token}) as s:
            assert s.status_code == 200
            assert s.headers["content-type"].startswith("text/event-stream")
            lines = s.iter_lines()
            # On connect: whatever happened before the stream opened is caught up.
            assert _next_event(lines) == "roster"

            assert check_in(ken, f"/api/events/{eid}/checkin").status_code == 200
            assert _next_event(lines) == "roster"

            part = owner.get(f"/api/events/{eid}/roster").json()["participations"][0]
            assert ken.post(f"/api/participations/{part['id']}/checkout").status_code == 200
            assert _next_event(lines) == "roster"


def test_the_roster_stream_says_when_someone_rsvps_and_takes_it_back(register, live_server):
    """Who's coming is on the lead screen too (F5): an RSVP made or taken back wakes it."""
    owner, _o, token = register("rosa_stream_rsvp")
    june, _j, _ = register("june_stream_rsvp")
    eid = first_event(make_project(owner))["id"]

    with httpx2.Client(base_url=live_server, timeout=5) as h:
        with h.stream("GET", f"/api/events/{eid}/roster/stream",
                      headers={"Authorization": "Bearer " + token}) as s:
            lines = s.iter_lines()
            assert _next_event(lines) == "roster"
            assert june.post(f"/api/events/{eid}/rsvp").status_code == 200
            assert _next_event(lines) == "roster"
            assert june.delete(f"/api/events/{eid}/rsvp").status_code == 200
            assert _next_event(lines) == "roster"


@pytest.mark.parametrize("leaves", ["taken off the project", "signed out"])
def test_the_roster_stream_ends_once_its_leader_is_not_one(register, live_server, leaves):
    """Who comes is the leaders' to hear while they lead and are signed in: a stream opened
    before either ended asks again at the next change and ends, as the page's own stream
    does once its session is gone (main.page_stream)."""
    owner, _o, _ = register("rosa_stream_end")
    cole, cole_u, token = register("cole_stream_end")
    ken, _k, _ = register("ken_stream_end")
    p = make_project(owner)
    eid = first_event(p)["id"]
    assert owner.post(f"/api/projects/{p['id']}/leaders",
                      json={"email": "cole_stream_end@test.local"}).status_code == 201

    with httpx2.Client(base_url=live_server, timeout=5) as h:
        with h.stream("GET", f"/api/events/{eid}/roster/stream",
                      headers={"Authorization": "Bearer " + token}) as s:
            lines = s.iter_lines()
            assert _next_event(lines) == "roster"
            if leaves == "signed out":
                assert cole.post("/api/auth/logout").status_code == 204
            else:
                assert owner.delete(f"/api/projects/{p['id']}/leaders/{cole_u['id']}").status_code == 204
            assert check_in(ken, f"/api/events/{eid}/checkin").status_code == 200
            with pytest.raises(AssertionError, match="the stream ended"):
                _next_event(lines)


def test_the_roster_stream_is_the_leaders_alone(register):
    owner, _o, _ = register("rosa_stream_403")
    stranger, _s, _ = register("stranger_stream_403")
    eid = first_event(make_project(owner))["id"]
    assert stranger.get(f"/api/events/{eid}/roster/stream").status_code == 403


# ---- each row: the waiver agreed to, and which version --------------------------

def test_each_roster_row_says_which_waiver_was_agreed_to(register):
    owner, _o, _ = register("rosa_waiver")
    ken, ku, _ = register("ken_waiver")
    june, ju, _ = register("june_waiver")
    detail = make_project(owner, waiver_text="Wear gloves.")
    pid, eid = detail["id"], first_event(detail)["id"]

    assert check_in(ken, f"/api/events/{eid}/checkin").status_code == 200
    assert owner.patch(f"/api/projects/{pid}", json={"waiver_text": "Wear gloves and boots."}).status_code == 200
    assert check_in(june, f"/api/events/{eid}/checkin").status_code == 200

    rows = {r["user"]["id"]: r for r in owner.get(f"/api/events/{eid}/roster").json()["participations"]}
    assert rows[ku["id"]]["waiver_version"] == 1
    assert rows[ju["id"]]["waiver_version"] == 2
    # The agreement is the check-in (I6): its moment is checked_in_at.
    assert rows[ju["id"]]["checked_in_at"] is not None


# ---- the count: here now while live, came and hours once over -------------------

def _checkin_and_out(client, owner, eid, minutes):
    """Check in, then out after `minutes` (the check-in backdated)."""
    assert check_in(client, f"/api/events/{eid}/checkin").status_code == 200
    me = client.get("/api/me").json()["id"]
    part = db.query_one(
        "SELECT id FROM participations WHERE event_id=%s AND user_id=%s AND checked_out_at IS NULL",
        (eid, me),
    )
    db.query(
        "UPDATE participations SET checked_in_at = now() - make_interval(mins => %s) WHERE id=%s",
        (minutes, part["id"]),
    )
    assert client.post(f"/api/participations/{part['id']}/checkout").status_code == 200


def test_a_live_event_counts_who_is_here_now_and_who_came(register):
    owner, _o, _ = register("rosa_live")
    ken, _k, _ = register("ken_live")
    june, _j, _ = register("june_live")
    eid = first_event(make_project(owner, expected_minutes=240))["id"]

    _checkin_and_out(ken, owner, eid, 60)
    assert check_in(june, f"/api/events/{eid}/checkin").status_code == 200

    ev = owner.get(f"/api/events/{eid}").json()
    assert ev["is_over"] is False
    assert ev["checked_in_count"] == 1          # June, here now
    assert ev["came_count"] == 2                # Ken came and went
    assert ev["minutes_volunteered"] == 60      # Ken's hour; June's is not done yet


def test_a_finished_event_says_how_many_came_and_their_hours(register):
    owner, _o, _ = register("rosa_over")
    ken, _k, _ = register("ken_over")
    june, _j, _ = register("june_over")
    detail = make_project(owner, expected_minutes=240)
    pid, eid = detail["id"], first_event(detail)["id"]

    _checkin_and_out(ken, owner, eid, 90)
    _checkin_and_out(june, owner, eid, 60)
    _checkin_and_out(june, owner, eid, 30)      # June came back: one person, more hours
    _make_event_over(eid)

    ev = owner.get(f"/api/events/{eid}").json()
    assert ev["is_over"] is True
    assert ev["checked_in_count"] == 0
    assert ev["came_count"] == 2
    assert ev["minutes_volunteered"] == 180

    # The same on the card the feed shows.
    card = next(p for p in owner.get("/api/projects?scope=past").json() if p["id"] == pid)
    assert card["event"]["came_count"] == 2
    assert card["event"]["minutes_volunteered"] == 180
