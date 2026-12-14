"""The words on the screen say what happened, plainly (F9).

A check-in is one of two kinds (CHECKIN_PROOF.md §7.3), each named by what
happened, so neither reads as doubt: a self check-in (the person's own phone, the
button or the event's code) and a peer check-in (a person's code was scanned),
the names his code and API.md already give them. A wallet row says where its tokens came from or went, a token is said
once to be a token of appreciation and not money, and where hours and tokens
show side by side the screen says how one becomes the other (app/tokens.py).

No long dash reaches a screen: no string in public/, nor any in app/ (an error's
words, a push body), nor the demo data, carries one. Comments and docs may.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app import db, tokens
from app.main import app
from tests.conftest import check_in, leader_saw
from tests.test_rsvp import first_event, make_project

ROOT = Path(__file__).resolve().parent.parent
DASH = chr(0x2014)
CLEANUP = "Govalle Park creek cleanup"


def _bearer_client(token):
    c = TestClient(app)
    c.headers.update({"Authorization": "Bearer " + token})
    return c


def _phone_guest(phone):
    """Open the app on the phone; returns (its API client, its /me)."""
    phone.goto("/#/")
    phone.wait_for_function("localStorage.getItem('ai_token')")
    token = phone.evaluate("localStorage.getItem('ai_token')")
    return _bearer_client(token), phone.evaluate("JSON.parse(localStorage.getItem('ai_user'))")


def _event_code_check_in(client, ev):
    r = check_in(client, f"/api/checkin/{ev['checkin_code']}/agree")
    assert r.status_code in (200, 201), r.text


def _row_lines(phone, name):
    """How many lines the roster row's name and its pill each take on this screen.

    Found and measured in one task in the page: the lead screen redraws its roster
    once just after it opens (the stream's catch-up, app/live.py changes()), and a
    node found in one call and measured in the next may be the one it replaced."""
    return phone.evaluate(
        """(name) => {
          const lines = (n) => {
            const r = document.createRange(); r.selectNodeContents(n);
            const half = parseFloat(getComputedStyle(n).fontSize) / 2;
            const tops = [];
            for (const b of r.getClientRects()) if (!tops.some((t) => Math.abs(t - b.top) < half)) tops.push(b.top);
            return tops.length;
          };
          const link = [...document.querySelectorAll('.card.row a')].find((a) => a.textContent === name);
          return { name: lines(link), pill: lines(link.closest('.card.row').querySelector('.pill')) };
        }""",
        name,
    )


def _worked(client, ev, minutes, leader):
    """The client, checked in at ``ev`` by its code ``minutes`` ago, checks out. ``leader``, a
    leader of the event (a user), has scanned them there, so the hours earn tokens."""
    _event_code_check_in(client, ev)
    leader_saw(ev["id"], leader, client.get("/api/me").json())
    p = db.query_one("SELECT id FROM participations WHERE event_id=%s ORDER BY id DESC LIMIT 1", (ev["id"],))
    db.query("UPDATE participations SET checked_in_at = now() - make_interval(mins => %s) WHERE id=%s",
             (minutes, p["id"]))
    r = client.post(f"/api/participations/{p['id']}/checkout")
    assert r.status_code == 200, r.text
    return r.json()


# ---- a check-in names what happened ---------------------------------------------

def test_rosas_roster_after_an_event_code_check_in_reads_in_one_pass(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    ev = rosa.get(f"/api/events/{ev['id']}").json()
    june, ju, _ = register("june", display_name="June Whitaker")
    _event_code_check_in(june, ev)

    phone.goto(f"/#/events/{ev['id']}/lead")
    row = phone.locator(".card.row", has=phone.get_by_role("link", name="June Whitaker"))
    expect(row).to_contain_text("Self check-in")
    text = row.inner_text()
    assert not re.search(r"self-reported|verified", text, re.I), text
    assert _row_lines(phone, "June Whitaker") == {"name": 1, "pill": 1}


def test_a_peer_check_in_is_named_for_that(register, phone):
    from playwright.sync_api import expect

    rosa, _me = _phone_guest(phone)
    ev = first_event(make_project(rosa, title=CLEANUP))
    june, ju, _ = register("june", display_name="June Whitaker")
    _event_code_check_in(june, ev)
    ken, _k, _ = register("ken", display_name="Ken Okafor")
    qr = june.get("/api/me").json()["qr_token"]
    r = check_in(ken, f"/api/scan/{qr}/{ev['id']}/confirm")
    assert r.status_code == 201, r.text

    phone.goto(f"/#/events/{ev['id']}/lead")
    for name in ("June Whitaker", "Ken Okafor"):
        row = phone.locator(".card.row", has=phone.get_by_role("link", name=name))
        expect(row).to_contain_text("Peer check-in")
        assert not re.search(r"self|verified", row.inner_text(), re.I)


# ---- the event page's photo button ----------------------------------------------

def test_the_event_page_says_it_posts_a_photo(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    ev = first_event(make_project(rosa, title=CLEANUP))
    phone.goto(f"/#/events/{ev['id']}")
    expect(phone.get_by_role("link", name="Post a photo here")).to_be_visible()
    assert not re.search(r"log to this event", phone.locator("main").inner_text(), re.I)


# ---- the wallet says where tokens came from, and what one is -------------------

def test_a_ledger_row_earned_at_an_event_names_it_and_the_time(register):
    rosa, _r, _ = register("rosa")
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    ev = rosa.get(f"/api/events/{ev['id']}").json()
    ken, _k, _ = register("ken")
    assert _worked(ken, ev, 162, _r)["tokens_awarded"] == 3

    row = ken.get("/api/tokens/ledger").json()[0]
    assert row["kind"] == "earn" and row["amount"] == 3
    assert row["event"] == {"id": ev["id"], "project_title": CLEANUP}
    assert row["minutes"] == 162 and row["item"] is None


def test_a_ledger_row_spent_or_tipped_on_an_item_names_it(register):
    hector, _h, _ = register("hector")
    denise, du, _ = register("denise")
    with db.tx() as c:
        tokens.mint(c, du["id"], 5)
    offer = hector.post("/api/catalog", json={"kind": "offer", "title": "Bike tune", "price_tokens": 2}).json()
    need = hector.post("/api/catalog", json={"kind": "need", "title": "Lunches"}).json()
    assert denise.post(f"/api/catalog/{offer['id']}/claim").status_code == 201
    tip = denise.post("/api/tokens/tip", json={"to_user_id": hector.get("/api/me").json()["id"],
                                               "amount": 1, "catalog_item_id": need["id"]})
    assert tip.status_code == 201 and tip.json()["item"] == {"id": need["id"], "title": "Lunches"}

    rows = {r["kind"]: r for r in denise.get("/api/tokens/ledger").json()}
    assert rows["burn"]["item"] == {"id": offer["id"], "title": "Bike tune"}
    assert rows["tip"]["item"] == {"id": need["id"], "title": "Lunches"}
    assert rows["earn"]["item"] is None and rows["earn"]["event"] is None


def test_the_wallet_after_an_event_says_where_and_what_a_token_is(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    ev = rosa.get(f"/api/events/{ev['id']}").json()
    ken, me = _phone_guest(phone)
    _worked(ken, ev, 162, _r)

    phone.goto("/#/wallet")
    row = phone.locator(".card.row", has_text=CLEANUP)
    expect(row).to_be_visible()
    text = row.inner_text()
    assert row.locator(".pill").inner_text() == "Earned" and "2h 42m" in text, text
    page = phone.locator("main").inner_text()
    assert page.count("nearest hour") == 1, page
    assert not re.search(r"\bsystem\b|retired", page), page
    assert "token of appreciation" in page and "not money" in page, page


def test_hours_beside_tokens_say_how_one_becomes_the_other(register, phone):
    from playwright.sync_api import expect

    rosa, _r, _ = register("rosa")
    ev = first_event(make_project(rosa, title=CLEANUP, expected_minutes=180))
    ev = rosa.get(f"/api/events/{ev['id']}").json()
    ken, me = _phone_guest(phone)
    _worked(ken, ev, 162, _r)

    phone.goto(f"/#/u/{me['id']}")
    expect(phone.get_by_text("⏱ 2h 42m served")).to_be_visible()
    stats = phone.locator(".card", has_text="2h 42m served").inner_text()
    assert "3 earned" in stats and "nearest hour" in stats, stats

    # Rosa's roster, on the same phone: each row's time and tokens, and the rule once.
    phone.evaluate("t => { localStorage.setItem('ai_token', t); localStorage.removeItem('ai_user'); }",
                   rosa.headers["Authorization"][len("Bearer "):])
    phone.goto(f"/#/events/{ev['id']}/lead")
    expect(phone.locator(".card.row", has_text="2h 42m")).to_contain_text("＋3 🪙")
    assert phone.locator("main").inner_text().count("nearest hour") == 1


# ---- no long dash reaches a screen ------------------------------------------------

def _js_without_comments(src: str) -> str:
    """JavaScript with its comments taken out; strings, templates and code kept."""
    out, i, n, stack = [], 0, len(src), []      # stack: 'tpl', or a ${ } brace depth
    while i < n:
        ch = src[i]
        top = stack[-1] if stack else None
        if top == "tpl":
            if ch == "\\":
                out.append(src[i:i + 2]); i += 2; continue
            if ch == "`":
                stack.pop()
            elif src.startswith("${", i):
                stack.append(0); out.append("${"); i += 2; continue
            out.append(ch); i += 1; continue
        if src.startswith("//", i):
            j = src.find("\n", i); i = n if j < 0 else j; continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2); out.append("\n" * src.count("\n", i, n if j < 0 else j))
            i = n if j < 0 else j + 2; continue
        if ch in "'\"":
            j = i + 1
            while j < n and src[j] not in (ch, "\n"):
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1]); i = j + 1; continue
        if ch == "`":
            stack.append("tpl")
        elif isinstance(top, int) and ch == "{":
            stack[-1] += 1
        elif isinstance(top, int) and ch == "}":
            if top == 0:
                stack.pop()
            else:
                stack[-1] -= 1
        out.append(ch); i += 1
    return "".join(out)


def _keep_lines(pattern, src):
    """``src`` with each match of ``pattern`` blanked, its line breaks kept."""
    return re.sub(pattern, lambda m: "\n" * m.group(0).count("\n"), src, flags=re.S)


def _screen_text(path: Path) -> str:
    src = path.read_text(encoding="utf-8")
    if path.suffix == ".js":
        return _js_without_comments(src)
    if path.suffix == ".css":
        return _keep_lines(r"/\*.*?\*/", src)
    if path.suffix == ".html":
        src = _keep_lines(r"<!--.*?-->", src)
        return re.sub(r"(<script[^>]*>)(.*?)(</script>)",
                      lambda m: m.group(1) + _js_without_comments(m.group(2)) + m.group(3), src, flags=re.S)
    return src


def _python_strings(path: Path):
    """(line, text) of each string in a Python file but its docstrings."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and body:
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def test_no_long_dash_reaches_a_screen():
    found = []
    for path in sorted((ROOT / "public").rglob("*")):
        if path.suffix in (".js", ".css", ".html", ".webmanifest", ".json"):
            for no, line in enumerate(_screen_text(path).splitlines(), 1):
                if DASH in line:
                    found.append(f"{path.relative_to(ROOT)}:{no}: {line.strip()}")
    for path in sorted((ROOT / "app").rglob("*.py")) + [ROOT / "scripts" / "seed.py"]:
        for no, text in _python_strings(path):
            if DASH in text:
                found.append(f"{path.relative_to(ROOT)}:{no}: {text.strip()}")
    assert not found, "a long dash on screen:\n" + "\n".join(found)


def test_the_dash_check_sees_strings_and_skips_comments():
    src = "// a " + DASH + " b\nconst s = 'x " + DASH + " y'; /* c " + DASH + " */ const u = 'https://e';\n" \
          "const t = `${a ? `in " + DASH + "` : ''} after`; // z " + DASH + "\n"
    kept = _js_without_comments(src)
    assert kept.count(DASH) == 2 and "https://e" in kept and "after" in kept
