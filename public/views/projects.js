// Service projects — and THE FEED (FEED.md F2). Home is this list: each project
// card carries its current event plus that event's latest one or two service
// photos, in the same card. Also: project detail (its events), create, the event
// page (details + the event's whole feed), and the per-EVENT lead hub (QR,
// roster, who's-coming, close). Per-user RSVP/check-in state lives on the event.
import { api, apiBlobURL, currentUser, watch } from '../api.js';
import {
  el, esc, mount, clear, addForm, avatarEl, statusPill, emptyState, spinner,
  toast, toastErr, errMessage, fmtDate, fmtAt, fmtDateTime, fmtDuration, imagesStrip, locationControl, placeTag,
  TOKEN_RULE, showCode, fmtEarned, fmtCheckout, keptHere, printedFrom, pressed, checkinOpen, CHECKIN_CLOSED, CALLED_OFF, localDT, shareButton,
  deviceWord, cleanServerMsg, printNamed, plural, reportLine, aboutLine, calendarLink,
} from '../ui.js';
import { recordStrip, recordFeed } from './records.js';
import { activityCard, followButton, pushAsk } from './social.js';
import { scanQR, parseScan } from '../scan.js';
import { nameFirst } from '../name.js';
import { codeFirst } from '../codefirst.js';
import { refresh, refreshMe } from '../app.js';

// ---- shared helpers ---------------------------------------------------------

const PAGE = 30;   // Home's lists, a page at a time (the server caps limit at 100)

// Address type-ahead: the venues this community already uses (LOCATIONS.md §5).
// Typing one we recognize also hands the event that venue's coordinates, so
// photos logged there attach themselves — all server-side, nothing to wire here.
async function suggestLocations(q) {
  const rows = await api('/locations' + (q ? `?q=${encodeURIComponent(q)}` : ''));
  return (rows || []).map((l) => l.label);
}

function errNode(e) {
  return el(`<div class="empty">${esc(errMessage(e))}</div>`);
}

// A full-screen inline error with a way home (used for failed first loads).
function errScreen(e) {
  const card = el('<div class="card stack center"></div>');
  card.append(el(`<p>${esc(errMessage(e))}</p>`));
  card.append(el('<a class="act" href="#/projects">Back to projects</a>'));
  mount(card);
}

// An event's turnout: who is here now while it is live, and once it is over how
// many came and their time together (never "0 checked in" after the fact): the time
// of those checked out, so while anyone is still here it is so far, theirs not in it.
// Nothing before check-in opens: nobody can be here yet (eventMeta says who is going).
function turnout(ev) {
  if (ev.called_off) return null;   // eventMeta says so
  if (ev.is_over) {
    if (!ev.came_count) return 'No one checked in';
    return cameLine(ev);
  }
  if (!checkinOpen(ev)) return null;
  return `${ev.checked_in_count} here now`;
}

// How many came and their time, from the event's own counts: the turnout once it is over, and
// the printed roster's Total (rosterSheet), so the paper and the screen never disagree.
function cameLine(ev) {
  const time = fmtDuration(ev.minutes_volunteered);
  const here = ev.checked_in_count;
  return here ? `${ev.came_count} came · ${time} so far · ${here} still here, not counted yet` : `${ev.came_count} came · ${time} in all`;
}

// Before check-in opens, how many are going (their RSVPs, the event's going_count), of how many
// when the organizer said (volunteers_needed: no cap, so past it both are said); to its leader a
// link to them, Who's coming on the lead screen. In a card that is a link (the feed's) the tap is
// the link's own.
function goingTag(ev) {
  const n = ev.going_count || 0;
  const need = ev.volunteers_needed;
  const words = need ? (n > need ? `${n} going · ${need} needed` : `${n} of ${need} going`)
    : n ? `${n} going` : 'No one going yet';
  if (!ev.am_leader) return el(`<div class="tag">👥 ${esc(words)}</div>`);
  const tag = el(`<div class="tag">👥 <a href="#/events/${esc(ev.id)}/lead/coming">${esc(words)}</a></div>`);
  tag.querySelector('a').onclick = (e) => e.stopPropagation();
  return tag;
}

// The 📍/🗓/⏱/👥 meta block for one EVENT (occurrence), headed "Happening now"
// from its start until it is over. Its address links to the phone's maps, but in a
// card that is itself a link (`maps: false`, the feed's). `sign`: the lead screen's,
// whose place and date are on the printed sign. 👥 is its turnout, or before check-in
// opens who is going (goingTag).
function eventMeta(ev, { maps = true, sign = false } = {}) {
  const on = sign ? ' on-print' : '';
  const meta = el(`<div class="meta">
    ${placeTag(ev.location_text, { link: maps, cls: on })}
    <div class="tag${on}">🗓 ${esc(fmtDateTime(ev.starts_at))}</div>
    <div class="tag">⏱ ${esc(fmtDuration(ev.expected_minutes))}</div>
  </div>`);
  const t = turnout(ev);
  if (ev.called_off) meta.prepend(el('<div><span class="pill red">Called off</span></div>'));
  else meta.append(t ? el(`<div class="tag">👥 ${esc(t)}</div>`) : goingTag(ev));
  if (!ev.is_over && Date.now() >= new Date(ev.starts_at)) {
    meta.prepend(el('<div><span class="pill green">● Happening now</span></div>'));
  }
  return meta;
}

// What an event is, in one pill beside its action: Ended once it is over, whether its leader
// closed it or its time ran out; until then its status. Called off says so in its meta.
function eventPill(ev) {
  if (ev.called_off) return document.createDocumentFragment();
  return el(ev.is_over ? '<span class="pill muted">Ended</span>' : statusPill(ev.status));
}

// How the waiver is signed, said where it is shown and to someone going: at check-in, by
// scanning and I agree (DOMAIN.md, participations.checked_in_at), never ahead of the day.
// Read as this module loads, before the app draws over index.html: what the app is, said once.
const WHAT = document.getElementById('what')?.outerHTML ?? '';
const PAGES = document.getElementById('pages')?.innerHTML ?? '';
const WAIVER_AT_CHECKIN = 'You sign the waiver when you check in at the event: scanning its code and tapping I agree is your signature. Nothing to sign before.';
const GOING_WAIVER = 'You sign the waiver at check-in. Nothing to sign before.';

// Said to the organizer under the Waiver box, on making a project and on editing it.
const WAIVER_HINT = 'Our standard template is not legal advice. Edit it to fit your project and where it is, before real events. '
  + "Each volunteer taps I agree for themselves: no parent's signature is collected.";

// The project's waiver, folded, with how it is signed under its name, read before it is opened.
function waiverCard(waiver) {
  if (!waiver || !waiver.text) return document.createDocumentFragment();
  const det = el(`<details class="card"><summary>Waiver${waiver.version ? ` (v${esc(waiver.version)})` : ''}`
    + `<span class="muted small summary-note">${esc(WAIVER_AT_CHECKIN)}</span></summary></details>`);
  const wtext = el('<p class="muted small" style="white-space:pre-wrap"></p>');
  wtext.textContent = waiver.text;
  det.append(wtext);
  return det;
}

// What I did here while the event is still on: each of my check-outs, when, how long and its
// tokens, so Check in again beside it never leaves me wondering whether my check-out took.
// Once it is over the Ended chip says my time.
function myOutcome(ev) {
  const outs = ev.is_over ? [] : (ev.my_checkouts || []);
  const box = el('<div class="small my-outcome"></div>');
  for (const o of outs) box.append(el(`<div>${esc(fmtCheckout(o, { you: true, day: fmtDate(ev.starts_at) }))}</div>`));
  return outs.length ? box : document.createDocumentFragment();
}

// Asserted vs attested presence, wherever a check-in is shown, each named by what
// happened so neither reads as doubt (CHECKIN_PROOF.md §7.3).
function attestPill(attested) {
  return el(attested
    ? '<span class="pill green" title="A code was scanned between them and someone else here">🤝 Peer check-in</span>'
    : '<span class="pill asserted" title="Checked in on their own phone, with the button or the event\'s code">📱 Self check-in</span>');
}

// A start time in the past: a finger-slip on the date wheels (wrong year / AM-PM) would make an
// event that never shows under "Upcoming", so it is flagged before submit.
const pastStart = (v) => (new Date(v).getTime() < Date.now() - 12 * 3600e3
  ? 'This start time is in the past. Double-check the date.' : null);

// The Check in button is SCANNER-FIRST (CHECKIN_PROOF.md §7.1): try the camera so
// the check-in can be corroborated. With no scanner here, it goes to the event's
// own check-in screen: the waiver, and I agree. Cancelling is NOT the same
// as unavailable: backing out is a decision, so it does nothing.
async function scannerFirstCheckin(evt) {
  const res = await scanQR();
  if (res.text) {
    const hash = parseScan(res.text);
    if (hash) { location.hash = hash; return; }
    toast("That isn't an Active Impact code.");
    return;
  }
  if (res.cancelled) return;
  location.hash = `#/events/${evt.id}/checkin`;
}

// A compact action node reflecting one EVENT's is_over / participation / rsvp
// state machine, shared by the feed card, the detail's event rows, and the
// event detail head. Returns one node, or two together (Check in over ✓ Going, or over
// RSVP). `onDone()` fires after a successful
// action so the caller can refresh in place. `stopNav` swallows the click so a
// button living inside a card's <a> never navigates into the detail.
function actionEl(evt, onDone, { stopNav = false } = {}) {
  const guard = (e) => { if (stopNav) { e.preventDefault(); e.stopPropagation(); } };

  // Checked in: offer Check out (closes the participation, mints tokens), and
  // still once the event is over: whoever stayed to finish must be able to leave.
  if (evt.my_open_participation) {
    const btn = el('<button class="act primary">Check out</button>');
    btn.onclick = async (e) => {
      guard(e);
      btn.disabled = true;
      try {
        // Her code first, where no leader has scanned her (codefirst.js).
        if (!(await codeFirst(evt.id))) { btn.disabled = false; return; }
        const row = await api(`/participations/${evt.my_open_participation.id}/checkout`, { method: 'POST' });
        const n = row && row.tokens_awarded != null ? row.tokens_awarded : 0;
        toast(row.tokens_held > 0 ? `Checked out: ${fmtDuration(row.minutes)}, ${fmtEarned(row)}`
          : n > 0 ? `🎉 ${fmtEarned(row)}` : 'Checked out. Thanks!');
        onDone();
      } catch (err) { btn.disabled = false; toastErr(err); }
    };
    return btn;
  }

  // Over: no action, beside its Ended (eventPill) a thank-you chip with my time, or nothing.
  if (evt.is_over) {
    return evt.my_minutes_here > 0
      ? el(`<span class="pill green">🎉 ${esc(fmtDuration(evt.my_minutes_here))}</span>`)
      : document.createDocumentFragment();
  }

  // RSVP'd (not yet on site): the button says so, ✓ Going, and tapping it offers
  // to take the RSVP back. Once check-in opens, Check in comes first (camera
  // first, the waiver screen second). Someone who came today has nothing to cancel,
  // and checks in again if they come back (DOMAIN.md: re-check-in after checkout).
  if (evt.my_rsvp) {
    const going = el('<button class="act going">✓ Going</button>');
    going.onclick = async (e) => {
      guard(e);
      if (!confirm("Can't make it? This takes back your RSVP, and you come off the organizer's list.")) return;
      going.disabled = true;
      try { await api(`/events/${evt.id}/rsvp`, { method: 'DELETE' }); toast('RSVP taken back'); onDone(); }
      catch (err) { going.disabled = false; toastErr(err); }
    };
    if (!checkinOpen(evt)) return going;
    const back = (evt.my_checkouts || []).length > 0;
    const btn = checkinBtn(evt, guard, { again: back });
    if (back) return btn;
    const both = document.createDocumentFragment();
    both.append(btn, going);
    return both;
  }

  // Nothing yet: offer RSVP; and once check-in opens, Check in over it, as over ✓ Going: someone
  // at the event who never RSVPed checks in all the same (the check-in RSVPs them too).
  const btn = el('<button class="act primary">RSVP</button>');
  btn.onclick = async (e) => {
    guard(e);
    btn.disabled = true;
    try {
      if (!(await nameFirst())) { btn.disabled = false; return; }
      await api(`/events/${evt.id}/rsvp`, { method: 'POST' }); onDone();
    } catch (err) { btn.disabled = false; toastErr(err); }
  };
  if (!checkinOpen(evt)) return btn;
  btn.classList.remove('primary');
  const both = document.createDocumentFragment();
  both.append(checkinBtn(evt, guard), btn);
  return both;
}

// Check in (camera first, the event's own check-in screen second: scannerFirstCheckin), or
// after a check-out of mine here Check in again, again on its own line, so the button is as
// wide as Check in and the details beside it keep their width (style.css, .act.again).
function checkinBtn(evt, guard, { again = false } = {}) {
  const btn = el(again ? '<button class="act primary again">Check in <span>again</span></button>'
    : '<button class="act primary">Check in</button>');
  btn.onclick = async (e) => {
    guard(e);
    btn.disabled = true;
    try { await scannerFirstCheckin(evt); }
    catch (err) { toastErr(err); }
    finally { btn.disabled = false; }
  };
  return btn;
}

// Under a ✓ Going, wherever actionEl put one in `cell`: Add to calendar for that event, then,
// each once a screen (style.css), the way to be told on this phone if it moves (not to its
// organizer, who moves it), that the waiver is signed at check-in, and to a guest that it is kept
// on this browser only (keptHere). Nothing without a ✓ Going.
function goingNote(cell, ev, title) {
  const note = document.createDocumentFragment();
  if (cell.querySelector('.going')) {
    note.append(calendarLink(ev, title));
    if (!ev.am_leader) note.append(pushAsk('🔔 Tell me if it moves or is called off'));
    note.append(el(`<p class="small muted at-checkin">${esc(GOING_WAIVER)}</p>`), keptHere());
  }
  return note;
}

// Who organized an event I came to, once it is over, with Follow beside each: an organizer
// invites only those they follow or who follow them (SOCIAL.md S12), so this is the way to the
// next one. Nothing where the only organizer is me.
function organizersCard(organizers) {
  const me = currentUser();
  const others = (organizers || []).filter((p) => !me || p.id !== me.id);
  const out = document.createDocumentFragment();
  if (!others.length) return out;
  const card = el('<section class="card stack"></section>');
  for (const p of others) {
    const say = el('<p class="small muted" style="margin:0"></p>');
    const paint = () => {
      say.textContent = p.is_following ? `${p.display_name} can invite you to the next one.`
        : `Follow ${p.display_name} so they can invite you to the next one.`;
    };
    const row = el('<div class="row" style="align-items:center"></div>');
    row.append(avatarEl(p), el(`<a class="grow" href="#/u/${esc(p.id)}">${esc(p.display_name)}</a>`),
      followButton(p, { cls: 'act', onChange: paint }));
    paint();
    card.append(row, say);
  }
  out.append(el('<div class="section-label">Organized by</div>'), card);
  return out;
}

// A project_card -> a tappable card node: cover on top, a details-left /
// action-right row for the embedded event, then THE PHOTOS — the newest one or
// two service records logged at that event, inside this same card (FEED.md F3).
// The button acts in place (re-fetches GET /events/:id) so the current tab and
// scroll survive, and never navigates (stopNav) despite the <a>. A project with
// no listable event shows a muted note.
function projectCard(p) {
  const card = el(`<a class="card" href="#/projects/${p.id}" style="display:block"></a>`);
  // Prefer the EVENT's own cover (an event with photos shows its cover on the
  // feed); fall back to the durable project cover.
  const coverId = (p.event && p.event.cover_image_id) || p.cover_image_id;
  if (coverId) {
    const cov = el('<img class="cover" alt="">');
    apiBlobURL(`/images/${coverId}`).then((u) => { cov.src = u; }).catch(() => {});
    card.append(cov);
  }
  const body = el('<div></div>');
  card.append(body);
  const renderBody = (evt) => {
    clear(body);
    const row = el('<div class="row" style="align-items:center; gap:.75rem"></div>');
    const details = el('<div class="grow" style="min-width:0"></div>');
    details.append(el(`<h3 class="grow">${esc(p.title)}</h3>`), agesLine(p, 'small'));
    if (evt) {
      details.append(eventMeta(evt, { maps: false }));
      row.append(details);
      const cell = el('<div class="action-cell"></div>');
      cell.append(eventPill(evt));
      cell.append(actionEl(evt, async () => {
        await refreshMe();
        const fresh = await api('/events/' + evt.id);
        renderBody(fresh);
      }, { stopNav: true }));
      row.append(cell);
      body.append(row, myOutcome(evt), goingNote(cell, evt, p.title), eventRecords(evt));
    } else {
      details.append(el('<div class="muted small">No upcoming events</div>'));
      row.append(details);
      body.append(row);
    }
  };
  renderBody(p.event);
  return card;
}

// The photos on an event: its latest one or two, plus a way into the rest.
// Returns an empty fragment-ish node when there is nothing logged yet, so the
// card simply looks like it always did.
function eventRecords(evt) {
  const wrap = el('<div class="event-records"></div>');
  const strip = recordStrip(evt.records);
  if (strip) wrap.append(strip);
  const extra = (evt.record_count || 0) - ((evt.records || []).length);
  if (extra > 0) {
    const more = el(`<a class="small muted block" href="#/events/${esc(evt.id)}">+ ${esc(extra)} more from this event</a>`);
    more.onclick = (e) => { e.stopPropagation(); };  // don't fall through to the project
    wrap.append(more);
  }
  return wrap;
}

// ---- list -------------------------------------------------------------------

export async function listView() {
  // The tab and the search are kept in this page's history entry (history.state), so Back to the
  // feed finds them as they were left; Home, tapped, is a new entry: the feed afresh.
  const kept = (history.state && history.state.feed) || {};
  let scope = kept.scope || 'upcoming';
  let q = (kept.q || '').trim();
  const keep = () => history.replaceState({ ...history.state, feed: { scope, q: search.value } }, '');

  const results = el('<div class="stack"></div>');

  const tabs = el('<div class="row tabs" style="gap:.4rem"></div>');
  const tabBtns = {};
  // Following sits INSIDE the one feed (SOCIAL.md S9) rather than mixing activity
  // into the project cards — same screen, same scroll, different card shape.
  for (const [key, txt] of [['upcoming', 'Upcoming'], ['following', 'Following'], ['past', 'Past'], ['mine', 'Mine']]) {
    const b = el(`<button class="act grow">${txt}</button>`);
    b.onclick = () => { if (scope === key) return; scope = key; keep(); setActive(); load(); };
    tabBtns[key] = b;
    tabs.append(b);
  }
  const setActive = () => { for (const k in tabBtns) pressed(tabBtns[k], k === scope); };
  setActive();

  const search = el('<input type="search" placeholder="Search projects" autocomplete="off">');
  search.value = search.defaultValue = kept.q || '';   // kept, not typing (formIsDirty, app.js)
  let timer;
  search.oninput = () => {
    keep();
    clearTimeout(timer);
    timer = setTimeout(() => { q = search.value.trim(); load(); }, 250);
  };

  // Home's primary action is the ＋ Log FAB; starting a project is an organizer
  // move, so it sits here as a quieter control.
  const newBtn = el('<a class="act ghost block" href="#/projects/new">＋ New service project</a>');

  const rowsFor = (words, offset = 0) => api(
    (scope === 'following' ? '/feed/following?' : `/projects?scope=${scope}&`)
    + `${words ? `q=${encodeURIComponent(words)}&` : ''}limit=${PAGE}&offset=${offset}`);
  // `bare`: the tab holds nothing at all, so a search misses whatever is typed: the line says
  // the tab is empty, not that the words missed.
  const emptyMsg = (bare) => scope === 'mine'
    ? (bare ? "You haven't joined or led any projects yet." : `None of your projects matches "${q}".`)
    : scope === 'past' ? (bare ? 'No past projects yet.' : `No past projects match "${q}".`)
    : scope === 'following'
      ? (bare ? "Nothing yet. Open somebody's profile and follow them to see what they do."
              : `Nothing from the people you follow matches "${q}".`)
      : bare ? 'No upcoming projects yet. Post one.' : `No upcoming projects match "${q}".`;
  // Home with nothing upcoming is a visitor's first sight of the app, sent by a note or a post:
  // a line each for the three who come (index.html's). Where something was posted once, it says
  // first that nothing is upcoming; where nothing ever was, that line would only say nobody is here.
  const firstVisit = (nothing) => el(`<div class="empty intro">${nothing ? '' : `<p>${esc(emptyMsg(true))}</p>`}
    ${WHAT}${PAGES}</div>`);

  // Tab taps and keystrokes both call load(), so two can be in flight at once —
  // and the slower one used to win the paint, putting project cards under the
  // Following tab. Whoever started last owns the container.
  let loadSeq = 0;

  async function load() {
    const mine = ++loadSeq;
    clear(results).append(spinner());
    const following = scope === 'following';
    let rows;
    let bare = false;
    let nothing = false;   // no project at all, upcoming or past
    try {
      rows = await rowsFor(q);
      if (!rows.length && mine === loadSeq) bare = !q || !(await rowsFor('')).length;
      if (bare && scope === 'upcoming') nothing = !(await api('/projects?scope=past')).length;
    } catch (e) {
      if (e && e.detail === 'unauthorized') throw e;
      if (mine !== loadSeq) return;
      finder.classList.remove('hidden');
      clear(results).append(errNode(e));
      return;
    }
    if (mine !== loadSeq) return;      // a newer tab or search already owns this
    finder.classList.toggle('hidden', nothing);
    clear(results);
    // The search box STAYS on every tab — a control that disappears under you is
    // more disorienting than one that changes what it searches. Following
    // matches the person or the project; the others match projects.
    search.placeholder = following ? 'Search people and projects' : 'Search projects';
    if (!rows.length) {
      results.append(scope === 'upcoming' && bare ? firstVisit(nothing) : emptyState(emptyMsg(bare)));
      return;
    }
    // A page, and "Load more" under it until one comes short: a year in, Past is longer than one.
    const add = (page, offset) => {
      for (const row of page) results.append(following ? activityCard(row) : projectCard(row));
      if (page.length < PAGE) return;
      const more = el('<button class="act block">Load more</button>');
      more.onclick = async () => {
        more.disabled = true;
        try {
          const next = await rowsFor(q, offset + PAGE);
          if (mine !== loadSeq) return;
          more.remove();
          add(next, offset + PAGE);
        } catch (e) { more.disabled = false; toastErr(e); }
      };
      results.append(more);
    };
    add(rows, 0);
  }

  // Unshown till the first load finds something posted: a search box over nothing reads as a
  // place nobody uses.
  const finder = el('<div class="stack hidden"></div>');
  finder.append(search, tabs);
  const root = el('<div class="stack"></div>');
  root.append(newBtn, finder, results, aboutLine());
  mount(root);
  await load();
}

// The link a project is sent by, without its #: the server gives that one the project's own card,
// its name and place (app/main.py project_card), as a text or a post shows it. With it, the day
// and place of the event `next` gives, in the sender's own time, said as theirs once they are
// going to it or at it: else the friend meets "1 going" and nothing says who.
function projectShare(project, next, cls) {
  return shareButton(project.title, `${location.origin}/projects/${project.id}`, cls, () => {
    const ev = next();
    if (!ev) return '';
    const when = `${fmtDateTime(ev.starts_at)} at ${ev.location_text}`;
    const mine = ev.my_open_participation ? "I'm at" : ev.my_rsvp ? "I'm going to" : '';
    return mine ? `${mine} ${project.title}, ${when}. Come?` : when;
  });
}

// The invite picker: everyone you follow or who follows you, each a single tap; with no one to
// pick, the link to send instead (`share`, a projectShare). A filter appears once the list is
// long enough to need one.
function invitePicker(scope, id, share) {
  const card = el('<div class="card stack"></div>');
  card.append(el('<div class="section-label" style="margin:0;padding:0;border:none">Invite someone</div>'));
  const list = el('<div class="stack"></div>');
  const filter = el('<input type="search" placeholder="Filter people" autocomplete="off" class="hidden">');
  card.append(filter, list);
  clear(list).append(spinner());

  api(`/${scope}/${id}/invitable?limit=100`)
    .then((people) => {
      if (!card.isConnected) return;
      clear(list);
      if (!people.length) {
        const nobody = el('<div class="stack nobody-to-invite"></div>');
        nobody.append(emptyState('People you follow, or who follow you, show up here. Send them the link instead.'),
          share());
        list.append(nobody);
        return;
      }
      filter.classList.toggle('hidden', people.length < 8);
      const rows = people.map((p) => inviteRow(scope, id, p));
      for (const r of rows) list.append(r.node);
      filter.oninput = () => {
        const q = filter.value.trim().toLowerCase();
        for (const r of rows) r.node.classList.toggle('hidden', q && !r.name.includes(q));
      };
    })
    .catch((e) => { if (card.isConnected) clear(list).append(errNode(e)); });

  return card;
}

// One person: tap once to invite, and the button says so afterwards.
function inviteRow(scope, id, person) {
  const node = el('<div class="card row"></div>');
  node.append(avatarEl(person));
  node.append(el(`<a class="grow record-author" href="#/u/${esc(person.id)}">${esc(person.display_name)}</a>`));
  const btn = el('<button class="act"></button>');
  const paint = () => {
    btn.textContent = person.invited ? '✓ Invited' : 'Invite';
    btn.classList.toggle('primary', !person.invited);
    btn.disabled = !!person.invited;      // one invitation per person per project
  };
  paint();
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      if (!(await nameFirst())) { btn.disabled = false; return; }   // the invite names me to them
      await api(`/${scope}/${id}/invite`, { body: { user_ids: [person.id] } });
      person.invited = true;
      paint();
      toast(`Invited ${person.display_name}`);
    } catch (e) { btn.disabled = false; toastErr(e); }
  };
  node.append(btn);
  return { node, name: (person.display_name || '').toLowerCase() };
}

// ---- create -----------------------------------------------------------------

// How long an event is planned for, in hours as people plan; the
// API keeps minutes (expected_minutes), so minutesFrom turns the field back before it is sent.
const hoursField = (minutes) => ({ name: 'hours', label: 'How long (hours)', type: 'number', required: true,
  min: 0.25, step: 'any', value: Math.round(minutes / 60 * 100) / 100, attrs: { max: 12 } });
const minutesFrom = (body) => {
  if (body.hours != null) body.expected_minutes = Math.round(body.hours * 60);
  delete body.hours;
};

// How many an event needs, asked wherever its hours are: optional, shown beside who is going
// (goingTag).
const neededField = (value) => ({ name: 'volunteers_needed', label: 'How many volunteers do you need?',
  type: 'number', min: 1, step: 1, placeholder: 'Optional', value, allowClear: true,
  attrs: { max: 9999, inputmode: 'numeric' }, hint: 'Shows as "3 of 12 going". Nobody is turned away.' });

// Who can come: every listing a parent or teen meets leads with
// ages. Two numbers say each one they met; the server phrases them (serializers.who_can_come).
const AGES_HINT = "Parents and teens look for this first: it shows under your project's name.";
const agesFields = (p = {}) => [
  { name: 'min_age', label: 'Youngest age who can come', type: 'number', min: 1, step: 1,
    placeholder: 'Any age', value: p.min_age, allowClear: true, attrs: { max: 99, inputmode: 'numeric' } },
  { name: 'adult_under', label: 'With an adult if under', type: 'number', min: 2, step: 1,
    placeholder: 'No one needs an adult', value: p.adult_under, allowClear: true,
    attrs: { max: 99, inputmode: 'numeric' },
    hint: AGES_HINT },
];
// Under the ages as they are typed, her own line as parents will read it, or why it would be
// refused (GET /projects/who-can-come: a fixed example misled). The
// newest answer wins.
function agesHint(form) {
  const [low, adult] = ['min_age', 'adult_under'].map((n) => form.querySelector(`[name=${n}]`));
  const hint = adult.parentElement.querySelector('.hint');
  let asked = 0;
  const say = async () => {
    const n = ++asked;
    const q = new URLSearchParams();
    if (low.value !== '') q.set('min_age', low.value);
    if (adult.value !== '') q.set('adult_under', adult.value);
    let text = AGES_HINT;
    try {
      const { who_can_come: line } = await api('/projects/who-can-come?' + q);
      if (line) text = `Parents and teens read, under its name: "${line}"`;
    } catch (e) {
      if (Array.isArray(e.detail)) text = cleanServerMsg(e.detail[0].msg);
    }
    if (n === asked) hint.textContent = text;
  };
  for (const box of [low, adult]) box.addEventListener('input', say);
  if (low.value !== '' || adult.value !== '') say();
}
// The line under a project's name, when its organizer said who can come.
const agesLine = (p, cls = '') => (p.who_can_come ? el(`<p class="who-can-come ${cls}">${esc(p.who_can_come)}</p>`) : '');

export async function newView() {
  let coords = null; // optional: pins the first event for photo matching (F5)
  const form = addForm({
    title: 'New service project',
    submit: 'Create project',
    fields: [
      { name: 'title', label: 'Title', required: true },
      { name: 'description', label: 'Description', type: 'textarea', placeholder: 'What are you doing, and what should volunteers bring?' },
      ...agesFields(),
      { name: 'location_text', label: 'Location', required: true, placeholder: 'Where to meet', suggest: suggestLocations, hint: 'Anyone can see this, even a home address. The first event is created here. You can add more events later.' },
      { name: 'starts_at', label: 'Starts at', type: 'datetime-local', required: true, hint: 'When the first event begins.',
        validate: pastStart },
      hoursField(120),
      neededField(),
      { name: 'waiver_text', label: 'Waiver', type: 'textarea', rows: 6, placeholder: 'Leave blank to use the standard template.',
        hint: `Leaving the waiver blank uses our standard template. ${WAIVER_HINT}` },
    ],
    onSubmit: async (body) => {
      minutesFrom(body);
      if (body.starts_at) body.starts_at = new Date(body.starts_at).toISOString();
      if (coords) { body.lat = coords.lat; body.lon = coords.lon; }
      if (!(await nameFirst())) return false;
      const proj = await api('/projects', { body });
      location.hash = '#/projects/' + proj.id;
    },
  });
  agesHint(form);
  // Sits above the submit button, inside the form's own stack.
  form.insertBefore(locationControl((p) => { coords = p; }), form.lastElementChild.previousElementSibling);
  form.lastElementChild.before(el('<p class="small muted">Anyone can see it as soon as you create it. '
    + 'Neither you nor your volunteers need an account or app: they tap your link and give a name.</p>'));

  const root = el('<div class="stack"></div>');
  root.append(form);
  mount(root);
}

// ---- detail (the durable service project) -----------------------------------

export async function detailView(id) {
  mount(spinner());
  let p;
  try {
    p = await api('/projects/' + id);
  } catch (e) {
    if (e && e.detail === 'unauthorized') throw e;
    errScreen(e);
    return;
  }

  const root = el('<div class="stack"></div>');

  // Cover (primary image) — full-width at the top of the detail.
  if (p.primary_image_id) {
    const cov = el('<img class="cover" alt="">');
    apiBlobURL(`/images/${p.primary_image_id}`).then((u) => { cov.src = u; }).catch(() => {});
    root.append(cov);
  }

  // Images strip (leaders can add/remove/set cover).
  root.append(imagesStrip('project', id, p.image_ids, { canEdit: p.am_leader, onChange: refresh, primaryId: p.primary_image_id }));

  // Title + description.
  const head = el('<section class="card stack"></section>');
  head.append(el(`<h1>${esc(p.title)}</h1>`), agesLine(p));
  if (p.description && p.description.trim()) {
    const body = el('<p></p>');
    body.textContent = p.description;
    head.append(body);
  }
  root.append(head);

  // Share / Follow / Invite — available to every signed-in viewer.
  const social = el('<div class="row" style="gap:.5rem"></div>');
  const next = () => (p.events || []).find((ev) => !ev.is_over);
  const shareBtn = projectShare(p, next, 'act grow');

  const followBtn = el('<button class="act grow"></button>');
  const followers = el('<div class="small muted"></div>');
  const paintFollow = () => {
    followBtn.textContent = p.is_following ? '✓ Following' : 'Follow';
    followBtn.classList.toggle('primary', !!p.is_following);
    followers.textContent = plural(p.follower_count || 0, 'follower');
  };
  followBtn.onclick = async () => {
    followBtn.disabled = true;
    const method = p.is_following ? 'DELETE' : 'POST';
    try {
      const r = await api('/projects/' + id + '/follow', { method });
      p.is_following = r.is_following;
      p.follower_count = r.follower_count;
      paintFollow();
    } catch (e) { toastErr(e); }
    finally { followBtn.disabled = false; }
  };
  paintFollow();

  // Invite: the people in your follow graph, either direction (SOCIAL.md §5b).
  const inviteBtn = el('<button class="act grow">Invite</button>');
  const inviteSlot = el('<div></div>');
  inviteBtn.onclick = () => {
    if (inviteSlot.firstChild) { clear(inviteSlot); return; }   // tap again to close
    clear(inviteSlot).append(invitePicker('projects', id, () => projectShare(p, next, 'act primary block')));
  };

  social.append(shareBtn, followBtn, inviteBtn);
  root.append(social, followers, inviteSlot);

  // Leader: edit the durable project (title / description / waiver). A guest leader is told
  // only this phone can (keptHere), as a guest giver is on their offer.
  if (p.am_leader) {
    const bar = el('<div class="row"></div>');
    const edit = el('<button class="act grow">Edit project</button>');
    edit.onclick = () => openEdit(id, p);
    bar.append(edit);
    root.append(bar, keptHere('Only this phone or browser can edit this project.'));
  }

  // Events (occurrences): upcoming first, then past (server-ordered). Each row
  // carries its own meta + status + action; leaders get a Manage link + Add event.
  root.append(el('<div class="section-label">Events</div>'));
  if (p.am_leader) root.append(addEventControl(id, p.events || []));
  if (!p.events || !p.events.length) {
    root.append(emptyState('No events scheduled yet.'));
  } else {
    // The server orders upcoming ASC then past DESC, so the NEXT ONE UP is the
    // first not-over event — computed, not assumed to be row one.
    const nextUp = p.events.find((ev) => !ev.is_over);
    for (const ev of p.events) {
      root.append(eventRow(ev, p, { nextUp: nextUp && ev.id === nextUp.id }));
    }
  }

  // Organizers (project_leaders — project-wide powers). Leaders add/remove here.
  root.append(el('<div class="section-label">Organizers</div>'));
  const orgWrap = el('<section class="card stack"></section>');
  for (const lead of p.leaders || []) {
    const row = el('<div class="row"></div>');
    row.append(avatarEl(lead));
    row.append(el(`<a class="grow" href="#/u/${esc(lead.id)}">${esc(lead.display_name)}</a>`));
    if (p.am_leader && !(p.owner && lead.id === p.owner.id)) {
      const x = el('<button class="act del" title="Remove organizer">✕</button>');
      x.onclick = async () => {
        if (!confirm(`Remove ${lead.display_name} as an organizer?`)) return;
        try {
          await api(`/projects/${id}/leaders/${encodeURIComponent(lead.id)}`, { method: 'DELETE' });
          toast('Organizer removed');
          refresh();
        } catch (e) { toastErr(e); }
      };
      row.append(x);
    }
    orgWrap.append(row);
  }
  if (p.am_leader) {
    const alForm = el('<form class="row" style="gap:.4rem"></form>');
    const alInput = el('<input class="grow" name="email" placeholder="Add organizer by email" aria-label="Add organizer by email" autocomplete="off" inputmode="email" autocapitalize="none" autocorrect="off" spellcheck="false">');
    alForm.append(alInput, el('<button class="act" type="submit">Add</button>'));
    const alBtn = alForm.querySelector('button');
    alForm.onsubmit = async (e) => {
      e.preventDefault();
      const em = alInput.value.trim().toLowerCase();
      if (!em || alBtn.disabled) return;
      alBtn.disabled = true; // no double-submit race ("added" then "already a leader")
      try {
        await api(`/projects/${id}/leaders`, { body: { email: em } });
        toast('Organizer added');
        refresh();
      } catch (ex) {
        if (ex.detail === 'user_not_found') toast('No account with that email. Ask them to sign up (free), then add them.');
        else toastErr(ex);
      } finally { alBtn.disabled = false; }
    };
    orgWrap.append(alForm, el('<p class="small muted" style="margin:0">They need a free account. An organizer can show the check-in code, see who came and edit events.</p>'));
  }
  root.append(orgWrap);

  root.append(waiverCard(p.waiver));
  if (!p.am_leader) root.append(reportLine('project', `/projects/${p.id}`, p.title));
  root.append(aboutLine());

  // Someone with no part in this project yet (a friend opening its link) gets no floating button
  // over it, which sat on the next event's RSVP on their first screen (style.css).
  if (!p.am_leader && !(p.events || []).some((ev) => ev.my_rsvp || ev.my_open_participation || (ev.my_checkouts || []).length)) {
    root.classList.add('newcomer');
  }

  mount(root);
}

// One event row on the project detail: meta-left, status + action-right, this
// event's latest photos, and (leader) a Manage link into the event lead hub. The
// NEXT event up is marked and accented. The action refreshes just this row in
// place (re-fetch GET /events/:id) so scroll + the rest of the page survive.
function eventRow(event, project, { nextUp = false } = {}) {
  const card = el(`<section class="card stack${nextUp ? ' next-up' : ''}"></section>`);
  const render = (ev) => {
    clear(card);
    if (nextUp) card.append(el('<div class="next-up-tag">Next up</div>'));
    const row = el('<div class="row" style="align-items:center; gap:.75rem"></div>');
    // A small leading thumbnail when the event has its own cover photo.
    if (ev.cover_image_id) {
      const th = el('<img class="thumb" alt="">');
      apiBlobURL(`/images/${ev.cover_image_id}`).then((u) => { th.src = u; }).catch(() => {});
      row.append(th);
    }
    const left = el('<div class="grow" style="min-width:0"></div>');
    left.append(eventMeta(ev));
    row.append(left);
    const cell = el('<div class="action-cell"></div>');
    cell.append(eventPill(ev));
    cell.append(actionEl(ev, async () => {
      await refreshMe();
      Object.assign(event, await api('/events/' + ev.id));
      render(event);
    }));
    row.append(cell);
    card.append(row, myOutcome(ev), goingNote(cell, ev, project.title));
    card.append(eventRecords(ev));
    card.append(el(`<a class="act ghost block" href="#/events/${ev.id}">Open event</a>`));
    if (project.am_leader) card.append(el(`<a class="act ghost block" href="#/events/${ev.id}/lead">Manage</a>`));
  };
  render(event);
  return card;
}

// Leader control: "＋ Add event" toggles a small form (schedule another
// occurrence) → POST /projects/:id/events → refresh the detail. It opens with the place, hours
// and how many of the last of `events` (the latest start): only when is new.
function addEventControl(id, events) {
  const last = [...events].sort((a, b) => Date.parse(b.starts_at) - Date.parse(a.starts_at))[0] || {};
  const wrap = el('<div></div>');
  const openBtn = el('<button class="act primary block">＋ Add event</button>');
  openBtn.onclick = () => {
    clear(wrap);
    let coords = null;
    const form = addForm({
      title: 'Add event',
      submit: 'Add event',
      fields: [
        { name: 'starts_at', label: 'Starts at', type: 'datetime-local', required: true,
          validate: pastStart },
        { name: 'location_text', label: 'Location', required: true, placeholder: 'Where to meet', suggest: suggestLocations,
          value: last.location_text },
        hoursField(last.expected_minutes || 120),
        neededField(last.volunteers_needed),
      ],
      onSubmit: async (body) => {
        minutesFrom(body);
        if (body.starts_at) body.starts_at = new Date(body.starts_at).toISOString();
        if (coords) { body.lat = coords.lat; body.lon = coords.lon; }
        await api(`/projects/${id}/events`, { body });
        toast('Event added');
        refresh();
      },
    });
    form.insertBefore(locationControl((p) => { coords = p; }), form.lastElementChild.previousElementSibling);
    const cancel = el('<button class="act ghost block">Cancel</button>');
    cancel.onclick = () => { form.forget(); refresh(); };
    wrap.append(form, cancel);
  };
  wrap.append(openBtn);
  return wrap;
}

// How many of those coming a change was news to (told.py), for whoever made it.
const wereTold = (n) => `${plural(n, 'person')} coming ${n === 1 ? 'was' : 'were'} told`;

// Leader control: correct THIS occurrence — when, where, how long, and (the new
// bit) where exactly, so photos logged nearby attach to it automatically.
function editEventControl(ev) {
  const wrap = el('<div></div>');
  const openBtn = el('<button class="act ghost block">Edit event</button>');
  openBtn.onclick = () => {
    clear(wrap);
    let coords = (ev.lat != null && ev.lon != null) ? { lat: ev.lat, lon: ev.lon } : null;
    const form = addForm({
      title: 'Edit event',
      submit: 'Save event',
      fields: [
        { name: 'starts_at', label: 'Starts at', type: 'datetime-local', required: true, value: localDT(ev.starts_at) },
        { name: 'location_text', label: 'Location', required: true, value: ev.location_text, suggest: suggestLocations },
        hoursField(ev.expected_minutes),
        neededField(ev.volunteers_needed),
      ],
      onSubmit: async (body) => {
        // Only what was changed is sent. The start read back from the wall clock is to the
        // minute, and in the hour that comes twice when the clocks fall back it is the first
        // one; a length over 12 hours, planned before that bound, would be refused if sent.
        if (body.starts_at === localDT(ev.starts_at)) delete body.starts_at;
        else if (body.starts_at) body.starts_at = new Date(body.starts_at).toISOString();
        minutesFrom(body);
        if (body.expected_minutes === ev.expected_minutes) delete body.expected_minutes;
        if (coords) { body.lat = coords.lat; body.lon = coords.lon; }
        const done = await api(`/events/${ev.id}`, { method: 'PATCH', body });
        toast(done.told ? `Saved. ${wereTold(done.told)}` : 'Event saved');
        refresh();
      },
    });
    form.insertBefore(
      locationControl((p) => { coords = p; }, { pinned: coords != null }),
      form.lastElementChild.previousElementSibling,
    );
    const cancel = el('<button class="act ghost block">Cancel</button>');
    cancel.onclick = () => { form.forget(); refresh(); };
    wrap.append(form, cancel);
  };
  wrap.append(openBtn);
  return wrap;
}

// Inline edit form (leaders only): the DURABLE project fields only. Schedule /
// location are per-event and edited elsewhere. A changed waiver_text versions
// server-side.
function openEdit(id, p) {
  const form = addForm({
    title: 'Edit project',
    submit: 'Save changes',
    fields: [
      { name: 'title', label: 'Title', required: true, value: p.title },
      { name: 'description', label: 'Description', type: 'textarea', value: p.description || '', allowClear: true },
      ...agesFields(p),
      { name: 'waiver_text', label: 'Waiver', type: 'textarea', rows: 6, value: (p.waiver && p.waiver.text) || '', hint: WAIVER_HINT },
    ],
    onSubmit: async (body) => {
      await api('/projects/' + id, { method: 'PATCH', body });
      toast('Saved');
      refresh();
    },
  });
  agesHint(form);
  const cancel = el('<button class="act ghost block">Cancel</button>');
  cancel.onclick = () => { form.forget(); refresh(); };
  const root = el('<div class="stack"></div>');
  root.append(form, cancel);
  mount(root);
}

// ---- event detail (optional deep-link target: #/events/:id) -----------------

export async function eventDetailView(eventId) {
  mount(spinner());
  let ev;
  try {
    ev = await api('/events/' + eventId);
  } catch (e) {
    if (e && e.detail === 'unauthorized') throw e;
    errScreen(e);
    return;
  }
  const project = ev.project || {};

  const root = el('<div class="stack"></div>');
  // Prefer the event's own cover; fall back to the durable project cover.
  const coverId = ev.cover_image_id || project.cover_image_id;
  if (coverId) {
    const cov = el('<img class="cover" alt="">');
    apiBlobURL(`/images/${coverId}`).then((u) => { cov.src = u; }).catch(() => {});
    root.append(cov);
  }

  // The head refreshes IN PLACE after an action, like the feed card and the
  // project page's event rows already do. A whole-view refresh() here was a real
  // wart: check in, open "Show my code", and on a slow connection the late
  // re-render replaced the page and closed it again under your finger.
  const head = el('<section class="card stack"></section>');
  const codeSlot = el('<div></div>');
  const renderHead = (e) => {
    clear(head);
    const top = el('<div class="row" style="align-items:center; gap:.75rem"></div>');
    const left = el('<div class="grow" style="min-width:0"></div>');
    left.append(el(`<h1 class="grow">${esc(project.title)}</h1>`));
    left.append(eventMeta(e));
    top.append(left);
    const cell = el('<div class="action-cell"></div>');
    cell.append(eventPill(e));
    if (e.my_open_participation) cell.append(attestPill(e.my_open_participation.attested));
    cell.append(actionEl(e, async () => {
      await refreshMe();
      const fresh = Object.assign(ev, await api('/events/' + eventId));
      renderHead(fresh);
      syncCodeCard(fresh);
    }));
    top.append(cell);
    head.append(top, myOutcome(e), goingNote(cell, e, project.title));
  };

  // Invite to THIS occurrence: "come on Saturday", as opposed to the project page's
  // "come to this project". Separate invitations, separate pickers. Not once it is
  // over: there is nothing left to come to (the server refuses it too, event_over).
  const inviteBtn = el('<button class="act block">Invite people</button>');
  const inviteSlot = el('<div></div>');
  inviteBtn.onclick = () => {
    if (inviteSlot.firstChild) { clear(inviteSlot); return; }
    clear(inviteSlot).append(invitePicker('events', eventId, () => projectShare(project, () => ev, 'act primary block')));
  };

  // My personal code for this event, the thing OTHER people scan to check in
  // (CHECKIN_PROOF.md §5.2). Any attendee, not just leaders, until the event is over,
  // when it checks no one in; and, over or not, while my check-outs here hold tokens or no
  // leader's scan backs them yet (`backed`), for a leader's scan to release and verify them
  // (scan.py _back_after). It appears the moment you become one, and is never rebuilt
  // once shown: rebuilding it would close a card somebody is holding up to a camera (its
  // words change in place, sayCodeIsFor).
  const syncCodeCard = (e) => {
    const outs = e.my_checkouts || [];
    const held = outs.reduce((n, o) => n + (o.tokens_held || 0), 0);
    const unverified = outs.some((o) => !o.backed && !o.leads);
    const attending = held > 0 || unverified || (!e.is_over && !!(e.my_rsvp || e.my_open_participation));
    if (attending && !codeSlot.firstChild) codeSlot.append(myCodeCard(eventId));
    else if (!attending) clear(codeSlot);
    const leads = [e.my_open_participation, ...outs].some((o) => o && o.leads);
    if (codeSlot.firstChild) sayCodeIsFor(codeSlot.firstChild, held, e.my_open_participation, leads, unverified);
  };

  renderHead(ev);
  syncCodeCard(ev);
  root.append(head);
  if (!ev.is_over) root.append(inviteBtn, inviteSlot);
  else if (!ev.am_leader && (ev.my_checkouts.length || ev.my_open_participation)) root.append(organizersCard(project.organizers));
  root.append(codeSlot);

  // Event photos: leaders can add/remove/set the event cover right here.
  if (ev.am_leader) {
    root.append(imagesStrip('event', eventId, ev.image_ids, { canEdit: true, onChange: refresh, primaryId: ev.cover_image_id }));
  }

  if (ev.am_leader) {
    root.append(el(`<a class="act ghost block" href="#/events/${eventId}/lead">Manage event</a>`));
  }

  root.append(waiverCard(ev.waiver));

  if (project.id != null) {
    root.append(el(`<a class="act ghost block" href="#/projects/${esc(project.id)}">View service project</a>`));
  }

  // …and underneath all of it, what people actually did here (FEED.md F9).
  root.append(el(`<div class="section-label">Photos posted here${ev.record_count ? ` (${esc(ev.record_count)})` : ''}</div>`));
  root.append(el(`<a class="act primary block" href="#/log/${esc(eventId)}">＋ Post a photo here</a>`));
  root.append(recordFeed(eventId));
  mount(root);
}

// My personal QR for one event, collapsed by default: it is only needed at the moment
// somebody is standing in front of you, which its words say before it is opened
// (sayCodeIsFor). Static and printable by design (CHECKIN_PROOF.md P5), so "print it and pin
// it up" is real advice, not a hint.
function myCodeCard(eventId) {
  const me = currentUser() || {};
  const det = el('<details class="card"><summary>Show my code<span class="muted small summary-note"></span></summary></details>');
  const body = el('<div class="stack center" style="margin-top:.75rem"></div>');
  const box = el('<div class="qr"></div>');
  const img = el('<img alt="My personal check-in QR code">');
  box.append(img);
  body.append(box);
  if (me.display_name) body.append(el(`<div><strong>${esc(me.display_name)}</strong></div>`));
  body.append(el('<p class="muted small center code-for"></p>'));
  det.append(body);
  // Authed fetch → blob (a Bearer header can't ride on <img src>), and only once
  // the card is actually opened.
  let loaded = false;
  det.addEventListener('toggle', () => {
    if (!det.open || loaded) return;
    loaded = true;
    apiBlobURL(`/events/${eventId}/my-qr.svg`)
      .then((u) => { img.src = u; })
      .catch(() => { clear(box).append(el('<div class="muted">Code unavailable</div>')); });
  });
  return det;
}

// My code, on the check-in screen that asks me to show it to a leader: the event page's card,
// saying what it is for while I am checked in (`part`) and no leader has scanned me.
export function waitingCodeCard(eventId, part) {
  const det = myCodeCard(eventId);
  sayCodeIsFor(det, 0, part, part.leads, false);
  return det;
}

// What my code is for now, said on its card in place as my state here changes (a card held up
// to a camera is never rebuilt): `held` tokens of my check-outs here, or a check-in no leader
// has scanned yet (`open`, not backed), wait for a leader's scan of it (scan.py confirm, and
// _back_after once the event is over), or, where I lead the event (`leads`), for my scan of
// anyone who came (serializers.BACKED); hours of mine here no scan backs (`unverified`) are
// verified by a leader's scan of it; else it checks in whoever arrives and scans it.
function sayCodeIsFor(det, held, open, leads, unverified) {
  const arriving = 'Hold this up for someone arriving: scanning it checks you both in. You can print it and pin it up instead.';
  const [note, use] = held
    ? [leads ? `${fmtEarned({ tokens_held: held, leads })}.` : 'Your hours here are not yet verified.', leads
      ? 'Your scan of anyone who came releases them, or another leader\'s scan of this code.'
      : 'Hold this up for a leader of this event: their scan verifies your hours and releases your tokens.']
    : open && !open.backed
      ? [showCode(open), leads ? arriving
        : 'Hold this up for a leader of this event to verify your hours and release your tokens, or for someone arriving: scanning it checks you both in. You can print it and pin it up instead.']
      : unverified
        ? ['Your hours here are not yet verified.', 'Hold this up for a leader of this event: their scan verifies your hours.']
        : ['Not needed to check in yourself. At the event, someone arriving can scan it to check in with you.', arriving];
  det.querySelector('.summary-note').textContent = note;
  det.querySelector('.code-for').textContent = use;
}

// ---- event lead hub (#/events/:id/lead) -------------------------------------

// The open lead screen's roster stream: one at a time, closed when the screen is
// left or drawn again.
let stopRosterWatch = null;
function unwatchRoster() { if (stopRosterWatch) { stopRosterWatch(); stopRosterWatch = null; } }
window.addEventListener('hashchange', unwatchRoster);

// Printed as the roster (leadView's Print roster), the screen is the sign again after, as the
// browser's own Print gives it.
window.addEventListener('afterprint', () => {
  const root = document.querySelector('.roster-print');
  if (root) root.classList.replace('roster-print', 'sign');
});

// `part` 'coming' (#/events/:id/lead/coming, from the 👥 going of goingTag): opened at Who's coming.
export async function leadView(eventId, part) {
  unwatchRoster();
  mount(spinner());
  let ev;
  try {
    ev = await api('/events/' + eventId);
  } catch (e) {
    if (e && e.detail === 'unauthorized') throw e;
    errScreen(e);
    return;
  }
  const project = ev.project || {};
  const pid = project.id;

  if (!ev.am_leader) {
    const c = el('<div class="card stack center"></div>');
    c.append(el('<p>Only project leaders can open the lead screen.</p>'));
    c.append(el(`<a class="act" href="#/projects/${esc(pid)}">View project</a>`));
    mount(c);
    return;
  }

  let roster = { participations: [] };
  try {
    roster = await api(`/events/${eventId}/roster`);
  } catch (e) {
    if (e && e.detail === 'unauthorized') throw e;
    toastErr(e);
  }

  // Printed, this screen is the event's sign to pin up (style.css, the sign): one page of
  // only what is marked on-print, the project's name, the place and date, the code large
  // and the words a stranger needs, which the screen leaves out. Or, by its Print roster,
  // the roster on paper (.roster-print): the name, the place and date and the roster sheet.
  // The browser's own Print gives the sign.
  const root = el('<div class="stack sign"></div>');
  const printAs = (as) => {
    root.classList.remove('sign', 'roster-print');
    root.classList.add(as);
  };

  root.append(el(`<div class="row"><a class="muted small grow" href="#/projects/${esc(pid)}">← Back to project</a></div>`));
  root.append(el(`<h1 class="on-print">${esc(project.title)}</h1>`));

  // ---- QR + code ---- first under the title: the leader holds it up, and on a
  // phone's first screen (an iPhone 14 in Safari) the whole code shows. Once the event is
  // over it checks nobody in: it stays only while someone still here can scan it to check
  // out (till auto-checkout), and no new one is made. Drawn when the screen opens, and again
  // only once an update finds the event over with no one here (update, below), so the code
  // is never redrawn while someone may be scanning it.
  const qrCard = el('<section class="card stack center"></section>');
  // Who's coming, as last read (drawComing, below), for the printed roster; printing waits for
  // the first read, as the sign waits for its code.
  let coming = [];
  let comingRead;
  const printRosterBtn = () => {
    const b = el('<button class="act ghost grow">🖨 Print roster</button>');
    b.onclick = () => comingRead.then(() => { printAs('roster-print'); printNamed(`${project.title} roster`); });
    return b;
  };
  const drawCode = (e) => {
    clear(qrCard);
    if (e.is_over && !e.checked_in_count) {
      qrCard.append(el(`<p class="muted">${e.called_off ? CALLED_OFF : CHECKIN_CLOSED}</p>`), printRosterBtn());
      return;
    }
    if (e.is_over) qrCard.append(el(`<p class="muted">${CHECKIN_CLOSED} Anyone still here can scan it to check out.</p>`));
    else qrCard.append(el('<p class="muted small">For people arriving: they scan this code with their phone\'s camera to check in.</p>'));
    const qrBox = el('<div class="qr on-print"></div>');
    const qrImg = el('<img alt="Check-in QR code">');
    // Printing waits for the code, so a sign printed at once is never printed without it.
    const qrReady = apiBlobURL(`/events/${eventId}/qr.svg`)
      .then((u) => { qrImg.src = u; return qrImg.decode(); })
      .catch(() => { if (!qrImg.complete || !qrImg.naturalWidth) qrBox.append(el('<div class="muted">QR unavailable</div>')); });
    qrBox.append(qrImg);
    qrCard.append(qrBox);
    qrCard.append(el(`<div class="sign-words print-only on-print">
      <p>Here to help? Scan this code with your phone's camera to check in.</p>
      <p>Leaving? Scan it again to check out.</p>
    </div>`));
    qrCard.append(el(`<div class="code">${esc(e.checkin_code)}</div>`));
    // The link to open, for one who reads it out or copies it: whole and inside the card.
    qrCard.append(el(`<div class="muted small">or open <span class="code url">${esc(location.host)}/#/c/${esc(e.checkin_code)}</span></div>`));
    // My own, as I stand: checked in, I check out there; else I check in, while I still can.
    if (e.my_open_participation || !e.is_over) {
      qrCard.append(el(`<p class="muted small" style="margin-top:.6rem">For you, on this ${deviceWord()}:</p>`));
      qrCard.append(el(`<a class="act primary block" href="#/c/${esc(e.checkin_code)}">${e.my_open_participation ? 'Check out yourself' : 'Check in yourself'}</a>`));
    }
    if (!e.is_over) {
      const prints = el('<div class="row" style="width:100%"></div>');
      const print = el('<button class="act ghost grow">🖨 Print sign</button>');
      print.onclick = () => qrReady.then(() => { printAs('sign'); printNamed(`${project.title} sign`); });
      prints.append(print, printRosterBtn());
      qrCard.append(prints);
      const regen = el('<button class="act ghost block">Regenerate code</button>');
      regen.onclick = async () => {
        if (!confirm('Regenerate the check-in code? The current QR and code will stop working.')) return;
        try {
          await api(`/events/${eventId}/code/regenerate`, { method: 'POST' });
          toast('New code generated');
          refresh();
        } catch (err) { toastErr(err); }
      };
      qrCard.append(regen);
    } else {
      qrCard.append(printRosterBtn());
    }
  };
  drawCode(ev);
  root.append(qrCard);

  const metaSlot = el('<div class="meta-slot"></div>');
  metaSlot.append(eventMeta(ev, { sign: true }));
  root.append(metaSlot);
  root.append(editEventControl(ev));

  // ---- photos ---- (leaders add/set-cover/delete this event's photos)
  root.append(el('<div class="section-label">Photos</div>'));
  root.append(imagesStrip('event', eventId, ev.image_ids, { canEdit: true, onChange: refresh, primaryId: ev.cover_image_id }));

  // ---- roster ---- live: it redraws, in place, each time someone checks in or
  // out (the stream below), so the QR being held up is never touched.
  const rosterLabel = el('<div class="section-label"></div>');
  const rosterList = el('<div class="stack"></div>');
  const sheet = el('<div class="roster-sheet print-only on-print"></div>');
  root.append(rosterLabel, rosterList, sheet);
  const drawRoster = (e, r) => {
    roster = r;
    const t = turnout(e);
    // The count in its own case: a time in capitals (4H 39M) reads wrong.
    rosterLabel.textContent = 'Roster';
    if (t) rosterLabel.append(' · ', el(`<span class="as-written">${esc(t)}</span>`));
    rosterSheet(sheet, e, r, coming);
    clear(rosterList);
    if (!r.participations.length) {
      // Over, its label says no one checked in, and there is no QR left to share.
      if (!e.is_over) rosterList.append(emptyState('No one has checked in yet. Share the QR to get started.'));
    } else {
      for (const p of r.participations) rosterList.append(rosterRow(p, fmtDate(e.starts_at), update));
      if (r.participations.some((p) => p.checked_out_at)) rosterList.append(el(`<div class="muted small">${esc(TOKEN_RULE)}</div>`));
    }
  };

  // ---- who's coming (RSVPs) + per-attendee event-leader toggle ----
  const whoLabel = el("<div class=\"section-label\">Who's coming</div>");
  const whoWrap = el('<section class="card stack"></section>');
  whoWrap.append(spinner());
  root.append(whoLabel, whoWrap);
  const drawComing = async () => {
    coming = await fillWhosComing(eventId, whoWrap, whoLabel);
    rosterSheet(sheet, ev, roster, coming);
  };

  // ---- close event ---- only while it does something: the event not over, or someone still
  // checked in to check out (the QR's own condition). Over with no one here, it reads Ended already.
  // Before its start, with nobody checked in yet, closing it calls it off (events.close_event),
  // and the button says so.
  let closeBtn = null;
  const early = () => Date.now() < new Date(ev.starts_at) && !ev.came_count;
  const closeWord = () => (early() ? 'Call off event' : 'Close event');
  if (ev.status === 'open' && (!ev.is_over || ev.checked_in_count)) {
    closeBtn = el(`<button class="act del block" style="margin-top:1rem">${closeWord()}</button>`);
    closeBtn.onclick = async () => {
      if (!confirm(early() ? 'Call off this event? It is marked called off, and everyone who said they are coming is told. This cannot be undone.'
        : 'Close this event? This checks out everyone still on site and marks it completed.')) return;
      closeBtn.disabled = true;
      try {
        const done = await api(`/events/${eventId}/close`, { method: 'POST' });
        toast(!done.called_off ? 'Event closed' : done.told ? `Called off. ${wereTold(done.told)}` : 'Event called off');
        await refreshMe();
        refresh();
      } catch (e) { closeBtn.disabled = false; toastErr(e); }
    };
    root.append(closeBtn);
  }

  // Someone checked in or out: the meta's count, the roster and who's coming
  // follow. Updates run one after another, so a slow one never paints last.
  let updating = Promise.resolve();
  function update() {
    updating = updating.then(async () => {
      const [fresh, r] = await Promise.all([api('/events/' + eventId), api(`/events/${eventId}/roster`)]);
      clear(metaSlot).append(eventMeta(fresh, { sign: true }));
      drawRoster(fresh, r);
      Object.assign(ev, fresh);
      if (closeBtn) closeBtn.textContent = closeWord();
      // Over, and the last one here has checked out: as the screen opened now reads.
      if (fresh.is_over && !fresh.checked_in_count) {
        drawCode(fresh);
        if (closeBtn) { closeBtn.remove(); closeBtn = null; }
      }
      await drawComing();
    }).catch(() => { /* the next change, or a reload, catches up */ });
    return updating;
  }

  drawRoster(ev, roster);
  mount(root);
  comingRead = drawComing();
  comingRead.then(() => {
    if (part === 'coming' && whoLabel.isConnected) whoLabel.scrollIntoView({ block: 'center' });   // clear of the sticky app bar
  });
  // Not if the screen was left while it loaded: that hashchange has gone by.
  if (!location.hash.startsWith(`#/events/${eventId}/lead`)) return;
  stopRosterWatch = watch(`/events/${eventId}/roster/stream`, (name) => {
    if (name === 'roster') update();
  });
}

// Load the RSVP list into the organizer's "Who's coming" section (per event).
async function fillWhosComing(eventId, wrap, label) {
  let rsvps;
  try {
    rsvps = await api(`/events/${eventId}/rsvps`);
  } catch (e) {
    clear(wrap).append(errNode(e));
    return [];
  }
  label.textContent = `Who's coming (${rsvps.length})`;
  clear(wrap);
  if (!rsvps.length) wrap.append(emptyState('No RSVPs yet.'));
  for (const r of rsvps) wrap.append(rsvpRow(eventId, r));
  return rsvps;
}

// One RSVP row: who, a pill for what happened (checked in, came and left, or seen),
// and an event-leader toggle switch, or Organizer for one of the project's. Name and pill share a line while they fit, the
// pill takes its own otherwise, so a name keeps one, as a roster row's does.
function rsvpRow(eventId, r) {
  const row = el('<div class="row"></div>');
  row.append(avatarEl(r.user));
  const mid = el('<div class="grow"></div>');
  const name = el('<div class="row wrap" style="gap:.2rem .4rem; align-items:center"></div>');
  name.append(el(`<a href="#/u/${esc(r.user.id)}">${esc(r.user.display_name)}</a>`));
  if (r.is_checked_in) name.append(el('<span class="pill green">checked in</span>'));
  else if (r.has_participated) name.append(el('<span class="pill muted">came</span>'));
  // Somebody scanned their code and they have not checked in themselves: they are
  // here, which is exactly when an organizer wants to know it.
  else if (r.is_attested) name.append(el('<span class="pill green" title="Someone here scanned their code">✅ seen</span>'));
  mid.append(name);
  // Their waiver: signed as they check in (the roster above says when), so until then, that.
  if (!r.is_checked_in && !r.has_participated) mid.append(el('<div class="muted small">Signs the waiver when they check in</div>'));
  row.append(mid);

  if (r.is_organizer) { row.append(el('<span class="small muted">Organizer</span>')); return row; }
  const toggle = el('<label class="switch" title="Event leader"></label>');
  toggle.append(el('<span class="small muted">Leader</span>'));
  const cb = el('<input type="checkbox">');
  cb.checked = !!r.is_leader;
  toggle.append(cb, el('<span class="slider"></span>'));
  cb.onchange = async () => {
    const next = cb.checked;
    cb.disabled = true;
    try {
      await api(`/events/${eventId}/rsvps/${encodeURIComponent(r.user.id)}/leader`, { body: { is_leader: next } });
      r.is_leader = next;
    } catch (e) { cb.checked = !next; toastErr(e); }
    finally { cb.disabled = false; }
  };
  row.append(toggle);
  return row;
}

// The roster on paper, for the church office and the insurance (Print roster): under the
// project's name and the event's place and date (the screen's own, on-print), each check-in in
// the order they came, with in, out, the time and the waiver's version and when it was agreed
// (as they checked in), then the total (the event's own, cameLine), then where it comes from
// (printedFrom). Drawn with the roster, so it is the screen's own at the moment it prints.
// While the event is not over, those of `coming` (GET /events/{id}/rsvps) not checked in yet
// follow, by name, each with a box to tick at the door, then blank ruled rows for walk-ins to
// write their names on; after it, the paper is who came.
function rosterSheet(sheet, e, r, coming) {
  const day = fmtDate(e.starts_at);
  const at = (iso) => fmtAt(iso, day);
  const rows = [...r.participations].reverse().map((p) => `<tr>
      <td>${esc(p.user.display_name)}</td>
      <td>${esc(at(p.checked_in_at))}</td>
      <td>${p.checked_out_at ? esc(at(p.checked_out_at)) : 'still here'}</td>
      <td>${p.checked_out_at ? esc(fmtDuration(p.minutes)) : ''}</td>
      <td>v${esc(p.waiver_version)} at ${esc(at(p.checked_in_at))}</td>
    </tr>`).join('');
  const due = e.is_over ? [] : coming.filter((c) => !c.has_participated)
    .sort((a, b) => a.user.display_name.localeCompare(b.user.display_name));
  clear(sheet);
  if (r.participations.length) {
    sheet.append(el(`<table>
        <thead><tr><th>Name</th><th>Checked in</th><th>Checked out</th><th>Time</th><th>Waiver agreed</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>`), el(`<p class="roster-total"><strong>Total:</strong> ${esc(cameLine(e))}</p>`));
  } else if (!due.length) {
    sheet.append(el('<p>No one has checked in.</p>'));
  }
  if (due.length) {
    sheet.append(el(`<div class="roster-coming">
      <p><strong>Said they are coming${r.participations.length ? ', not checked in' : ''} (${due.length})</strong></p>
      <table><tbody>${due.map((c) => `<tr><td><span class="tick"></span></td><td>${esc(c.user.display_name)}</td></tr>`).join('')}</tbody></table>
    </div>`));
  }
  if (!e.is_over) {
    sheet.append(el(`<div class="roster-walk-ins">
      <p><strong>Walk-ins</strong></p>
      <table><tbody>${'<tr><td></td></tr>'.repeat(5)}</tbody></table>
    </div>`));
  }
  sheet.append(printedFrom());
}

// One roster row: who, the waiver they agreed to (which version) as they checked
// in and when, then checked out with their hours, or still here; and a per-row
// Check out while they are. A time on the event's `day` says no date, as the printed
// roster's (fmtAt), so the line fits a phone. `onDone` redraws the roster in place.
function rosterRow(r, day, onDone) {
  const row = el('<div class="card row" style="align-items:flex-start"></div>');
  row.append(avatarEl(r.user));
  const mid = el('<div class="grow"></div>');
  const name = el('<div class="row wrap" style="gap:.2rem .4rem; align-items:center"></div>');
  name.append(el(`<a href="#/u/${esc(r.user.id)}">${esc(r.user.display_name)}</a>`));
  name.append(attestPill(r.attested));
  mid.append(name);
  mid.append(el(`<div class="muted small">✍️ Agreed to waiver v${esc(r.waiver_version)}, checked in ${esc(fmtAt(r.checked_in_at, day))}</div>`));
  if (r.checked_out_at) {
    // Out at the planned end by the app when they never tapped Check out (tokens.auto_checkout).
    const how = r.auto_checked_out ? ', at the planned end, by the app' : '';
    mid.append(el(`<div class="muted small">Checked out ${esc(fmtAt(r.checked_out_at, day))}${how} · ${esc(fmtDuration(r.minutes))} · ${r.tokens_held > 0 ? esc(`${r.tokens_held} 🪙 held, not scanned by a leader`) : `＋${esc(r.tokens_awarded)} 🪙`}</div>`));
  } else {
    mid.append(el('<div class="small" style="color:var(--green)">● Still here</div>'));
  }
  row.append(mid);
  if (!r.checked_out_at) {
    const co = el('<button class="act">Check out</button>');
    co.onclick = async () => {
      co.disabled = true;
      try {
        const out = await api(`/participations/${r.id}/checkout`, { method: 'POST' });
        toast(`🎉 ${fmtEarned(out || {}, { you: false })}`);
        await refreshMe();
        await onDone();
      } catch (e) { co.disabled = false; toastErr(e); }
    };
    row.append(co);
  }
  return row;
}
