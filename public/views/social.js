// The social layer (SOCIAL.md): activity cards, people lists, notifications.
//   #/u/:id/followers · #/u/:id/following   the two lists (Block lives on mine)
//   #/notifications                          the bell's screen
// The Following tab on home and the activity on a person's page both render
// `activityCard` from here, so one action looks the same everywhere it appears.
import { api, currentUser } from '../api.js';
import {
  el, esc, mount, clear, spinner, emptyState, avatarEl,
  toast, toastErr, errMessage, fmtDateTime, fmtAt, fmtDuration, boxId, HOME_SCREEN_SIGNED_OUT, pressed, deviceWord,
  calendarLink, sinceJuly,
} from '../ui.js';
import { recordCard, timeAgo } from './records.js';
import { pushState, enablePush, disablePush } from '../push.js';
import { nameFirst } from '../name.js';

const PAGE = 20;

// What each kind reads as. The verb carries the meaning; the event carries the
// link — "checked in at Riverside Park Cleanup".
const VERB = {
  rsvp: 'is going to',
  checked_in: 'checked in at',
  logged: 'logged a service at',
  created_project: 'started',
  scheduled_event: 'scheduled a new event at',
  invited: 'invited you to',
  organizer: 'made you an organizer of',
  claimed: 'claimed',
  confirmed: 'confirmed',
};
const MARK = {
  rsvp: ['muted', '🗓 going'],
  created_project: ['green', '🌱 new'],
  scheduled_event: ['muted', '🗓 added'],
  invited: ['green', '✉️ invite'],
  organizer: ['green', '🔑 organizer'],
  confirmed: ['green', '✓ confirmed'],
};

// One activity -> a card. A `logged` activity IS its record card (the photo is
// the point, and that card already names its author, time and event), so the
// feed never wraps a card in a card.
export function activityCard(a) {
  if (a.kind === 'logged' && a.record) return recordCard(a.record, { linkDetail: true });
  if (a.kind === 'moved' || a.kind === 'called_off') return eventNewsCard(a);

  const card = el('<article class="card activity"></article>');
  const row = el('<div class="row"></div>');
  row.append(avatarEl(a.actor));
  // An invite points at the project, a claim at the offer, a confirmation of my hours at My
  // service, where they are; everything else at the occurrence.
  const ev = a.event;
  const what = a.hours
    ? `${esc(fmtDuration(a.hours.minutes))} of your service at <a href="#/me">${esc(a.hours.organization)}</a>`
    : a.item
    ? `<a href="#/catalog/${esc(a.item.id)}">${esc(a.item.title)}</a>`
    : a.project
    ? `<a href="#/projects/${esc(a.project.id)}">${esc(a.project.title)}</a>`
    : ev
      ? `<a href="#/events/${esc(ev.id)}">${esc(ev.project_title)}</a>`
      : 'a service project';
  // When they did it, and when its event is, that time alone when the first said its day.
  // Who confirmed my hours is the name they gave, no one's page here. The bell's line for an
  // event names the latest, and how many others it stands for.
  const when = timeAgo(a.created_at);
  const who = (a.actor.id == null ? `<strong>${esc(a.actor.display_name)}</strong>`
    : `<a class="record-author" href="#/u/${esc(a.actor.id)}">${esc(a.actor.display_name)}</a>`)
    + (a.others ? ` and ${a.others === 1 ? '1 other' : `${esc(a.others)} others`}` : '');
  const verb = a.others && a.kind === 'rsvp' ? 'are going to' : VERB[a.kind] || 'did something at';
  const body = el(
    `<div class="grow"><div>${who} ` +
    `<span class="muted">${esc(verb)}</span> ${what}</div>` +
    `<div class="small muted">${esc(when)}${ev ? ` · ${esc(fmtAt(ev.starts_at, when))}` : ''}</div></div>`,
  );
  row.append(body);
  const [tone, label] = MARK[a.kind] || ['muted', ''];
  if (label) row.append(el(`<span class="pill ${tone}">${label}</span>`));
  card.append(row);
  return card;
}

// An event I said I was coming to, moved or called off (told.py): what became of it, where
// and when it is now, when it was to start before, and what to do about my calendar, whose
// entry (calendarLink) does not change by itself.
function eventNewsCard(a) {
  const off = a.kind === 'called_off';
  const ev = a.event;
  const what = off ? '' : [a.moved.time && 'time', a.moved.place && 'place'].filter(Boolean).join(' and ');
  const card = el('<article class="card activity"></article>');
  const row = el('<div class="row"></div>');
  row.append(el(
    `<div class="grow"><div><a href="#/events/${esc(ev.id)}">${esc(ev.project_title)}</a> `
    + `<span class="muted">${off ? 'was called off' : `has a new ${what}`}</span></div>`
    + `<div class="small muted">${esc(timeAgo(a.created_at))} · ${off ? 'was ' : 'now '}${esc(fmtDateTime(ev.starts_at))}`
    + `${off || !ev.location_text ? '' : ` at ${esc(ev.location_text)}`}`
    + `${a.moved && a.moved.was_starts_at ? `, was ${esc(fmtDateTime(a.moved.was_starts_at))}` : ''}</div></div>`,
  ));
  row.append(el(off ? '<span class="pill red">Called off</span>' : '<span class="pill amber">Changed</span>'));
  card.append(row);
  if (off) {
    card.append(el('<p class="small muted">If it’s in your calendar, take it out: it doesn’t leave by itself.</p>'));
  } else if (Date.now() < new Date(ev.starts_at).getTime() + ev.expected_minutes * 60e3) {
    card.append(el('<p class="small muted">Your calendar doesn’t change by itself.</p>'),
      calendarLink(ev, ev.project_title, `📅 Add the new ${what} to your calendar`));
  }
  return card;
}

// A paginated activity list from any endpoint. Returns the node immediately and
// fills it in — a view must only await what it needs in order to mount
// (issues/STALE_VIEW_RACE.md).
export function activityFeed(path, { empty = 'Nothing here yet.', pick } = {}) {
  const list = el('<div class="stack"></div>');
  const moreWrap = el('<div class="center hidden" style="margin-top:.5rem"></div>');
  const moreBtn = el('<button class="act">Load more</button>');
  moreWrap.append(moreBtn);
  let offset = 0, loading = false, done = false;

  async function load(initial) {
    if (loading || done) return;
    loading = true;
    if (initial) clear(list).append(spinner());
    else { moreBtn.disabled = true; moreBtn.textContent = '…'; }
    try {
      const sep = path.includes('?') ? '&' : '?';
      const data = await api(`${path}${sep}limit=${PAGE}&offset=${offset}`);
      const rows = pick ? pick(data) : data;
      if (initial) clear(list);
      if (initial && (!rows || !rows.length)) { list.append(emptyState(empty)); done = true; return; }
      for (const a of (rows || [])) list.append(activityCard(a));
      offset += (rows ? rows.length : 0);
      if (!rows || rows.length < PAGE) done = true;
    } catch (e) {
      if (initial) clear(list).append(emptyState(errMessage(e)));
      else toastErr(e);
    } finally {
      loading = false;
      moreBtn.disabled = false;
      moreBtn.textContent = 'Load more';
      moreWrap.classList.toggle('hidden', done);
    }
  }
  moreBtn.onclick = () => load(false);

  const root = el('<div class="stack"></div>');
  root.append(list, moreWrap);
  load(true);
  return root;
}

// What this person is doing now and next (SOCIAL.md §5). Sits directly under the
// buttons on their page, because it is the CURRENT information — the history
// belongs below it, behind its own divider.
export function upcomingSection(userId) {
  const wrap = el('<div class="stack"></div>');
  api(`/users/${encodeURIComponent(userId)}/upcoming`)
    .then((rows) => {
      if (!rows || !rows.length || !wrap.isConnected) return;
      wrap.append(el('<div class="section-label">Now &amp; next</div>'));
      for (const r of rows) {
        const card = el(`<a class="card row" href="#/events/${esc(r.event_id)}"></a>`);
        card.append(el(
          `<div class="grow"><strong>${esc(r.project_title)}</strong>` +
          `<div class="small muted">${esc(fmtDateTime(r.starts_at))} · ${esc(r.location_text)}</div></div>`,
        ));
        card.append(el(r.is_here_now
          ? '<span class="pill green">📍 here now</span>'
          : '<span class="pill muted">🗓 going</span>'));
        wrap.append(card);
      }
    })
    .catch(() => { /* their plans are a bonus — never break the page for them */ });
  return wrap;
}

// ---- people lists -----------------------------------------------------------

// Follow / Following a person, repainting in place; `onChange` repaints what else says it.
// Following someone puts their activity in my feed and my notifications, and lets them invite me.
export function followButton(user, { cls = 'act block', onChange = () => {} } = {}) {
  const btn = el(`<button class="${esc(cls)}"></button>`);
  const paint = () => {
    btn.textContent = user.is_following ? '✓ Following' : 'Follow';
    btn.classList.toggle('primary', !!user.is_following);
  };
  paint();
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      if (!user.is_following && !(await nameFirst())) return;   // they see me among their followers
      const r = await api(`/users/${user.id}/follow`, { method: user.is_following ? 'DELETE' : 'POST' });
      user.is_following = r.is_following;
      user.follower_count = r.follower_count;
      paint();
      onChange();
    } catch (e) { toastErr(e); }
    finally { btn.disabled = false; }
  };
  return btn;
}

// Block / Unblock a person ({id, display_name, is_blocked}), repainting in place; `ask` is the
// question before blocking, as what a block takes from them differs, and `onChange` repaints
// what else says it.
export function blockButton(p, ask, onChange = () => {}) {
  const btn = el('<button class="act"></button>');
  const paint = () => {
    btn.textContent = p.is_blocked ? 'Unblock' : 'Block';
    btn.classList.toggle('del', !p.is_blocked);
  };
  paint();
  btn.onclick = async () => {
    if (!p.is_blocked && !confirm(ask)) return;
    btn.disabled = true;
    try {
      const r = await api(`/users/${p.id}/block`, { method: p.is_blocked ? 'DELETE' : 'POST' });
      p.is_blocked = r.is_blocked;
      paint();
      toast(p.is_blocked ? `${p.display_name} can no longer see your activity` : `${p.display_name} can see your activity again`);
      onChange();
    } catch (e) { toastErr(e); }
    finally { btn.disabled = false; }
  };
  return btn;
}

// My own Following says each one's hours (GET …/following?since): what a leader of a group
// adds up, said once over the list what they are.
const hoursHead = () => el('<p class="small muted" style="margin:0">Hours at events since July</p>');

// One person: avatar, name, their hours where the list gives them, and (on MY followers list)
// the Block control. Blocking deliberately keeps the follow, so
// the row stays exactly where it is and only the button changes.
function personRow(p, { canBlock = false } = {}) {
  const row = el('<div class="card row"></div>');
  row.append(avatarEl(p));
  row.append(el(
    `<a class="grow record-author" href="#/u/${esc(p.id)}">${esc(p.display_name)}</a>`,
  ));
  if (p.minutes_since != null) row.append(el(`<strong>${esc(fmtDuration(p.minutes_since))}</strong>`));
  if (canBlock) row.append(blockButton(p, `Block ${p.display_name}? They stay a follower but stop seeing what you do.`));
  return row;
}

// The profile card's Followers / Following, as two tabs that expand IN PLACE.
//
// Tap a tab to open its list under the card; tap the other to switch without
// closing; tap the open one again to collapse back to just the two tabs. Each
// list loads once, on first open, and shows the first 100 — past that, "See
// more" hands over to the full page, which is where sorting lives.
export function followTabs(me) {
  const LIMIT = 100;
  const card = el('<div class="card stack follow-card"></div>');
  const tabs = el('<div class="row tabs"></div>');
  const panel = el('<div class="follow-panel hidden"></div>');
  const counts = { followers: me.follower_count || 0, following: me.following_count || 0 };
  const cache = {};
  let open = null;                                  // which tab is expanded

  const btns = {};
  for (const key of ['followers', 'following']) {
    const label = key === 'followers' ? 'Followers' : 'Following';
    const b = el(`<button class="act grow"><span>${label}</span> <strong>${esc(counts[key])}</strong></button>`);
    b.onclick = () => (open === key ? collapse() : expand(key));
    btns[key] = b;
    tabs.append(b);
  }

  function paint() {
    for (const k of Object.keys(btns)) pressed(btns[k], open === k);
    panel.classList.toggle('hidden', open === null);
  }

  function collapse() { open = null; paint(); }

  async function expand(key) {
    open = key;
    paint();
    if (cache[key]) { render(key); return; }
    clear(panel).append(spinner());
    try {
      const since = key === 'following' ? `&since=${sinceJuly()}` : '';
      cache[key] = await api(`/users/${me.id}/${key}?limit=${LIMIT}${since}`);
    } catch (e) {
      clear(panel).append(emptyState(errMessage(e)));
      return;
    }
    if (open === key) render(key);                  // they may have moved on
  }

  function render(key) {
    const rows = cache[key] || [];
    clear(panel);
    if (!rows.length) {
      panel.append(emptyState(key === 'followers'
        ? 'Nobody follows you yet.' : "You aren't following anyone yet."));
      return;
    }
    // Block belongs on my FOLLOWERS: it is about who sees me.
    if (key === 'following') panel.append(hoursHead());
    for (const p of rows) panel.append(personRow(p, { canBlock: key === 'followers' }));
    if (counts[key] > rows.length) {
      panel.append(el(
        `<a class="act ghost block" href="#/u/${esc(me.id)}/${key}">` +
        `See all ${esc(counts[key])}</a>`,
      ));
    }
  }

  card.append(tabs, panel);
  return card;
}

async function peopleView(userId, which) {
  mount(spinner());
  const me = currentUser() || {};
  const mine = String(me.id) === String(userId);
  let person;
  try {
    person = await api(`/users/${encodeURIComponent(userId)}`);
  } catch (e) {
    mount(emptyState(errMessage(e)));
    return;
  }

  const root = el('<div class="stack"></div>');
  root.append(el(`<a class="small muted" href="#/u/${esc(userId)}">← ${esc(person.display_name)}</a>`));
  root.append(el(`<h1>${which === 'followers' ? 'Followers' : 'Following'}</h1>`));

  // This is the whole-list page, so it is where sorting lives.
  let sort = 'recent';
  const list = el('<div class="stack"></div>');
  const sorter = el('<div class="row tabs"></div>');
  const sortBtns = {};
  for (const [key, label] of [['recent', 'Recent'], ['name', 'Name']]) {
    const b = el(`<button class="act grow">${label}</button>`);
    b.onclick = () => { if (sort === key) return; sort = key; paintSort(); load(true); };
    sortBtns[key] = b;
    sorter.append(b);
  }
  const paintSort = () => {
    for (const k of Object.keys(sortBtns)) pressed(sortBtns[k], sort === k);
  };
  // (load is defined below; the sort buttons call it after repainting.)
  paintSort();

  // This page holds the WHOLE list, however long it is — the card upstairs is
  // the one that stops at 100.
  const PER = 100;
  const moreWrap = el('<div class="center hidden" style="margin-top:.5rem"></div>');
  const moreBtn = el('<button class="act">Load more</button>');
  moreWrap.append(moreBtn);

  const withHours = mine && which === 'following';
  const since = withHours ? `&since=${sinceJuly()}` : '';
  let seq = 0;
  let offset = 0;
  async function load(reset) {
    const token = ++seq;
    if (reset) { offset = 0; clear(list).append(spinner()); }
    else { moreBtn.disabled = true; moreBtn.textContent = '…'; }
    let people;
    try {
      people = await api(
        `/users/${encodeURIComponent(userId)}/${which}?limit=${PER}&offset=${offset}&sort=${sort}${since}`);
    } catch (e) {
      if (token === seq && reset) clear(list).append(emptyState(errMessage(e)));
      else if (token === seq) toastErr(e);
      return;
    }
    if (token !== seq) return;             // a newer sort already owns this
    if (reset) clear(list);
    if (reset && !people.length) {
      list.append(emptyState(which === 'followers'
        ? (mine ? 'Nobody follows you yet.' : 'No followers yet.')
        : 'Not following anyone yet.'));
      moreWrap.classList.add('hidden');
      return;
    }
    // Block only makes sense on MY OWN followers: it is about who sees me.
    if (reset && withHours) list.append(hoursHead());
    for (const p of people) list.append(personRow(p, { canBlock: mine && which === 'followers' }));
    offset += people.length;
    moreBtn.disabled = false;
    moreBtn.textContent = 'Load more';
    moreWrap.classList.toggle('hidden', people.length < PER);
  }
  moreBtn.onclick = () => load(false);

  root.append(sorter, list, moreWrap);
  mount(root);
  load(true);
}

export const followersView = (id) => peopleView(id, 'followers');
export const followingView = (id) => peopleView(id, 'following');

// ---- notifications ----------------------------------------------------------

export async function notificationsView() {
  const root = el('<div class="stack"></div>');
  root.append(el('<h1>Notifications</h1>'));
  root.append(prefCard());
  root.append(phoneCard());
  root.append(activityFeed('/notifications', {
    empty: 'Nothing yet. Follow people to hear when they RSVP or check in.',
    pick: (d) => d.items,          // this endpoint carries the count alongside
  }));
  mount(root);

  // Opening the bell IS reading it (SOCIAL.md S6): the watermark moves, the
  // items stay, and the page's stream clears the dot. Detached: the list must
  // not wait on it.
  api('/notifications/seen', { method: 'POST' }).catch(() => {});
}

// What the bell and the phone tell, as the reader says it and as it is said to them.
const told = (i, im, my, me) => `an event ${im} going to changes or is called off, when someone `
  + `is coming to one ${i} run, confirms ${my} hours, claims ${my} offer, invites ${me} or makes `
  + `${me} an organizer, or when people ${i} follow RSVP or check in`;
const TOLD_MINE = told('I', 'I’m', 'my', 'me');
const TOLD_YOURS = told('you', 'you’re', 'your', 'you');

// Turn this device's notifications on, from a tap, saying how it went. Returns the new state.
async function turnOn() {
  const next = await enablePush();
  if (next === 'on') toast('Notifications on 🔔');
  else if (next === 'denied') toast('Your browser blocked notifications.');
  return next;
}

// The same ask as one button, where what it is for is beside it (under ✓ Going): shown only
// while this device could buzz and does not yet, the person's switch on, and gone once tapped.
export function pushAsk(label) {
  const btn = el(`<button class="act ghost block push-ask hidden">${esc(label)}</button>`);
  pushState().then((s) => {
    if (s === 'off' && (currentUser() || {}).notify_activity !== false) btn.classList.remove('hidden');
  }).catch(() => {});
  btn.onclick = async (e) => {
    e.preventDefault(); e.stopPropagation();   // inside a card that is a link
    btn.disabled = true;
    try {
      const next = await turnOn();
      if (next === 'off') btn.disabled = false;
      else btn.remove();
    } catch (err) { btn.disabled = false; toastErr(err); }
  };
  return btn;
}

// Notifications on the PHONE, with the app closed (PUSH.md §6). Shows exactly one
// of five states, so a person always learns WHY they will or will not be buzzed —
// and never gets a switch that cannot work.
//
// `askOnly` is the same card where turning it on is the point of the page (the
// giver's own offer, to hear when someone claims it): shown only while this device
// could buzz and does not yet, and gone once it does or where it cannot.
// `offText` says what it is for there.
export function phoneCard({ askOnly = false, offText } = {}) {
  const device = deviceWord();
  const card = el('<div class="card stack"></div>');
  const paint = (state) => {
    clear(card);
    card.classList.toggle('hidden', askOnly && state !== 'off');
    if (askOnly && state !== 'off') return;
    card.append(el(`<div><strong>On this ${device}</strong></div>`));

    if (state === 'ios-needs-install') {
      // The one case with a fix. Web Push does not exist in an iOS Safari tab at
      // all, so "Add to Home Screen" IS the on-switch: say so, with the steps. That
      // app opens signed out (HOME_SCREEN_SIGNED_OUT), so a guest makes an account first.
      card.append(el(
        '<p class="muted" style="margin:0">To get notifications on an iPhone or iPad, ' +
        'add Active Impact to your Home Screen first. Apple only allows them for ' +
        'installed apps.</p>',
      ));
      const steps = el('<ol class="steps muted"></ol>');
      const me = currentUser();
      if (me && me.is_guest) {
        steps.append(el(`<li><a href="#/me">Create an account</a> first: ${esc(HOME_SCREEN_SIGNED_OUT)}</li>`));
      }
      steps.append(el('<li>Tap the <strong>Share</strong> button in Safari</li>'));
      steps.append(el('<li>Choose <strong>Add to Home Screen</strong></li>'));
      steps.append(el('<li>Open Active Impact from your Home Screen, sign in, then come back here</li>'));
      card.append(steps);
      return;
    }

    if (state === 'unsupported') {
      card.append(el('<p class="muted" style="margin:0">This browser can\'t send ' +
        `notifications to this ${device}. The bell above still works whenever the app is open.</p>`));
      return;
    }

    if (state === 'denied') {
      card.append(el('<p class="muted" style="margin:0">Notifications are blocked for ' +
        'this site. Your browser won\'t let us ask again. Turn them back on in its ' +
        'site settings for this page, then reload.</p>'));
      return;
    }

    if (state === 'on') {
      card.append(el(`<p class="muted" style="margin:0">🔔 This device will buzz when ${TOLD_YOURS}, `
        + 'even with the app closed.</p>'));
      const off = el('<button class="act block">Turn off on this device</button>');
      off.onclick = async () => {
        off.disabled = true;
        try { paint(await disablePush()); toast('Off on this device'); }
        catch (e) { off.disabled = false; toastErr(e); }
      };
      card.append(off);
      return;
    }

    // 'off' — supported, not registered here yet.
    card.append(el(`<p class="muted" style="margin:0">${esc(offText
      || `Get a notification on this device when ${TOLD_YOURS}, even when the app is closed.`)}</p>`));
    const on = el(`<button class="act primary block">Notify me on this ${device}</button>`);
    on.onclick = async () => {
      on.disabled = true;
      try { paint(await turnOn()); } catch (e) { on.disabled = false; toastErr(e); }
    };
    card.append(on);
  };

  if (askOnly) card.classList.add('hidden');   // nothing until it is known to be offerable
  else paint('off');                  // optimistic frame; corrected a tick later
  pushState().then((s) => { if (card.isConnected) paint(s); }).catch(() => {});
  return card;
}

// You can ask to be notified: one switch, and opening this
// screen is what marks everything read.
function prefCard() {
  const me = currentUser() || {};
  const card = el('<div class="card row"></div>');
  const id = boxId('notify');
  card.append(el(`<label class="plain grow" for="${id}">Tell me when ${TOLD_MINE}</label>`));
  const toggle = el('<label class="switch"></label>');
  const cb = el(`<input type="checkbox" id="${id}">`);
  cb.checked = me.notify_activity !== false;
  toggle.append(cb, el('<span class="slider"></span>'));
  cb.onchange = async () => {
    const next = cb.checked;
    cb.disabled = true;
    try {
      await api('/me', { method: 'PATCH', body: { notify_activity: next } });
      const { refreshMe } = await import('../app.js');
      await refreshMe();
      toast(next ? 'Notifications on' : 'Notifications off');
    } catch (e) { cb.checked = !next; toastErr(e); }
    finally { cb.disabled = false; }
  };
  card.append(toggle);
  return card;
}
