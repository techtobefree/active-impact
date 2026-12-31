"""Nobody acts under a name they did not know they had (F8).

A guest starts with a name the app made up (handles.new_handle, "Swift Robin"), so
they can use everything at once. The first time they do something others will
see as theirs (post a project, an offer or a need, RSVP, check in, claim, log a
service or hours served elsewhere, invite, tip or follow someone), the app says the name it will show and lets them put their own, right
there, once: nameFirst() in public/name.js, the one ask every one of those places
makes. Keeping the made-up name is a choice too, made knowingly. Someone who has
chosen a name, and anyone with an account, is never asked. Hours served
elsewhere are the exception: a supervisor and a school read the name, so
whoever is still under a made-up one is asked for their own, with no Keep.

What is asked rests on ``name_chosen`` in /me: false only for a guest whose name
is still the one made up for it; a name set through PATCH /me, even the same one,
is chosen. Hours rest on ``name_made_up``: true while the name has the made-up shape.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import db, tokens
from tests.test_rsvp import first_event, make_project

PHOTO = Path(__file__).resolve().parent.parent / "sim" / "photos" / "bags.jpg"
GOING = re.compile("Going")


def _tomorrow():
    return (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()


def _bearer(token):
    return {"Authorization": "Bearer " + token}


# ---- what /me says ------------------------------------------------------------

def test_a_new_guest_has_not_chosen_a_name(api):
    me = api.post("/api/auth/guest").json()["user"]
    assert me["is_guest"] is True and me["name_chosen"] is False


def test_putting_a_name_chooses_it_even_the_made_up_one(api):
    for new in ("June Whitaker", None):
        api.cookies.clear()  # else the second turn is the first turn's guest, a name chosen
        g = api.post("/api/auth/guest").json()
        name = new or g["user"]["display_name"]
        me = api.patch("/api/me", json={"display_name": name}, headers=_bearer(g["token"])).json()
        assert me["display_name"] == name and me["name_chosen"] is True


def test_a_bio_alone_chooses_no_name(api):
    g = api.post("/api/auth/guest").json()
    me = api.patch("/api/me", json={"bio": "hi"}, headers=_bearer(g["token"])).json()
    assert me["name_chosen"] is False


def test_someone_who_made_an_account_chose_their_name(register):
    _c, me, _t = register("rosa_named")
    assert me["name_chosen"] is True


def test_me_says_whether_the_name_is_a_made_up_one(api, register):
    g = api.post("/api/auth/guest").json()
    who = _bearer(g["token"])
    assert g["user"]["name_made_up"] is True
    kept = api.patch("/api/me", json={"display_name": g["user"]["display_name"]}, headers=who).json()
    assert kept["name_made_up"] is True
    put = api.patch("/api/me", json={"display_name": "June Whitaker"}, headers=who).json()
    assert put["name_made_up"] is False
    assert register("rosa_flag")[1]["name_made_up"] is False


# ---- on a phone ------------------------------------------------------------------

def _open_as_guest(phone, path):
    """A newcomer opens a link: the app makes them a guest. Returns their /me."""
    phone.goto(path)
    phone.wait_for_function("localStorage.getItem('ai_token')")
    return phone.evaluate("JSON.parse(localStorage.getItem('ai_user'))")


def _names(rows):
    return [r["user"]["display_name"] for r in rows]


def _coming(owner, eid):
    return _names(owner.get(f"/api/events/{eid}/rsvps").json())


def _roster(owner, eid):
    return _names(owner.get(f"/api/events/{eid}/roster").json()["participations"])


def _ask(phone):
    return phone.get_by_role("dialog")


def test_a_guests_rsvp_says_the_name_it_will_show_and_takes_theirs(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa_rsvp")
    eid = first_event(make_project(rosa, starts_at=_tomorrow()))["id"]
    handle = _open_as_guest(phone, f"/#/events/{eid}")["display_name"]

    phone.get_by_role("button", name="RSVP", exact=True).click()
    ask = _ask(phone)
    expect(ask).to_contain_text(handle)
    ask.get_by_label("Your name").fill("June Whitaker")
    ask.get_by_role("button", name="Use this name").click()

    expect(phone.get_by_role("button", name=GOING)).to_be_visible()
    assert _coming(rosa, eid) == ["June Whitaker"]


def test_a_guest_can_keep_the_made_up_name_and_is_not_asked_again(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa_keep")
    eid = first_event(make_project(rosa))["id"]          # check-in open now
    handle = _open_as_guest(phone, f"/#/events/{eid}")["display_name"]

    phone.get_by_role("button", name="RSVP", exact=True).click()
    _ask(phone).get_by_role("button", name=f"Keep {handle}").click()
    expect(phone.get_by_role("button", name=GOING)).to_be_visible()
    assert _coming(rosa, eid) == [handle]

    # The choice is made: checking in goes straight through.
    phone.goto(f"/#/events/{eid}/checkin")
    phone.get_by_role("button", name="I agree, check me in").click()
    expect(phone.get_by_text("You're checked in")).to_be_visible()
    expect(_ask(phone)).to_have_count(0)
    assert _roster(rosa, eid) == [handle]


def test_a_guest_who_chose_a_name_on_me_is_never_asked(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa_chose")
    eid = first_event(make_project(rosa, starts_at=_tomorrow()))["id"]
    _open_as_guest(phone, "/#/me")
    phone.locator("form", has=phone.get_by_role("button", name="Rename")) \
        .locator("[name=display_name]").fill("June Whitaker")
    phone.get_by_role("button", name="Rename").click()
    expect(phone.get_by_role("heading", name="June Whitaker")).to_be_visible()

    phone.goto(f"/#/events/{eid}")
    phone.get_by_role("button", name="RSVP", exact=True).click()
    expect(phone.get_by_role("button", name=GOING)).to_be_visible()
    expect(_ask(phone)).to_have_count(0)
    assert _coming(rosa, eid) == ["June Whitaker"]


def test_an_account_holder_is_never_asked_even_under_the_made_up_name(api, register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa_acct")
    eid = first_event(make_project(rosa, starts_at=_tomorrow()))["id"]
    me = _open_as_guest(phone, "/#/")
    # Ken saves his account without putting a name: he has one, the made-up one,
    # and an account. (The phone still holds its guest-era copy of /me.)
    token = phone.evaluate("localStorage.getItem('ai_token')")
    r = api.post("/api/auth/convert", headers=_bearer(token),
                 json={"email": "ken_acct@test.local", "password": "password123"})
    assert r.status_code == 200 and r.json()["user"]["display_name"] == me["display_name"]
    # The phone takes the account's session, as the app's own convert does (the guest's ends).
    phone.evaluate("t => localStorage.setItem('ai_token', t)", r.json()["token"])

    phone.goto(f"/#/events/{eid}")
    phone.get_by_role("button", name="RSVP", exact=True).click()
    expect(phone.get_by_role("button", name=GOING)).to_be_visible()
    expect(_ask(phone)).to_have_count(0)


# Every place a guest does something others see as theirs asks the same way.
# Each: (what sets it up, given rosa's client -> the path to open, what does it on
# the phone, how many of it the guest has).

def _setup_event(rosa):
    return f"/#/events/{first_event(make_project(rosa))['id']}/checkin"


def _setup_offer(rosa):
    r = rosa.post("/api/catalog", json={"kind": "offer", "title": "Day-old bread", "price_tokens": 0})
    return f"/#/catalog/{r.json()['id']}"


def _setup_log(rosa):
    return f"/#/log/{first_event(make_project(rosa))['id']}"


def _do_check_in(phone):
    phone.get_by_role("button", name="I agree, check me in").click()


def _do_project(phone):
    phone.locator("[name=title]").fill("Creek cleanup")
    phone.locator("[name=location_text]").fill("Govalle Park")
    when = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%dT09:00")
    phone.locator("[name=starts_at]").fill(when)
    phone.get_by_role("button", name="Create project").click()


def _do_offer(phone):
    phone.locator("[name=title]").fill("Conchas")
    phone.get_by_role("button", name="Post", exact=True).click()


def _do_need(phone):
    phone.get_by_role("button", name=re.compile("Need")).click()
    phone.locator("[name=title]").fill("Lunches for two kids")
    phone.get_by_role("button", name="Post", exact=True).click()


def _do_claim(phone):
    phone.get_by_role("button", name=re.compile("^Claim")).click()


def _do_log(phone):
    phone.locator("input[type=file]").set_input_files(str(PHOTO))
    phone.locator("textarea").fill("Seventeen bags up to the curb")
    phone.get_by_role("button", name="Post", exact=True).click()


def _do_hours(phone):
    phone.get_by_label("Where you served").fill("Westside Food Pantry")
    phone.get_by_label("What you did").fill("Sorted cans and stocked shelves")
    phone.get_by_label("Hours").fill("2")
    phone.get_by_label("Your supervisor there").fill("Linda Park")
    phone.get_by_role("button", name="Save, then show the code").click()


@pytest.mark.parametrize("before", ["new", "kept it", "has an account"])
def test_hours_are_logged_under_no_made_up_name(before, api, phone):
    """Their supervisor and school read it: no Keep, however the made-up name was come by."""
    from playwright.sync_api import expect

    handle = _open_as_guest(phone, "/#/hours/new")["display_name"]
    token = phone.evaluate("localStorage.getItem('ai_token')")
    if before == "kept it":          # at an RSVP, say
        api.patch("/api/me", json={"display_name": handle}, headers=_bearer(token))
    if before == "has an account":   # made without putting a name
        r = api.post("/api/auth/convert", headers=_bearer(token),
                     json={"email": "noname@test.local", "password": "password123"})
        phone.evaluate("t => localStorage.setItem('ai_token', t)", r.json()["token"])
        phone.reload()

    _do_hours(phone)
    ask = _ask(phone)
    expect(ask).to_contain_text("The name Linda Park and your school will see")
    expect(ask).to_contain_text(handle)
    expect(ask.get_by_role("button", name=re.compile("Keep"))).to_have_count(0)
    ask.get_by_role("button", name="Use this name").click()
    expect(ask).to_contain_text("Put your name.")
    ask.get_by_label("Your name").fill("June Whitaker")
    ask.get_by_role("button", name="Use this name").click()

    expect(phone).to_have_url(re.compile(r"#/hours/\d+$"))
    link = db.query_one("SELECT confirm_token FROM logged_hours ORDER BY id DESC LIMIT 1")
    read = api.get(f"/api/hours/confirm/{link['confirm_token']}").json()
    assert read["person"]["display_name"] == "June Whitaker"


def _count(sql):
    return lambda uid: db.query_one(sql, (uid,))["c"]


# Rosa, as the people a guest invites, tips and follows: her id, set by each setup.
_ROSA = {}


def _setup_rosa(path):
    def setup(rosa):
        _ROSA["id"] = rosa.get("/api/me").json()["id"]
        return path(rosa)
    return setup


def _guest_id(phone):
    return phone.evaluate("JSON.parse(localStorage.getItem('ai_user')).id")


def _do_invite(phone):
    """The guest follows Rosa (so she is someone to invite), then invites her."""
    phone.evaluate("(id) => fetch(`/api/users/${id}/follow`, {method: 'POST', headers: "
                   "{Authorization: 'Bearer ' + localStorage.getItem('ai_token')}})", _ROSA["id"])
    phone.reload()
    phone.get_by_role("button", name="Invite", exact=True).first.click()
    phone.locator(".card.row", has_text="rosa_invite").get_by_role("button", name="Invite").click()


def _do_tip(phone):
    with db.tx() as c:
        tokens.mint(c, _guest_id(phone), 1)
    phone.reload()
    phone.get_by_role("button", name="Tip tokens").click()
    phone.locator("[name=amount]").fill("1")
    phone.get_by_role("button", name="Tip 🪙").click()


def _do_follow(phone):
    phone.get_by_role("button", name="Follow", exact=True).click()


PLACES = {
    "check in": (_setup_event, _do_check_in,
                 _count("SELECT COUNT(*) AS c FROM participations WHERE user_id=%s")),
    "post a project": (lambda rosa: "/#/projects/new", _do_project,
                       _count("SELECT COUNT(*) AS c FROM projects WHERE owner_id=%s")),
    "post an offer": (lambda rosa: "/#/catalog/new", _do_offer,
                      _count("SELECT COUNT(*) AS c FROM catalog_items WHERE poster_id=%s AND kind='offer'")),
    "post a need": (lambda rosa: "/#/catalog/new", _do_need,
                    _count("SELECT COUNT(*) AS c FROM catalog_items WHERE poster_id=%s AND kind='need'")),
    "claim": (_setup_offer, _do_claim,
              _count("SELECT COUNT(*) AS c FROM catalog_claims WHERE claimant_id=%s")),
    "log a service": (_setup_log, _do_log,
                      _count("SELECT COUNT(*) AS c FROM service_records WHERE user_id=%s")),
    # Their supervisor reads the name, and it heads the record they print.
    "log hours": (lambda rosa: "/#/hours/new", _do_hours,
                  _count("SELECT COUNT(*) AS c FROM logged_hours WHERE user_id=%s")),
    # Each names the guest to one person: the invite in her bell and on her phone, the tip
    # in her wallet, the follow in her followers.
    "invite": (_setup_rosa(lambda rosa: f"/#/projects/{make_project(rosa)['id']}"), _do_invite,
               _count("SELECT COUNT(*) AS c FROM invites WHERE inviter_id=%s")),
    "tip": (_setup_rosa(lambda rosa: f"/#/u/{_ROSA['id']}"), _do_tip,
            _count("SELECT COUNT(*) AS c FROM token_entries WHERE from_user_id=%s AND kind='tip'")),
    "follow": (_setup_rosa(lambda rosa: f"/#/u/{_ROSA['id']}"), _do_follow,
               _count("SELECT COUNT(*) AS c FROM user_follows WHERE follower_id=%s")),
}


@pytest.mark.parametrize("place", list(PLACES))
def test_each_place_asks_first_and_backing_out_does_nothing(place, register, phone):
    """The ask names the made-up name; Cancel leaves nothing done and the name
    unchosen; asked again, a name put there is the one the thing is under."""
    from playwright.sync_api import expect

    setup, do, count = PLACES[place]
    rosa, _r, _ = register("rosa_" + place.replace(" ", "_"))
    path = setup(rosa)
    me = _open_as_guest(phone, path)
    phone.on("dialog", lambda d: d.accept())      # the claim's own "Claim this?"

    do(phone)
    ask = _ask(phone)
    expect(ask).to_contain_text(me["display_name"])
    ask.get_by_role("button", name="Cancel").click()
    expect(ask).to_have_count(0)
    assert count(me["id"]) == 0

    do(phone)
    ask.get_by_label("Your name").fill("June Whitaker")
    ask.get_by_role("button", name="Use this name").click()
    expect(ask).to_have_count(0)
    deadline = datetime.now() + timedelta(seconds=5)
    while count(me["id"]) == 0 and datetime.now() < deadline:
        phone.wait_for_timeout(50)
    assert count(me["id"]) == 1
    assert db.query_one("SELECT display_name FROM users WHERE id=%s",
                        (me["id"],))["display_name"] == "June Whitaker"


def test_a_name_left_empty_is_not_taken(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa_empty")
    eid = first_event(make_project(rosa, starts_at=_tomorrow()))["id"]
    handle = _open_as_guest(phone, f"/#/events/{eid}")["display_name"]
    phone.get_by_role("button", name="RSVP", exact=True).click()
    ask = _ask(phone)
    ask.get_by_role("button", name="Use this name").click()
    expect(ask).to_contain_text(f"keep {handle}")
    assert _coming(rosa, eid) == []
