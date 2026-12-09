"""Play a scenario (sim/README.md, "A run"):

    sim/run <scenario> [--days 1,6]

A fresh world at the scenario's first time, then each event as one turn: claude -p plays that
person, able to run nothing but ./act as them, from a folder of its own. Before each event the
world's clock moves to the time it names, the texts the scenario sends before it are sent, and the
person is put where it says ("at Govalle Park"). Each turn ends with a diary entry and notes, and
report.md in the world's folder is rewritten after it. At the end the players are interviewed
(sim/interview.py) and the findings ranked. The budget ends the turns early when it must. Ported
from Lit's sim/run.py."""
import argparse
import dataclasses
import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sim import interview, people

SIM = Path(__file__).parent
REPO = SIM.parent
MODEL = interview.MODEL
MAX_ACTIONS = int(os.environ.get("SIM_MAX_ACTIONS") or 60)
BUDGET = float(os.environ.get("SIM_BUDGET_USD") or 5)  # a whole run, everything in it
TURN_USD = float(os.environ.get("SIM_TURN_USD") or 0.40)  # each turn's claude -p cap
RANK_USD = 0.20  # the findings' ranking
MARGIN = 0.50  # a call past its cap
TURN_MINUTES = 20
AFTER_EXIT_S = 10  # what is left to read once claude has ended, at most
DASHES = interview.DASHES
PROBLEMS = ("console", "page-error", "http", "slow", "request-failed", "push-lost")  # side log's


# The scenario

@dataclass
class Event:
    person: str
    tags: list
    text: str


@dataclass
class Text:
    """A text the scenario sends, at its time on the recipient's clock: a link someone gave them."""
    time: str
    sender: str  # a name, of the cast or outside it
    to: str  # one of the cast, by key
    body: str  # {link} is the app's address


@dataclass
class Scenario:
    name: str
    about: str  # its opening, before the days
    first: date  # Day 1
    days: list = field(default_factory=list)  # (n, [Event or Text])
    groups: dict = field(default_factory=dict)  # its group texts, by name (people.Group)

    @property
    def cast(self) -> list[str]:
        return list(dict.fromkeys(e.person for _, items in self.days for e in items
                                  if isinstance(e, Event)))


def scenario(path: Path) -> Scenario:
    """sim/scenarios/<name>.md: an opening that says "Day 1 is YYYY-MM-DD", then "## Day N"
    headings, each with its lines in order. An event is "- person: It is 7:45 pm. What happens.",
    or "- person (phone): ..." / "(desktop)" for a turn on that device, not the card's, "(new
    phone)" for a fresh one. A text is "- 11:30 pm, Bri texts ken: the words", sent at that time
    as from whoever it names; {link} in it is the app's address. A group text is a line of the
    opening, 'Group text "Boggy Creek Cleanup": rosa, june, and about forty more.', who of
    the cast is on it by key, then the rest of it in words."""
    text = path.read_text()
    first = re.search(r"^Day 1 is (\d{4}-\d{2}-\d{2})\b", text, re.M)
    if not first:
        raise ValueError(f"{path}: its opening says which date Day 1 is (Day 1 is YYYY-MM-DD)")
    sc = Scenario(path.stem, re.sub(r"^# .*\n", "", text.split("\n## Day")[0]).strip(),
                  date.fromisoformat(first[1]))
    for m in re.finditer(r'^Group text "([^"]+)":\s*([a-z][a-z0-9_-]*(?:\s*,\s*[a-z][a-z0-9_-]*)*)'
                         r"(?:,?\s+and\s+([^.\n]+))?\.", sc.about, re.M):
        sc.groups[m[1]] = people.Group(m[1], tuple(re.split(r"\s*,\s*", m[2])), m[3] or "")
    for line in text.splitlines():
        if m := re.match(r"##\s+Day\s+(\d+)", line):
            sc.days.append((int(m[1]), []))
        elif not sc.days:
            continue
        elif m := re.match(r"-\s+(\d{1,2}(?::\d\d)?\s*[ap]\.?m),\s+(.+?)\s+texts\s+"
                           r"([a-z][a-z0-9_-]*):\s*(.+)$", line, re.I):
            sc.days[-1][1].append(Text(m[1], m[2], m[3], m[4].strip()))
        elif m := re.match(r"-\s+([a-z][a-z0-9_-]*)\s*(?:\(([^)]*)\))?:\s*(.+)$", line):
            tags = [t.strip() for t in (m[2] or "").split(",") if t.strip()]
            sc.days[-1][1].append(Event(m[1], tags, m[3].strip()))
    return sc


def instant(sc: Scenario, day: int, said: str, tz: str) -> float | None:
    """When it happens: its day at the time it opens with ("It is 7:45 pm.", a text's "7:45 pm"),
    on that person's own clock; None if it names none, so it happens whenever the world is."""
    m = re.match(r"(?:It is )?(\d{1,2})(?::(\d\d))?\s*([ap])\.?m\b", said, re.I)
    if not m:
        return None
    hour = int(m[1]) % 12 + (12 if m[3].lower() == "p" else 0)
    when = datetime.combine(sc.first + timedelta(days=day - 1), datetime.min.time(),
                            ZoneInfo(tz)).replace(hour=hour, minute=int(m[2] or 0))
    return when.timestamp()


def device(c: people.Card, tags: list) -> str:
    """The turn's device: the card's, unless the event says phone (theirs, an iPhone for someone
    whose card is a desktop) or desktop."""
    if "desktop" in tags:
        return "desktop"
    if "phone" in tags or "new phone" in tags:
        return c.device if c.device in people.PHONES else "iphone"
    return c.device


def where(text: str, places, c: people.Card) -> str | None:
    """The place of the world's the event puts them at ("at Govalle Park"; "at home", their own
    place, "Rosa's house"), the first it names; None for none."""
    first = c.name.split()[0].lower()
    home = next((n for n in places if n.lower().startswith(f"{first}'s ")), None)
    hits = [(m.start(), n) for n in places
            if (m := re.search(rf"\bat {re.escape(n)}\b", text, re.I))]
    if home and (m := re.search(r"\bat home\b", text, re.I)):
        hits.append((m.start(), home))
    return min(hits)[1] if hits else None


# A turn

def when(at: float, tz: str) -> str:
    """A day as a date and a time, never a scenario day's number."""
    return datetime.fromtimestamp(at, ZoneInfo(tz)).strftime("%A, %B %-d, %Y, %-I:%M %p")


def system_prompt(c: people.Card, contacts: list[str], groups=()) -> str:
    phone = c.device in people.PHONES
    thing, tap = ("phone", "tap") if phone else ("computer", "click")
    camera = """
  ./act scan "<name>"           point your phone's camera at that person's screen, when they are with you
  ./act scan sign "<project>"   point it at the sign posted for that project's event, if its leader printed one
  ./act photo "words"           in the photo picker the app opened, pick your photo that shows those words""" \
        if phone else ""
    install = """
  ./act install                 Share, then Add to Home Screen, and open the app from there""" \
        if c.device == "iphone" else ""
    return f"""You are playing one real person in a simulation of everyday life, to learn how real people get on with Active Impact, {interview.ABOUT}. You are not a tester and not an assistant: you are this person. Do only what they would do, knowing only what they know, at their pace and with their patience. They may ignore the app, misread things, guess, give up, or text someone instead. Never use knowledge they would not have. Nothing exists beyond what you are told here (who you are, your diary, your phone, today's event): never make up people or big facts of their life, though the small details of their day are yours to fill in as they would. Any account, email address or name you may know of from outside this story belongs to someone else, never to this person.

Your {thing} is reached only through ./act, one action per Bash call:
  ./act look                    see the screen as text; things you can {tap} have refs like [e3]
  ./act wait 10                 sit and watch the screen up to 10 minutes as time passes (1 if you give none): it shows it again once something on it changes, or says nothing did
  ./act click e3                {tap} it
  ./act click "words"           {tap} words on the screen
  ./act type e3 "your words"    type into a box (replaces what is in it), pick from a list by its words, or set a date and time picker as you would say it; your words go in double quotes
  ./act press Enter             a key: Enter, Escape, Backspace, Tab; with a pop-up showing, Enter is OK (Allow) and Escape Cancel (Don't Allow)
  ./act scroll down             a screen further down (or up); ./act scroll "words" until they are in view
  ./act back                    the Back button
  ./act goto <link>             open a link, from a text (Active Impact as from your home screen: ./act goto /)
  ./act texts                   read your text messages
  ./act text "<name>" "message" text someone, or a group text you are on by its name; {{paste}} in it pastes what you last copied
  ./act notifications           your phone's notifications; ./act tap 1 opens the first{camera}{install}
People you can text, by name: {', '.join(contacts) or 'no one in this story'}; anyone else this person has a number for too.{groups and f"""
Group texts you are on, by name: {'; '.join(groups)}; a text to one reaches everyone on it.""" or ""}
You see only what look shows. Look again after the screen changes: an action on a ref that is no longer on screen as you saw it does nothing and shows you the screen as it is now, and nothing after it on that same command line is done. Today's event happens: what it says this person does, they do, in their own way (in the app, by text, in person or not at all, as they would), and the turn ends when it is done, or when they would give up on the app for it. At most {MAX_ACTIONS} actions this turn.

When the turn is over, reply with exactly these two parts and nothing else:
DIARY: what this person would write in their diary tonight about today, in their own voice, 1 to 4 sentences.
NOTES: out of character, for the app's makers: each thing that confused them, failed, or that they wanted and could not do, one per line as "- [<the page: line where it happened>] what happened". Write "none" if there was nothing."""


def heard(m: dict) -> str:
    """What reached them, as their phone shows it."""
    if m["kind"] == "text":
        group = f' in "{m["group"]}"' if m.get("group") else ""
        return f'Text from {m["from"]}{group} ({m["when"]}): "{m["body"]}"'
    return f'Notification on your {m["on"]} ({m["when"]}): "{m["body"]}"'


def user_prompt(c: people.Card, diary: list, now: float, event: Event, inbox: list) -> str:
    return f"""WHO YOU ARE
{c.about}
Your email address: {c.email}

YOUR DIARY SO FAR
{chr(10).join(f"{when(at, c.timezone)}: {text}" for at, text in diary) or "(nothing yet)"}

ON YOUR PHONE SINCE LAST TIME
{chr(10).join(f"- {heard(m)}" for m in inbox) or "(nothing new)"}

TODAY: {when(now, c.timezone)}
{event.text}"""


def shell(home: Path, person: str) -> tuple[Path, list[str]]:
    """The folder a player plays from, with ./act in it as their person, and claude's options
    that let it run ./act and nothing else. Each Bash call leads a session of its own, which the
    commands on its line share: SIM_LINE names it, so a refusal stops the rest of the line, and
    ./act writes to the line's own output, so a player's own pipe or redirect cuts nothing of a
    screen (TK Homes' builder sim run 12: `./act look | head -40`)."""
    home.mkdir(parents=True, exist_ok=True)
    count = home / ".count"
    count.write_text("0")
    act = home / "act"
    act.write_text(f"""#!/bin/sh
line=$(ps -o sid= -p $$ | tr -d ' ')
[ -w /proc/$line/fd/1 ] && [ -w /proc/$line/fd/2 ] && exec >>/proc/$line/fd/1 2>>/proc/$line/fd/2
n=$(( $(cat '{count}') + 1 )); echo $n > '{count}'
if [ $n -gt {MAX_ACTIONS} ]; then echo "You are out of time for now: that was not done. Stop here and write your diary."; exit 0; fi
cd '{REPO}' && SIM_LINE=$line exec .venv/bin/python -m sim.act {person} "$@"
""")
    act.chmod(0o755)
    return count, ["--tools", "Bash", "--allowedTools", "Bash(./act:*)", "--setting-sources", "",
                   "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
                   "--permission-mode", "default"]


def parts(said: str) -> tuple[str, str]:
    diary = re.search(r"DIARY:\s*(.*?)(?:\n\s*NOTES:|\Z)", said, re.S)
    notes = re.search(r"NOTES:\s*(.*)\Z", said, re.S)
    return (diary[1].strip() if diary else "(no diary)", notes[1].strip() if notes else "none")


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(x if isinstance(x, str) else x.get("text", "") for x in content or [])


def read(line: bytes, steps: list) -> dict | None:
    """One line of claude's stream-json into the turn's steps; the line, if it is the result. A
    command the CLI refused is marked on its step ("denied", its reason), as it never ran; a line
    of any other shape (a system event's message is a string) is no step."""
    try:
        m = json.loads(line)
    except ValueError:
        return None
    if not isinstance(m, dict):
        return None
    if m.get("subtype") == "permission_denied":
        for s in steps:
            if s.get("id") == m.get("tool_use_id"):
                s["denied"] = m.get("message") or "denied"
    content = m["message"].get("content") if isinstance(m.get("message"), dict) else None
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "tool_use":
            steps.append({"cmd": (b.get("input") or {}).get("command", ""), "id": b.get("id")})
        elif b.get("type") == "tool_result":
            steps.append({"out": text_of(b.get("content"))})
        elif b.get("type") == "text" and m.get("type") == "assistant":
            steps.append({"said": b.get("text", "")})
    return m if m.get("type") == "result" else None


def long_lines() -> dict:
    """A player's line of ./act runs as long as its turn may, and the CLI moves nothing to the
    background: past its 120 s for a Bash call it did (run 3's `./act wait 60; ./act wait 55`),
    and the player, without the line's end, lost the time."""
    turn = str(int(TURN_MINUTES * 60 * 1000))
    return {"BASH_DEFAULT_TIMEOUT_MS": turn, "BASH_MAX_TIMEOUT_MS": turn,
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}


def play(home: Path, person: str, system: str, user: str, raw: Path) -> dict:
    """One turn: claude -p as the person, capped at TURN_USD; what it said, did and cost. It
    always ends, and says how (stop): the CLI's own ending ("success", "error_max_budget_usd"),
    else "cut off" (still going at TURN_MINUTES) or "crashed" (ended with no result, or a line
    the run could not take). Read against the clock, never to the pipe's end alone: whatever
    holds the pipe open, the turn ends by TURN_MINUTES, and AFTER_EXIT_S after claude does; its
    process group is killed then."""
    count, options = shell(home, person)
    started, steps, result, stop = time.monotonic(), [], None, None
    with open(home / "stderr.log", "w") as err, open(raw, "a") as out:
        child = subprocess.Popen(
            ["claude", "-p", "--model", MODEL, "--system-prompt", system, *options,
             "--max-budget-usd", f"{TURN_USD}", "--output-format", "stream-json", "--verbose"],
            cwd=home, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
            start_new_session=True, env={**os.environ, **long_lines()})
        try:
            try:
                child.stdin.write(user.encode())
                child.stdin.close()
            except BrokenPipeError:
                pass
            fd, buf, ended = child.stdout.fileno(), b"", None
            while True:
                now = time.monotonic()
                if ended is None and child.poll() is not None:
                    ended = now
                if now > started + TURN_MINUTES * 60:
                    stop = "cut off"
                    break
                if ended is not None and now > ended + AFTER_EXIT_S:
                    break
                if not select.select([fd], [], [], 1)[0]:
                    continue
                chunk = os.read(fd, 1 << 16)
                *lines, buf = (buf + chunk).split(b"\n")
                for line in lines + ([buf] if not chunk and buf else []):
                    out.write(line.decode(errors="replace") + "\n")
                    result = read(line, steps) or result
                if not chunk:
                    break
        except Exception as e:  # anything else: the turn still ends, and says why
            stop = f"crashed ({type(e).__name__}: {e})"
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            code = child.wait()
            child.stdout.close()
    result = result or {}
    stop = result.get("subtype") or stop or "crashed"
    diary, notes = parts(result.get("result") or "")
    return {"code": code, "stop": stop, "steps": steps,
            "minutes": (time.monotonic() - started) / 60, "cost": result.get("total_cost_usd") or 0,
            "actions": min(int(count.read_text() or 0), MAX_ACTIONS), "diary": diary,
            "notes": notes}


def did(steps: list[dict]) -> list[str]:
    """What the player did, in order, each ref named by the screen that showed it ("click e3"
    says nothing)."""
    refs, out = {}, []
    for s in steps:
        if "out" in s:
            refs.update(re.findall(r"^\[(e\d+)\] (.*)$", s["out"], re.M))
        if "denied" in s:
            out.append(f"denied: {s['cmd']}")
            continue
        for cmd in re.split(r"\s*(?:&&|;|\n)\s*", s.get("cmd", "")):
            if cmd := cmd.strip().removeprefix("./act "):
                out.append(re.sub(r"^(click|type) (e\d+)\b",
                                  lambda m: f"{m[1]} {refs.get(m[2], m[2])}", cmd))
    return out


def transcript(file: Path, title: str, system: str, user: str, turn: dict):
    out = [f"# {title}", "", "## Prompt", "", "```", user, "```", "", "## Turn", ""]
    for s in turn["steps"]:
        if "cmd" in s:
            out.append(f"$ {s['cmd']}" + (f"\n(denied: {s['denied']})" if "denied" in s else ""))
        elif "out" in s:
            out += ["```", s["out"].strip(), "```", ""]
        else:
            out += ["> " + s["said"].strip().replace("\n", "\n> "), ""]
    if turn["stop"] != "success":
        out.append(f"(the turn ended: {turn['stop']}, claude exited {turn['code']})")
    out += ["", "<details><summary>System prompt</summary>", "", "```", system, "```",
            "</details>", ""]
    file.write_text("\n".join(out).translate(DASHES))


# The budget

def fits(spent: float, players: int) -> bool:
    """Whether one more turn fits: what is spent, the turn's cap, every interview's cap, the
    ranking's and the margin, within the budget."""
    return spent + TURN_USD + players * interview.INTERVIEW_USD + RANK_USD + MARGIN <= BUDGET


# The report

def side_log(dir: Path) -> list[dict]:
    """The side log's problems, grouped by kind and what, most often first."""
    groups = {}
    file = dir / "log.jsonl"
    for line in file.read_text().splitlines() if file.exists() else []:
        e = json.loads(line)
        if e["kind"] not in PROBLEMS:
            continue
        path = re.sub(r"/\d+(?=/|$)", "/:id", urlsplit(e.get("url", "")).path)
        path = re.sub(r"/(checkin|scan)/[\w-]+", r"/\1/:code", path)
        what = (f"{e.get('status', '')} {e.get('method', '')} {path}".strip()
                if e["kind"] in ("http", "slow", "request-failed")
                else str(e.get("text") or e.get("why") or "").split("\n")[0][:160])
        g = groups.setdefault((e["kind"], what), {"kind": e["kind"], "what": what, "n": 0,
                                                  "who": Counter(), "example": e.get("body", "")})
        g["n"] += 1
        g["who"][e.get("person", "?")] += 1
    return sorted(groups.values(), key=lambda g: -g["n"])


def costs(run: dict) -> dict:
    c = {"players": sum(t["cost"] for t in run["turns"]),
         "interviews": run.get("interviews", {}).get("cost", 0), "ranking": run.get("rank_cost", 0)}
    c["total"] = sum(c.values())
    return c


ON = {"iphone": "on an iPhone", "android": "on an Android phone", "desktop": "at a computer"}


def report(dir: Path, run: dict):
    c, turns = costs(run), run["turns"]
    days = sorted({t["day"] for t in turns})
    out = [f"# {run['scenario']}: " + (f"days {days[0]} to {days[-1]}" if days else "no turns"),
           "", f"{len(turns)} turns, {sum(t['minutes'] for t in turns):.0f} min. Cost "
           f"${c['total']:.2f} of the ${BUDGET:.2f} budget: players ${c['players']:.2f} "
           f"({MODEL}), interviews ${c['interviews']:.2f}, the ranking ${c['ranking']:.2f}. "
           f"World in {dir}.", ""]
    if run.get("ended"):
        out += [f"**Ended early:** {run['ended']}", ""]
    out += ["## Findings", "", run.get("findings") or "(ranked once the run ends)", ""]
    if "interviews" in run:
        i = run["interviews"]
        out += ["## Interviews", "", f"[The players, interviewed after the run](interviews.md), "
                f"${i['cost']:.2f}." + (f" Failed: {', '.join(i['failed'])}." if i["failed"]
                                        else ""), "", *i["summary"]]
    day = None
    for t in turns:
        if t["day"] != day:
            day = t["day"]
            out += [f"## Day {day}, {t['date'].split(',')[0]}", ""]
        out += [f"### {t['name']}: {t['event']}", "",
                f"{t['actions']} actions, {t['minutes']:.1f} min, ${t['cost']:.3f}, "
                f"{ON.get(t.get('device'), 'on a phone')}"
                + (f", at {t['place']}" if t.get("place") else "")
                + (f", alongside {', '.join(t['alongside'])}" if t.get("alongside") else "")
                + f". [Transcript](turns/{t['tag']}.md)"
                + (f", [the screen at its end]({t['shot']})" if t.get("shot") else ""), ""]
        if t["inbox"]:
            out += ["On the phone: " + " / ".join(t["inbox"]), ""]
        out += [f"**Diary.** {t['diary']}", "", "**Notes.**", "", t["notes"], ""]
        if t["stop"] != "success":
            out += [f"(the turn ended: {t['stop']}, the role-player exited {t['code']})", ""]
    groups = side_log(dir)
    out += ["## Side log", "", "| kind | what | times | who |\n|---|---|---|---|" if groups
            else "Nothing went wrong underneath."]
    for g in groups:
        example = f" ({g['example'][:120]})" if g["example"] else ""
        out.append(f"| {g['kind']} | {g['what']}{example} | {g['n']} | "
                   f"{', '.join(g['who'])} |".replace("\n", " "))
    (dir / "report.md").write_text(("\n".join(out) + "\n").translate(DASHES))


RANK = f"""You review a usability simulation of Active Impact, {interview.ABOUT}. Role-players, each playing a real person through the app's real pages, wrote notes for the app's makers after each turn; below are those notes, the problems logged underneath, and what interviews afterwards found the scenario's writers assumed wrong or never foresaw.

Some of what they meet is the design, which only the app's owner can change: an hour of service is one token for everyone, leaders too; agreeing to the waiver is the signature; tokens are points the app keeps, never money; anyone starts as a guest and makes an account later; an iPhone gets notifications only once the app is added to its Home Screen (Apple's rule). Keep a finding against the design, ranked by its harm like any other, and end its item with "(the design)".

Merge the notes that are the same problem. Leave out what is not the app's (the player's own slip, the simulation's own limits), and name those in one last line. Rank the rest by how much each would hurt a real person: a volunteer's hours lost or never counted, someone serving without having agreed to the waiver, tokens lost or gone to the wrong person, a person in need exposed or turned away, or someone giving up on the app, first; a moment's confusion last.

Reply with a numbered Markdown list and nothing else: each item "**<the problem in a few words>.** What happened, to whom and in which turn (as d06-2), and why it would hurt a real person." Then the line "Not the app's: ..." if any."""


def rank(dir: Path, run: dict, ask) -> tuple[str, float]:
    notes = "\n".join(f"{t['tag']} {t['name']} ({t['event'][:90]}): {' '.join(t['notes'].split())}"
                      for t in run["turns"])
    logged = "\n".join(f"{g['kind']} {g['what']}: {g['n']} times, {', '.join(g['who'])}"
                       for g in side_log(dir)) or "nothing"
    found = "\n".join(run.get("interviews", {}).get("summary", [])) or "none"
    return ask(RANK, f"NOTES BY TURN\n{notes}\n\nLOGGED UNDERNEATH\n{logged}\n\nINTERVIEWS\n"
                     f"{found}", RANK_USD, dir)


# The run

def contacts(cast: Path, person: str, texts: list[dict]) -> list[str]:
    """Whom of the cast they can text: whom their card says they know, and whoever they have
    texted with since."""
    me = people.card(cast, person)
    keys = [*me.knows, *(t["from"] if people.reached(t, person) else t["to"] for t in texts
                         if t["from"] == person or people.reached(t, person))]
    return [people.card(cast, k).name for k in dict.fromkeys(keys) if k and k != person]


def group_texts(cast: Path, groups: dict, person: str) -> list[str]:
    """The group texts they are on, each by its name and who else is on it."""
    def others(g):
        names = [people.card(cast, k).name for k in g.members if k != person]
        return (", ".join(names) + f" and {g.rest}" if names and g.rest
                else ", ".join(names) or g.rest)
    return [f'"{g.name}" ({others(g)})' for g in groups.values() if person in g.members]


def first_time(sc: Scenario, cards: dict) -> float:
    """The world begins at the scenario's first line's time."""
    n, items = sc.days[0]
    x = items[0]
    return (instant(sc, n, x.time, cards[x.to].timezone) if isinstance(x, Text)
            else instant(sc, n, x.text, cards[x.person].timezone))


def run(sc: Scenario, world, cards: dict, play=play, ask=interview.ask, days=None) -> dict:
    """Plays the scenario in the world (started at its first time), then interviews the players
    and ranks the findings. What it did, in the world's folder.

    A line happens when the world's clock reaches its time. While turns are going the clock runs
    on in real seconds, and a line it reaches starts alongside them, as people live at once (a
    leader holding up a code while a newcomer scans it); while every turn going sits waiting, or
    with none going, the clock is moved on to it. A person's next turn waits for their last, and
    their last goes to it at most: its waits end there (people.ends)."""
    dir = world.dir
    world.people.groups = sc.groups
    (dir / "turns").mkdir(exist_ok=True)
    out = {"scenario": sc.name, "about": sc.about, "turns": []}
    (dir / "run.json").write_text(json.dumps({"scenario": sc.name, "about": sc.about}))
    diaries, going = {}, {}  # going: person -> (their turn's future, what it needs to finish)
    pool = ThreadPoolExecutor(max(len(sc.cast), 1))

    def finish(person):
        future, t = going.pop(person)
        turn, c, x, tag = future.result(), t["card"], t["event"], t["tag"]
        transcript(dir / "turns" / f"{tag}.md", f"Day {t['day']}, {c.name}", t["system"],
                   t["user"], turn)
        shot = f"shots/{tag}.png" if world.shoot(person, dir / "shots" / f"{tag}.png") else None
        record = {"tag": tag, "day": t["day"], "n": t["n"], "date": when(t["now"], c.timezone),
                  "person": person, "name": c.name, "card": c.about, "event": x.text,
                  "device": c.device, "place": t["place"], "alongside": t["alongside"],
                  "inbox": [heard(m) for m in t["inbox"]], "did": did(turn["steps"]),
                  "shot": shot, **{k: turn[k] for k in ("diary", "notes", "actions", "minutes",
                                                        "cost", "code", "stop")}}
        (dir / "turns" / f"{tag}.json").write_text(json.dumps(record, indent=1))
        diaries.setdefault(person, []).append((t["now"], turn["diary"]))
        out["turns"] = sorted([*out["turns"], record], key=lambda r: (r["day"], r["n"]))
        report(dir, out)
        print(f"  {c.name}: {turn['actions']} actions, {turn['minutes']:.1f} min, "
              f"${turn['cost']:.3f}; the run so far ${costs(out)['total']:.2f}", flush=True)

    def one_ends(timeout=None):
        """Waits for one of the turns going to end (at most timeout s), and finishes it."""
        done, _ = wait([f for f, _ in going.values()], timeout, FIRST_COMPLETED)
        for person in [k for k, (f, _) in going.items() if f in done]:
            finish(person)

    def reach(at):
        """The world's clock at `at`: run on to it beside the turns going, else moved on to it.
        While every turn going sits waiting (./act wait), time passes at once, as a
        discrete-event clock moves to its next event: to `at`, or to the end of the shortest
        wait, their pages kept as they watch them."""
        while going and at is not None and world.clock() < at:
            if (until := world.waiting(list(going))) is not None:
                world.advance_to(min(at, until), keep=list(going))
            one_ends(min(1, max(at - world.clock(), 0)))
        if not going and at is not None:
            world.advance_to(at)

    after, later = {}, {}  # by line: the time of its person's next line, which ends its turn
    for n, items in reversed([d for d in sc.days if not days or d[0] in days]):
        for x in reversed([x for x in items if not isinstance(x, Text)]):
            after[id(x)] = later.get(x.person)
            later[x.person] = instant(sc, n, x.text, cards[x.person].timezone)

    for n, items in sc.days:
        if days and n not in days:
            continue
        i = 0
        for x in items:
            if isinstance(x, Text):
                reach(instant(sc, n, x.time, people.card(world.cast, x.to).timezone))
                world.text(x.sender, x.to, x.body.replace("{link}", f"{world.base}/"))
                continue
            i += 1
            c = cards[x.person]
            c = dataclasses.replace(c, device=device(c, x.tags))
            reach(instant(sc, n, x.text, c.timezone))  # their last turn's waits end here
            if x.person in going:
                going[x.person][0].result()
                finish(x.person)
            spent = costs(out)["total"] + len(going) * TURN_USD  # a turn going may cost its cap
            if not fits(spent, len(sc.cast)):
                out["ended"] = (f"before Day {n}, {c.name}: ${spent:.2f} spent or held for the "
                                f"turns going, and another turn's cap with the interviews would "
                                f"pass the budget")
                break
            world.people.ends[x.person] = after[id(x)]
            world.use(x.person, c.device)
            if "new phone" in x.tags:
                world.new_phone(x.person)
            place = where(x.text, world.people.places, c)
            world.at(x.person, place)
            world.pick_up(x.person)
            inbox, now = world.inbox(x.person), world.clock()
            tag = f"d{n:02d}-{i}-{x.person}"
            system = system_prompt(c, contacts(world.cast, x.person, world.people.texts),
                                   group_texts(world.cast, sc.groups, x.person))
            user = user_prompt(c, diaries.get(x.person, []), now, x, inbox)
            print(f"day {n}, {c.name}: {x.text[:80]}"
                  + (f" (alongside {', '.join(going)})" if going else ""), flush=True)
            going[x.person] = (pool.submit(play, dir / "players" / x.person, x.person, system,
                                           user, dir / "turns" / f"{tag}.jsonl"),
                               {"card": c, "event": x, "tag": tag, "day": n, "n": i,
                                "alongside": [cards[k].name for k in going],
                                "now": now, "place": place, "inbox": inbox, "system": system,
                                "user": user})
        if out.get("ended"):
            break
    while going:
        one_ends()
    pool.shutdown()
    out["interviews"] = interview.interviews(dir, sc.about, ask)
    try:
        out["findings"], out["rank_cost"] = rank(dir, out, ask)
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        out["findings"] = f"(the ranking failed: {e})"
    report(dir, out)
    (dir / "run.json").write_text(json.dumps({**out, "costs": costs(out)}, indent=1))
    return out


def main(argv=None) -> int:
    from sim import world as W  # the app and the browsers, only for a real run
    parser = argparse.ArgumentParser(prog="sim/run")
    parser.add_argument("scenario")
    parser.add_argument("--days", help="only these days, as 1,6 (time still passes)")
    args = parser.parse_args(argv)
    sc = scenario(SIM / "scenarios" / f"{args.scenario}.md")
    cards = {k: people.card(W.CAST, k) for k in
             {*sc.cast, *(x.to for _, items in sc.days for x in items if isinstance(x, Text))}}
    W.stop_running()
    world = W.World(start=first_time(sc, cards)).start()
    try:
        out = run(sc, world, cards, days={int(d) for d in args.days.split(",")}
                  if args.days else None)
    finally:
        world.stop()
    print(f"cost ${costs(out)['total']:.2f}; report: {world.dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
