"""A run of the simulation (sim/README.md, "A run", "Interviews", "The report", "Budget"): the
scenario, its times, texts and places, a turn's prompts and shell, the budget, the report, the
interviews and the ranked findings. A fake player stands in for claude -p and a fake model for the
interviews and the ranking; the world is real (no browser is opened). Ported from Lit's."""
import json
import os
import subprocess
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from sim import interview, people, run as S
from sim import world as W

SCENARIO = """# Two days

Rosa puts her cleanup on Active Impact.

Group text "Creek crew": rosa, ken, and about forty more. A classmate added Ken; he never came.

Day 1 is 2026-12-07, a Monday.

## Day 1
- 12:15 pm, Lorena texts rosa: here's the app {link}
- rosa: It is 8:45 pm. Rosa is on the couch at home.
- 11:30 pm, Bri texts ken: it tracks ur hours {link}
- ken: It is 11:40 pm. Ken is in bed.

## Day 2
- ken (new phone): It is 12:30 pm. Ken has a new phone. He is at Govalle Park.
- rosa: Rosa looks at her week.
"""
CARDS = {
    "rosa": "---\nname: Rosa Delgado\nemail: rosa@example.com\ndevice: iphone\nknows: june\n---\n"
            "Rosa organizes.",
    "ken": "---\nname: Ken Okafor\nemail: ken@example.com\ndevice: android\n---\nKen volunteers.",
    "june": "---\nname: June Whitaker\nemail: june@example.com\ndevice: desktop\nknows: rosa\n"
            "---\nJune reads.",
}
CHICAGO = ZoneInfo("America/Chicago")


@pytest.fixture
def files(tmp_path):
    (tmp_path / "cast").mkdir()
    for k, text in CARDS.items():
        (tmp_path / "cast" / f"{k}.md").write_text(text)
    (tmp_path / "two-days.md").write_text(SCENARIO)
    return tmp_path


def cards_in(files):
    return {k: people.card(files / "cast", k) for k in CARDS}


def local(at):
    return datetime.fromtimestamp(at, CHICAGO).strftime("%m-%d %H:%M")


# The scenario

def test_a_scenario_is_its_opening_days_events_and_texts(files):
    sc = S.scenario(files / "two-days.md")
    assert sc.name == "two-days" and sc.first.isoformat() == "2026-12-07"
    assert sc.about.startswith("Rosa puts her cleanup") and "## Day" not in sc.about
    assert sc.cast == ["rosa", "ken"]  # who plays: a text's sender and receiver are not a turn
    assert [(n, [(x.person, x.tags) if isinstance(x, S.Event) else (x.sender, x.to)
                 for x in items]) for n, items in sc.days] == [
        (1, [("Lorena", "rosa"), ("rosa", []), ("Bri", "ken"), ("ken", [])]),
        (2, [("ken", ["new phone"]), ("rosa", [])])]
    assert sc.days[0][1][0] == S.Text("12:15 pm", "Lorena", "rosa", "here's the app {link}")
    assert sc.days[0][1][1].text == "It is 8:45 pm. Rosa is on the couch at home."


def test_a_scenario_says_once_who_is_on_a_group_text(files):
    """Rosa's group text of about forty: who of the cast is on it, by key, and the rest in words,
    said once in the scenario's opening (sim/README.md, "Scenarios")."""
    sc = S.scenario(files / "two-days.md")
    assert sc.groups == {"Creek crew": people.Group("Creek crew", ("rosa", "ken"),
                                                    "about forty more")}
    assert "A classmate added Ken" in sc.about  # its words are the opening's, for the interviews
    (files / "x.md").write_text('# X\n\nGroup text "Choir": june, rosa.\n\nDay 1 is 2026-12-07.'
                                "\n\n## Day 1\n- june: It is 9 am. Hi.\n")
    assert S.scenario(files / "x.md").groups == {
        "Choir": people.Group("Choir", ("june", "rosa"), "")}


def test_a_scenario_names_its_first_day(tmp_path):
    (tmp_path / "x.md").write_text("# X\n\n## Day 1\n- ken: It is 9 am. Hi.\n")
    with pytest.raises(ValueError, match="Day 1 is"):
        S.scenario(tmp_path / "x.md")


def test_it_happens_at_its_time_on_the_persons_clock(files):
    sc = S.scenario(files / "two-days.md")
    assert local(S.instant(sc, 1, "It is 8:45 pm. Rosa rests.", "America/Chicago")) == "12-07 20:45"
    assert local(S.instant(sc, 1, "12:15 pm", "America/Chicago")) == "12-07 12:15"  # a text's
    assert local(S.instant(sc, 2, "It is 12:30 pm.", "America/New_York")) == "12-08 11:30"
    assert S.instant(sc, 2, "Rosa looks at her week.", "America/Chicago") is None  # names none
    for said, hour in (("It is 12 am.", 0), ("It is 12 pm.", 12), ("It is 9 am.", 9)):
        assert datetime.fromtimestamp(S.instant(sc, 1, said, "UTC"), ZoneInfo("UTC")).hour == hour
    assert local(S.first_time(sc, cards_in(files))) == "12-07 12:15"  # its first line's, a text


def test_a_turn_is_on_the_cards_device_unless_it_says(files):
    c = cards_in(files)
    assert S.device(c["june"], []) == "desktop"
    assert S.device(c["june"], ["phone"]) == "iphone"  # a desktop card's phone
    assert S.device(c["ken"], ["phone"]) == "android" == S.device(c["ken"], ["new phone"])
    assert S.device(c["rosa"], ["desktop"]) == "desktop"


def test_a_turn_puts_them_where_it_says(files):
    places, c = people.places(), cards_in(files)
    assert S.where("It is 9 am. Rosa is at Govalle Park, cold.", places, c["rosa"]) == "Govalle Park"
    assert S.where("At Govalle Park, most are at the creek.", places, c["rosa"]) == "Govalle Park"
    assert S.where("Rosa is on the couch at home.", places, c["rosa"]) == "Rosa's house"
    assert S.where("Ken is in bed at home.", places, c["ken"]) == "Ken's apartment"
    assert S.where("June is at home.", places, c["june"]) is None  # no house of hers
    assert S.where("9 to noon from the Govalle Park pavilion.", places, c["rosa"]) is None
    assert S.where("She left Ruiz Bakery and is at Zilker Park.", places, c["rosa"]) == "Zilker Park"


# A turn

def test_the_system_prompt_is_who_they_play_and_how(files):
    cards = cards_in(files)
    rosa = S.system_prompt(cards["rosa"], ["June Whitaker"])
    assert "Your phone is reached only through ./act" in rosa and "tap it" in rosa
    assert "./act scan" in rosa and "./act photo" in rosa and "./act install" in rosa
    assert "People you can text, by name: June Whitaker;" in rosa
    assert f"At most {S.MAX_ACTIONS} actions this turn." in rosa
    assert "DIARY:" in rosa and "NOTES:" in rosa
    ken = S.system_prompt(cards["ken"], [])
    assert "./act scan" in ken and "./act install" not in ken  # Android: no Home Screen to add to
    assert "People you can text, by name: no one in this story;" in ken
    june = S.system_prompt(cards["june"], [])
    assert "Your computer is reached" in june and "click it" in june and "./act scan" not in june
    assert "Group texts" not in june
    rosa = S.system_prompt(cards["rosa"], ["June Whitaker"],
                           ['"Creek crew" (Ken Okafor and about forty more)'])
    assert ('Group texts you are on, by name: "Creek crew" (Ken Okafor and about forty more); '
            "a text to one reaches everyone on it.") in rosa
    assert './act text "<name>" "message" text someone, or a group text you are on' in rosa


def test_the_turn_prompt_is_their_card_diary_phone_and_today(files):
    c = cards_in(files)["ken"]
    at = datetime(2026, 12, 7, 23, 40, tzinfo=CHICAGO).timestamp()
    user = S.user_prompt(c, [(at - 86400, "Signed up.")], at, S.Event("ken", [], "Ken rests."),
                         [{"kind": "text", "from": "Bri", "when": "Dec 07 11:30 PM",
                           "body": "it tracks ur hours"},
                          {"kind": "notification", "when": "Dec 07 11:35 PM", "on": "phone",
                           "body": "Rosa Delgado: is going to the cleanup"}])
    assert user.startswith("WHO YOU ARE\nKen volunteers.\nYour email address: ken@example.com\n")
    assert "Sunday, December 6, 2026, 11:40 PM: Signed up." in user
    assert '- Text from Bri (Dec 07 11:30 PM): "it tracks ur hours"' in user
    assert ('- Notification on your phone (Dec 07 11:35 PM): "Rosa Delgado: is going to the '
            'cleanup"') in user
    assert user.endswith("TODAY: Monday, December 7, 2026, 11:40 PM\nKen rests.")
    assert "(nothing yet)" in S.user_prompt(c, [], at, S.Event("ken", [], "x"), [])


def test_whom_they_can_text_is_whom_they_know_and_have_texted_with(files):
    cast = files / "cast"
    texts = [{"from": "rosa", "to": "ken"}, {"from": None, "to": "ken"},
             {"from": "june", "to": None}]
    assert S.contacts(cast, "rosa", texts) == ["June Whitaker", "Ken Okafor"]
    assert S.contacts(cast, "ken", texts) == ["Rosa Delgado"]  # Bri is no one of the cast
    assert S.contacts(cast, "june", []) == ["Rosa Delgado"]
    # a group text: its sender, to those of the cast on it
    group = {"from": "june", "to": None, "group": "Creek crew", "members": ["ken"]}
    assert S.contacts(cast, "ken", [group]) == ["June Whitaker"]
    assert S.contacts(cast, "june", [group]) == ["Rosa Delgado"]


def test_the_group_texts_a_player_is_on_are_said_by_who_else_is_on_them(files):
    groups = {"Creek crew": people.Group("Creek crew", ("rosa", "june", "ken"), "about forty more"),
              "Choir": people.Group("Choir", ("june", "rosa"), "")}
    assert S.group_texts(files / "cast", groups, "rosa") == [
        '"Creek crew" (June Whitaker, Ken Okafor and about forty more)', '"Choir" (June Whitaker)']
    assert S.group_texts(files / "cast", groups, "ken") == [
        '"Creek crew" (Rosa Delgado, June Whitaker and about forty more)']


def test_a_players_shell_runs_act_and_nothing_else(tmp_path):
    count, options = S.shell(tmp_path / "ken", "ken")
    act = (tmp_path / "ken" / "act").read_text()
    assert "sim.act ken" in act and str(count) in act and "SIM_LINE=$line" in act
    assert options[options.index("--tools") + 1] == "Bash"
    assert options[options.index("--allowedTools") + 1] == "Bash(./act:*)"
    assert options[options.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in options and "--no-session-persistence" in options
    count.write_text(str(S.MAX_ACTIONS))
    out = subprocess.run(["./act", "look"], cwd=tmp_path / "ken", capture_output=True, text=True,
                         start_new_session=True)  # as each of Claude Code's Bash calls is
    assert out.stdout.startswith("You are out of time for now")


TOOL = {"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": "t1", "input": {"command": 'for d in 5 12; do ./act type e9 "$d"; done'}}]}}
DENIED = {"type": "system", "subtype": "permission_denied", "tool_use_id": "t1",
          "message": "A variable in this command can't be checked before it runs"}  # its message a string
DONE = {"type": "result", "subtype": "success", "total_cost_usd": 0.03,
        "result": "DIARY: Posted the cleanup.\nNOTES:\n- none"}


def player(tmp_path, monkeypatch, *said, then=""):
    """A fake claude on PATH: it reads its prompt, prints each line it is given (a dict as JSON),
    then does what then says, in sh."""
    bin = tmp_path / "bin"
    bin.mkdir()
    (tmp_path / "said.jsonl").write_text("".join(
        (json.dumps(m) if isinstance(m, (dict, list)) else m) + "\n" for m in said))
    (bin / "claude").write_text(f"#!/bin/sh\ncat > /dev/null\ncat '{tmp_path / 'said.jsonl'}'\n{then}\n")
    (bin / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin}:{os.environ['PATH']}")
    monkeypatch.setattr(S, "TURN_MINUTES", 0.05)  # 3 s
    monkeypatch.setattr(S, "AFTER_EXIT_S", 1)


def a_turn(tmp_path):
    started = time.monotonic()
    turn = S.play(tmp_path / "rosa", "rosa", "system", "user", tmp_path / "raw.jsonl")
    return turn, time.monotonic() - started


def test_a_command_the_cli_refused_is_marked_and_the_turn_goes_on(tmp_path, monkeypatch):
    player(tmp_path, monkeypatch, TOOL, DENIED, "not json", [1], DONE)
    turn, _ = a_turn(tmp_path)
    assert (turn["stop"], turn["code"], turn["cost"], turn["diary"]) == (
        "success", 0, 0.03, "Posted the cleanup.")
    assert turn["steps"][0]["denied"] == DENIED["message"]
    assert S.did(turn["steps"]) == ['denied: for d in 5 12; do ./act type e9 "$d"; done']
    assert len((tmp_path / "raw.jsonl").read_text().splitlines()) == 5


@pytest.mark.parametrize("said, then, stop", [
    ([TOOL], "exit 3", "crashed"),             # claude ended with no result
    ([TOOL], "sleep 60", "cut off"),           # it never ends
    ([TOOL], "sleep 60 &", "crashed"),         # it ended, but left the pipe held open
    ([TOOL, DONE], "sleep 60 &", "success"),
])
def test_a_turn_always_ends_and_says_how(tmp_path, monkeypatch, said, then, stop):
    player(tmp_path, monkeypatch, *said, then=then)
    turn, took = a_turn(tmp_path)
    assert turn["stop"] == stop and took < 15
    assert turn["steps"][0]["cmd"].startswith("for d in")
    S.transcript(tmp_path / "t.md", "Day 1, Rosa", "system", "user", turn)
    assert (f"(the turn ended: {stop}" in (tmp_path / "t.md").read_text()) == (stop != "success")



def test_no_line_a_player_runs_is_moved_to_the_background(tmp_path, monkeypatch):
    """Run 3's June and Ken waited out the cleanup, `./act wait 60; ./act wait 55`: the line ran
    past the CLI's 120 s for a Bash call, it moved the line to the background, and they checked
    out at 9:22 and 10:45, sure it was nearly noon. A player's line may run as long as its turn,
    and the CLI backgrounds nothing."""
    player(tmp_path, monkeypatch, DONE, then=f"env > '{tmp_path / 'env'}'")
    a_turn(tmp_path)
    env = dict(x.split("=", 1) for x in (tmp_path / "env").read_text().splitlines() if "=" in x)
    turn = str(int(S.TURN_MINUTES * 60 * 1000))
    assert env["BASH_DEFAULT_TIMEOUT_MS"] == env["BASH_MAX_TIMEOUT_MS"] == turn
    assert env["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] == "1"

def test_a_turns_diary_and_notes():
    assert S.parts("DIARY: A long day.\nNOTES:\n- [/: RSVP] nothing happened") == (
        "A long day.", "- [/: RSVP] nothing happened")
    assert S.parts("I gave up.") == ("(no diary)", "none")


def test_what_they_did_names_each_ref_by_the_screen_that_showed_it():
    steps = [{"cmd": "./act look"}, {"out": 'page: /\n[e3] button "RSVP"\n[e4] link "Catalog"'},
             {"cmd": "./act click e3 && ./act type e9 \"hi\"; ./act look"}]
    assert S.did(steps) == ["look", 'click button "RSVP"', 'type e9 "hi"', "look"]


def test_a_turn_fits_only_with_the_interviews_and_the_margin():
    room = S.BUDGET - S.TURN_USD - 4 * interview.INTERVIEW_USD - S.RANK_USD - S.MARGIN
    assert S.fits(room, 4) and not S.fits(room + 0.01, 4)


def test_the_side_log_groups_its_problems_and_nothing_else(tmp_path):
    lines = [{"kind": "act", "person": "ken", "cmd": "look"},
             {"kind": "text", "person": "rosa", "to": "ken", "body": "hi"},
             {"kind": "http", "person": "ken", "status": 409, "method": "POST",
              "url": "http://127.0.0.1:5/api/checkin/Ab_3x/agree", "body": "already"},
             {"kind": "http", "person": "june", "status": 409, "method": "POST",
              "url": "http://127.0.0.1:5/api/checkin/Zz-9q/agree", "body": "already"},
             {"kind": "http", "person": "ken", "status": 404, "method": "GET",
              "url": "http://127.0.0.1:5/api/events/12/roster"},
             {"kind": "push-lost", "person": "june", "why": "no service worker"}]
    (tmp_path / "log.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    groups = S.side_log(tmp_path)
    assert [(g["kind"], g["what"], g["n"]) for g in groups] == [
        ("http", "409 POST /api/checkin/:code/agree", 2),
        ("http", "404 GET /api/events/:id/roster", 1),
        ("push-lost", "no service worker", 1)]
    assert dict(groups[0]["who"]) == {"ken": 1, "june": 1}


def test_the_ranking_knows_the_apps_design():
    rank = " ".join(S.RANK.split())
    assert "an hour of service is one token for everyone" in rank
    assert "an iPhone gets notifications only once the app is added to its Home Screen" in rank
    assert '"(the design)"' in rank


# Interviews

def said_in_interview(verdicts):
    return "\n".join(f"## {n}\nANSWER: Answer {n}.\nASSUMED: \"a line\"\nVERDICT: {v} - why {n}"
                     for n, v in enumerate(verdicts, 1))


def test_an_interviews_answers():
    got = interview.answers(said_in_interview(["holds", "wrong", "not foreseen", "Holds"]))
    assert [a["verdict"] for a in got] == ["holds", "wrong", "not foreseen", "holds"]
    assert got[1] == {"answer": "Answer 2.", "assumed": '"a line"', "verdict": "wrong",
                      "why": "why 2"}
    assert interview.answers("## 1\nANSWER: only one") is None


# A run

class Fakes:
    """The player and the model. Rosa's first turn texts Ken; each turn costs `cost`; the model
    answers interviews and the ranking."""
    def __init__(self, world, cost=0.05):
        self.world, self.cost, self.turns, self.asked = world, cost, [], []

    def play(self, home, person, system, user, raw):
        self.turns.append((person, system, user, self.world.clock(),
                           self.world.people.where.get(person)))
        raw.write_text("")
        if person == "rosa" and len(self.turns) == 1:
            self.world.call(self.world.people.send("rosa", "Rosa Delgado", "ken",
                                                   "Cleanup Saturday 9am!"))
        return {"code": 0, "stop": "success", "steps": [{"cmd": "./act look"}],
                "minutes": 0.1, "cost": self.cost, "actions": 1,
                "diary": f"{person} wrote.", "notes": f"- [/: RSVP] {person} was stuck"}

    def ask(self, system, user, cap, cwd):
        self.asked.append(system)
        if system.startswith("You review"):
            return "1. **Stuck on RSVP.** Ken, d01-2.", 0.02
        return said_in_interview(["holds", "wrong", "not foreseen", "holds"]), 0.01


@pytest.fixture
def world(files, monkeypatch):
    monkeypatch.setattr("sim.act.ROOT", files)
    sc = S.scenario(files / "two-days.md")
    w = W.World(files, files / "cast", start=S.first_time(sc, cards_in(files))).start()
    yield w
    w.stop()
    W.drop_db(w.db)


def a_run(files, world, fakes, name="two-days", **kw):
    return S.run(S.scenario(files / f"{name}.md"), world, cards_in(files),
                 **{"play": fakes.play, "ask": fakes.ask, **kw})


def test_a_run_plays_each_event_at_its_time_where_it_says(files, world):
    fakes = Fakes(world)
    out = a_run(files, world, fakes)
    assert [t[0] for t in fakes.turns] == ["rosa", "ken", "ken", "rosa"]
    at = [local(t[3]) for t in fakes.turns]
    assert at[:3] == ["12-07 20:45", "12-07 23:40", "12-08 12:30"]
    assert at[3] >= at[2]  # names no time: whenever the world is
    assert [t[4] for t in fakes.turns] == ["Rosa's house", None, "Govalle Park", None]
    assert [t["place"] for t in out["turns"]] == ["Rosa's house", None, "Govalle Park", None]
    rosa, ken = fakes.turns[0][2], fakes.turns[1][2]
    assert f'Text from Lorena (Dec 07 12:15 PM): "here\'s the app {world.base}/"' in rosa
    assert ken.index("Text from Rosa Delgado (Dec 07 8:45 PM)") < ken.index(
        f'Text from Bri (Dec 07 11:30 PM): "it tracks ur hours {world.base}/"')  # oldest first
    assert "Text from" not in fakes.turns[2][2]  # told once
    assert "Monday, December 7, 2026, 11:40 PM: ken wrote." in fakes.turns[2][2]  # the diary
    assert "People you can text, by name: June Whitaker;" in fakes.turns[0][1]
    assert "People you can text, by name: Rosa Delgado;" in fakes.turns[1][1]  # she texted him
    assert "People you can text, by name: June Whitaker, Ken Okafor;" in fakes.turns[3][1]
    log = [json.loads(x) for x in (world.dir / "log.jsonl").read_text().splitlines()]
    assert {"person": "ken", "kind": "new-phone"}.items() <= next(
        x for x in log if x["kind"] == "new-phone").items()
    assert len(out["turns"]) == 4 and not out.get("ended")


def test_a_group_text_the_scenario_names_reaches_those_of_the_cast_on_it(files, world):
    """Run 3's Rosa could send her link to one person at a time, where her group text of about
    forty takes it to all of them in one tap, and every run ranked that against the app. The
    run's world has the scenario's group texts: a text into one reaches those of the cast on it,
    told as from the group, the rest outside the cast are in the side log, and each player is
    told the group texts they are on."""
    fakes = Fakes(world)

    def play(home, person, system, user, raw):
        if person == "rosa" and not fakes.turns:
            assert world.call(world.people.send("rosa", "Rosa Delgado", "Creek crew",
                                                "Saturday 9-12! - Rosa")) == \
                'sent to the group "Creek crew"'
        return fakes.play(home, person, system, user, raw)
    a_run(files, world, fakes, play=play)
    rosa, ken = fakes.turns[0], fakes.turns[1]
    assert 'Group texts you are on, by name: "Creek crew" (Ken Okafor and about forty more)' \
        in rosa[1]
    assert 'Group texts you are on, by name: "Creek crew" (Rosa Delgado and about forty more)' \
        in ken[1]
    assert 'Text from Rosa Delgado in "Creek crew" (Dec 07 8:45 PM): "Saturday 9-12! - Rosa"' \
        in ken[2]
    assert "Saturday 9-12" not in fakes.turns[3][2]  # Rosa's own, not told back to her
    assert not [m for m in world.inbox("june") if "Saturday" in m["body"]]  # not on it
    log = [json.loads(x) for x in (world.dir / "log.jsonl").read_text().splitlines()]
    sent = next(x for x in log if x["kind"] == "text" and x["to"] == "Creek crew")
    assert (sent["person"], sent["cast"], sent["outside"]) == ("rosa", ["ken"], "about forty more")


def test_a_world_by_hand_has_a_scenarios_group_texts(capsys):
    """sim/world start --scenario <name>: a world by hand with the group texts that scenario
    names, as a run's has. Second Saturday's is Rosa's, about forty, June on it; Ken, the
    stranger of the cast, finds the cleanup himself."""
    crew = W.groups("second-saturday")["Boggy Creek Cleanup"]
    assert crew.members == ("rosa", "june") and crew.rest == "about forty more"
    assert W.groups(None) == {}
    assert W.main(["start", "--scenario", "no-such"]) == 2
    assert "no scenario no-such" in capsys.readouterr().err


def test_only_the_days_asked_for_are_played_and_their_texts_sent(files, world):
    fakes = Fakes(world)
    a_run(files, world, fakes, days={2})
    assert [t[0] for t in fakes.turns] == ["ken", "rosa"]
    assert "Text from" not in fakes.turns[0][2] and "Text from" not in fakes.turns[1][2]


def test_a_run_reports_ranks_and_interviews(files, world):
    fakes = Fakes(world)
    a_run(files, world, fakes)
    report = (world.dir / "report.md").read_text()
    assert report.startswith("# two-days: days 1 to 2\n\n4 turns,")
    assert ("Cost $0.24 of the $5.00 budget: players $0.20 (sonnet), interviews $0.02, the "
            "ranking $0.02.") in report  # 4 turns, 2 interviews, the ranking
    findings = report.index("## Findings\n\n1. **Stuck on RSVP.**")
    assert findings < report.index("## Interviews") < report.index("## Day 1, Monday")
    assert "### Assumed wrong\n\n- **Rosa Delgado**, what did you expect" in report
    assert "### Rosa Delgado: It is 8:45 pm. Rosa is on the couch at home." in report
    assert ", on an iPhone, at Rosa's house. [Transcript](turns/d01-1-rosa.md)" in report
    assert ", on an Android phone. [Transcript](turns/d01-2-ken.md)" in report
    assert "On the phone: Text from Rosa Delgado" in report
    assert "**Diary.** ken wrote." in report and "Nothing went wrong underneath." in report
    interviews = (world.dir / "interviews.md").read_text()
    assert interviews.index("## Assumed wrong") < interviews.index("## Not foreseen") \
        < interviews.index("## Rosa Delgado")
    assert "Active Impact" in fakes.asked[0]
    turn = json.loads((world.dir / "turns" / "d01-2-ken.json").read_text())
    assert turn["did"] == ["look"] and turn["inbox"][0].startswith("Text from Rosa Delgado")
    assert (world.dir / "turns" / "d01-2-ken.md").read_text().startswith("# Day 1, Ken Okafor")
    assert json.loads((world.dir / "run.json").read_text())["costs"]["total"] == pytest.approx(0.24)


def test_an_event_can_put_them_on_their_other_device(files, world):
    """"- june (phone): ..." (sim/README.md, "Scenarios"): that turn is on her phone, an iPhone
    as her card is a desktop, the next on the card's device again, and the report says which."""
    (files / "park.md").write_text("# Park\n\nJune.\n\nDay 1 is 2026-12-07.\n\n## Day 1\n"
                                   "- june (phone): It is 8:50 pm. June is at Govalle Park.\n"
                                   "- june: It is 9:00 pm. June is at her desk.\n")
    fakes, used = Fakes(world), []
    world.use = lambda person, device: used.append((person, device))
    out = a_run(files, world, fakes, name="park")
    assert used == [("june", "iphone"), ("june", "desktop")]
    assert "Your phone is reached" in fakes.turns[0][1] and "./act install" in fakes.turns[0][1]
    assert "Your computer is reached" in fakes.turns[1][1]
    assert [t["device"] for t in out["turns"]] == ["iphone", "desktop"]
    report = (world.dir / "report.md").read_text()
    assert ", on an iPhone, at Govalle Park. [Transcript](turns/d01-1-june.md)" in report
    assert ", at a computer. [Transcript](turns/d01-2-june.md)" in report


def test_each_turn_ends_with_a_shot_of_their_screen(files, world):
    shots = []
    world.shoot = lambda person, file: shots.append((person, file)) or person == "rosa"
    out = a_run(files, world, Fakes(world))
    assert shots[0] == ("rosa", world.dir / "shots" / "d01-1-rosa.png")
    assert [t.get("shot") for t in out["turns"]] == [
        "shots/d01-1-rosa.png", None, None, "shots/d02-2-rosa.png"]
    report = (world.dir / "report.md").read_text()
    assert "[Transcript](turns/d01-1-rosa.md), [the screen at its end](shots/d01-1-rosa.png)" \
        in report
    assert "[Transcript](turns/d01-2-ken.md)\n" in report


def test_the_budget_ends_the_turns_before_the_interviews(files, world, monkeypatch):
    monkeypatch.setattr(S, "BUDGET", 1.8)
    fakes = Fakes(world, cost=0.6)
    out = a_run(files, world, fakes)
    assert len(fakes.turns) == 1  # $0.60 spent: another $0.40 turn, two $0.10 interviews,
    # the ranking's $0.20 and the $0.50 margin would pass $1.80
    assert out["ended"].startswith("before Day 1, Ken Okafor: $0.60 spent")
    assert "**Ended early:** before Day 1, Ken Okafor" in (world.dir / "report.md").read_text()
    assert (world.dir / "interviews.md").exists()
    assert S.costs(out)["total"] <= 1.8


def test_a_line_whose_time_comes_in_a_turn_starts_alongside_it(files, world):
    """Rosa holds up the code and is still at it when Ken arrives: his turn starts beside hers,
    as people live at once, and the report says so. Ken's next turn waits for his last."""
    (files / "park.md").write_text("# Park\n\nRosa and Ken.\n\nDay 1 is 2026-12-07.\n\n## Day 1\n"
                                   "- rosa: It is 12:15 pm. Rosa holds up the code.\n"
                                   "- ken: It is 12:15 pm. Ken comes up from the bus.\n"
                                   "- ken: It is 12:15 pm. Ken is done.\n")
    fakes, arrived, said = Fakes(world), threading.Event(), []

    def play(home, person, system, user, raw):
        said.append(f"{person} starts")
        if person == "rosa":
            assert arrived.wait(10), "Ken never came while Rosa held up the code"
        else:
            arrived.set()
            time.sleep(0.2)
        said.append(f"{person} ends")
        return fakes.play(home, person, system, user, raw)
    out = a_run(files, world, fakes, name="park", play=play)
    assert said.index("ken starts") < said.index("rosa ends")
    assert [x for x in said if x.startswith("ken")] == ["ken starts", "ken ends"] * 2
    assert [(t["tag"], t["alongside"]) for t in out["turns"]] == [
        ("d01-1-rosa", []), ("d01-2-ken", ["Rosa Delgado"]), ("d01-3-ken", ["Rosa Delgado"])]
    assert ", alongside Rosa Delgado. [Transcript](turns/d01-2-ken.md)" in (
        world.dir / "report.md").read_text()


def test_while_every_turn_going_waits_time_passes_to_the_next_line(files, world):
    """Run 2's Rosa, set up at 8:35 for people coming at a quarter to nine, ended her turn before
    anyone came: the clock ran on in real seconds, a quarter hour off. While every turn going sits
    waiting (./act wait), the world's time passes at once, as a discrete-event clock moves to the
    next event: to the next line, which starts alongside, or to the end of the shortest wait."""
    (files / "park.md").write_text("# Park\n\nRosa, Ken and June.\n\nDay 1 is 2026-12-07.\n\n"
                                   "## Day 1\n- rosa: It is 12:35 pm. Rosa holds up the code.\n"
                                   "- ken: It is 12:50 pm. Ken comes up from the bus.\n"
                                   "- june: It is 3:00 pm. June is at her desk.\n")
    fakes, arrived, starts, ends = Fakes(world), threading.Event(), [], []

    def play(home, person, system, user, raw):
        starts.append(local(world.clock()))
        if person == "rosa":
            world.people.waiting["rosa"] = world.clock() + 20 * 60  # ./act wait 20
            assert arrived.wait(10), "Ken never came while Rosa waited"
            until = world.clock() + 10 * 60  # Ken is done: she waits 10 more, and no one comes
            world.people.waiting["rosa"] = until
            for _ in range(100):
                if world.clock() >= until:
                    break
                time.sleep(0.1)
            ends.append(world.clock())
            del world.people.waiting["rosa"]
        elif person == "ken":
            arrived.set()
        return fakes.play(home, person, system, user, raw)
    out = a_run(files, world, fakes, name="park", play=play)
    assert starts == ["12-07 12:35", "12-07 12:50", "12-07 15:00"]
    assert local(ends[0]) == "12-07 13:00"  # her ten minutes, not June's 3:00
    assert [(t["tag"], t["alongside"]) for t in out["turns"]] == [
        ("d01-1-rosa", []), ("d01-2-ken", ["Rosa Delgado"]), ("d01-3-june", [])]


def test_a_turns_waits_end_at_the_persons_own_next_line(files, world):
    """Run 3's June, checked in at 8:50, waited out the morning in that turn, and Ken, at 9:21,
    did the same: each lived the time the scenario gives their next line (June leaving at 10:45,
    Ken at noon). A turn goes on to the person's own next line at most: a wait ends there, the
    clock moved on to it while every turn going waits, and that line starts once the turn is
    over."""
    (files / "park.md").write_text("# Park\n\nRosa and Ken.\n\nDay 1 is 2026-12-07.\n\n"
                                   "## Day 1\n- rosa: It is 12:35 pm. Rosa holds up the code.\n"
                                   "- ken: It is 12:50 pm. Ken comes up from the bus.\n"
                                   "- rosa: It is 1:30 pm. Rosa packs up.\n")
    fakes, told, starts, ends = Fakes(world), [], [], []

    def play(home, person, system, user, raw):
        last = world.people.ends.get(person)
        told.append((person, last and local(last)))
        starts.append(local(world.clock()))
        if len(told) == 1:  # ./act wait 60, at 12:35: till 1:30, where her next line is
            until = min(world.clock() + 60 * 60, last)
            world.people.waiting["rosa"] = until
            for _ in range(100):
                if world.clock() >= until:
                    break
                time.sleep(0.1)
            ends.append(world.clock())
            del world.people.waiting["rosa"]
        return fakes.play(home, person, system, user, raw)
    a_run(files, world, fakes, name="park", play=play)
    assert told == [("rosa", "12-07 13:30"), ("ken", None), ("rosa", None)]
    assert local(ends[0]) == "12-07 13:30"
    assert starts == ["12-07 12:35", "12-07 12:50", "12-07 13:30"]
