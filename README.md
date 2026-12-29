# Active Impact

Live at **https://sidekick.center**, free. An organizer posts a project and sees who can come; a
volunteer checks in by QR and keeps a record of verified hours to print.

A service-project non-profit platform. Local **impact projects** meet volunteers;
a QR check-in signs the project's waiver and records time; volunteers earn
**impact tokens** (1 per hour) tracked in a Postgres ledger; a **catalog** matches
needs and offers priced in tokens; anyone can tip tokens to anyone.

Presence comes in two layers: tapping **Check in** is an *assertion*, while
scanning another volunteer's personal QR is an *attestation* — one scan records
**both** people as present, attributed to whoever held the camera. See
[`docs/design/CHECKIN_PROOF.md`](docs/design/CHECKIN_PROOF.md).

Essentialist MVP: **FastAPI + Postgres + Caddy** and a **no-build vanilla-JS PWA**,
deployable to one VM with `docker compose`.

## Quickstart (local)

Everything in Docker:

```bash
docker compose up -d --build          # app + Postgres
open http://localhost:8000            # register an account and go
```

Fast dev loop (auto-reload), against a Postgres container:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt   # the locks: what ships is what was tested
docker compose up -d postgres         # just the DB (published on 127.0.0.1:5433)
python -m app.db --init && uvicorn app.main:app --reload --timeout-graceful-shutdown 3   # migrates first (alembic upgrade head), so a restart after a migration never serves 500s; then http://localhost:8000. The flag: an open page's stream (app/live.py) never ends by itself
python scripts/seed.py                # optional demo data (users ana/ben/mia, pw: password123)
```

A package is named in `requirements.in` (what the app imports, the image's whole install) or
`requirements-dev.in` (the tests' and the sim's); `requirements.txt` and `requirements-dev.txt` are
their locks, with hashes. A version moves by the command each lock's header names, with
`-P <name>[==<version>]`, requirements.txt first, then `pip-sync requirements.txt requirements-dev.txt`.

## Tests

```bash
. .venv/bin/activate
docker compose up -d postgres
(cd sim && npm install)               # once: the sim's tests give an Android phone its QR reader (sim/README.md)
python -m pytest -q                   # auth, ledger invariants, check-in, event matching, locations, social, all domains
python scripts/smoke.py http://localhost:8000   # end-to-end happy-path probe (real HTTP)
```

Three layers:
- **`tests/`** — pytest (unit + integration against a real Postgres, run on every change).
- **`scripts/smoke.py`** — a stdlib end-to-end happy-path probe over HTTP.
- **`e2e/`** — a [Playwright layer](e2e/README.md) that drives the app *as a user*,
  screenshots each step, and asserts each screen against expectations (e.g. a
  validation error must state *why*). Run on demand: `cd e2e && npm install && BASE_URL=… npx playwright test`.

## Deploy

```bash
./deploy.sh          # ships origin/main to https://sidekick.center, backed up first, checked live after
```

The runbook, undo included, is [`docs/design/DEPLOYMENT.md`](docs/design/DEPLOYMENT.md).

## Layout

```
app/        FastAPI: db, auth, tokens (ledger), users, projects, checkin, scan, catalog, images
app/models.py  SQLAlchemy models (schema source of truth)
alembic/    migrations — evolve the schema over time (upgraded on boot)
public/     the PWA — index.html shell, app.js router, api.js, ui.js, views/*
tests/      pytest (real Postgres test DB)
scripts/    smoke.py, seed.py; backup.sh, pull-backups.sh, box.sh (DEPLOYMENT.md)
sim/        the simulation: people played by Claude use the real pages in a throwaway world (sim/README.md)
docs/       intent + the design tree (start at docs/design/OVERVIEW.md)
```

## Documentation

| Doc | What it is |
|-----|------------|
| [`docs/design/OVERVIEW.md`](docs/design/OVERVIEW.md) | Architecture, binding decisions, constants — **the entry point** |
| [`docs/design/DOMAIN.md`](docs/design/DOMAIN.md) | Schema, token accounting, invariants |
| [`docs/design/API.md`](docs/design/API.md) | The HTTP contract |
| [`docs/design/FRONTEND.md`](docs/design/FRONTEND.md) | PWA screens + flows |
| [`docs/design/DEPLOYMENT.md`](docs/design/DEPLOYMENT.md) | The go-live runbook |
| [`docs/design/BUILD_PLAN.md`](docs/design/BUILD_PLAN.md) | TDD milestones + definition of done |
| [`docs/design/CHECKIN_PROOF.md`](docs/design/CHECKIN_PROOF.md) | Asserted vs **attested** presence: the personal QR, peer check-in, threat model |
| [`docs/design/FEED.md`](docs/design/FEED.md) | **One feed**: a logged service belongs to an event, and the home screen is the projects feed carrying each event's latest photos |
| [`docs/design/LOCATIONS.md`](docs/design/LOCATIONS.md) | The address book the app builds itself — every address typed becomes a location, suggested next time, remembering where it is |
| [`docs/design/SOCIAL.md`](docs/design/SOCIAL.md) | Following people, their activity, blocking that keeps the follower, and notifications derived from a watermark |
| [`docs/design/PUSH.md`](docs/design/PUSH.md) | Web Push — notifications on the phone with the app closed, self-minted VAPID keys, and the iOS "must be installed" reality |
| [`docs/issues/`](docs/issues/) | Known gaps found along the way |

Impact tokens are internal points with no monetary value — a way to recognize
volunteered time and social capital. See the intent doc for the philosophy.
