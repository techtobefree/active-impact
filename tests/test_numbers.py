"""A number in a body that JSON cannot hold, or its column cannot, is bad input: 422, said once
for every body, never a field at a time. Each answered 500.

Infinity and NaN are not JSON (RFC 8259), though Python's parser takes them, and a number too
big for a double as Infinity: refused as FastAPI refuses any body that is not JSON, whatever
field holds it, a field the body's model ignores included. An integer past what its column holds
(a price past 2^31) is refused where it reaches the database, which alone knows its columns.
"""
import base64

from fastapi.testclient import TestClient

from app import db
from app.main import app

PHOTO = base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00").decode()


def _raw(token):
    """A client that gets the app's answer, a 500 included, and sends its body as written."""
    c = TestClient(app, raise_server_exceptions=False)
    c.headers.update({"Authorization": "Bearer " + token, "content-type": "application/json"})
    return c


def test_infinity_and_nan_are_not_json_in_any_body(register):
    _, _, token = register("ana")
    c = _raw(token)
    for bad in ("Infinity", "-Infinity", "NaN", "1e400"):
        for method, path, body in (
            ("post", "/api/catalog", f'{{"kind": "offer", "title": "Rake", "price_tokens": {bad}}}'),
            ("post", "/api/catalog", f'{{"kind": "offer", "title": {bad}, "price_tokens": 1}}'),
            ("post", "/api/catalog", f'{{"kind": "offer", "title": "Rake", "price_tokens": 1, '
                                     f'"weight": [{{"kg": {bad}}}]}}'),
            ("post", "/api/service_records", f'{{"caption": "Litter", "content_type": "image/png", '
                                             f'"data_base64": "{PHOTO}", "lat": {bad}, "lon": 0}}'),
            ("patch", "/api/me", f'{{"display_name": "Ana", "notify_activity": {bad}}}'),
        ):
            r = getattr(c, method)(path, content=body)
            assert r.status_code == 422, (path, body, r.status_code)
            assert r.json()["detail"][0]["type"] == "json_invalid", (path, body)
    assert db.query("SELECT 1 FROM catalog_items") == []
    assert db.query("SELECT 1 FROM service_records") == []


def test_an_integer_past_what_its_column_holds_is_refused(register):
    ana, _, token = register("ana")
    c = _raw(token)
    for big in (2**31, 2**63, 10**30):
        for body in ({"kind": "offer", "title": "Rake", "price_tokens": big},
                     {"kind": "offer", "title": "Rake", "price_tokens": 1, "quantity": big}):
            r = c.post("/api/catalog", json=body)
            assert (r.status_code, r.json()) == (422, {"detail": "out_of_range"}), body
    item = ana.post("/api/catalog", json={"kind": "offer", "title": "Rake", "price_tokens": 1}).json()
    r = c.patch(f"/api/catalog/{item['id']}", json={"price_tokens": 2**31})
    assert (r.status_code, r.json()) == (422, {"detail": "out_of_range"})
    assert db.query("SELECT price_tokens FROM catalog_items") == [{"price_tokens": 1}]
    # the column's own largest is a price
    r = c.patch(f"/api/catalog/{item['id']}", json={"price_tokens": 2**31 - 1})
    assert (r.status_code, r.json()["price_tokens"]) == (200, 2**31 - 1)
