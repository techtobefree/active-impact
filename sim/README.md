# The simulation

People (role-players: Claude, playing a person) use Active Impact through its real pages in a
browser, in a throwaway world, so we hit the rough edges before a real volunteer does, and then fix
what they find. The founder: "make an accurate as accurate as necessary simulation so that we can
anticipate their needs", and not expensive. The pattern is Lit Coaching's (`/code/lit/sim`), itself
TK Homes', cut to what this app needs: there is no mail and no AI in the app, so neither is here.

This folder is the ground they stand on (a throwaway world, a browser for each person, the world's
places and photos), the people (`cast/`), what happens in their lives (`scenarios/`) and the runner
that plays it (`sim/run`). `sim/smoke` walks the check-in path end to end.

Nothing here touches the dev app or its data: a world is its own database, an app on a loopback
port that is not :8000, and browsers that refuse any other host.

Set up once: `.venv/bin/pip install -r requirements-dev.txt` (Playwright; the browser is the
installed Chrome) and `cd sim && npm install` (an Android phone's BarcodeDetector, below).

## The world

```sh
sim/world start [--at <time>] [--scenario <name>]   # a fresh world; stops any running one first
sim/world status                # where it is, its database, its time
sim/world advance <n>d | <n>h | <time>   # time passes, whole days or hours, or to a time (see Time)
sim/world stop
```

`--scenario` gives a world by hand the group texts that scenario names (below), as a run's world has
them. `start` makes a new folder, `/shared/impact/sim/<UTC time>/`: `app.log` (the app's output and
its migrations), `world.log` (the world's), `log.jsonl` (the side log) and `shots/`. Its database is
`sim_<UTC time>` on the dev Postgres (`localhost:5433`), never `impact`; the real app
(`uvicorn app.main:app`) serves it on `127.0.0.1` at a free port the system picks. The world runs in
its own process until stopped, and keeps its folder and its database after;
`/shared/impact/sim/world.json` names the one running.

**Time.** The app reads every "now" from Postgres's `now()`: a check-in's and a check-out's stamp,
whether an event is over, its live window for logging service, a session's 400 days. So a world's
database has a schema `clock` on its search path, after `public` and before `pg_catalog`
(`public, clock, pg_catalog`), and `clock.now()` there is the real `now()` plus the world's offset
(`clock.ahead`). It is set up before the migrations run, so a column's default `now()` is the
world's too, and the tables still land in `public` (first on the path). The app is not changed for
it. The browsers read the time as well ("3m ago" on a log, a new project's start "in the past"), so
each browser's clock is the world's (Playwright's clock, on the person's own timezone).

The world's time begins at `--at` (`2026-12-09T08:30`, on America/Chicago's clock unless it names
its offset), else now, and runs in real seconds. `advance` moves it forward only, by whole days or
hours, or to a time as `--at` takes it, there exactly however long the world has run (so
`sim/smoke`'s 10:00 AM is 10:00 AM on a slow box): the database's clock and every browser's
together, and `advance` answers with the time it moved to. Each open page reloads as its person
next picks the phone up (their next command), as a phone opens the app afresh later, and has drawn
itself before that command runs; till then it lies as they left it, as a camera pointed at it sees
(run 5's Rosa held her code up at 9:20, and the clock's move to Ken's 9:21 reloaded her page and
closed it).

## A person

```sh
sim/act <person> <command> [args]
```

| command | |
|---|---|
| `look` | the screen as text: visible words in reading order, a heading as `# ...`, each control on its own line with a ref (`[e3] button "Create account"`). A text box says what is typed in it (`= "Rosa"`), or that it is empty with the grey placeholder a person sees; a box with no label of its own says `(no label)`, its label's words on the line above, as the page draws them. A date or time box is the picker a person gets, and says what is picked as they read it (`[e8] date and time picker "Starts at" (= "Sat, Dec 12, 2026, 9:00 AM")`). A control hidden under what is drawn for it (a switch, a day's box) is that drawing, once, by the first of its labels a person sees, as a screen reader has it. A toggle says `on`, `off` or `part on`; shapes that move with no words (a spinner) read as `[animation: 3 shapes]`, a photo of the world's set by what it shows (`[photo: a young tree just planted...]`), any other image as its alt. A layer over the whole screen (the app's scanner, a dialog over the dimmed page) is all it shows, as it is all a person sees |
| `wait [minutes]` | sit and watch the screen up to that many minutes of the world's time, 1 to 60 (1 if not said): the screen as `look` shows it once anything on it changes (or a pop-up opens, or a notification comes), else `nothing on the screen changed in 15 min`. In a run that time passes at once while every turn going waits, and a turn's waits end at the person's own next line, where it says the turn ends (see A run); else in real seconds, `SIM_WAIT_S` (60) at most |
| `goto <url or /path>` | open a page of this world (a link someone sent); any other host is refused |
| `click <target>` | tap (phone) or click (desktop); on a list to pick from (a select) it picks nothing and says to use `type` |
| `type <target> <text>` | fill a box, or choose an option by its words; a date and time picker takes them as a person says them (`Saturday, Dec 12 at 9 am`, `12/12/2026 9:30 PM`, `tomorrow at noon`, `2026-12-12 09:00`): a date with no year is the next one, a weekday alone the next such day, a time alone keeps the date picked, a date alone its time |
| `press <key>` | `Enter`, `Escape`, `Tab`, `Backspace`...; with a pop-up showing, Enter is OK (Allow, a share sheet's Copy) and Escape Cancel (Don't Allow) |
| `scroll <target>` | swipe until it is in the middle of the screen (a ref, a control's name, words on the page, an image's name), or `scroll down` / `up` a screen: how a leader holds up a code |
| `back` | the browser's Back |
| `scan <person>` | point their phone's camera at that person's screen as they left it, a check-in code on it held up (scrolled into view) as for someone who asked; `scan sign <project>` at the sign posted for its event going on or next, once its leader printed one. See The camera |
| `photo <words>` | pick the photo whose description has their words, in the photo picker the app opened |
| `text <person> <message>` | a text message, as from their phone, to someone or into a group text they are on, by its name (see Group texts); `{paste}` in it is what they last copied, and with nothing copied it pastes nothing and the rest is sent (the line says so). With the share sheet open, the link it shares goes with their words, and the sheet closes. Someone outside the cast, by name, gets it too, kept in the side log; they never play |
| `texts` | their text messages, oldest first, the new ones marked, one in a group text with its name (`Rosa Delgado in "Boggy Creek Cleanup"`) |
| `notifications` | their phone's lock screen: each notification the app's service worker showed, newest first, numbered, with when it came, the new ones marked. See Notifications |
| `tap <n>` | tap notification n: it goes, and the app opens where it points, as the service worker does |
| `install` | an iPhone's Share, then Add to Home Screen (the app's own nudge says how), and opening it from there |

Three more for whoever plays by hand (a scenario's turn does them): `place <name>` puts them at one
of the world's places (below), `place` alone says where they are. `use phone` or `use desktop` puts the device in their hand from
now on, a browser each, kept for the world, so the one put down is as they left it when picked up
again (says where it is: `on their phone, nothing open`); their phone is their card's, an iPhone
for someone whose card is a desktop. `shot [name]` saves their screen, the whole page, in the
world's `shots/` (`<name>.png`, else `<person>-<step>.png`; a path from `/` as it is) and says
where.

A target is a ref a `look` gave (`e3`) or a control's name (`"Create account"`; an icon before its
words is set aside, so `Me` is `👤 Me`), or else words on the screen, tapped where they are; a name
that matches more than one control says so. A ref names a control as it was shown, and keeps it
while it stays so; an action on a ref not on the screen now as it was shown does nothing and says
what is on screen now. Actions print one short line: `ok`, `now at /#/projects/1`, the browser's own
bubble on a form it won't send (`showed: "Email: Please fill out this field."`), a line the page now
shows that it worked (`shows: "Account saved 🎉"`: the app's toast, or a status), a file it
downloaded, or a pop-up to answer (a print sheet among them, below). An action that opens a page
answers once that page has loaded, and at 30 s says `still loading after 30 s`. After a refusal, the
rest of its command line (`SIM_LINE`, a player's shell's) is refused too.

A person's browser (cookies, the page they are on) lasts as long as the world. Opened, the app makes
them a guest, as it does anyone; they make an account on the Me page.

**Cards.** Each person is `sim/cast/<person>.md`: front matter `name:`, `email:`, `device: iphone |
android | desktop` (the scanner and push differ by it, so a card always says), `timezone:`
(their browser's; America/Chicago otherwise) and `knows:` (whom of the cast they have a number
for, by key: `knows: june, hector`), then who they are (their life, device and habits, the
password they use, patience) for whoever plays them: a player remembers only its diary, so a card
says what a person would know by heart (run 1's Ken guessed his own password). An iPhone is an iPhone 14 (390 wide, touch), an Android phone a
Pixel 7 (412 wide, touch), a desktop 1280 by 720. The cast: Rosa Delgado, who organizes a monthly
creek cleanup in East Austin from her iPhone; Ken Okafor, a nursing student on an Android phone who
needs documented hours for a class; June Whitaker, a retiree and regular at Rosa's cleanups, at her
desktop at home with an iPhone in her pocket; Hector Ruiz, a baker on an Android phone with day-old
bread to give; Denise Carter, a mother on an old iPhone, short this month, with no tokens.

**The scanner.** The app's in-app scanner reads a QR with the browser's own `BarcodeDetector`
(`public/scan.js`), which Android's Chrome has and an iPhone's Safari has not (the app then says to
use the camera app). Chrome on Linux has none, so an Android phone gets one: the `barcode-detector`
polyfill (`sim/package.json`), its zxing reader served from the world's own address so nothing leaves
it. An iPhone and a desktop have none, as Safari and desktop Chrome on Linux.

**Where they are.** `sim/places.md` names the world's places (Govalle Park, Shoal Creek
Greenbelt...) with each one's position. A person at a place gives the page that position, once they
let it: the first time a page asks, the browser asks them (`"... wants to know your location"`,
Enter to Allow, Escape for Don't Allow) and keeps the answer, as browsers do. Allowed, at no place,
the page gets no position.

**The camera.** `scan` points their phone at a screen or a sign. With the app's own scanner open
(Android: `BarcodeDetector`, which the app asks the camera for, a pop-up like the location's), the
camera shows what it is pointed at and the app reads it, or not: the code may be half off the
screen (`the camera shows Rosa's screen; the app has read nothing from it`). Otherwise the phone's
camera app reads the code and opens its link, as an iPhone's does; a desktop has no camera to
point. A camera opened afresh shows the room, a grey blur, until it is pointed at something.

**Printing and signs.** Chrome here prints nothing, so the world takes a page that prints
(`window.print`: the lead screen's Print sign, a record) as it prints, by the app's own print
styles, at the device's width, and opens the print sheet a phone or a computer does: a pop-up of
what the page will say, `press Enter` to Print on a printer, `click "Save as PDF"` to save it in
the device's files, Escape to Cancel. Whether their person has a printer to hand is the player's
to know from the card (run 2's Rosa had none at the park). The line says which happened and where
it is, as a person knows it (run 3's Ken and Rosa, told only "printed" and a file of the sim's,
could not tell where their page went): `printed on paper: the page is in your hand`, or `saved as
a PDF, "Pantry sort sign.pdf", in Files on this iPhone` (named by the page's title as it printed;
Downloads on an Android phone or a computer; the next one `Pantry sort sign 2.pdf`). Either is kept in the world's
`prints/<person>-<step>.png` as it printed. A sheet with an event's check-in code on it, printed
on paper, is that event's sign, posted from then on with the code it printed (a code regenerated
since no longer checks anyone in). Until its leader prints one there is no sign: `scan sign` says
`there is no sign posted for <project>: no one has printed one. Its leader can show you the code
on their phone: scan "Rosa Delgado"`, its leaders of the cast named, as at a pavilion with no sign
up.

**Share.** A phone's Share opens its share sheet, as Safari's and Android's Chrome do (Chrome on
Linux has no `navigator.share`): a pop-up of the title and the link, and the group texts they are
on, as a phone's sheet offers its conversations. `text <person> <words>` sends the link with their
words, Enter copies it (`{paste}`), Escape closes it, the app's share canceled. A desktop's Chrome
here has none either, so the app copies the link and says so.

**Group texts.** A group text the scenario names (below) is one thread, as on a phone: whoever is
on it texts it by its name (or words of it), from the share sheet too, and those of the cast on it
get the text, as from the group, the sender not told it back; the rest of it, outside the cast, are
in the side log with it (`to` the group, `cast` who got it, `outside` the rest), as anyone outside
the cast is. One they are not on is no one they can text: its name is someone outside the cast.
Run 3's Rosa, with a group text of about forty, could send her link to one person at a time, and
every run ranked that against the app.

**Photos.** When the app opens its photo picker, the picker is a pop-up listing the world's photos
by what each shows; `photo <words>` picks one, Escape closes it. The set is `sim/photos/`: four
simple drawings (`<name>.svg`) made once into JPEGs by `make.py` (`.venv/bin/python -m
sim.photos.make`), and `index.md`, what each shows. A page that shows one of them, shrunk and
re-encoded as the app does, reads as `[photo: what it shows]`, known by its colors.

**Notifications.** The app buzzes phones by Web Push, and the world is everyone's push service
(`sim/push.py`), as Lit's world is everyone's mail. A page's subscribe gets an endpoint of the
world's, with keys the world holds (the app takes an endpoint only on a push service, and the world
names its own to the app as it starts it, `PUSH_SERVICE`); the app's real send (pywebpush) posts there; the world decrypts
it and hands it to that browser's service worker (the app's own `sw.js`, as a phone's push client
does), and what the worker shows is on the person's lock screen, read with `notifications`. The
app's bell page is just a page. Who can get one is as on real phones: an Android phone, or a
desktop, once they allow notifications (a pop-up like the location's, `"... wants to send you
notifications"`); an iPhone has no Web Push in Safari at all, only once `install` has added the app
to the Home Screen and it is opened from there. That app is standalone, and its storage is its own,
apart from Safari's, as on an iPhone: they start in it as a guest and sign in again. From then on
their phone's app is that one (a link they `goto` opens in it, where an iPhone would open Safari).
A push that shows nothing (no service worker, a worker that failed) goes to the side log.

## The check-in path: `sim/smoke`

```sh
sim/smoke   # a fresh world (none may be running); about two minutes
```

Rosa, a leader on her iPhone, posts a project with an event this morning and a waiver, and texts Ken
the link from her share sheet; Ken, a guest on his Android phone, opens it and RSVPs; at the park at
10 she holds up the event's code and his in-app scanner reads it off her screen; he agrees to the
waiver, logs a service with a photo, holds up his own code for Rosa to scan and confirm (tokens need a
leader's scan; made before noon, his mint at his check-out), and at noon, the event over, scans her
code again from the app bar, checks out, and holds 2 tokens for the 2 hours. It drives `sim/world` and `sim/act` as a run
does and prints each step; it answers yes whenever the browser asks. The first step that goes wrong
stops it, loudly, and leaves the world up to look at; green, it stops the world.

## Scenarios

A scenario (`sim/scenarios/<name>.md`) is Lit's form: an opening that names its first date (`Day 1
is 2026-12-07`), then days (`## Day N`) of life events, one per line: `- person: It is 7:45 pm. What
happens.`, the time on that person's own clock, or `- person (phone): ...` / `(desktop)` for a turn
on that device and not the card's (`(new phone)`, a fresh one). An event that puts them `at` one of
the world's places (`at Govalle Park`; `at home`, their own, as `Rosa's house`) puts them there for
the turn, else at none. They are things that happen in people's lives, never instructions for the
app. Its cast is the people its events name. A group text is a line of its opening, who of the cast
is on it by key, then the rest of it in words: `Group text "Boggy Creek Cleanup": rosa, june, and
about forty more.` A text that reaches one of them, a link someone gave them before they first
open the app, is a line of its own, sent at its time on their clock as from whoever it names, of the
cast or not: `- 11:30 pm, Bri texts ken: it tracks ur hours {link}`, `{link}` the app's address.

`second-saturday`: two weeks around one Saturday cleanup. Rosa puts December's on the app with the
church's waiver and brings her regulars to it, runs the check-in at the park and wants who came and
for how long, then posts January's, reports the year's hours and thanks a volunteer; June reads
everything at her desk, checks in on her iPhone at the park, leaves early with a photo, gives what
she earned away, and later can't remember January's date; Ken finds the cleanup himself, arrives
late, and needs a record of his hours for his instructor; Hector puts his day-old bread up and
meets someone who came for it; Denise, with no tokens, signs up as needing them and comes for the
bread.

`mlk-day`: the week before and after one Martin Luther King Jr. Day. Marcus, a youth group's leader,
posts a kit assembly with ages and a parent's waiver; Grace, a mother, signs up two children, one
too young; Amara, 16, has her library shelving confirmed on the spot by Ruth, its librarian, checks
in and out on the day and sends her adviser, Whitfield, her hours; he reads them with no sign-in.

## A run

```sh
sim/run <scenario> [--days 1,6]   # a fresh world, the turns, the interviews, the ranked findings
```

`sim/run` stops any running world and starts a fresh one in its own process, at the scenario's first
time. Then each line in order, when the world's clock reaches its time: a text is sent; an event is
one turn, the person put where it says. While turns are going the clock runs on in real seconds, and
a line it reaches starts alongside them, as people live at once (Rosa holds up the code while Ken
scans it; run 1, one at a time, had her wait for a Ken who could not come till her turn was over);
with none going, the clock is moved on to it. While every turn going sits waiting (`wait 15`), the
clock moves at once, as a discrete-event clock does, to the next line or the end of the shortest
wait, whichever is sooner; their pages stay as they watch them, and the line starts alongside (run
2's Rosa, set up at 8:35 for people coming at a quarter to nine, had to end her turn before anyone
came: the clock ran on in real seconds, a quarter hour off). A person's next turn waits for their
last, and their last goes to it at most: the clock is moved on to their next line, their waits end
there, and the wait says the turn ends (run 3's June, checked in at 8:50, waited out the morning in
that turn and checked out at 9:22, the time her 10:45 line gives her leaving). `claude -p`
(Sonnet: Lit's demo found Haiku players repeat themselves) plays that person, given
their card, their diary so far, what reached their phone since their last turn (texts, and
notifications on any of their devices), today's date and time and the event. It can run only `./act
...` as that person (at most 60 a turn), from a folder of its own
(`players/<person>/`), with Lit's flags: Bash its only tool, `./act` its only command, no MCP
servers, no settings, no session kept, each turn capped; a line of theirs runs as long as the turn
may, and the CLI moves nothing to the background (run 3's `./act wait 60; ./act wait 55` passed its
120 s for a Bash call, was moved there, and the player lost the time). A refusal stops the rest of
its command line, and a pipe of its own cuts nothing of a screen. They can text whom their card says
they know, whoever they have texted with, and the group texts they are on, each said with who else
is on it. The turn ends when the event is done or the person would give up on the app for it, with a
diary entry and out-of-character notes (`- [page: line] what happened`). A turn always ends, and
says how: the CLI's own ending, cut off at 20 minutes, or crashed (claude ended with no result); a
command the CLI refused is marked denied, as it never ran, and the player goes on. `--days` plays
only those days, their texts too; time still passes. The world stops with the run; its folder keeps
everything.

## Interviews

At the end of a run each player is interviewed in role from their own weeks (each turn's event,
what they did, with each ref named by the screen that showed it, their diary and notes): week to
week, what would you really do with it; what did you expect and not find; what would you never
touch; what would make you stop. Then, out of character, the line of their card or the scenario
that bears on each answer: it holds, it is wrong, or it was not foreseen. One `claude -p` per
player, no tools, at once, reading only the run's folder (`turns/<tag>.json`), so
`.venv/bin/python -m sim.interview <run folder>` interviews an earlier run again. `interviews.md`
lists the assumed wrong and the not foreseen first.

## The report

`report.md` in the run's folder, rewritten after every turn: what the run cost and where it ended
if early; the findings, ranked; the interviews' assumed wrong and not foreseen; then by day and
person the event, the device and place, what reached their phone, the diary, the notes and what the
turn cost; and the side log's problems grouped (below). The findings are ranked at the end by one
`claude -p` with no tools: the turns' notes, the side log and the interviews' lists, merged where
they are one problem and ranked by how much each would hurt a real person (hours lost or never
counted, someone serving without the waiver, tokens lost or misdirected, a person in need exposed
or turned away, someone giving up, first); what is the app's design is kept and marked so. Each
turn's transcript is `turns/<tag>.md` (`.jsonl` raw, `.json` what the interviews read), and its
screen at its end, the whole page, `shots/<tag>.png`.

## Budget

A whole run costs at most $5: the players' turns, the interviews and the
ranking. The app has no AI, so nothing else.

- **Each call is capped.** Every player turn is `claude -p --max-budget-usd 0.40`,
  every interview `--max-budget-usd 0.10`, the ranking
  `0.20`. The CLI checks its cap between calls to the model, so a call can carry it past by that
  call alone.
- **A running total ends the run.** Before every turn the run adds up what it has spent (each
  call's `total_cost_usd`) and holds back the cap of each turn still going, which may cost that
  yet. The turn is played only if the total, its cap, every player's interview cap, the
  ranking's and a margin of $0.50 (a call past its cap) fit in the budget; else the turns end
  there and the interviews and the ranking follow, so they always fit. The report says where it
  ended and why.

## What goes wrong underneath

Console errors, page errors, failed requests (not one the browser cancels itself as a page reloads),
HTTP errors (with the reply) and responses slower than 2000 ms go to `log.jsonl` with each person's commands and texts, by person and step.
The role-player never sees them.

## Check

`tests/test_sim.py` (in the suite): a world is its own; the migrations land in `public` and their
defaults read the world's clock; the app's `now()` and each browser's move with `advance`; a world
begins at `--at`; each person on their card's device; Rosa, on her iPhone, makes a project whose
event is tomorrow at 9 am, and a day later, at 9:30, the log screen offers it as going on now while
the evening before reads as past; Android reads a QR in the page and an iPhone cannot; a place is a
position the page gets once allowed; a copy is pasted into a text, and with nothing copied the rest
is sent; an iPhone's camera app opens the link in a code on a screen, an Android scanner reads a
screen through its camera and a fresh camera shows the room; a photo is picked from the set and read
by what it shows; a sign is up only once its leader printed it, a camera app reads it, and its
leader is named, a guest too; a phone's Share opens its share sheet, texted or copied, and a
desktop's copies; a group text takes one share to those of the cast on it, the rest in the side log,
and whoever is on it answers into it; Print opens a print sheet, canceled, saved as a PDF (where the
device keeps it, no sign) or printed on paper (the sign); a date and time picker reads as a person
reads it and takes their words; a switch drawn beside its words is one control; `wait 15` is the
world's minutes, its page kept as time passes, and it ends where the turn's time does; a page put down
lies as it was left till its person picks it up; a route held
while a page reloads is answered; the push service opens a real send to an endpoint it made, and
answers 410 once it is unsubscribed; Ken (Android, allowed) follows Rosa, she RSVPs, his `wait`
wakes, his lock screen shows it and tapping it opens the event, and a run's next turn is told it
once, while June at her desk said no and got nothing; June's iPhone can't in Safari, and installed,
signed in afresh and allowed, gets the next one.

`tests/test_sim_run.py` (in the suite; a fake player and a fake model, a real world with no
browser): a scenario's days, events and texts, each at its time on that person's clock; its group
texts, a run's world's and a world's by hand (Second Saturday's, June on Rosa's), told to
whoever is on one, and a text into one heard as from the group; a turn's
device and place; the prompts and whom they can text; the player's shell runs `./act` and nothing
else, a line as long as the turn, nothing moved to the background; a refused command is marked and a
turn always ends; while every turn going waits, time passes to the next line or the end of the wait;
a turn's waits end at the person's own next line; the side log's problems grouped; the budget ends
the turns before the interviews; the report, the interviews and the ranking.
