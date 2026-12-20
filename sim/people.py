"""The people in a world (sim/README.md, "A person"), each with a browser of their own for as long
as the world runs, on the device their card says: an iPhone, an Android phone or a desktop. A person
reads only the page and their texts; what goes wrong underneath goes to the world's side log. Each
browser's clock is the world's (Playwright's clock: the page's Date moves with `advance`, its
timers run in real time). A person is at a place of the world's (sim/places.md), points their
phone's camera at another's screen or an event's sign (scan), picks a photo of the world's
(sim/photos) when the app asks for one, and gets the app's notifications on their phone through the
world's push service (sim/push.py). Their phone's Share opens its share sheet, to text the link to
someone or into a group text they are on, as a scenario names one; Print opens a print sheet, to a
printer or a PDF in the device's files: an event's sign is up only once its leader printed it on
paper. Ported from Lit's sim/people.py, cut to what this app has. Everything here runs on the
world's event loop."""
import asyncio
import base64
import dataclasses
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import FileChooser
from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright

from sim.act import COMMANDS
from sim.push import PushService

PAGE_JS = (Path(__file__).parent / "page.js").read_text()
# An Android phone's BarcodeDetector (Chrome on Linux has none; an iPhone has none either): the
# polyfill and its reader, served by the world (sim/package.json: cd sim && npm install)
MODULES = Path(__file__).parent / "node_modules"
BARCODE_JS = MODULES / "barcode-detector/dist/iife/polyfill.js"
ZXING = MODULES / "zxing-wasm/dist/reader"
LITTLE = {"a", "an", "the", "and", "of", "by", "in", "on", "at", "with", "one", "some", "my",
          "photo", "picture"}  # words that name no one photo
PLACES = Path(__file__).parent / "places.md"
PHOTOS = Path(__file__).parent / "photos"
CHROME = shutil.which("google-chrome")
# 390 wide with touch; 412 wide with touch; 1280 by 720
DEVICES = {"iphone": "iPhone 14", "android": "Pixel 7", "desktop": "Desktop Chrome"}
PHONES = ("iphone", "android")
TIMEZONE = "America/Chicago"  # a card's clock unless it names another
# what can take a person to another page
ACTIONS = ("goto", "click", "type", "press", "back", "scan", "photo", "tap")
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
WEEKDAYS = "mon tue wed thu fri sat sun".split()
# what a date or time picker takes, said as a person would, as look shows what it holds
PICKS = {"datetime-local": 'a date and a time, as "Sat, Dec 12, 2026, 9:00 AM"',
         "date": 'a date, as "Sat, Dec 12, 2026"', "time": 'a time, as "9:00 AM"'}


class ActError(Exception):
    """A command that did nothing, and what the person is told."""


@dataclass(frozen=True)
class Card:
    key: str
    name: str
    email: str | None
    device: str  # iphone, android or desktop
    timezone: str
    about: str  # who they are, for whoever plays them
    knows: tuple = ()  # whom of the cast they have a number for, by key


@dataclass(frozen=True)
class Group:
    """A group text a scenario names (sim/README.md, "Scenarios"): who of the cast is on it, by
    key, and the rest of it outside the cast, in words ("about forty more")."""
    name: str
    members: tuple
    rest: str = ""


def reached(t: dict, key: str) -> bool:
    """Whether a text reached them: sent to them, or into a group text they are on."""
    return t["to"] == key or key in t.get("members", ())


def card(cast: Path, key: str) -> Card:
    """sim/cast/<key>.md: front matter name, email, device (iphone, android or desktop), optional
    timezone and knows (whom of the cast they can text, by key: `knows: june, hector`); then who
    they are."""
    file = cast / f"{key}.md"
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", key) or not file.exists():
        known = ", ".join(sorted(p.stem for p in cast.glob("*.md")))
        raise ActError(f"no card for {key} ({cast}/{key}.md). Known: {known}")
    text = file.read_text()
    head = re.match(r"---\n(.*?)\n---\n?", text, re.S)
    front = dict(re.findall(r"^(\w+):[ \t]*(.*?)[ \t]*$", head[1] if head else "", re.M))
    device = front.get("device", "")
    if device not in DEVICES:
        raise ActError(f"{file}: device is iphone, android or desktop, not {device!r}")
    return Card(key, front.get("name") or key, front.get("email"), device,
                front.get("timezone") or TIMEZONE, text[head.end() if head else 0:].strip(),
                tuple(k for k in re.split(r"[,\s]+", front.get("knows", "")) if k))


def phone_of(c: Card) -> str:
    """Their phone: the card's device, an iPhone for someone whose card is a desktop."""
    return c.device if c.device in PHONES else "iphone"


def places(file: Path = PLACES) -> dict[str, tuple[float, float]]:
    """sim/places.md: each place's name and its position, `- <name>: <lat>, <lon>`."""
    return {m[1]: (float(m[2]), float(m[3])) for m in re.finditer(
        r"^- (.+?): (-?\d+\.\d+), (-?\d+\.\d+)\s*$", file.read_text(), re.M)}


def picked(said: str, kind: str, now: float, tz: str, was: str = "") -> str:
    """What a person's words set a date or time picker to, as the box holds it (2026-12-12T09:00,
    2026-12-12, 09:00): "Saturday, Dec 12 at 9 am", "12/12/2026 9:30 PM", "tomorrow at noon",
    "2026-12-12 09:00". A date with no year is the next one, a weekday alone the next such day;
    a time alone keeps the date already picked (was), a date alone its time."""
    s = re.sub(r"(\d{4}-\d\d-\d\d)t(?=\d)", r"\1 ", f" {said.lower().replace(',', ' ')} ")
    today = datetime.fromtimestamp(now, ZoneInfo(tz)).date()
    day = at = None
    month = r"(" + "|".join(MONTHS) + r")[a-z]*\.?"
    try:
        if m := re.search(r"\b(\d{1,2})(?::(\d\d))?\s*([ap])\.?m\b\.?", s):
            if not 1 <= int(m[1]) <= 12:
                raise ValueError
            at = (int(m[1]) % 12 + (12 if m[3] == "p" else 0), int(m[2] or 0))
        elif m := re.search(r"\b(\d{1,2}):(\d\d)\b", s):
            at = (int(m[1]), int(m[2]))
        elif m := re.search(r"\b(noon|midday|midnight)\b", s):
            at = (0 if m[1] == "midnight" else 12, 0)
        if m:
            s = s[:m.start()] + " " + s[m.end():]
        if at and not (0 <= at[0] <= 23 and 0 <= at[1] <= 59):
            raise ValueError

        def next_one(mo, d):  # the next such date, today or after
            first = date(today.year, mo, d)
            return first if first >= today else date(today.year + 1, mo, d)
        if m := re.search(r"\b(\d{4})-(\d\d)-(\d\d)\b", s):
            day = date(int(m[1]), int(m[2]), int(m[3]))
        elif m := re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2}|\d{4}))?\b", s):
            y = m[3] and int(m[3]) + (2000 if len(m[3]) == 2 else 0)
            day = date(y, int(m[1]), int(m[2])) if y else next_one(int(m[1]), int(m[2]))
        elif (m := re.search(month + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:\s+(\d{4})\b)?", s)) or (
                m := re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + month
                               + r"(?:\s+(\d{4})\b)?", s)):
            mo, d = (m[1], m[2]) if m[1].isalpha() else (m[2], m[1])
            mo = MONTHS.index(mo[:3]) + 1
            day = date(int(m[3]), mo, int(d)) if m[3] else next_one(mo, int(d))
        elif re.search(r"\btoday\b", s):
            day = today
        elif re.search(r"\btomorrow\b", s):
            day = today + timedelta(days=1)
        elif m := re.search(r"\b(" + "|".join(WEEKDAYS) + r")[a-z]*\b", s):
            day = today + timedelta(days=(WEEKDAYS.index(m[1]) - today.weekday()) % 7)
    except ValueError:  # no such day or time (Dec 32, 13 pm)
        day = at = None
    if not (day or at):
        raise ActError(f"nothing set: this picker takes {PICKS[kind]}")
    if m := re.fullmatch(r"(?:(\d{4})-(\d\d)-(\d\d))?T?(?:(\d\d):(\d\d))?", was or ""):
        day = day or (m[1] and date(int(m[1]), int(m[2]), int(m[3])))
        at = at or (m[4] and (int(m[4]), int(m[5])))
    if kind == "time" and at:
        return f"{at[0]:02d}:{at[1]:02d}"
    if kind == "date" and day:
        return day.isoformat()
    if kind == "datetime-local" and day and at:
        return f"{day.isoformat()}T{at[0]:02d}:{at[1]:02d}"
    raise ActError(f"nothing set: this picker takes {PICKS[kind]}")


def photos(dir: Path = PHOTOS) -> list[dict]:
    """sim/photos/index.md: each photo's file and what it shows, `- <file>: <what it shows>`."""
    return [{"file": m[1], "shows": m[2]} for m in re.finditer(
        r"^- (\S+\.jpg): (.+?)\s*$", (dir / "index.md").read_text(), re.M)]


class Prompt:
    """A question the browser puts to the person (may this site know your location, use your
    camera?), held as a pop-up until they answer: Allow is True, Don't Allow False; left unanswered
    (the page reloaded) None, so it asks again next time, as a browser does."""
    type = "permission"

    def __init__(self, message):
        self.message = message
        self.answered = asyncio.get_running_loop().create_future()

    async def accept(self):
        self.answered.done() or self.answered.set_result(True)

    async def dismiss(self):
        self.answered.done() or self.answered.set_result(False)

    async def ignore(self):
        self.answered.done() or self.answered.set_result(None)


class Picker:
    """The photo picker the app opened (a file input): held as a pop-up until a photo is picked
    (photo <words>) or it is closed (Escape)."""
    type = "picker"

    def __init__(self, chooser: FileChooser, set: list[dict]):
        self.chooser, self.set = chooser, set

    async def accept(self):
        raise ActError("pick a photo: photo <what it shows>, or press Escape to close the picker")

    async def dismiss(self):
        pass  # closed with nothing picked: the page is as it was


class ShareSheet:
    """The phone's share sheet the app opened (navigator.share): the title and the link, held as a
    pop-up until they text it to someone or into a group text they are on (text, the link with
    their words), copy it (Enter) or close it (Escape). The app's share is done once it is texted
    or copied, else canceled."""
    type = "share"

    def __init__(self, person, data: dict, groups=()):
        self.person, self.title, self.groups = person, data.get("title") or "", list(groups)
        self.url = data.get("url") or data.get("text") or ""
        self.shared = asyncio.get_running_loop().create_future()

    async def accept(self):  # Copy
        self.person.clipboard = self.url
        self.shared.done() or self.shared.set_result(True)

    async def texted(self):
        self.shared.done() or self.shared.set_result(True)

    async def dismiss(self):
        self.shared.done() or self.shared.set_result(False)


class PrintSheet:
    """The print sheet the app opened (window.print), a phone's or a computer's: the page as it
    will print, held as a pop-up till it is printed on a printer (Enter, or click Print), saved
    as a PDF in the device's files (click Save as PDF) or canceled (Escape). Whether a printer
    is to hand is the player's to know from the card. done(how) does it and says so."""
    type = "print"
    FILES = {"iphone": "Files on this iPhone", "android": "Downloads on this phone",
             "desktop": "Downloads on this computer"}  # where Save as PDF puts it

    def __init__(self, said: str, files: str, done):
        self.said, self.files, self.done = said, files, done

    async def accept(self):  # Print
        return self.done("paper")

    async def save(self):  # Save as PDF
        return self.done("pdf")

    async def dismiss(self):
        pass  # canceled: nothing printed


@dataclass(eq=False)
class Person:
    card: Card
    ctx: object
    page: object = None
    step: int = 0
    next: int = 1  # the next ref's number
    dialog: object = None  # a pop-up showing, till it is answered
    pending: object = None  # the action the pop-up holds
    mark: object = None  # the page before the action being answered (page.js mark())
    inflight: set = field(default_factory=set)
    downloads: list = field(default_factory=list)  # begun since the last action's line
    clipboard: str | None = None
    prints: list = field(default_factory=list)  # pages it printed, being taken for their sheet
    allowed: dict = field(default_factory=dict)  # what this browser was told: location, camera...
    installed: bool = False  # an iPhone's app opened from the Home Screen, not Safari
    push: dict | None = None  # its push subscription: an endpoint of the world's push service
    cdp: object = None  # its DevTools session: how a push reaches its service worker
    workers: dict = field(default_factory=dict)  # its service worker registrations, by id
    stale: bool = False  # time passed since its pages were drawn: they reload as it is picked up
    lock: list = field(default_factory=list)  # its notifications as the phone shows them, newest first
    shown: set = field(default_factory=set)  # each notification it has shown, by its timestamp


class People:
    def __init__(self, base: str, cast: Path, dir: Path, now, db: str | None = None):
        self.base, self.cast, self.dir, self.now, self.db = base, cast, dir, now, db
        self.places, self.where = places(), {}  # the world's places; where each person is
        self.signs = {}  # each event's sign as its leader printed it, by the event's id
        self.groups = {}  # the group texts the scenario names, by name (Group)
        self.pdfs = {}  # by person: how many PDFs they have saved, as their files name them
        self.waiting = {}  # who sits waiting (wait), till the world's time they would
        self.ends = {}  # by person: the world's time their turn goes to at most (a run's)
        self.photo_set = None  # the world's photos, each with its colors (eye, at first need)
        self.eye = None  # the world's own page: reads a code, knows a photo
        self.wait_s = float(os.environ.get("SIM_WAIT_S") or 60)
        self.slow_ms = 2000
        self.load_s = 30  # the longest an action waits for the page it opened to load
        self.all, self.locks, self.texts = {}, {}, []
        self.texts_seen = {}  # by person: how many texts they have seen, kept across a new phone
        self.refused = {}  # by person: (the command line, what on it was refused)
        self.devices, self.parked = {}, {}  # each person's device now; their other's browser
        self.installed = set()  # who has added the app to their iPhone's Home Screen
        self.push = PushService(self.pushed)
        self.pw = self.browser = None

    def log(self, **entry):
        at = datetime.fromtimestamp(self.now(), timezone.utc).isoformat(timespec="seconds")
        with open(self.dir / "log.jsonl", "a") as f:
            f.write(json.dumps({"at": at, **entry}) + "\n")

    async def launch(self):
        """Playwright and Chrome, at their first need."""
        if self.browser is None:
            self.pw = await async_playwright().start()
            self.browser = await self.pw.chromium.launch(executable_path=CHROME, headless=True)

    async def open(self, key: str) -> Person:
        if key in self.all:
            return self.all[key]
        c = card(self.cast, key)
        c = dataclasses.replace(c, device=self.devices.get(key, c.device))
        await self.launch()
        device = {k: v for k, v in self.pw.devices[DEVICES[c.device]].items()
                  if k != "default_browser_type"}
        ctx = await self.browser.new_context(**device, locale="en-US", timezone_id=c.timezone)
        ctx.set_default_timeout(5000)
        await ctx.clock.install(time=self.now())  # the world's time, moved by set_time
        p = Person(c, ctx, installed=c.device == "iphone" and key in self.installed)
        note = lambda kind, **more: self.log(person=key, step=p.step, kind=kind, **more)  # noqa: E731
        await ctx.expose_binding("__simCopied", lambda _, text: setattr(p, "clipboard", text))
        await ctx.expose_binding("__simAsk", lambda _, kind: self.ask(p, kind))
        await ctx.expose_binding("__simWhere", lambda _: self.position(key))
        await ctx.expose_binding("__simSubscribe", lambda _, server: self.subscribe(p, server))
        await ctx.expose_binding("__simSubscription", lambda _: p.push)
        await ctx.expose_binding("__simUnsubscribe", lambda _: self.unsubscribe(p))
        await ctx.expose_binding("__simShare", lambda _, data: self.share(p, data))
        await ctx.expose_binding("__simPrint", lambda src: p.prints.append(
            asyncio.ensure_future(self.print(p, src["page"]))))
        await ctx.add_init_script(
            f"window.__simPhone = {json.dumps({'device': c.device, 'installed': p.installed})};")
        await ctx.add_init_script(f"window.__simPhotos = {json.dumps(await self.photo_sigs())};")
        await ctx.add_init_script(PAGE_JS)

        async def refuse(route):  # nothing leaves the world
            await route.abort("blockedbyclient")
        await ctx.route(lambda url: url.split(":")[0] in ("http", "https", "ws", "wss")
                        and not url.startswith(self.base + "/"), refuse)
        if c.device == "android":
            await self.barcode_detector(ctx)

        def dialog(d):
            p.dialog = d
            note("dialog", type=d.type, text=d.message)
        def picker(fc):
            p.dialog = Picker(fc, self.photo_set)
            note("picker")
        def opened(pg):
            pg.on("dialog", dialog)
            pg.on("download", lambda d: p.downloads.append(d))
            pg.on("filechooser", picker)
        ctx.on("page", opened)
        ctx.on("console", lambda m: m.type == "error" and not m.text.startswith(
            "Failed to load resource") and note("console", text=m.text))
        ctx.on("weberror", lambda e: note("page-error", text=str(e.error)))
        ctx.on("request", lambda r: p.inflight.add(r))
        # A page's stream (its own, a lead screen's roster) is open as long as the page:
        # answered, it is never a request the screen waits on, nor a slow one.
        stream = lambda res: res.headers.get("content-type", "").startswith("text/event-stream")  # noqa: E731
        ctx.on("response", lambda res: stream(res) and p.inflight.discard(res.request))

        def failed(r):
            p.inflight.discard(r)
            if r.failure != "net::ERR_ABORTED":  # the browser's own cancel, as a page reloads
                note("request-failed", method=r.method, url=r.url, error=r.failure)
        ctx.on("requestfailed", failed)

        async def finished(r):
            p.inflight.discard(r)
            res = await r.response()
            if res and stream(res):
                return
            ms = round(r.timing["responseEnd"])
            if ms > self.slow_ms:
                note("slow", ms=ms, method=r.method, url=r.url)
            if res and res.status >= 400:
                html = "text/html" in res.headers.get("content-type", "")  # a page: its words show
                body = "" if html else (await res.text())[:300]
                note("http", status=res.status, method=r.method, url=r.url, body=body)
        ctx.on("requestfinished", finished)
        p.page = await ctx.new_page()
        p.cdp = await ctx.new_cdp_session(p.page)
        p.cdp.on("ServiceWorker.workerRegistrationUpdated", lambda e: p.workers.update(
            {r["registrationId"]: r for r in e["registrations"]}))
        await p.cdp.send("ServiceWorker.enable")
        self.all[key] = p
        return p

    async def ask(self, p, kind) -> bool:
        """The browser asks the person once (a pop-up they answer) and keeps their answer for this
        site: may it know their location, use their camera?"""
        if p.allowed.get(kind) is not None:
            return p.allowed[kind]
        host = self.base.split("//", 1)[1]
        q = Prompt(f"{host} wants to " + {"location": "know your location", "camera": "use your camera",
                                          "notifications": "send you notifications"}[kind])
        while p.dialog is not None:  # one pop-up at a time
            await asyncio.sleep(0.1)
        p.dialog = q
        self.log(person=p.card.key, step=p.step, kind="asked", what=kind)
        yes = await q.answered
        if yes is not None:
            p.allowed[kind] = yes
            self.log(person=p.card.key, step=p.step, kind="answered", what=kind, allow=yes)
            # kept, as the browser keeps it: a page loaded later reads it at once
            await p.ctx.add_init_script(f"(window.__simAllowed ||= {{}})[{json.dumps(kind)}] = "
                                        f"{json.dumps(yes)};")
            if kind == "notifications" and yes:  # so the service worker may show them
                await p.ctx.grant_permissions(["notifications"], origin=self.base)
        return bool(yes)

    async def share(self, p, data) -> bool:
        """The phone's share sheet (navigator.share), a pop-up till they text the link, copy it or
        close it: whether it was shared."""
        while p.dialog is not None:  # one pop-up at a time
            await asyncio.sleep(0.1)
        p.dialog = sheet = ShareSheet(p, data, [g.name for g in self.groups.values()
                                                if p.card.key in g.members])
        self.log(person=p.card.key, step=p.step, kind="share", url=sheet.url)
        return await sheet.shared

    async def print(self, p, page) -> PrintSheet:
        """A page printed (window.print), by the app's own print styles: its print sheet, with
        the page's words as it will print. Printed or saved as a PDF, it is kept in the world's
        prints/ as it printed; printed on paper with an event's check-in code on it, it is that
        event's sign, up from then on (scan sign), with the code it printed."""
        await page.emulate_media(media="print")
        try:
            shot = await page.screenshot(full_page=True)
            words = (await page.evaluate("() => window.__sim.screen()")).split("\n")[1:]
            title = await page.title() or "page"
        finally:
            await page.emulate_media(media="null")
        key, step, files = p.card.key, p.step, PrintSheet.FILES[p.card.device]
        file = self.dir / "prints" / f"{key}-{step}.png"
        link = await self.read_code("data:image/png;base64," + base64.b64encode(shot).decode())
        code = re.fullmatch(re.escape(self.base) + r"/#/c/([\w-]+)", link or "")

        def event():
            with psycopg.connect(self.db) as c:
                return c.execute("SELECT id FROM events WHERE checkin_code = %s",
                                 (code[1],)).fetchone()
        row = code and await asyncio.to_thread(event)
        sign = row[0] if row else None

        def done(how):  # paper or pdf: what a person knows of it
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(shot)
            if how == "paper" and sign:
                self.signs[sign] = shot
            self.log(person=key, step=step, kind="printed", to=how, file=str(file),
                     sign=sign if how == "paper" else None)
            if how == "paper":
                return "printed on paper: the page is in your hand"
            n = self.pdfs[key] = self.pdfs.get(key, 0) + 1
            return f'saved as a PDF, "{title}{f" {n}" if n > 1 else ""}.pdf", in {files}'
        # a sheet has words, not controls: a heading's, a link's ("[] link "Govalle Park"")
        said = " / ".join(re.sub(r'^(?:# |\[\] [^"]*"(.*)"(?: \(.*\))?$)', r"\1", w) for w in words)
        return PrintSheet(said[:297] + "..." if len(said) > 300 else said, files, done)

    # Notifications: the world is everyone's push service (sim/push.py)

    def subscribe(self, p, server: str) -> dict:
        if p.push is None or p.push["server"] != server:
            if p.push is not None:
                self.push.unsubscribe(p.push["endpoint"])
            p.push = self.push.subscribe(p, server)
            self.log(person=p.card.key, step=p.step, kind="push-subscribed")
        return p.push

    def unsubscribe(self, p) -> bool:
        if p.push is not None:
            self.push.unsubscribe(p.push["endpoint"])
            p.push = None
            self.log(person=p.card.key, step=p.step, kind="push-unsubscribed")
        return True

    async def pushed(self, p, data: bytes):
        """A push the app sent this browser, decrypted: handed to the app's service worker as a
        phone's push client hands it (DevTools' Push), and what the worker shows goes on the
        phone's lock screen. Shows nothing (a worker that failed, a phone not allowed to show
        it) and the side log says so; the person sees nothing, as in life."""
        key = p.card.key
        reg = next((r for r in p.workers.values() if not r["isDeleted"]
                    and r["scopeURL"].startswith(self.base + "/")), None)
        if reg is None:
            return self.log(person=key, kind="push-lost", why="no service worker", data=data.decode())
        try:
            await p.cdp.send("ServiceWorker.deliverPushMessage", {
                "origin": self.base, "registrationId": reg["registrationId"], "data": data.decode()})
        except PlaywrightError as e:
            return self.log(person=key, kind="push-lost", why=str(e), data=data.decode())
        loop = asyncio.get_running_loop()
        end = loop.time() + 5
        while loop.time() < end:
            if (worker := self.worker(p)) is not None:
                try:
                    shown = await worker.evaluate("""async () => (await self.registration
                        .getNotifications()).map((n) => ({ title: n.title, body: n.body,
                        tag: n.tag, url: (n.data || {}).url, timestamp: n.timestamp }))""")
                except PlaywrightError:
                    shown = []
                fresh = [n for n in shown if n["timestamp"] not in p.shown]
                if fresh:
                    for n in fresh:
                        p.shown.add(n["timestamp"])
                        p.lock = [m for m in p.lock if not n["tag"] or m["tag"] != n["tag"]]
                        p.lock.insert(0, {**n, "at": self.now(), "new": True})
                        self.log(person=key, kind="notification", title=n["title"],
                                 body=n["body"], url=n["url"])
                    return
            await asyncio.sleep(0.1)
        self.log(person=key, kind="push-lost", why="the service worker showed nothing",
                 data=data.decode())

    def position(self, key):
        """Where the person is, as their phone gives it: the place the world says, else none."""
        at = self.places.get(self.where.get(key))
        return {"lat": at[0], "lon": at[1]} if at else None

    async def barcode_detector(self, ctx):
        """Android's Chrome reads a QR in the page (BarcodeDetector), as the app's scanner asks
        (public/scan.js); here a polyfill does, its reader served from the world's own address."""
        if not BARCODE_JS.exists():
            raise ActError("an Android phone needs the sim's BarcodeDetector: cd sim && npm install")
        await ctx.add_init_script(  # one script: Playwright wraps each, so its var is not global
            BARCODE_JS.read_text() + "\nBarcodeDetectionAPI.prepareZXingModule({overrides: {"
            "locateFile: (path, prefix) => path.endsWith('.wasm')"
            f" ? '{self.base}/__sim/zxing/' + path : prefix + path}}}});")

        async def reader(route):
            file = ZXING / route.request.url.rsplit("/", 1)[-1]
            await (route.fulfill(path=file, content_type="application/wasm") if file.exists()
                   else route.abort())
        await ctx.route(f"{self.base}/__sim/zxing/*", reader)

    # One command for one person, one at a time per person.

    async def act(self, key: str, args: list[str], line: str | None = None) -> str:
        """One command. After a refusal the rest of its command line (line, a player's shell's
        name for it) is refused too: a player chains commands written from one screen, and they
        would run on blind (TK Homes' builder sim run 11)."""
        was = self.refused.get(key)
        if line and was and was[0] == line:
            raise ActError(f'nothing was done: "{was[1]}" before it on this command line was '
                           "refused, so the rest of the line is not run")
        try:
            return await self._act(key, args)
        except ActError:
            if line:
                self.refused[key] = (line, " ".join(args))
            raise

    async def _act(self, key, args):
        if not args:
            raise ActError(f"commands: {COMMANDS}")
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:
            p = await self.open(key)
            if p.stale:
                await self.picked_up(p)
            p.step += 1
            cmd, rest = args[0], args[1:]
            self.log(person=key, step=p.step, kind="act", cmd=cmd, args=rest)
            fn = getattr(self, f"do_{cmd}", None)
            if fn is None:
                raise ActError(f"commands: {COMMANDS}")
            answers = (cmd, rest[0].lower() if rest else "") in (
                ("press", "enter"), ("press", "escape"), ("click", "ok")) or (
                cmd == "click" and isinstance(p.dialog, PrintSheet))  # Print, Save as PDF
            if p.dialog and cmd == "look":
                return shows(p.dialog)
            picking = cmd == "photo" and isinstance(p.dialog, Picker)
            if p.dialog and not answers and not picking and cmd not in (
                    "text", "texts", "notifications"):
                raise ActError(f"answer the pop-up first.\n{shows(p.dialog)}")
            start = p.page.url
            if cmd in ACTIONS and not p.dialog:  # a pop-up's answer is the action that opened it
                p.mark = await self.mark(p)
            try:
                said = await fn(p, rest)
            except PlaywrightError as e:
                raise ActError(brief(e)) from None
            return said if said is not None else await self.after(p, start)

    async def do_look(self, p, _=None):
        if p.page.url == "about:blank":
            return "page: (nothing open)"
        text, p.next = await p.page.evaluate(
            "from => [window.__sim.look(from), window.__sim.next]", p.next)
        return text

    async def do_wait(self, p, args):
        """Sits and watches the screen up to so many minutes of the world's time (1 if not said):
        shown again once anything on it changes or a pop-up opens, else said that nothing did.
        The world knows who waits, till when (waiting), so a run lets that time pass at once while
        no one else is acting (sim/run.py); else it passes in real seconds, wait_s at most. In a
        run a turn goes to the person's own next line at most (ends): a wait ends there, and says
        the turn does."""
        said = " ".join(args).strip().strip('"')
        m = re.fullmatch(r"(\d+)\s*(?:m|mins?|minutes?)?", said)
        if said and not (m and 1 <= int(m[1]) <= 60):
            raise ActError("wait <minutes>: how long they would sit and watch, 1 to 60 (1 if "
                           "not said)")
        screen = lambda: p.page.evaluate("() => window.__sim.screen()")  # noqa: E731
        loop, began = asyncio.get_running_loop(), self.now()
        was, end = await screen(), loop.time() + self.wait_s
        until = began + int(m[1] if m else 1) * 60
        last = self.ends.get(p.card.key)
        if last is not None and last < until:
            until = last
        known = {n["timestamp"] for n in p.lock}
        self.waiting[p.card.key] = until
        try:
            while loop.time() < end and self.now() < until:
                await asyncio.sleep(0.25)
                if p.dialog:
                    return shows(p.dialog)
                if any(n["timestamp"] not in known for n in p.lock):  # their phone lit up
                    return "a notification came: notifications shows it"
                try:
                    now = await screen()
                except PlaywrightError:  # mid-navigation
                    continue
                if now != was:
                    await self.settle(p)
                    return await self.do_look(p)
        finally:
            self.waiting.pop(p.card.key, None)
        passed = self.now() - began
        said = "nothing on the screen changed in " + (
            f"{round(passed / 60)} min" if passed >= 60 else f"{passed:.0f} s")
        if last is not None and self.now() >= last:
            return said + ". This turn ends here: stop and write your diary."
        return said

    async def do_goto(self, p, args):
        url = args[0] if args else ""
        if not url:
            raise ActError("goto <link or /path>")
        if not (url.startswith("/") or url.startswith(self.base + "/") or url == self.base):
            raise ActError(f"that link doesn't open. Active Impact is at {self.base}/")
        url = self.base + url if url.startswith("/") else url
        if url == p.page.url:  # a link opened from outside loads its page, even the one showing
            return await self.going(p.page.reload(wait_until="commit", timeout=self.load_s * 1000))
        return await self.going(p.page.goto(url, wait_until="commit", timeout=self.load_s * 1000))

    async def do_click(self, p, args):
        what = " ".join(args)
        if isinstance(p.dialog, PrintSheet):
            how = {"print": True, "save as pdf": "pdf", "save as a pdf": "pdf",
                   "cancel": False}.get(" ".join(what.lower().strip('"').split()))
            if how is None:
                raise ActError(f"answer the pop-up first.\n{shows(p.dialog)}")
            return await self.answer(p, how)
        if p.dialog and what.lower() == "ok":
            return await self.answer(p, True)
        h = await self.target(p, what)
        if await h.evaluate("e => e.tagName === 'SELECT'"):
            options = await h.evaluate("e => [...e.options].map(o => o.text.trim()).slice(0, 15)")
            raise ActError(f"nothing picked: {what} is a list. type {what} <a choice> picks one "
                           f"of {' | '.join(options)}")
        await self.or_dialog(p, h.tap() if p.card.device in PHONES
                             else h.click(no_wait_after=True))  # after() waits for a page

    async def do_scroll(self, p, args):
        """Swipes the page: down or up a screen, or until a thing on it (a ref from look, or words
        it shows, an image's name) is in the middle of the screen, as a person holding up a code
        does."""
        what = " ".join(args).strip().strip('"')
        if what.lower() in ("", "down", "up"):
            await p.page.evaluate("d => scrollBy(0, d * innerHeight * 0.8)",
                                  -1 if what.lower() == "up" else 1)
            return
        if re.fullmatch(r"e\d+", what):
            h = await self.target(p, what)
            await h.evaluate("e => e.scrollIntoView({block: 'center'})")
            return
        if not await p.page.evaluate("""(w) => {
            const want = w.toLowerCase();
            const own = (e) => (e.tagName === 'IMG' ? e.alt : e.getAttribute('aria-label')
              || [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' '));
            const hit = [...document.body.querySelectorAll('*')].find((e) => e.getClientRects().length
              && (own(e) || '').toLowerCase().includes(want));
            hit?.scrollIntoView({ block: 'center' });
            return !!hit;
        }""", what):
            raise ActError(f'nothing on the page shows "{what}". Look again.')

    async def do_type(self, p, args):
        if len(args) < 2:
            raise ActError("type <ref or name> <text>")
        h, text = await self.target(p, args[0]), " ".join(args[1:])
        kind = await h.evaluate("e => e.tagName === 'SELECT' ? 'select' : e.type")
        if kind == "select":
            try:
                await h.select_option(label=text)
            except PlaywrightError:
                raise ActError(f'no option "{text}"') from None
            return
        if kind in PICKS:  # a picker: set to what their words say, as a person picks it
            text = picked(text, kind, self.now(), p.card.timezone, await h.input_value())
        await h.fill(text)

    async def do_press(self, p, args):
        key = args[0] if args else ""
        if not key:
            raise ActError("press <key>, like Enter, Escape, Tab, Backspace")
        if p.dialog:
            return await self.answer(p, key.lower() == "enter")
        await self.or_dialog(p, p.page.keyboard.press(key))

    async def do_back(self, p, _):
        return await self.going(p.page.go_back(wait_until="commit", timeout=self.load_s * 1000))

    async def do_text(self, p, args):
        if len(args) < 2:
            raise ActError("text <person> <message>")
        # A name unquoted is its words (./act text Grace Holloway "...", Lit's run 1): the longest
        # run of them that names someone in the cast or a group text they are on, else the first
        # word.
        n = next((n for n in range(len(args) - 1, 0, -1) if self.whom(" ".join(args[:n]))[0]
                  or self.group(" ".join(args[:n]), p.card.key)), 1)
        body = " ".join(args[n:])
        pasted = "{paste}" not in body or p.clipboard is not None
        if "{paste}" in body:  # what they last copied (the share sheet's Copy); nothing, if none
            body = re.sub(r"[ \t]{2,}", " ", body.replace("{paste}", p.clipboard or "")).strip()
        sheet = p.dialog if isinstance(p.dialog, ShareSheet) else None
        if sheet and sheet.url not in body:  # sent from the share sheet: the link goes with it
            body = f"{body} {sheet.url}".strip()
        if not body:
            raise ActError("nothing was sent: the text is empty" + (
                "" if pasted else ", and nothing was copied to paste"))
        said = await self.send(p.card.key, p.card.name, " ".join(args[:n]), body, p.step)
        if sheet:
            await self.answer(p, "texted")
        return said if pasted else f"{said} (nothing was copied, so nothing was pasted)"

    async def do_scan(self, p, args):
        """Points their phone's camera at another person's screen (screen: as they left it, a code
        held up), or at an event's printed sign. With the app's scanner open (Android:
        BarcodeDetector) the camera shows it and the app reads it; else the phone's camera app
        reads the code and opens its link, as an iPhone's does."""
        if p.card.device not in PHONES:
            raise ActError("scan points a phone's camera: use phone first")
        if not args:
            raise ActError("scan <person> (their screen) or scan sign <project> (an event's sign)")
        start = p.page.url
        if args[0].lower() == "sign":
            picture, seen = await self.sign(" ".join(args[1:]))
            if picture is None:
                return seen  # none up
        else:
            key, name = self.whom(" ".join(args))
            if key is None:
                raise ActError(f"no one called {name} in the world")
            if key == p.card.key:
                raise ActError("that is your own phone")
            picture, seen = await self.screen(key), f"{name.split()[0]}'s screen"
            if picture is None:
                raise ActError(f"{seen} shows nothing: they have nothing open")
        self.log(person=p.card.key, step=p.step, kind="scan", at=seen)
        src = "data:image/png;base64," + base64.b64encode(picture).decode()
        if await self.camera_open(p):
            await p.page.evaluate("s => window.__sim.point(s)", src)
            loop = asyncio.get_running_loop()
            end = loop.time() + 5
            while loop.time() < end and await p.page.evaluate("() => window.__sim.cameraOpen()"):
                await asyncio.sleep(0.1)  # the app reads it and puts the camera away
            if await p.page.evaluate("() => window.__sim.cameraOpen()"):
                return f"the camera shows {seen}; the app has read nothing from it"
            return None
        link = await self.read_code(src)
        if link is None:
            return f"the camera app finds no code on {seen}"
        if not link.startswith(self.base + "/"):
            return f'the camera app read "{link}", a link that does not open here'
        said = await self.going(p.page.goto(link, wait_until="commit", timeout=self.load_s * 1000))
        return "\n".join(["the camera app read a link; tapped, it opened",
                          said or await self.after(p, start)])

    async def camera_open(self, p) -> bool:
        """Whether the app has the camera open, as a person sees its viewfinder. An Android app's
        scanner opens a moment after its screen draws (it checks the BarcodeDetector first), so
        they give it that moment; an iPhone has no in-app scanner to wait for."""
        if p.page.url == "about:blank":
            return False
        loop = asyncio.get_running_loop()
        end = loop.time() + (3 if p.card.device == "android" else 0)
        while not await p.page.evaluate("() => window.__sim.cameraOpen()"):
            if loop.time() >= end:
                return False
            await asyncio.sleep(0.1)
        return True

    def worker(self, p):
        """The app's service worker in this browser, while it runs."""
        return next((w for w in p.ctx.service_workers if w.url.startswith(self.base + "/")), None)

    async def do_notifications(self, p, _):
        """Their phone's lock screen: each notification, newest first, the new ones marked."""
        if not p.lock:
            return "no notifications"
        c, lines = p.card, ["notifications, newest first:"]
        for i, n in enumerate(p.lock, 1):
            lines.append(f"{i}. {'(new) ' if n['new'] else ''}{self.when(n['at'], c)}, "
                         f"{n['title']}: {n['body']}")
            n["new"] = False
        return "\n".join(lines)

    async def do_tap(self, p, args):
        """Taps notification n of their lock screen: it goes, and the app opens where it points,
        as the app's service worker does ('/' + its url)."""
        if not (args and args[0].isdigit() and 1 <= int(args[0]) <= len(p.lock)):
            raise ActError(f"tap <n>: a notification's number, 1 to {len(p.lock)}" if p.lock
                           else "no notifications to tap")
        n = p.lock.pop(int(args[0]) - 1)
        self.log(person=p.card.key, step=p.step, kind="tapped", url=n["url"])
        if (worker := self.worker(p)) is not None:
            await worker.evaluate("""async (t) => (await self.registration.getNotifications())
                .filter((n) => n.timestamp === t).forEach((n) => n.close())""", n["timestamp"])
        return await self.going(p.page.goto(f"{self.base}/{n['url'] or '#/notifications'}",
                                             wait_until="commit", timeout=self.load_s * 1000))

    async def do_install(self, p, _):
        """Adds the app to an iPhone's Home Screen (Safari's Share, then Add to Home Screen, as the
        app's own nudge says) and opens it from there: from then on their phone's app is that
        one, standalone, with Web Push, and its storage its own, apart from Safari's."""
        if p.card.device != "iphone":
            raise ActError("install is an iPhone's Add to Home Screen: Android's Chrome and a "
                           "desktop's get notifications as they are")
        if p.installed:
            raise ActError("Active Impact is on the Home Screen already, and this is it")
        key = p.card.key
        self.installed.add(key)
        self.parked[key, "safari"] = self.all.pop(key)  # as they left it, behind the app
        self.log(person=key, step=p.step, kind="installed")
        q = await self.open(key)
        q.step = p.step
        said = await self.going(q.page.goto(self.base + "/", wait_until="commit",
                                            timeout=self.load_s * 1000))
        return "\n".join(["Active Impact is on the Home Screen; opened from there",
                          said or await self.after(q, "about:blank")])

    async def do_photo(self, p, args):
        """Answers the open photo picker with the world's photo their words name."""
        if not isinstance(p.dialog, Picker):
            raise ActError("no photo picker is open: tap where the page asks for a photo")
        photo = self.photo_named(" ".join(args))
        picker, p.dialog = p.dialog, None
        self.log(person=p.card.key, step=p.step, kind="photo", file=photo["file"])
        await picker.chooser.set_files(PHOTOS / photo["file"])

    def photo_named(self, words):
        """The one photo whose description has the most of their words (whole words, a plural
        as its singular, little words aside); a tie names none."""
        def stems(text):
            return {w.rstrip("s") for w in re.findall(r"[a-z]+", text.lower()) if w not in LITTLE}
        want = stems(words)
        if not want:
            raise ActError("photo <what it shows>, as the picker lists them")
        scored = sorted(((len(want & stems(ph["shows"])), ph) for ph in self.photo_set),
                        key=lambda x: -x[0])
        if not scored[0][0] or len(scored) > 1 and scored[1][0] == scored[0][0]:
            raise ActError(f'no one photo shows "{words}". {shows(Picker(None, self.photo_set))}')
        return scored[0][1]

    async def do_texts(self, p, _):
        key = p.card.key
        mine = [t for t in self.texts if t["from"] == key or reached(t, key)]
        if not mine:
            return "no texts"
        out = ["texts, oldest first:"]
        for n, t in enumerate(self.texts):
            group = f' in "{t["group"]}"' if t.get("group") else ""
            if reached(t, key):
                new = "(new) " if n >= self.texts_seen.get(key, 0) else ""
                out.append(f'- {new}{t["from_name"]}{group}, {self.when(t["at"], p.card)}: '
                           f'"{t["body"]}"')
            elif t["from"] == key:
                out.append(f'- you{group or " to " + t["to_name"]}, {self.when(t["at"], p.card)}: '
                           f'"{t["body"]}"')
        self.texts_seen[key] = len(self.texts)
        return "\n".join(out)

    # What the camera sees, and the world's own page that reads it

    async def screen(self, key) -> bytes | None:
        """Their screen as they left it, but for a check-in code on it, which someone asked for
        their code holds up (scrolls into view): what a camera pointed at their phone sees."""
        q = self.all.get(key)
        if q is None or q.page.url == "about:blank":
            return None
        await q.page.evaluate("""() => [...document.querySelectorAll(
            'img[alt="Check-in QR code"], img[alt="My personal check-in QR code"]')]
            .find((i) => i.checkVisibility())?.scrollIntoView({ block: 'center' })""")
        return await q.page.screenshot()

    async def sign(self, words) -> tuple[bytes | None, str]:
        """The sign up for the project's event going on or next: the page its leader printed
        (the lead screen's Print sign), with the code it printed. None printed, there is none
        (None, and what they are told): its leaders in the world can show its code on their
        phones, as at a pavilion with no sign up."""
        def find():
            with psycopg.connect(self.db) as c:
                rows = c.execute(
                    "SELECT p.title, e.id, p.id FROM events e JOIN projects p "
                    "ON p.id = e.project_id WHERE e.status = 'open' AND p.title ILIKE %s "
                    "AND now() <= e.starts_at + make_interval(mins => e.expected_minutes) "
                    "ORDER BY e.starts_at", (f"%{words.strip()}%",)).fetchall()
                leads = c.execute(
                    "SELECT l.user_id FROM project_leaders l WHERE l.project_id = %s "
                    "ORDER BY l.added_at", (rows[0][2],)).fetchall() if rows else []
                return rows, [u for (u,) in leads]
        rows, leads = await asyncio.to_thread(find) if words.strip() else ([], [])
        if not rows:
            raise ActError(f'no sign for "{words}": scan sign <the project\'s name>')
        if len({r[0] for r in rows}) > 1:
            raise ActError(f"signs for {', '.join(sorted({r[0] for r in rows}))}: say which")
        title, event, _ = rows[0]
        if event in self.signs:
            return self.signs[event], f"the sign for {title}"
        who = await self.whose()
        names = list(dict.fromkeys(who[u] for u in leads if u in who))
        return None, (f"there is no sign posted for {title}: no one has printed one. Its "
                      f"leader{'s' if len(names) > 1 else ''} can show you the code on their "
                      "phone" + (": " + " or ".join(f'scan "{n}"' for n in names) if names
                                 else "."))

    async def whose(self) -> dict:
        """Who of the cast each user of the app is, by id: the person whose browser is signed in
        as them, a guest too (run 3's Rosa led as one, with no email), or whose card's email
        their account has."""
        tokens = {}
        for q in self.browsers():
            for o in (await q.ctx.storage_state())["origins"]:
                for item in o["localStorage"] if o["origin"] == self.base else ():
                    if item["name"] == "ai_token":
                        tokens[item["value"]] = q.card.name
        emails = {c.email.lower(): c.name for f in sorted(self.cast.glob("*.md"))
                  if (c := card(self.cast, f.stem)).email}

        def users():
            with psycopg.connect(self.db) as c:
                return (c.execute("SELECT user_id, token FROM sessions WHERE token = ANY(%s)",
                                  (list(tokens),)).fetchall(),
                        c.execute("SELECT id, lower(email) FROM users WHERE lower(email) = "
                                  "ANY(%s)", (list(emails),)).fetchall())
        signed_in, accounts = await asyncio.to_thread(users)
        return {**{u: emails[e] for u, e in accounts}, **{u: tokens[t] for u, t in signed_in}}

    async def read_code(self, src) -> str | None:
        """What a camera app reads from a picture: a QR's text, if there is one."""
        eye = await self.open_eye()
        return await eye.evaluate("""async (src) => {
            const im = new Image(); im.src = src; await im.decode();
            const found = await new BarcodeDetector({ formats: ['qr_code'] }).detect(im);
            return found.length ? found[0].rawValue : null;
        }""", src)

    async def open_eye(self):
        if self.eye is None:
            await self.launch()
            ctx = await self.browser.new_context(viewport={"width": 800, "height": 900})
            await self.barcode_detector(ctx)
            await ctx.add_init_script(PAGE_JS)
            await ctx.route(f"{self.base}/__sim/eye", lambda route: route.fulfill(
                body="<!doctype html><title>the world's eye</title>", content_type="text/html"))
            self.eye = await ctx.new_page()
            await self.eye.goto(self.base + "/__sim/eye")
        return self.eye

    async def photo_sigs(self) -> list[dict]:
        """The world's photos, each with its colors, for a page to tell one when it shows it."""
        if self.photo_set is None:
            eye, set = await self.open_eye(), photos()
            for ph in set:
                src = "data:image/jpeg;base64," + base64.b64encode(
                    (PHOTOS / ph["file"]).read_bytes()).decode()
                ph["sig"] = await eye.evaluate("s => window.__sim.signature(s)", src)
            self.photo_set = set
        return [{"shows": ph["shows"], "sig": ph["sig"]} for ph in self.photo_set]

    # What a command leans on

    async def target(self, p, what):
        if not what:
            raise ActError("say which: a ref from look (e3) or the control's name in quotes")
        found = await p.page.evaluate("w => window.__sim.find(w)", what)
        if found.get("gone"):
            raise ActError(f"{what} is not on the screen now as you saw it: nothing was done. "
                           f"On screen now:\n{await self.do_look(p)}")
        if found.get("error"):
            raise ActError(found["error"])
        return (await p.page.evaluate_handle("() => window.__sim.found")).as_element()

    async def or_dialog(self, p, action):
        """Runs an action that may open a pop-up, which holds it until it is answered."""
        task = asyncio.ensure_future(action)
        while not task.done() and not p.dialog:
            await asyncio.sleep(0.05)
        if task.done():
            task.result()
        else:
            p.pending = task

    async def answer(self, p, yes):
        """The pop-up answered: yes (Enter, OK), no (Escape), "texted" (a share sheet's link
        sent) or "pdf" (a print sheet's Save as PDF); the action it held then goes on. What the
        answer did, if it says (a print sheet's)."""
        if yes and isinstance(p.dialog, Picker):
            await p.dialog.accept()  # says to pick a photo; the picker stays open
        d, p.dialog = p.dialog, None
        said = await (d.texted() if yes == "texted" else d.save() if yes == "pdf"
                      else d.accept() if yes else d.dismiss())
        if p.pending:
            task, p.pending = p.pending, None
            try:
                await asyncio.wait_for(task, 5)
            except (PlaywrightError, asyncio.TimeoutError):
                pass
        return said

    async def going(self, nav):
        """The browser's own way to a page (goto, back): once it is coming, after() waits for it
        to load, as for an action's."""
        try:
            await nav
        except PlaywrightTimeout:
            return self.loading()

    def loading(self):
        return f"still loading after {self.load_s:g} s"

    async def mark(self, p):
        """The page before an action, so after() can tell whether it set the page going."""
        if p.page.url == "about:blank":
            return None
        try:
            return await asyncio.wait_for(p.page.evaluate("() => window.__sim.mark()"),
                                          self.load_s)
        except (PlaywrightError, asyncio.TimeoutError):  # mid-way to another: any page is new
            return None

    async def arrive(self, p):
        """After an action: if it set the page going to another (page.js says so, or it is there
        already), waits for that page to load, at most load_s, else says it is still loading.
        Under load its request can start well after the action, so the page is asked, not the
        requests in flight (TK Homes' load 5: "ok", and the new page only a look later)."""
        doc, n = p.mark or (None, 0)
        loop = asyncio.get_running_loop()
        end = loop.time() + self.load_s
        while not p.dialog and loop.time() < end:
            try:
                now, ready, sent = await asyncio.wait_for(p.page.evaluate(
                    "n => window.__sim ? window.__sim.state(n) : ['', document.readyState, false]",
                    n), end - loop.time())
            except asyncio.TimeoutError:
                break
            except PlaywrightError:  # between the old page and the new
                now = None
            if now is not None and (ready == "complete" if now != doc else not sent):
                return None
            await asyncio.sleep(0.1)
        return None if p.dialog else self.loading()

    async def settle(self, p):
        """Waits for the screen to settle: requests done and quiet a moment, or a pop-up open; a
        request in flight at most load_s, as a page an action opened (arrive), so a save answered
        in place says so under load too (at load 25: "ok", the account saved)."""
        loop = asyncio.get_running_loop()
        await asyncio.sleep(0.12)
        end, quiet = loop.time() + self.load_s, loop.time()
        while loop.time() < end and not p.dialog:
            if p.inflight:
                quiet = loop.time()
            elif loop.time() - quiet >= 0.25:
                break
            await asyncio.sleep(0.05)

    async def after(self, p, start):
        """A short line on what changed: a new page, a pop-up, the browser's own bubble, a line
        the page now says that it worked; or that the page it opened is still loading."""
        late = await self.arrive(p)
        if not late:
            await self.settle(p)
        while p.prints and not p.dialog:  # a page it printed: its print sheet
            p.dialog = await p.prints.pop(0)
        if p.dialog:
            return shows(p.dialog)
        out = []
        if p.page.url != start:
            out.append(f"now at {p.page.url.removeprefix(self.base) or '/'}")
        while p.downloads:  # a file the tap downloaded, kept in the world as a phone keeps it
            d = p.downloads.pop(0)
            path = self.dir / "downloads" / p.card.key / d.suggested_filename
            await d.save_as(path)
            out.append(f"downloaded: {d.suggested_filename} (saved as {path})")
        try:
            out += [f'showed: "{f}"' for f in await p.page.evaluate("() => window.__sim.flashes()")]
            out += [f'shows: "{s}"' for s in await p.page.evaluate("() => window.__sim.said()")]
        except PlaywrightError:
            pass
        return "\n".join(out + [late] if late else out) or "ok"

    def whom(self, to) -> tuple[str | None, str]:
        """Someone in the cast, by card, name or first name: (their key, their name); else
        (None, the name as said)."""
        said = " ".join(to.split())
        for f in sorted(self.cast.glob("*.md")):
            c = card(self.cast, f.stem)
            if said.lower() in (c.key, c.name.lower(), c.name.split()[0].lower()):
                return c.key, c.name
        return None, said

    def group(self, said, key) -> Group | None:
        """A group text they are on, by its name, or words of it ("Creek crew" of "Boggy Creek
        Crew")."""
        words = said.lower().split()
        for g in self.groups.values():
            if key in g.members and words and (
                    " ".join(words) == g.name.lower() or set(words) <= set(g.name.lower().split())):
                return g
        return None

    async def send(self, sender, sender_name, to, body, step=None):
        """A text to someone in the cast, else into a group text the sender is on (those of the
        cast on it get it; the rest, outside the cast, are in the log with it), else to someone
        outside the cast, as named: kept in the log, and they never play. sender is None for
        someone outside the cast."""
        key, name = self.whom(to)
        if not key and (g := self.group(to, sender)):
            on = [k for k in g.members if k != sender]
            self.texts.append({"at": self.now(), "from": sender, "from_name": sender_name,
                               "to": None, "to_name": g.name, "group": g.name, "members": on,
                               "body": body})
            self.log(person=sender, step=step, kind="text", to=g.name, cast=on, outside=g.rest,
                     body=body)
            return f'sent to the group "{g.name}"'
        self.texts.append({"at": self.now(), "from": sender, "from_name": sender_name,
                           "to": key, "to_name": name, "body": body})
        self.log(person=sender or sender_name, step=step, kind="text", to=key or name, body=body)
        return f"sent to {name}"

    def when(self, at, c: Card):
        return datetime.fromtimestamp(at, ZoneInfo(c.timezone)).strftime("%b %d %-I:%M %p")

    # For the world, and a run's turns

    async def inbox(self, key) -> list[dict]:
        """What reached them since they last looked, oldest first, now seen: texts, and the
        notifications on each of their devices' lock screens."""
        c, n = card(self.cast, key), self.texts_seen.get(key, 0)
        got = [(t["at"], {"kind": "text", "from": t["from_name"], "when": self.when(t["at"], c),
                          **({"group": t["group"]} if t.get("group") else {}),
                          "body": t["body"]}) for t in self.texts[n:] if reached(t, key)]
        self.texts_seen[key] = len(self.texts)
        for p in self.browsers():
            for m in p.lock if p.card.key == key else []:
                if m["new"]:
                    m["new"] = False
                    got.append((m["at"], {
                        "kind": "notification", "when": self.when(m["at"], c),
                        "on": "phone" if p.card.device in PHONES else "computer",
                        "body": f"{m['title']}: {m['body']}"}))
        return [m for _, m in sorted(got, key=lambda x: x[0])]

    async def pick_up(self, key):
        """A new turn: the player has seen no screen yet, so refs start again at e1."""
        p = self.all.get(key)
        self.refused.pop(key, None)
        if p is None:
            return
        p.next = 1
        for pg in p.ctx.pages:
            try:
                await pg.evaluate("() => window.__sim?.forget()")
            except PlaywrightError:
                pass

    async def new_phone(self, key):
        """A fresh browser: nothing saved, signed in nowhere."""
        p = self.all.pop(key, None)
        if p is not None:
            await p.ctx.close()
        self.log(person=key, kind="new-phone")

    async def use(self, key, device):
        """Their phone or their computer for a turn: a browser each, kept for the world, so the
        one put down is as they left it when picked up again."""
        p = self.all.pop(key, None)
        if p is not None:
            self.parked[key, p.card.device] = p
        if (q := self.parked.pop((key, device), None)) is not None:
            self.all[key] = q
        self.devices[key] = device

    async def shoot(self, key, file: Path) -> bool:
        """Their screen as it is, the whole page (a turn's end, for the report), if one is open:
        shot from its top, else a sticky header is drawn where they had scrolled to, then put back
        where they were."""
        p = self.all.get(key)
        if p is None or p.page is None or p.page.url == "about:blank":
            return False
        file.parent.mkdir(parents=True, exist_ok=True)
        y = await p.page.evaluate("() => { const y = scrollY; scrollTo(0, 0); return y; }")
        try:
            await p.page.screenshot(path=file, full_page=True)
        finally:
            await p.page.evaluate("y => scrollTo(0, y)", y)
        return True

    async def evaluate(self, key, js):
        return await (await self.open(key)).page.evaluate(js)

    def browsers(self):
        return [*self.all.values(), *self.parked.values()]

    async def set_time(self, at: float):
        """Time passed: every browser's clock reads the world's."""
        for p in self.browsers():
            await p.ctx.clock.set_system_time(at)

    async def reload(self, keep=()):
        """Time passed: each browser's pages reload as its person picks it up again (their next
        command, picked_up), a phone opening the app afresh later; till then it lies as they left
        it, as a camera pointed at it sees (run 5's Rosa held her code up at 9:20, the clock
        moved to Ken's 9:21 reloaded her page and closed it). The ones in their hands (keep: sat
        waiting as it passed) stay as they are."""
        for p in self.browsers():
            if not (p.card.key in keep and self.all.get(p.card.key) is p):
                p.stale = True

    async def picked_up(self, p):
        """Each open page reloads at the world's time, and has drawn itself (its requests done)."""
        p.stale = False
        if p.dialog:
            d, p.dialog, p.pending = p.dialog, None, None
            await (d.ignore() if isinstance(d, Prompt) else d.dismiss())
        for pg in p.ctx.pages:
            if pg.url != "about:blank":
                try:
                    await pg.reload(wait_until="domcontentloaded")
                except PlaywrightError:
                    pass
        await self.settle(p)

    async def close(self):
        self.push.close()
        if self.browser:
            await self.browser.close()
            await self.pw.stop()


def shows(d) -> str:
    """A pop-up, as a person sees it."""
    if d.type == "permission":
        return (f'the browser asks:\n"{d.message}"\n'
                "press Enter to Allow, or Escape for Don't Allow")
    if d.type == "share":
        groups = ", ".join(f'"{g}"' for g in d.groups)
        return "\n".join(["the share sheet is open:", *([f'"{d.title}"'] if d.title else []), d.url,
                          'text <name> "<your words>" sends it to them with the link'
                          + (f" (a group text too, by its name: {groups})" if groups else "")
                          + "; press Enter to Copy the link, or Escape to close it"])
    if d.type == "print":
        return (f'the print sheet is open, the page as it will print:\n"{d.said}"\npress Enter to '
                f'Print on a printer you have to hand, click "Save as PDF" to save it in '
                f"{d.files}, or press Escape to Cancel")
    if d.type == "picker":
        return "\n".join(["the photo picker is open (Take Photo, Photo Library). Photos on this "
                          "phone:", *(f"- {ph['shows']}" for ph in d.set),
                          "photo <what it shows> picks one; press Escape to close it"])
    if d.type == "alert":
        return f'a pop-up is showing:\n"{d.message}"\npress Enter for OK'
    return f'a question is showing:\n"{d.message}"\npress Enter for OK, or Escape for Cancel'


def brief(e) -> str:
    """Playwright's errors run to many lines; a person needs the first."""
    first = str(e.message if hasattr(e, "message") else e).split("\n")[0]
    first = re.sub(r"^[\w.]+: ", "", first)
    if re.search(r"Timeout \d+ms exceeded", first):
        return "that did not work within 5 s (is it covered, disabled or gone? look again)"
    return first
