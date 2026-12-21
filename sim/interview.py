"""Interview the players after a run (sim/README.md, "Interviews"): the end of every sim/run, or
`.venv/bin/python -m sim.interview <run folder>` for an earlier one.

Each player, in role, is asked how they would really use Active Impact, answering from their own
weeks (each turn's event, what they did, their diary and notes, read from the run's
turns/<tag>.json), then, out of character, sets each answer beside what their card and the
scenario's opening assumed of them. One claude -p per player, no tools, at once. The answers are
interviews.md, the assumed wrong and the not foreseen first. Ported from Lit's sim/interview.py."""
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MODEL = "sonnet"  # plays the people (sim/run.py) and answers here
INTERVIEW_USD = 0.10  # each interview's cap
ABOUT = ("an app that brings together service projects and the people who volunteer for them: "
         "projects with events at a time and a place, check-in by QR code and a waiver, an hour "
         "of service one impact token, and a catalog of offers paid in tokens and of needs")
QUESTIONS = [
    "Week to week, what would you really do with Active Impact? When would you open it, and for "
    "what?",
    "What did you expect to find in it and did not?",
    "What in it would you never touch?",
    "What would make you stop using it?",
]
DASHES = {0x2013: "-", 0x2014: "-"}  # written as plain hyphens (the project's style)
# nothing of this box's own: no settings, no MCP servers, no slash commands, no session kept
BARE = ("--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
        "--no-session-persistence")


def claude(system: str, options, cap: float) -> list[str]:
    """claude -p as MODEL with this system prompt and options, capped at `cap` USD (sim/run.py's
    turns too)."""
    return ["claude", "-p", "--model", MODEL, "--system-prompt", system, *options,
            "--max-budget-usd", f"{cap}"]


def ask(system: str, user: str, cap: float, cwd: Path) -> tuple[str, float]:
    """One answer from the model with no tools, capped at `cap` USD: (text, cost)."""
    out = subprocess.run(
        [*claude(system, ["--tools", "", *BARE], cap), "--output-format", "json"],
        input=user, capture_output=True, text=True, cwd=cwd, timeout=600)
    try:
        r = json.loads(out.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"claude exited {out.returncode}: {(out.stderr or out.stdout)[-500:]}")
    if r.get("is_error") or not r.get("result"):
        raise RuntimeError(f"claude: {str(r.get('result') or r.get('subtype'))[:500]}")
    return r["result"], r.get("total_cost_usd") or 0


def players(dir: Path) -> list[dict]:
    """Each player's turns, in order, from the run's turns/<tag>.json."""
    by = {}
    for f in sorted((dir / "turns").glob("d*.json")):
        t = json.loads(f.read_text())
        by.setdefault(t["person"], []).append(t)
    return [{"person": k, "name": v[0]["name"], "card": v[0]["card"], "turns": v}
            for k, v in by.items()]


def prompts(p: dict, about: str) -> tuple[str, str]:
    system = f"""You are {p['name']}. Over the last weeks you started with Active Impact, {ABOUT}; you lived those weeks, and they are below. Someone who makes the app is interviewing you about how you would really use it, not how you are supposed to. Answer as yourself, in your own voice, from what you actually did and felt: plainly, honestly, not to please them. What you never did or never needed, say so. Never make up people, jobs or facts beyond your weeks.

Then, out of character, set each answer beside what the people who wrote you assumed: your card (WHO YOU ARE) and the scenario's opening. Quote the line that bears on it, and say whether your weeks bore it out.

Reply with exactly this for each question, in order, and nothing else:
## <the question's number>
ANSWER: in your own voice, 1 to 4 sentences.
ASSUMED: the line of the card or scenario that bears on this answer, quoted, or "nothing".
VERDICT: holds, wrong, or not foreseen, then " - " and why in one short line. Holds: the card or scenario foresaw this answer. Wrong: your weeks went against what they assumed. Not foreseen: they did not foresee it, even if it fits who you are; a loosely related line is not foresight."""
    weeks = "\n\n".join(
        f"{t['date']}: {t['event']}\n"
        + (f"On your phone: {' / '.join(t['inbox'])}\n" if t["inbox"] else "")
        + f"What you did: {'; '.join(t['did']) or 'nothing in the app'}\nYour diary: {t['diary']}\n"
        f"What you noted for the makers: {' '.join(t['notes'].splitlines())}" for t in p["turns"])
    user = (f"WHO YOU ARE (your card)\n{p['card']}\n\nTHE SCENARIO'S OPENING\n{about or '(none)'}"
            f"\n\nYOUR WEEKS\n{weeks}\n\nTHE QUESTIONS\n"
            + "\n".join(f"{n}. {q}" for n, q in enumerate(QUESTIONS, 1)))
    return system, user


def answers(said: str) -> list[dict] | None:
    """Each question's answer, assumption and verdict; None if any is missing."""
    parts, got = re.split(r"^##\s*(\d+)\.?\s*$", said, flags=re.M), {}
    for n, body in zip(parts[1::2], parts[2::2]):
        def field(k):
            m = re.search(rf"{k}:\s*(.*?)(?=\n(?:ANSWER|ASSUMED|VERDICT):|\Z)", body, re.S)
            return m[1].strip() if m else ""
        verdict = field("VERDICT")
        kind = re.match(r"\W*(holds|wrong|not foreseen)", verdict, re.I)
        got[int(n)] = {"answer": field("ANSWER"), "assumed": field("ASSUMED"),
                       "verdict": kind[1].lower() if kind else "?",
                       "why": re.sub(r"^\W*(holds|wrong|not foreseen)\W*", "", verdict, flags=re.I)}
    out = [got.get(n) for n in range(1, len(QUESTIONS) + 1)]
    return out if all(a and a["answer"] for a in out) else None


def interviews(dir: Path, about: str, ask=ask) -> dict:
    """Interviews every player of the run in dir, at once; writes interviews.md. Returns its
    cost, the summary (the assumed wrong and the not foreseen) as Markdown lines, and who
    failed."""
    ps = players(dir)

    def one(p):
        try:
            said, cost = ask(*prompts(p, about), INTERVIEW_USD, dir)
            return {"p": p, "said": said, "cost": cost, "got": answers(said)}
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            return {"p": p, "error": str(e), "cost": 0}
    with ThreadPoolExecutor(max(len(ps), 1)) as pool:
        results = list(pool.map(one, ps))
    found = [(r["p"]["name"], QUESTIONS[i], a) for r in results for i, a in
             enumerate(r.get("got") or [])]
    summary = []
    for head, kind in (("Assumed wrong", "wrong"), ("Not foreseen", "not foreseen")):
        items = [f"- **{name}**, {q.split('?')[0].lower()}: {a['why']}" for name, q, a in found
                 if a["verdict"] == kind]
        summary += [f"### {head}", "", *(items or ["None."]), ""]
    cost = sum(r["cost"] for r in results)
    out = [f"# Interviews: {dir.name}", "", f"{len(ps)} players, ${cost:.2f} ({MODEL}). Each "
           "answered in role from their own weeks, then set the answer beside their card and the "
           "scenario.", "", *[x.replace("### ", "## ") for x in summary]]
    for r in results:
        out += [f"## {r['p']['name']}", ""]
        if "error" in r:
            out += [f"The interview failed: {r['error']}", ""]
        elif not r["got"]:
            out += [r["said"].strip(), ""]
        else:
            for q, a in zip(QUESTIONS, r["got"]):
                out += [f"### {q}", "", a["answer"], "",
                        f"*Assumed:* {a['assumed']}. **{a['verdict']}**"
                        + (f": {a['why']}" if a["why"] else ""), ""]
    (dir / "interviews.md").write_text("\n".join(out).translate(DASHES))
    return {"cost": cost, "summary": summary,
            "failed": [r["p"]["name"] for r in results if "error" in r]}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or not (Path(argv[0]) / "turns").is_dir():
        print("usage: python -m sim.interview <run folder>", file=sys.stderr)
        return 2
    dir = Path(argv[0]).resolve()
    about = json.loads((dir / "run.json").read_text())["about"]
    done = interviews(dir, about)
    print(f"interviews: {dir / 'interviews.md'}, ${done['cost']:.2f}"
          + (f"; failed: {', '.join(done['failed'])}" if done["failed"] else ""))
    return 1 if done["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
