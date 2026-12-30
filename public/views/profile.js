// Profile views: public profile (#/u/:id) + my profile/edit (#/me).
import { api, currentUser, getToken, setSession, clearSession, markSignedOut, clearReturn } from '../api.js';
import {
  aboutLine, el, esc, mount, addForm, avatarEl, spinner, toast, toastErr,
  fmtDate, fmtAt, fmtDuration, fmtPhone, heldFor, servedLines, nameProblem, emptyState, errMessage, isStandalone, doInstall, TOKEN_RULE, boxId,
  printedFrom, keptThere, printNamed, plural, shareButton, forgetAllTyped, schoolYear, sinceJuly,
} from '../ui.js';
import { ensureSession, refresh, refreshMe } from '../app.js';
import { nameFirst } from '../name.js';
import { accountCard } from './auth.js';
import { myRecords } from './records.js';
import { againLink, dayOf, deleteHours } from './hours.js';
import { activityFeed, upcomingSection, followTabs, followButton } from './social.js';
import { offersSection } from './catalog.js';

// "My log": everything I've logged, including the entries that matched no event
// and therefore live only here (FEED.md F7). What logging a service is, said where it is offered.
function myLogSection() {
  const wrap = el('<div class="stack"></div>');
  wrap.append(el('<div class="section-label">My log</div>'));
  wrap.append(el('<p class="muted small" style="margin:0">A photo and a few words about service you did, posted to the event it was at.</p>'));
  wrap.append(el('<a class="act ghost block" href="#/log">＋ Log a service</a>'));
  wrap.append(myRecords());
  return wrap;
}

// "My service": under my name, each event I served at (GET /me/participations), so one
// screen has my name and what I did, to hold up, screenshot or print for whoever needs the
// hours. Its times, hours and tokens are the roster's and the wallet's own (the same
// participation rows). Nothing of it until I have checked in somewhere or logged hours served
// elsewhere: what goes here, a way to a sample of it (#/me/sample) and the way to log, and for a
// guest where service from another device is (keptThere).
function myServiceSection(me) {
  const wrap = el('<div class="stack service"></div>');
  Promise.all([api('/me/participations'), api('/me/hours')]).then(([rows, hours]) => {
    if (!rows.length && !hours.length) {
      const none = el(`<p class="small muted">Your hours show here, on a record you can print, once you check
        in at an event or log hours you served elsewhere. <a href="#/me/sample">See a sample record</a></p>`);
      wrap.replaceWith(none, logHoursLink(), keptThere());
      return;
    }
    const draw = (year) => wrap.replaceChildren(...serviceRecord(rows, me, { hours, year, pick: draw }));
    draw('');
  }).catch((e) => {
    wrap.append(label(), emptyState(errMessage(e)));
  });
  return wrap;
}

// The way to log service done where no event of ours is (hours.js), on the screen alone.
const logHoursLink = () => el('<a class="act ghost block screen-only" href="#/hours/new">＋ Log hours served elsewhere</a>');

// The record, from rows as GET /me/participations gives them: a card an event, newest
// first, the newest few and the rest a tap away (.rest, style.css), so the rest of Me stays
// near; hours logged elsewhere (GET /me/hours) are cards among them, by their day. Printed, by
// its Print button or the browser's own Print, it is the person's record: their name and every
// entry, all of them, or of the one school year they pick (entries in two or more), under their
// name the hours served in all (serviceTotal), and after the cards, for each who can sign for
// hours no leader's scan has verified or served elsewhere, those hours and lines (signBlocks);
// then the address of their page, open to anyone, with the hours served at events to check the
// paper against, which says hours served elsewhere are on no page, and that the app does not check
// who confirms those: it cannot know who opened the link,
// which the person themselves could, signed out; and where it comes from (printedFrom); nothing else (style.css, printing: what is marked
// on-print stays). A `sample` links to no event and no page.
const SERVICE_SHOWN = 3;
// The total under My service, the paper's first line for whoever adds hours up for a form: time
// served at events (the rows of a check-out) and of it what a leader's scan verified, as a
// page's own line says it (servedLines), and where hours were served elsewhere, theirs.
function serviceTotal(rows, hours, year) {
  const done = rows.filter((p) => p.checked_out_at);
  const sum = (list, f) => list.reduce((n, x) => n + f(x), 0);
  const lines = servedLines({
    m: sum(done, (p) => p.minutes || 0),
    v: sum(done.filter((p) => p.verified_by), (p) => p.minutes || 0),
    elsewhere: hours.length ? {
      m: sum(hours, (h) => (h.confirmed ? h.confirmed.minutes : h.minutes)),
      c: sum(hours.filter((h) => h.confirmed), (h) => h.confirmed.minutes),
    } : null,
  });
  // The year picked, said on the paper (on the screen the pick says it).
  const of = year ? `<div class="print-only">${esc(`School year ${year}, July to June`)}</div>` : '';
  return el(`<div class="small service-total on-print">${of}${lines.map((l) => `<div>${esc(l)}</div>`).join('')}</div>`);
}
const label = () => el('<div class="section-label on-print">My service</div>');
// Entries in two school years or more: which one to show and print, or all of them.
function yearPick(years, year, pick) {
  const id = boxId('year');
  const wrap = el(`<div class="screen-only"><label for="${id}">Show and print</label>
    <select id="${id}"><option value="">Every year</option>${years.map((y) =>
      `<option value="${y}"${y === year ? ' selected' : ''}>School year ${y}, July to June</option>`).join('')}</select></div>`);
  wrap.querySelector('select').onchange = (e) => pick(e.target.value);
  return wrap;
}
// My public page's link, to send (my record's, beside Print, and on the page itself).
function shareMyPage(me) {
  const share = shareButton(`${me.display_name} on Active Impact`, `${location.origin}/#/u/${me.id}`, 'act ghost block');
  share.textContent = '🔗 Share my page';
  return share;
}
function serviceRecord(rows, me, { sample = false, hours = [], year = '', pick } = {}) {
  const dayOfHours = (h) => h.served_on + 'T12:00';   // at noon, as it is said
  const years = [...new Set([...rows.map((p) => schoolYear(p.event.starts_at)),
    ...hours.map((h) => schoolYear(dayOfHours(h)))])].sort().reverse();
  if (year) {
    rows = rows.filter((p) => schoolYear(p.event.starts_at) === year);
    hours = hours.filter((h) => schoolYear(dayOfHours(h)) === year);
  }
  const events = new Map();
  for (const p of rows) {
    if (!events.has(p.event.id)) events.set(p.event.id, { event: p.event, leaders: p.leaders, checkIns: [] });
    events.get(p.event.id).checkIns.unshift(p);   // rows come newest first; a card reads oldest first
  }
  // Newest first: an event by its start, an entry of hours by its day.
  const dated = [...events.values()].map((served) => [Date.parse(served.event.starts_at), serviceCard(served, me.id, sample)])
    .concat(hours.map((h) => [Date.parse(dayOfHours(h)), hoursCard(h, sample)]));
  const cards = dated.sort((a, b) => b[0] - a[0]).map(([, card]) => card);
  for (const card of cards.slice(SERVICE_SHOWN)) card.classList.add('rest');
  const out = [el(`<h1 class="print-only on-print">${esc(me.display_name)}</h1>`), label()];
  if (!sample && years.length > 1) out.push(yearPick(years, year, pick));
  out.push(serviceTotal(rows, hours, year), ...cards);
  if (cards.length > SERVICE_SHOWN) {
    const more = el(`<button class="act ghost block">Show all ${cards.length}</button>`);
    more.onclick = () => { for (const card of cards) card.classList.remove('rest'); more.remove(); };
    out.push(more);
  }
  out.push(...signBlocks([...events.values()], hours));
  const print = el('<button class="act ghost block">🖨 Print or save as PDF</button>');
  print.onclick = () => printNamed(`${me.display_name} volunteer hours${year ? ` ${year}` : ''}`);
  // A check-in's minutes are set once (DOMAIN.md I4): what a late scan missed is logged as
  // hours of its own, which its leader confirms.
  if (!sample && events.size > 0) {
    out.push(el('<p class="small muted screen-only">A time short, say after a late scan? Log the missing '
      + 'minutes with the button below and have your leader confirm them.</p>'));
  }
  if (!sample) out.push(logHoursLink());
  out.push(print);
  // Their page holds the hours served at events: its link to send, as the installed app shows
  // no address bar.
  const paged = events.size > 0 && !sample;
  if (paged) {
    out.push(shareMyPage(me), el(`<p class="print-only on-print small">${esc(me.display_name)}'s page, open to
      anyone, with their hours served at events and verified${year ? ' in every year' : ''}:
      ${esc(`${location.host}/#/u/${me.id}`)}</p>`));
  }
  // What the paper's reader is told of hours served elsewhere. A sample's says it on the screen
  // too, where whoever must accept hours looks first.
  const offPage = paged && hours.length > 0;
  const said = offPage ? ['Hours served elsewhere are on no page.'] : [];
  if (hours.some((h) => h.confirmed)) {
    said.push(`Active Impact does not check who confirms ${offPage ? 'them' : 'hours served elsewhere'}: `
      + 'their name and phone are above, to call.');
  }
  if (said.length) out.push(el(`<p class="${sample ? '' : 'print-only '}on-print small">${esc(said.join(' '))}</p>`));
  out.push(printedFrom());
  return out;
}

// What there is to sign (print only), one set for each who can, as a court's or a school's form
// has it: the hours at events no leader's scan has verified, by the project's organizers, and each
// entry of hours served elsewhere, confirmed or not, as a supervisor's tap is not a drawn
// signature, by that supervisor there. Each hour is listed with its day, oldest first, their total
// under more than one.
function signBlocks(served, hours) {
  const signers = new Map();
  const add = (key, who, row) => {
    if (!signers.has(key)) signers.set(key, { who, rows: [] });
    signers.get(key).rows.push(row);
  };
  for (const { event, leaders, checkIns } of served) {
    const mins = checkIns.reduce((n, p) => n + (p.minutes || 0), 0);
    if (checkIns[0].verified_by || !mins) continue;
    const led = new Intl.ListFormat('en', { type: 'disjunction' }).format(leaders.map((l) => l.display_name));
    add(leaders.map((l) => l.id).sort().join(), `a leader (${led})`,
      { at: event.starts_at, what: event.project_title, mins });
  }
  for (const h of hours) {
    const who = `${h.confirmed ? h.confirmed.name : h.supervisor} at ${h.organization}`;
    add(who.toLowerCase(), who,
      { at: h.served_on + 'T12:00', what: h.what, mins: h.confirmed ? h.confirmed.minutes : h.minutes });
  }
  const blank = (...words) => `<div>${words.map((w) => `<span>${w}</span><span class="blank"></span>`).join('')}</div>`;
  return [...signers.values()].map(({ who, rows }) => {
    rows.sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
    const list = rows.map((r) => `<tr><td>${esc(fmtDate(r.at))}</td><td>${esc(r.what)}</td>
      <td>${esc(fmtDuration(r.mins))}</td></tr>`).join('');
    const total = rows.length > 1 ? `<p>Total: ${esc(fmtDuration(rows.reduce((n, r) => n + r.mins, 0)))}</p>` : '';
    return el(`<div class="print-only on-print signed-by small"><p>${esc(`For ${who} to sign:`)}</p>
      <table>${list}</table>
      <div class="to-sign">${total}${blank('Name', 'Phone')}${blank('Signature', 'Date')}</div></div>`);
  });
}

// One event I served at: the project, its date and place, then each check-in there, when I
// checked in and out (a time on another day than the event's carries its date) and the time
// served and the tokens, as the wallet words them; who verified my hours there and when, the
// leader whose scan backs them (verified_by, one for every check-in at an event), in words
// whoever reads the printout needs, or, on the screen, how a leader still can, over or not
// (scan.py _back_after), by my code on the event's page; and who organized it, the project's
// organizers.
function verifiedLine(by, myId, day) {
  const when = fmtAt(by.at, day);
  return by.id === myId ? `✓ Verified as a leader there, by scanning a volunteer at ${when}`
    : `✓ Verified by ${by.display_name}'s scan at ${when}`;
}
function unverifiedLine(event, leads, sample) {
  const page = sample ? 'its page' : `<a href="#/events/${esc(event.id)}">its page</a>`;
  return 'Not yet verified by a leader\'s scan' + (leads ? '' : `<span class="screen-only">. A leader of it can
    still verify these hours by scanning your code, on ${page}.</span>`);
}
function serviceCard({ event, leaders, checkIns }, myId, sample) {
  const day = fmtDate(event.starts_at);
  const at = (iso) => fmtAt(iso, day);
  const each = checkIns.map((p) => {
    const how = p.auto_checked_out ? ', at the planned end, by the app' : '';
    const times = p.checked_out_at
      ? `Checked in ${at(p.checked_in_at)}, checked out ${at(p.checked_out_at)}${how}`
      : `Checked in ${at(p.checked_in_at)}, still here`;
    // Tokens are the screen's alone: whoever reads the paper does not know the coin. Held, the
    // unverified line says what waits; where she leads the event, what waits for her own scan.
    const tokens = p.tokens_held > 0
      ? (p.leads ? `<span class="screen-only"> · ${esc(`${p.tokens_held} 🪙 wait ${heldFor(p)}`)}</span>` : '')
      : `<span class="screen-only"> · ＋${esc(p.tokens_awarded)} 🪙</span>`;
    const served = p.checked_out_at
      ? `<div class="small"><strong>${esc(fmtDuration(p.minutes))} of service</strong>${tokens}</div>`
      : '';
    return `<div style="margin-top:.3rem"><div class="small">${esc(times)}</div>${served}</div>`;
  }).join('');
  const led = new Intl.ListFormat('en').format(leaders.map((l) => l.display_name));
  return el(`<div class="card on-print">
    <h3 style="margin:0 0 .2rem">${sample ? esc(event.project_title)
      : `<a href="#/events/${esc(event.id)}">${esc(event.project_title)}</a>`}</h3>
    <div class="small muted">🗓 ${esc(day)} · 📍 ${esc(event.location_text)}</div>
    ${each}
    <div class="small" style="margin-top:.3rem">${checkIns[0].verified_by
      ? esc(verifiedLine(checkIns[0].verified_by, myId, day)) : unverifiedLine(event, checkIns[0].leads, sample)}</div>
    <div class="small muted">Organized by ${esc(led)}</div>
  </div>`);
}

// One entry of hours served elsewhere: where, the day, what was done and her reflection on it,
// for a school that takes hours only with one, the time, and who
// confirmed it with their title and phone, for whoever accepts the hours to check with them,
// and the hours as they confirmed them, beside the person's own where those differ; until then
// whom it waits on and the way to send them the link. Confirmed or not, the person can take the
// entry back (screen alone). A sample's has no links to follow.
function hoursCard(h, sample) {
  const c = h.confirmed;
  const status = c ? `✓ Confirmed by ${[c.name, c.title, c.organization, fmtPhone(c.phone)].join(', ')}, on ${fmtDate(c.at)}`
    : `Not yet confirmed by ${h.supervisor}`;
  const served = fmtDuration(c ? c.minutes : h.minutes);
  const logged = c && c.minutes !== h.minutes ? ` (logged as ${fmtDuration(h.minutes)})` : '';
  const card = el(`<div class="card on-print">
    <h3 style="margin:0 0 .2rem">${esc(h.organization)}</h3>
    <div class="small muted">🗓 ${esc(dayOf(h.served_on))}</div>
    <div class="small" style="margin-top:.3rem">${esc(h.what)}</div>${h.reflection
      ? `<div class="small" style="white-space:pre-wrap">Reflection: ${esc(h.reflection)}</div>` : ''}
    <div class="small"><strong>${esc(served)} of service</strong>${esc(logged)}</div>
    <div class="small">${esc(status)}</div></div>`);
  if (!sample) {
    const row = el('<div class="row screen-only" style="margin-top:.3rem"></div>');
    const del = el('<button class="act del">Delete</button>');
    del.onclick = () => deleteHours(h).catch(toastErr);
    // Confirmed, the next shift's button stands where the link to send did; till then, under it.
    row.append(el(c ? againLink(h) : `<a class="act grow" href="#/hours/${esc(h.id)}">Send the link</a>`), del);
    card.append(row);
    if (!c) card.append(el(`<div class="screen-only" style="margin-top:.3rem">${againLink(h)}</div>`));
  }
  return card;
}

// ---- a sample record: #/me/sample ----
// What My service shows and prints, before a person has served, for whoever must accept their
// hours (a school's adviser, a court's clerk) to see first: the record's own cards, fed
// made-up rows shaped as GET /me/participations gives them (no one's hours are asked for),
// said to be a sample on the screen and on paper. One event a leader's scan verified, one a
// self check-in no leader has scanned yet, a week apart and ending three days ago.
export function sampleView() {
  const iso = (daysAgo, h, m) => {
    const d = new Date();
    d.setDate(d.getDate() - daysAgo);
    d.setHours(h, m, 0, 0);
    return d.toISOString();
  };
  const ana = { id: 2, display_name: 'Ana Ruiz' };
  const rows = [
    { id: 2, event: { id: 2, project_title: 'Food drive sorting', starts_at: iso(3, 17, 0), location_text: 'Westside community center' },
      checked_in_at: iso(3, 17, 2), checked_out_at: iso(3, 18, 2), minutes: 60, tokens_awarded: 0, tokens_held: 1,
      auto_checked_out: false, leads: false, verified_by: null, leaders: [{ id: 3, display_name: 'Troop 412' }] },
    { id: 1, event: { id: 1, project_title: 'River trail cleanup', starts_at: iso(10, 9, 0), location_text: 'Riverside Park pavilion' },
      checked_in_at: iso(10, 9, 0), checked_out_at: iso(10, 11, 0), minutes: 120, tokens_awarded: 2, tokens_held: 0,
      auto_checked_out: false, leads: false, verified_by: { ...ana, at: iso(10, 9, 4) },
      leaders: [{ id: 4, display_name: 'Westside Service Club' }, ana] },
  ];
  const day = new Date();
  day.setDate(day.getDate() - 5);
  const hours = [{ id: 1, served_on: day.toISOString().slice(0, 10), minutes: 180, organization: 'Public library',
    what: 'Shelved returns and read to kids at story time', supervisor: 'Linda Diaz',
    confirmed: { name: 'Linda Diaz', title: 'Youth Services Librarian', organization: 'Public library',
      phone: '801-555-0100', minutes: 180, at: iso(4, 12, 0) } }];
  const root = el('<div class="stack"></div>');
  root.append(el(`<div class="card stack on-print"><h1 style="margin:0">A sample record</h1>
    <p style="margin:0">What My service, on Me, shows and prints once you have served, here with made-up events,
    names and hours. A leader's scan at an event verifies its hours; a supervisor's tap confirms hours served elsewhere.</p></div>`));
  const wrap = el('<div class="stack service"></div>');
  wrap.append(...serviceRecord(rows, { id: 1, display_name: 'Sample Volunteer' }, { sample: true, hours }));
  root.append(wrap);
  mount(root);
}

// ---- public profile: #/u/:id ----
export async function userView(id) {
  mount(spinner());
  let user;
  try {
    user = await api('/users/' + encodeURIComponent(id));
  } catch (e) {
    mount(emptyState(errMessage(e)));
    return;
  }

  const me = currentUser();
  const isMe = !!(me && me.id != null && me.id === user.id);

  const card = el('<div class="card stack"></div>');

  const head = el('<div class="row"></div>');
  head.append(avatarEl(user, true));
  head.append(el(
    `<div class="grow"><h1 style="margin:0">${esc(user.display_name)}</h1></div>`,
  ));
  card.append(head);

  if (user.bio) {
    card.append(el(`<p style="white-space:pre-wrap;margin:0">${esc(user.bio)}</p>`));
  }
  card.append(el(`<p class="muted" style="margin:0">Joined ${esc(fmtDate(user.created_at))}</p>`));
  // What a leader's scan verified, where they served; what they gave, where their offers were
  // claimed (free ones too: T5, a giver's return is this public tally). Tokens earned and their
  // rule only on my own: a school counts no service paid in goods, and an adviser who opens a
  // student's link reads her page as a stranger.
  const [served] = servedLines({ m: user.minutes_volunteered, v: user.minutes_verified, page: true });
  card.append(el(
    `<div class="row wrap muted">${esc(served)} · ` +
    `${isMe ? `🪙 ${esc(user.tokens_earned)} earned · ` : ''}📋 ${esc(plural(user.projects_joined, 'project'))}` +
    `${user.given ? ` · 🎁 ${esc(user.given)} given` : ''}</div>`,
  ));
  if (isMe) card.append(el(`<div class="muted small">${esc(TOKEN_RULE)}</div>`));

  // Follower / following counts, tappable through to the lists.
  card.append(el(
    `<div class="row wrap"><a class="muted" href="#/u/${esc(user.id)}/followers">` +
    `<strong>${esc(user.follower_count)}</strong> follower${user.follower_count === 1 ? '' : 's'}</a>` +
    `<a class="muted" href="#/u/${esc(user.id)}/following">` +
    `<strong>${esc(user.following_count)}</strong> following</a></div>`,
  ));

  const root = el('<div class="stack"></div>');
  root.append(card);
  if (isMe) root.append(shareMyPage(user));
  else root.append(followButton(user), tipSection(user));

  // Current information first: where they are right now, what they are going to.
  root.append(upcomingSection(user.id));
  root.append(offersSection(user.id));

  // …and then the thing their page actually IS: what they have been doing.
  root.append(el('<div class="section-label">Activity</div>'));
  root.append(activityFeed(`/users/${encodeURIComponent(user.id)}/activity`, {
    empty: isMe ? 'No posts, sign-ups or check-ins yet. Hours logged for service elsewhere are only on your record, in Me.'
      : `Nothing from ${user.display_name} yet.`,
  }));
  // A printed record sends an adviser here to check it: who is asking, and whom to write to.
  root.append(aboutLine());
  mount(root);
}

// A "Tip" button that reveals an inline tip form for `user`.
function tipSection(user) {
  const wrap = el('<div></div>');
  const btn = el('<button class="act primary block">Tip tokens</button>');
  btn.onclick = () => {
    const form = addForm({
      title: 'Tip ' + user.display_name,
      fields: [
        { name: 'amount', label: 'Amount (🪙)', type: 'number', required: true, min: 1, step: 1, placeholder: '1' },
        { name: 'note', label: 'Note (optional)', type: 'textarea', rows: 2 },
      ],
      submit: 'Tip 🪙',
      onSubmit: async (body) => {
        if (!(await nameFirst())) return false;   // their wallet says who tipped
        await api('/tokens/tip', {
          body: { to_user_id: user.id, amount: body.amount, note: body.note },
        });
        toast('Tipped ' + body.amount + ' 🪙 to ' + user.display_name);
        await refreshMe();
        form.replaceWith(btn); // collapse back to the button
      },
    });
    btn.replaceWith(form);
  };
  wrap.append(btn);
  return wrap;
}

// What the school year's events I organize came to, for whoever is asked for a total: nothing
// said where nobody served at them.
function organizedLine() {
  const line = el('<div class="organized hidden"></div>');
  api(`/me/organized?since=${sinceJuly()}`).then(({ people, minutes }) => {
    if (!people) return;
    line.textContent = `At your events since July: ${people === 1 ? '1 person' : `${people} people`}, `
      + `${fmtDuration(minutes)} served`;
    line.classList.remove('hidden');
  }).catch(() => {});
  return line;
}

// ---- my profile: #/me ----
export async function meView() {
  let me = currentUser();
  if (!me) { mount(spinner()); me = await refreshMe(); }
  if (!me) { mount(emptyState('Please sign in.')); return; }
  return me.is_guest ? guestMe(me) : realMe(me);
}

// Shared appearance + install controls (both guest and real profiles).
function appearanceCard() {
  const actions = el('<div class="card stack"></div>');
  if (!isStandalone()) {
    const install = el('<button class="act block">📲 Install app</button>');
    install.onclick = () => doInstall();
    actions.append(install);
  }
  // Light/white is the default; dark is an opt-in toggle.
  const id = boxId('theme');
  const themeRow = el(`<div class="row"><label class="plain grow" for="${id}">Dark mode</label></div>`);
  const themeSwitch = el('<label class="switch" title="Toggle dark mode"></label>');
  const themeCb = el(`<input type="checkbox" id="${id}">`);
  themeCb.checked = localStorage.getItem('ai_theme') === 'dark';
  themeSwitch.append(themeCb, el('<span class="slider"></span>'));
  themeCb.onchange = () => {
    if (themeCb.checked) { localStorage.setItem('ai_theme', 'dark'); document.documentElement.dataset.theme = 'dark'; }
    else { localStorage.setItem('ai_theme', 'light'); delete document.documentElement.dataset.theme; }
  };
  themeRow.append(themeSwitch);
  actions.append(themeRow);
  return actions;
}

// GUEST: the auto handle (renameable) + a prominent "save your service" convert
// card. No sign-out (a guest signing out would just mint another guest).
function guestMe(me) {
  const summary = el('<div class="card stack"></div>');
  const head = el('<div class="row"></div>');
  head.append(avatarEl(me, true));
  head.append(el(
    `<div class="grow"><h1 style="margin:0">${esc(me.display_name)}</h1>` +
    '<p class="muted" style="margin:.2rem 0 0">You’re browsing as a guest</p></div>',
  ));
  summary.append(head, organizedLine());
  summary.append(el('<a class="act ghost block" href="#/u/' + esc(me.id) + '">View public profile</a>'));

  // Rename the auto handle (PATCH /me) — guests and real users alike may rename.
  summary.append(addForm({
    fields: [{
      name: 'display_name', label: 'Your name', value: me.display_name || '',
      validate: (v) => {
        if (!v.trim()) return 'Name is required.';
        return nameProblem(v);
      },
    }],
    submit: 'Rename',
    onSubmit: async (body) => {
      const updated = await api('/me', { method: 'PATCH', body });
      setSession(getToken(), updated);
      toast('Name updated');
      await refreshMe();
      refresh();
    },
  }));

  // The account card, the heart of the guest Me screen.
  // Create account, and a Sign in of its own, right under who they are, above My service:
  // what a guest did is kept on this browser only until they make one (keptHere, ui.js).
  const save = accountCard({
    onSuccess: (_data, mode) => { toast(mode === 'signin' ? 'Signed in' : 'Account saved 🎉'); refresh(); },
  });

  const root = el('<div class="stack"></div>');
  root.append(summary, save, myServiceSection(me), followTabs(me), appearanceCard(), myLogSection(), aboutLine());
  mount(root);
}

// REAL account: today's profile + edit + sign out (unchanged behaviour).
function realMe(me) {
  const summary = el('<div class="card stack"></div>');
  const head = el('<div class="row"></div>');
  head.append(avatarEl(me, true));
  head.append(el(
    `<div class="grow"><h1 style="margin:0">${esc(me.display_name)}</h1>` +
    `<p class="muted" style="margin:.2rem 0 0">${esc(me.email)} · only you can see this</p></div>`,
  ));
  summary.append(head);
  summary.append(el(
    `<div class="row"><span class="grow">Balance</span><strong>🪙 ${esc(me.balance)}</strong></div>`,
  ), organizedLine());
  summary.append(el(`<a class="act ghost block" href="#/u/${esc(me.id)}">View public profile</a>`));

  const editCard = el('<div class="card"></div>');
  editCard.append(addForm({
    title: 'Edit profile',
    fields: [
      { name: 'display_name', label: 'Display name', value: me.display_name || '' },
      { name: 'bio', label: 'Bio', type: 'textarea', rows: 4, value: me.bio || '', placeholder: 'Tell people a little about yourself', allowClear: true },
    ],
    submit: 'Save changes',
    onSubmit: async (body) => {
      const updated = await api('/me', { method: 'PATCH', body });
      setSession(getToken(), updated);
      toast('Profile updated');
      await refreshMe();
      refresh();
    },
  }));

  const actions = appearanceCard();
  const out = el('<button class="act del block">Sign out</button>');
  out.onclick = async () => {
    out.disabled = true;
    try { await api('/auth/logout', { method: 'POST' }); } catch { /* sign out locally regardless */ }
    clearSession();
    markSignedOut(); // offline, the logout above ended nothing: ask for a fresh guest
    clearReturn();   // a deliberate sign-out ends wherever we were headed
    forgetAllTyped();   // what was typed here is not the next person's to read
    // Stay "always signed in": drop back to a fresh guest, then to the convert
    // screen so the just-signed-out user can sign back in (SERVICE_LOG.md §4/C5).
    await ensureSession();
    await refreshMe();
    location.hash = '#/login';
  };
  actions.append(out, el('<p class="small muted center">To have your account removed, write to '
    + '<a href="mailto:hello@sidekick.center">hello@sidekick.center</a> from your account’s email.</p>'));

  const root = el('<div class="stack"></div>');
  root.append(summary, myServiceSection(me), followTabs(me), editCard, actions, myLogSection(), aboutLine());
  mount(root);
}
