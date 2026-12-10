"""A throwaway Active Impact world (sim/README.md, "The world"): its own database on the dev
Postgres (localhost:5433, never `impact`), the real app (uvicorn app.main:app) on a loopback port
the system picks, never :8000, the world's clock, and the people's browsers (sim/people.py). Its
folder is /shared/impact/sim/<UTC time>/. It runs in its own process until stopped; sim/act reaches
it over a loopback socket named in /shared/impact/sim/world.json.

The clock: the app reads every "now" from Postgres's now() (check-in and check-out stamps, an
event over, its live window, sessions), so a world's database puts a schema `clock` on its search
path after public and before pg_catalog, and clock.now() there is the real now() plus the world's
offset (clock.ahead). It is set up before the migrations, so the column defaults bind to it too and
the tables still land in public. The browsers' clocks are moved with it (sim/people.py).

Usage: sim/world start [--at <time>] | status | advance <n>d|<n>h|<time> | stop
"""
import argparse
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from sim import act, people
from sim.act import request, said, state
from sim.people import ActError, People

CAST = Path(__file__).parent / "cast"
SCENARIOS = Path(__file__).parent / "scenarios"
REPO = Path(__file__).parent.parent
PG = os.environ.get("SIM_PG") or "postgres://postgres:postgres@localhost:5433"
DAY, HOUR = 86400, 3600

CLOCK = """
CREATE SCHEMA clock;
CREATE TABLE clock.ahead (seconds double precision NOT NULL);
INSERT INTO clock.ahead VALUES (0);
CREATE FUNCTION clock.now() RETURNS timestamptz LANGUAGE sql STABLE AS
  $$ SELECT pg_catalog.now() + make_interval(secs => (SELECT seconds FROM clock.ahead)) $$;
"""


class Clock:
    """The world's clock: the real one, moved on as the world's time passes (from `start`, now if
    none), so between its moves it runs in real seconds. Each move is written to the world's
    database (clock.ahead), where the app reads it."""
    def __init__(self, start=None):
        self.offset = 0 if start is None else start - time.time()
        self.url = None  # the world's database, once it has one

    def __call__(self):
        return time.time() + self.offset

    def move_to(self, at: float):
        self.offset = at - time.time()
        self.write()

    def write(self):
        with psycopg.connect(self.url, autocommit=True) as c:
            c.execute("UPDATE clock.ahead SET seconds = %s", (self.offset,))


def new_dir(root: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dir, n = root / stamp, 1
    while dir.exists():
        n += 1
        dir = root / f"{stamp}-{n}"
    return dir


def make_db(name: str, log) -> str:
    """The world's own database: the clock first, then the app's migrations, as on its boot."""
    with psycopg.connect(f"{PG}/postgres", autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}" TEMPLATE template0 ENCODING \'UTF8\' '
                  "LC_COLLATE 'C' LC_CTYPE 'C'")
        c.execute(f'ALTER DATABASE "{name}" SET search_path = public, clock, pg_catalog')
    url = f"{PG}/{name}"
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(CLOCK)
    subprocess.run([sys.executable, "-m", "app.db", "--init"], cwd=REPO, check=True,
                   stdout=log, stderr=log, env={**os.environ, "DATABASE_URL": url})
    return url


def drop_db(name: str):
    with psycopg.connect(f"{PG}/postgres", autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


class World:
    def __init__(self, root: Path = None, cast: Path = None, start: float | None = None):
        self.root, self.cast = Path(root or act.ROOT), Path(cast or CAST)
        self.clock = Clock(start)
        self.began = self.clock()

    def start(self, dir: Path | None = None):
        self.dir = dir or new_dir(self.root)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = "sim_" + self.dir.name.replace("-", "_")
        with open(self.dir / "app.log", "a") as log:
            self.clock.url = make_db(self.db, log)
        self.clock.write()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))  # a free port, never the dev app's
        self.base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        self.people = People(self.base, self.cast, self.dir, self.clock, self.clock.url)
        with open(self.dir / "app.log", "a") as log:
            # PUSH_SERVICE: the world is its people's push service, at a loopback address the app
            # sends to as it does to Google's (app/push.py)
            self.app = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--fd", str(sock.fileno()),
                 "--log-level", "warning", "--timeout-graceful-shutdown", "3"],
                cwd=REPO, pass_fds=[sock.fileno()],
                stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                env={**os.environ, "DATABASE_URL": self.clock.url,
                     "PUSH_SERVICE": self.people.push.origin})
        sock.close()
        self.wait_for_app()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.control = self.call(asyncio.start_server(self._control, "127.0.0.1", 0))
        self.stopping = threading.Event()
        (self.root / "world.json").write_text(json.dumps({
            "pid": os.getpid(), "base": self.base, "dir": str(self.dir), "db": self.db,
            "control": list(self.control.sockets[0].getsockname()[:2])}, indent=2))
        return self

    def wait_for_app(self, within=30):
        end = time.time() + within
        while time.time() < end:
            if self.app.poll() is not None:
                raise RuntimeError(f"the app did not start: {self.dir / 'app.log'}")
            try:
                with urllib.request.urlopen(self.base + "/api/health", timeout=2) as r:
                    if json.loads(r.read()).get("db"):
                        return
            except OSError:
                pass
            time.sleep(0.2)
        raise RuntimeError(f"the app did not answer in {within} s: {self.dir / 'app.log'}")

    def call(self, coro):
        """Runs coro on the world's loop, from any other thread."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def act(self, person: str, *args: str, line: str | None = None) -> str:
        return self.call(self.people.act(person, list(args), line))

    def evaluate(self, person: str, js: str):
        return self.call(self.people.evaluate(person, js))

    def advance(self, days: int = 0, hours: int = 0) -> str:
        if not all(isinstance(n, int) and n >= 0 for n in (days, hours)) or not days + hours:
            raise ValueError("time moves forward by whole days or hours: advance <n>d or <n>h, "
                             "n 1 or more")
        return self.advance_to(self.clock() + days * DAY + hours * HOUR)

    def advance_to(self, at: float, keep=()) -> str:
        """Time passes to `at`, forward only (a time already past moves nothing): the app's clock
        and every browser's together, and every open page reloads, as a phone opens the app
        afresh later; but the page of each one in keep, who sat watching it as time passed.
        It says the time it moved to, however long the pages take."""
        if at <= self.clock():
            return self.now()
        self.clock.move_to(at)
        moved = self.now()
        self.call(self.people.set_time(at))
        self.call(self.people.reload(keep))
        return moved

    def waiting(self, persons) -> float | None:
        """Whether each of them sits waiting (wait): till when the first of them would, else None."""
        till = [self.people.waiting.get(k) for k in persons]
        return min(till) if till and None not in till else None

    def now(self) -> str:
        t = datetime.fromtimestamp(self.clock(), timezone.utc)
        local = t.astimezone(ZoneInfo(people.TIMEZONE))
        return f"{t:%a %b %d %Y %H:%M} UTC ({local:%-I:%M %p} in {people.TIMEZONE})"

    def db_now(self) -> float:
        """The app's now(), as the world's database reads it."""
        with psycopg.connect(self.clock.url) as c:
            return float(c.execute("SELECT extract(epoch FROM now())").fetchone()[0])

    # For a run: a turn starts with the phone picked up, and what reached it since.

    def pick_up(self, person: str):
        self.call(self.people.pick_up(person))

    def new_phone(self, person: str):
        self.call(self.people.new_phone(person))

    def use(self, person: str, device: str):
        self.call(self.people.use(person, device))

    def shoot(self, person: str, file: Path) -> bool:
        return self.call(self.people.shoot(person, file))

    def inbox(self, person: str) -> list[dict]:
        return self.call(self.people.inbox(person))

    def text(self, sender: str, to: str, body: str):
        """A text from someone, one of the cast or outside it, by name (a scenario's line)."""
        key, name = self.people.whom(sender)
        return self.call(self.people.send(key, name, to, body))

    def at(self, person: str, place: str | None):
        """Where they are for a turn: one of the world's places, or none."""
        if place is None:
            self.people.where.pop(person, None)
        else:
            self.place(people.card(self.cast, person), place)

    # By hand (sim/act <person> use | shot | place): what a run does for a turn

    async def by_hand(self, op, person, args):
        c = people.card(self.cast, person)  # no card: says so
        if op == "place":
            return self.place(c, " ".join(args))
        if op == "use":
            if args not in (["phone"], ["desktop"]):
                raise ActError("use phone or use desktop")
            # their phone: the card's, an iPhone for someone whose card is a desktop
            device = "desktop" if args == ["desktop"] else (
                c.device if c.device in people.PHONES else "iphone")
            await self.people.use(person, device)
            self.people.log(person=person, kind="use", device=device)
            p = self.people.all.get(person)
            url = p and p.page.url
            return (f"on their {args[0]}, " + (f"at {url.removeprefix(self.base)}"
                                               if url and url != "about:blank" else "nothing open"))
        name = args[0] if args else None
        if name is None:
            p = self.people.all.get(person)
            name = f"{person}-{p.step if p else 0}"
        file = Path(name if name.endswith(".png") else f"{name}.png")
        file = file if file.is_absolute() else self.dir / "shots" / file
        if not await self.people.shoot(person, file):
            raise ActError("nothing open to shoot")
        return str(file)

    def place(self, c, name: str) -> str:
        """Where they are (a scenario's "at Govalle Park"): the place their phone gives its
        position as; with no name, where they are now."""
        first = c.name.split()[0]
        if not name:
            return f"{first} is at {self.people.where.get(c.key) or 'no place of the world'}"
        known = self.people.places
        hits = [n for n in known if n.lower() == name.lower()] or [
            n for n in known if name.lower() in n.lower()]
        if len(hits) != 1:
            said = f"which place? {', '.join(hits)}" if hits else f"no place {name!r}"
            raise ActError(f"{said}. The world's places: {', '.join(known)}")
        self.people.where[c.key] = hits[0]
        self.people.log(person=c.key, kind="place", place=hits[0])
        return f"{first} is at {hits[0]}"

    def status(self) -> str:
        on = self.clock() - self.began
        since = (f" ({int(on // DAY)} days {int(on % DAY // HOUR)} hours since it began)"
                 if on >= HOUR else "")
        return (f"Active Impact world at {self.base}   (pid {os.getpid()}, its folder {self.dir})\n"
                f"Database: {self.db} on {PG.rsplit('@', 1)[-1]}\n"
                f"World time: {self.now()}{since}\n"
                "Act with: sim/act <person> <command>")

    async def _control(self, reader, writer):
        """One request a connection: a JSON line in, a JSON line out."""
        try:
            ask = json.loads(await reader.readline())
            if ask["op"] == "act":
                out = await self.people.act(ask["person"], ask["args"], ask.get("line"))
            elif ask["op"] in act.BY_HAND:
                out = await self.by_hand(ask["op"], ask["person"], ask["args"])
            elif ask["op"] == "advance" and "to" in ask:
                out = await asyncio.to_thread(self.advance_to, ask["to"])
            elif ask["op"] == "advance":
                out = await asyncio.to_thread(self.advance, ask.get("days", 0),
                                              ask.get("hours", 0))
            elif ask["op"] == "status":
                out = self.status()
            elif ask["op"] == "stop":
                out = "stopping"
                self.stopping.set()
            else:
                raise ActError(f"no op {ask['op']}")
            reply = {"ok": True, "out": out}
        except (ActError, ValueError) as e:
            reply = {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - said to whoever asked, and kept in world.log
            print(f"control: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            reply = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        writer.write(json.dumps(reply).encode() + b"\n")
        await writer.drain()
        writer.close()

    def stop(self):
        """The world ends; its folder and its database stay, as it left them."""
        try:
            self.call(self.people.close())
        finally:
            self.app.terminate()
            try:
                self.app.wait(10)
            except subprocess.TimeoutExpired:
                self.app.kill()
            self.control.close()
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(5)
            state = self.root / "world.json"
            if state.exists() and json.loads(state.read_text())["dir"] == str(self.dir):
                state.unlink()


# The shell's side

def alive(pid) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop_running() -> bool:
    w = state()
    if w is None:
        return False
    request("stop")
    for _ in range(150):
        if not alive(w["pid"]):
            break
        time.sleep(0.1)
    else:
        os.kill(w["pid"], signal.SIGKILL)
    (act.ROOT / "world.json").unlink(missing_ok=True)
    return True


def when(at: str) -> float:
    """--at: an ISO 8601 time, on the cast's clock (America/Chicago) unless it names its offset."""
    t = datetime.fromisoformat(at)
    return (t if t.tzinfo else t.replace(tzinfo=ZoneInfo(people.TIMEZONE))).timestamp()


def groups(name: str | None) -> dict:
    """The group texts a scenario names (sim/scenarios/<name>.md), for a world by hand, as a
    run's world has them."""
    from sim.run import scenario  # the scenario's form is the run's
    return scenario(SCENARIOS / f"{name}.md").groups if name else {}


def start(at, scenario=None):
    """A fresh world in a process of its own; any running one stopped first."""
    stop_running()
    dir = new_dir(act.ROOT)
    dir.mkdir(parents=True)
    with open(dir / "world.log", "a") as log:
        child = subprocess.Popen([sys.executable, "-m", "sim.world", "serve", str(dir),
                                  *(["--at", at] if at else []),
                                  *(["--scenario", scenario] if scenario else [])], cwd=REPO,
                                 stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
    while child.poll() is None:
        w = state()
        if w and w["pid"] == child.pid and w["dir"] == str(dir):
            print(request("status")["out"])
            return 0
        time.sleep(0.2)
    print(f"the world did not start; {dir / 'world.log'}:\n"
          f"{(dir / 'world.log').read_text()[-2000:]}", file=sys.stderr)
    return 1


def serve(dir, at, scenario=None):
    w = World(start=when(at) if at else None).start(Path(dir))
    w.people.groups = groups(scenario)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: w.stopping.set())
    print(f"world up at {w.base}", flush=True)
    while not w.stopping.wait(1):
        pass
    w.stop()
    print("world stopped", flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sim/world")
    sub = parser.add_subparsers(dest="command", required=True)
    starting = sub.add_parser("start", help="a fresh world")
    starting.add_argument(
        "--at", help="its time to begin: 2026-12-09T08:30 (on America/Chicago's clock unless "
                     "an offset is given); now if none")
    starting.add_argument(
        "--scenario", help="the group texts this scenario names (sim/scenarios/<name>.md)")
    sub.add_parser("status")
    sub.add_parser("advance", help="time passes: <n>d or <n>h, or to a time as --at takes it"
                   ).add_argument("time")
    sub.add_parser("stop")
    serving = sub.add_parser("serve", help="(the world's own process)")
    serving.add_argument("dir")
    serving.add_argument("--at")
    serving.add_argument("--scenario")
    args = parser.parse_args(argv)
    if args.command == "start":
        if args.at:
            try:
                when(args.at)
            except ValueError:
                print("--at takes a time as 2026-12-09T08:30", file=sys.stderr)
                return 2
        if args.scenario and not (SCENARIOS / f"{args.scenario}.md").exists():
            known = ", ".join(sorted(p.stem for p in SCENARIOS.glob("*.md")))
            print(f"no scenario {args.scenario} ({SCENARIOS}/{args.scenario}.md). Known: {known}",
                  file=sys.stderr)
            return 2
        return start(args.at, args.scenario)
    if args.command == "serve":
        serve(args.dir, args.at, args.scenario)
        return 0
    if args.command == "stop":
        print("world stopped" if stop_running() else "no world running")
        return 0
    if args.command == "advance":
        n, unit = args.time[:-1], args.time[-1:]
        if n.isdigit() and unit in ("d", "h"):
            reply = request("advance", **{"days" if unit == "d" else "hours": int(n)})
        else:
            try:
                reply = request("advance", to=when(args.time))  # exact, however long it has run
            except ValueError:
                print("usage: sim/world advance <n>d | <n>h | <time, as 2026-12-09T10:00>",
                      file=sys.stderr)
                return 2
        return said({**reply, "out": f"world time is now {reply.get('out')}"})
    w = state()
    if w is None or not alive(w["pid"]):
        print("no world running")
        return 0
    return said(request("status"))


if __name__ == "__main__":
    sys.exit(main())
