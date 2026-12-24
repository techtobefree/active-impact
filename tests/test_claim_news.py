"""A claim reaches both people (F7, SOCIAL.md S18).

The catalog is where "a business has extra food ... and you can spend your tokens
to get the food" (intent.md). A claim is the redemption (T11) and stays exactly
that; what these add is the news of it: the giver hears who claimed what, in the
bell and on the phone, so they know to set it aside, and the claimer's screen
says what happens next in plain words.
"""
from __future__ import annotations

import re
import time

import pytest

from app import db, tokens
from tests.conftest import choose_name


def _offer(client, title="Day-old bread", price=0, quantity=None):
    body = {"kind": "offer", "title": title, "price_tokens": price}
    if quantity is not None:
        body["quantity"] = quantity
    r = client.post("/api/catalog", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _claim(client, item_id):
    r = client.post(f"/api/catalog/{item_id}/claim")
    assert r.status_code == 201, r.text
    return r.json()


def _fund(uid, amount):
    with db.tx() as c:
        tokens.mint(c, uid, amount)


@pytest.fixture
def sent(monkeypatch):
    """Every push payload the app hands to a device, in order."""
    from app import push

    out = []
    monkeypatch.setattr(push, "_deliver", lambda sub, payload, signer, subject: out.append(payload))
    yield out
    # The pool is shut down to wait for its sends; the next test gets a fresh one.
    from concurrent.futures import ThreadPoolExecutor
    if push._pool._shutdown:
        push._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="push")


def _drain():
    from app import push
    push._pool.shutdown(wait=True)


# ---- the giver's bell -------------------------------------------------------

def test_the_giver_hears_who_claimed_what(register):
    hector, hu, _ = register("hector", display_name="Hector")
    denise, du, _ = register("denise", display_name="Denise")
    item = _offer(hector)
    _claim(denise, item["id"])

    data = hector.get("/api/notifications").json()
    assert data["unread"] == 1
    news = data["items"][0]
    assert news["kind"] == "claimed"
    assert news["actor"]["id"] == du["id"] and news["actor"]["display_name"] == "Denise"
    assert news["item"] == {"id": item["id"], "title": "Day-old bread"}


def test_each_claim_is_its_own_news(register):
    hector, _h, _ = register("hector")
    denise, _d, _ = register("denise")
    marco, _m, _ = register("marco")
    item = _offer(hector, quantity=5)
    _claim(denise, item["id"])
    _claim(marco, item["id"])
    _claim(denise, item["id"])          # a second loaf is a second thing to set aside

    data = hector.get("/api/notifications").json()
    assert data["unread"] == 3
    assert [n["actor"]["display_name"] for n in data["items"]] == ["denise", "marco", "denise"]


def test_seen_clears_claims_from_the_badge_and_keeps_them(register):
    hector, _h, _ = register("hector")
    denise, _d, _ = register("denise")
    _claim(denise, _offer(hector)["id"])
    hector.post("/api/notifications/seen")
    data = hector.get("/api/notifications").json()
    assert data["unread"] == 0
    assert data["items"][0]["kind"] == "claimed"


def test_notifications_off_silences_claims_as_it_does_invites(register):
    hector, _h, _ = register("hector")
    denise, _d, _ = register("denise")
    hector.patch("/api/me", json={"notify_activity": False})
    _claim(denise, _offer(hector)["id"])
    assert hector.get("/api/notifications").json()["unread"] == 0


def test_a_claim_is_news_for_the_giver_only(register):
    """Like an invite (S13), a claim is addressed to one person: who took the free
    food is nobody else's news. It is in no feed, on nobody's page, and not in the
    claimer's own bell."""
    hector, hu, _ = register("hector")
    denise, du, _ = register("denise")
    watcher, _w, _ = register("watcher")
    watcher.post(f"/api/users/{du['id']}/follow")
    watcher.post(f"/api/users/{hu['id']}/follow")
    _claim(denise, _offer(hector)["id"])

    assert watcher.get("/api/feed/following").json() == []
    assert watcher.get("/api/notifications").json() == {"unread": 0, "items": []}
    assert denise.get(f"/api/users/{du['id']}/activity").json() == []
    assert denise.get("/api/notifications").json() == {"unread": 0, "items": []}


def test_a_refused_claim_tells_nobody(register, sent):
    hector, _h, _ = register("hector")
    hector.post("/api/push/subscribe", json={
        "endpoint": "https://fcm.googleapis.com/fcm/send/hector", "p256dh": "k", "auth": "a"})
    broke, _b, _ = register("broke")
    item = _offer(hector, title="Bike tune", price=9)
    r = broke.post(f"/api/catalog/{item['id']}/claim")
    assert r.status_code == 409 and r.json()["detail"] == "insufficient_balance"
    _drain()

    assert hector.get("/api/notifications").json() == {"unread": 0, "items": []}
    assert sent == []


# ---- the giver's phone ------------------------------------------------------

def test_the_givers_phone_buzzes_with_who_and_what(register, sent):
    hector, _h, _ = register("hector", display_name="Hector")
    hector.post("/api/push/subscribe", json={
        "endpoint": "https://fcm.googleapis.com/fcm/send/hector", "p256dh": "k", "auth": "a"})
    denise, _d, _ = register("denise", display_name="Denise")
    item = _offer(hector)
    _claim(denise, item["id"])
    _drain()

    assert sent == [{
        "title": "Denise",
        "body": "claimed Day-old bread",
        "url": f"#/catalog/{item['id']}",
    }]


def test_only_the_givers_devices_buzz(register, sent):
    hector, hu, _ = register("hector")
    denise, du, _ = register("denise")
    follower, _f, _ = register("follower")
    follower.post(f"/api/users/{du['id']}/follow")
    for who, name in ((denise, "denise"), (follower, "follower")):
        who.post("/api/push/subscribe", json={
            "endpoint": f"https://fcm.googleapis.com/fcm/send/{name}", "p256dh": "k", "auth": "a"})
    _claim(denise, _offer(hector)["id"])
    _drain()
    assert sent == []                   # hector has no device; nobody else is told


def test_a_priced_claim_still_retires_its_tokens(register, sent):
    """Nothing about what a claim is changes (T11, T12): the news rides on it."""
    hector, hu, _ = register("hector")
    hector.post("/api/push/subscribe", json={
        "endpoint": "https://fcm.googleapis.com/fcm/send/hector", "p256dh": "k", "auth": "a"})
    denise, du, _ = register("denise")
    _fund(du["id"], 5)
    item = _offer(hector, title="Bike tune", price=3)
    claim = _claim(denise, item["id"])
    _drain()

    assert claim["status"] == "redeemed" and claim["price_tokens"] == 3
    assert db.query_one("SELECT balance FROM users WHERE id=%s", (du["id"],))["balance"] == 2
    assert db.query_one("SELECT balance FROM users WHERE id=%s", (hu["id"],))["balance"] == 0
    assert [p["body"] for p in sent] == ["claimed Bike tune"]


# ---- on the phones, in a browser --------------------------------------------

def _guest_claims(phone, item_id, accept=True):
    """The phone (a guest) opens the offer and taps Claim; returns what it was asked."""
    asked = []

    def answer(d):
        asked.append(d.message)
        d.accept() if accept else d.dismiss()

    before = _claims_on(item_id)
    choose_name(phone, "Denise")
    phone.on("dialog", answer)
    phone.goto(f"/#/catalog/{item_id}")
    phone.get_by_role("button", name=re.compile("^Claim")).click()
    if accept:                          # the claim lands, as the server has it
        deadline = time.monotonic() + 5
        while _claims_on(item_id) == before and time.monotonic() < deadline:
            time.sleep(0.05)
    else:
        phone.wait_for_timeout(500)
    phone.remove_listener("dialog", answer)
    return asked


def _claims_on(item_id):
    return db.query_one("SELECT COUNT(*) AS c FROM catalog_claims WHERE item_id=%s", (item_id,))["c"]


def test_a_free_claim_asks_first_as_a_priced_one_does(register, phone):
    hector, _h, _ = register("hector", display_name="Hector")
    item = _offer(hector)

    asked = _guest_claims(phone, item["id"], accept=False)
    assert len(asked) == 1 and "Hector" in asked[0]
    assert _claims_on(item["id"]) == 0  # said no: nothing taken

    _guest_claims(phone, item["id"])
    assert _claims_on(item["id"]) == 1


def test_a_free_claim_says_what_happens_next_once_with_no_token_talk(register, phone):
    from playwright.sync_api import expect

    hector, _h, _ = register("hector", display_name="Hector")
    item = _offer(hector, quantity=3)
    _guest_claims(phone, item["id"])

    card = phone.locator(".card", has_text="yours to collect")
    expect(card).to_be_visible()
    text = card.inner_text()
    assert "Hector has been told" in text
    assert text.lower().count("yours to collect") == 1
    assert not re.search(r"redeem|retire|token|🪙", text, re.I), text


def test_a_priced_claim_says_the_same_and_what_it_cost(register, phone):
    from playwright.sync_api import expect

    hector, _h, _ = register("hector", display_name="Hector")
    item = _offer(hector, title="Bike tune", price=2, quantity=3)
    phone.goto("/#/")
    expect(phone.locator("#balance")).to_be_visible()
    guest = db.query_one("SELECT id FROM users WHERE email IS NULL ORDER BY id DESC LIMIT 1")
    _fund(guest["id"], 2)

    asked = _guest_claims(phone, item["id"])
    assert "2 🪙" in asked[0] and "Hector" in asked[0]
    card = phone.locator(".card", has_text="yours to collect")
    expect(card).to_be_visible()
    text = card.inner_text()
    assert "Hector has been told" in text and "2 🪙 spent" in text
    assert not re.search(r"redeem", text, re.I), text


def test_a_free_offer_posts_without_typing_a_price(phone):
    from playwright.sync_api import expect

    choose_name(phone, "Hector")
    phone.goto("/#/catalog/new")
    phone.locator("input[name=title]").fill("Day-old bread")
    phone.get_by_role("button", name="Post", exact=True).click()
    expect(phone.get_by_role("heading", name="Day-old bread")).to_be_visible()
    row = db.query_one("SELECT price_tokens FROM catalog_items WHERE title = 'Day-old bread'")
    assert row["price_tokens"] == 0


def test_the_givers_bell_shows_who_claimed_what(register, phone):
    from playwright.sync_api import expect

    choose_name(phone, "Hector")
    phone.goto("/#/catalog/new")         # the giver, on their phone, posts bread
    phone.locator("input[name=title]").fill("Day-old bread")
    phone.get_by_role("button", name="Post", exact=True).click()
    expect(phone.get_by_role("heading", name="Day-old bread")).to_be_visible()
    item = db.query_one("SELECT id FROM catalog_items WHERE title = 'Day-old bread'")

    denise, _d, _ = register("denise", display_name="Denise")
    _claim(denise, item["id"])
    phone.goto("/#/notifications")
    news = phone.locator("article.activity", has_text="Denise")
    expect(news).to_contain_text("Denise claimed Day-old bread")
    assert news.get_by_role("link", name="Day-old bread").get_attribute("href") == f"#/catalog/{item['id']}"


# ---- the giver's own offer page -----------------------------------------------

# Headless Chrome has no push service, so the platform call that needs one is
# stubbed (as e2e/tests/push.spec.js does); asking, registering and what the
# screen says are the app's own.
_FAKE_PUSH = """
(() => {
  const fake = {
    endpoint: 'https://fcm.googleapis.com/fcm/send/giver',
    toJSON: () => ({ endpoint: 'https://fcm.googleapis.com/fcm/send/giver', keys: { p256dh: 'k', auth: 'a' } }),
    unsubscribe: () => Promise.resolve(true),
  };
  let current = null;
  const install = (reg) => {
    Object.defineProperty(reg, 'pushManager', { configurable: true, value: {
      subscribe: () => { current = fake; return Promise.resolve(fake); },
      getSubscription: () => Promise.resolve(current),
    } });
    return reg;
  };
  const ready = navigator.serviceWorker.ready;
  Object.defineProperty(navigator.serviceWorker, 'ready', { get: () => ready.then(install), configurable: true });
})();
"""


def _post_bread(phone, price=None):
    """The phone (a guest) posts an offer, as the giver; returns its id."""
    from playwright.sync_api import expect

    choose_name(phone, "Hector")
    phone.goto("/#/catalog/new")
    phone.locator("input[name=title]").fill("Day-old bread")
    if price is not None:
        phone.locator("input[name=price_tokens]").fill(str(price))
    phone.get_by_role("button", name="Post", exact=True).click()
    expect(phone.get_by_role("heading", name="Day-old bread")).to_be_visible()
    return db.query_one("SELECT id FROM catalog_items WHERE title = 'Day-old bread'")["id"]


def _section(phone, label):
    """The text from a section label to the next one, as a person reads it."""
    return phone.evaluate(
        """(label) => {
          const heads = [...document.querySelectorAll('.section-label')];
          const at = heads.find((h) => h.textContent.trim() === label);
          if (!at) return null;
          let text = '', n = at.nextElementSibling;
          while (n && !n.classList.contains('section-label')) { text += n.innerText + '\\n'; n = n.nextElementSibling; }
          return text;
        }""",
        label,
    )


def test_the_givers_page_says_who_claimed_a_free_offer_and_when(register, phone):
    from playwright.sync_api import expect

    item_id = _post_bread(phone)
    expect(phone.get_by_text("Nobody has claimed this yet")).to_be_visible()
    assert "Nobody has claimed this yet" in (_section(phone, "Claimed") or "")

    denise, _d, _ = register("denise", display_name="Denise")
    _claim(denise, item_id)
    phone.reload()
    expect(phone.get_by_text("claimed this")).to_be_visible()
    text = _section(phone, "Claimed")
    assert "Denise" in text and "claimed this" in text
    assert re.search(r"\d{1,2}:\d{2}", text), text          # when, to the minute
    assert not re.search(r"redeem|retire|token|🪙", text, re.I), text


def test_the_givers_page_names_tokens_where_some_were_spent(register, phone):
    from playwright.sync_api import expect

    item_id = _post_bread(phone, price=2)
    denise, du, _ = register("denise", display_name="Denise")
    _fund(du["id"], 5)
    _claim(denise, item_id)
    phone.reload()
    expect(phone.get_by_text("claimed this, 2 🪙 spent")).to_be_visible()
    text = _section(phone, "Claimed")
    assert "2 🪙 spent" in text and not re.search(r"redeem", text, re.I), text


def test_the_givers_page_offers_to_buzz_this_phone_until_it_does(phone):
    from playwright.sync_api import expect

    phone.context.grant_permissions(["notifications"])
    phone.context.add_init_script(_FAKE_PUSH)
    item_id = _post_bread(phone)

    card = phone.locator(".card", has_text="when someone claims this")
    expect(card).to_be_visible()
    card.get_by_role("button", name="Notify me on this phone").click()
    expect(card).to_have_count(0)                            # on: nothing more to offer
    assert db.query_one("SELECT COUNT(*) AS c FROM push_subscriptions")["c"] == 1

    phone.goto("/#/")
    phone.goto(f"/#/catalog/{item_id}")
    expect(phone.get_by_role("heading", name="Day-old bread")).to_be_visible()
    phone.wait_for_timeout(1000)                             # its state has been asked by now
    expect(phone.get_by_text("Notify me on this phone")).to_have_count(0)


def test_a_phone_that_cannot_buzz_is_offered_nothing(phone):
    from playwright.sync_api import expect

    phone.context.add_init_script("delete window.PushManager;")
    _post_bread(phone)
    phone.wait_for_timeout(1000)
    expect(phone.get_by_text("Notify me on this phone")).to_have_count(0)
    expect(phone.get_by_text("Home Screen")).to_have_count(0)


def test_claim_another_is_a_plain_button_as_share_is(register, phone):
    """Rosa M. took one loaf of six, for six families: what the screen asks of her next is not
    a second loaf (human's walk, 12-20). Claim another stays, as plain as Share."""
    from playwright.sync_api import expect

    hector, _h, _ = register("hector", display_name="Hector")
    item = _offer(hector, quantity=6)
    _guest_claims(phone, item["id"])

    again = phone.get_by_role("button", name="Claim another")
    expect(again).to_be_visible()
    share = phone.get_by_role("button", name="Share")
    assert again.get_attribute("class") == share.get_attribute("class") == "act block"


@pytest.mark.parametrize("device, word", [
    ("Desktop Chrome", "computer"), ("iPad Pro 11", "tablet"), ("Pixel 7", "phone")])
def test_the_offer_names_the_device_she_is_on(live_server, device, word):
    """The baker posts at her shop's computer: the card that offers to notify her names the
    computer, not a phone (human's walk, 12-20); a tablet is a tablet. By its pointer: a fine
    one is a computer, a touch screen a tablet from 600 wide on its short side, else a phone."""
    from playwright.sync_api import expect
    from tests.conftest import _chrome_page

    with _chrome_page(live_server, _FAKE_PUSH, device=device) as page:
        page.context.grant_permissions(["notifications"])
        _post_bread(page)
        card = page.locator(".card", has_text="when someone claims this")
        expect(card).to_be_visible()
        assert [x for x in card.inner_text().splitlines() if x.strip()][:2] == [
            f"On this {word}",
            f"Get a notification on this {word} when someone claims this, even when the app is closed."]
        expect(card.get_by_role("button", name=f"Notify me on this {word}")).to_be_visible()


def test_the_wallet_says_claimed_too(register, phone):
    from playwright.sync_api import expect

    item_id = _post_bread(phone)                             # the phone gives bread
    denise, _d, _ = register("denise", display_name="Denise")
    _claim(denise, item_id)
    hector, _h, _ = register("hector", display_name="Hector")
    other = _offer(hector, title="Soup")
    _guest_claims(phone, other["id"])                        # and takes soup

    phone.goto("/#/wallet")
    expect(phone.get_by_text("Soup")).to_be_visible()
    expect(phone.get_by_text(re.compile("Denise"))).to_be_visible()
    page = phone.locator("#view").inner_text()
    assert not re.search(r"redeem|request", page, re.I), page
    assert "claimed" in page.lower()


def test_every_page_of_the_bell_holds_the_next_of_its_news_none_skipped_none_twice(register):
    """Hector's bell has 15 claims on his bread and 15 RSVPs of Denise's, whom he
    follows, one after the other, and 2 invitations. Paged 20 at a time as the bell's
    Load more asks, every one of the 32 comes once, newest first: each page was each
    source's own next 20, so the second page skipped the 11th to the 20th of each."""
    from tests.test_rsvp import first_event, make_project

    hector, h, _ = register("hector")
    denise, d, _ = register("denise")
    assert hector.post(f"/api/users/{d['id']}/follow").status_code < 300
    assert denise.post(f"/api/users/{h['id']}/follow").status_code < 300
    item = _offer(hector)
    for i in range(15):
        ev = first_event(make_project(denise, title=f"Drive {i}"))
        assert denise.post(f"/api/events/{ev['id']}/rsvp").status_code == 200
        _claim(denise, item["id"])
        if i < 2:
            assert denise.post(f"/api/events/{ev['id']}/invite", json={"user_ids": [h["id"]]}).status_code == 200
    every = [(n["kind"], n["id"]) for n in hector.get("/api/notifications?limit=100").json()["items"]]
    assert len(every) == 32

    paged, offset = [], 0
    while True:
        items = hector.get(f"/api/notifications?limit=20&offset={offset}").json()["items"]
        paged += [(n["kind"], n["id"]) for n in items]
        offset += len(items)
        if len(items) < 20:
            break
    assert paged == every


def test_a_claimant_the_giver_blocked_is_not_news(register, sent):
    """A free offer with no limit takes any number of claims, each under whatever name the
    claimant has just typed: blocking them ends the buzzing, the bell rows and the count. The
    claim itself stands."""
    hector, _h, _ = register("hector")
    hector.post("/api/push/subscribe", json={
        "endpoint": "https://fcm.googleapis.com/fcm/send/hector", "p256dh": "k", "auth": "a"})
    pest, pu, _ = register("pest")
    denise, _d, _ = register("denise")
    item = _offer(hector)
    assert hector.post(f"/api/users/{pu['id']}/block").status_code == 200
    _claim(pest, item["id"])
    _claim(denise, item["id"])
    _drain()

    data = hector.get("/api/notifications").json()
    assert data["unread"] == 1
    assert [n["actor"]["display_name"] for n in data["items"]] == ["denise"]
    assert [p["title"] for p in sent] == ["denise"]
    assert len(hector.get("/api/claims?role=poster").json()) == 2
