# Deployment

Active Impact runs at **https://sidekick.center** on Hetzner's `apps`, 37.27.81.93, the one box
every app of ours shares since 2026-12-18 (before it, a DigitalOcean droplet it shared with Lit).
Vouch's Caddy is the box's front and holds 80 and 443 (`/code/vouch/deploy/RUNBOOK.md`, "The
front", whose rules Active Impact follows): Active Impact is one site in it, and has no Caddy of
its own. The pattern is Lit's ship (`/code/lit/deploy/ship.sh`): a commit's source shipped and built
on the box, its image tagged by the commit, the box's host key pinned, a live check after.

On the box, `/root/active-impact` holds:

- `.env`: the box's own, never in git; `.env.example` says what each line is.
- `docker-compose.prod.yml`: app -> Postgres, neither publishing a port, and `backup`, a backup a
  day; with `backup.sh` (`scripts/backup.sh`), copied there by each deploy.
- `backups/`: the newest 30 daily backups and the newest 30 made before a deploy (Backups, below).

`Caddyfile` is Active Impact's site, written by each deploy to `/root/sites/active-impact.caddy`,
which the front imports. The front reaches the app on the box's network `front` as
`active-impact-app`, and the app believes `X-Forwarded-Proto` from the front's fixed address alone.
The front's timeouts are the box's: it ends an answer a minute after its head (`write 1m`), so an
open page's stream (app/live.py) is cut each minute and reopened by the page at once, its first
event catching the screen up (public/api.js, `watch`), measured 12-18.

## Deploy

```bash
./deploy.sh [commit]     # origin/main by default: push first
```

1. The commit's source goes up and `active-impact-app:<commit>` is built from it on the box,
   unless the box has it. The newest 5 images are kept.
2. The commit's `docker-compose.prod.yml` and `scripts/backup.sh` go into place and its backup
   service backs the database up (none on a new box, which has no database yet); every backup of
   the box's not yet here comes home, and a line says when the newest daily one is late (Backups,
   below).
3. `.env`'s `TAG` moves to the commit, so the app comes up on its image. It migrates as it boots
   (`alembic upgrade head`), and deploy.sh waits until `/api/health` answers. It prints the commit
   that ran before (`was <tag>`).
4. `Caddyfile`, with `.env`'s `SITE_ADDRESS`, is written as the site, the front validates it, then
   reloads. A file it refuses is put back as it was, since a bad one stops the front at its next
   start, every app's site with it.
5. The live check, which only reads: each name in `SITE_ADDRESS` answers `/api/version` over HTTPS
   with a valid certificate, the version being the commit. It writes nothing: `scripts/smoke.py`
   registers users, so it runs on local and throwaway instances only, never on the live one.

The box's address and host key are pinned in `deploy.known_hosts` (Vouch's
`deploy/known_hosts` line): a box answering with another key is refused. A command on the box by
hand:

```bash
scripts/box.sh '<command>'
```

## Undo a deploy

Deploy the commit that ran before; the deploy printed it (`was <tag>`). Its image is still on the
box, so nothing is rebuilt:

```bash
./deploy.sh <the commit before>
```

When the deploy being undone migrated the database, its data must go back too: stop the app
(`docker compose -f docker-compose.prod.yml stop app` on the box), restore the backup that deploy
made into `impact` (it printed its name; Restore, below), then deploy the commit before.

An undo reaches only commits with the backup service, which came on 2026-12-09: the backup before
a ship runs in it, and deploy.sh refuses a commit without one.

## Backups

The database is all a restore needs: a photo is a row of `images` (bytea, OVERVIEW D11), the push
keys are rows too, and the app writes no file. `.env` is not data: a new box's own password works,
as a restore makes the database anew.

The `backup` service (`docker-compose.prod.yml`) makes one a day: `scripts/backup.sh daily` dumps
the database into `/root/active-impact/backups/<UTC time>-daily.sql.gz`, the first as the service
starts (after a reboot too, once Postgres is up), then one each 24 hours. Each deploy runs the same
script in the service before it ships (`<UTC time>.sql.gz`). Each run keeps the newest 30 of each
kind, counted apart: the daily ones are the history, a deploy's are undo points, and a day of many
deploys crowds out no daily one. It removes no other file. A backup holds every secret the app keeps (the push keys, each session's token, each password's hash), so it is made, here and on the box, readable by its owner alone (mode 600). A dump that fails leaves no file and removes none; the service logs it
(`docker compose -f docker-compose.prod.yml logs backup`) and tries again a day later. One now, by
the service's own loop (its first pass, as it starts):

```bash
scripts/box.sh 'cd /root/active-impact && docker compose -f docker-compose.prod.yml restart backup'
```

Off the box: the impact owner's daily check (`/code/owners/impact/scripts/check.sh`) and each deploy
bring every backup of the box's not yet here into the dev box's `/shared/impact-live/backups/`, which keeps the newest
30 of each kind the same way, and says in a ✗ line when the box's newest daily backup is over 26 hours old: the service
has stopped making them. By hand: `scripts/pull-backups.sh`.

## Restore

A backup into a database `<db>`, made anew, in the Postgres of the compose project the command runs
in: on the box, `<db>` `impact` with the app stopped (Undo a deploy, above); to check a backup, on
the dev box in this repo, a scratch `<db>`, its tables' row counts then compared with live's.

```bash
gunzip -c <backup> | docker compose exec -T postgres sh -c "dropdb -U postgres --if-exists <db> && createdb -U postgres <db> && psql -q -v ON_ERROR_STOP=1 -U postgres <db> >/dev/null"
docker compose exec -T postgres psql -U postgres -At <db> -c "select table_name, (xpath('/row/c/text()', query_to_xml('select count(*) as c from ' || table_name, false, true, '')))[1] from information_schema.tables where table_schema = 'public' order by 1"
```

On the box, `docker compose -f docker-compose.prod.yml` in `/root/active-impact`.

## A new box

Docker and the front are the box's, Vouch's `deploy/setup.sh`; Active Impact's own is its folder
and `.env`, a Postgres password made there. With the new box's line in `deploy.known_hosts`:

```bash
scripts/box.sh 'mkdir -p /root/active-impact && cd /root/active-impact && [ -e .env ] || (umask 077; printf "SITE_ADDRESS=\"sidekick.center, www.sidekick.center\"\nPOSTGRES_PASSWORD=%s\n" $(openssl rand -hex 24) > .env)'
./deploy.sh
```

Then the data: on the old box, the app stopped and a backup made (Backups, above); that backup into
`impact` on the new one, its app stopped (Restore, above), the app started, and the row counts
compared. Last, the domain's A records to the new box (`/code/owners/bin/dns sidekick.center`, its
records at Namecheap with Zoho Mail's, which stay), and the old box's stack stopped, its data kept
as the undo. A box lost is the same from the newest backup on the dev box.

## Operations

```bash
scripts/box.sh 'cd /root/active-impact && docker compose -f docker-compose.prod.yml ps'
scripts/box.sh 'cd /root/active-impact && docker compose -f docker-compose.prod.yml logs --tail 50 app'
scripts/box.sh 'tail -50 /root/active-impact/logs/access.log'
```

Each request is a line of `logs/access.log` in the Combined Log Format, as nginx's (`app/access.py`):
the visitor's address, the time, the request, its status, referrer and browser. It turns over at
midnight UTC, `access.log.<day>`, 31 days kept; a deploy leaves `logs/` as it is. The container's own
log keeps the server's start and the app's warnings and errors.

## Local development

- **Everything in Docker**: `docker compose up -d --build` → `http://localhost:8000`.
- **Fast loop**: `docker compose up -d postgres` → `python -m app.db --init` →
  `uvicorn app.main:app --reload --timeout-graceful-shutdown 3` (the flag: an
  open lead screen's roster stream never ends by itself; static is served by FastAPI, so the PWA
  hot-loops on refresh). No env needed: `app/db.py` defaults `DATABASE_URL` to
  `postgres://postgres:postgres@localhost:5433/impact`, the dev-compose socket
  (DOMAIN.md).
- **Tests**: postgres up → `pytest` (conftest creates/truncates `impact_test` DB
  on the same 5433 socket: see BUILD_PLAN).
- Optional demo data for manual UX runs: `python scripts/seed.py` (dev-only;
  refuses unless DATABASE_URL points at localhost; inserts users/projects with
  **backdated participations** so wallets have tokens to play with).

## Consciously accepted (documented, not bugs: D19 etc.)

App connects as the postgres superuser · no CI · no monitoring beyond
healthchecks + `docker ps` · single uvicorn worker · sessions pruned only on
login · data lives in a named volume on one VM, its backups there and, at most a day old, on
the dev box.
