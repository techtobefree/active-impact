"""sim/smoke: the check-in path, end to end, in a fresh world (sim/README.md, "Smoke"). Rosa, a leader
on an iPhone, posts a project with an event and a waiver and shares it by text; Ken, a guest on an
Android phone, opens the link, RSVPs under the name he puts when the app asks, at the park at the
time scans Rosa's code, agrees to the waiver, logs a service with a photo, checks out after the
event's time has passed, and holds the tokens for the hours. It drives sim/world and sim/act as a
run does, printing each step and what came back. The first step that goes wrong stops it, loudly,
and leaves its world up to look at; when all pass it stops the world (its folder and database stay)."""
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path
from textwrap import indent
from zoneinfo import ZoneInfo

SIM = Path(__file__).parent
ROOT = Path("/shared/impact/sim")
ASKED = "the browser asks"  # a pop-up asking leave to know where they are, or use the camera


class Failed(Exception):
    pass


def sh(tool, *args, expect=None):
    """One step: prints it and what came back. A refusal fails it, as does an answer that does not
    match `expect`. Whenever the browser asks (location, camera) the person answers yes."""
    line = f"sim/{tool} " + " ".join(a if re.fullmatch(r"[\w./:#-]+", a) else f'"{a}"'
                                     for a in args)
    print(f"$ {line}", flush=True)
    r = subprocess.run([str(SIM / tool), *args], capture_output=True, text=True, timeout=180)
    out = (r.stdout + r.stderr).strip()
    print(indent(out, "  "), flush=True)
    if r.returncode and "answer the pop-up first" in out and ASKED in out:
        sh(tool, args[0], "press", "Enter")  # asked while they were doing something else
        return sh(tool, *args, expect=expect)
    if r.returncode:
        raise Failed(f"{line}: refused")
    if ASKED in out:
        out += "\n" + sh(tool, args[0], "press", "Enter")
    if expect and not re.search(expect, out):
        raise Failed(f"{line}: expected {expect!r}")
    return out


def world(*args, expect=None):
    return sh("world", *args, expect=expect)


def act(person, *args, expect=None):
    return sh("act", person, *args, expect=expect)


def under(look, heading):
    """The ref of the box on the line under a heading (a box whose label is not tied to it)."""
    m = re.search(rf"^{re.escape(heading)}\n\[(e\d+)\]", look, re.M)
    if not m:
        raise Failed(f"no box under {heading!r}")
    return m[1]


def step(what):
    print(f"\n# {what}", flush=True)


def smoke(day: dt.date):
    world("start", "--at", f"{day}T08:00", expect="8:00 AM in America/Chicago")

    step("Rosa, a leader, at home at 8 am on her iPhone, signs up")
    act("rosa", "place", "Rosa's house", expect="Rosa is at Rosa's house")
    act("rosa", "goto", "/")
    act("rosa", "click", "Me", expect="/#/me")
    act("rosa", "type", "you@example.com", "rosa.delgado@example.com")
    act("rosa", "type", "e.g. Jordan Kay", "Rosa Delgado")
    act("rosa", "type", "your password", "creek-cleanup-26")
    act("rosa", "click", "Create account", expect="Account saved")

    step("she posts a cleanup at Govalle Park this morning at 10, with a waiver")
    act("rosa", "click", "Home")
    act("rosa", "click", "New service project", expect="/#/projects/new")
    form = act("rosa", "look")
    act("rosa", "type", under(form, "Title"), "Govalle Park creek cleanup")
    act("rosa", "type", "What are you doing, and what should volunteers bring?",
        "Picking up litter along the creek and the fence line. Gloves, grabbers and bags "
        "provided. Wear closed shoes.")
    act("rosa", "type", "Where to meet", "Govalle Park, 5200 Bolm Rd, by the pavilion")
    act("rosa", "type", under(form, "Starts at"), f"{day} 10:00")
    act("rosa", "type", "Leave blank to use the standard template.",
        "I take part at my own risk, will follow the leader's safety directions, and will not "
        "pick up needles or glass by hand.")
    act("rosa", "click", "Create project", expect=r"now at /#/projects/\d+")

    step("she shares it, and texts the link to Ken")
    act("rosa", "click", "Share", expect="Link copied")
    act("rosa", "text", "ken", "Ken, we're cleaning up Govalle Park this morning at 10. "
        "Come if you can, the more the better: {paste}", expect="sent to Ken Okafor")

    step("Ken, on his Android phone at his apartment, opens the link and RSVPs, as a guest")
    act("ken", "place", "Ken's apartment", expect="Ken is at Ken's apartment")
    texts = act("ken", "texts", expect=r"Rosa Delgado")
    link = re.search(r"https?://\S+#/projects/\d+", texts)
    if not link:
        raise Failed("Rosa's text has no link to the project")
    act("ken", "goto", link[0], expect=r"/#/projects/\d+")
    act("ken", "look", expect="Govalle Park creek cleanup")
    act("ken", "click", "RSVP")
    step("the app says the name it made up for him and he puts his own")
    act("ken", "look", expect=r"# People will see you as \w+ \w+")
    act("ken", "type", "e.g. June Whitaker", "Ken Okafor")
    act("ken", "click", "Use this name")
    act("ken", "look", expect=r'button "✓ Going"')  # check-in opens at 9

    step("10 am: both at the park; Rosa holds up the event's code")
    world("advance", "2h", expect="10:00 AM")
    act("rosa", "place", "Govalle Park", expect="Rosa is at Govalle Park")
    act("ken", "place", "Govalle Park", expect="Ken is at Govalle Park")
    act("rosa", "click", "Open event", expect=r"/#/events/\d+")
    act("rosa", "click", "Manage event", expect=r"/#/events/\d+/lead")
    act("rosa", "look", expect="Ken Okafor")   # who is coming, by the name he put
    act("rosa", "scroll", "Check-in QR code")

    step("Ken taps Check in, lets the app use the camera, and points it at Rosa's phone")
    act("ken", "click", "Check in")
    act("ken", "look", expect="Point at someone's Active Impact code")
    act("ken", "scan", "rosa", expect=r"/#/c/")
    act("ken", "look", expect="I agree")

    step("he agrees to the waiver and is checked in")
    act("ken", "click", "I agree, check me in")
    act("ken", "look", expect=r'button "Check out"')

    step("he logs his work with a photo of the bags")
    act("ken", "goto", link[0])
    act("ken", "click", "Log a service")
    act("ken", "look", expect=r"page: /#/log\n(.*\n)*.*Posting to\nGovalle Park creek cleanup")
    act("ken", "click", "Add a photo", expect="photo picker is open")
    act("ken", "photo", "trash bags by a fence")
    act("ken", "look", expect=r"\[photo: three full black trash bags")
    act("ken", "type", "What did you do?", "Three bags of litter from the fence line by the creek.")
    act("ken", "click", "Post", expect="Logged to Govalle Park creek cleanup")
    act("ken", "look", expect=r"\[photo: three full black trash bags")

    # Once an event is over its page says Ended and offers no Check out (a finding for the runs to
    # rank); the check-in page a code opens still does.
    step("noon: the cleanup is over; Ken scans Rosa's code again from the app bar, checks out, "
         "and holds two tokens for two hours")
    world("advance", "2h", expect="12:00 PM")
    act("rosa", "scroll", "Check-in QR code")
    act("ken", "click", "Scan a code to check in", expect="/#/scan")
    act("ken", "scan", "rosa", expect=r"/#/c/")
    act("ken", "click", "Check out", expect=r"＋2 tokens")
    act("ken", "look", expect=r'link "🪙 2"')

def main():
    if (ROOT / "world.json").exists():
        sys.exit("smoke: a world is running. It starts a fresh one: sim/world stop first.")
    day = dt.datetime.now(ZoneInfo("America/Chicago")).date() + dt.timedelta(days=1)
    try:
        smoke(day)
    except (Failed, subprocess.TimeoutExpired) as e:
        print(f"\nSMOKE FAILED: {e}\nThe world is still up to look at (sim/act <person> look);"
              " sim/world stop when done.", file=sys.stderr)
        sys.exit(1)
    world("stop")
    print("\nsmoke: green, the check-in path end to end")


if __name__ == "__main__":
    main()
