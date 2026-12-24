"""A project or an offer can be reported (a public board anyone posts to): a mail to hello@, which
the daily check reads, its subject naming what it is and its body the page's address. Nobody is
offered to report their own."""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from tests.test_plain_words import _phone_guest
from tests.test_rsvp import make_project


def _mail(phone, name):
    """The mail a report link writes: (to, subject, body)."""
    u = urlsplit(phone.get_by_role("link", name=name).get_attribute("href"))
    q = parse_qs(u.query)
    assert u.scheme == "mailto"
    return u.path, q["subject"][0], q["body"][0]


def test_a_project_and_an_offer_or_need_can_be_reported_by_anyone_but_their_own(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa_report")
    pid = make_project(rosa, title="Cleanup & lunch? 100%")["id"]
    offer = rosa.post("/api/catalog", json={"kind": "offer", "title": "Rake #2", "price_tokens": 1}).json()
    need = rosa.post("/api/catalog", json={"kind": "need", "title": "A ride"}).json()
    mine, _me = _phone_guest(phone)
    own_pid = make_project(mine, title="My own")["id"]
    own_offer = mine.post("/api/catalog", json={"kind": "need", "title": "My need"}).json()
    at = phone.evaluate("location.origin")

    for route, link, subject, address in [
        (f"projects/{pid}", "Report this project", "Reported project: Cleanup & lunch? 100%", f"/projects/{pid}"),
        (f"catalog/{offer['id']}", "Report this offer", "Reported offer: Rake #2", f"/#/catalog/{offer['id']}"),
        (f"catalog/{need['id']}", "Report this need", "Reported need: A ride", f"/#/catalog/{need['id']}"),
    ]:
        phone.goto(f"/#/{route}")
        expect(phone.get_by_role("link", name=link)).to_be_visible()
        to, said, body = _mail(phone, link)
        assert (to, said) == ("hello@sidekick.center", subject)
        assert body.startswith(f"{at}{address}\n"), body

    for route, title in [(f"projects/{own_pid}", "My own"), (f"catalog/{own_offer['id']}", "My need")]:
        phone.goto(f"/#/{route}")
        expect(phone.get_by_role("heading", name=title)).to_be_visible()
        expect(phone.get_by_role("link", name="Report this")).to_have_count(0)
