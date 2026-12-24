"""The access log: a line a request in the Combined Log Format, Apache's and nginx's default
(address, time, request, status, referrer, browser), so who came, from where, on what, can be read
back. The address is the visitor's: uvicorn takes it from the front's X-Forwarded-For
(FORWARDED_ALLOW_IPS). Its file, ACCESS_LOG (docker-compose.prod.yml's logs/ on the box, past a
deploy), turns over at midnight UTC and keeps DAYS_KEPT days; unset (dev, tests), no file.

Left out: the container's health check, every 30 s. A path's secret, a supervisor's confirm link, a
person's or an event's check-in code, is logged as its route names it (/api/hours/confirm/{token}).
The size is '-': a line is written as its answer starts, a page's stream's answer never ending.
A crash is a 500 line with its traceback under it (owners/impact's daily CHECK reads for it)."""
from __future__ import annotations

import logging
import time
import traceback
from logging.handlers import TimedRotatingFileHandler

DAYS_KEPT = 31
SECRET_PARAMS = ("token", "code", "qr_token")
log = logging.getLogger("access")
log.setLevel(logging.INFO)


def to_file(path: str) -> TimedRotatingFileHandler:
    handler = TimedRotatingFileHandler(path, when="midnight", utc=True, backupCount=DAYS_KEPT)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    return handler


def _quoted(value: str | None) -> str:
    if not value:
        return "-"
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _line(scope, status: int) -> str:
    path = scope["path"]
    for name, value in (scope.get("path_params") or {}).items():
        if name in SECRET_PARAMS and value:
            path = path.replace(str(value), "{%s}" % name)
    if scope.get("query_string"):
        path += "?" + scope["query_string"].decode("latin-1")
    headers = dict(scope.get("headers") or [])
    addr = (scope.get("client") or ("-",))[0]
    when = time.strftime("%d/%b/%Y:%H:%M:%S +0000", time.gmtime())
    return (f'{addr} - - [{when}] "{scope["method"]} {_quoted(path)} HTTP/{scope.get("http_version", "1.1")}" '
            f'{status} - "{_quoted(headers.get(b"referer", b"").decode("latin-1"))}" '
            f'"{_quoted(headers.get(b"user-agent", b"").decode("latin-1"))}"')


class AccessLog:
    """ASGI middleware: the line goes as the answer starts, its status known."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/api/health":
            return await self.app(scope, receive, send)

        started = False

        async def sending(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                log.info(_line(scope, message["status"]))
            await send(message)

        try:
            await self.app(scope, receive, sending)
        except Exception:
            # Its 500 is answered outside this middleware, and the server's own output is gone
            # at the next deploy: the line and the traceback go here.
            if not started:
                log.info(_line(scope, 500))
            log.error(traceback.format_exc().rstrip())
            raise
