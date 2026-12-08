# A guest who has RSVP'd or checked in cannot MERGE into an existing account

**Status:** fixed (2026-12-08) · **Severity:** high (unhandled 500, user-visible, data-losing path)
**Found:** 2026-08-01, while designing CHECKIN_PROOF.md (§3)
**Pre-existing:** yes — not introduced by the attestation work

## What happens

`POST /api/auth/convert` has two paths (`app/auth.py`):

- **ATTACH** (email is free) — the guest row gains credentials. Fine.
- **MERGE** (email already belongs to an account, password matches) — the guest's
  content is re-pointed onto the existing account and the guest row is deleted.

The MERGE path re-points exactly four things: `service_records`, `cheers`,
`reports`, and `images.uploaded_by`. But **seven** tables reference `users.id`
with a plain, un-cascaded FK. Anything the guest did in the *projects* half of the
app is left dangling, so the final `DELETE FROM users` raises.

## Reproduction (verified)

```python
def test_guest_with_participation_can_merge(api, register):
    lead, _, _ = register("leader")
    ev = lead.post("/api/projects", json={
        "title": "Park cleanup", "location_text": "Park",
        "starts_at": "2099-01-01T10:00:00Z", "expected_minutes": 60,
    }).json()["events"][0]["id"]
    register("ana")                                    # the account to merge into

    h = {"Authorization": "Bearer " + api.post("/api/auth/guest").json()["token"]}
    api.post(f"/api/events/{ev}/checkin", headers=h)   # 200 — guest is on site

    r = api.post("/api/auth/convert", headers=h,
                 json={"email": "ana@test.local", "password": "password123"})
    assert r.status_code == 200                        # ← raises instead
```

```
psycopg.errors.ForeignKeyViolation: update or delete on table "users" violates
foreign key constraint "fk_rsvps_user_id_users" on table "rsvps"
DETAIL:  Key (id)=(3) is still referenced from table "rsvps".
```

`rsvps` is simply the first to fail. `participations`, `token_entries`,
`follows`, `projects.owner_id`, `project_leaders`, `catalog_items`,
`catalog_claims`, and now `attestations` are all reachable the same way.

The exception is not caught, so the volunteer sees a generic 500 at the exact
moment they are trying to save their account.

## Why it matters more now

Guests are first-class (`SERVICE_LOG.md` §4) and the app mints one on first run,
so the *typical* new volunteer is a guest. They check in at an event, earn tokens,
then try to "save your account" with an email they already used — and hit a 500.
The peer check-in in `CHECKIN_PROOF.md` adds `attestations` as an eighth FK of the
same shape, widening the same hole.

## Fix

Found again by the simulation's run 1: June's phone guest had checked in and held
tokens, could never join her account, and her hours and tokens stayed on a guest
named "Brave Hare".

`auth._merge` now carries every column that points at `users`, in the convert's
one transaction:

- each column is re-pointed to the account (`_CARRY` lists them all);
- where the account already has the same row (the same RSVP, the same follow, the
  same cheer), the guest's copy goes, so nothing is doubled;
- a row between the two of them (the guest followed the account, the account
  scanned the guest) would have the account name itself, so it goes;
- both checked in at one event at once: the earlier check-in stands;
- the ledger goes through `tokens.merge`, the one module that writes it: entries
  change whose they are, never an amount or kind, and the guest's balance is added
  to the account's, so I1 holds (DOMAIN.md I2 now names this one UPDATE);
- the guest's sessions end, and the device gets a new one for the account.

## Covered by

`tests/test_guest_merge.py`. It reads every foreign key to `users` from Postgres,
gives the guest a row in each, and asserts that after the merge none points at
the guest and the account holds exactly what both had. A table added later that
points at `users` fails it until the guest is given a row there, and so until the
merge carries it. A second test covers what both already had.
