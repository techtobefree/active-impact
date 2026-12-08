# The simulation

People (role-players: Claude, playing a person) use Active Impact through its real pages in a
browser, in a throwaway world, so we hit the rough edges before a real volunteer does, and then fix
what they find. Prime: "make an accurate as accurate as necessary simulation so that we can
anticipate their needs", and not expensive. The pattern is Lit Coaching's (`/code/lit/sim`), itself
TK Homes', cut to what this app needs: there is no mail and no AI in the app, so neither is here.

This folder is the ground they stand on (a throwaway world, a browser for each person) and the
people (`cast/`).

Nothing here touches the dev app or its data: a world is its own database, an app on a loopback
port that is not :8000, and browsers that refuse any other host.

Set up once: `.venv/bin/pip install -r requirements-dev.txt` (Playwright; the browser is the
installed Chrome) and `cd sim && npm install` (an Android phone's BarcodeDetector, below).

## The world

```sh
sim/world start [--at <time>]   # a fresh world; stops any running one first
sim/world status                # where it is, its database, its time
sim/world advance <n>d | <n>h   # time passes, whole days or hours (see Time)
sim/world stop
```

`start` makes a new folder, `/shared/impact/sim/<UTC time>/`: `app.log` (the app's output and its
migrations), `world.log` (the world's), `log.jsonl` (the side log) and `shots/`. Its database is
`sim_<UTC time>` on the dev Postgres (`localhost:5433`, `SIM_PG`), never `impact`; the real app
(`uvicorn app.main:app`) serves it on `127.0.0.1` at a free port the system picks. The world runs
in its own process until stopped, and keeps its folder and its database after;
`/shared/impact/sim/world.json` names the one running.

**Time.** The app reads every "now" from Postgres's `now()`: a check-in's and a check-out's stamp,
whether an event is over, its live window for logging service, a session's 30 days. So a world's
database has a schema `clock` on its search path, after `public` and before `pg_catalog`
(`public, clock, pg_catalog`), and `clock.now()` there is the real `now()` plus the world's offset
(`clock.ahead`). It is set up before the migrations run, so a column's default `now()` is the
world's too, and the tables still land in `public` (first on the path). The app is not changed for
it. The browsers read the time as well ("3m ago" on a log, a new project's start "in the past"), so
each browser's clock is the world's (Playwright's clock, on the person's own timezone).

The world's time begins at `--at` (`2026-12-09T08:30`, on America/Chicago's clock unless it names
its offset), else now, and runs in real seconds. `advance` moves it forward only, by whole days or
hours: the database's clock and every browser's together, then every open page reloads, as a phone
opens the app afresh later, and has drawn itself before `advance` answers.

## A person

```sh
sim/act <person> <command> [args]
```

| command | |
|---|---|
| `look` | the screen as text: visible words in reading order, a heading as `# ...`, each control on its own line with a ref (`[e3] button "Create account"`). A text box says what is typed in it (`= "Rosa"`), or that it is empty with the grey placeholder a person sees; a box with no label of its own says `(no label)`, its label's words on the line above, as the page draws them. A toggle says `on`, `off` or `part on`; shapes that move with no words (a spinner) read as `[animation: 3 shapes]`, an image as its alt |
| `wait` | sit and watch the screen: the screen as `look` shows it once anything on it changes (or a pop-up opens), else `nothing on the screen changed in 60 s` (`SIM_WAIT_S`) |
| `goto <url or /path>` | open a page of this world (a link someone sent); any other host is refused |
| `click <target>` | tap (phone) or click (desktop); on a list to pick from (a select) it picks nothing and says to use `type` |
| `type <target> <text>` | fill a box, or choose an option by its words; a date and time box takes `2026-12-09 09:00` |
| `press <key>` | `Enter`, `Escape`, `Tab`, `Backspace`...; with a pop-up showing, Enter is OK and Escape Cancel |
| `back` | the browser's Back |
| `text <person> <message>` | a text message, as from their phone. Someone outside the cast, by name, gets it too, kept in the side log; they never play |
| `texts` | their text messages, oldest first, the new ones marked |

Two more for whoever plays by hand: `use phone` or `use desktop` puts the device in their hand from
now on, a browser each, kept for the world, so the one put down is as they left it when picked up
again (says where it is: `on their phone, nothing open`); their phone is their card's, an iPhone
for someone whose card is a desktop. `shot [name]` saves their screen, the whole page, in the
world's `shots/` (`<name>.png`, else `<person>-<step>.png`; a path from `/` as it is) and says
where.

A target is a ref a `look` gave (`e3`) or a control's name (`"Create account"`; an icon before its
words is set aside, so `Me` is `👤 Me`), or else words on the screen, tapped where they are; a name
that matches more than one control says so. A ref names a control as it was shown, and keeps it
while it stays so; an action on a ref not on the screen now as it was shown does nothing and says
what is on screen now. Actions print one short line: `ok`, `now at /#/projects/1`, the browser's
own bubble on a form it won't send (`showed: "Email: Please fill out this field."`), a line the
page now shows that it worked (`shows: "Account saved 🎉"`: the app's toast, or a status), a file
it downloaded, or a pop-up to answer. An action that opens a page answers once that page has
loaded, and at 30 s says `still loading after 30 s`. After a refusal, the rest of its command line
(`SIM_LINE`, a player's shell's) is refused too.

A person's browser (cookies, the page they are on) lasts as long as the world. Opened, the app makes
them a guest, as it does anyone; they make an account on the Me page.

**Cards.** Each person is `sim/cast/<person>.md`: front matter `name:`, `email:`, `device: iphone |
android | desktop` (the scanner and push differ by it, so a card always says) and `timezone:`
(their browser's; America/Chicago otherwise), then who they are (their life, device and habits,
patience) for whoever plays them. An iPhone is an iPhone 14 (390 wide, touch), an Android phone a
Pixel 7 (412 wide, touch), a desktop 1280 by 720. The cast: Rosa Delgado, who organizes a
neighborhood cleanup from her iPhone; Ken Okafor, a student on an Android phone who volunteers when
asked; June Whitaker, a food pantry's volunteer coordinator at her office desktop.

**The scanner.** The app's in-app scanner reads a QR with the browser's own `BarcodeDetector`
(`public/scan.js`), which Android's Chrome has and an iPhone's Safari has not (the app then says to
use the camera app). Chrome on Linux has none, so an Android phone gets one: the `barcode-detector`
polyfill (`sim/package.json`), its zxing reader served from the world's own address so nothing leaves
it. An iPhone and a desktop have none, as Safari and desktop Chrome on Linux.

## What goes wrong underneath

Console errors, page errors, failed requests, HTTP errors (with the reply) and responses slower than
`SIM_SLOW_MS` (2000 ms) go to `log.jsonl` with each person's commands and texts, by person and step.
The role-player never sees them.

## Check

`tests/test_sim.py` (in the suite): a world is its own; the migrations land in `public` and their
defaults read the world's clock; the app's `now()` and each browser's move with `advance`; a world
begins at `--at`; each person on their card's device; Rosa, on her iPhone, makes a project whose
event is tomorrow at 9 am, and a day later, at 9:30, the log screen offers it as going on now while
the evening before reads as past; Android reads a QR in the page and an iPhone cannot.
