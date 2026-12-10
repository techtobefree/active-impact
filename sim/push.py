"""The world's push service (sim/README.md, "Notifications"): what Google's or Apple's is to a real
phone. A page's subscribe gets an endpoint here, with keys the world holds; the app's real send
(pywebpush) posts its encrypted payload to that endpoint; the service decrypts it and hands it to
the browser it belongs to, whose service worker shows the notification. An endpoint no longer
subscribed answers 410 Gone, as a real service does, and the app drops it."""
import asyncio
import base64
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import http_ece
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class PushService:
    def __init__(self, deliver):
        """`deliver(owner, data)`: a coroutine on the world's loop, given a push's decrypted
        bytes for the browser (`owner`) its endpoint was made for. It listens from the start, so
        the world can name its `origin` to the app as it starts it (PUSH_SERVICE, app/push.py)."""
        self.deliver, self.subs, self.loop = deliver, {}, None
        service = self

        class Endpoint(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                sub = service.subs.get(self.path.rsplit("/", 1)[-1])
                if sub is None:
                    return self.answer(410)  # unsubscribed: the app drops the endpoint
                owner, key, auth = sub
                try:
                    data = http_ece.decrypt(body, private_key=key, auth_secret=auth,
                                            version=self.headers.get("Content-Encoding"))
                except Exception:  # noqa: BLE001 - not for these keys: refused, as a real one is
                    return self.answer(400)
                asyncio.run_coroutine_threadsafe(service.deliver(owner, data), service.loop)
                self.answer(201)  # accepted; delivered on its own time

            def answer(self, status):
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def subscribe(self, owner, server_key: str) -> dict:
        """A new endpoint for one browser, with its keys: what PushManager.subscribe returns."""
        self.loop = asyncio.get_running_loop()
        key, auth = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
        token = secrets.token_urlsafe(12)
        self.subs[token] = (owner, key, auth)
        return {"endpoint": f"{self.origin}/push/{token}",
                "p256dh": b64(key.public_key().public_bytes(
                    serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)),
                "auth": b64(auth), "server": server_key}

    def unsubscribe(self, endpoint: str):
        self.subs.pop(endpoint.rsplit("/", 1)[-1], None)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
