# Deployment

Active Impact runs at **https://sidekick.center** on a DigitalOcean droplet, 192.241.130.180,
which it has shared with Lit since 2026-12-04 (`/code/lit/deploy/RUNBOOK.md`, "The box"). Lit's
Caddy holds 80 and 443 and is the box's front door: Active Impact is one site in it, and has no
Caddy of its own. The pattern is Lit's ship (`/code/lit/deploy/ship.sh`): a commit's source shipped
and built on the box, its image tagged by the commit, the box's host key pinned, a live check after.

On the box, `/opt/active-impact` holds:

- `.env`: the box's own, never in git; `.env.example` says what each line is.
- `docker-compose.prod.yml`: app -> Postgres, neither publishing a port, copied there by each deploy.
- `backups/`: one before each deploy.

`Caddyfile` is Active Impact's site, written by each deploy to `/root/lit/sites/active-impact.caddy`
(Lit's Caddy imports `/root/lit/sites/*`). Lit's Caddy reaches the app on Active Impact's network by
`/root/lit/compose.override.yml`, a file of the box's own that Lit's RUNBOOK names.

## Deploy

```bash
./deploy.sh [commit]     # origin/main by default: push first
```

1. The commit's source goes up and `active-impact-app:<commit>` is built from it on the box,
   unless the box has it. The newest 5 images are kept.
2. The database is backed up (`scripts/backup.sh`, below), on the box and here.
3. The commit's `docker-compose.prod.yml` goes into place and `.env`'s `TAG` moves to the commit, so
   the app comes up on its image. It migrates as it boots (`alembic upgrade head`), and deploy.sh
   waits until `/api/health` answers. It prints the commit that ran before (`was <tag>`).
4. `Caddyfile`, with `.env`'s `SITE_ADDRESS`, is written as the site and Lit's Caddy is reloaded
   as Lit's `up.sh` reloads it. When Caddy refuses the file it keeps its last config, and the file
   that was there is put back, so Lit's own reloads are never stopped by it.
5. The live check, which only reads: each name in `SITE_ADDRESS` answers `/api/version` over HTTPS
   with a valid certificate, the version being the commit, and Lit's site still answers. It
   writes nothing: `scripts/smoke.py` registers users, so it runs on local and throwaway
   instances only, never on the live one.

The host key is pinned in `deploy.known_hosts`: a box answering with another is refused. A command
on the box by hand:

```bash
ssh -o UserKnownHostsFile=deploy.known_hosts root@192.241.130.180 '<command>'
```

## Undo a deploy

Deploy the commit that ran before; the deploy printed it (`was <tag>`). Its image is still on the
box, so nothing is rebuilt:

```bash
./deploy.sh <the commit before>
```

When the deploy being undone migrated the database, its data must go back too: stop the app,
restore the backup that deploy made (the newest in `backups/` from before it), then deploy the
commit before:

```bash
ssh -o UserKnownHostsFile=deploy.known_hosts root@192.241.130.180 'cd /opt/active-impact &&
  docker compose -f docker-compose.prod.yml stop app &&
  gunzip -c backups/<backup>.sql.gz | docker compose -f docker-compose.prod.yml exec -T postgres sh -c "dropdb -U postgres impact && createdb -U postgres impact && psql -q -U postgres impact"'
./deploy.sh <the commit before>
```

An undo reaches commits from 2026-12-08 on (the first shipped this way). Older ones name their own
Caddy, which Lit's ports refuse.

## Backups

`scripts/backup.sh`, run on the box, dumps the database into `/opt/active-impact/backups/<UTC
time>.sql.gz`. Each deploy runs it first and copies the dump to the dev box's
`/shared/impact-live/backups/`. Nothing makes one daily.

## Operations

```bash
ssh -o UserKnownHostsFile=deploy.known_hosts root@192.241.130.180 'cd /opt/active-impact && docker compose -f docker-compose.prod.yml ps'
ssh -o UserKnownHostsFile=deploy.known_hosts root@192.241.130.180 'cd /opt/active-impact && docker compose -f docker-compose.prod.yml logs --tail 50 app'
```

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
login · a backup at each deploy, none daily · data lives in a named volume on one VM.
