"""The access log: who came, from where, on what, a line a request in the Combined Log Format
(app/access.py), so a week of visitors can be read back (owners/impact, human's comes-and-leaves,
12-20). The container's health check is no visitor; a path's secret is logged as its route names it."""
import logging
import re

import pytest

from app import access, db

Q = r'(?:[^"\\]|\\.)*'  # a quoted field, its " and \ escaped
COMBINED = re.compile(
    r'^(?P<addr>\S+) - - \[(?P<time>\d\d/\w{3}/\d{4}:\d\d:\d\d:\d\d \+0000)\] '
    rf'"(?P<request>{Q})" (?P<status>\d{{3}}) - "(?P<referer>{Q})" "(?P<agent>{Q})"$')


@pytest.fixture
def logged(caplog):
    caplog.set_level(logging.INFO, logger="access")
    return lambda: [r.getMessage() for r in caplog.records if r.name == "access"]


def test_a_page_load_logged_whole(api, logged):
    r = api.get("/?from=post", headers={
        "Referer": "https://www.google.com/",
        "User-Agent": 'Mozilla/5.0 (iPhone) "Mobile" Safari'})
    assert r.status_code == 200
    (line,) = logged()
    m = COMBINED.match(line)
    assert m, line
    assert m["addr"] == "testclient"
    assert m["request"] == "GET /?from=post HTTP/1.1"
    assert m["status"] == "200"
    assert m["referer"] == "https://www.google.com/"
    assert m["agent"] == r'Mozilla/5.0 (iPhone) \"Mobile\" Safari'


def test_none_sent_is_a_dash(api, logged):
    api.post("/api/auth/guest", headers={"User-Agent": ""})
    (line,) = logged()
    m = COMBINED.match(line)
    assert m["request"] == "POST /api/auth/guest HTTP/1.1" and m["status"] == "201"
    assert m["referer"] == "-" and m["agent"] == "-"


def test_the_health_check_is_no_visitor(api, logged):
    assert api.get("/api/health").status_code == 200
    assert logged() == []


def test_a_secret_in_a_path_logged_as_its_route_names_it(api, logged):
    api.get("/api/hours/confirm/s3cretConfirmLink")
    api.get("/api/checkin/s3cretCheckinCode")
    api.get("/api/scan/s3cretPersonCode/7")
    api.post("/api/scan/s3cretPersonCode/7/confirm")
    lines = logged()
    assert len(lines) == 4
    assert not any("s3cret" in line for line in lines), lines
    assert '"GET /api/hours/confirm/{token} HTTP/1.1"' in lines[0]
    assert '"GET /api/checkin/{code} HTTP/1.1"' in lines[1]
    assert '"GET /api/scan/{qr_token}/7 HTTP/1.1"' in lines[2]
    assert '"POST /api/scan/{qr_token}/7/confirm HTTP/1.1"' in lines[3]


def test_kept_in_a_file_a_day(tmp_path):
    path = tmp_path / "access.log"
    handler = access.to_file(str(path))
    try:
        logging.getLogger("access").info("a line")
        handler.flush()
        assert path.read_text() == "a line\n"
        assert handler.when == "MIDNIGHT" and handler.utc and handler.backupCount == access.DAYS_KEPT
    finally:
        logging.getLogger("access").removeHandler(handler)
        handler.close()


def test_an_error_nothing_caught_is_a_500_in_the_log(api, logged, monkeypatch):
    """A crash answers 500 from outside this middleware, and its traceback in the server's output
    is gone at the next deploy: the line and the traceback both go in the log that is kept."""
    def boom(*args, **kwargs):
        raise RuntimeError("kaboom")
    for name in ("query", "query_one", "tx"):
        monkeypatch.setattr(db, name, boom)
    with pytest.raises(RuntimeError):
        api.post("/api/auth/guest")
    line, trace = logged()
    m = COMBINED.match(line)
    assert m and m["status"] == "500" and m["request"] == "POST /api/auth/guest HTTP/1.1"
    assert "Traceback" in trace and "RuntimeError: kaboom" in trace
