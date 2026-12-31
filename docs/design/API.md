# API Contract

> The complete HTTP surface — 80 endpoints. JSON only, same-origin, no CORS
> middleware (only the static `/.well-known/` files are open to any origin, for NIP-05). Conventions first, then every endpoint. Field constraints live in
> OVERVIEW.md § Constants; read shapes in DOMAIN.md § Standard read shapes.
> A **project** is the durable service project; an **event** is one occurrence of
> it (its own schedule/place/code/status). Per-occurrence actions are event-scoped.

## Conventions

- **Base path** `/api`. Success returns the bare object/array (no envelope);
  create returns **201** with the created resource; delete/logout return **204**.
- **Auth**: `Authorization: Bearer <token>` on every endpoint **except**
  `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/guest`,
  `POST /api/auth/logout`, `GET /api/health`, `GET /api/version`. Missing/invalid/expired token → **401**
  `{"detail": "auth_required" | "invalid_token"}`. Everyone (even a first-time
  visitor) holds a token: a **guest** is a `users` row with `email IS NULL`
  (SERVICE_LOG.md §4), minted by `POST /api/auth/guest`, reusing the whole session
  path. `POST /api/auth/guest` may optionally carry a token (returns it if valid).
- **Errors**: `{"detail": "<snake_case_code>"}`. Codes are machine-readable and
  stable; the frontend maps them to friendly text. FastAPI's native **422**
  validation shape is accepted as-is for malformed bodies.
- **Status codes**: 400 semantic bad request · 401 auth · 403 permission
  (`not_a_leader`, `not_yours`) · 404 `not_found` · 409 state conflict · 413
  `image_too_large` · 507 `photos_full` (past 500 MB of photos in all, on either way in) · 422 body validation; a body with NaN or Infinity is not JSON, refused
  as FastAPI refuses any (`json_invalid`), and a number past what its column holds (a price
  past 2^31) is `out_of_range`, each once for every body (app/main.py).
- **Pagination**: `?limit=` (default 50, max 100) `&offset=` on every list marked 📄.
- **Timestamps**: ISO-8601 UTC in JSON; clients render local time.

## Auth — `app/auth.py`

| Endpoint | Body → Response | Errors |
|---|---|---|
| `POST /api/auth/register` | `{email, password, display_name}` → **201** `{token, user}` (auto-login; email lowercased/trimmed; `display_name` **required** — the public identity) | 409 `email_taken`; 422 pattern/length |
| `POST /api/auth/login` | `{email, password}` → `{token, user}` (also deletes this user's expired sessions — D19) | 401 `invalid_credentials` (same code whether the account exists or not); 429 `too_many_tries`: ten wrong passwords for one email from one address, then that pair is refused, the password unread, until 15 minutes after the first (a success starts over; `convert`'s sign-in too) |
| `POST /api/auth/guest` | `{fresh?}` → **201** `{token, user}`. Silently create an anonymous account (`email`/`password_hash` NULL) with an auto "Adjective Animal" handle + session. **No auth required.** Idempotent-ish: a still-valid bearer, else the session of the `ai_session` cookie, is returned as it is (no spare guest): the cookie is how a page whose storage was emptied gets its person back. `fresh` (the page signed out): the cookie is ignored | — |
| `POST /api/auth/convert` | `{email, password, display_name?, sign_in?}` → `{token, user}`. **Authed as the guest** (D7 / §4). `email` **free** → attach email/password(+display_name) to this same guest row (same id, records intact), its own session ending: the answer's is the device's now; `email` **taken** → verify the existing account's password, MERGE everything of the guest's into it (the account's own copy wins where both have one), retire the guest, return a session for the **existing** account. `sign_in: true` is the merge alone: an email with no account is refused, never attached. Reuses RegisterIn validators | 401 `invalid_credentials` (taken email, wrong password; with `sign_in`, an email with no account too); 409 `not_a_guest` (a real account may not convert); 409 `email_taken` (lost a create race); 422 email/password shape; 429 `too_many_tries` (as `login`) |
| `POST /api/auth/logout` | — → **204** (deletes the presented session row and the cookie's, and clears the cookie) | — |

`user` here = `/api/me` shape below (it now also carries `is_guest`). A guest's
`email` is `null`; `balance` is `0`. bcrypt via the `bcrypt` package;
`bcrypt.checkpw` on login. Token = `secrets.token_hex(32)`; it lasts 400 days from its last use (any authed request moves its expiry, written once a day at most). `register`, `login`, `guest`, `convert` and `GET /api/me` also set it as the cookie `ai_session` (HttpOnly, SameSite=Lax, Path=/api/auth, Max-Age 400 days, Secure over https), which only `guest` and `logout` read.
The `current_user` FastAPI dependency resolves token → session (unexpired) → user
and injects it into every protected handler.

## Users — `app/users.py`

| Endpoint | → Response | Errors |
|---|---|---|
| `GET /api/me` | `{id, email, display_name, bio, balance, created_at, is_guest, name_chosen, name_made_up, notify_activity, follower_count, following_count, qr_token}` (email appears **only** here; `is_guest` = `email IS NULL`; `name_chosen` false only for a guest still under the name made up for it, which the app asks for its own before it acts where others see (SERVICE_LOG.md §4, F8); `name_made_up` true while the name has the made-up shape, whoever holds it, so hours served elsewhere are never logged under it; a guest's email is JSON `null`; `qr_token` is my permanent opaque handle — private view only, so a code is only ever handed out by its owner — CHECKIN_PROOF.md §3) | — |
| `PATCH /api/me` | body `{display_name?, bio?}` → updated me (bumps `updated_at`); a `display_name` put, even the same one, makes `name_chosen` true | 422 |
| `GET /api/me/organized?since=` | What was served at the events of the projects I organize that started at `since` or later: `{people, minutes}` (checked out, me apart). The Me page's line "At your events since July" | - |
| `GET /api/me/participations` | Where I served, newest first (the Me page's **My service**): `[{id, checked_in_at, checked_out_at, minutes, tokens_awarded, tokens_held, auto_checked_out, leads, verified_by, event: {id, project_id, project_title, starts_at, location_text}, leaders: [{id, display_name}]}]`; `leads`: I lead its event (serializers.LEADS), so its held tokens wait for my scan of anyone there; `verified_by` `{id, display_name, at}`: the leader whose scan backs it and that scan's time (serializers.VERIFIER: the first leader of the event who scanned me there, else me, a leader who scanned someone there), null while none has. Each is my participation row as the roster serves it (its times, minutes and tokens, the ones the wallet's earning reads too); `event` the summary a record_card carries and where it was; `leaders` the project's organizers, as `GET /projects/:id` names them. `tokens_held`: tokens waiting for a leader's scan (DOMAIN.md § Tokens need a leader's scan; `tokens_awarded` is what was minted). Still checked in: `checked_out_at`, `minutes`, `tokens_awarded` null | - |
| `GET /api/users/{user_id}` | **user_public** (includes stats; NO balance, NO email) | 404 |

## Projects — `app/projects.py`

A project is the durable umbrella; each occurrence is an **event** (see below).
Project endpoints are project-scoped; per-occurrence actions are event-scoped.

| Endpoint | Notes | Errors |
|---|---|---|
| `GET /api/projects` 📄 | **This is the app's feed** (FEED.md F2). `?scope=upcoming` (default: projects with **≥1 event live for me**: not over, or over while I am still checked in, so whoever stayed late keeps their Check out on Home; card embeds the **soonest** such event; ordered by that event ASC) · `past` (projects with **no** event live for me; card embeds the **most-recent** event, or `null`; ordered by that event DESC) · `mine` (**leaderships ∪ rsvp/participation on any event**; card embeds the soonest event live for me, else the most recent; ordered by it: live ones first, soonest first, then ended, newest first). `&q=` ILIKE on project title/description or any event's location. Returns **project_card[]** (`id, title, min_age, adult_under, who_can_come, cover_image_id, follower_count, event`), the embedded **event_card** carrying the event's own `cover_image_id`, `checkin_opens_at` (§ Check-in), `record_count`, `records` (the **≤2 newest non-hidden record_cards of that event**, the photos the card shows) + the event's turnout (`checked_in_count`: who is here now; `came_count`: everyone who checked in, each person once; `minutes_volunteered`: their finished minutes together, a whole number, as each check-out's `minutes`, so a screen writes a length of time one way) + `going_count` (everyone who RSVPed, Who's coming's count, said before check-in opens) + per-requesting-user state (`is_over, my_rsvp, my_open_participation` (`{id, checked_in_at, attested, backed, leads, leaders}`: `leaders` `[{id, display_name}]`, where no leader's scan backs me and I lead nothing there, the event's leaders (its project's organizers and who an organizer made leader there) checked in there now, or all of them when none is, so Check out can say whom to show my code to first; else `[]`), `my_checkouts`, my_minutes_here, am_leader`; `am_leader`: I lead the event's project, so its screens link me to Who's coming; `my_checkouts` `[{id, checked_out_at, minutes, tokens_awarded, tokens_held, auto_checked_out}]`: my check-outs here, oldest first, `auto_checked_out` when auto-checkout closed one at the planned end, § Check-in), all batched by event id, no N+1 | - |
| `POST /api/projects` | `{title, description?, min_age?, adult_under?, waiver_text?, location_text, starts_at, expected_minutes, volunteers_needed?, lat?, lon?}` → **201** project detail. `volunteers_needed`: how many the first event needs, 1-9999, shown beside who is going; no cap. Who can come: `min_age` the youngest age, `adult_under` the age under which a volunteer comes with an adult, each 1-99, `adult_under` above `min_age` (422 on that field). In one tx: insert project, owner into `project_leaders`, waiver v1 (`waiver_text` or `DEFAULT_WAIVER` — placeholder marked *not legal advice*), and the **first event** (fresh `checkin_code`, status `open`, optional coordinates) | 422 |
| `GET /api/projects/who-can-come` | `?min_age=&adult_under=`, each optional → `{who_can_come}`, the line those ages read as (null for neither), refused as a create refuses them (422 on that field). New and Edit project say it under the ages as they are typed | 422 |
| `GET /api/projects/{id}` | Detail: `id, title, description, min_age, adult_under, who_can_come` (the line a listing leads with, "Ages 12 and up, under 16 with an adult", "All ages, under 18 with an adult", null when neither is set; `serializers.who_can_come`, as on its card and its shared link)`, owner {id,display_name}, leaders[] {id,display_name}, image_ids[], cover_image_id, primary_image_id` (cover: primary else first by id, or null)`, waiver {id,version,text}` (current)`, am_leader, is_following, follower_count, events[]`, each an **event_detail** (`id, starts_at, location_text, expected_minutes, volunteers_needed, status, is_over, checkin_opens_at, cover_image_id, image_ids[], checked_in_count, came_count, minutes_volunteered, going_count, my_rsvp, my_open_participation, my_checkouts, my_minutes_here, am_leader` + `checkin_code` **only when `am_leader`**), ordered not-over ASC then over DESC | 404 |
| `PATCH /api/projects/{id}` | Leader only. `{title?, description?, min_age?, adult_under?, waiver_text?}` (`null` clears an age; the ages as they will stand are held to `adult_under` above `min_age`) — a **changed** `waiver_text` INSERTs waiver v(n+1) (I5). Event fields are edited per event, not here | 403 `not_a_leader`; 404; 422, `adult_under_not_above_min_age` |
| `POST /api/projects/{id}/events` | Leader. `{location_text, starts_at, expected_minutes, volunteers_needed?, lat?, lon?}` → **201** **event_detail** for the new occurrence (fresh `checkin_code`, status `open`) | 403 `not_a_leader`; 404; 422 |
| `POST /api/projects/{id}/leaders` | Leader. `{email}` → **201** leaders list (display names only, never the email). The one added is told in their bell and on their phone (SOCIAL.md S24) | 403; 404 `not_found` (project), `user_not_found`; 409 `already_leader` |
| `DELETE /api/projects/{id}/leaders/{user_id}` | Leader. Owner cannot be removed | 403; 409 `cannot_remove_owner`; 404 `not_found` (project, or not a leader of it), `user_not_found` |
| `GET /api/projects/{id}/invitable` 📄 | **person_card[]** + `invited` — everyone in my follow graph (both directions) who has not blocked me, alphabetically, each flagged with whether I already invited them here (SOCIAL.md §5b) | 404 |
| `POST /api/projects/{id}/invite` | `{user_ids: [...]}` → `{invited: n}` — n is how many were actually NEW. Anyone outside my graph, anyone who blocked me, and anyone I already invited is silently skipped: a stale picker must never make the button fail at somebody | 404 |
| `GET /api/events/{id}/invitable` 📄 · `POST /api/events/{id}/invite` | The same pair, scoped to ONE occurrence: "come on Saturday" rather than "come to this project". Independent of project invitations, and of other events of the same project. An event that is over takes none (`event_over`) | 404; 409 `event_over` (invite) |
| `POST /api/projects/{id}/follow` | Follow the project. Idempotent (`ON CONFLICT (user_id,project_id) DO NOTHING`). → `{is_following: true, follower_count}` | 404 |
| `DELETE /api/projects/{id}/follow` | Unfollow. Idempotent. **200** (not 204 — the frontend needs the fresh count) → `{is_following: false, follower_count}` | 404 |

## Events — `app/events.py`

The per-occurrence surface. **Leader** = a `project_leaders` organizer of the
event's project (resolved event → project_id).

| Endpoint | Notes | Errors |
|---|---|---|
| `GET /api/events/candidates` | **Which event am I at?** (FEED.md §4). `?lat=&lon=` (both optional) → `{match: event_candidate\|null, candidates: event_candidate[]}` — `match` is what a record posted *right now* would attach to; `candidates` is every event in its live window ranked the same way (in-progress first, then closest start; geo candidates carry `distance_km`). Powers the log screen's "Posting to…" line and its picker | — |
| `GET /api/events/{id}` | **event_detail** (incl. `lat`/`lon`) + `project {id, title, cover_image_id, organizers: [{id, display_name, is_following}]}` summary + `waiver {id,version,text}` (the project's current) + `am_leader` | 404 |
| `GET /api/events/{id}/calendar.ics` | **Add to calendar**: the event as an iCalendar file (`text/calendar`), its project's title, `location_text`, start, planned end and `{scheme}://{host}/#/events/{id}`. No session, as a phone's calendar opens the link itself | 404 |
| `PATCH /api/events/{id}` | Leader. `{starts_at?, location_text?, expected_minutes?, volunteers_needed?, lat?, lon?}` (`volunteers_needed: null` clears it) → event detail + `told`, how many coming a new time or place was news to (SOCIAL.md S20). The only way to correct an occurrence's time/place, and how a leader pins its coordinates for geo matching (`lat`/`lon` must be sent together; both `null` clears them) | 403 `not_a_leader`; 404; 422 |
| `POST /api/events/{id}/rsvp` | RSVP any time the event is **not over**. Idempotent (`ON CONFLICT (event_id,user_id) DO NOTHING`). → event detail | 404; 409 `event_over` |
| `DELETE /api/events/{id}/rsvp` | **Take my RSVP back** while the event is not over: deletes the `rsvps` row and, in the same tx, its `rsvp` activity (SOCIAL.md S-I5), so it leaves Who's coming, the Following feed, my page and the bell. Idempotent. Refused to someone with any participation here (they came) → event detail | 404; 409 `event_over`; 409 `already_checked_in` |
| `POST /api/events/{id}/checkin` | **The event's own check-in** (no QR): `{waiver_id}`, the waiver the person agreed to on the event's check-in screen (`#/events/:id/checkin`), through the gate in § Check-in. An ASSERTED check-in, "I say I was here": `attested = false` unless a sighting already exists (CHECKIN_PROOF.md §5.4). Ensures an RSVP row, then inserts a participation pinned to that waiver (I6). Re-check-in after checkout is fine while check-in is open. → event detail | 404; the gate's errors; 409 `already_checked_in` |
| `GET /api/events/{id}/rsvps` | Leader only. Everyone who RSVP'd, oldest-first: `[{user: {id, display_name}, is_leader, is_organizer` (an organizer of the event's project)`, is_checked_in` (open participation exists)`, has_participated` (any participation)`, is_attested` (a sighting exists for them at this event)`, created_at}]` | 403 `not_a_leader`; 404 |
| `POST /api/events/{id}/rsvps/{user_id}/leader` | Leader only. `{is_leader: bool}` sets the event-leader **designation** (a flag with no powers yet — NOT `project_leaders`). → updated rsvps list | 403 `not_a_leader`; 404 `not_found` (that user never RSVP'd) |
| `POST /api/events/{id}/close` | Leader. `open → completed`; checks out ALL open participations (capped math; minted or held, as at any check-out) in the same tx. Also how an event that never happened is ended: zero-minute participations mint 0. Before the start, with nobody checked in, it calls the event off (`called_off`, SOCIAL.md S20). → event detail + `told`, how many coming that was news to | 403; 404; 409 `event_not_open` |
| `POST /api/events/{id}/code/regenerate` | Leader. New `checkin_code` (old QR instantly dead) → `{checkin_code}`, while the event is not over: once it is, the code stays | 403; 404; 409 `event_over` |
| `GET /api/events/{id}/qr.svg` | Leader. `image/svg+xml` QR of `{scheme}://{host}/#/c/{checkin_code}` — **origin = `request.url.scheme` + Host**. Behind Caddy the scheme is https (uvicorn `--proxy-headers`); on the dev LAN it is honestly `http://<ip>:8000` | 403; 404 |
| `GET /api/events/{id}/my-qr.svg` | **My personal QR for this event** — `image/svg+xml` of `{scheme}://{host}/#/s/{my qr_token}/{id}` (same origin rule). Any **attendee** (an RSVP or a participation), not just leaders: this is the code *I* show other people so they can check in off me. Static and printable (CHECKIN_PROOF.md P5) | 403 `not_attending`; 404 |
| `GET /api/events/{id}/roster` | Leader. `{participations, checked_in_count}`: every participation at the event, not paged (one event's people, as `GET /rsvps`; the lead screen and the printed roster are the whole of who came), newest-first, with `{id` (**participation id, the per-row Check-out button posts it**)`, user: {id, display_name}, checked_in_at, checked_out_at, minutes, tokens_awarded, tokens_held, auto_checked_out` (the app checked them out at the planned end, § Check-in)`, attested, waiver_version}` (the version of the waiver they agreed to; checking in is the agreement, I6, so it was agreed at `checked_in_at`) | 403; 404 |
| `GET /api/events/{id}/roster/stream` | Leader. **Server-sent events** (`text/event-stream`, FastAPI's `EventSourceResponse`): `event: roster` once on connect, then once each time the event's participations or RSVPs change (a check-in, a check-out, a scan, a close, an RSVP made or taken back: triggers on `participations` and `rsvps` NOTIFY Postgres channel `roster`, migrations 0018 and 0019; `app/live.py` listens, one connection a process). Carries no roster: the lead screen then fetches `GET /roster`. Between changes only a keepalive comment (`: ping`, 15 s). At each change it asks again whether this session leads the event, and ends once it does not (signed out, or taken off the project), as `/me/stream` ends once its session is gone; otherwise it never ends by itself, so uvicorn runs with `--timeout-graceful-shutdown 3` | 403; 404 |

## Check-in — `app/checkin.py`

The QR encodes a URL, so the volunteer's **native camera** opens the PWA at
`#/c/{code}`; a check-in code belongs to an **event**. The frontend then drives:

**The gate.** A check-in is the person's own signature, made at the event: tapping I agree
there signs the waiver. All three check-ins (the event's button, the event's code, a person's
code) POST `{waiver_id}`: the id of the waiver their landing screen showed them and
they tapped I agree to. The participation records it (I6). One gate,
`projects.agreed_waiver_id`, refuses the check-in, in this order:

| Refusal | When |
|---|---|
| 409 `event_over` | the event is over |
| 409 `checkin_not_open` | before check-in opens: `CHECKIN_OPENS_BEFORE` (`app/serializers.py`) ahead of `starts_at`, which every event_card carries as `checkin_opens_at` |
| 422 `waiver_not_agreed` | no `waiver_id` |
| 409 `waiver_changed` | the `waiver_id` is not the project's current waiver (it was edited while they read it): read the new one and agree again |

Each of the three, in its tx, first checks the person out of any other event they are still
checked in at (DOMAIN.md, one check-in open at a time), and the participation it answers with
carries those as `checked_out_elsewhere`: a list, each as `my_checkouts` gives a check-out
(`id, checked_out_at, minutes, tokens_awarded, tokens_held, auto_checked_out`) with its `event_id` and the
project's `title`, so the check-in screen says it (empty when there were none).

| Endpoint | Notes | Errors |
|---|---|---|
| `GET /api/checkin/{code}` | Resolve a scanned code → `{event: event_card, project: project_card (embedding that event), waiver: {id, version, text}, my_open_participation \| null}`. The event may be over, its leader's close included: a closed event's code is still its code, and the screen says it is over | 404 `invalid_code` (a code no event has) |
| `POST /api/checkin/{code}/agree` | **The signature.** `{waiver_id}` → **201** participation (carries `event_id`, `backed` and `leads`, as `my_open_participation`). One tx: re-validate code, pass the gate, ensure an RSVP row (idempotent, so QR check-ins appear in the organizer's RSVP list), insert participation pinned to the agreed waiver. Leaders check in through this same endpoint | 404 `invalid_code`; the gate's errors (409 `event_over` once it is over, closed or not: I11); 409 `already_checked_in` |
| `POST /api/participations/{id}/checkout` | Self **or** leader of the event's project. Joins participation → event for `expected_minutes`; runs the checkout math from DOMAIN.md (half-up minutes, capped tokens, then minted or held by § Tokens need a leader's scan) in one tx → updated participation incl. `minutes`, `tokens_awarded`, `tokens_held`, `auto_checked_out` (false), `backed` and `leads`. Once the event has run to twice its planned time, auto-checkout has already closed it (below): 409 | 403 `not_allowed`; 409 `already_checked_out`; 404 |

**Auto-checkout** (OVERVIEW.md D6b, `tokens.auto_checkout`). Every request to the
API (all but `/version`, `/health` and `/me/stream`) first checks out each participation still open
once its event has run to the mint cap (`starts_at + MINT_CAP × expected_minutes`,
twice its planned time), as of the planned end (`starts_at + expected_minutes`), by the
checkout math (DOMAIN.md § Checkout math): `auto_checked_out = true`, its audit row's
actor null. So what any request reads is already past it, with no timer and no client
polling, on the database's `now()`. Until the cap nothing closes by itself and a
person's own tap counts to the tap; after it, their tap answers 409
`already_checked_out` and their screen shows it in `my_checkouts` (`auto_checked_out`).

Every check-in and check-out is recorded to the internal append-only **audit log**
(`audit_log` table) in the same tx as the change, carrying both `event_id` and
`project_id` — no public endpoint yet.

## Peer check-in (scan) — `app/scan.py`

The **attested** layer (CHECKIN_PROOF.md). Everything above records what someone
*says*; this records what someone *else's code* corroborates. A person's QR is a
plain URL — `{scheme}://{host}/#/s/{qr_token}/{event_id}` — so it resolves through
the in-app scanner **and** any phone's native camera, and it is static enough to
print and pin to a wall.

| Endpoint | Notes | Errors |
|---|---|---|
| `GET /api/scan/{qr_token}/{event_id}` | Resolve a scanned personal QR → `{person: {id, display_name}, is_self, event: event_card, project: project_card, waiver: {id,version,text}, my_open_participation \| null, already_attested, can_back}` (`already_attested` = *this* pair has already been recorded at this event; `can_back` = the event is over and my confirm would back this person, as below; `is_self` = I scanned my own code — resolve still 200s so the UI can say something kind, only `confirm` refuses) | 404 `invalid_qr` (unknown token **or** event, **or** a person not going to that event: their code is shown only for an event they go to, so their token with another event's id is no code). An event that is over resolves, as on `GET /api/checkin/{code}` |
| `POST /api/scan/{qr_token}/{event_id}/confirm` | **The peer check-in**, one tx: append `attestations(event, scanner=me, subject=person)` (`ON CONFLICT DO NOTHING`: a re-scan is a no-op); ensure RSVPs for both; `{waiver_id}`: check the **scanner** in against the waiver the confirm screen showed them, through the gate above (their tap is their signature), or flip their open participation to `attested`; flip the **subject's** open participation to `attested` if they have one, never create one for them (I14); a leader's scan also releases the tokens held on closed check-ins it now backs (DOMAIN.md § Tokens need a leader's scan; `audit_log` ← `token_release`); `audit_log` ← `check_in` (if created) + `attest`. → **201** `{participation` (with `backed` and `leads`)`, person, attested: true}`. Once the event is over, a leader of it (an organizer, or an RSVP made its leader) scanning someone who checked in there, no body: the attestation, the release and `attest` only, checking no one in → **201** `{participation: null, person, attested: true, released}` (the tokens it gave them); anyone else, or a person who never checked in there, the gate's 409 `event_over` | 404 `invalid_qr`; 409 `self_scan`; the gate's errors |

A scan of someone who has not checked in yet is still stored: the sighting is real
when it happens, and it upgrades their participation to `attested` the moment they
do check in (CHECKIN_PROOF.md P8 / §5.4).

## Tokens — `app/tokens.py`

| Endpoint | Notes | Errors |
|---|---|---|
| `GET /api/tokens/ledger` 📄 | Entries where I'm `from` or `to`, newest-first, with counterparty `{id, display_name}` resolved, `direction: in\|out`, and what it was for: `event` `{id, project_title}` and `minutes` for an earning (its participation), `item` `{id, title}` for a burn or a tip on a catalog item, each `null` otherwise. `sender_blocked` (SOCIAL.md S22): on a received tip whose note is from someone who does not follow me, whether I have blocked them, else `null`. A `burn` has **no counterparty** (`null`) — the tokens went nowhere; the client names the item instead | — |
| `POST /api/tokens/tip` | `{to_user_id \| to_email (exactly one), amount, note?, catalog_item_id?}` → **201** entry. UI buttons (profile/need pages) use `to_user_id`; the wallet's free-form send uses `to_email`. Responses never echo an email. `transfer(kind='tip')` — covers tipping AND donating to a need | 404 `user_not_found`; 404 `not_found` (no such `catalog_item_id`); 409 `insufficient_balance`; 409 `cannot_tip_self`; 422 amount < 1, not-exactly-one recipient, or a note over 10000 characters |

## Catalog — `app/catalog.py`

| Endpoint | Notes | Errors |
|---|---|---|
| `GET /api/catalog` 📄 | `?kind=offer\|need` `&q=` `&mine=1` `&poster={user_id}` (their page's offers) `&status=active` (default) — **item_card[]**, newest-first | — |
| `POST /api/catalog` | `{kind, title, description?, price_tokens?, quantity?, open_until?}` → **201** detail. `price_tokens` required (≥0) for offers, forbidden for needs (422 `price_on_need` / `price_required`). `open_until`, an instant: past it the listing closes, as its poster's close would (`catalog.close_ended`, run first in every request as `auto_checkout` is); one already come is 422 `open_until_past` | 422 |
| `GET /api/catalog/{id}` | Detail: card + `description`, `image_ids[]`, `my_claim \| null`, `redeemed_count` + `burned_tokens` (poster only) | 404 |
| `PATCH /api/catalog/{id}` | Poster. `{title?, description?, price_tokens?, quantity?, open_until?, status?}` (`open_until: null` clears it) (status `closed` to end it; price changes don't touch existing claims — snapshot rules) | 403 `not_yours`; 404; 409 `quantity_exhausted` (left active with a quantity of 0); 422 `open_until_past` (left active with its time come), `price_on_need` / `price_required` |
| `POST /api/catalog/{id}/claim` | **Claiming settles.** One tx: lock the item → re-check active, and its `open_until` not come → `burn(claimant, price, claim_id)` (price 0 = no entry) → decrement quantity, close at 0 → **201** claim already `redeemed` with `decided_at`. After the commit the poster is told: it is in their notifications (`kind: "claimed"`, SOCIAL.md S18) and buzzes their devices. Active, in-quantity **offers only**; needs 409 `not_claimable`; own item 409 `own_item` | 404; 409 `item_closed`, `insufficient_balance` |
| `GET /api/claims` 📄 | `?role=claimant` (default: what I redeemed) `\|poster` (what was redeemed from me) `&status=` — with item + counterparty summaries | — |

There is no accept, decline or cancel: a listing is binding until the poster
withdraws it (T6), so no one is waiting on a decision. Pre-T11 claims left in
`declined` / `canceled` still read back; nothing writes those states now.

Coupons need no special mechanics: an offer titled "50% off X" priced at N tokens
— the redeemed-claim screen is the proof the claimant shows the business
(description carries redemption terms). Fulfillment is off-platform trust (D8/D9b).

Service offers (a dentist's hours, in interpreted-mvp.md) are **not** an earning route: the
claimant's tokens are destroyed, not paid over, so posting an offer converts
tokens into evidence of generosity rather than income (T4/T5). Minting is
exclusive to project service (D7): at checkout, or at a leader's scan that releases held tokens; a business that wants tokens for itself earns
them the same way everyone does — by showing up to a project and checking in.

## Service records — `app/records.py`

One record = one photo + one caption, authored by whoever you currently are (guest
or real — SERVICE_LOG.md §4). It creates no participations and moves no tokens,
but it **belongs to an event** (FEED.md): the server resolves which one from the
author's check-in / RSVP / GPS + time, and the event's project card carries its
latest two. All endpoints require a token (a guest's counts). Returns
**record_card** (`id, author {id, display_name, is_guest}, caption,
photo_image_id, created_at, cheer_count, i_cheered, event`) — the author **never**
exposes an email, and the record's `lat`/`lon`/`match_reason` are never served.

| Endpoint | Notes | Errors |
|---|---|---|
| `POST /api/service_records` | `{caption, content_type, data_base64, event_id?, lat?, lon?}` → **201** record_card. One tx: resolve the event (FEED.md §4 — `explicit` > `checked_in` > `participated` > `rsvp` > `nearby` > none), insert the record with `event_id`/`match_reason`, then its photo (`entity='service_record'`, `is_primary`), then bootstrap the event's coordinates if it had none. Caption 1–280 (stripped); photo reuses the 10 MB / content-type / 507 `photos_full` gate. Rate-limited to ≤ 20 records / author / hour | 404 `event_not_found` (explicit id); 422 `bad_content_type`; 413 `image_too_large`; 429 `rate_limited` |
| `GET /api/service_records` 📄 | `?scope=all` (default, every visible record) `\|mine` (the caller's own, attached or not) `\|unattached` (mine, `event_id IS NULL` — the loose log entries F7 leaves on the author's own page). `&event_id=` narrows any scope to **one event's feed** — what the event page renders. Newest-first, **excludes `hidden`**. Author, cheers, photo and event are batched by record id (no N+1) | — |
| `GET /api/service_records/{id}` | → record_card (share target / detail) | 404 `not_found` (absent **or** hidden) |
| `PATCH /api/service_records/{id}` | **Author only.** `{event_id}` — attach, re-attach, or (with `null`) detach; `match_reason` becomes `explicit`. The remedy when the auto-match guessed wrong or found nothing → record_card. Targets are bounded like an explicit create: an event still collecting photos, or one the author has been to | 403 `not_yours`; 404 `not_found`, `event_not_found`; 409 `event_not_attachable` |
| `DELETE /api/service_records/{id}` | **Author only** → **204**. Cascades cheers/reports (FK); the polymorphic image is removed in the same tx | 403 `not_yours`; 404 |
| `POST /api/service_records/{id}/cheer` | Add my 🙌. Idempotent (`ON CONFLICT DO NOTHING`) → `{cheered: true, cheer_count}` | 404 |
| `DELETE /api/service_records/{id}/cheer` | Remove my 🙌. Idempotent → `{cheered: false, cheer_count}` | 404 |
| `POST /api/service_records/{id}/report` | `{reason?}` → **204**. Idempotent per user (`UNIQUE(record_id,user_id)`). At **3 distinct** reporters the record auto-sets `hidden=true` (dropped from all feeds). Guests may report | 404; 422 a reason over 1000 characters |

**Moderation is MVP-light (a known gap, §9):** report + `hidden` flag + author
delete; no admin UI yet (unhide is a manual DB flag). The 10 MB image cap, the
content-type allowlist, the caption cap, and the per-hour rate limit are the spam
floor.

## Social — `app/social.py`

Person -> person (SOCIAL.md). Following decides whose activity reaches my feed
and my bell; **blocking is a one-way visibility mute that keeps the follow**.
Every activity read composes the one visibility clause in `app/activity.py`:
*someone I have blocked never sees my activity*.

| Endpoint | Notes | Errors |
|---|---|---|
| `POST /api/users/{id}/follow` | Idempotent → `{is_following: true, follower_count}` | 404; 409 `cannot_follow_self` |
| `DELETE /api/users/{id}/follow` | Idempotent → `{is_following: false, follower_count}` | 404 |
| `GET /api/users/{id}/followers` 📄 | **person_card[]**. `?sort=recent` (default) `\|name`; an unknown value falls back to `recent` rather than erroring, so a stale client still gets a sane list | 404 |
| `GET /api/users/{id}/following` 📄 | **person_card[]**, same `?sort=`; on my own list with `?since=`, each also `minutes_since`, what they served at events that started then or later (none for one who blocked me) | 404 |
| `POST /api/users/{id}/block` | Mine only, idempotent → `{is_blocked: true}`. **Never touches `user_follows`** — they stay a follower (S4) | 404; 409 `cannot_block_self` |
| `DELETE /api/users/{id}/block` | Idempotent → `{is_blocked: false}`. Restores everything, because blocking only ever filtered reads | 404 |
| `GET /api/users/{id}/activity` 📄 | **activity_card[]**, newest first. A viewer they blocked gets an empty stream — no error, no banner | 404 |
| `GET /api/users/{id}/upcoming` | Their **current status**: not-over events they have an RSVP or participation for, soonest first, each `{event_id, project_id, project_title, starts_at, location_text, is_here_now}`. Sits above their history on their page. Same block filter — a blocked viewer gets `[]` | 404 |
| `GET /api/feed/following` 📄 | **activity_card[]** from everyone I follow, never my own. Powers home's Following tab. `?q=` matches the **person** or the **project** — the home screen's one search box searches whichever tab you are on. Applied after the block filter, never instead of it | — |
| `GET /api/notifications` 📄 | `{unread, items}` from the sources SOCIAL.md §4 names, merged newest-first: notifiable activity (`rsvp`, `checked_in`) from my followees, **invitations addressed to me** (`kind: "invited"`, carrying `project`), and **claims on my offers** (`kind: "claimed"`, carrying `item {id, title}`), among them. `unread` counts them after my watermark, and is 0 when `notify_activity` is off | — |
| `POST /api/notifications/seen` | Moves the watermark to now → `{unread: 0}`. The items stay readable — seen is not a delete | — |
| `GET /api/me/stream` | Any session, a guest's too: **an open page's stream** (server-sent events, as the roster's). On connect, once it has counted: `event: version` (the build, `/version`'s) and `event: unread` (the bell's count, `/notifications`' `unread`); then `unread` each time it changes. Triggers on every table the count reads NOTIFY channel `bell` with each person a row could move (migration 0022), wide and unfiltered; the stream counts afresh, its session included, two streams at a time a process (a wake of every open page queues, leaving the pool to requests), and sends only a count unlike the last it sent. Once the session is gone it ends at that count; a count that fails (the database away) ends it with one line in the log, and the page backs off. The page holds it only while seen (`watch()`); a deploy reloads open pages as they reconnect to the new build | 401 |

`GET /api/users/{id}` additionally carries `is_following`, `is_blocked`,
`follower_count`, `following_count`; `PATCH /api/me` accepts `notify_activity`.

## Push — `app/push.py`

Web Push (PUSH.md): notifications on the phone with the app closed. No config —
the VAPID pair is minted on first use and kept in `app_keys`. Recipients are
**exactly** the bell's (`SOCIAL.md` S6/S7), and sending happens off the request
path, so a push can neither slow down nor roll back the action it announces.

| Endpoint | Notes |
|---|---|
| `GET /api/push/key` | `{public_key}` — the application server key a browser needs to subscribe. Stable forever; regenerating would mute every existing device |
| `POST /api/push/subscribe` | `{endpoint, p256dh, auth}` → **201** `{subscribed: true}`. Idempotent on the endpoint, which IS the device: re-subscribing moves it to the current user. The endpoint is on a browser's push service (PUSH.md P10), else **422** |
| `POST /api/push/unsubscribe` | `{endpoint}` → `{subscribed: false}`. Idempotent, and only ever removes *my* device |
| `GET /api/push/status?endpoint=` | `{subscribed}` — the browser knows it holds a subscription; only the server knows whether we still do |

A subscription rejected as gone (404/410) is deleted on the spot: self-healing,
no cron.

## Logged hours: `app/hours.py`

| Route | Notes |
|---|---|
| `POST /api/hours` | `{served_on, minutes, organization, what, reflection?, supervisor, supervisor_contact?}` (a day not past tomorrow, 1 to 1440 minutes, `what` up to 280, `reflection` up to 2000, the contact an email or a phone; a blank reflection or contact is none) -> 201 the owner's shape, `confirm_token` and `confirmed: null` included. 429 `rate_limited` past 20 an hour |
| `GET /api/me/hours` | Mine, the latest day first: that shape, `confirmed` being `{name, title, organization, phone, minutes, at}` once confirmed (`minutes` the hours they confirmed) |
| `GET /api/hours/{id}/qr.svg` | The entry's confirm link as a QR code (the check-in codes' origin rule), for the supervisor beside her to scan; mine only (404 `not_found` otherwise) |
| `DELETE /api/hours/{id}` | 204, mine only (404 `not_found` otherwise), confirmed or not; its link then finds nothing |
| `GET /api/hours/confirm/{token}` | No account needed. `{person: {id, display_name}, served_on, minutes, organization, what, supervisor, mine, confirmed}`; never the supervisor's contact; `mine` is the entry's id when opened on its owner's own session, else null. 404 `not_found` for an unknown token |
| `POST /api/hours/confirm/{token}` | `{name, title, organization, phone, minutes?}` (`minutes`: the hours the supervisor saw, 1-1440, fewer or more than logged; none: as logged), once, with or without a session (a guest's is kept as `confirmer_user_id`) -> the view above; the owner's bell and phone are told (SOCIAL.md S19). The view never carries the `reflection`. 403 `own_hours` from the owner's own session; 409 `already_confirmed` |

Logged hours earn no tokens and show on no public page.

## Locations — `app/locations.py`

The address book the app builds itself (LOCATIONS.md). Every `location_text` sent
to an event writer upserts a location, matched on a normalized key, and links the
event to it; an event with no coordinates **inherits the venue's**, which is what
makes FEED.md's `nearby` matching work for a brand-new event at a known address.
There is no create/update/delete surface — the list is a side effect.

| Endpoint | Notes | Errors |
|---|---|---|
| `GET /api/locations` | `?q=` → **location_suggestion[]** (`id, label, event_count`), max 10. Prefix matches first, then substring; most-used first within each, then most recently used. No `q` → the venues most in use, so focusing an empty address field already helps. Matching is case- and spacing-insensitive; **coordinates are never served** (L5) | — |

## Images — `app/images.py`

| Endpoint | Notes | Errors |
|---|---|---|
| `POST /api/images` | `{entity: 'project'\|'catalog_item'\|'event'\|'service_record', entity_id, content_type, data_base64, is_primary?}` → **201** `{id}`. Only that entity's manager may upload — a project/event's **leader** (403 `not_a_leader`), a catalog item's **poster** or a service record's **author** (403 `not_yours`). Decoded size ≤ 10 MB, 500 MB in all. **Cover:** if the entity has no primary yet the new image becomes primary automatically; `is_primary:true` force-sets it (unsetting the others in one tx). Usually not called directly for a record — `POST /api/service_records` attaches the photo in one shot | 403; 413 `image_too_large`; 422 `bad_content_type`; 507 `photos_full` |
| `GET /api/images/{id}` | Raw bytes, correct `Content-Type`, `Cache-Control: private, max-age=86400`. Auth required (D12): the frontend fetches with Bearer + blob URL. A record's photo answers as the record does | 404 (a hidden record's photo too) |
| `POST /api/images/{id}/primary` | Entity leader/poster only. Sets this image as the entity's cover and unsets the others in one tx → `{id, entity, entity_id, is_primary}` | 403; 404 |
| `DELETE /api/images/{id}` | Uploader or entity leader/poster → **204** (hard delete — nothing references image rows). Deleting the primary is fine — the cover falls back to the first remaining by id | 403; 404 |

## Health — `app/main.py`

| Endpoint | Notes |
|---|---|
| `GET /api/health` | No auth. `{ok: true, db: true}` (runs `SELECT 1`; db failure → 503 `{ok: false, db: false}`). Compose healthcheck + smoke probe target |
| `GET /api/version` | No auth. `{version}`: the build, the commit deploy.sh shipped (`VERSION`), else when the process started (dev). An open page hears it from `/me/stream` and reloads on a new one |

Every other path is the PWA from `public/`, sent with `Cache-Control: no-cache`, and FastAPI's own `/docs`, `/redoc` and `/openapi.json`. A path that is no file and has no dot in its last part, a link with its `#` dropped (`/projects/1`), redirects (307) to the app at that route (`/#/projects/1`); an unknown `/api` path stays 404.

## Permission model (summary)

| Actor on resource | May |
|---|---|
| Any authed user (incl. **guest**) | Browse everything; create projects (with a first event); check in via a valid code; RSVP/self check-in to an event; check **self** out; tip; claim offers; edit own profile; **log service records, cheer, and report** |
| Project **leader** (incl. owner) | All project edits, add events, and per-event QR/code/roster/close, check out anyone there, event-leader designation; add/remove leaders; project images |
| Project **owner** | Leader powers; irremovable as leader |
| Item **poster** | Edit/close item, see who redeemed it, item images. **May not refuse a claim** (T6) |
| Record **author** | Delete own service record, manage its image |
| **Nobody** | Mutate ledger entries, waiver rows, others' profiles (no admin exists in MVP — D-deferred) |
