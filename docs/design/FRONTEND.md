# Frontend — PWA Spec

> A no-build vanilla-JS PWA (D4): plain ES modules served straight from
> `public/`, a hash router, `el()` template-literal rendering, a small service
> worker (shell cache + push). The shape is copied from the deployed home-keep app;
> the deltas are the router (QR deep links), module file-split, mandatory output
> escaping (public UGC!), and a dark-mode token override.

## Files (all must appear in the SW `ASSETS` list)

```
public/
├── index.html              # shell: PWA meta, header, nav, <main id="view">, one module script
├── views/hours.js          # hours served anywhere: #/hours/new, #/hours/:id, #/confirm/:token
├── style.css               # :root tokens + component vocabulary (see § Look)
├── app.js                  # boot, hash router, chrome/nav state, SW registration
├── api.js                  # api() fetch helper — Bearer header, 401 clears the session, 204→null; apiBlobURL(); watch() (server-sent events)
├── ui.js                   # el(), esc(), fmt helpers, addForm(), resizeImage(), imagesStrip(), install flow
├── name.js                 # nameFirst(): a guest not yet asked for a name is asked before a public act
├── views/auth.js           # the account card (Create account / Sign in) and its #/login, #/register screen
├── views/records.js        # service log: the record CARD (reused by the feed + event pages), log (photo + caption + event), record detail
├── views/projects.js       # projects list (#/projects), project detail (+ its events), create, event detail, per-event lead hub (QR + roster)
├── views/checkin.js        # the #/c/{code} landing (event code), the #/s/{token}/{event} landing (peer scan), #/events/:id/checkin, #/scan
├── scan.js                 # in-app QR scanner: BarcodeDetector + getUserMedia overlay, graceful "unavailable"
├── push.js                 # Web Push: which of the five states this device is in, subscribe/unsubscribe (PUSH.md)
├── views/catalog.js        # list (offers|needs tabs), detail, create/edit, redemptions
├── views/wallet.js         # balance, ledger, claim receipts (both roles), tip form
├── views/profile.js        # a person's page (+ Follow, Tip), Me (guest or account: edit, My service, My log, Dark mode)
├── views/social.js         # activity cards + feeds, followers/following lists, the bell's #/notifications, the phone card
├── sw.js  manifest.webmanifest
└── icon.svg  icon-192.png  icon-512.png  apple-touch-icon.png
```

Target ≈ 2 000–2 500 lines total. If a file crowds 500, split a view — never add
a build step.

## Router (the one structural addition)

Hash-based so no server fallback is needed and QR URLs deep-link on any phone:

```js
// app.js — route table maps location.hash to view functions
const routes = [
  [/^#\/$/,                    projects.listView],   // HOME = THE feed: projects + their photos
  [/^#\/log$/,                 records.logView],     // log a service (photo + caption)
  [/^#\/log\/(\d+)$/,          records.logView],     // …straight to a named event
  [/^#\/r\/(\d+)$/,            records.recordView],  // one record (share / deep link)
  [/^#\/login$/,               auth.convertView, AUTH], // the account card: Sign in
  [/^#\/register$/,            auth.convertView, AUTH], // same screen, on Create account
  [/^#\/projects$/,            projects.listView],   // the same screen as #/ (legacy path)
  [/^#\/projects\/new$/,       projects.newView],
  [/^#\/projects\/(\d+)$/,     projects.detailView], // durable project + its events
  [/^#\/events\/(\d+)\/lead(?:\/(coming))?$/, projects.leadView], // per-event lead hub (QR/roster/close); /coming opens at Who's coming
  [/^#\/events\/(\d+)\/checkin$/, checkin.eventCheckinView], // the event's own check-in (waiver + I agree)
  [/^#\/events\/(\d+)$/,       projects.eventDetailView], // one occurrence (optional deep link)
  [/^#\/c\/(.+)$/,             checkin.checkinView], // QR landing (resolves an event); loose, so a mangled code gets the invalid card
  [/^#\/s\/([^/]+)\/(\d+)$/,   checkin.scanView],    // PEER QR landing (a person + an event)
  [/^#\/scan$/,                checkin.scanEntryView], // the app bar's scanner (check in from anywhere)
  [/^#\/catalog$/,             catalog.listView],
  [/^#\/catalog\/(needs)$/,    catalog.listView],    // …opened on Needs (the wallet's way to give)
  [/^#\/catalog\/new$/,        catalog.newView],
  [/^#\/catalog\/(\d+)$/,      catalog.detailView],
  [/^#\/wallet$/,              wallet.walletView],
  [/^#\/me$/,                  profile.meView],
  [/^#\/u\/(\d+)$/,            profile.userView],
  [/^#\/u\/(\d+)\/followers$/, social.followersView], // the list Block lives on
  [/^#\/u\/(\d+)\/following$/, social.followingView],
  [/^#\/notifications$/,       social.notificationsView], // the bell's screen
];
// render(): a newer build reloads instead (the stream's `version`); then match hash
// (default '#/'), auth-gate, chrome — all synchronous — then
// QUEUE the view call. Views fetch-then-mount, so overlapping renders race to
// paint and a slow one lands on top of the screen you actually chose; serializing
// the async half means the newest render always mounts last, without ever
// repainting (and wiping) a form the user has started filling in.
// See ../issues/STALE_VIEW_RACE.md. Rule: never `await refresh()` inside a view.
window.addEventListener('hashchange', render);
```

**Always signed in (SERVICE_LOG.md §4/§7).** On boot, if there is no `ai_token`,
`POST /auth/guest` mints a silent GUEST session BEFORE the first render — so every
route is authed. Then the bare address opens Home (`#/`), the one feed, for a
brand-new guest too (SERVICE_LOG.md D6, stale since F6): Home asks for no location
as it opens, only the screens that need one do (Log, Use my location). A link
(`#/projects/:id`, `#/events/:id`, `#/c/:code`) opens what it names, and so does one with its `#` dropped
(`/projects/1`): the server sends a page path that is no file and not the API to the app at that
route (`/#/projects/1`, app/main.py `NoCacheStatic`), and a route the app does not know opens Home.
Sign-out drops back to a fresh guest.

**Auth gating & return-to (critical for the QR flow):** a GUEST token counts as
authed, so protected routes never bounce to the convert screen. The `AUTH` routes
(`#/login`, `#/register`) render the convert form for a guest and redirect a REAL
(non-guest) user home. If a token-less edge hits a protected route, the router first
waits for the guest mint (`ensureSession`); only if that fails too (offline) does it stash
the route — `stashReturn` → `sessionStorage` `ai_return` — and go to `#/login`; on a
successful convert, navigate to the stashed hash (else `#/`). So: *scan QR →
save account → land back on the waiver screen.* Test this path explicitly.

## Screens

| Route | Content & API calls |
|---|---|
| `#/login`, `#/register` **Account** | The account card (`accountCard` in `views/auth.js`): **Create account** (email + optional name + password) or **Sign in** (email + password), each under its own heading, a tap apart; `#/login` opens on Sign in, `#/register` on Create account. Both `POST /auth/convert`, authed as the current guest, so what the guest did comes along: a NEW email attaches (guest to real, same id + records); an EXISTING email + right password **merges** the guest into it. Sign in sends `sign_in: true`, so an email with no account is refused ("Wrong email or password"), never made into one, and under that, whatever was typed, one line: "What you did as a guest on another phone or browser is kept there. Create the account there, on Me, then sign in here and it comes with you." (`keptThere`, ui.js, beside `keptHere`; it never says whether an email has an account); Create account with an email that has an account says so under the email ("That email already has an account. Sign in instead."). The guest session survives a refusal: retry in place. No password reset: the app sends no mail. On success: `setSession` then `refreshMe` then return-to. A real (non-guest) user is redirected to `#/`. The guest Me shows the same card |
| `#/` **Feed (home)** | **The** feed (FEED.md F2) — the projects list below, rendered at `#/`. Each project card also carries its embedded event's **latest ≤2 service photos** inline (`p.event.records`, `recordStrip`): photo (taps through to `#/r/:id`), one-line caption, author name · time ago, and the **🙌 cheer** toggle — inside the *same* card, no nested card chrome (F3); past those, "+ N more from this event" → `#/events/:id` (`record_count`). `#/projects` renders the identical screen (legacy path) |
| `#/log` · `#/log/:eventId` **Log a service** | Photo picker first (hidden `<input type=file accept="image/*">` — **no `capture` attr** — → `resizeImage` → JPEG base64 + preview), a required caption `<textarea maxlength=280>` (remaining counter). Above the button, the **target line** (F8): "Posting to **{project}** · {event time}" with a **Change** button, or with no match "Not linked to an event" ("No event is on now" when no event is in its window anywhere), "It will be saved to your own log." and **Choose**, from `GET /events/candidates`, asked first without a location; only when it lists an event is GPS requested, best-effort (`navigator.geolocation`, never blocking, silent on denial), and the list asked again with `?lat=&lon=`. Change / Choose → an inline picker listing the ranked candidates (+ "Not at an event"). `#/log/:eventId` pre-selects and locks the event. **Post** (enabled only once a photo AND caption exist, C2; until then a line above it says what it still needs: "Add a photo and a caption to post.", "Add a photo to post." or "Add a caption to post.") → `POST /service_records {caption, content_type:'image/jpeg', data_base64, event_id?, lat?, lon?}` → land on `#/events/:id` (the record on top of that event's feed) or, unattached, on `#/r/:id`. Cancel → `#/` |
| `#/r/:id` **Record** | Single record (`GET /service_records/:id`) — the same card, larger: cheer, report, delete-if-mine, author link, the **event line** ("at *Riverside Cleanup* · Sat 10:00" → `#/events/:id`) and, for the author of an **unattached** record, **Attach to an event** (the same picker → `PATCH /service_records/:id`). 404 → friendly "not here anymore" + a link home |
| `#/projects` **Projects list** | Project cards (`GET /projects?scope=`), each **embedding one event** (`p.event`, the soonest not-over / most-recent occurrence): cover on top (**prefers the event's own cover** `p.event.cover_image_id` — an event with photos shows its own cover — else the durable project cover), then a **details-left / action-right** row — project title (`<h3>`) on the left, and if `p.event` the embedded event's 📍 location, 🗓 local time, ⏱ expected duration and 👥 turnout under it, headed by a green **● Happening now** pill from its start until it is over (`eventMeta`, wherever an event's meta shows) (`turnout()`: once check-in opens, "N here now" (`checked_in_count`); once the event is over, "N came · {time} in all" (`came_count`, `minutes_volunteered`), and while anyone is still checked in "N came · {time} so far · M still here, not counted yet" (the time is only that of those checked out), or "No one checked in"; before check-in opens, who is going, "N going" or "No one going yet" (`going_count`, `goingTag`), to the event's leader (`am_leader`) a link to them, Who's coming on the lead screen (`#/events/:id/lead/coming`); the same on the project page, the event page and the lead hub's meta); the **right column** is a right-aligned stack: the event's **one pill on top** (`eventPill`: its status, or **Ended** once it is over, its leader's close or its time), then the **shared RSVP / check-in / check-out action** (`actionEl(p.event)`, per-user state on the event) below it. The button acts **in place** (stops the card's `<a>` navigation, refreshes just that card via `GET /events/:id` so the current tab + scroll survive). `p.event == null` (a past project with no listable event) → muted "No upcoming events", no action. Upcoming excludes ended events (they fall to Past), except one I am still checked into. `actionEl` offers **Check out** whenever I am checked in, the event over or not; otherwise an ended event has nothing beside its Ended but my time chip (🎉 2h 44m, `my_minutes_here`), when I have time there. A length of time, wherever a person sees their own or an event's, is written one way, `fmtDuration`'s (2h 44m), and a count of tokens `fmtTokens`'s ("＋1 token", "＋3 tokens"), both ui.js. RSVP'd and not checked in, the button says so, **✓ Going** (green outline), and tapping it asks (`confirm`) to take the RSVP back (`DELETE /events/:id/rsvp`, then the card refreshes to **RSVP**). Under a ✓ Going, wherever it shows (this card, the project page's event rows, the event page's head), how the waiver is signed: "You sign the waiver at check-in. Nothing to sign before." (the waiver card says how, `WAIVER_AT_CHECKIN`), and under a guest's one line more: "Kept on this phone or browser only. Create an account to have it on your other phones and computers.", its link to Me, where the account card sits right under the name (`keptHere`, ui.js: a guest is this one browser, SERVICE_LOG.md D2); nothing of that for someone signed in. Each once a screen, under the first card with a ✓ Going (`goingNote`, style.css). Once check-in opens, **Check in** comes first and ✓ Going under it, or RSVP under it for someone who has not RSVPed (the check-in RSVPs them; before it opens, RSVP alone), until the person has checked out here (they came: nothing to cancel); then the button is **Check in again** (re-check-in after checkout, DOMAIN.md), "again" on its own line so the button is as wide as Check in and the details beside it keep their width (`.act.again`), and under the row, while the event is still on, each of my check-outs there: "You checked out at {time}: {duration}, ＋N tokens." (a check-out on another day than the event's carries its date; `myOutcome`, `my_checkouts`; the same on the project page's event rows and the event page's head). `q` search on every tab, kept with the tab in the page's history entry (`history.state`), so Back to the feed finds them as left, while Home, tapped, is the feed afresh. The 📍 address, wherever an event's meta or its check-in screen shows it but on this card (itself a link: there the address would take the card's tap), is a link to the phone's own maps (`placeTag`/`mapsURL`, ui.js: Apple Maps on an iPhone, Google's cross-platform Maps URL elsewhere, the Maps app on Android). "＋ New service project". Upcoming with no project and no search, the first sight of the app a note or a post sends a visitor to, says first what it does: "Organizers post a service project with a time and place. Volunteers RSVP, check in at the site by QR code, and get their hours on a record they can print, with hours they serve elsewhere, confirmed by a supervisor's tap." and **See a sample record** (`#/me/sample`), then "No projects yet. Post the first one." (`firstVisit`). Tabs: **Upcoming · Following · Past · Mine**, the chosen one said as well as coloured (`aria-pressed`, `pressed` in ui.js, as is every choice shown by its colour: the catalog's tabs and Offer or Need, Me's Followers or Following, a list's sort, a cheer) — Following renders `activity_card`s from `GET /feed/following` (SOCIAL.md S9: activity lives inside the one feed as its own tab, rather than being mixed into the project cards) |
| `#/projects/new` | `addForm` → `POST /projects` (creates the project **and its first event**): title, description, location, starts_at (`<input type="datetime-local">` → ISO), How long (hours), sent as `expected_minutes` (as Add event and Edit event do), waiver textarea **left blank → server seeds the default template** (placeholder text says so; the template lives server-side only, no client copy to drift), its hint under it: *"Leaving the waiver blank uses our standard template, which is not legal advice. Edit it to fit your project."* Location/starts_at hints note they seed the first event; Location suggests the venues already in use (`GET /locations`), a 📍 use-my-location control pins the first event, and a start more than 12 hours past is flagged before submit |
| `#/projects/:id` | **Service project** detail (`GET /projects/:id`): primary-image cover at top, images strip (★ marks the cover; leaders get ☆ "Make this the cover photo" and ✕), title (`<h1>`) + description, a **Share · Follow · Invite** row (every signed-in viewer, three equal `.act` buttons) + a muted follower count — Share uses `navigator.share` (else copies the link + toast); Follow toggles `POST`/`DELETE /projects/:id/follow` (`{is_following, follower_count}`) and repaints the button (✓ Following + `.primary`) and count in place; Invite opens a picker under the button: everyone you follow or who follows you (`GET /projects/:id/invitable`), a filter box once there are eight or more, and one tap per person flipping to **✓ Invited** (SOCIAL.md §5b). `am_leader` → **Edit project** (title/description/waiver via `PATCH /projects/:id`), and under it, for a guest, "Only this phone or browser can edit this project. Create an account to have it on your other phones and computers." (`keptHere`). **Organizers** section (→ profiles); `am_leader` adds by email (`POST /projects/:id/leaders`) / removes by ✕ (`DELETE …/leaders/:uid`, owner irremovable — project_leaders are project-wide). Waiver (collapsed `<details>`, `waiverCard`, the event page's too), and under its name, read before it is opened, how it is signed: at check-in, scanning the code and tapping I agree, nothing to sign before (`WAIVER_AT_CHECKIN`). Then an **Events** section listing `p.events` (upcoming ASC, then past DESC — the **next one up is highlighted** with a "Next up" marker and an accent border, and it is not always the first row): each event is a card with (if it has its own cover) a small leading `.thumb`, its 📍🗓⏱👥 meta on the left and the **status pill + shared action** (`actionEl(event)`, refreshes that row via `GET /events/:id`) on the right (`eventPill`), then its **latest ≤2 service photos** inline, an **Open event** link → `#/events/:id`, plus (`am_leader`) a **Manage** link → `#/events/:id/lead`. `am_leader` also gets a **＋ Add event** control (a small form: starts_at, location, expected_minutes, 📍 use-my-location → `POST /projects/:id/events` → refresh) |
| `#/events/:id` | Optional per-event deep link (`GET /events/:id`): cover at top (**event's own cover** `ev.cover_image_id` else project cover) + title, that event's meta, its one pill (`eventPill`) + shared `actionEl(event)`, waiver (collapsed, how it is signed under its name: `waiverCard`), **Show my code** for any attendee (RSVP'd or checked in) until the event is over (then it checks no one in), and, over or not, while my check-outs there hold tokens or no leader's scan backs them yet (`my_checkouts`' `backed`, not where I lead it): a card with my personal QR (`<img src=blob>` of `/events/:id/my-qr.svg`) and my display name under it, saying what it is for under its name before it is opened and under the code once opened, changed in place as my state there changes (`sayCodeIsFor`; the card is never rebuilt, which would close it in front of a camera): while my check-outs hold tokens "N tokens wait for a leader to scan your code." / "Hold this up for a leader of this event: their scan releases your tokens.", where I lead the event (my participations' `leads`) "N tokens wait for you to scan a volunteer's code." / "Your scan of anyone who came releases them, or another leader's scan of this code."; checked in with no leader's scan yet "Show your code to a leader so your hours earn tokens." / "Hold this up for a leader of this event so your hours earn tokens, or for someone arriving: scanning it checks you both in. You can print it and pin it up instead.", where I lead it "Scan a volunteer's code so your hours earn tokens." (`showCode`) / the arrival's line below; hours here no leader's scan backs yet, holding no tokens, "Your hours here are not yet verified." / "Hold this up for a leader of this event: their scan verifies your hours." (scan.py `_back_after`, over or not); else "Not needed to check in yourself. At the event, someone arriving can scan it to check in with you." / "Hold this up for someone arriving: scanning it checks you both in. You can print it and pin it up instead.", so others can check in off me, an **Invite people** button opening the same picker as the project page but scoped to THIS occurrence (SOCIAL.md §5b/S17), none once the event is over (the server refuses it too: `event_over`), (`am_leader`) an **images strip** for the event's photos (★ marks the event cover) + a **Manage event** link → `#/events/:id/lead`, and a link back to the service project. Underneath all of that: **the event's feed** — every service record logged here (`GET /service_records?event_id=:id` 📄, newest-first, "Load more"), under "Photos posted here" and a **＋ Post a photo here** button (→ `#/log/:id`), the page's one way to post: no ＋ Log button here, and the empty feed only says "No photos posted here yet. Be the first." This is where a new post lands (FEED.md F9) |
| `#/events/:id/lead` | **Per-event** leader hub (`GET /events/:id` + `GET /events/:id/roster`): back-link to the parent project, project title, then first the **big QR**, so on a phone's first screen (an iPhone 14 in Safari, 390 by 664) the whole code shows above the tab bar; this event's meta and Edit event come after the QR card, (`<img src=blob>` of `/events/:id/qr.svg` — authed fetch), above it, whose it is, "For people arriving: they scan this code with their phone's camera to check in." (while the event is not over), the `checkin_code` as text fallback (`am_leader` only) and the link to open, `{host}/#/c/{code}`, whole on one line inside the card on a 390 phone (`.code.url`), **🖨 Print sign** and beside it **🖨 Print roster** (Print sign while the event is not over: `window.print()` once the code has loaded; printed, by it or the browser's own Print, the screen is the event's sign, black on white even in Dark mode, one page on letter or A4 holding only the project's name, the place and date, the code (5 inches square, smaller only when a long name or address needs the room) and under it "Here to help? Scan this code with your phone's camera to check in. Leaving? Scan it again to check out.", words the screen leaves out; style.css, printing: what is marked `.on-print` stays; Print roster always, alone once the event is over: printed by it (the screen's class `.sign` swapped for `.roster-print` until `afterprint`), the screen is the roster on paper, black on white even in Dark mode: the project's name, the place and date, a table of every check-in, however many, in the order they came (name, checked in, checked out or "still here", the time, the waiver agreed: "vN at {time}", the check-in's own moment), "Total: {turnout's came line}" (`cameLine`, from the event's own counts, as the label's turnout, never summed from the rows), and at its foot where it comes from, "Active Impact · {host} · printed {date}" (`printedFrom`, ui.js), nothing else of the app; `rosterSheet`, drawn with the roster, so it is the screen's own as it prints), regenerate button (confirm, `POST /events/:id/code/regenerate`), **"Check in yourself"** link → `#/c/{code}` (leaders earn too — intent), **"Check out yourself"** while I am checked in, either under "For you, on this phone:" (the device named as it is, `deviceWord`, ui.js: "on this computer" at one). Once the event is over the card says "This event is over, so check-in is closed." with no QR, no regenerate and no Check in yourself; while someone is still checked in (till auto-checkout) the QR stays for them to check out with, under "Anyone still here can scan it to check out."; an empty roster there says nothing more than its label (no QR to share), a **Photos** section (`imagesStrip('event', …)` — leaders add/set-cover/delete the event's photos, ★ marks the event cover), a **live roster**: it redraws in place (the meta's turnout, the roster, Who's coming; never the QR being held up) each time someone checks in or out, told by `GET /events/:id/roster/stream` and each time someone RSVPs or takes it back; an update that finds the event over with no one checked in draws the code card closed and takes Close event away, as the screen opened then reads (server-sent events read by `watch()` in api.js, over fetch for the Bearer header; closed while the page is hidden and when the screen is left, opened at once when seen again; one that drops or cannot open is tried again after a random wait under 1 s, doubling to at most 10 s, back to 1 s once the server speaks; no timer polls). Each row: who, 🤝 Peer check-in / 📱 Self check-in (on its own line when the name and it do not fit one), "✍️ Agreed to waiver vN, checked in {time}", then "Checked out {time} · {duration} · ＋N 🪙" (", at the planned end, by the app" after {time} when auto-checkout closed it) or "● Still here" with a per-row **Check out** (`POST /participations/:id/checkout`); once anyone has checked out, one line under the rows says how hours become tokens (`TOKEN_RULE`, ui.js). The label is "Roster · {turnout}" (the turnout as written, not in the label's capitals), **Who's coming (N)** (`GET /events/:id/rsvps`; `#/events/:id/lead/coming` opens the screen with it in view): each RSVP with avatar, a pill for what happened ("checked in" while here, "came" once they checked out, "✅ seen" when someone scanned their code and they have not checked in themselves; on its own line when the name and it do not fit one), under the name of anyone not checked in yet "Signs the waiver when they check in" (the roster says when one did), and an event-**leader** toggle (`POST /events/:id/rsvps/:user_id/leader`, a per-event designation — distinct from project Organizers), and **Close event** (confirm, `POST /events/:id/close`: "This checks out everyone still on site and marks it completed."), offered only while it does something: the event not over, or someone still checked in (the QR's condition). Organizer management stays on the project detail (project-scoped) |
| `#/c/:code` **Check-in landing** | The heart. `GET /checkin/:code` resolves an **event** → `{event, project card, current waiver, my_open_participation}`; renders the project title + **that event's** 📍🗓⏱ + **full waiver text** (under it "By checking in you agree to the waiver above." until the event is over) + `[ I agree, check me in ]`, shown only while check-in is open (before: "Check-in opens {time}", after: "This event is over"). Agree (`nameFirst` first) → `POST /checkin/:code/agree {waiver_id}` → success state: "✅ You're checked in, {date time}", "You're all set. Find the leader if you need anything." (attested: "Somebody here confirmed it. You're all set."), and any check-in it closed elsewhere, as its check-out reads. Already checked in → that banner + Check out (`POST /participations/:id/checkout`; checked out, "🎉 Checked out. Thanks for showing up!" and "{duration} of service: ＋N tokens added to your wallet.", then how time becomes tokens (`TOKEN_RULE`, ui.js, also under the over screen's check-outs); where no leader has scanned me, "N tokens wait for a leader to scan your code" (`fmtEarned`, `heldFor`; where I lead the event, "for you to scan a volunteer's code") in place of "＋N", and while checked in, `showCode`, and for a guest, under it and under the over screen's check-outs, the ✓ Going's line, "Kept on this phone or browser only…", `keptHere`), and under it when the tokens come and what happens if they forget: "Your tokens come when you check out, 1 🪙 an hour." (with no leader's scan yet "when you check out and a leader has scanned your code", or where I lead the event "and you have scanned a volunteer's code"), "If you forget to check out, your time counts to {planned end}, the event's planned end" (auto-checkout, API.md § Check-in; the planned end is `starts_at + expected_minutes`). Over (its time ran out, or its leader closed it: a closed event's code still resolves) and not checked in: "This event is over, so check-in is closed.", or, where I checked out, "✅ This event is over. Thanks for coming!" and each of my check-outs (`event.my_checkouts`): "Checked out {time}: {duration}, ＋N tokens.", or by auto-checkout "You hadn't checked out, so the app did it for you at {time}, the event's planned end: {duration}, ＋N tokens." (`renderOver`). Checked out here already, the event still on: first each of my check-outs as the event's page says it ("You checked out at {time}: {duration}, ＋N tokens.", `myOutcome`), the button is **Check in again**, and under it **Open event** (the event's page, where ＋ Post a photo here is), View project, Home; the same on `#/events/:id/checkin` and a peer's scan. Open event leads every way on from a check-in screen; before it, to a leader of its project (`am_leader`), **Show the check-in code** (her lead screen, `#/events/:id/lead`), her way back to the code she holds up for people arriving. A code no event has → "That code didn't work", "This check-in code isn't one we know. Ask the leader for the event's code." + **Back to projects**; any other failure → the error + **Try again** + Home |
| `#/events/:id/checkin` **The event's own check-in** | Where the event's **Check in** button lands when there is no camera to scan with (no in-app scanner, no camera, or permission denied), (CHECKIN_PROOF.md §7.1). Before check-in opens an RSVP'd person's button is ✓ Going, so it is not reached from there. `GET /events/:id` → the event's 📍🗓⏱ + **full waiver text** + `[ I agree, check me in ]` (only while check-in is open, as on `#/c/`) → `POST /events/:id/checkin {waiver_id}` → the same checked-in state as `#/c/`, and the same over screen once the event is over |
| `#/scan` **Scan a code** | The app bar's scanner (CHECKIN_PROOF.md §7.1b). Opens `scanQR()` immediately (detached — the router never queues behind a camera someone is holding up) and routes to whatever it reads: `#/c/…`, `#/s/…`, "that isn't an Active Impact code" + **Scan again**, or, where there is no in-app scanner, a card explaining the native-camera path and which code to point it at: "the event's code, on its sign or the organizer's phone", and that the event page's Check in works directly. Cancel returns to the screen you came from (`scanReturnHash()`). It is not a tab and claims no tab highlight |
| `#/s/:qr_token/:event_id` **Peer check-in landing** | The **attested** path (CHECKIN_PROOF.md). `GET /scan/:token/:event_id` → `{person, is_self, event, project, waiver, my_open_participation, already_attested}`; renders "**Checking in with {person}**" + that event's 📍🗓⏱ + **full waiver text** + "{person} is here with you. Confirming records you both as present, and signs the waiver above for you." + `[ Confirm, we're both here ]` (only while check-in is open, as on `#/c/`). Confirm → `POST /scan/:token/:event_id/confirm {waiver_id}` → toast "🤝 Checked in with {person}" and the checked-in state of `#/c/` ("Somebody here confirmed it. You're all set."), then Check out. Checked in here and this person already seen by me (`already_attested`) → that checked-in state, no Confirm; checked in and not yet seen them → Confirm still, its line without ", and signs the waiver above for you" and without my check-outs or Check in again: each sighting is its own, and a leader's backs that person (tokens.BACKED). Your own code → "This is **your own** code" and "Hold it up so somebody else can scan it. A code only counts when another person reads it." (no Confirm; the server refuses one, 409 `self_scan`). Over → the same over screen as `#/c/`, its banner "{person}'s code"; over, and I lead the event and this person checked in there, not yet scanned by me (`can_back`) → "This event is over. You lead it, so confirming backs {person}'s hours here and releases any tokens they wait for." + `[ Confirm, {person} was here ]` → `POST` confirm with no body → "✅ {person}'s hours here are backed: ＋N tokens released to them" (without the tokens when none); unknown token or event → the same invalid card as `#/c/`, saying "This personal code isn't one we know. Ask them to open their code again." |
| `#/catalog` · `#/catalog/needs` | Tabs **Offers · Needs** (`?kind=`), `#/catalog/needs` opening on Needs; a tab tapped replaces the address with its own, so Back to the list finds the tab it left. Cards — **the whole card is the link** (`<a class="card" href="#/catalog/:id">`, like a project card): cover, plain title (`<h3>`, no nested `<a>`), status pill, 🪙 price (offers) / "need" badge + what is left to claim ("6 left", `quantityTag`), "until {time}" while an offer bound by a time is open (its time alone, and "today", when it is today), poster as **plain muted text** ("by Name" — a nested link would break the card link; the poster stays a real profile link only on the item detail). "＋ Post" |
| `#/catalog/new` | Kind toggle first, the chosen kind said as pressed (`pressed`). *offer*: price 🪙, filled in as 0 (free) so a free offer posts as it stands, + optional quantity + optional **Open until** (a `datetime-local`, sent as an instant; one passed is refused at the field: "After this, nobody can claim it, as when you close it. Blank: open until you close it."), the helper saying what a price does: "Free unless you set a price. A price in tokens keeps it for people who have served, or were given tokens by someone who did. Claiming is instant, and the tokens are used up, not paid to you."; *need*: no price, and before it is posted the helper says who sees it and under what name, and how people give: "Anyone who opens the app can see it, under the name {my name}. People give to it by tipping tokens on it, which come to you." Either kind, a guest not yet asked for a name is asked at Post (`nameFirst`): an offer's is the name claimers ask for at the door. Description placeholder: an offer's asks when and where to pick it up, the day too ("back door, weekdays 6:30 to 7 pm") and any terms; a need's what it is for, never contact details on a public post. Quantity (here and on the edit form) says what it counts: "How many times it can be claimed. Each claim takes one, and it closes when none are left. Blank: no limit." |
| `#/catalog/:id` | Detail + role-aware actions. While active, "Open until {time}" under the price where it has one, and **Share** (`shareButton`, ui.js, a project's too: the share sheet, else the link copied) for anyone: a giver's first claimers are her own people. Viewer on offer: **Claim (free)** / **Claim for N 🪙** → a `confirm()` either way, since the claim settles at once: it names the price and that the burn cannot be undone when there is one, and says the giver will be told and under what name: "{Giver} will be told it's yours to collect, and will see you as {my name}." (the name `nameFirst` just settled). Claimed, the card says what happens next, once: **It's yours to collect.** *Giver has been told. Show this screen when you pick it up.* and the date, with the tokens spent only when some were; `refreshMe()` for the app-bar balance. The button stays while stock lasts, as **Claim another** (claiming twice is two redemptions), a plain button as Share is: one loaf of six is what she came for, not a second. `insufficient_balance` reads as "You don't have enough tokens yet". Viewer on need: **Tip tokens** (tip form, `catalog_item_id` attached). Poster: **image upload via `imagesStrip` (poster only**, the food example needs a photo**)**, while the offer is active and this phone could buzz but does not yet, the bell screen's **On this phone** card (`phoneCard({askOnly})`), saying it is for hearing when someone claims this, gone once on or where the phone cannot; at her shop's computer it names the computer, **On this computer**, as it does each device by what it is; then a **Claimed** section: who claimed it and when ("claimed this", with "N 🪙 spent" only where tokens were spent, and the retired-token tally above only when there is one), or "Nobody has claimed this yet.", with **no buttons at all** (T6: nothing to approve); then **Manage listing**: **Close listing** (confirm, while active) and **Edit listing** (its Open until cleared, none; reopened past its time, refused at the field), the form closed behind it until tapped (with Cancel), so the page opens on who claimed it |
| `#/wallet` | Balance hero (🪙 big number) and, once, what a token is, in the founder's terms: a token of appreciation, 1 for each hour of service, not money, spent in the catalog or tipped (sim finding 22). **Give tokens**, how tokens are given, each a tap away: to someone who registered a need (**🙏 Needs in the Catalog** → `#/catalog/needs`; a need's page has its Tip tokens), and to a person, by tapping their name anywhere, then Tip tokens on their page. Then **Tip by email** (recipient **email**, "For someone whose email you know.", amount, note), ledger list (`direction` arrows, a kind chip in plain words, **Earned** / **Tip** / **Spent**, and what the row was for: the event an earning was at, the person a tip went to or came from, the item tokens were spent or tipped on; for an earning its time served; note, local time); empty, "Nothing in your ledger yet..." and to a guest under it the `keptThere` line (as on `#/login`). Where any row shows time served, one line under the label says how hours become tokens (`TOKEN_RULE`). A `burn` row names the item, never a recipient, because it has none. Then two receipt lists, **What I claimed** + **Claimed from my offers**, both action-free, a settled claim with no status pill (the row is the receipt) |
| `#/u/:id` **Their page** | Information at the top (initials avatar, display name, bio, joined; stats ⏱ {duration} served, {duration} of it verified by a leader's scan (`minutes_volunteered`, `minutes_verified`: what an adviser checks a printed record's verified lines against) · 🪙 earned · 📋 projects · 🎁 {n} given (`given`, only when some; the verified clause only when they served), and under them how hours become tokens (`TOKEN_RULE`); tappable **followers / following** counts), then, on anyone's page but mine, the actions — **Follow / ✓ Following** and **Tip tokens** (an inline tip form, `POST /tokens/tip`) — then **Now & next** (`GET /users/:id/upcoming`: events they are at, 📍 here now, or going to, 🗓 going; nothing when none), then **Offers**, their open ones (`GET /catalog?kind=offer&poster=:id`, the list's cards without "by"; nothing when none), then **their activity feed** under "Activity" (`GET /users/:id/activity`, "Load more"): logged services render as the record card itself, other activity (RSVPs, check-ins, projects started, events scheduled) as a one-line card, when it was and when its event is (its time alone when the first said its day). Someone they blocked simply sees an empty stream |
| `#/u/:id/followers` · `#/u/:id/following` | The two lists (`person_card[]`), a back link to the person, **Recent · Name** sort, 100 at a time with "Load more". On **my own followers** every row carries **Block / Unblock** (Block asks `confirm` first) — blocking keeps them on the list, because they remain a follower |
| `#/notifications` | The bell's screen: the notifiable activity from people I follow, invitations to me and claims on my offers ("Denise claimed Day-old bread", linking the offer), plus the one switch, "Tell me when someone claims my offer, invites me, or people I follow RSVP or check in" (`PATCH /me {notify_activity}`), and the **On this phone** card (`phoneCard`, PUSH.md: one of its five states; the device named by what it is, `deviceWord`, ui.js: a phone, a tablet or a computer). **Opening it marks everything seen** (`POST /notifications/seen`) |
| `#/me` | **Guest** (`me.is_guest`): the auto-handle + avatar, "You're browsing as a guest", **View public profile**, a **Rename** form (`PATCH /me {display_name}`), and, right under them, the account card (Create account, or Sign in; see `#/login`; on success a toast and a re-render as a real profile). **Real**: profile summary (email — "only you can see this" — + balance, **View public profile**) + edit (display_name, bio) + **Sign out** (`POST /auth/logout`, clears the session, drops back to a fresh guest and opens `#/login`). Both get the **Followers · Following** tabs (`followTabs`), each opening its list in place, the first 100, then "See all N" to the full list. Then **My service** (`GET /me/participations`; none until I have checked in somewhere: in its place "Your hours show here, on a record you can print, once you check in at an event or log hours you served elsewhere." and **See a sample record** (`#/me/sample`), and for a guest the `keptThere` line, as on `#/login`): on a guest's Me under the account card, on an account's right under the card with my name. A card per event I served at, and per entry of hours served elsewhere (`GET /me/hours`, fetched together; none until I have either), newest first by event start or day (the newest 3 shown, then **Show all N**, which shows the rest in place, so the rest of Me stays near; the rest are there, hidden on the screen, `.rest`), with the project (to the event), the event's date and place (📍), then each check-in there, oldest first: "Checked in {time}, checked out {time}" (a time on another day than the event's carries its date; ", at the planned end, by the app" when auto-checkout closed it; ", still here" while checked in) and "{hours} of service · ＋N 🪙" as the wallet and the roster word them; who verified the hours there and when (`verified_by`), "✓ Verified by {leader}'s scan at {time}", for a leader's own "✓ Verified as a leader there, by scanning a volunteer at {time}" (a time on another day than the event's carries its date), else "Not yet verified by a leader's scan", on the screen (`.screen-only`, hidden in print) with ". A leader of it can still verify these hours by scanning your code, on its page." (to the event, whose page then shows my code), but on a leader's own; an entry of hours served elsewhere (`hoursCard`) is its place, the day (`fmtDate(day + 'T12:00')`), what I did and "{hours} of service", then "Not yet confirmed by {supervisor}" with **Send the link** (`#/hours/:id`) and **Delete** (`.screen-only`), or "✓ Confirmed by {name}, {title}, {organization}, {phone}, on {date}" for whoever accepts the hours to call, its hours then the supervisor's, "(logged as {time})" beside them where those differ; and "Organized by" the project's organizers: one screen with my name and what I did, to hold up, screenshot or print for whoever needs the hours. Under it **🖨 Print or save as PDF** (`window.print()`); printed, by it or the browser's own Print, Me is the record, black on white even in Dark mode: my name, "My service" and every event served at, all of them, with its date and place, each check-in and check-out, the hours, the tokens, who verified them and when, and who organized it, each event whole on a page; then, where an event is on it, lines for its leader to sign, as a court's or a school's form asks ("For a leader of an event above to sign:", Name and Phone, Signature and Date, kept together), and the address of my page, open to anyone, with my hours served and those verified, to check the paper against ("{name}'s page, open to anyone, with their hours served at events and verified: {host}/#/u/{id}"; the page holds events only, so with hours served elsewhere on the record too: "Hours served elsewhere are on no page: whoever confirmed them is named above, with their phone."); a record of hours served elsewhere alone has neither, its supervisor's confirmation signing for it; and at its foot where it comes from, "Active Impact · {host} · printed {date}" (`printedFrom`, ui.js), and nothing else of the app (style.css, printing: what is marked `.on-print` stays). Both keep the **Dark mode** toggle + Install-app button. Both also get **My log** — my own records (`GET /service_records?scope=mine` 📄), which is where an **unattached** record lives until its author attaches it (FEED.md F7): under its label what logging a service is, "A photo and a few words about service you did, posted to the event it was at.", then **＋ Log a service**, and, with none, "You haven't posted a photo of your service yet." At the foot of both, who runs the app and how to reach them: "Active Impact is a non-profit for local service projects. Write to us at hello@sidekick.center." (a mailto link). |
| `#/me/sample` | **A sample record**: what My service shows and prints once a person has served, for whoever must accept their hours (a school's adviser, a court's clerk) to see first: a card saying it is a sample with made-up events, names and hours, then My service's own record (`serviceRecord`, profile.js) fed made-up rows shaped as `GET /me/participations` gives them, no API call: one event a leader's scan verified, one self check-in not yet verified, one confirmed entry of hours served elsewhere, its project names not links. Printed, the same as Me's, with the sample card on top and no page address. Linked from Home's first visit and from My service with no hours. |
| `#/hours/new` **Log hours served elsewhere** | `hours.js` `newView`: says logged hours "earn no 🪙" (a leader's scan at an event does) and are on no public page, then a form: Where you served, What you did, Date (today, no later), Hours (step .25, sent as `minutes`), Your supervisor there, Their email or phone; **Save, then send the link** (`POST /hours`) opens `#/hours/:id`. Reached by **＋ Log hours served elsewhere** on My service (`.screen-only`, also in its empty state) |
| `#/hours/:id` **Send the link** | `sendView`: the entry's `/#/confirm/{token}` link to send the supervisor herself, by **✉ Email it to {address}** (`mailto:`) or **💬 Text it to {phone}** (`sms:`; a US number reads 515-555-0142 however typed, `fmtPhone`) with a ready message, **Share** (the share sheet, else copies), `input.link` and **Copy**. The app sends no mail |
| `#/confirm/:token` **Confirm hours** (the supervisor's page) | `confirmView`, no account and no tab highlighted: "{person} logged {time} of service at {organization}, {day}" and what they did, then Hours, Your name and Organization prefilled from what the person typed (Hours: "As {person} logged them. Fewer or more? Change it.", sent as `minutes`), Your title, Your phone, **✓ Confirm these hours** (`POST /hours/confirm/{token}`); after, "Confirmed. Thank you, {name}." and **Post a project** (`#/projects/new`). Already confirmed: who and when, and "as {time}" where they changed the hours. On its owner's own phone (`mine`): a **Send the link** to `#/hours/:id` and no form (`own_hours`). An unknown link says so |

Empty states are one-line muted guidance (home-keep pattern; Home's first visit, above, says first what the app does): *"No projects yet.
Post the first one."* · *"Nothing in your ledger yet. Volunteer an hour to earn
your first token."*

## `api.js` (contract with the backend)

home-keep's helper, renamed keys (`ai_token`, `ai_user`) with the return-to hook:

- Prefix `/api`, JSON headers, `Authorization: Bearer` from localStorage
- `401` with a token → clear the session, stash `ai_return`, throw
  `{status: 401, detail: 'invalid_token', sessionExpired: true}`; it does not navigate
  (that would wipe a form being typed): the error shows in place, and a view that fails
  to load on it is sent to `#/login` by `render()`. A 401 on a call marked `authChallenge`
  (`/auth/convert`), or with no token, is a wrong password: the server's `detail`, the
  session kept
- `204 → null`; non-2xx → throw `{status, detail}`; a failed fetch → throw
  `{offline: true}` — views catch and render the code via `errMessage` (ui.js:
  `ERRORS[detail]`, a 422's first field message, else a generic line)
- `apiBlobURL(path)`: an authed image or QR as an object URL; `watch(path, onEvent)`:
  server-sent events over fetch (the Bearer header), held only while the page is seen
- No retries, no spinners beyond the view-level "Loading…" placeholder

## Escaping rule (non-negotiable)

All user-originated strings pass through `esc()` (HTML-entity escaper in `ui.js`)
inside template literals, or are assigned via `textContent`. The reference app
skipped this (trusted insiders); Active Impact is public — a display name must never
execute. Add one regression test-page check to manual verification: register as
`<img src=x onerror=alert(1)>`-style display name, confirm it renders inert.

## Look & feel ("slick but not over-engineered")

- **Tokens** in `:root` — palette: warm gray bg `#f6f7f5`, white cards, ink
  `#20241f`, accent **impact green** `#2e7d5b`, amber `#b8860b`, red `#b4452f`,
  hairline `#e3e6e1`; radius 12px; system-ui font stack. Plus
  `:root[data-theme="dark"]` overriding the same custom properties
  (dark bg `#141613`, card `#1e211d`, ink `#e8eae6`): opt-in only, Me's **Dark mode**
  switch, kept in `localStorage` `ai_theme` and applied before first paint (index.html);
  the OS setting never forces it.
- Mobile-first single column, `main { max-width: 640px; margin: 0 auto }`,
  sticky top bar, `viewport-fit=cover` + safe-area padding. The top bar carries
  brand · **scan** · **🔔** · balance — scanning is the one drawn (inline-SVG) icon
  in the app, because it is the most-tapped control and no emoji reads as "QR
  code". The bell's unread dot is painted from the page's stream (`GET /me/stream`,
  app.js), which says the count on connect and each time it changes: no timer. Its
  name says the count too ("Notifications, 3 new"), for a screen reader.
- Bottom **tab nav** (fixed, **4 tabs**): 🌱 Home (the one feed — projects and
  their photos) · 🎁 Catalog · 🪙 Wallet · 👤 Me. The separate **Projects** tab is
  gone: home *is* projects now (FEED.md F2), and a tab that reopens the current
  screen is a bug in disguise. Emoji are the entire icon system for MVP. A distinct
  **＋📷** floating action button sits over the feed, a project and a record →
  `#/log`, named "Log a service: a photo and a few words" (its label and its tooltip); it is
  not one of the tabs. Not on an event's page, whose own **＋ Post a
  photo here** is the one way to post there.
- **Every box has its label**: `addForm` ties each label to its box (`<label for>`,
  `boxId` in ui.js), so the label is the box's name and tapping the words puts the
  cursor in it; a switch's words are its label too (`label.plain`).
- Class vocabulary: `.card .row .grow .muted .pill .tag .act .primary .ghost .del`.
  Status pills: open=green, completed=muted, pending=amber, declined/closed=red.
- **Vertical rhythm**: a view that mounts several siblings wraps them in a single
  `<div class="stack">` root (`.stack > * + *` spaces them). Don't rely on
  `.card + .card` alone — it fails between a card and a non-card (form, label,
  button), so a `.stack` root is the pattern for every multi-child view.
- Branding/animations deferred by intent — clean spacing + one accent does the
  "inviting" work.

## PWA mechanics

- **manifest.webmanifest**: name "Active Impact", short_name "Impact",
  `display: standalone`, `start_url: /`, theme `#2e7d5b`, background `#f6f7f5`,
  icons: `icon.svg` (`any maskable`) + 192/512 PNGs. Icon = hand-written tiny SVG:
  rounded square, green fill, white spark/leaf glyph — placeholder until branding.
- **sw.js**: home-keep's worker: cache name `impact-shell-vN` (v44 now),
  precache `ASSETS` (every file in § Files), network-first for GET static (the
  cache answers offline), `/api/` always network (with its slash: the shell's own
  `/api.js` is cached like the rest), non-GET untouched, `skipWaiting` + `clients.claim`,
  old-cache cleanup; plus the `push` and `notificationclick` handlers (PUSH.md §7).
  Network-first, so a `public/` change needs no bump to reach a page: an open page
  hears a new build from its stream (`version`, `/api/version` at boot) and reloads,
  purging the caches first, never over typing (`formIsDirty`, app.js).
- Registration: one line near the bottom of `app.js`.
- **Install**: header/Me button when authed & not standalone —
  `beforeinstallprompt` on Chromium, alert() walkthrough on iOS (Share → Add to
  Home Screen), generic fallback otherwise. Verbatim home-keep pattern. An iPhone
  keeps a Home Screen app's storage apart from Safari's, so the app opens signed out
  there: for a guest the walkthrough, and the bell page's iOS steps, begin with
  "Create an account first" (`HOME_SCREEN_SIGNED_OUT`, ui.js).
- Offline = shell opens, API calls fail; add ONE catch-level "You're offline"
  message in `api.js` (`TypeError` on fetch) instead of silent "Loading…". The words are
  `errMessage`'s (ui.js), said once a screen (`.offline`, style.css); back online (the
  browser's `online`, or the page's stream connecting again) a screen that said them loads
  again by itself, never over typing (`formIsDirty`, app.js; tests/test_offline.py).

## Images

- Upload: `<input type="file" accept="image/*" hidden>`, one photo at a time and no
  `capture` attribute (so a phone offers camera AND library) → `resizeImage` (ui.js:
  canvas resize ≤1600px JPEG q0.8 → base64) → `POST /api/images {entity, entity_id,
  content_type, data_base64}`; a file that is no image says to use a JPEG, PNG or WebP.
- Display: `apiBlobURL` (api.js): authed `fetch` → `URL.createObjectURL` blob (Bearer
  headers don't attach to `<img>`); the URLs are not revoked. The strip lives in `ui.js`
  (`imagesStrip(entity, entityId, imageIds, {canEdit, onChange, primaryId})`: ★ on the
  cover, and to an editor ✕ remove (confirm) and ☆ make it the cover).

## QR flow (end-to-end, both phones)

```
LEADER (event lead hub, #/events/:id/lead)  VOLUNTEER
GET /events/:id/qr.svg → blob → big <img>    native camera scans → opens
        │                                    https://SITE/#/c/{code} in browser
        │                                       │ no token? a guest is minted first (offline: stash → login → back)
        │                                       ▼
        │                                    GET /api/checkin/{code} → resolves the EVENT → waiver screen
        │                                    [ I agree, check me in ]
        │                                       ▼ POST /checkin/{code}/agree {waiver_id} (201)
roster redraws as it commits ◀──           "✅ checked in"
… later: self checkout, leader checkout, or Close event → "🎉 +N tokens"
```

The event lead hub shows the code as text under the QR for camera-less fallback
("type it at `SITE/#/c/<code>`"). A check-in code belongs to one event; once the
event is over (closed or its time run out) the code still opens it, to say so, and a
check-in there is refused (`event_over`); regenerating it is what retires the old code.

## Peer check-in flow (the attested layer — CHECKIN_PROOF.md)

The event QR above proves you saw *a sign*. This one is backed by a *person*.

```
ANA (already at the event)                   BEN (just arriving)
#/events/:id → "Show my code"                taps [ Check in ]
GET /events/:id/my-qr.svg → blob → big <img>       │
        │                                          ├─ scanner available? ──yes──► overlay opens
        │                                          │      BarcodeDetector reads Ana's code
        │  ◄──────── camera ────────────────────── │      → route to #/s/{ana}/{event}
        │  (or Ben's NATIVE camera on a printed     │            │
        │   sheet — the QR is just a URL)           │            ▼
        │                                          │      GET /api/scan/{ana}/{event} → waiver screen
        │                                          │      [ Confirm, we're both here ]
        │                                          │            ▼ POST …/confirm (201)
Ana's participation flips to attested ◀────────────┘      "🤝 Checked in with Ana"
                                                   │
                                                   └─ no scanner / denied / no camera
                                                          → #/events/:id/checkin: the waiver
                                                            + [ I agree, check me in ]
                                                          → POST /events/:id/checkin {waiver_id}
                                                            (asserted)
```

**Cancelling the scanner is not the same as it being unavailable.** Backing out
does nothing (it was a decision); *unavailable* falls through to the asserted
check-in, which is the founder's stated requirement.

`BarcodeDetector` is Chromium-only today, so the fallback is the common path on
iOS — and there the **native camera still works** on a printed code, because the
peer QR is a plain URL. No scanning library, no build step, no new dependency (D4).

A checked-in state renders as one of two pills wherever it appears (event detail,
roster, lead hub): **`🤝 Peer check-in`** (`attested`) or **`📱 Self check-in`**,
each named by what happened (CHECKIN_PROOF.md §7.3).
