// UI helpers: DOM building, escaping, formatting, widgets, images, toast, install.
import { api, apiBlobURL, currentUser } from './api.js';

// ---- DOM ----
export function el(html) {
  const t = document.createElement('template');
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}
// Escape user content for safe interpolation into template literals (public UGC!).
export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
export function clear(node) { node.replaceChildren(); return node; }
export function mount(...nodes) { const v = document.getElementById('view'); clear(v); v.append(...nodes.filter(Boolean)); return v; }

// ---- formatting ----
// Each made once: toLocaleString with options makes a formatter at every call (a third of a
// millisecond), which a roster of 500 calls 4000 times; the words are the same.
// A date says its weekday, "Sat, Jan 9, 2027": dateStyle cannot take one, so the parts are named.
const DAY = { weekday: 'short', year: 'numeric', month: 'short', day: 'numeric' };
const DATE_TIME = new Intl.DateTimeFormat([], { ...DAY, hour: 'numeric', minute: '2-digit' });
const TIME = new Intl.DateTimeFormat([], { timeStyle: 'short' });
const DATE = new Intl.DateTimeFormat([], DAY);
export function fmtDateTime(iso) {
  const d = new Date(iso);
  return isNaN(d) ? '' : DATE_TIME.format(d);
}
export function fmtTime(iso) {
  const d = new Date(iso);
  return isNaN(d) ? '' : TIME.format(d);
}
export function fmtDate(iso) {
  const d = new Date(iso);
  return isNaN(d) ? '' : DATE.format(d);
}
// A datetime-local input needs a LOCAL "YYYY-MM-DDTHH:mm", not an ISO string.
export function localDT(iso) {
  const d = new Date(iso);
  if (!iso || isNaN(d)) return '';
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
// A time on `day` (an event's, fmtDate) said without its date; on another day, with it.
export function fmtAt(iso, day) {
  return fmtDate(iso) === day ? fmtTime(iso) : fmtDateTime(iso);
}

// ---- an event's check-in ----
// Open from checkin_opens_at (the server's: shortly before the start) until the event is over.
export const checkinOpen = (ev) => Date.now() >= new Date(ev.checkin_opens_at);
export const CHECKIN_CLOSED = 'This event is over, so check-in is closed.';
// Closed before it started (events.called_off_at).
export const CALLED_OFF = 'This event was called off.';

// ---- a person's name ----
// At most 60 characters, as the server takes it (users.MeUpdate): what is wrong, or null.
export const nameProblem = (v) => ([...v.trim()].length > 60 ? 'At most 60 characters.' : null);
// A phone typed as a US one is, bare digits included, reads as one: 5155550142 is 515-555-0142,
// as the sample record's 801-555-0100. Any other way (a +44 number, an extension) is shown as
// typed, and what was typed is what is kept.
const US_PHONE = /^(?:\+?1[\s.-]?)?\(?(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})$/;
export function fmtPhone(v) {
  const m = US_PHONE.exec(String(v).trim());
  return m ? `${m[1]}-${m[2]}-${m[3]}` : v;
}
// A school year as schools count it, July to June, by the reader's own clock: the calendar year
// its July is in, its name ("2025-26"), and this one's first moment, for what the server counts
// "since July".
const schoolStart = (d) => d.getFullYear() - (d.getMonth() < 6 ? 1 : 0);
export function schoolYear(iso) {
  const y = schoolStart(new Date(iso));
  return `${y}-${String((y + 1) % 100).padStart(2, '0')}`;
}
export const sinceJuly = () => new Date(schoolStart(new Date()), 6, 1).toISOString();

export function fmtDuration(mins) {
  if (mins == null) return '';
  const h = Math.floor(mins / 60), m = mins % 60;
  return h ? (m ? `${h}h ${m}m` : `${h}h`) : `${m}m`;
}

// ---- an event's address ----
// The 📍 line of an event: its address, a link that opens the phone's own maps, searched by the
// words typed. Apple Maps on an iPhone (an iPad and a Mac too, whose Safari says Macintosh);
// elsewhere Google's cross-platform Maps URL, which an Android phone opens in its Maps app and a
// desktop in the browser. `link: false` gives the words alone, for inside a card that is itself
// a link (the feed's), where the address would take the card's tap. `cls` adds classes to the
// line, a leading space before each (' on-print': on the lead screen's printed sign).
function mapsURL(address) {
  const q = encodeURIComponent(address);
  return /iPhone|iPad|iPod|Macintosh/.test(navigator.userAgent)
    ? `https://maps.apple.com/?q=${q}`
    : `https://www.google.com/maps/search/?api=1&query=${q}`;
}
// The device this app runs on, in the word its user has for it, where a line names it ("Notify me
// on this computer"): by its main pointer, as CSS's media queries tell it, a fine one (a mouse,
// a trackpad) a computer, a touch screen a tablet from 600 wide on its short side (Android's
// tablet line), else a phone. The baker at her shop's computer is not told "this phone".
export function deviceWord() {
  if (!matchMedia('(pointer: coarse)').matches) return 'computer';
  return Math.min(screen.width, screen.height) >= 600 ? 'tablet' : 'phone';
}

export function placeTag(address, { link = true, cls = '' } = {}) {
  return link
    ? `<div class="tag${cls}">📍 <a href="${esc(mapsURL(address))}" target="_blank" rel="noopener">${esc(address)}</a></div>`
    : `<div class="tag${cls}">📍 ${esc(address)}</div>`;
}

// ---- avatar (deterministic color from user id) ----
const AV_COLORS = ['#2e7d5b', '#b8860b', '#3b6ea5', '#8e5aa8', '#b4452f', '#2a8a8a', '#a1662f'];
export function avatarEl(user, big = false) {
  const name = (user && user.display_name) || '?';
  const key = (user && user.id != null) ? String(user.id) : name;
  let h = 0; for (const ch of key) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const color = AV_COLORS[h % AV_COLORS.length];
  const initials = name.trim().split(/\s+/).slice(0, 2).map((w) => [...w][0]).join('').toUpperCase();
  const a = el(`<div class="avatar${big ? ' lg' : ''}">${esc(initials)}</div>`);
  a.style.background = color;
  return a;
}

// ---- status pills ----
const PILL = {
  open: 'green', active: 'green', completed: 'muted', closed: 'red',
  redeemed: 'green',
  // Pre-T11 claim states. Nothing writes these any more; old rows still render.
  pending: 'amber', accepted: 'green', declined: 'red', canceled: 'muted',
};
export function statusPill(status) {
  return `<span class="pill ${PILL[status] || 'muted'}">${esc(status)}</span>`;
}

// ---- tokens ----
// How hours become tokens (app/tokens.py tokens_for), said wherever the two show
// side by side, so 2h 44m beside 3 tokens is not a puzzle.
export const TOKEN_RULE = "Each check-in earns 1 🪙 an hour, to the nearest hour, up to twice the event's planned time.";

// "＋1 token", "＋3 tokens": what a check-out gave.
export function fmtTokens(n) {
  return `＋${n} ${n === 1 ? 'token' : 'tokens'}`;
}

// Said while I am checked in (`part`, my open participation) and no leader has scanned my code:
// the hours earn nothing until one has, or, where I lead the event (`leads`), until I have
// scanned someone there (serializers.BACKED).
export function showCode(part) {
  return part && part.leads
    ? 'Scan a volunteer\'s code so your hours earn tokens.'
    : 'Show your code to a leader: their scan verifies your hours and releases your tokens.';
}

// How much someone served, and of it what a leader's scan verified, the lines under My service
// (on the paper too) and on their page (userView), said once: {m, v} minutes at events, and where
// hours were served elsewhere too, `elsewhere` {m, c}, minutes and of them a supervisor's confirmed.
// A `page` holds none of those, so it says its time was served at events, not all of it.
// An array of lines, none for what was never served. Served both ways, the one total comes first,
// the number a school's form counts.
export function servedLines({ m, v, elsewhere = null, page = false }) {
  const lines = [];
  if (m && elsewhere) lines.push(`⏱ ${fmtDuration(m + elsewhere.m)} served in all`);
  const atEvents = elsewhere || page ? 'served at events' : 'served';
  if (m || !elsewhere) lines.push(`⏱ ${fmtDuration(m)} ${atEvents}` + (m ? `, ${fmtDuration(v)} of it verified by a leader's scan` : ''));
  if (elsewhere) lines.push(`⏱ ${fmtDuration(elsewhere.m)} served elsewhere, ${fmtDuration(elsewhere.c)} of it confirmed by a supervisor`);
  return lines;
}

// What tokens held on a check-out wait for (app/tokens.py tokens_held, release_held): a leader's
// scan of my code, or, where I lead the event (`o.leads`), my scan of anyone who came; to a
// leader reading someone else's, `you` false, a leader's scan of their code.
export function heldFor(o, { you = true } = {}) {
  if (!you) return 'for a leader to scan their code';
  return o.leads ? 'for you to scan a volunteer\'s code' : 'for a leader to scan your code';
}

// What a check-out came to, in words: "＋2 tokens", or, where it holds them, "2 tokens wait
// for you to scan a volunteer's code" to a leader (heldFor); to a student, whose hours are what
// she counts, "unverified until a leader scans your code, which releases 2 tokens"; and of
// someone else's, a leader reading it (`you` false), the tokens wait for a leader to scan their code.
export function fmtEarned(o, { you = true } = {}) {
  const held = o.tokens_held || 0;
  if (held > 0 && you && !o.leads) {
    return `unverified until a leader scans your code, which releases ${held} ${held === 1 ? 'token' : 'tokens'}`;
  }
  if (held > 0) return `${held} ${held === 1 ? 'token waits' : 'tokens wait'} ${heldFor(o, { you })}`;
  return fmtTokens(o.tokens_awarded || 0);
}

// One check-out of mine (a participation, as my_checkouts and a check-out give it): when, how
// long, its tokens, and whether the app did it at the planned end as I had not
// (tokens.auto_checkout). `you`: said to me on an event's own screens; `day`: the event's
// (fmtDate), a time on it said without its date.
export function fmtCheckout(o, { you = false, day = null } = {}) {
  const got = `${fmtDuration(o.minutes)}, ${fmtEarned(o)}`;
  const sameDay = day && fmtDate(o.checked_out_at) === day;
  const when = fmtAt(o.checked_out_at, day);
  if (o.auto_checked_out) return `You hadn't checked out, so the app did it for you at ${when}, the event's planned end: ${got}.`;
  return `${you ? 'You checked out' : 'Checked out'} ${sameDay ? 'at ' : ''}${when}: ${got}.`;
}

// ---- a printed record ----
// Where a printed record comes from, in one line at its foot: the app's name, the site's
// address and the day it was printed (dated when drawn, and again as it prints, for a screen
// left open overnight). Printed only.
const fromLine = () => `Active Impact · ${location.host} · printed ${fmtDate(new Date().toISOString())}`;
export function printedFrom() {
  const p = el('<p class="print-only on-print printed-from small"></p>');
  p.textContent = fromLine();
  return p;
}
window.addEventListener('beforeprint', () => {
  for (const p of document.querySelectorAll('.printed-from')) p.textContent = fromLine();
});
// A print saved as a PDF (Files on an iPhone, Downloads elsewhere) is named by the page's
// title: while it prints, the title names what it is ("Pantry sort sign"), the site's own
// again after.
const SITE_TITLE = document.title;
export function printNamed(name) {
  document.title = name;
  window.print();
}
window.addEventListener('afterprint', () => { document.title = SITE_TITLE; });

// ---- a guest is this browser ----
// A guest is one browser (SERVICE_LOG.md D2): what it does is kept there only, until an
// account brings it to the person's other phones and computers. Said where that bites, under
// a guest's ✓ Going (once a screen: on a list, the first card with one, style.css), beside
// a guest's hours and tokens at check-out, and on what a guest posted, where they manage it
// (`lead`: only this phone can edit it), a tap from the account card (on Me, right under the
// name). Nothing for someone signed in.
// Who runs the app, how to reach them, and what a parent should know, at the foot of Home, of a
// project and of Me: a parent asking "is this real?" lands on a child's link. The address is the app's own mailbox.
export const aboutLine = () => el('<p class="small muted center about-line">Active Impact (sidekick.center) is a non-profit for local service projects. '
  + 'Write to us at <a href="mailto:hello@sidekick.center">hello@sidekick.center</a>. <a href="/for-parents/">For parents</a></p>');

// At the foot of another's project, offer or need: anyone who finds it wrong says so by a mail to
// hello@ (read daily), its subject naming the thing and its body where it is.
export function reportLine(kind, path, title) {
  const subject = encodeURIComponent(`Reported ${kind}: ${title}`);
  const body = encodeURIComponent(`${location.origin}${path}\n\nWhat is wrong with it:\n`);
  return el(`<p class="small center"><a class="muted" href="mailto:hello@sidekick.center?subject=${subject}&amp;body=${body}">Report this ${kind}</a></p>`);
}

export function keptHere(lead = 'Kept on this phone or browser only.') {
  const me = currentUser();
  if (!me || me.is_guest !== true) return document.createDocumentFragment();
  const line = el(`<p class="small muted kept-here">${esc(lead)} `
    + '<a href="#/me">Create an account</a> to have it on your other phones and computers.</p>');
  line.querySelector('a').onclick = (e) => e.stopPropagation();   // inside a card that is a link
  return line;
}

// The same, from the other side: a guest on a second phone or computer finds nothing of what it
// did on the first, so where a guest finds nothing of theirs (the wallet's empty ledger, a Me with
// no service) and under a failed sign-in, how to bring it here. The same words whatever was
// typed, so it never says whether an email has an account. Nothing for someone signed in.
const KEPT_THERE = 'What you did as a guest on another phone or browser is kept there. '
  + 'Create the account there, on Me, then sign in here and it comes with you.';
export function keptThere() {
  const me = currentUser();
  if (!me || me.is_guest !== true) return document.createDocumentFragment();
  return el(`<p class="small muted kept-there">${esc(KEPT_THERE)}</p>`);
}

// Before something is posted: who sees it, and under what name (the one the app shows now; a
// guest not yet asked is asked at Post, nameFirst).
export function seenBy() {
  const me = currentUser();
  return `Anyone who opens the app can see it, under the name ${me && me.display_name ? me.display_name : 'you go by'}.`;
}

// A choice shown by its colour (.primary: a tab, Offer or Need, a cheer) is said too, as pressed,
// to a screen reader and to an agent acting for its person, who cannot see the colour.
export function pressed(btn, on) {
  btn.classList.toggle('primary', on);
  btn.setAttribute('aria-pressed', on ? 'true' : 'false');
}

// ---- states ----
// Offline (errMessage's words) marked .offline, so a screen says it once (style.css).
export function emptyState(msg) {
  return el(`<div class="empty${msg === ERRORS.offline ? ' offline' : ''}">${esc(msg)}</div>`);
}
export function spinner() { return el('<div class="spinner">Loading…</div>'); }

// ---- error messages ----
const ERRORS = {
  offline: "You're offline. Check your connection.",
  unauthorized: 'Your session expired. Sign in again.',
  email_taken: 'That email already has an account. Sign in instead.',
  invalid_credentials: 'Wrong email or password.',
  too_many_tries: 'Too many wrong tries. Wait 15 minutes, or write to hello@sidekick.center from your account’s email.',
  auth_required: 'Please sign in.',
  invalid_token: 'Your session expired. Sign in again.',
  insufficient_balance: 'Not enough tokens.',
  cannot_tip_self: "You can't tip yourself.",
  cannot_tip: "You can't tip this person.",
  user_not_found: 'No account with that email.',
  not_found: 'Not found.',
  invalid_code: "That check-in code isn't one we know.",
  invalid_qr: "That code didn't work. Ask them to open their code again.",
  self_scan: "That's your own code. Scan somebody else's.",
  not_attending: 'RSVP or check in first, then you can show your code.',
  event_over: 'This event has ended.',
  checkin_not_open: "Check-in isn't open yet. It opens shortly before the event starts.",
  waiver_not_agreed: 'Read the waiver, then tap I agree to check in.',
  waiver_changed: 'The waiver was just updated. Read the new one, then agree.',
  already_checked_in: "You're already checked in here.",
  checked_in_elsewhere: 'You have just checked in at another event. Open this one again to check in here.',
  already_checked_out: 'Already checked out.',
  not_allowed: "You can't do that.",
  not_a_leader: 'Only project leaders can do that.',
  not_yours: "That's not yours to change.",
  project_not_open: 'This project is no longer open.',
  project_over: 'This event has ended.',
  already_leader: 'Already a leader.',
  cannot_remove_owner: "The owner can't be removed.",
  not_claimable: "This can't be claimed.",
  own_item: "That's your own listing.",
  item_closed: 'This listing is closed.',
  already_claimed: 'You already have a pending claim here.',
  claim_not_pending: 'This claim was already decided.',
  quantity_exhausted: 'Sold out.',
  price_required: 'Offers need a token price (0 for free).',
  price_on_need: "Needs don't have a price.",
  open_until_past: 'That time has passed. Pick a later one, or leave it blank.',
  image_too_large: 'Image is too large (max 10 MB).',
  photos_full: 'No room for more photos just now. Write to hello@sidekick.center.',
  bad_content_type: 'Only JPEG, PNG or WebP images.',
  out_of_range: 'That number is too big.',
  rate_limited: 'You’re posting a bit fast. Take a short break and try again.',
  own_hours: "These are your own hours: your supervisor confirms them, not you.",
  already_confirmed: 'These hours are already confirmed.',
  not_a_guest: 'You already have an account.',
};
export function errMessage(e) {
  if (e && e.offline) return ERRORS.offline;
  const d = e && e.detail;
  // FastAPI 422 returns detail as an array of field errors — surface the first
  // one's message (e.g. "password must be 8-72 characters") instead of a generic.
  if (Array.isArray(d)) {
    const msg = d[0] && d[0].msg ? String(d[0].msg).replace(/^value error,\s*/i, '') : '';
    return msg ? msg.charAt(0).toUpperCase() + msg.slice(1) : 'Please check the form and try again.';
  }
  return (d && ERRORS[d]) || 'Something went wrong. Please try again.';
}

// ---- toast ----
let toastTimer;
export function toast(msg) {
  document.getElementById('toast')?.remove();
  const t = el(`<div id="toast">${esc(msg)}</div>`);
  document.body.append(t);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.remove(), 2600);
}
export function toastErr(e) { toast(errMessage(e)); }

// "1 project", "2 projects".
export const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// Share: the phone's share sheet, else the link copied. A project's, an offer's and my page's;
// `text`, if any, goes with the link (projectShare, projects.js): words, or a function read at
// the tap, so they say what is so then.
export function shareButton(title, url, cls = 'act grow', text = '') {
  const btn = el(`<button class="${esc(cls)}">Share</button>`);
  btn.onclick = async () => {
    try {
      const words = typeof text === 'function' ? text() : text;
      if (navigator.share) await navigator.share(words ? { title, text: words, url } : { title, url });
      else { await navigator.clipboard.writeText(url); toast('Link copied'); }
    } catch (e) {
      if (!(e && e.name === 'AbortError')) toastErr(e);
    }
  };
  return btn;
}

// ---- what is typed, kept ----
// What she typed in a box stays on this phone until its form is sent or cancelled: a tap on
// another screen (the coin, to read what a token is), Back, a reload or a dropped tab loses none
// of it. Kept by form, never a password, and only where it differs from how the box came, so a
// default (today's date) stays the day's own. Signing out forgets it all.
const TYPED = 'ai_typed';
function typed() {
  try { return JSON.parse(localStorage.getItem(TYPED)) || {}; } catch { return {}; }
}
// Puts back into `input` what was typed there and not sent, and keeps what is typed from now on.
// True when it put something back.
export function keepTyped(form, name, input) {
  const came = input.value;
  const was = (typed()[form] || {})[name];
  if (was != null) input.value = was;
  input.addEventListener('input', () => {
    const all = typed();
    const boxes = all[form] || {};
    if (input.value === came) delete boxes[name]; else boxes[name] = input.value;
    if (Object.keys(boxes).length) all[form] = boxes; else delete all[form];
    localStorage.setItem(TYPED, JSON.stringify(all));
  });
  return input.value !== came;
}
export function forgetTyped(form) {
  const all = typed();
  delete all[form];
  localStorage.setItem(TYPED, JSON.stringify(all));
}
export const forgetAllTyped = () => localStorage.removeItem(TYPED);

// ---- generic add/edit form ----
// fields: [{name,label,type,required,value,options,placeholder,rows,hint,
//           validate: v => errorString|null   (client-side, runs on blur + submit),
//           transform: v => v                 (live input normalization),
//           allowClear, attrs: {k: v}}]
// What is typed is kept (keepTyped) under `keep`, this screen's form of this title, until it is
// sent or form.forget() (a Cancel button's). onSubmit returns false when it sent nothing.
// A box that came filled is required unless allowClear says it may be emptied: an empty one is not
// sent, so the save would say done over the old words.
// Errors are FIELD-ATTRIBUTED: shown under the exact field, red border, focused.
// Server errors map back to fields too (422 loc, and known detail codes below).

// Type-ahead on a text field, via a native <datalist>: the browser owns the
// dropdown, the keyboard handling and the mobile behaviour, and a browser
// without it just shows a plain input (LOCATIONS.md §5). `fetcher(q)` returns an
// array of strings. Suggestions are a nicety — a failure never blocks typing.
let suggestSeq = 0;
function attachSuggest(input, fetcher, wrap) {
  const id = 'suggest-' + (++suggestSeq);
  const list = el(`<datalist id="${id}"></datalist>`);
  input.setAttribute('list', id);
  input.setAttribute('autocomplete', 'off'); // ours, not the browser's saved values
  wrap.append(list);

  let seq = 0;
  let timer;
  const paint = async () => {
    const mine = ++seq;
    try {
      const rows = await fetcher(input.value.trim());
      if (mine !== seq) return;            // a newer keystroke already won
      list.replaceChildren(...(rows || []).map((r) => el(`<option value="${esc(r)}"></option>`)));
    } catch { /* offline, or nothing to suggest — leave the field alone */ }
  };
  // Focus fills it before a single keystroke, so the venues already in use are
  // one tap away.
  input.addEventListener('focus', paint, { once: false });
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(paint, 250); });
}

// Which known server error codes belong to which form field.
const FIELD_FOR_CODE = {
  email_taken: 'email',
  user_not_found: 'to_email',
  cannot_tip_self: 'to_email',
  insufficient_balance: 'amount',
  price_required: 'price_tokens',
  price_on_need: 'price_tokens',
  open_until_past: 'open_until',
};

export function cleanServerMsg(msg) {
  const m = String(msg || '').replace(/^value error,\s*/i, '');
  return m ? m.charAt(0).toUpperCase() + m.slice(1) : '';
}

// An id for a box its label names (<label for>), so the label is the box's name and
// tapping the words puts the cursor in it. Unique in the page, whatever forms it holds.
let boxSeq = 0;
export const boxId = (name) => `box-${++boxSeq}-${name}`;

export function addForm({ title, fields, submit = 'Save', onSubmit, keep = `${location.hash}|${title || submit}` }) {
  const form = el(`<form class="add stack">${title ? `<h2>${esc(title)}</h2>` : ''}</form>`);
  const reg = {}; // name -> {input, msg, f}
  let restored = false;

  for (const f of fields) {
    const wrap = el('<div></div>');
    const id = boxId(f.name);
    wrap.append(el(`<label for="${id}">${esc(f.label)}</label>`));
    const required = f.required || (!f.allowClear && f.value != null && f.value !== '');
    let input;
    if (f.type === 'textarea') {
      input = el(`<textarea name="${esc(f.name)}" rows="${f.rows || 4}"${required ? ' required' : ''} placeholder="${esc(f.placeholder || '')}"></textarea>`);
      // As its default too: a field as it came is not typing (formIsDirty, app.js).
      if (f.value != null) input.value = input.defaultValue = f.value;
    } else if (f.type === 'select') {
      input = el(`<select name="${esc(f.name)}"></select>`);
      input.innerHTML = (f.options || []).map((o) =>
        `<option value="${esc(o.value)}"${String(o.value) === String(f.value) ? ' selected' : ''}>${esc(o.text)}</option>`).join('');
    } else {
      input = el(`<input name="${esc(f.name)}" type="${f.type || 'text'}"${required ? ' required' : ''} placeholder="${esc(f.placeholder || '')}" />`);
      if (f.value != null) input.value = input.defaultValue = f.value;
      if (f.min != null) input.min = f.min;
      if (f.step != null) input.step = f.step;
    }
    input.id = id;
    for (const [k, v] of Object.entries(f.attrs || {})) input.setAttribute(k, v);
    const msg = el('<div class="field-msg hidden"></div>');
    wrap.append(input);
    if (f.suggest) attachSuggest(input, f.suggest, wrap);
    if (f.hint) wrap.append(el(`<div class="small muted hint" style="margin-top:.25rem">${esc(f.hint)}</div>`));
    wrap.append(msg);
    form.append(wrap);
    reg[f.name] = { input, msg, f };

    input.addEventListener('input', () => {
      if (f.transform) {
        const t = f.transform(input.value);
        if (t !== input.value) {
          // Preserve the caret: a mid-field rewrite must not snap it to the end.
          const pos = input.selectionStart;
          const delta = t.length - input.value.length;
          input.value = t;
          if (pos != null && input.setSelectionRange) {
            const p = Math.max(0, pos + delta);
            input.setSelectionRange(p, p);
          }
        }
      }
      input.classList.remove('invalid');
      msg.classList.add('hidden');
    });
    if (f.validate) {
      input.addEventListener('blur', () => {
        if (input.value !== '') checkField(f.name); // live feedback once they leave the field
      });
    }
    // After the transform's listener, so what is kept is what the box shows.
    if (f.type !== 'password' && keepTyped(keep, f.name, input)) restored = true;
  }

  // Boxes that come back filled say why, and how to have them empty again.
  const note = restored ? el('<div class="row kept-typed"><span class="small muted grow">What you typed before is still here.</span>'
    + '<button type="button" class="act ghost">Start over</button></div>') : null;
  if (note) {
    note.querySelector('button').onclick = () => {
      if (!confirm('Clear what you typed?')) return;   // one tap would lose it all, with no undo
      form.forget();
      form.reset();
      // What hangs on a box (a hint, the button's words) follows it.
      for (const { input } of Object.values(reg)) input.dispatchEvent(new Event('input'));
    };
    if (title) form.querySelector('h2').after(note); else form.prepend(note);
  }
  form.forget = () => { forgetTyped(keep); note?.remove(); };

  function showFieldError(name, text) {
    const r = reg[name];
    if (!r) return false;
    r.input.classList.add('invalid');
    r.msg.textContent = text;
    r.msg.classList.remove('hidden');
    return true;
  }
  function checkField(name) {
    const r = reg[name];
    const bad = r.f.validate ? r.f.validate(r.input.value) : null;
    if (bad) showFieldError(name, bad);
    return !bad;
  }
  // Map a server error onto its field; false -> caller shows the general line.
  function applyServerError(ex) {
    const d = ex && ex.detail;
    if (Array.isArray(d)) { // FastAPI 422: [{loc: ["body", field], msg}]
      let first = null;
      for (const item of d) {
        const name = Array.isArray(item.loc) ? item.loc[item.loc.length - 1] : null;
        if (name && reg[name] && showFieldError(name, cleanServerMsg(item.msg)) && !first) first = name;
      }
      if (first) reg[first].input.focus();
      return !!first;
    }
    const name = FIELD_FOR_CODE[d];
    if (name && reg[name]) {
      showFieldError(name, errMessage(ex));
      reg[name].input.focus();
      return true;
    }
    return false;
  }

  const err = el('<div class="field-error hidden"></div>');
  const btn = el(`<button type="submit" class="act primary block">${esc(submit)}</button>`);
  form.append(err, btn);
  form.onsubmit = async (e) => {
    e.preventDefault();
    err.classList.add('hidden');

    // Normalize first (covers autofill, which sets values WITHOUT input events —
    // an autofilled "Jordan_Kay" must pass, not fail on a technicality)...
    for (const f of fields) {
      const input = form.elements[f.name];
      if (f.transform && input.value !== '') input.value = f.transform(input.value);
    }
    // ...then validate — bad input never even reaches the server.
    let firstBad = null;
    for (const f of fields) {
      if (f.validate && form.elements[f.name].value !== '' && !checkField(f.name) && !firstBad) firstBad = f.name;
    }
    if (firstBad) { reg[firstBad].input.focus(); return; }

    const body = {};
    for (const f of fields) {
      const v = form.elements[f.name].value;
      if (v !== '') body[f.name] = f.type === 'number' ? Number(v) : v;
      // Deliberately cleared a previously-filled field? That's an edit too —
      // send the empty value (opt-in per field, e.g. bio/description).
      else if (f.allowClear && f.value != null && f.value !== '') body[f.name] = f.type === 'number' ? null : '';
    }
    btn.disabled = true;
    const label = btn.textContent;
    btn.textContent = '…';         // visible progress on slow connections
    try {
      if ((await onSubmit(body)) !== false) form.forget();
    } catch (ex) {
      if (!applyServerError(ex)) {
        err.textContent = errMessage(ex);
        err.classList.remove('hidden');
      }
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  };
  return form;
}

// ---- where am I? ----
// Best-effort device position, used to work out which event a logged service
// belongs to and to pin an event's own coordinates (FEED.md §4/F5). NEVER blocks
// or nags: a denial, a timeout, or a browser without geolocation all resolve to
// null, and the check-in / RSVP signals carry the match instead.
export function getPosition({ timeout = 8000 } = {}) {
  return new Promise((resolve) => {
    if (!navigator.geolocation) return resolve(null);
    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    setTimeout(() => done(null), timeout + 500);
    navigator.geolocation.getCurrentPosition(
      (p) => done({ lat: p.coords.latitude, lon: p.coords.longitude }),
      () => done(null),
      { enableHighAccuracy: true, timeout, maximumAge: 60_000 },
    );
  });
}

// "📍 Use my location" — pins coordinates onto an event being created or edited,
// so photos logged there can find it by distance. onSet({lat, lon}) on success.
export function locationControl(onSet, { pinned = false } = {}) {
  const wrap = el('<div class="stack"></div>');
  const btn = el(`<button type="button" class="act ghost block">${pinned ? '📍 Location pinned, tap to update' : '📍 Use my location'}</button>`);
  const note = el(`<div class="small muted">${pinned
    ? 'Photos logged nearby will attach to this event automatically.'
    : 'Optional. Pins where this event is, so photos logged there find it.'}</div>`);
  btn.onclick = async () => {
    btn.disabled = true;
    const label = btn.textContent;
    btn.textContent = 'Locating…';
    const pos = await getPosition();
    btn.disabled = false;
    if (!pos) {
      btn.textContent = label;
      note.textContent = "Couldn't get your location. You can still save without it.";
      return;
    }
    onSet(pos);
    btn.textContent = '📍 Location pinned ✓';
    note.textContent = 'Photos logged nearby will attach to this event automatically.';
  };
  wrap.append(btn, note);
  return wrap;
}

// ---- images ----
// Resize an image file to <=1600px JPEG (q0.8) and return base64 (no data: prefix).
export function resizeImage(file, maxDim = 1600, quality = 0.8) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      const scale = Math.min(1, maxDim / Math.max(img.width, img.height));
      const w = Math.round(img.width * scale), h = Math.round(img.height * scale);
      const canvas = document.createElement('canvas');
      canvas.width = w; canvas.height = h;
      canvas.getContext('2d').drawImage(img, 0, 0, w, h);
      resolve(canvas.toDataURL('image/jpeg', quality).split(',')[1]);
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('bad image')); };
    img.src = url;
  });
}

// A strip of an entity's images (authed blob URLs) with optional add/delete.
// primaryId (the cover) gets a ★ badge; non-primary thumbs get "Make primary".
export function imagesStrip(entity, entityId, imageIds, { canEdit = false, onChange, primaryId = null } = {}) {
  const strip = el('<div class="strip"></div>');
  for (const id of imageIds || []) {
    const isPrimary = primaryId != null && id === primaryId;
    const im = el('<img class="thumb" alt="photo" />');
    apiBlobURL(`/images/${id}`).then((u) => { im.src = u; }).catch(() => {});
    if (canEdit || isPrimary) {
      const wrap = el('<div class="thumb-wrap"></div>');
      wrap.append(im);
      if (isPrimary) wrap.append(el('<span class="primary-badge" title="Cover photo">★</span>'));
      if (canEdit) {
        const x = el('<button class="thumb-btn thumb-del" title="Remove photo">✕</button>');
        x.onclick = async () => {
          if (!confirm('Remove this photo?')) return; // destructive, like every other confirm
          try { await api(`/images/${id}`, { method: 'DELETE' }); onChange && onChange(); }
          catch (e) { toastErr(e); }
        };
        wrap.append(x);
        if (!isPrimary) {
          const mk = el('<button class="thumb-btn thumb-star" title="Make this the cover photo">☆</button>');
          mk.onclick = async () => {
            try { await api(`/images/${id}/primary`, { method: 'POST' }); onChange && onChange(); }
            catch (e) { toastErr(e); }
          };
          wrap.append(mk);
        }
      }
      strip.append(wrap);
    } else {
      strip.append(im);
    }
  }
  if (canEdit) {
    // No capture attr: mobile browsers then offer BOTH camera and photo library.
    const add = el('<label class="thumb-add" title="Add photo"><span class="big">📷</span><span>Add</span><input type="file" accept="image/*" hidden></label>');
    add.querySelector('input').onchange = async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      try {
        const data = await resizeImage(file);
        await api('/images', { body: { entity, entity_id: entityId, content_type: 'image/jpeg', data_base64: data } });
        onChange && onChange();
      } catch (ex) {
        if (ex && ex.message === 'bad image') {
          toast("That file isn't a supported image. Use a JPEG, PNG or WebP photo.");
        } else {
          toastErr(ex);
        }
      }
    };
    strip.append(add);
  }
  return strip;
}

// ---- PWA install ----
let deferredPrompt = null;
window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); deferredPrompt = e; });
export const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent)
  // iPadOS 13+ reports as a Mac; the touch points give it away.
  || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
export const isStandalone = () =>
  window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
// An iPhone keeps a Home Screen app's storage apart from Safari's, so the app opens
// signed out there: a guest makes an account first, to have something to sign in
// with. Said wherever an iPhone is told to add the app (here, and the bell page's
// phone card).
export const HOME_SCREEN_SIGNED_OUT = 'the app on your Home Screen opens signed out, and you sign in there with it.';
export async function doInstall() {
  if (deferredPrompt) {
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
  } else if (isIOS()) {
    const first = currentUser() && currentUser().is_guest
      ? [`Create an account first, on Me: ${HOME_SCREEN_SIGNED_OUT}`] : [];
    const steps = [...first, 'Tap the Share button', 'Choose "Add to Home Screen".'];
    alert('To install Active Impact:\n\n' + steps.map((s, i) => `${i + 1}. ${s}`).join('\n'));
  } else {
    alert('To install: open your browser menu and choose "Install app" / "Add to Home Screen".');
  }
}

// The event into my calendar: its name, place, time and a link back. An Android phone gets Google
// Calendar's add screen, as a calendar file is not sure to open there; every other phone or
// computer the event's .ics (app/events.py event_calendar), which an iPhone offers to add.
export function calendarLink(ev, title, label = '📅 Add to calendar', cls = 'act ghost block') {
  const android = /Android/.test(navigator.userAgent);
  let href = `/api/events/${ev.id}/calendar.ics`;
  if (android) {
    const stamp = (t) => new Date(t).toISOString().replace(/[-:]|\.\d{3}/g, '');
    href = 'https://calendar.google.com/calendar/render?' + new URLSearchParams({
      action: 'TEMPLATE',
      text: title,
      dates: `${stamp(ev.starts_at)}/${stamp(new Date(ev.starts_at).getTime() + ev.expected_minutes * 60e3)}`,
      location: ev.location_text,
      details: `${location.origin}/#/events/${ev.id}`,
    });
  }
  const a = el(`<a class="${cls}" href="${esc(href)}">${esc(label)}</a>`);
  if (android) { a.target = '_blank'; a.rel = 'noopener'; }
  a.onclick = (e) => e.stopPropagation();   // inside a card that is a link
  return a;
}
