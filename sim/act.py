"""The shell's side of a world: sim/act <person> <command> [args] sends the command to the running
world (sim/world.py) over the loopback socket /shared/impact/sim/world.json names, and prints what
the person sees. Standard library only, so each of a player's many actions starts fast.

SIM_LINE names the command line it runs on (a player's shell sets it): after a refusal the rest of
that line is refused too. By hand also use phone|desktop, shot [name] and place [name], as a run's
turn does them (sim/README.md, "A person")."""
import json
import os
import socket
import sys
from pathlib import Path

ROOT = Path("/shared/impact/sim")
COMMANDS = ("look, wait, goto, click, type, press, scroll, back, scan, photo, text, texts, "
            "notifications, tap, install")
BY_HAND = ("use", "shot", "place")  # what a run does for a turn, from the shell


def state(root=None):
    try:
        return json.loads(((root or ROOT) / "world.json").read_text())
    except FileNotFoundError:
        return None


def request(op, root=None, **body) -> dict:
    w = state(root)
    if w is None:
        return {"ok": False, "error": "no world running: sim/world start"}
    try:
        with socket.create_connection(tuple(w["control"]), timeout=600) as s:
            s.sendall(json.dumps({"op": op, **body}).encode() + b"\n")
            data = b"".join(iter(lambda: s.recv(1 << 16), b""))
        return json.loads(data)
    except (OSError, json.JSONDecodeError):
        return {"ok": False, "error": "the world is not answering: sim/world status"}


def said(reply) -> int:
    if reply["ok"]:
        print(reply["out"])
        return 0
    print(reply["error"], file=sys.stderr)
    return 1


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2:
        print(f"usage: sim/act <person> <{COMMANDS.replace(', ', '|')}> [args]\n"
              "       sim/act <person> use phone|desktop | shot [name] | place [name]",
              file=sys.stderr)
        return 2
    if argv[1] in BY_HAND:
        return said(request(argv[1], person=argv[0], args=argv[2:]))
    return said(request("act", person=argv[0], args=argv[1:],
                        line=os.environ.get("SIM_LINE") or None))


if __name__ == "__main__":
    sys.exit(main())
