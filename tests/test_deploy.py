"""deploy.sh ships nothing between 09:50 and 10:15 UTC, as the box may reboot itself at 10:00 (Lit's
deploy/RUNBOOK.md, "The box"; docs/design/DEPLOYMENT.md, "Deploy"). A fake date gives the time, and
a fake git and ssh say whether it went on to ship; the script is the real one."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _deploy(tmp: Path, now: str):
    b = tmp / "bin"
    b.mkdir(parents=True)
    for name, body in {"date": f'echo {now}\n', "git": 'echo git >> "$CALLS"; exit 1\n',
                       "ssh": 'echo ssh >> "$CALLS"; exit 1\n'}.items():
        (b / name).write_text("#!/bin/sh\n" + body)
        (b / name).chmod(0o755)
    calls = tmp / "calls"
    calls.touch()
    r = subprocess.run(["bash", str(ROOT / "deploy.sh")], capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}", "CALLS": str(calls)})
    return r, calls.read_text().split()


def test_ships_nothing_from_0950_to_1015_utc(tmp_path):
    for now in ("0950", "1000", "1014"):
        r, calls = _deploy(tmp_path / now, now)
        assert r.returncode == 1, (now, r.stdout, r.stderr)
        assert "10:00 UTC" in r.stdout + r.stderr, (now, r.stdout, r.stderr)
        assert calls == [], (now, calls)


def test_ships_outside_that_window(tmp_path):
    for now in ("0949", "1015", "2300"):
        r, calls = _deploy(tmp_path / now, now)
        assert calls[:1] == ["git"], (now, calls, r.stdout, r.stderr)
