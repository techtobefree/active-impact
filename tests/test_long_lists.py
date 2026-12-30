"""Home's lists past one page: what somebody a year in reaches from the screen."""
from __future__ import annotations

import re

from tests.test_projects import _past, make_project

MANY = 62   # more than two of Home's pages, and more than the API's own page of 50


def test_each_tab_reaches_its_oldest_project_not_only_a_page(register, phone):
    from playwright.sync_api import expect
    from tests.test_plain_words import _phone_guest

    rosa, me, _ = register("rosa_long", display_name="Rosa Delgado")
    for i in range(MANY):   # Clean 00 the newest, Clean 61 the oldest
        make_project(rosa, title=f"Clean {i:02d}", starts_at=_past(days=i + 2))
    ken, _ken = _phone_guest(phone)
    assert ken.post(f"/api/users/{me['id']}/follow").status_code == 200

    phone.goto("/#/")
    view = phone.locator("#view")
    more = view.get_by_role("button", name="Load more")
    # Past runs from the newest event, Following from what was done last: opposite ends first.
    for tab, first, last in (("Past", "Clean 00", "Clean 61"), ("Following", "Clean 61", "Clean 00")):
        phone.get_by_role("button", name=tab, exact=True).click()
        expect(view).to_contain_text(first)
        expect(view).not_to_contain_text(last)
        for _page in range(MANY // 30):
            more.click()
        expect(view).to_contain_text(last)
        expect(more).to_have_count(0)
        # Each once: a page asked from the wrong place repeats or skips.
        titles = view.get_by_text(re.compile(r"^Clean \d\d$")).all_inner_texts()
        assert sorted(titles) == [f"Clean {i:02d}" for i in range(MANY)], (tab, len(titles))

    # A short list has no button.
    phone.get_by_placeholder("Search people and projects").fill("Clean 01")
    expect(view).to_contain_text("Clean 01")
    expect(more).to_have_count(0)
