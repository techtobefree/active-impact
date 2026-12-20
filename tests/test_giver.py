"""What a giver with a day's surplus needs (human's walk as Rosa, a bakery at closing with
six bags of day-old bread, 12-19).

1. An offer open until a time she picks: after it nobody can claim it, as when she closes
   it, so nobody is told "It's yours to collect" for bread gone at 7 (T6: her control is
   the listing, now bound by a time as by a quantity). The clock is the database's now(),
   so each test moves open_until into the past instead of waiting.
2. Share on an offer, as on a project: her first claimers are her own people.
3. Her page shows what she gave: how many times her offers were claimed, free ones too,
   and her open offers.
4. A guest is asked their name at Post for an offer too (nameFirst), the name people ask
   for at her door.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app import db, tokens


def _fund(uid, amount):
    with db.tx() as c:
        tokens.mint(c, uid, amount)


def _iso(minutes):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _bread(client, **more):
    body = {"kind": "offer", "title": "Day-old bread and rolls", "price_tokens": 0,
            "quantity": 6, **more}
    r = client.post("/api/catalog", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _ended(item_id):
    """Her 7 pm has come: open_until a minute ago."""
    with db.tx() as c:
        c.execute("UPDATE catalog_items SET open_until = now() - interval '1 minute' WHERE id = %s",
                  (item_id,))


def test_an_offer_closes_at_the_time_she_picked(register):
    rosa, _r, _ = register("rosa")
    ken, _k, _ = register("ken")
    item = _bread(rosa, open_until=_iso(30))
    assert item["open_until"] and item["status"] == "active"
    assert ken.post(f"/api/catalog/{item['id']}/claim").status_code == 201

    _ended(item["id"])
    assert ken.get(f"/api/catalog/{item['id']}").json()["status"] == "closed"
    r = ken.post(f"/api/catalog/{item['id']}/claim")
    assert (r.status_code, r.json()["detail"]) == (409, "item_closed"), r.text
    assert item["id"] not in [i["id"] for i in ken.get("/api/catalog?kind=offer").json()]
    claims = db.query_one("SELECT COUNT(*) AS c FROM catalog_claims WHERE item_id = %s", (item["id"],))
    assert claims["c"] == 1


def test_open_until_must_be_ahead_to_be_open(register):
    rosa, _r, _ = register("rosa")
    ken, _k, _ = register("ken")
    r = rosa.post("/api/catalog", json={"kind": "offer", "title": "Rolls", "price_tokens": 0,
                                        "open_until": _iso(-5)})
    assert (r.status_code, r.json()["detail"]) == (422, "open_until_past"), r.text

    item = _bread(rosa, open_until=_iso(30))
    _ended(item["id"])
    ken.get("/api/catalog")                      # any request: the clock closes it
    r = rosa.patch(f"/api/catalog/{item['id']}", json={"status": "active"})
    assert (r.status_code, r.json()["detail"]) == (422, "open_until_past"), r.text

    # Tomorrow's bread: a new time reopens it; cleared, it stays open till she closes it.
    r = rosa.patch(f"/api/catalog/{item['id']}", json={"status": "active", "open_until": _iso(60)})
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    assert ken.post(f"/api/catalog/{item['id']}/claim").status_code == 201
    r = rosa.patch(f"/api/catalog/{item['id']}", json={"open_until": None})
    assert r.status_code == 200 and r.json()["open_until"] is None, r.text


def test_her_page_counts_what_she_gave_free_ones_too(register):
    rosa, r_user, _ = register("rosa")
    ken, k_user, _ = register("ken")
    _fund(k_user["id"], 5)
    bread = _bread(rosa)
    pie = _bread(rosa, title="A whole pie", price_tokens=2, quantity=None)
    need = rosa.post("/api/catalog", json={"kind": "need", "title": "Flour"}).json()
    other = _bread(ken, title="Ken's apples")
    for iid in (bread["id"], bread["id"], pie["id"]):
        assert ken.post(f"/api/catalog/{iid}/claim").status_code == 201
    assert rosa.post(f"/api/catalog/{other['id']}/claim").status_code == 201   # what she took is not what she gave
    rosa.patch(f"/api/catalog/{pie['id']}", json={"status": "closed"})

    assert ken.get(f"/api/users/{r_user['id']}").json()["given"] == 3
    open_offers = ken.get(f"/api/catalog?kind=offer&poster={r_user['id']}").json()
    assert [i["id"] for i in open_offers] == [bread["id"]]
    assert need["id"] not in [i["id"] for i in open_offers]


def test_rosa_posts_her_bread_until_seven_shares_it_and_her_page_says_she_gave(register, phone):
    from playwright.sync_api import expect

    from tests.test_plain_words import _phone_guest

    rosa, me = _phone_guest(phone)
    ken, _k, _ = register("ken")
    phone.goto("/#/catalog/new")
    phone.get_by_label("Title").fill("Day-old bread and rolls")
    phone.get_by_label("Description").fill("Back door, tonight 6:30 to 7 pm.")
    phone.get_by_label("Quantity (optional)").fill("6")
    # Two hours from now, as her phone's own clock says it (a datetime-local is local time).
    phone.get_by_label("Open until (optional)").fill(phone.evaluate(
        """() => { const d = new Date(Date.now() + 2 * 3600e3), p = (n) => String(n).padStart(2, '0');
                   return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; }"""))
    phone.get_by_role("button", name="Post").click()
    # A guest is asked the name people will see, and ask for at her door, before it posts.
    expect(phone.get_by_role("heading", name=re.compile("People will see you as"))).to_be_visible()
    phone.get_by_label("Your name").fill("Rosa's Bakery")
    phone.get_by_role("button", name="Use this name").click()
    phone.wait_for_url(re.compile(r"#/catalog/\d+$"))
    item_id = int(phone.url.rsplit("/", 1)[1])

    row = db.query_one("SELECT open_until - now() AS left FROM catalog_items WHERE id = %s", (item_id,))
    assert timedelta(minutes=118) < row["left"] <= timedelta(minutes=120), row
    expect(phone.get_by_text(re.compile(r"^Open until "))).to_be_visible()
    expect(phone.get_by_role("button", name="Share")).to_be_visible()
    # Her walk, 12-20: what a neighbor reads is how many are left, and she, a guest, is told
    # then that only this phone can edit or close it (her shop's tablet, her phone at home).
    expect(phone.get_by_text("6 left", exact=True)).to_be_visible()
    expect(phone.get_by_text(
        "Only this phone or browser can edit or close this listing. Create an account to have it "
        "on your other phones and computers.")).to_be_visible()

    assert ken.post(f"/api/catalog/{item_id}/claim").status_code == 201
    phone.goto("/#/catalog")
    expect(phone.locator(f'a[href="#/catalog/{item_id}"]')).to_contain_text("5 left")
    phone.goto(f"/#/u/{me['id']}")
    expect(phone.get_by_text("🎁 1 given")).to_be_visible()
    expect(phone.get_by_role("link", name=re.compile("Day-old bread and rolls"))).to_be_visible()
    # Someone who never served is not told "0m of it verified".
    expect(phone.get_by_text(re.compile("verified"))).to_have_count(0)


def test_a_guest_who_posts_a_project_is_told_only_this_phone_can_edit_it(phone):
    """As Rosa's offer (12-20): a guest's project is theirs on this browser alone until an
    account brings it to their other phones and computers, said where they manage it."""
    from playwright.sync_api import expect

    from tests.conftest import choose_name
    from tests.test_plain_words import _phone_guest
    from tests.test_rsvp import make_project

    guest, _me = _phone_guest(phone)
    choose_name(phone, "Rosa's Bakery")
    project = make_project(guest, title="Bread for the shelter")
    phone.goto(f"/#/projects/{project['id']}")
    expect(phone.get_by_text(
        "Only this phone or browser can edit this project. Create an account to have it on your "
        "other phones and computers.")).to_be_visible()
