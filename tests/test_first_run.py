"""Opening the app lands on Home (F6).

A first visit to the bare address opens Home, the one feed (FEED.md), and Home asks for nobody's location as it opens: only something the
person does that needs it asks (logging a service, pinning an event). A link to
a project, an event or a check-in still opens what it names. Before any project is
posted, Home says what the app does, for an organizer and for a volunteer: a note
or a post sends a visitor there first. A volunteer is pointed to what she can do that day,
log hours served elsewhere.

Most first visits start before the app opens: a search's line, or the card a shared link
shows in a text. The home's head says what the app is in a
volunteer's words, with a picture, and a project's shared link carries its own name and place.
"""
from __future__ import annotations

import re
import struct
from html.parser import HTMLParser

from tests.conftest import choose_name
from tests.test_rsvp import first_event, make_project


def test_a_first_visit_opens_home_without_asking_where_you_are(register, phone):
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_home")
    title = make_project(owner)["title"]

    phone.goto("/")
    expect(phone).to_have_url(re.compile(r"/#/$"))
    expect(phone.get_by_text(title).first).to_be_visible()
    phone.wait_for_timeout(1000)   # anything Home would ask, it has asked by now
    assert phone.evaluate("window.__located") == 0


def test_a_first_visit_to_a_link_opens_what_it_names(register, phone):
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_links")
    detail = make_project(owner, waiver_text="Wear gloves at the creek.")
    pid, ev = detail["id"], first_event(detail)
    code = owner.get(f"/api/events/{ev['id']}").json()["checkin_code"]

    for link, shows in [
        (f"/#/projects/{pid}", "Open event"),
        (f"/#/events/{ev['id']}", "Post a photo here"),
        (f"/#/c/{code}", "Wear gloves at the creek."),
    ]:
        phone.goto("/#/")
        phone.context.clear_cookies()             # a newcomer again, on a fresh load
        phone.evaluate("localStorage.clear()")
        phone.goto("about:blank")
        phone.goto(link)
        expect(phone.get_by_text(shows).first).to_be_visible()
        assert phone.evaluate("location.hash") == link[1:]


def test_the_home_says_what_the_app_is_to_a_reader_that_runs_no_script(api):
    """An assistant's fetch or a crawler reads the served page, not the app drawn over it."""
    main = api.get("/").text.split('<main id="view">')[1].split("</main>")[0]
    words = " ".join(re.sub(r"<[^>]+>", " ", re.sub(r"<!--.*?-->|</?(?:a|strong)\b[^>]*>", "", main, flags=re.S)).split())
    assert words.startswith("A free app for service projects. Running a service day? Post it: volunteers "
                            "sign up from your link, agree to your waiver and check in by QR code. No account or "
                            "app, for you or them. Need hours counted?")
    assert 'href="/community-service-hours/"' in main and 'href="/volunteer-sign-in-sheet/"' in main
    assert 'href="/signupgenius-alternative/"' in main


SITE_PAGE = re.compile(r"/community-service-hours/$")


def test_a_first_visit_before_any_project_says_what_the_app_does(phone):
    """With nothing posted at all, Home is a line each for the three who come, and no search
    box, tabs or "nothing yet" over nothing, and no count of tokens she has never had."""
    from playwright.sync_api import expect

    phone.goto("/")
    empty = phone.locator(".empty")
    for says in ["A free app for service projects.",
                 "Running a service day? Post it: volunteers sign up from your link, agree to your "
                 "waiver and check in by QR code. No account or app, for you or them.",
                 "Need hours counted? Log those hours for your supervisor to confirm with a tap, "
                 "and print your record. See a sample record",
                 "Need people to come and help you (snow, a move)? Post a service project."]:
        expect(empty).to_contain_text(says)
    expect(phone.locator("#view")).not_to_contain_text("No upcoming projects")
    expect(phone.get_by_placeholder("Search projects")).to_be_hidden()
    expect(phone.get_by_role("button", name="Upcoming", exact=True)).to_be_hidden()
    expect(phone.locator("#balance")).to_be_hidden()
    # No camera button for somebody who has done nothing yet: it asked "why my camera?" of a
    # parent. Me offers the same, in words, and once a name is theirs the button is there.
    expect(phone.locator("#fab-log")).to_be_hidden()
    phone.goto("/#/me")
    expect(phone.get_by_role("link", name="＋ Log a service")).to_be_visible()
    choose_name(phone, "Ken Okafor")
    phone.goto("/#/")
    expect(phone.locator("#fab-log")).to_be_visible()
    # A line each, read from the left, as a list of who it is for.
    assert empty.locator("p").first.evaluate("(p) => getComputedStyle(p).textAlign") in ("left", "start")
    # On a short phone's first screen the camera button is not on the foot's last link.
    phone.set_viewport_size({"width": 390, "height": 664})
    assert phone.get_by_role("link", name="For parents").evaluate("""(a) => { const r = a.getClientRects()[0];
        return document.elementFromPoint(r.right - 2, r.top + r.height / 2) === a; }""")
    phone.set_viewport_size({"width": 390, "height": 844})

    for name, address in [("Post it", r"#/projects/new$"), ("Post a service project", r"#/projects/new$"),
                          ("Log those hours", r"#/hours/new$"), ("See a sample record", r"#/me/sample$")]:
        empty.get_by_role("link", name=name).click()
        expect(phone).to_have_url(re.compile(address))
        phone.go_back()

    # A search engine renders this block: its one link to the page written for a search's visitor.
    empty.get_by_role("link", name="Community service hours log").click()
    expect(phone).to_have_url(SITE_PAGE)
    expect(phone.get_by_role("heading", level=1)).to_have_text(
        "Community service hours log, confirmed by your supervisor")
    phone.go_back()
    empty.get_by_role("link", name="Volunteer sign-in sheet").click()
    expect(phone).to_have_url(re.compile(r"/volunteer-sign-in-sheet/$"))
    expect(phone.get_by_role("heading", level=1)).to_have_text("Volunteer sign-in sheet, free to print")


def test_a_search_says_its_words_missed_only_where_there_is_something_to_miss(register, phone):
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_search")
    make_project(owner, title="Creek cleanup")

    phone.goto("/")
    box, empty = phone.get_by_placeholder("Search projects"), phone.locator("#view .empty")
    box.fill("zzz")
    expect(empty).to_have_text('No upcoming projects match "zzz".')
    # A tab with nothing in it says so, whatever the box holds.
    phone.get_by_role("button", name="Past", exact=True).click()
    expect(empty).to_have_text("No past projects yet.")
    phone.get_by_role("button", name="Mine", exact=True).click()
    expect(empty).to_have_text("You haven't joined or led any projects yet.")
    phone.get_by_role("button", name="Following", exact=True).click()
    expect(empty).to_contain_text("Nothing yet. Open somebody's profile and follow them")

    # The catalog's search, the same: nothing posted is not a miss.
    owner.post("/api/catalog", json={"kind": "need", "title": "Rake leaves"}).raise_for_status()
    phone.goto("/#/catalog")
    with phone.expect_response(re.compile(r"/api/catalog\?kind=offer&q=")):
        phone.get_by_label("Search catalog").fill("zzz")
    expect(empty).to_have_text("No offers yet. Post the first one.")
    phone.get_by_role("button", name="Needs", exact=True).click()
    expect(empty).to_have_text("Nothing matches your search.")


def test_home_says_only_that_nothing_is_upcoming_once_every_event_is_over_or_called_off(register, phone):
    from playwright.sync_api import expect

    marcus, _m, _ = register("marcus_home")
    detail = make_project(marcus, title="MLK kit packing")
    assert marcus.post(f"/api/events/{first_event(detail)['id']}/close").status_code == 200

    phone.goto("/")
    expect(phone.locator(".empty")).to_contain_text("No upcoming projects yet. Post one.")
    expect(phone.locator(".empty")).to_contain_text("Need hours counted?")
    expect(phone.locator("#view")).not_to_contain_text("No projects yet")
    phone.get_by_role("button", name="Past", exact=True).click()
    expect(phone.locator("#view")).to_contain_text("MLK kit packing")
    expect(phone.locator("#view")).to_contain_text("Called off")
    # A search misses whatever is typed where nothing is upcoming: still nothing upcoming, the ways on kept.
    phone.get_by_role("button", name="Upcoming", exact=True).click()
    with phone.expect_response(re.compile(r"/api/projects\?scope=upcoming&q=")):
        phone.get_by_placeholder("Search projects").fill("Fod bank near me")
    expect(phone.locator(".empty")).to_contain_text("No upcoming projects yet. Post one.")
    expect(phone.get_by_role("link", name="Log those hours")).to_be_visible()


# ---- found: a search's line, a shared link's card ------------------------------------------

SITE = "https://sidekick.center/"
TITLE = "Active Impact: free volunteer sign-up, QR check-in, waivers and hours"
LINE = ("A free app for service projects. Volunteers sign up, check in by QR code, agree to your "
        "waiver, and their hours go on a record they can print.")


class _Head(HTMLParser):
    """The head's title and its meta tags, by name or property, and its links, by rel."""

    def __init__(self, html):
        super().__init__()
        self.meta, self.link, self.title, self._in_title = {}, {}, "", False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and ("name" in a or "property" in a):
            self.meta[a.get("property") or a["name"]] = a.get("content")
        elif tag == "link":
            self.link[a.get("rel")] = a.get("href")
        self._in_title = tag == "title"

    def handle_endtag(self, tag):
        self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def test_a_search_and_a_shared_link_say_what_the_app_is_in_a_volunteers_words(api):
    head = _Head(api.get("/").text)
    assert head.title == TITLE
    assert head.meta["description"] == LINE
    assert head.link["canonical"] == SITE
    assert (head.meta["og:title"], head.meta["og:description"], head.meta["og:url"]) == (
        head.title, LINE, SITE)
    assert head.meta["og:type"] == "website" and head.meta["og:site_name"] == "Active Impact"
    assert head.meta["og:image"] == SITE + "og.png"
    assert head.meta["twitter:card"] == "summary_large_image"

    png = api.get("/og.png")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert struct.unpack(">II", png.content[16:24]) == (1200, 630)   # the size cards show whole
    assert (head.meta["og:image:width"], head.meta["og:image:height"]) == ("1200", "630")

    robots = api.get("/robots.txt").text
    assert "Sitemap: https://sidekick.center/sitemap.xml" in robots
    assert "Disallow: /\n" not in robots + "\n"
    assert "<loc>https://sidekick.center/</loc>" in api.get("/sitemap.xml").text


def test_a_projects_shared_link_carries_its_name_and_place_and_opens_it(register, api, phone):
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_card")
    pid = make_project(owner, title="River trail <cleanup>", location_text="Jordan River Parkway & 1700 S",
                       description="Bring gloves.\nWe meet at the north lot.")["id"]

    r = api.get(f"/projects/{pid}", follow_redirects=False)
    assert r.status_code == 200 and "<cleanup>" not in r.text
    head = _Head(r.text)
    assert head.meta["og:title"] == "River trail <cleanup>"
    assert head.meta["og:description"] == "Jordan River Parkway & 1700 S. Bring gloves. We meet at the north lot."
    assert head.meta["og:url"] == f"{SITE}projects/{pid}"
    assert head.meta["og:image"] == SITE + "og.png"
    assert head.title == TITLE   # the tab's, as everywhere

    # One with no such project is the app's, at that route, as before: it says it is not there.
    gone = api.get("/projects/999999", follow_redirects=False)
    assert gone.status_code in (302, 307) and gone.headers["location"] == "/#/projects/999999"
    assert api.get("/projects/new", follow_redirects=False).headers["location"] == "/#/projects/new"

    # Opened on a phone, the link is the project's page in the app; its Share sends that link, with
    # the next event's day and place said in the sender's own time.
    phone.goto(f"/projects/{pid}")
    expect(phone).to_have_url(re.compile(rf"/#/projects/{pid}$"))
    expect(phone.get_by_role("heading", name="River trail <cleanup>")).to_be_visible()
    phone.evaluate("navigator.share = async (d) => { window.__shared = d; }")
    phone.get_by_role("button", name="Share").click()
    shared = phone.evaluate("window.__shared")
    when = phone.evaluate("""(iso) => new Intl.DateTimeFormat([], { weekday: 'short', year: 'numeric',
        month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(new Date(iso))""",
                          owner.get(f"/api/projects/{pid}").json()["events"][0]["starts_at"])
    assert shared == {"title": "River trail <cleanup>", "url": phone.evaluate("location.origin") + f"/projects/{pid}",
                      "text": f"{when} at Jordan River Parkway & 1700 S"}


def test_a_search_for_proof_of_hours_lands_on_a_page_that_ends_in_log_hours(api, phone):
    """A student types "community service hours log" or "proof of volunteer hours" and meets
    blank school forms: sidekick.center has one page that answers in those words, at its own
    address, read without the app, and ends in Log hours."""
    from playwright.sync_api import expect

    address = SITE + "community-service-hours/"
    r = api.get("/community-service-hours/")
    assert r.status_code == 200
    head = _Head(r.text)
    assert head.title == "Community service hours log, confirmed by your supervisor"
    assert head.meta["description"].startswith("Free proof of your volunteer hours:")
    assert len(head.meta["description"]) <= 160   # what a search shows whole
    assert head.link["canonical"] == address == head.meta["og:url"]
    assert (head.meta["og:title"], head.meta["og:description"]) == (head.title, head.meta["description"])
    assert head.meta["og:image"] == SITE + "og.png"
    assert f"<loc>{address}</loc>" in api.get("/sitemap.xml").text
    # Typed without its last slash, it is the same page.
    bare = api.get("/community-service-hours", follow_redirects=False)
    assert bare.status_code in (301, 307) and bare.headers["location"].endswith("/community-service-hours/")

    phone.goto("/community-service-hours/")
    expect(phone.get_by_role("heading", level=1)).to_have_text(head.title)
    body = phone.locator("body")
    for says in ["Ask first: some schools take only their own form",
                 "They need no account",
                 "Print it, or save it as a PDF",
                 "community involvement hours",
                 "your board's own form",
                 "lines for each supervisor to sign once",
                 "not a drawn signature"]:
        expect(body).to_contain_text(says)
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    expect(phone.get_by_role("link", name="a sample record")).to_have_attribute("href", "/#/me/sample")
    phone.get_by_role("link", name="Log hours").click()
    expect(phone).to_have_url(re.compile(r"/#/hours/new$"))
    expect(phone.get_by_text("Log your service hours").first).to_be_visible()


def test_a_search_for_a_sign_in_sheet_lands_on_one_that_prints_and_can_skip_the_paper(api, phone):
    """An organizer types "volunteer sign in sheet": sidekick.center has the sheet itself, free,
    which prints alone on one page, and under it the way without paper: post the project, which
    needs no account."""
    from playwright.sync_api import expect

    address = SITE + "volunteer-sign-in-sheet/"
    r = api.get("/volunteer-sign-in-sheet/")
    assert r.status_code == 200
    head = _Head(r.text)
    assert head.title == "Volunteer sign-in sheet, free to print"
    assert len(head.meta["description"]) <= 160
    assert head.link["canonical"] == address == head.meta["og:url"]
    assert (head.meta["og:title"], head.meta["og:description"]) == (head.title, head.meta["description"])
    assert head.meta["og:image"] == SITE + "og.png"
    assert f"<loc>{address}</loc>" in api.get("/sitemap.xml").text

    phone.goto("/volunteer-sign-in-sheet/")
    expect(phone.get_by_role("heading", level=1)).to_have_text(head.title)
    expect(phone.locator("main")).to_contain_text("Anyone without a phone signs the sheet.")
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    sheet = phone.locator(".blank-sheet")
    columns = ["Name", "Phone or email", "In", "Out", "Hours", "Signature"]
    expect(sheet.locator("thead th")).to_have_text(columns)
    expect(sheet.locator("tbody tr")).to_have_count(20)

    phone.evaluate("window.print = () => { window.__printed = 1; }")
    phone.get_by_role("button", name="Print").click()
    assert phone.evaluate("window.__printed") == 1
    # On paper: the sheet alone, on one page, letter or A4, its foot saying where it came from.
    phone.set_viewport_size({"width": round(7.3 * 96), "height": round(9.8 * 96)})
    phone.emulate_media(media="print")
    lines = [ln.strip() for ln in phone.locator("body").inner_text().splitlines() if ln.strip()]
    assert lines[:5] == ["Volunteer sign-in sheet", "Project:", "Date:", "Place:", "Leader:"], lines
    assert lines[5].split("\t") == columns, lines
    assert lines[-1] == "Free from sidekick.center", lines
    for paper in ["Letter", "A4"]:
        assert len(re.findall(rb"/Type\s*/Page\b", phone.pdf(format=paper))) == 1, paper
    phone.emulate_media(media="screen")
    phone.set_viewport_size({"width": 390, "height": 844})

    phone.get_by_role("link", name="Post a service project").click()
    expect(phone).to_have_url(re.compile(r"#/projects/new$"))
    expect(phone.get_by_role("button", name="Create project")).to_be_visible()


def test_a_search_for_a_signupgenius_alternative_lands_on_a_page_that_says_what_it_is_not(api, phone):
    """An organizer of a service day types "signupgenius alternative": sidekick.center has one
    page for it, which says near the top what it does not do, so a potluck's organizer is not led
    in, and ends in posting a project. Home links it."""
    from playwright.sync_api import expect

    address = SITE + "signupgenius-alternative/"
    r = api.get("/signupgenius-alternative/")
    assert r.status_code == 200
    head = _Head(r.text)
    assert head.title == "A free SignUpGenius alternative for a service day"
    assert len(head.meta["description"]) <= 160
    assert head.link["canonical"] == address == head.meta["og:url"]
    assert (head.meta["og:title"], head.meta["og:description"]) == (head.title, head.meta["description"])
    assert head.meta["og:image"] == SITE + "og.png"
    assert f"<loc>{address}</loc>" in api.get("/sitemap.xml").text

    phone.goto("/")
    phone.locator(".empty").get_by_role("link", name="SignUpGenius alternative").click()
    expect(phone).to_have_url(re.compile(r"/signupgenius-alternative/$"))
    expect(phone.get_by_role("heading", level=1)).to_have_text(head.title)
    body = phone.locator("main")
    for says in ["Free, no ads, no account or app for you or them",
                 "no slots that close when full, no list of things to bring, and it sends no reminder emails",
                 "Signing up asks for no phone number or email address",
                 "A project is public",
                 "no parent's signature is collected",
                 "only this phone or browser can run your project"]:
        expect(body).to_contain_text(says)
    # What it is not is on a phone's first screen, before anyone is led in.
    assert phone.get_by_text("no slots that close when full").bounding_box()["y"] < phone.viewport_size["height"]
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    phone.get_by_role("link", name="Post a service project").first.click()
    expect(phone).to_have_url(re.compile(r"#/projects/new$"))
    expect(phone.get_by_role("button", name="Create project")).to_be_visible()


def test_a_parent_finds_who_runs_it_and_what_others_see_of_a_teenager(register, api, phone):
    """A parent gets their child's link and asks "is this real?": the foot of
    Home, of a project and of Me says who runs sidekick.center and how to write, and leads to one
    page saying what others see of a teenager, which a search and Create account lead to too."""
    from playwright.sync_api import expect

    owner, _o, _ = register("rosa_parents")
    pid = make_project(owner)["id"]

    for where in ["/#/", f"/#/projects/{pid}", "/#/me"]:
        phone.goto(where)
        expect(phone.locator("#view")).to_contain_text(
            "Active Impact (sidekick.center) is a non-profit for local service projects. Write to us at")
        expect(phone.get_by_role("link", name="hello@sidekick.center")).to_have_attribute(
            "href", "mailto:hello@sidekick.center")
        expect(phone.get_by_role("link", name="For parents")).to_have_attribute("href", "/for-parents/")

    phone.set_viewport_size({"width": 390, "height": 500})   # a feed longer than the screen
    for where in ["/#/", f"/#/projects/{pid}"]:
        phone.goto(where)
        link = phone.get_by_role("link", name="For parents")
        link.wait_for()
        phone.wait_for_function("!document.querySelector('#view .spinner')")
        phone.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        assert link.evaluate("""(a) => { const r = a.getClientRects()[0];
            return document.elementFromPoint(r.right - 2, r.top + r.height / 2) === a; }"""), where
    phone.set_viewport_size({"width": 390, "height": 844})

    address = SITE + "for-parents/"
    r = api.get("/for-parents/")
    assert r.status_code == 200
    head = _Head(r.text)
    assert head.title == "Active Impact at sidekick.center: for parents"
    assert len(head.meta["description"]) <= 160
    assert head.link["canonical"] == address == head.meta["og:url"]
    assert (head.meta["og:title"], head.meta["og:description"]) == (head.title, head.meta["description"])
    assert head.meta["og:image"] == SITE + "og.png"
    assert f"<loc>{address}</loc>" in api.get("/sitemap.xml").text

    phone.goto("/#/me")   # a teenager about to sign up, their parent beside them
    phone.get_by_role("heading", name="Create an account to save your service").wait_for()
    phone.get_by_role("link", name="What parents should know").click()
    expect(phone).to_have_url(re.compile(r"/for-parents/$"))
    expect(phone.get_by_role("heading", level=1)).to_have_text("For parents")
    body = phone.locator("body")
    for says in ["sidekick.center is Active Impact's site",
                 "anyone can open, signed in or not",
                 "each with its time and place",
                 "Their email address is never shown",
                 "There is no chat or private message",
                 "with a note",
                 "Tokens are not money: nobody can buy them or cash them in",
                 "nobody checks it first",
                 "does not ask anyone's age",
                 "No parent's signature is collected",
                 "no way to sign a child up from yours",
                 "asks nothing of an adult who only comes along",
                 "one who will work too signs up and checks in as themselves",
                 "Without a phone, they sign the organizer's paper sheet or the school's form",
                 "send the organizer the link to confirm it",
                 "from the account's email"]:
        expect(body).to_contain_text(says)
    expect(phone.get_by_role("link", name="log the time")).to_have_attribute("href", "/#/hours/new")
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
