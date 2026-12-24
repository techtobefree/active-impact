# Active Impact — Design Overview

> **Entry point for the implementing agent.** This design tree is decision-complete:
> every open question is resolved here, and the docs below specify the MVP down to
> DDL, endpoints, screens, and the deploy runbook. Read in this order:
>
> 1. **OVERVIEW.md** (this file) — mission, architecture, binding decisions, constants
> 2. [DOMAIN.md](./DOMAIN.md) — entities, full schema DDL, invariants, token accounting
> 3. [API.md](./API.md) — the complete HTTP contract
> 4. [FRONTEND.md](./FRONTEND.md) — PWA shell, router, screens, service worker
> 5. [DEPLOYMENT.md](./DEPLOYMENT.md) — containers, Caddy, and the given-a-URL runbook
> 6. [BUILD_PLAN.md](./BUILD_PLAN.md) — TDD milestones and the definition of done
>
> Feature designs layered on top of the above:
> [SERVICE_LOG.md](./SERVICE_LOG.md) — the anonymous-first log-and-share layer ·
> [CHECKIN_PROOF.md](./CHECKIN_PROOF.md) — asserted vs **attested** presence
> (the personal QR, peer check-in, and what it does and does not prove) ·
> [FEED.md](./FEED.md) — **one feed**: a logged service belongs to an **event**,
> and the home screen is the projects feed carrying each event's latest photos
> (supersedes SERVICE_LOG.md §3's "never link a record to an event") ·
> [LOCATIONS.md](./LOCATIONS.md) — the address book the app builds itself: every
> address typed becomes a **location**, suggested next time, and remembering
> where it is ·
> [SOCIAL.md](./SOCIAL.md) — **person → person**: follow someone, see their
> activity (logged · RSVP'd · checked in) on their page and in a Following tab,
> keep a follower list, **block** without losing the follower, and get notified ·
> [PUSH.md](./PUSH.md) — **notifications on the phone with the app closed**: Web
> Push, self-minted VAPID keys, and the iOS "must be installed" reality designed
> for rather than papered over
>
> Known gaps live in [`../issues/`](../issues/).
>
> Source of intent: [`../intent.md`](../intent.md) (user's verbatim words — authoritative)
> and [`../interpreted-mvp.md`](../interpreted-mvp.md) (structured reading).
> Reference implementation mined for patterns: the deployed **home-keep** app
> (Express + vanilla PWA + Caddy). We copy its *shape*, not its code.

---

## Mission (one paragraph)

Active Impact is a non-profit platform that brings together **those who have a need
or a service project** (labor, goods, or services) and **those who want to give**
(time, expertise, goods). Volunteers find local **impact projects**, check in on
site by scanning a QR code and agreeing to the project's **waiver**, and earn
**impact tokens** (1 per hour) recorded in a Postgres ledger. A **catalog** lets
people post needs and offers priced in tokens, and anyone can **tip** tokens to
anyone. Essentialist MVP: simple, minimal, basic — improved over time as needs
arise.

## The three capabilities

| # | Capability | What it includes |
|---|-----------|------------------|
| 1 | **Social foundation** | Register/login (email+password), profiles (display name is the public identity), public stats |
| 2 | **Impact projects** | Browse/post projects (time, place, expected duration, images), QR check-in with waiver agreement, check-out, time recording, token minting |
| 3 | **Catalog** | Post needs/offers for goods & services, token prices (incl. coupon-style offers), one-step claim that burns the price, tipping |

## Architecture

```
                     ┌─────────────────────────── VM (single host) ───────────────────────────┐
                     │                                                                        │
  Browser (PWA)      │  ┌─────────┐        ┌──────────────────────────┐       ┌────────────┐  │
  vanilla JS, no ────┼─▶│  Caddy   │──────▶│  app: FastAPI + uvicorn  │──────▶│  Postgres  │  │
  build step         │  │ :80/:443 │ proxy │  /api/* JSON API         │ SQL   │  16-alpine │  │
  installable,       │  │ auto-TLS │       │  /*    static public/    │       │  (pgdata)  │  │
  QR deep links      │  └─────────┘        └──────────────────────────┘       └────────────┘  │
                     │   caddy_data             (no published ports)        (no published     │
                     │   volume (certs)                                      ports)           │
                     └────────────────────────────────────────────────────────────────────────┘
```

- **Two containers** (prod): `app` → `postgres`, behind the box's front, Vouch's Caddy,
  as every app of ours shares Hetzner's `apps` (DEPLOYMENT.md). Only it publishes ports (80/443).
  Domain parameterized by a single env var `SITE_ADDRESS`; Caddy fetches/renews Let's
  Encrypt certs automatically.
- **One origin**: the FastAPI container serves both the JSON API under `/api` and
  the static PWA from `public/` — Caddy is a pure reverse proxy.
- **Frontend**: no-build vanilla-JS PWA (ES modules, hash router, service worker).
- **Data**: schema defined by **SQLAlchemy models** (`app/models.py`) and evolved
  with **Alembic** migrations (`alembic upgrade head` on boot); queries run through
  a psycopg connection pool.

## Binding decisions

These resolve all open questions from `interpreted-mvp.md` (Q1–Q6) and every other
fork in the road. Each is deliberately minimal and reversible later; **do not
re-litigate them during implementation.**

| # | Decision | Rationale |
|---|----------|-----------|
| D1 | **Backend = FastAPI + uvicorn, sync handlers** (two async: the server-sent streams, the lead screen's roster and an open page's `/api/me/stream`, which wait on Postgres, `app/live.py`). Schema via **SQLAlchemy models** (`app/models.py`); queries via psycopg 3. | Intent names FastAPI. SQLAlchemy models are the schema source of truth and give versioned migrations that update easily over time; runtime queries use psycopg for directness (the ORM is available for queries too). Pydantic gives free request validation. Sync is simpler than async at MVP scale. |
| D2 | **Schema = SQLAlchemy models + Alembic migrations.** `app/models.py` is the source of truth; `alembic upgrade head` (run by `python -m app.db --init`) applies pending migrations on **every container boot**. Evolve with `alembic revision --autogenerate -m "..."` → review → upgrade. | A real migration framework so the schema updates easily over time. Autogenerate reliably diffs columns/tables; hand-check partial/expression indexes + CHECK constraints (normal Alembic practice). |
| D3 | **Auth = email+password with bcrypt** (founder decision, supersedes the original username scheme); login mints an opaque token (`secrets.token_hex(32)`) stored in a `sessions` row that lasts **400 days from its last use**; client sends `Authorization: Bearer <token>`; token kept in `localStorage`, and in an HttpOnly cookie that only `/api/auth` gets: `/auth/guest` gives the session back by it to a page whose storage was emptied, `/auth/logout` ends it. No other route reads it, so no CSRF surface; no JWT. **Emails are private** — never in any public shape; the public identity is `display_name` (required, non-unique — known MVP tradeoff) + user id. | Email is what people actually have; session-token mechanics unchanged (proven, instantly revocable). Privacy: showing emails on profiles/rosters/ledgers would leak them, so display name carries public identity. |
| D4 (Q6) | **Frontend = no-build vanilla JS** ES modules + a ~30-line **hash router**; emoji icon system; CSS custom-property tokens incl. a `prefers-color-scheme: dark` override. No framework, no bundler, zero frontend deps. | Matches the deployed reference and the user's essentialism. The router is the one addition home-keep's pattern strictly needs (QR deep links). |
| D5 (Q1) | **QR = a plain URL.** Server renders SVG QR of `https://SITE/#/c/{checkin_code}`; the **leader displays it**, the **volunteer scans with the native camera app**. | A QR that is just a link works on every phone, with or without an in-app scanner. |
| D5b | **Presence has two layers: asserted and attested** (CHECKIN_PROOF.md). The check-in button is an *assertion* (`participations.attested = false`), attendance whose tokens wait for a leader's scan (D7). The proof layer is a **personal QR** (`#/s/{qr_token}/{event_id}`, a person + an event), and one scan records **both** parties as present, attributed to the scanner, in an append-only `attestations` table. Codes are **static and printable**: no nonce, no rotation, no expiry. | The founder's definition of a real check-in: *somebody else who was there scanned my code.* Static is a hard requirement (print it and pin it to the wall), which rules out freshness schemes: the residual replay risk is accepted and documented rather than half-mitigated. |
| D5c | **An in-app scanner now exists**, but only as `BarcodeDetector` + `getUserMedia` behind a capability check — **still zero dependencies** (D4). The Check in button tries the camera first and falls back to the asserted check-in when it is unavailable; the native camera remains a first-class path because the peer QR is a URL (D5). | Supersedes the original "no in-app scanner, no getUserMedia". Scanning has to happen *inside* the flow for the volunteer to be the one holding the camera. Platform-native API only, so a browser without it degrades instead of breaking. |
| ~~D6 (Q2)~~ | ~~**Check-out = explicit action**: volunteer self-checkout, or a leader checks out any participant from the roster, or the leader **closes the project** (checks out everyone still in). No cron, no auto-timeout. **Late checkouts cannot inflate the supply:** credited time is capped at 2× the project's expected duration (see D7) — a leader closing days late mints hours-scale, not days-scale, tokens.~~ | ~~Three cheap paths cover reality; forgetting is handled by the leader closing the project — and the cap makes "handled late" economically safe. Known simplification, documented.~~ **Superseded by D6b.** |
| D6b | **Check-out = explicit action, or auto-checkout.** The three paths of D6 stand (self, a leader from the roster, the leader's close), and a check-in still open once its event has run to the mint cap, `MINT_CAP` (2) times its planned time, when it can earn no more, is checked out by the app, as of the planned end (`starts_at + expected_minutes`; the check-in, if that came later): its tokens by the same math (D7), in the ledger and the audit log like any other (actor: none), `participations.auto_checked_out` set, once against any racing tap or close (I4). Until then a person's own tap counts to the tap, as before, so an event that runs long is recorded as it ran. A leader who makes a running event longer moves both the planned end and the cap. It fires lazily: every API request first runs `tokens.auto_checkout`, so whatever a request reads is already past it. Its clock is the database's `now()`; no timer in the server, no client polls. Screens say it before it is needed (the check-in screen, under Check out) and after (that screen, and the roster). | A volunteer who forgot, under a leader who never closed, stayed "here now" for ever and earned nothing. Time is what prices the token ("record people's time and how long they were participating ... that's how we price the token"), so nobody still working is cut off: an event planned 9 to 12 that runs to 1 keeps its hour, and every screen's rule, "up to twice the event's planned time" (`TOKEN_RULE`), stays true. Closing only once nothing more can be earned needs no second number: the cap is the grace. Nobody tapped, so the planned end is the best time known. The cost, accepted: a tap from the car or from home before the cap counts to the tap (simulation run 1: Rosa, 25 minutes after the end), as does a leader's late close. Lazy, request-driven expiry needs no scheduler and holds in a sim world whose clock jumps; its cost is one query over the open check-ins a request. |
| D7 | **Tokens are integer points.** Mint at checkout with **half-up integer math, never Python's `round()` (banker's rounding)**: `minutes = (seconds+30)//60`, `credited = min(minutes, 2×expected_minutes)`, `tokens = (credited+30)//60`; same flat rate for everyone (volunteers and leaders), minted once a leader of the event has scanned the person, else held on the participation (DOMAIN.md § Tokens need a leader's scan). Ledger is **append-only** (`token_entries`), balance is a **guarded cache column** (`users.balance`, `CHECK >= 0`) updated in the same transaction. Kinds: `earn` / `tip` / `burn` (D9b; `spend` only in rows from before it). | Intent: 1 token per hour, flat, no extra complexity, and time is recorded *because it prices the token*, so the cap protects exactly what the intent protects. The tx-plus-ledger shape copies home-keep's `changes` pattern, the one place bugs are unacceptable. |
| D8 (Q3) | **Boundary:** anything with a **time and a place** is a *project*; standing **goods/services** are *catalog* items. "Register a need" = catalog item `kind='need'` (unpriced); helpers **tip the poster directly** from the need page. No separate "needs tokens" user flag; no in-app messaging (contact details go in the description if the poster wants). | One mechanism for needs instead of two. Messaging is real complexity deferred entirely. |
| ~~D9 (Q5)~~ | ~~**Catalog settlement:** claimant requests → poster **accepts** (tokens transfer claimant→poster atomically; quantity decrements; item auto-closes at 0) or **declines**; claimant may cancel. Balance checked at accept, not reserved.~~ | ~~One extra state (`pending`) buys real UX; escrow/reservations deferred.~~ **Superseded by D9b.** |
| D9b | **Catalog settlement is one step and it destroys the tokens.** Claiming an offer *is* the redemption: one transaction burns the snapshot price out of existence, decrements quantity, auto-closes the item at 0, and writes the claim already `redeemed`. There is no pending phase, so there is nothing to accept, decline or cancel. The poster is never paid — they are credited with the deed. All `offer`s are claimable (every offer is priced; 0 = free); `need`s are never claimable — they receive tips. | Two founder decisions, [TOKEN_ONCHAIN.md](../ideas/TOKEN_ONCHAIN.md) **T11** and **T12**. A listing is *binding until withdrawn* (T6), so a poster who could decline would be holding a veto the domain says they do not have — the `pending` state was buying UX for a permission that no longer exists. And the token dies at redemption (T1): paying the poster would recycle it, letting the same token be honoured twice and making outstanding supply mean nothing. Consequence, accepted: a claimant can redeem the same offer repeatedly while quantity lasts — quantity *is* the bound, and the burn is real each time. |
| D10 (Q4) | **No first-class groups.** A group registers a user account. | Intent's essentialism clause. |
| D11 | **Images = BYTEA in Postgres.** Polymorphic `images` table for projects and catalog items; upload = base64-in-JSON (client canvas-resizes to ≤1600px JPEG q0.8, 10 MB decoded cap); served by an authenticated streaming endpoint; `<img>` via blob URLs. | home-keep's proven zero-extra-infrastructure pattern; one backup target. |
| D12 | **Everything requires auth except** register, login, `/api/health`, and the static shell. Browsing projects/catalog requires an account. | Public UGC with no moderation tooling is riskier than a login wall. Simplest safe default. **Recorded trade-off:** this sits in tension with the intent's "immediately available to anybody" / "inviting" — accepted for MVP safety, founder-reversible later via a public read-only project list without schema changes. |
| D13 | **Waivers are versioned and immutable.** Project create seeds v1 from a default template (placeholder text; that it is not legal advice is said to the organizer under the Waiver box, never inside the text a volunteer agrees to); editing waiver text creates a new version; a participation row pins the `waiver_id` the volunteer agreed to — **the participation row is the signature.** | Legal answer with three columns. Copies home-keep's "the audit row is the source of truth". |
| D14 | **Pagination** everywhere lists can grow: `?limit=` (default 50, max 100) `&offset=`. Fixed `ORDER BY` per endpoint. | Decided up front (home-keep's gap). |
| D15 | **Errors:** FastAPI-native `{"detail": <code>}` with **machine-readable snake_case codes** (e.g. `invalid_credentials`, `insufficient_balance`, `already_checked_in`). 401 auth, 403 not-yours, 404 missing, 409 state conflicts, 413 image too large, 422 body validation (FastAPI default — accepted as-is). | One convention, documented in API.md. |
| D16 | **Config surface = two knobs**: `SITE_ADDRESS`, `POSTGRES_PASSWORD` (plus derived `DATABASE_URL` wired in compose). **No SECRET_KEY exists** — opaque DB tokens mean nothing is ever signed. | Two-knob `.env` is what makes "hand an agent a URL" work. |
| D17 | **Deploy = Lit's ship** (2026-12-08; before it, home-keep's tarball-over-SSH): a commit's source over SSH, its image built on the box and tagged by it, a backup before and a live check after that only reads; dev/prod compose split (two files, not overrides); the site a 5-line Caddyfile with `{$SITE_ADDRESS}`, in the box's Caddy. **Additions** home-keep lacked: app healthcheck, `json-file` log rotation on every service, a backup service, a backup a day (`scripts/backup.sh`). | Proven live; the additions are cheap hygiene. |
| D18 | **No generic `changes` table.** `audit_log` records check-ins, check-outs, scans and token releases; `token_entries` is the token ledger; other tables rely on `updated_at`/soft delete. | Essentialism: the audit `changes` pattern is noted as a future idea, not built. |
| D19 | App connects as the **postgres superuser** (MVP-accepted, documented). Session cleanup = opportunistic delete of expired rows on login. | Consciously accepted simplifications, listed so nobody "fixes" them mid-build. |
| D20 | **Time**: store `TIMESTAMPTZ` everywhere; minutes = `round(seconds/60)` at checkout; UI shows local time via JS. | One rule, no timezone columns. |

## Constants (single source of truth)

| Constant | Value | Where enforced |
|----------|-------|----------------|
| `TOKENS_PER_HOUR` | `1` | `app/tokens.py` — half-up capped math per DOMAIN.md § Checkout math |
| Mint cap | credited minutes ≤ `MINT_CAP` (2) `× expected_minutes`; a check-in still open once its event has run that long is auto-checked-out | `app/tokens.py` (D6b/D7) |
| Event length | `expected_minutes` 1 to `MAX_EVENT_MINUTES` (720, 12 hours, a long day's shift), so with the mint cap one check-in is credited at most the 24 hours of a day; longer service is more than one event | Pydantic (`PlannedMinutes`, `app/projects.py`): creating a project, adding or editing an event; the form shows the reason on the field |
| Session TTL | 400 days from its last use | `app/auth.py` |
| Email | `^[^@\s]+@[^@\s]+\.[^@\s]+$`, ≤254, stored lowercase, unique | Pydantic + DB unique index on `lower(email)` |
| Password | 1-72 chars (bcrypt 72-byte truncation) | Pydantic |
| Display name | required at registration, 1–60 chars — the public identity | Pydantic |
| Title fields | 1–120 chars | Pydantic |
| Description/bio/waiver/note | ≤ 10 000 chars | Pydantic |
| Image | ≤ 10 MB decoded; `image/jpeg`, `image/png`, `image/webp`; client resize ≤1600px | API + DB CHECK; a whole request body is bounded at the front (Caddyfile, 15 MB); rate limiting is deferred |
| Pagination | limit default 50, max 100 | shared dependency |
| `checkin_code` | 8 chars, `secrets.token_urlsafe(6)`, regenerable | `app/projects.py` |
| Tip amount / price | integer ≥ 1 (price may be 0 for free offers) | Pydantic + DB CHECK |
| App port | `8000` (uvicorn; Caddy proxies to `app:8000`) | everywhere — one number |

## Repository layout (target)

```
active-impact/
├── app/                    # FastAPI backend (each file small and single-purpose)
│   ├── __init__.py
│   ├── main.py             # app assembly: routers, StaticFiles(public, html=True), health
│   ├── db.py               # psycopg pool, query()/tx() helpers, --init runs migrations
│   ├── models.py           # SQLAlchemy models — the schema source of truth
│   ├── auth.py             # register/login/logout, current_user dependency, bcrypt
│   ├── users.py            # /me, public profiles + stats
│   ├── projects.py         # projects, leaders, waivers, the check-in gate, project follows
│   ├── events.py           # an event: detail, edit, RSVP, its own check-in, close, QR svg, roster (+ stream)
│   ├── checkin.py          # code resolve, agree(=check-in), checkout
│   ├── scan.py             # peer check-in: personal QR resolve + confirm (attestations)
│   ├── tokens.py           # ledger read, tip, mint/transfer/burn primitives (the ONLY writers), auto-checkout
│   ├── catalog.py          # items + claims (a claim settles and burns on creation)
│   ├── images.py           # base64 upload, authed streaming, delete
│   ├── records.py          # service records, cheers, reports (SERVICE_LOG.md, FEED.md)
│   ├── matching.py         # which event a record was logged at (FEED.md §4)
│   ├── locations.py        # the address book (LOCATIONS.md)
│   ├── social.py           # following people, blocks, activity, the Following feed, notifications
│   ├── activity.py         # activity rows and the one visibility clause (SOCIAL.md)
│   ├── invites.py          # invitations to a project or an event
│   ├── push.py             # Web Push (PUSH.md)
│   ├── live.py             # Postgres LISTEN behind the server-sent streams
│   ├── serializers.py      # the standard read shapes (DOMAIN.md)
│   ├── audit.py            # the append-only audit_log
│   └── deps.py             # api_error, pagination
├── alembic/  alembic.ini   # Alembic migrations (alembic upgrade head applies them on boot)
├── public/                 # the PWA — no build step, served by FastAPI StaticFiles
│   ├── index.html  style.css  sw.js  manifest.webmanifest
│   ├── icon.svg  icon-192.png  icon-512.png  apple-touch-icon.png
│   ├── app.js              # boot + hash router + chrome
│   ├── api.js  ui.js       # fetch helper / el(), esc(), widgets
│   ├── name.js  push.js    # a guest's own name before it acts (F8) / Web Push on this device
│   ├── scan.js             # in-app QR scanner (BarcodeDetector + getUserMedia, capability-checked)
│   └── views/              # auth.js projects.js checkin.js catalog.js wallet.js profile.js records.js social.js
├── tests/                  # pytest + httpx2 TestClient (see BUILD_PLAN.md)
├── scripts/                # smoke.py (stdlib-only), seed.py (dev-only), backup.sh, box.sh, pull-backups.sh
├── sim/                    # the simulation: people using the app through its pages (sim/README.md)
├── e2e/                    # Playwright end-to-end tests
├── docs/                   # intent + this design tree
├── Dockerfile  docker-compose.yml  docker-compose.prod.yml  Caddyfile
├── deploy.sh  deploy.known_hosts  .env.example  .dockerignore  .gitignore  requirements*.in/.txt
└── README.md               # quickstart pointing here
```

`requirements.in` names what the app imports when it runs, `requirements-dev.in` what the tests
and the sim add; each is locked with hashes in its `.txt` (README.md).

## Deliberately deferred (do NOT build)

Blockchain/monetary value for tokens · differentiated token rates · groups/orgs ·
in-app messaging or comments · moderation/admin tooling ·
rotating/signed/expiring QR codes, proximity checks, or attestation-based scoring
(CHECKIN_PROOF.md § Non-goals) ·
sending email (an address is only for signing in and being found) · a password reset of its own (by hand, `app/reset_password.py`) ·
offline data sync (shell-only offline) · maps/geocoding
(location is text) · rate limiting & request-size hardening · CI pipeline ·
avatars (UI renders initials) · generic audit table (D18) · account deletion /
soft-delete columns · a `canceled` project status (close covers it; one upgrade
line away) · optimistic concurrency (`version` columns) · animations/branding
polish ("skin it nicely later").

If implementation reveals a genuine gap, follow the framework: record an issue in
`docs/issues/`, choose the smallest resolution, keep moving.

## For the implementing agent

- **Workflow**: documentation → failing tests → code → green → manual verify →
  update docs → commit. Small commits per milestone (BUILD_PLAN.md).
- **The ledger is sacred**: every token movement goes through the three primitives in
  `app/tokens.py` (`mint`, `transfer`, `burn`), each a single DB transaction; nothing else
  writes `token_entries` or `users.balance`. Test this hardest.
- **Escape all user content in the frontend** (`esc()` by convention or
  `textContent`) — this platform has public UGC, unlike the trusted-insider
  reference app.
- When you are given the domain, DEPLOYMENT.md § Runbook is the exact path to live.
