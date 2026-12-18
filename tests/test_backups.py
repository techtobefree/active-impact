"""The box's backups (docs/design/DEPLOYMENT.md, "Backups"): scripts/backup.sh, which the backup
service runs each day and deploy.sh before each ship, keeps the newest 30 of each kind, the daily
ones and the deploy's, counted apart, and never another file, and a failed dump leaves no half file
and removes none; scripts/pull-backups.sh brings home those of the box's not yet here, whole or not
at all, keeps the newest 30 of each kind here the same way, and says in a loud line when the box's
newest daily backup is over 26 hours old. A fake pg_dump and a fake ssh stand in for the
database and the box; the scripts are the real ones."""
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUP = ROOT / "scripts" / "backup.sh"
PULL = ROOT / "scripts" / "pull-backups.sh"
NAME = re.compile(r"\d{8}-\d{6}(-daily)?\.sql\.gz")
# never a backup's name, though some look close; old-dated, so a rotation by date alone would take them
JUNK = ["pre-0009-2026-08-01-015325.sql", "20200101-000000.sql.gz.part", "20200101-000000.sql",
        "20200101-000000-weekly.sql.gz", "20200101-000000.sql.gz.bak", "notes.txt"]


def _name(hours_ago: float, daily: bool = False) -> str:
    t = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return t.strftime("%Y%m%d-%H%M%S") + ("-daily" if daily else "") + ".sql.gz"


def _fill(d: Path, names) -> None:
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / n).write_text(n)


def _backups(d: Path) -> list[str]:
    return sorted(n for n in os.listdir(d) if NAME.fullmatch(n))


def _bin(tmp: Path, name: str, body: str) -> Path:
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    (b / name).write_text("#!/bin/sh\n" + body)
    (b / name).chmod(0o755)
    return b


# ---- scripts/backup.sh, on the box --------------------------------------------------------------

# pg_dump as the script calls it (-Z 6 -f <file>): writes a part, then the rest unless FAIL is set
PG_DUMP = """while [ $# -gt 0 ]; do [ "$1" = -f ] && { f=$2; shift; }; shift; done
printf 'half a dump' > "$f"
[ -z "$FAIL" ] || { echo "pg_dump: connection lost" >&2; exit 1; }
printf ', the rest' >> "$f"
"""


def _backup(tmp: Path, d: Path, *args: str, fail: bool = False):
    env = {**os.environ, "PATH": f"{_bin(tmp, 'pg_dump', PG_DUMP)}:{os.environ['PATH']}",
           "FAIL": "1" if fail else ""}
    return subprocess.run(["sh", str(BACKUP), *args], cwd=d, env=env, capture_output=True, text=True)


def _dailies(n: int, after: float = 1) -> list[str]:
    """n of the loop's, a day apart, the newest `after` hours ago."""
    return [_name(after + 24 * k, daily=True) for k in range(n)]


def _deploys(n: int, after: float = 0.5, apart: float = 1) -> list[str]:
    """n of the deploy's, `apart` hours apart, the newest `after` hours ago."""
    return [_name(after + apart * k) for k in range(n)]


def test_a_daily_backup_keeps_the_newest_30_dailies_and_no_other_file_goes(tmp_path):
    d, dailies, deploys = tmp_path / "backups", _dailies(34), _deploys(34)
    _fill(d, dailies + deploys + JUNK)
    r = _backup(tmp_path, d, "daily")
    assert r.returncode == 0, r.stderr
    made = r.stdout.strip()
    assert re.fullmatch(r"\d{8}-\d{6}-daily\.sql\.gz", made)
    assert (d / made).read_text() == "half a dump, the rest"
    # the new one and the 29 newest dailies before it, beside the 30 newest deploy's, counted apart
    assert _backups(d) == sorted([made] + sorted(dailies)[-29:] + sorted(deploys)[-30:])
    assert all((d / j).exists() for j in JUNK)


def test_thirty_five_deploy_backups_after_thirty_dailies_leave_all_thirty_dailies(tmp_path):
    d, dailies, deploys = tmp_path / "backups", _dailies(30, after=40), _deploys(34)
    _fill(d, dailies + deploys + JUNK)
    r = _backup(tmp_path, d)  # the 35th deploy's
    assert r.returncode == 0, r.stderr
    made = r.stdout.strip()
    assert re.fullmatch(r"\d{8}-\d{6}\.sql\.gz", made)
    assert _backups(d) == sorted(dailies + [made] + sorted(deploys)[-29:])
    assert all((d / j).exists() for j in JUNK)


def test_a_failed_dump_leaves_no_half_file_and_removes_none(tmp_path):
    d, old = tmp_path / "backups", _dailies(34) + _deploys(34)
    _fill(d, old + JUNK)
    r = _backup(tmp_path, d, "daily", fail=True)
    assert r.returncode != 0
    assert "connection lost" in r.stderr
    assert sorted(os.listdir(d)) == sorted(old + JUNK)  # nothing new, not a part, and all 68 kept


def test_a_backup_is_its_owners_alone_to_read(tmp_path):
    """A backup holds every secret the app keeps (the VAPID private key, each session's token,
    each password's hash), so only the user who made it reads it: on the box that is root, not
    every account there."""
    d = tmp_path / "backups"
    d.mkdir()
    r = _backup(tmp_path, d, "daily")
    assert r.returncode == 0, r.stderr
    assert (d / r.stdout.strip()).stat().st_mode & 0o077 == 0


# ---- scripts/pull-backups.sh, here --------------------------------------------------------------

# ssh as scripts/box.sh calls it: the command, its last argument, run here with the box's
# /root/active-impact at $BOX; one naming $FAIL sends half, then the connection drops
SSH = """for cmd; do :; done
if [ -n "$FAIL" ]; then case $cmd in *"$FAIL"*) printf half; exit 255;; esac; fi
exec sh -c "$(printf '%s' "$cmd" | sed "s#/root/active-impact#$BOX#g")"
"""


def _pull(tmp: Path, here: Path, fail: str = ""):
    env = {**os.environ, "PATH": f"{_bin(tmp, 'ssh', SSH)}:{os.environ['PATH']}",
           "BOX": str(tmp / "box"), "FAIL": fail}
    return subprocess.run([str(PULL), str(here)], env=env, capture_output=True, text=True)


def _box(tmp: Path, names) -> Path:
    d = tmp / "box" / "backups"
    _fill(d, list(names) + ["pre-0009-2026-08-01-015325.sql", _name(0) + ".part"])
    return d


def test_brings_home_each_of_the_boxs_not_yet_here_and_keeps_the_newest_30_of_each_kind(tmp_path):
    dailies, deploys = _dailies(32, after=2), _deploys(35)
    box = _box(tmp_path, dailies + deploys)
    here = tmp_path / "here"
    _fill(here, _deploys(3, after=2000) + ["keep-me.txt"])  # older than all the box's
    (here / deploys[3]).write_text("already here")
    r = _pull(tmp_path, here)
    assert r.returncode == 0, r.stdout + r.stderr
    newest = sorted(dailies)[-30:] + sorted(deploys)[-30:]
    assert _backups(here) == sorted(newest)
    assert (here / deploys[3]).read_text() == "already here"  # not brought again
    assert all((here / n).read_text() == (box / n).read_text() for n in newest if n != deploys[3])
    assert sorted(os.listdir(here)) == sorted(newest + ["keep-me.txt"])  # no part, the box's junk not here
    assert "59 of the box's backups" in r.stdout
    assert f"✓ the box's newest daily backup is {dailies[0]}" in r.stdout
    assert "✗" not in r.stdout


def test_thirty_dailies_come_home_beside_thirty_five_deploy_backups_after_them(tmp_path):
    dailies, deploys = _dailies(30, after=20), _deploys(35, after=0.25, apart=0.5)
    _box(tmp_path, dailies + deploys)
    here = tmp_path / "here"
    r = _pull(tmp_path, here)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _backups(here) == sorted(dailies + sorted(deploys)[-30:])


def test_a_backup_brought_home_is_ours_alone_to_read(tmp_path):
    """Here as on the box (test_a_backup_is_its_owners_alone_to_read): what a backup holds is
    every secret the app keeps."""
    _box(tmp_path, _dailies(1))
    here = tmp_path / "here"
    r = _pull(tmp_path, here)
    assert r.returncode == 0, r.stdout + r.stderr
    assert [(here / n).stat().st_mode & 0o077 for n in _backups(here)] == [0]


def test_one_brought_home_halfway_leaves_no_file_and_the_rest_come(tmp_path):
    there = [_name(h, daily=h == 2) for h in (1, 2, 3, 4)]
    _box(tmp_path, there)
    here = tmp_path / "here"
    r = _pull(tmp_path, here, fail=there[2])
    assert r.returncode == 1
    assert sorted(os.listdir(here)) == sorted(n for n in there if n != there[2])
    assert f"✗ bringing home {there[2]} failed" in r.stdout


def test_says_in_a_loud_line_when_the_newest_daily_backup_is_over_26_hours_old(tmp_path):
    stale = _name(27, daily=True)
    _box(tmp_path, [_name(0.1), _name(3), stale, _name(51, daily=True)])  # the deploy's are newer
    r = _pull(tmp_path, tmp_path / "here")
    assert r.returncode == 1
    loud = [line for line in r.stdout.splitlines() if "over 26 hours" in line]
    assert loud == [f"✗ the box's newest daily backup is {stale}, over 26 hours old: "
                    "its backup service is not making them (docker compose logs backup)"]


def test_a_daily_backup_25_hours_old_is_not_late(tmp_path):
    fresh = _name(25, daily=True)
    _box(tmp_path, [_name(0.1), fresh])
    r = _pull(tmp_path, tmp_path / "here")
    assert r.returncode == 0, r.stdout
    assert f"✓ the box's newest daily backup is {fresh}" in r.stdout


def test_no_daily_backup_on_the_box_is_said_loud(tmp_path):
    _box(tmp_path, [_name(0.1), _name(5)])
    r = _pull(tmp_path, tmp_path / "here")
    assert r.returncode == 1
    assert "✗ no daily backup on the box: its backup service is not making them" in r.stdout
