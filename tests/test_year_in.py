"""What a heaviest user finds a year in: an organizer who has run many events.

1. Print roster before the day lists who said they are coming, a box each to tick at the door,
   then blank ruled rows for walk-ins; once over, the paper holds only who came.
2. "Add event" opens with the last one's place, hours and how many.

And a student with a year on her record:

3. The paper asks each who can sign once, the hours listed over the lines.
4. One school year, July to June, can be shown and printed alone.

And totals and a bell that a year does not bury:

6. An organizer's Me says the people and hours at their events since July, and Following
   the hours beside each name.
7. The bell has one line an event's sign-ups, and counts lines.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from app import db
from tests.conftest import choose_name
from tests.test_event_side import CLEANUP, PAVILION, _checked_in, _print_roster
from tests.test_hours_anywhere import LIBRARY, _logged
from tests.test_my_service import _served, _unverified
from tests.test_plain_words import _phone_guest
from tests.test_rsvp import first_event, make_project


def _paper(phone):
    """The printed page's lines, and the rows of its list of who is still coming."""
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    return lines, phone.locator(".roster-coming tbody tr").all_inner_texts()


def _walk_in_rows(phone):
    """The blank rows a walk-in writes on: each ruled and tall enough for a name."""
    rows = phone.locator(".roster-walk-ins tbody tr")
    for n in range(rows.count()):
        assert rows.nth(n).inner_text().strip() == ""
        assert rows.nth(n).bounding_box()["height"] >= 20
        assert rows.nth(n).locator("td").evaluate("td => getComputedStyle(td).borderBottomStyle") == "solid"
    return rows.count()


def _print_again(phone, ev):
    phone.evaluate("window.dispatchEvent(new Event('afterprint'))")
    phone.set_viewport_size({"width": 390, "height": 844})
    phone.emulate_media(media="screen")
    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.reload()
    phone.locator("#view .section-label", has_text="Who's coming (").wait_for()
    _print_roster(phone)
    return _paper(phone)


def test_the_roster_printed_before_the_day_lists_who_is_coming_a_box_each(register, phone):
    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    ev = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    june, _j, _ = register("june", display_name="June Whitaker")
    ana, _a, _ = register("ana", display_name="ana Ruiz")
    for who in (june, ana):
        assert who.post(f"/api/events/{ev['id']}/rsvp").status_code in (200, 201)

    phone.goto(f"/#/events/{ev['id']}/lead")
    phone.locator("#view .section-label", has_text="Who's coming (2)").wait_for()
    _print_roster(phone)
    lines, rows = _paper(phone)
    assert lines[:2] == [CLEANUP, f"📍 {PAVILION}"], lines
    assert "Said they are coming (2)" in lines, lines
    assert [r.strip() for r in rows] == ["ana Ruiz", "June Whitaker"], rows   # by name, to find one
    assert "No one has checked in." not in lines, lines
    boxes = phone.locator(".roster-coming tbody tr .tick")
    assert boxes.count() == 2
    assert all(boxes.nth(n).bounding_box()["width"] >= 10 for n in range(2))
    # After the names, lines for who did not say.
    assert _walk_in_rows(phone) == 5
    assert lines.index("Walk-ins") > lines.index("June Whitaker"), lines

    # On the day June has checked in: she is on the check-ins, Ana still to tick.
    _checked_in(june, ev, 5)
    lines, rows = _print_again(phone, ev)
    assert [r.strip() for r in rows] == ["ana Ruiz"], rows
    assert "Said they are coming, not checked in (1)" in lines, lines
    assert any(ln.startswith("June Whitaker\t") for ln in lines), lines
    assert _walk_in_rows(phone) == 5

    # Over: only who came.
    db.query("UPDATE participations SET checked_out_at = now(), minutes = 30, tokens_awarded = 1")
    db.query("UPDATE events SET status = 'completed' WHERE id = %s", (ev["id"],))
    lines, rows = _print_again(phone, ev)
    assert rows == [] and not any("ana Ruiz" in ln or "coming" in ln for ln in lines), lines
    assert _walk_in_rows(phone) == 0 and "Walk-ins" not in lines, lines


def test_add_event_opens_with_the_last_ones_place_hours_and_how_many(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    creek = make_project(rosa, title=CLEANUP, location_text="Old Hall", expected_minutes=60)
    later = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    r = rosa.post(f"/api/projects/{creek['id']}/events", json={
        "location_text": PAVILION, "starts_at": later, "expected_minutes": 150, "volunteers_needed": 12})
    assert r.status_code == 201, r.text

    phone.goto(f"/#/projects/{creek['id']}")
    phone.get_by_role("button", name="＋ Add event").click()
    form = phone.locator("form", has=phone.get_by_role("heading", name="Add event"))
    expect(form.get_by_label("Location")).to_have_value(PAVILION)
    expect(form.get_by_label("How long (hours)")).to_have_value("2.5")
    expect(form.get_by_label("How many volunteers do you need?")).to_have_value("12")
    expect(form.get_by_label("Starts at")).to_have_value("")   # the one thing that is new


def _as_printed(phone):
    phone.emulate_media(media="print")
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    phone.emulate_media(media="screen")
    return lines


def _signing(lines):
    """Each set to sign: whom it asks, the hours listed (day aside) and the total."""
    sets = []
    for ln in lines:
        if ln.endswith("to sign:"):
            sets.append([ln])
        elif sets and "\t" in ln:
            sets[-1].append(" ".join(ln.split("\t")[1:]))
        elif sets and ln.startswith("Total:"):
            sets[-1].append(ln)
    return sets


def test_the_paper_asks_each_signer_once_and_prints_one_school_year(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa", display_name="Rosa Delgado")
    june, _j, _ = register("june", display_name="June Whitaker")
    nia, me = _phone_guest(phone)
    choose_name(phone, "Nia Thompson")
    _unverified(rosa, nia, 60, title="Food drive")
    _unverified(rosa, nia, 30, title="Tool library")
    _unverified(june, nia, 45, title="Creek planting")
    _served(rosa, nia, minutes=60, title="Garden day")          # verified: nothing to sign
    _unverified(june, nia, 15, title="Old bake sale", days_ago=400)     # an earlier school year
    assert _logged(nia, served_on=date.today().isoformat(), minutes=120, what="Read aloud").status_code == 201
    assert _logged(nia, served_on=(date.today() - timedelta(days=400)).isoformat(), minutes=90,
                   what="Shelved books", organization=LIBRARY.lower()).status_code == 201

    phone.goto("/#/")
    phone.goto("/#/me")
    expect(phone.locator("#view .service .card")).to_have_count(7)
    lines = _as_printed(phone)
    signing = _signing(lines)
    assert sorted(signing) == [
        ["For Linda Diaz at " + LIBRARY + " to sign:", "Shelved books 1h 30m", "Read aloud 2h", "Total: 3h 30m"],
        ["For a leader (June Whitaker) to sign:", "Old bake sale 15m", "Creek planting 45m", "Total: 1h"],
        ["For a leader (Rosa Delgado) to sign:", *sorted(signing)[2][1:3], "Total: 1h 30m"],
    ], signing
    assert sorted(sorted(signing)[2][1:3]) == ["Food drive 1h", "Tool library 30m"], signing
    assert lines.count("Signature") == 3, lines
    assert not any(ln.startswith("School year") for ln in lines), lines

    # This school year alone: its entries, their totals and what of it there is to sign.
    pick = phone.get_by_label("Show and print")
    now = date.today()
    start = now.year if now.month >= 7 else now.year - 1
    year = f"{start}-{(start + 1) % 100:02d}"
    pick.select_option(year)
    expect(phone.locator("#view .service .card")).to_have_count(5)
    lines = _as_printed(phone)
    assert lines[2] == f"School year {year}, July to June", lines
    assert not any("Old bake sale" in ln or "Shelved books" in ln for ln in lines), lines
    assert any("verified in every year:" in ln for ln in lines), lines
    listed = sorted(row for block in _signing(lines) for row in block[1:])   # a lone hour has no total
    assert listed == ["Creek planting 45m", "Food drive 1h", "Read aloud 2h", "Tool library 30m",
                      "Total: 1h 30m"], listed

    pick.select_option("")
    expect(phone.locator("#view .service .card")).to_have_count(7)


def test_me_says_the_years_people_and_hours_and_following_each_ones(register, phone):
    from playwright.sync_api import expect

    june, _j, _ = register("june", display_name="June Whitaker")
    ana, ana_me, _ = register("ana", display_name="Ana Ruiz")
    old, old_me, _ = register("old", display_name="Olu Adeyemi")
    rosa, rosa_me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    _served(rosa, june, minutes=60, title="Garden day")
    _served(rosa, ana, minutes=90, title="Food drive")
    _served(rosa, ana, minutes=30, title="Creek day")
    ended = _served(rosa, old, minutes=45, title="Old bake sale")     # before this school year
    db.query("UPDATE events SET starts_at = starts_at - interval '400 days' WHERE id = %s", (ended["id"],))
    for who in (june, ana, old):
        assert rosa.post(f"/api/users/{who.get('/api/me').json()['id']}/follow").status_code == 200

    phone.goto("/#/")
    phone.goto("/#/me")
    expect(phone.locator(".organized")).to_have_text("At your events since July: 2 people, 3h served")
    phone.get_by_role("button", name="Following").click()
    panel = phone.locator(".follow-panel")
    expect(panel).to_contain_text("Hours at events since July")
    for name, hours in (("June Whitaker", "1h"), ("Ana Ruiz", "2h"), ("Olu Adeyemi", "0m")):
        expect(panel.locator(".card", has_text=name)).to_contain_text(hours)
    # The whole list's page says them too.
    phone.goto(f"/#/u/{rosa_me['id']}/following")
    expect(phone.locator("#view .card", has_text="Ana Ruiz")).to_contain_text("2h")
    expect(phone.locator("#view")).to_contain_text("Hours at events since July")

    # Someone else's list, and a person who blocked me, give none.
    since = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
    cards = june.get(f"/api/users/{rosa_me['id']}/following", params={"since": since}).json()
    assert cards and not any("minutes_since" in c for c in cards), cards
    assert ana.post(f"/api/users/{rosa_me['id']}/block").status_code == 200
    mine = {c["display_name"]: c.get("minutes_since")
            for c in rosa.get(f"/api/users/{rosa_me['id']}/following", params={"since": since}).json()}
    assert mine == {"June Whitaker": 60, "Ana Ruiz": None, "Olu Adeyemi": 0}, mine


def test_the_bell_has_one_line_an_events_sign_ups_and_counts_lines(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    choose_name(phone, "Rosa Delgado")
    drive = first_event(make_project(rosa, title="Coat drive", location_text=PAVILION))
    creek = first_event(make_project(rosa, title=CLEANUP, location_text=PAVILION))
    for name in ("ana Ruiz", "June Whitaker", "Ken Okafor"):
        who, _u, _ = register(name.split()[0].lower(), display_name=name)
        assert who.post(f"/api/events/{drive['id']}/rsvp").status_code in (200, 201)
    assert who.post(f"/api/events/{creek['id']}/rsvp").status_code in (200, 201)

    got = rosa.get("/api/notifications").json()
    assert got["unread"] == 2, got
    assert [(i["event"]["project_title"], i["actor"]["display_name"], i["others"]) for i in got["items"]] == [
        (CLEANUP, "Ken Okafor", 0), ("Coat drive", "Ken Okafor", 2)], got

    phone.goto("/#/notifications")
    lines = phone.locator("#view .activity")
    expect(lines).to_have_count(2)
    expect(lines.nth(1)).to_contain_text("Ken Okafor and 2 others are going to Coat drive")
    expect(lines.nth(0)).to_contain_text(f"Ken Okafor is going to {CLEANUP}")

    # Seen; one more sign-up makes its event's line new again, still one line.
    expect(phone.locator("#bell")).not_to_have_class(re.compile("has-unread"))
    maya, _u, _ = register("maya", display_name="Maya Chen")
    assert maya.post(f"/api/events/{drive['id']}/rsvp").status_code in (200, 201)
    got = rosa.get("/api/notifications").json()
    assert got["unread"] == 1 and len(got["items"]) == 2, got
    assert (got["items"][0]["actor"]["display_name"], got["items"][0]["others"]) == ("Maya Chen", 3), got
