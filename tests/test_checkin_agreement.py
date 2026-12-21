"""A check-in is the person's own signature, made at the event.

The founder (intent.md): "when a user is at that project they can check in ... scan the QR code hit
I agree ... that'll be your signature that you are agreeing to the waiver". So
every path that checks someone in passes one gate (projects.agreed_waiver_id):

- the event's Check in button   POST /events/{id}/checkin
- the event's code              POST /checkin/{code}/agree
- a person's code               POST /scan/{qr_token}/{event_id}/confirm

It is open from CHECKIN_OPENS_BEFORE ahead of the start until the event is over,
and it takes the id of the waiver the person was shown on the landing (the
check-in path without its last segment) and agreed to: no id, no check-in; an id
that is no longer the project's waiver, no check-in.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app import db
from app.serializers import CHECKIN_OPENS_BEFORE

KINDS = ["button", "code", "scan"]


def _event(owner, starts_in):
    """The one event of a new project, starting ``starts_in`` from now."""
    r = owner.post("/api/projects", json={
        "title": "Creek Cleanup", "location_text": "Govalle Park",
        "starts_at": (datetime.now(timezone.utc) + starts_in).isoformat(),
        "expected_minutes": 180,
    })
    assert r.status_code == 201, r.text
    return r.json()["events"][0]


def _checkin_path(kind, owner, ev):
    if kind == "button":
        return f"/api/events/{ev['id']}/checkin"
    if kind == "code":
        return f"/api/checkin/{ev['checkin_code']}/agree"
    # The volunteer scans the organizer's personal code, which she shows as one going (§5.2).
    owner.post(f"/api/events/{ev['id']}/rsvp")
    return f"/api/scan/{owner.get('/api/me').json()['qr_token']}/{ev['id']}/confirm"


def _shown_waiver(client, path):
    """The waiver the landing screen shows for this check-in."""
    r = client.get(path.rsplit("/", 1)[0])
    assert r.status_code == 200, r.text
    return r.json()["waiver"]


def _participation(event_id, user_id):
    return db.query_one(
        "SELECT waiver_id FROM participations WHERE event_id = %s AND user_id = %s",
        (event_id, user_id),
    )


@pytest.fixture
def people(register):
    owner, _o, _ = register("rosa")
    vol, v, _ = register("ken")
    return owner, vol, v


@pytest.mark.parametrize("kind", KINDS)
def test_a_checkin_without_agreeing_is_refused(people, kind):
    owner, vol, v = people
    ev = _event(owner, timedelta(minutes=10))
    r = vol.post(_checkin_path(kind, owner, ev))
    assert r.status_code == 422 and r.json()["detail"] == "waiver_not_agreed", r.text
    assert _participation(ev["id"], v["id"]) is None


@pytest.mark.parametrize("kind", KINDS)
def test_it_records_the_waiver_agreed_to_and_refuses_one_since_replaced(people, kind):
    owner, vol, v = people
    ev = _event(owner, timedelta(minutes=10))
    path = _checkin_path(kind, owner, ev)
    v1 = _shown_waiver(vol, path)
    # The organizer edits the waiver while the volunteer is reading the old one.
    pid = owner.get(f"/api/events/{ev['id']}").json()["project"]["id"]
    assert owner.patch(f"/api/projects/{pid}", json={"waiver_text": "Stay off the bank."}).status_code == 200

    r = vol.post(path, json={"waiver_id": v1["id"]})
    assert r.status_code == 409 and r.json()["detail"] == "waiver_changed", r.text
    assert _participation(ev["id"], v["id"]) is None

    v2 = _shown_waiver(vol, path)
    assert v2["id"] != v1["id"]
    r = vol.post(path, json={"waiver_id": v2["id"]})
    assert r.status_code in (200, 201), r.text
    assert _participation(ev["id"], v["id"])["waiver_id"] == v2["id"]


@pytest.mark.parametrize("kind", KINDS)
def test_days_early_is_refused(people, kind):
    owner, vol, v = people
    ev = _event(owner, timedelta(days=4))
    path = _checkin_path(kind, owner, ev)
    r = vol.post(path, json={"waiver_id": _shown_waiver(vol, path)["id"]})
    assert r.status_code == 409 and r.json()["detail"] == "checkin_not_open", r.text
    assert _participation(ev["id"], v["id"]) is None


@pytest.mark.parametrize("kind", KINDS)
def test_checkin_opens_its_window_before_the_start(people, kind):
    owner, vol, v = people
    ev = _event(owner, CHECKIN_OPENS_BEFORE + timedelta(minutes=1))
    path = _checkin_path(kind, owner, ev)
    agreed = {"waiver_id": _shown_waiver(vol, path)["id"]}
    assert vol.post(path, json=agreed).json()["detail"] == "checkin_not_open"

    db.query("UPDATE events SET starts_at = now() + %s WHERE id = %s",
             (CHECKIN_OPENS_BEFORE - timedelta(minutes=1), ev["id"]))
    r = vol.post(path, json=agreed)
    assert r.status_code in (200, 201), r.text
    assert _participation(ev["id"], v["id"]) is not None


def test_the_event_code_is_refused_once_the_event_is_over(people):
    owner, vol, v = people
    ev = _event(owner, timedelta(hours=-4))       # 9 to 12, and it is 1 now
    path = _checkin_path("code", owner, ev)
    r = vol.post(path, json={"waiver_id": _shown_waiver(vol, path)["id"]})
    assert r.status_code == 409 and r.json()["detail"] == "event_over", r.text
    assert _participation(ev["id"], v["id"]) is None


def test_an_event_says_when_checkin_opens(people):
    owner, vol, _v = people
    ev = _event(owner, timedelta(days=4))
    starts = datetime.fromisoformat(ev["starts_at"])
    opens = starts - CHECKIN_OPENS_BEFORE
    for card in (
        vol.get(f"/api/events/{ev['id']}").json(),
        vol.get(f"/api/checkin/{ev['checkin_code']}").json()["event"],
    ):
        assert datetime.fromisoformat(card["checkin_opens_at"]) == opens
