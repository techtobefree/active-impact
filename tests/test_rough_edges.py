"""The rough edges seen while building F1 to F9 (F11), each as a person meets it.

An event over is no longer one to invite anyone to. A label is tied to its box, so
tapping the words puts the cursor in it. Post says what it still needs. An event under
way says so. The leader's code fits an iPhone 14's screen whole. A place, a date and a
length each keep a line. An iPhone guest hears to make an account before adding the
app to the Home Screen, which starts signed out. The wallet's coin has room. Who's
coming says "came" of someone who came and left, and keeps a name on one line. An event
page offers one way to post a photo. The check-in link under the leader's code stays
whole inside its card.
"""
from __future__ import annotations

import base64
import re
from datetime import datetime, timedelta, timezone

from app import db
from tests.conftest import check_in
from tests.test_plain_words import CLEANUP, _event_code_check_in, _phone_guest
from tests.test_rsvp import first_event, make_project

# A valid 1x1 PNG (e2e/tests/rsvp.spec.js's): the log screen draws a photo onto a
# canvas, so it must decode.
PNG_1x1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def _at(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


def _sign_in_phone(page, token):
    """The page's session becomes the account the token is for."""
    page.evaluate("t => { localStorage.setItem('ai_token', t); localStorage.removeItem('ai_user'); }",
                  token)


# ---- 1. no invitations to an event that is over -----------------------------------

def test_an_event_that_is_over_takes_no_invitations(register):
    rosa, ru, _ = register("rosa")
    june, ju, _ = register("june")
    assert june.post(f"/api/users/{ru['id']}/follow").status_code in (200, 201)
    done = first_event(make_project(rosa, title=CLEANUP, starts_at=_at(hours=-5), expected_minutes=60))
    later = first_event(make_project(rosa, title="Shoal Creek planting", starts_at=_at(days=1)))

    r = rosa.post(f"/api/events/{done['id']}/invite", json={"user_ids": [ju["id"]]})
    assert r.status_code == 409 and r.json()["detail"] == "event_over", r.text
    assert db.query_one("SELECT count(*) AS n FROM invites")["n"] == 0

    r = rosa.post(f"/api/events/{later['id']}/invite", json={"user_ids": [ju["id"]]})
    assert r.status_code == 200 and r.json() == {"invited": 1}, r.text


def test_the_page_of_an_event_that_is_over_offers_no_invite(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    done = first_event(make_project(rosa, title=CLEANUP, starts_at=_at(hours=-5), expected_minutes=60))
    later = first_event(make_project(rosa, title="Shoal Creek planting", starts_at=_at(days=1)))

    phone.goto(f"/#/events/{later['id']}")
    expect(phone.get_by_role("button", name="Invite people")).to_be_visible()
    phone.goto(f"/#/events/{done['id']}")
    expect(phone.get_by_text("Ended", exact=True)).to_be_visible()
    expect(phone.get_by_role("button", name="Invite people")).to_have_count(0)


# ---- 2. a label is tied to its box --------------------------------------------------

# Each screen with a form, and words of one of its labels, to know it has drawn.
FORMS = [
    ("#/register", "Email"), ("#/login", "Email"), ("#/projects/new", "Title"),
    ("#/catalog/new", "Title"), ("#/wallet", "Amount"), ("#/me", "Your name"), ("#/log", "Caption"),
]
TEXT_BOXES = ("text", "email", "password", "number", "datetime-local", "textarea", "select-one")


def test_every_label_is_tied_to_its_box_and_tapping_it_goes_there(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    project = make_project(rosa, title=CLEANUP)
    for hash, words in FORMS + [(f"#/projects/{project['id']}", None)]:
        phone.goto("/" + hash)
        if words:
            phone.locator("label", has_text=words).first.wait_for()
        else:   # an organizer's project page: its Add event form, opened
            _sign_in_phone(phone, rosa.headers["Authorization"][len("Bearer "):])
            phone.reload()
            phone.get_by_role("button", name="＋ Add event").click()
            phone.locator("form label", has_text="Starts at").first.wait_for()
        untied = phone.evaluate("""() => [...document.querySelectorAll('label')]
            .filter((l) => l.getClientRects().length && !l.control).map((l) => l.textContent.trim())""")
        assert untied == [], (hash, untied)
        unlabeled = phone.evaluate("""() => [...document.querySelectorAll('input, textarea, select')]
            .filter((i) => i.getClientRects().length && !['hidden', 'file', 'search'].includes(i.type)
                     && !i.labels.length && !i.getAttribute('aria-label'))
            .map((i) => i.name || i.placeholder || i.type)""")
        assert unlabeled == [], (hash, unlabeled)
        labels = phone.locator("label")
        for n in range(labels.count()):
            label = labels.nth(n)
            if not label.is_visible() or label.evaluate("l => l.control && l.control.type") not in TEXT_BOXES:
                continue
            label.click()
            assert label.evaluate("l => document.activeElement === l.control"), \
                (hash, label.inner_text())

    # The words beside a switch are its label too.
    phone.goto("/#/me")
    expect(phone.get_by_label("Dark mode")).to_have_attribute("type", "checkbox")
    phone.goto("/#/notifications")
    expect(phone.get_by_label(re.compile("^Tell me when"))).to_have_attribute("type", "checkbox")


# ---- 3. Post says what it still needs -----------------------------------------------

def test_post_says_what_it_still_needs(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    ev = first_event(make_project(rosa, title=CLEANUP))
    phone.goto(f"/#/log/{ev['id']}")
    post = phone.get_by_role("button", name="Post", exact=True)
    expect(post).to_be_disabled()
    expect(phone.get_by_text("Add a photo and a caption to post.")).to_be_visible()

    phone.locator("textarea").fill("Six bags off the east bank")
    expect(phone.get_by_text("Add a photo to post.")).to_be_visible()
    expect(post).to_be_disabled()

    phone.locator("input[type=file]").set_input_files(
        {"name": "bank.png", "mimeType": "image/png", "buffer": PNG_1x1})
    expect(post).to_be_enabled()
    expect(phone.get_by_text(re.compile("to post\\.$"))).to_have_count(0)

    phone.locator("textarea").fill("")
    expect(phone.get_by_text("Add a caption to post.")).to_be_visible()
    expect(post).to_be_disabled()


# ---- 4. an event under way says so ----------------------------------------------------

def test_an_event_under_way_says_it_is_happening_now(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    live = first_event(make_project(rosa, title=CLEANUP, starts_at=_at(minutes=-20), expected_minutes=180))
    later = first_event(make_project(rosa, title="Shoal Creek planting", starts_at=_at(minutes=30)))
    done = first_event(make_project(rosa, title="Old Hall sort", starts_at=_at(hours=-5), expected_minutes=60))

    phone.goto("/#/")
    expect(phone.locator("a.card", has_text=CLEANUP)).to_contain_text("Happening now")
    expect(phone.locator("a.card", has_text="Shoal Creek planting")).to_be_visible()
    expect(phone.locator("a.card", has_text="Shoal Creek planting")).not_to_contain_text("Happening now")

    phone.goto(f"/#/events/{live['id']}")
    expect(phone.locator("main section.card").first).to_contain_text("Happening now")
    for ev in (later, done):
        phone.goto(f"/#/events/{ev['id']}")
        expect(phone.locator("main section.card").first).to_be_visible()
        expect(phone.locator("main")).not_to_contain_text("Happening now")


# ---- 5. the leader's code, whole on an iPhone 14 --------------------------------------

def test_the_leaders_code_is_whole_on_an_iphone_14_without_scrolling(iphone):
    rosa, _me = _phone_guest(iphone)
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    iphone.goto(f"/#/events/{ev['id']}/lead")
    iphone.wait_for_function("""() => { const i = document.querySelector('img[alt="Check-in QR code"]');
                                        return i && i.complete && i.naturalWidth > 0; }""")
    box = iphone.evaluate("""() => {
        const q = document.querySelector('img[alt="Check-in QR code"]').getBoundingClientRect();
        return { y: scrollY, top: q.top, bottom: q.bottom, width: q.width,
                 bar: document.getElementById('topbar').getBoundingClientRect().bottom,
                 nav: document.getElementById('nav').getBoundingClientRect().top };
    }""")
    assert box["y"] == 0 and box["width"] >= 200, box
    assert box["bar"] <= box["top"] and box["bottom"] <= box["nav"], box


# ---- 6. place, date and length each on a line of its own ----------------------------

def test_the_check_in_screen_gives_place_date_and_length_a_line_each(register, phone):
    rosa, _r, _ = register("rosa")
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    phone.goto(f"/#/events/{ev['id']}/checkin")
    phone.get_by_text("Volunteer waiver").wait_for()
    tags = phone.evaluate("""() => [...document.querySelector('main .card').querySelectorAll('.tag')]
        .map((t) => { const r = t.getBoundingClientRect(); return [t.textContent, r.top, r.bottom]; })""")
    assert [t[0][:1] for t in tags] == ["📍", "🗓", "⏱"], tags
    for (_a, _t, above), (words, top, _b) in zip(tags, tags[1:]):
        assert top >= above, (words, tags)


# ---- 7. an iPhone guest makes an account before adding to the Home Screen -----------

ACCOUNT_FIRST = "Create an account first"


def _install_alert(page):
    said = []
    page.once("dialog", lambda d: (said.append(d.message), d.accept()))
    page.goto("/#/me")
    page.get_by_role("button", name=re.compile("Install app")).click()
    assert said, "no alert"
    return said[0]


def test_an_iphone_guest_hears_to_make_an_account_before_adding_the_app(register, iphone):
    from playwright.sync_api import expect

    iphone.goto("/#/notifications")
    card = iphone.locator(".card", has_text="On this phone")
    expect(card).to_contain_text("Add to Home Screen")
    expect(card).to_contain_text(ACCOUNT_FIRST)
    expect(card.get_by_role("link", name="Create an account")).to_have_attribute("href", "#/me")
    assert ACCOUNT_FIRST in _install_alert(iphone)

    # Someone with an account has one to sign in with: nothing to say.
    _june, _ju, token = register("june")
    _sign_in_phone(iphone, token)
    iphone.goto("/#/notifications")
    expect(card).to_contain_text("Add to Home Screen")
    expect(card).not_to_contain_text(ACCOUNT_FIRST)
    assert ACCOUNT_FIRST not in _install_alert(iphone)


# ---- 8. the wallet's coin has room ---------------------------------------------------

def test_the_wallets_coin_stands_clear_of_the_line_under_it(phone):
    phone.goto("/#/wallet")
    phone.get_by_text("Your balance").wait_for()
    gap = phone.evaluate("""() => {
        const label = [...document.querySelectorAll('.section-label')].find((l) => l.textContent === 'Your balance');
        const coin = label.nextElementSibling, line = coin.nextElementSibling;
        const ink = (n) => { const r = document.createRange(); r.selectNodeContents(n); return r.getBoundingClientRect(); };
        return ink(line).top - ink(coin).bottom;
    }""")
    assert gap >= 8, gap


# ---- 9, 10. Who's coming: "came", and a name on one line ----------------------------

def _whos_coming(phone, name):
    """The words of a person's row under Who's coming, and the lines their name and its
    pill each take, found and measured in one task (the lead screen redraws as it opens,
    tests/test_plain_words.py _row_lines)."""
    return phone.evaluate(
        """(name) => {
          const lines = (n) => {
            if (!n) return 0;
            const r = document.createRange(); r.selectNodeContents(n);
            const half = parseFloat(getComputedStyle(n).fontSize) / 2;
            const tops = [];
            for (const b of r.getClientRects()) if (!tops.some((t) => Math.abs(t - b.top) < half)) tops.push(b.top);
            return tops.length;
          };
          const label = [...document.querySelectorAll('.section-label')].find((l) => l.textContent.startsWith("Who's coming"));
          const link = [...label.nextElementSibling.querySelectorAll('a')].find((a) => a.textContent === name);
          const row = link.closest('.row');
          return { words: row.innerText, name: lines(link), pill: lines(row.querySelector('.pill')) };
        }""",
        name,
    )


def _checked_out(client, ev):
    me = client.get("/api/me").json()
    p = db.query_one("SELECT id FROM participations WHERE event_id=%s AND user_id=%s", (ev["id"], me["id"]))
    assert client.post(f"/api/participations/{p['id']}/checkout").status_code == 200


def test_whos_coming_says_came_of_someone_who_came_and_left(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    ev = rosa.get(f"/api/events/{ev['id']}").json()
    people = {}
    for key, name in (("june", "June Whitaker"), ("ken", "Ken Okafor"), ("hector", "Hector Ruiz")):
        people[key] = register(key, display_name=name)[0]
        assert people[key].post(f"/api/events/{ev['id']}/rsvp").status_code in (200, 201)
    # Ken scans June's code: he is checked in by it, she is seen but has not checked in.
    qr = people["june"].get("/api/me").json()["qr_token"]
    assert check_in(people["ken"], f"/api/scan/{qr}/{ev['id']}/confirm").status_code == 201
    _event_code_check_in(people["hector"], ev)
    _checked_out(people["ken"], ev)
    _checked_out(people["hector"], ev)

    phone.goto(f"/#/events/{ev['id']}/lead")
    expect(phone.get_by_text("Who's coming (3)")).to_be_visible()
    for name in ("Ken Okafor", "Hector Ruiz"):
        words = _whos_coming(phone, name)["words"]
        assert "came" in words and "seen" not in words and "checked in" not in words, (name, words)
    words = _whos_coming(phone, "June Whitaker")["words"]
    assert "seen" in words and "came" not in words, words


def test_whos_coming_keeps_a_name_on_one_line_on_a_phone(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    ev = rosa.get(f"/api/events/{ev['id']}").json()
    june, _ju, _ = register("june", display_name="June Whitaker")
    assert june.post(f"/api/events/{ev['id']}/rsvp").status_code in (200, 201)
    _event_code_check_in(june, ev)

    phone.goto(f"/#/events/{ev['id']}/lead")
    expect(phone.get_by_text("Who's coming (1)")).to_be_visible()
    row = _whos_coming(phone, "June Whitaker")
    assert "checked in" in row["words"], row
    assert (row["name"], row["pill"]) == (1, 1), row


# ---- 11. one way to post a photo on an event page -----------------------------------

def test_an_event_page_offers_one_way_to_post_a_photo(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    ev = first_event(make_project(rosa, title=CLEANUP))
    phone.goto(f"/#/events/{ev['id']}")
    expect(phone.get_by_text("No photos posted here yet")).to_be_visible()
    ways = phone.locator('a[href^="#/log"]:visible')
    expect(ways).to_have_count(1)
    expect(ways).to_have_text("＋ Post a photo here")
    expect(ways).to_have_attribute("href", f"#/log/{ev['id']}")


# ---- 12. the check-in link under the leader's code stays in its card ----------------

def test_the_link_under_the_leaders_code_stays_whole_inside_its_card_on_an_iphone_14(iphone):
    rosa, _me = _phone_guest(iphone)
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    # A code may hold a hyphen (secrets.token_urlsafe: about one in eight), where a line can break.
    db.query("UPDATE events SET checkin_code = 'Xy-9_k2Q' WHERE id = %s", (ev["id"],))
    ev = rosa.get(f"/api/events/{ev['id']}").json()
    iphone.goto(f"/#/events/{ev['id']}/lead")
    find = "[...document.querySelectorAll('main .code')].find(e => e.textContent.includes('/#/c/'))"
    iphone.wait_for_function(f"() => !!{find}")
    seen = iphone.evaluate(f"""() => {{
        const s = {find};
        const card = s.closest('.card'), c = card.getBoundingClientRect(), r = s.getBoundingClientRect();
        const pad = parseFloat(getComputedStyle(card).paddingRight);
        return {{ host: location.host, text: s.textContent, left: r.left, right: r.right,
                 inner: c.right - pad, cardLeft: c.left, lines: s.getClientRects().length,
                 px: parseFloat(getComputedStyle(s).fontSize), clipped: s.scrollWidth > s.clientWidth }};
    }}""")
    # The test's host is as long as live's, so the measure holds there too.
    assert len(seen["host"]) >= len("sidekick.center"), seen
    assert seen["text"] == f"{seen['host']}/#/c/{ev['checkin_code']}", seen  # whole
    assert seen["cardLeft"] <= seen["left"] and seen["right"] <= seen["inner"], seen  # inside
    assert seen["lines"] == 1 and seen["px"] >= 14 and not seen["clipped"], seen  # readable


# ---- 13. a box that came filled is not emptied unsaid -----------------------------

def test_a_name_or_a_waiver_emptied_is_asked_for_not_saved_as_done(register, phone):
    from playwright.sync_api import expect

    sent = []
    phone.on("request", lambda r: sent.append(r.url) if r.method == "PATCH" else None)

    def emptied(label, button):
        box = phone.get_by_label(label, exact=True)
        expect(box).not_to_have_value("")
        box.fill("")
        phone.get_by_role("button", name=button, exact=True).click()
        phone.wait_for_timeout(500)   # a save would have gone by now
        assert box.evaluate("b => b.validity.valueMissing") and not sent, (label, sent)

    phone.goto("/#/me")                       # a guest
    emptied("Your name", "Rename")

    rosa, _r, token = register("rosa_emptied")
    pid = make_project(rosa, waiver_text="Wear gloves at the creek.")["id"]
    _sign_in_phone(phone, token)
    phone.goto("about:blank")
    phone.goto("/#/me")
    emptied("Display name", "Save changes")
    phone.goto(f"/#/projects/{pid}")
    phone.get_by_role("button", name="Edit project").click()
    emptied("Waiver", "Save changes")


def test_another_shifts_contact_can_still_be_left_blank(register, phone):
    from playwright.sync_api import expect

    ana, _a, token = register("ana_shift")
    r = ana.post("/api/hours", json={
        "organization": "Westside Library", "what": "Shelved books", "supervisor": "Sam Lee",
        "supervisor_contact": "sam@example.org", "served_on": datetime.now().date().isoformat(), "minutes": 60})
    assert r.status_code == 201, r.text

    phone.goto("/#/")
    phone.wait_for_function("localStorage.getItem('ai_token')")   # else the guest's lands on hers
    _sign_in_phone(phone, token)
    phone.goto("about:blank")
    phone.goto(f"/#/hours/new/{r.json()['id']}")
    contact = phone.get_by_label("Their email or phone (optional)")
    expect(contact).to_have_value("sam@example.org")
    contact.fill("")                          # Sam is beside her today: she shows the code
    phone.get_by_label("Hours", exact=True).fill("2")
    phone.get_by_role("button", name="Save, then show the code").click()
    expect(phone).to_have_url(re.compile(r"#/hours/(?!new)\d+$"))
    assert [h["supervisor_contact"] for h in ana.get("/api/me/hours").json()].count(None) == 1
