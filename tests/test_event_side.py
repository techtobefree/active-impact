"""What the second simulation's people hit on the event's side (sim run 20261209-104241,
findings 4, 9, 10, 11 and 14), each said where it bites.

1. The waiver is signed at check-in, by scanning and I agree: said where it is shown (the
   event's page and the project's, before it is opened), under ✓ Going, and on the leader's
   Who's coming for someone not checked in yet. Nothing to sign ahead of the day.
2. A length of time is written one way, fmtDuration's (2h 44m), wherever a person sees their
   own or an event's; a check-out gives the rule from the time to the tokens; one token is
   "＋1 token"; the check-in screen says the tokens come at check-out, once a leader has scanned
   the person.
3. An event's time while someone is still there says it is so far, theirs not in it.
4. Checked out, the event still on: the button says Check in again, and beside it how the
   check-out went: when, how long, the tokens.
5. The leader's screen says whose the code is (people arriving) and whose Check in yourself.
6. The roster prints (Print roster, beside Print sign): the project, the place and date, each
   check-in with in, out, the time and the waiver's version and when it was agreed, the total,
   and nothing else of the app; forty people too, and in Dark mode.
7. Both printed records, My service (tests/test_own_side.py) and the roster, say where they
   come from: the app's name, the site's address, the day printed.
8. Show my code says what it is for before it is opened.
"""
from __future__ import annotations

import re

from app import db
from tests.conftest import choose_name
from tests.test_my_service import _session
from tests.test_own_side import _check_in_by_code
from tests.test_plain_words import CLEANUP, _event_code_check_in, _phone_guest
from tests.test_rsvp import first_event, make_project
from tests.test_sign import INCH, WORDS, _fills, _pages

PAVILION = "Govalle Park pavilion"
AT_CHECKIN = ("You sign the waiver when you check in at the event: scanning its code and tapping I agree "
              "is your signature. Nothing to sign before.")
GOING = "You sign the waiver at check-in. Nothing to sign before."
TOKEN_RULE = "Each check-in earns 1 🪙 an hour, to the nearest hour, up to twice the event's planned time."
TIME = r"\d{1,2}:\d{2}\s?[AP]M"
FROM = re.compile(r"Active Impact · 127\.0\.0\.1:\d+ · printed \w{3}, \w{3} \d{1,2}, \d{4}")


def _lines(scope):
    return [ln.strip() for ln in scope.inner_text().splitlines() if ln.strip()]


def _checked_in(client, ev, minutes):
    """``client`` checked in at the event by its code, ``minutes`` ago as the server has it;
    its participation's id."""
    _event_code_check_in(client, ev)
    me = client.get("/api/me").json()["id"]
    return db.query_one("UPDATE participations SET checked_in_at = now() - make_interval(mins => %s) "
                        "WHERE event_id = %s AND user_id = %s RETURNING id", (minutes, ev["id"], me))["id"]


# ---- 1. the waiver is signed at check-in --------------------------------------------

def test_the_waiver_says_it_is_signed_at_check_in_where_it_is_shown_and_to_someone_going(register, phone):
    from playwright.sync_api import expect

    rosa, rosa_me, rosa_token = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(creek)
    june, _june_me = _phone_guest(phone)
    choose_name(phone, "June Whitaker")

    # Where it is shown, read before it is opened: the event's page and the project's.
    for path in (f"/#/events/{ev['id']}", f"/#/projects/{creek['id']}"):
        phone.goto(path)
        waiver = phone.locator("#view details", has_text="Waiver (v1)")
        expect(waiver).not_to_have_attribute("open", "")
        expect(waiver.get_by_text(AT_CHECKIN)).to_be_visible()

    # To someone going: under ✓ Going.
    phone.goto(f"/#/events/{ev['id']}")
    phone.get_by_role("button", name="RSVP", exact=True).click()
    head = phone.locator("#view section.card").first
    expect(head.get_by_role("button", name="✓ Going")).to_be_visible()
    expect(head.locator(".at-checkin")).to_have_text(GOING)

    # Rosa's Who's coming: June, not checked in yet, signs it when she does; then she has.
    _session(phone, rosa_token, rosa_me)
    phone.goto(f"/#/events/{ev['id']}/lead")
    row = phone.locator("#view section.card > .row", has_text="June Whitaker")
    expect(row).to_contain_text("Signs the waiver when they check in")
    _event_code_check_in(june, ev)
    expect(row).to_contain_text("checked in")
    expect(row).not_to_contain_text("Signs the waiver")
    expect(phone.locator("#view")).to_contain_text("✍️ Agreed to waiver v1")


# ---- 2. one way to write a length of time ---------------------------------------------

def test_time_is_written_one_way_and_a_check_out_gives_the_rule_to_its_tokens(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(creek)
    _ken, ken_me = _phone_guest(phone)
    choose_name(phone, "Ken Okafor")

    # At check-in, before the leader's scan (by SQL after it): the tokens come at check-out, once she has.
    _check_in_by_code(phone, ev, 164, leader=_r)
    expect(phone.locator("#view")).to_contain_text(
        "Your tokens come when you check out and a leader has scanned your code, 1 🪙 an hour.")

    # At check-out: the time, the tokens, and the rule from the one to the other.
    phone.get_by_role("button", name="Check out").click()
    done = phone.locator("#view .card", has_text="Checked out. Thanks for showing up!")
    expect(done).to_contain_text("2h 44m of service: ＋3 tokens added to your wallet.")
    assert _lines(done)[2] == TOKEN_RULE, _lines(done)

    # Over: each check-out, and the rule.
    db.query("UPDATE events SET status = 'completed' WHERE id = %s", (ev["id"],))
    phone.reload()
    over = phone.locator("#view .card", has_text="This event is over. Thanks for coming!")
    expect(over).to_contain_text("2h 44m, ＋3 tokens.")
    expect(over).to_contain_text(TOKEN_RULE)

    # His time here and the event's, as the check-out wrote it: the event's page, the
    # project's, his profile.
    phone.goto(f"/#/events/{ev['id']}")
    head = phone.locator("#view section.card").first
    expect(head.locator(".pill")).to_have_text(["Ended", "🎉 2h 44m"])
    expect(head).to_contain_text("👥 1 came · 2h 44m in all")
    phone.goto(f"/#/projects/{creek['id']}")
    expect(phone.locator("#view section.card .pill.green")).to_have_text("🎉 2h 44m")
    phone.goto(f"/#/u/{ken_me['id']}")
    expect(phone.locator("#view")).to_contain_text("⏱ 2h 44m served")
    expect(phone.locator("#view")).not_to_contain_text("hours")

    # One token is a token.
    hall = first_event(make_project(rosa, title="Food bank sort"))
    _check_in_by_code(phone, hall, 60, leader=_r)
    phone.get_by_role("button", name="Check out").click()
    expect(phone.locator("#view")).to_contain_text("1h of service: ＋1 token added to your wallet.")
    expect(phone.locator("#toast")).to_have_text("＋1 token")


# ---- 3. an event's time while someone is still there ---------------------------------

def test_an_events_time_while_someone_is_still_there_is_so_far_and_says_so(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    june, _j, _ = register("june", display_name="June Whitaker")
    ken, _k, _ = register("ken", display_name="Ken Okafor")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION, expected_minutes=120))
    out = _checked_in(june, ev, 115)
    assert june.post(f"/api/participations/{out}/checkout").status_code == 200
    still = _checked_in(ken, ev, 140)
    # Over by its planned time (2 hours), Ken still there, short of the cap (4 hours).
    db.query("UPDATE events SET starts_at = now() - interval '150 minutes' WHERE id = %s", (ev["id"],))

    phone.goto(f"/#/events/{ev['id']}/lead")
    so_far = "2 came · 1h 55m so far · 1 still here, not counted yet"
    expect(phone.locator("#view .meta").first).to_contain_text(f"👥 {so_far}")
    expect(phone.locator("#view .section-label", has_text="Roster")).to_have_text(f"Roster · {so_far}")

    # Ken checks out: all of it, in all.
    assert ken.post(f"/api/participations/{still}/checkout").status_code == 200
    expect(phone.locator("#view .meta").first).to_contain_text("👥 2 came · 4h 15m in all")
    phone.goto(f"/#/events/{ev['id']}")
    expect(phone.locator("#view .meta").first).to_contain_text("👥 2 came · 4h 15m in all")


# ---- 4. checked out, the event still on ----------------------------------------------

def test_checked_out_with_the_event_still_on_says_how_it_went_beside_check_in_again(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(creek)
    _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    _check_in_by_code(phone, ev, 115, leader=_r)
    phone.get_by_role("button", name="Check out").click()
    phone.get_by_text("Checked out. Thanks for showing up!").wait_for()

    # At a time on the event's day (a check-out on another day would carry its date).
    went = re.compile(rf"^You checked out at {TIME}: 1h 55m, ＋2 tokens\.$")
    for path, cards in ((f"/#/events/{ev['id']}", "#view section.card"),
                        (f"/#/projects/{creek['id']}", "#view section.card"),
                        ("/#/", "#view a.card")):
        phone.goto(path)
        card = phone.locator(cards, has=phone.get_by_role("button", name="Check in again"))
        expect(card).to_have_count(1)
        expect(card.locator(".my-outcome")).to_have_text(went)
        expect(phone.get_by_role("button", name="Check in", exact=True)).to_have_count(0)


def test_check_in_again_leaves_the_details_the_width_check_in_left_them(register, phone):
    """On a phone (390 wide), the event's page, the project's and the feed card: the details
    beside Check in again are as wide as beside Check in, so the title, the place and the date
    break where they did."""
    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(creek)
    _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    _check_in_by_code(phone, ev, 115, leader=_r)
    phone.get_by_role("button", name="Check out").click()
    phone.get_by_text("Checked out. Thanks for showing up!").wait_for()

    for path in (f"/#/events/{ev['id']}", f"/#/projects/{creek['id']}", "/#/"):
        phone.goto(path)
        again = phone.get_by_role("button", name="Check in again", exact=True)
        again.wait_for()
        # The details' width beside it, then beside the same button saying Check in.
        widths = again.evaluate("""(b) => {
          const details = () => b.closest('.action-cell').parentElement.querySelector(':scope > .grow');
          const was = details().getBoundingClientRect().width;
          b.textContent = 'Check in';
          return [was, details().getBoundingClientRect().width];
        }""")
        assert widths[0] == widths[1], (path, widths)


# ---- 5. whose the code is, and whose Check in yourself --------------------------------

def test_the_leaders_screen_says_the_code_is_for_people_arriving_and_check_in_yourself_is_hers(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    phone.goto(f"/#/events/{ev['id']}/lead")
    card = phone.locator("#view section.card", has=phone.get_by_role("img", name="Check-in QR code"))
    expect(card.get_by_role("link", name="Check in yourself")).to_be_visible()
    lines = _lines(card)
    assert lines[0] == "For people arriving: they scan this code with their phone's camera to check in.", lines
    assert lines[lines.index("Check in yourself") - 1] == "For you, on this phone:", lines


# ---- 6, 7. the roster prints, and says where it comes from ----------------------------

def _print_roster(phone):
    phone.evaluate("() => { window.__printed = 0; window.print = () => { window.__printed++; }; }")
    phone.get_by_role("button", name="🖨 Print roster").click()
    assert phone.evaluate("window.__printed") == 1
    assert phone.title() == f"{CLEANUP} roster"  # the name a PDF of it is saved as
    phone.set_viewport_size({"width": round(7.3 * INCH), "height": round(9.8 * INCH)})
    phone.emulate_media(media="print")


def test_the_roster_prints_who_came_their_time_and_waiver_and_the_total_and_nothing_else(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    june, _j, _ = register("june", display_name="June Whitaker")
    ken, _k, _ = register("ken", display_name="Ken Okafor")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    out = _checked_in(june, ev, 115)
    assert june.post(f"/api/participations/{out}/checkout").status_code == 200
    _checked_in(ken, ev, 30)

    # Beside Print sign.
    phone.goto(f"/#/events/{ev['id']}/lead")
    expect(phone.locator("#view .card .row", has=phone.get_by_role("button", name="🖨 Print sign"))
           .get_by_role("button", name="🖨 Print roster")).to_be_visible()
    expect(phone.locator("#view")).to_contain_text("Ken Okafor")
    _print_roster(phone)
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    assert lines[:2] == [CLEANUP, f"📍 {PAVILION}"], lines
    assert re.fullmatch(rf"🗓 .+ {TIME}", lines[2]), lines
    assert lines[3].split("\t") == ["Name", "Checked in", "Checked out", "Time", "Waiver agreed"], lines
    # In the order they came: June, then Ken still here.
    j_name, j_in, j_out, j_time, j_waiver = lines[4].split("\t")
    assert (j_name, j_time, j_waiver) == ("June Whitaker", "1h 55m", f"v1 at {j_in}"), lines
    # A time, dated when on another day than the event's (her check-in 1h 55m back crosses
    # midnight when the suite runs just after it: the full run at 01:04 UTC, 12-20).
    dated = rf"(?:\w{{3}}, \w{{3}} \d{{1,2}}, \d{{4}}, )?{TIME}"
    assert re.fullmatch(dated, j_in) and re.fullmatch(dated, j_out), lines
    k_name, k_in, k_out, k_time, k_waiver = lines[5].split("\t")
    assert (k_name, k_out, k_time, k_waiver) == ("Ken Okafor", "still here", "", f"v1 at {k_in}"), lines
    assert lines[6] == "Total: 2 came · 1h 55m so far · 1 still here, not counted yet", lines
    assert lines[7] == "Walk-ins", lines
    assert FROM.fullmatch(lines[8]), lines
    assert len(lines) == 9, lines
    assert _pages(phone.pdf(format="Letter")) == 1

    # Printed after, by the browser's own Print: the sign, as before.
    phone.evaluate("window.dispatchEvent(new Event('afterprint'))")
    assert phone.title().startswith("Active Impact: ")  # the site's own again
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    assert WORDS[0] in lines and not any("Checked in" in ln for ln in lines), lines

    # Over, with no one left: no sign, the roster still prints, in all.
    db.query("UPDATE participations SET checked_out_at = now(), minutes = 30, tokens_awarded = 1 "
             "WHERE checked_out_at IS NULL")
    db.query("UPDATE events SET status = 'completed' WHERE id = %s", (ev["id"],))
    phone.set_viewport_size({"width": 390, "height": 844})
    phone.emulate_media(media="screen")
    phone.reload()
    expect(phone.get_by_role("button", name="🖨 Print sign")).to_have_count(0)
    _print_roster(phone)
    assert "Total: 2 came · 2h 25m in all" in phone.locator("body").inner_text()


def _forty(event_id, project_id, n=40):
    """Forty people (or ``n``) checked in at the event and out, an hour and a half each,
    Volunteer 1 first."""
    db.query(
        "WITH u AS (INSERT INTO users(display_name, qr_token) "
        "  SELECT 'Volunteer ' || g, 'qr-forty-' || g FROM generate_series(1, %(n)s) g RETURNING id) "
        "INSERT INTO participations(event_id, user_id, waiver_id, checked_in_at, checked_out_at, minutes, tokens_awarded) "
        "SELECT %(e)s, u.id, (SELECT id FROM waivers WHERE project_id = %(p)s), "
        "  now() - interval '3 hours' + make_interval(secs => u.id), now(), 90, 2 FROM u",
        {"e": event_id, "p": project_id, "n": n},
    )


def test_forty_people_all_print_black_on_white_in_dark_mode(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(creek)
    _forty(ev["id"], creek["id"])
    phone.evaluate("() => localStorage.setItem('ai_theme', 'dark')")
    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.reload()
    expect(phone.locator("#view")).to_contain_text("Volunteer 40")
    _print_roster(phone)
    text = phone.locator("body").inner_text()
    assert all(f"Volunteer {n}\t" in text for n in range(1, 41)), text
    assert "Total: 40 came · 60h in all" in text, text
    for backgrounds in (False, True):
        pdf = phone.pdf(format="Letter", print_background=backgrounds)
        assert _fills(pdf) <= {(0.0, 0.0, 0.0), (1.0, 1.0, 1.0)}, (backgrounds, _fills(pdf))


def test_a_hundred_and_twenty_people_are_all_on_the_screen_and_the_paper_whose_total_is_the_label(register, phone):
    """Past the fifty a list page holds: everyone who checked in is on the lead screen and on the
    printed roster, and the paper's Total is the label's turnout, the event's own counts."""
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text=PAVILION)
    ev = first_event(creek)
    _forty(ev["id"], creek["id"], 120)
    db.query("UPDATE events SET status = 'completed' WHERE id = %s", (ev["id"],))
    names = [f"Volunteer {n}" for n in range(1, 121)]

    phone.goto(f"/#/events/{ev['id']}/lead")
    label = phone.locator("#view .section-label", has_text="Roster")
    expect(label).to_have_text("Roster · 120 came · 180h in all")
    rows = phone.locator("#view .card.row", has=phone.locator("a[href^='#/u/']"))
    expect(rows).to_have_count(120)
    on_screen = rows.locator("a[href^='#/u/']").all_inner_texts()
    assert sorted(on_screen) == sorted(names), on_screen

    _print_roster(phone)
    cells = phone.locator(".roster-sheet tbody tr td:first-child").all_inner_texts()
    assert cells == names, cells   # in the order they came
    total = phone.locator(".roster-total").inner_text()
    assert total.removeprefix("Total: ") == label.inner_text().removeprefix("Roster · "), (total, label.inner_text())


def test_the_lead_screens_lists_ask_the_database_as_often_for_a_hundred_and_twenty_as_for_one(register, monkeypatch):
    """The roster and Who's coming, which the lead screen asks for again at each check-in: their
    queries do not grow with the people (a check-in makes an RSVP too)."""
    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    sizes = {}
    for n in (1, 120):
        creek = make_project(rosa, title=f"{CLEANUP} {n}", location_text=PAVILION)
        ev = first_event(creek)
        db.query("UPDATE users SET qr_token = qr_token || '-was' WHERE qr_token LIKE 'qr-forty-%%'")
        _forty(ev["id"], creek["id"], n)
        db.query("INSERT INTO rsvps(event_id, user_id) SELECT event_id, user_id FROM participations "
                 "WHERE event_id = %s", (ev["id"],))
        sizes[n] = ev["id"]

    calls = []
    for f in ("query", "query_one"):
        real = getattr(db, f)
        monkeypatch.setattr(db, f, lambda *a, _real=real, **k: calls.append(a[0]) or _real(*a, **k))

    def count(path):
        calls.clear()
        r = rosa.get(path)
        assert r.status_code == 200, r.text
        body = r.json()
        return len(body["participations"] if "participations" in body else body), len(calls)

    for what in ("roster", "rsvps"):
        (one, one_calls), (many, many_calls) = (count(f"/api/events/{sizes[n]}/{what}") for n in (1, 120))
        assert (one, many) == (1, 120), (what, one, many)
        assert many_calls == one_calls, (what, one_calls, many_calls)


# ---- 8. Show my code says what it is for -----------------------------------------------

def test_show_my_code_says_what_it_is_for_before_it_is_opened(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    _phone_guest(phone)
    choose_name(phone, "June Whitaker")
    phone.goto(f"/#/events/{ev['id']}")
    phone.get_by_role("button", name="RSVP", exact=True).click()
    code = phone.locator("#view details", has_text="Show my code")
    expect(code).not_to_have_attribute("open", "")
    expect(code.get_by_text("Not needed to check in yourself. At the event, someone arriving can "
                            "scan it to check in with you.")).to_be_visible()
