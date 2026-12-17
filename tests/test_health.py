"""M0: the skeleton boots, serves the shell, and the schema is idempotent."""


def test_health_ok(api):
    r = api.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "db": True}


def test_static_shell_served(api):
    r = api.get("/")
    assert r.status_code == 200
    assert "Active Impact" in r.text


def test_manifest_served(api):
    r = api.get("/manifest.webmanifest")
    assert r.status_code == 200


def test_schema_is_idempotent():
    # Re-applying the whole schema must never error (runs on every boot).
    from app import db
    db.init()
    db.init()


def test_nostr_root_name_served(api):
    """NIP-05's root name for the site, _@sidekick.center: the Nostr key Active Impact's owner
    signs its topic on Vouch with (vouchindex.dev), so Vouch shows that topic as by its builder.
    A static file, as NIP-05 allows: the query (?name=_) is not read. Open to any site's script
    (Access-Control-Allow-Origin: *), as NIP-05 asks, so a Nostr app in a browser can verify it."""
    r = api.get("/.well-known/nostr.json?name=_")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/json"
    assert r.headers["access-control-allow-origin"] == "*"
    assert r.json() == {"names": {"_": "c22b27d4ecf4f9e2e22f7ab6099c8a0d987f8b59c6e97d2fd9a9e074e97f3e2d"}}
