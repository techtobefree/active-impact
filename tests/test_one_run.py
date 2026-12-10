"""One run at a time on a test database (conftest's _hold_test_db): a second run on it would
empty its tables under this one's tests, which then fail for nothing."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from app import db


def test_a_second_run_on_the_same_database_refuses_and_says_why(register):
    register("kept")
    second = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_health.py"],
        cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True, timeout=120,
        env={**os.environ, "TEST_DATABASE_URL": db.DATABASE_URL})
    assert second.returncode == 3, second.stdout + second.stderr
    name = db.DATABASE_URL.rsplit("/", 1)[1]
    assert (f"{name} is in use by another test run (pytest on {name}, pid {os.getpid()}): wait "
            "for it to end, or give this run its own database (TEST_DATABASE_URL)"
            ) in second.stdout + second.stderr
    assert db.query("SELECT email FROM users") == [{"email": "kept@test.local"}]
