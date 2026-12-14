"""What people type, shown back everywhere it is shown, on a 390-wide phone.

A name, a title, a place, a caption, a listing, a tip's note: of markup
("<img src=x onerror=...>"), of emoji, right to left, and as long as each may be, a word
of it with no space to break at. On every screen that shows one (the feed, the project,
the event and its check-in, the lead screen with its roster and Who's coming, the
printed sign, the bell, the catalog, the wallet, Me with My service, a profile, a
photo's page) the markup is words, never run or drawn, and nothing is wider than the
phone. Too long is refused, and so is nothing.
"""
from __future__ import annotations

import base64
import json

import httpx2

from app import db
from tests.conftest import _chrome_page, check_in, leader_saw
from tests.test_plain_words import _bearer_client
from tests.test_rsvp import first_event, make_project

MARKUP = '<img src=x onerror="window.__ran=1">'
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00").decode()

# Whether the markup ran or was drawn, and how far the screen is wider than the phone.
LOOK = """() => ({ran: window.__ran, drawn: document.querySelectorAll('img[src="x"]').length,
                 wider: document.documentElement.scrollWidth - window.innerWidth})"""


def test_too_long_and_nothing_are_refused(register):
    rosa, _r, _ = register("rosa")
    for title, place in (("", "Hall"), ("x" * 121, "Hall"), ("Shelter", ""), ("Shelter", "y" * 201)):
        r = rosa.post("/api/projects", json={"title": title, "location_text": place,
                                             "starts_at": "2027-01-01T10:00:00Z", "expected_minutes": 60})
        assert r.status_code == 422, (title[:5], place[:5], r.text)


def test_what_people_type_is_words_on_every_screen_and_no_wider_than_the_phone(register, live_server):
    guest = httpx2.post(live_server + "/api/auth/guest").json()
    rosa, r_id = _bearer_client(guest["token"]), guest["user"]["id"]
    assert rosa.patch("/api/me", json={"display_name": "🌱" * 20 + MARKUP, "bio": MARKUP}).status_code == 200
    ken, k, ken_token = register("ken", display_name=MARKUP + " كين أوكافور")
    project = make_project(rosa, title=MARKUP + " מים " + "W" * 78,
                           location_text=MARKUP + " " + "L" * 160, description=MARKUP)
    ev = first_event(project)
    nobody_yet = first_event(make_project(rosa, title="W" * 120, location_text="L" * 200))
    assert ken.post(f"/api/users/{r_id}/follow").status_code < 300
    assert rosa.post(f"/api/users/{k['id']}/follow").status_code < 300
    assert ken.post(f"/api/events/{ev['id']}/rsvp").status_code == 200
    assert rosa.post(f"/api/events/{ev['id']}/invite", json={"user_ids": [k["id"]]}).status_code == 200
    assert check_in(ken, f"/api/events/{ev['id']}/checkin").status_code == 200
    leader_saw(ev["id"], {"id": r_id}, k)        # Rosa leads it and has scanned him: his hours earn
    record = ken.post("/api/service_records", json={
        "caption": MARKUP + " " + "C" * 200, "content_type": "image/png", "data_base64": PNG,
        "event_id": ev["id"]}).json()
    db.query("UPDATE participations SET checked_in_at = now() - interval '70 minutes'")
    assert ken.post(f"/api/participations/{db.query_one('SELECT id FROM participations')['id']}"
                    "/checkout").status_code == 200
    offer = rosa.post("/api/catalog", json={"kind": "offer", "title": MARKUP + " " + "🎁" * 60,
                                            "price_tokens": 0, "description": MARKUP}).json()
    need = ken.post("/api/catalog", json={"kind": "need", "title": "N" * 120, "description": MARKUP}).json()
    assert ken.post(f"/api/catalog/{offer['id']}/claim").status_code == 201
    assert ken.post("/api/tokens/tip", json={"to_user_id": r_id, "amount": 1, "note": MARKUP,
                                             "catalog_item_id": offer["id"]}).status_code == 201

    screens = {
        guest["token"]: ("#/", f"#/projects/{project['id']}", f"#/events/{ev['id']}",
                         f"#/events/{ev['id']}/lead", f"#/events/{ev['id']}/lead/coming",
                         f"#/events/{nobody_yet['id']}/lead", "#/notifications", "#/catalog",
                         f"#/catalog/{offer['id']}", f"#/catalog/{need['id']}", "#/wallet", "#/me",
                         f"#/u/{k['id']}", f"#/u/{k['id']}/followers", f"#/c/{ev['checkin_code']}",
                         f"#/r/{record['id']}", f"#/log/{ev['id']}"),
        ken_token: ("#/", "#/notifications", "#/me", "#/wallet", f"#/u/{r_id}",
                    f"#/events/{ev['id']}", f"#/c/{ev['checkin_code']}", f"#/catalog/{offer['id']}"),
    }
    seen = {}

    def settled(phone):
        """The screen drawn, and its later parts (My service, the roster) a moment to come:
        never network idle, as every page holds its stream open."""
        phone.wait_for_function("document.querySelector('#view').children.length"
                                " && !document.querySelector('#view .spinner')")
        phone.wait_for_timeout(600)

    with _chrome_page(live_server, "window.__ran = 0;", viewport={"width": 390, "height": 844},
                      is_mobile=True, has_touch=True) as phone:
        for token, routes in screens.items():
            me = httpx2.get(live_server + "/api/me", headers={"Authorization": "Bearer " + token}).json()
            phone.goto("/#/")
            phone.evaluate("([t, u]) => { localStorage.setItem('ai_token', t); localStorage.setItem('ai_user', u); }",
                           [token, json.dumps(me)])
            for route in routes:
                phone.goto("/" + route)
                settled(phone)
                seen[(me["id"], route)] = phone.evaluate(LOOK)
                if route == f"#/events/{nobody_yet['id']}/lead":    # its printed sign, and Me printed
                    phone.emulate_media(media="print")
                    seen[(me["id"], route, "printed")] = phone.evaluate(LOOK)
                    phone.emulate_media(media="screen")
            if token == ken_token:
                phone.goto("/#/me")
                settled(phone)
                phone.emulate_media(media="print")
                seen[(me["id"], "#/me", "printed")] = phone.evaluate(LOOK)
                phone.emulate_media(media="screen")
    wrong = {where: s for where, s in seen.items() if s["ran"] or s["drawn"] or s["wider"] > 0}
    assert not wrong, wrong


# Every word of a button or a button-like link whose letters land on two lines.
SPLIT = """() => [...document.querySelectorAll('#view button, #view .act')].flatMap((b) => {
  const w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT), out = [];
  for (let n; (n = w.nextNode());) for (const m of n.data.matchAll(/\\S{2,}/g)) {
    const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
    const tops = [...r.getClientRects()].filter((x) => x.width).map((x) => x.top);
    if (tops.length && Math.max(...tops) - Math.min(...tops) > 4) out.push(m[0]);
  }
  return out;
})"""


def test_a_controls_words_stay_whole_on_the_phone(register, phone):
    """Typed text breaks anywhere to fit the phone (body); the app's own words on a button
    or a tab never do: "Following" in the feed's tabs broke as "Followin g" on a 390 phone."""
    from tests.conftest import choose_name
    from tests.test_plain_words import _phone_guest

    rosa, me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    project = make_project(rosa, title="Govalle Park creek cleanup", location_text="Govalle Park pavilion")
    ev = first_event(project)
    for route in ("#/", f"#/projects/{project['id']}", f"#/events/{ev['id']}", f"#/events/{ev['id']}/lead",
                  "#/catalog", "#/wallet", "#/me", f"#/u/{me['id']}"):
        phone.goto("/" + route)
        phone.wait_for_function("document.querySelector('#view').children.length"
                                " && !document.querySelector('#view .spinner')")
        phone.wait_for_timeout(400)
        assert phone.evaluate(SPLIT) == [], route
