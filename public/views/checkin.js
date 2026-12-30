// The two on-site landings.
//
// #/c/{code} — the EVENT code. Native camera opened SITE/#/c/{code}; the router
// already ensured we're logged in (return-to). We resolve the code, show the
// project + full waiver, and drive I-agree (check-in) → checked-in → check-out
// (mint) with warm, reassuring states. This is an ASSERTION: knowing a code that
// is printed on a sign proves you saw the sign, nothing more.
//
// #/s/{qr_token}/{event_id} — a PERSON's code, reached from the in-app scanner or
// any native camera. Confirming it records BOTH of us as present, attributed to
// me, the one holding the camera. That is the ATTESTED layer (CHECKIN_PROOF.md).
//
// #/events/{id}/checkin: the event's own check-in, where its Check in button goes
// with no camera to scan with. An assertion, like #/c/.
//
// Each ends in the same I agree (renderAgree): the person's own signature, made at
// the event. It sends the id of the waiver shown, and appears only while check-in
// is open; after a check-out of mine here it says first how that went and is Check in
// again. Once the event is over, each ends in what I did there (renderOver).
import { api, currentUser, stashReturn } from '../api.js';
import {
  el, mount, esc, spinner, toast, toastErr, errMessage, fmtDate, fmtDateTime, fmtDuration, placeTag, keptHere,
  fmtTokens, fmtEarned, fmtCheckout, TOKEN_RULE, checkinOpen, CHECKIN_CLOSED, CALLED_OFF, isIOS, isStandalone,
} from '../ui.js';
import { scanQR, parseScan } from '../scan.js';
import { nameFirst } from '../name.js';
import { codeFirst } from '../codefirst.js';
import { waitingCodeCard } from './projects.js';
import { refresh, refreshMe, scanReturnHash } from '../app.js';

export async function checkinView(code) {
  mount(spinner());
  let data;
  try {
    data = await api('/checkin/' + encodeURIComponent(code));
  } catch (e) {
    if (e && e.status === 404) { mount(invalidCard()); return; }
    mount(problemCard(() => checkinView(code), e));
    return;
  }

  // The code now resolves an EVENT (occurrence): its project card, that event's
  // schedule, the project's current waiver, and my open participation (if any).
  const { event, project, waiver, my_open_participation } = data;
  const action = el('<div class="card stack center"></div>');
  if (my_open_participation) {
    renderCheckedIn(action, project, event, my_open_participation);
  } else if (event.is_over) {
    renderOver(action, project, event);
  } else {
    renderAgree(action, event, waiver, project,
      (body) => api('/checkin/' + encodeURIComponent(code) + '/agree', { method: 'POST', body }));
  }
  const root = el('<div class="stack"></div>');
  root.append(summaryCard(project, event), waiverBox(waiver, event), action);
  mount(root);
}

// ---- #/s/{qr_token}/{event_id} — the peer check-in -------------------------

export async function scanView(qrToken, eventId) {
  mount(spinner());
  const path = '/scan/' + encodeURIComponent(qrToken) + '/' + encodeURIComponent(eventId);
  let data;
  try {
    data = await api(path);
  } catch (e) {
    if (e && e.status === 404) { mount(invalidCard(true)); return; }
    mount(problemCard(() => scanView(qrToken, eventId), e));
    return;
  }

  const { person, is_self: isSelf, event, project, waiver, my_open_participation: mine,
    already_attested: seen, can_back: canBack } = data;
  const action = el('<div class="card stack center"></div>');
  if (isSelf && !event.is_over) {
    renderOwnCode(action, project, event);
  } else if (canBack) {
    renderBack(action, project, event, person, path);
  } else if (mine && (seen || event.is_over)) {
    // Checked in, and this person's sighting by me is already recorded here; or the event is
    // over and all that is left is to check out. Checked in and not yet seen them, Confirm:
    // each sighting is its own (a leader's backs that person, tokens.BACKED).
    renderCheckedIn(action, project, event, mine);
  } else if (event.is_over) {
    renderOver(action, project, event);
  } else {
    renderAgree(action, event, waiver, project, async (body) => {
      const res = await api(path + '/confirm', { method: 'POST', body });
      toast(`🤝 Checked in with ${person.display_name}`);
      return res.participation;
    }, {
      intro: `${esc(person.display_name)} is here with you. Confirming records you both as present${mine ? '' : ', and signs the waiver above for you'}.`,
      label: "Confirm, we're both here",
      checkedIn: !!mine,
    });
  }

  const root = el('<div class="stack"></div>');
  root.append(withWhoCard(project, event, person, isSelf), waiverBox(waiver, event), action);
  mount(root);
}

// The summary card, plus who this code belongs to — the whole point of the screen.
function withWhoCard(project, event, person, isSelf) {
  const c = summaryCard(project, event);
  const who = `<strong>${esc(person.display_name)}</strong>`;
  c.prepend(el(isSelf
    ? '<div class="banner warn center">This is <strong>your own</strong> code</div>'
    : `<div class="banner info center">${event.is_over ? `${who}'s code` : `Checking in with ${who}`}</div>`));
  return c;
}

// The event is over and I lead it: my scan of someone who came backs their hours there and
// releases the tokens their check-outs hold (scan.py _back_after), checking no one in.
function renderBack(container, project, event, person, path) {
  const name = esc(person.display_name);
  container.replaceChildren();
  container.append(el(`<p class="muted">This event is over. You lead it, so confirming backs ${name}'s hours here and releases any tokens they wait for.</p>`));
  const btn = el(`<button class="act primary block big">Confirm, ${name} was here</button>`);
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      const { released } = await api(path + '/confirm', { method: 'POST' });
      container.replaceChildren(
        el(`<div class="banner info center"><strong>✅ ${name}'s hours here are backed${released ? `: ${esc(fmtTokens(released))} released to them` : ''}</strong></div>`),
        links(project, event),
      );
    } catch (e) {
      btn.disabled = false;
      toastErr(e);
    }
  };
  container.append(btn, links(project, event));
}

function renderOwnCode(container, project, event) {
  container.replaceChildren();
  container.append(el('<p class="muted center">Hold it up so somebody else can scan it. A code only counts when another person reads it.</p>'));
  container.append(links(project, event));
}

// ---- pieces ----------------------------------------------------------------

// Project title + THIS event's schedule (location/date/duration live on the event
// now), a line each: in a .meta, as on an event card, so they never run together.
function summaryCard(project, event) {
  const c = el('<div class="card stack"></div>');
  c.append(el(`<h2>${esc(project.title)}</h2>`));
  const meta = el('<div class="meta"></div>');
  if (event && event.location_text) meta.append(el(placeTag(event.location_text)));
  if (event && event.starts_at) meta.append(el(`<div class="tag">🗓 ${esc(fmtDateTime(event.starts_at))}</div>`));
  if (event && event.expected_minutes != null) meta.append(el(`<div class="tag">⏱ ${esc(fmtDuration(event.expected_minutes))} expected</div>`));
  if (meta.childElementCount) c.append(meta);
  return c;
}

// The waiver, and while one can still check in here, that doing so agrees to it.
function waiverBox(waiver, event) {
  const c = el('<div class="card stack"></div>');
  c.append(el('<div class="section-label">Volunteer waiver</div>'));
  const box = el('<div class="small"></div>');
  box.style.maxHeight = '40vh';
  box.style.overflowY = 'auto';
  box.style.whiteSpace = 'pre-wrap';
  box.style.lineHeight = '1.5';
  box.style.padding = '.2rem .1rem';
  // Public UGC → assign as text so any markup renders inert.
  box.textContent = (waiver && waiver.text) || 'No waiver text was provided for this project.';
  c.append(box);
  if (!event.is_over) c.append(el('<p class="muted small">By checking in you agree to the waiver above.</p>'));
  return c;
}

// The I agree every check-in ends in. `post(body)` makes the check-in and resolves
// to my participation; the body names the waiver shown above, which the server
// records as the signature. Before check-in opens the screen says so instead of
// offering it; an event that is over is renderOver's. Checked out here already, the
// event still on: first how each check-out went, as the event's page says it (myOutcome,
// projects.js), the button is Check in again, and under it the way on to the event's page;
// not when I am `checkedIn` here now (a peer's scan, where Confirm records the sighting).
function renderAgree(container, event, waiver, project, post, {
  intro = 'Ready when you are. Tap below to sign the waiver and check in.',
  label = 'I agree, check me in',
  checkedIn = false,
} = {}) {
  container.replaceChildren();
  if (!checkinOpen(event)) {
    container.append(
      el(`<p>Check-in opens <strong>${esc(fmtDateTime(event.checkin_opens_at))}</strong>, shortly before the event starts.</p>`),
      el('<p class="muted">Check in when you get there. You can read the waiver now.</p>'),
      links(project, event),
    );
    return;
  }
  const outs = checkedIn ? [] : event.my_checkouts || [];
  for (const o of outs) {
    container.append(el(`<p class="center">${esc(fmtCheckout(o, { you: true, day: fmtDate(event.starts_at) }))}</p>`));
  }
  container.append(el(`<p class="muted">${intro}</p>`));
  const btn = el(`<button class="act primary block big">${esc(outs.length ? 'Check in again' : label)}</button>`);
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      if (!(await nameFirst())) { btn.disabled = false; return; }
      const part = await post({ waiver_id: waiver.id });
      await refreshMe();   // a check-in left open elsewhere was just checked out and paid
      renderCheckedIn(container, project, event, part);
    } catch (e) {
      btn.disabled = false;
      // Already in, not open yet, or the waiver changed while they read: re-fetch.
      if (e && (e.status === 409 || e.status === 404)) { toast(errMessage(e)); refresh(); return; }
      toastErr(e);
    }
  };
  container.append(btn);
  if (currentUser()?.is_guest) container.append(signInFirst());
  if (outs.length) container.append(links(project, event));
}

// A guest may have an account and be signed out here, as in the Safari an iPhone's camera opens
// while their Home Screen app is signed in: the way to it before a name is asked, and back.
function signInFirst() {
  const line = el('<p class="small muted center">Have an account? <a href="#/login">Sign in first</a></p>');
  line.querySelector('a').onclick = () => stashReturn();
  return line;
}

// ---- #/events/{id}/checkin: the event's own check-in -----------------------

export async function eventCheckinView(eventId) {
  mount(spinner());
  let ev;
  try {
    ev = await api('/events/' + encodeURIComponent(eventId));
  } catch (e) {
    mount(problemCard(() => eventCheckinView(eventId), e));
    return;
  }
  const { project, waiver, my_open_participation: mine } = ev;
  const action = el('<div class="card stack center"></div>');
  if (mine) {
    renderCheckedIn(action, project, ev, mine);
  } else if (ev.is_over) {
    renderOver(action, project, ev);
  } else {
    renderAgree(action, ev, waiver, project, async (body) =>
      (await api(`/events/${ev.id}/checkin`, { method: 'POST', body })).my_open_participation);
  }
  const root = el('<div class="stack"></div>');
  root.append(summaryCard(project, ev), waiverBox(waiver, ev), action);
  mount(root);
}

// Checked in: Check out, and what happens if I forget to (tokens.auto_checkout): my
// time counts to the event's planned end. `part` is my participation: its id,
// checked_in_at and attested, and, as the check-in itself answers, what it checked me out
// of elsewhere (tokens.check_out_elsewhere), each said as a check-out's own screen says it.
function renderCheckedIn(container, project, event, part) {
  const { id: participationId, checked_in_at: checkedInAt, attested, backed } = part;
  container.replaceChildren();
  container.append(el(
    `<div class="banner info center"><strong>✅ You're checked in</strong>${checkedInAt ? ', ' + esc(fmtDateTime(checkedInAt)) : ''}</div>`,
  ));
  for (const o of part.checked_out_elsewhere || []) {
    container.append(el(`<p class="center elsewhere"><strong>${esc(o.title)}</strong>: ${esc(fmtCheckout(o, { you: true, day: fmtDate(event.starts_at) }))}</p>`));
  }
  container.append(el(attested
    ? '<p class="muted center">Somebody here confirmed it. You\'re all set.</p>'
    : '<p class="muted center">You\'re all set. Find the leader if you need anything.</p>'));
  // No leader's scan yet: the hours count, but earn tokens only once one backs them (showCode).
  if (!backed) container.append(waitingCodeCard(event.id, part));

  const out = el('<button class="act block big">Check out</button>');
  out.onclick = async () => {
    out.disabled = true;
    try {
      // Her code first, where no leader has scanned her (codefirst.js).
      if (!(await codeFirst(event.id))) { out.disabled = false; return; }
      const row = await api('/participations/' + participationId + '/checkout', { method: 'POST' });
      const n = (row && row.tokens_awarded) || 0;
      toast(row && row.tokens_held > 0 ? `Checked out: ${fmtDuration(row.minutes)}, ${fmtEarned(row)}`
        : n > 0 ? fmtEarned(row) : 'Checked out. Thanks!');
      await refreshMe();
      renderDone(container, project, event, row);
    } catch (e) {
      out.disabled = false;
      if (e && e.status === 409) { toast(errMessage(e)); refresh(); return; }
      toastErr(e);
    }
  };
  const ends = new Date(new Date(event.starts_at).getTime() + event.expected_minutes * 60000);
  // Unbacked, a check-out holds them till that scan (participations.tokens_held): said with when they come.
  const waitsOn = backed ? '' : part.leads ? ' and you have scanned a volunteer\'s code' : ' and a leader has scanned your code';
  container.append(out, el(`<p class="muted small center">Your tokens come when you check out${waitsOn}, 1 🪙 an hour. If you forget to check out, your time counts to ${esc(fmtDateTime(ends))}, the event's planned end.</p>`), links(project, event));
}

// The event is over, so check-in is closed: what I did there, each check-out (event.my_checkouts)
// with when, how long and its tokens, and whether the app did it at the planned end as I had
// not (tokens.auto_checkout), as it is whether the leader closed the event or its time ran out.
function renderOver(container, project, event) {
  container.replaceChildren();
  const outs = event.my_checkouts || [];
  if (!outs.length) {
    container.append(el(`<p class="muted">${event.called_off ? CALLED_OFF : CHECKIN_CLOSED}</p>`), links(project, event));
    return;
  }
  container.append(el('<div class="banner info center"><strong>✅ This event is over. Thanks for coming!</strong></div>'));
  for (const o of outs) container.append(el(`<p class="center">${esc(fmtCheckout(o))}</p>`));
  container.append(el(`<p class="muted small center">${esc(TOKEN_RULE)}</p>`), keptHere(), links(project, event));
}

// Checked out, by my tap here (`row`, my participation as it closed): how long, what it
// earned, and the rule from the one to the other.
function renderDone(container, project, event, row) {
  const n = row.tokens_awarded || 0;
  container.replaceChildren();
  container.append(el('<div class="banner info center"><strong>🎉 Checked out. Thanks for showing up!</strong></div>'));
  container.append(row.tokens_held > 0
    ? el(`<p class="center">${esc(fmtDuration(row.minutes))} of service, <strong>${esc(fmtEarned(row))}</strong>.</p>`)
    : n > 0
    ? el(`<p class="center">${esc(fmtDuration(row.minutes))} of service: <span class="tokens">${esc(fmtTokens(n))}</span> added to your wallet.</p>`)
    : el(`<p class="center muted">${esc(fmtDuration(row.minutes))} of service. Every minute counts. Thanks for volunteering.</p>`));
  container.append(el(`<p class="muted small center">${esc(TOKEN_RULE)}</p>`), keptHere(), links(project, event));
}

// The ways on from a check-in screen: the event's page (its photos, Post a photo here, my time
// there), the project's, Home; and first, to a leader of its project (`am_leader`), back to the
// event's code on her lead screen, to hold up for people arriving (sim run 5's Rosa, checked in
// by her lead screen's Check in yourself, had no way back to it).
function links(project, event) {
  const row = el('<div class="row wrap" style="justify-content:center"></div>');
  if (event && event.id != null && event.am_leader) {
    row.append(el(`<a class="act primary" href="#/events/${encodeURIComponent(event.id)}/lead">Show the check-in code</a>`));
  }
  if (event && event.id != null) {
    row.append(el(`<a class="act ghost" href="#/events/${encodeURIComponent(event.id)}">Open event</a>`));
  }
  if (project && project.id != null) {
    row.append(el(`<a class="act ghost" href="#/projects/${encodeURIComponent(project.id)}">View project</a>`));
  }
  row.append(el('<a class="act ghost" href="#/">Home</a>'));
  return row;
}

function invalidCard(peer = false) {
  const c = el('<div class="card stack center"></div>');
  c.append(el("<h2>That code didn't work</h2>"));
  c.append(el(`<p class="muted">${peer
    ? "This personal code isn't one we know. Ask them to open their code again."
    : "This check-in code isn't one we know. Ask the leader for the event's code."}</p>`));
  c.append(el('<a class="act primary" href="#/projects">Back to projects</a>'));
  return c;
}

function problemCard(retryFn, e) {
  const c = el('<div class="card stack center"></div>');
  c.append(el(`<p>${esc(errMessage(e))}</p>`));
  const retry = el('<button class="act primary">Try again</button>');
  retry.onclick = retryFn;
  c.append(retry);
  c.append(el('<a class="act ghost" href="#/">Home</a>'));
  return c;
}

// ---- #/scan — the app bar's scanner (CHECKIN_PROOF.md §7.1b) ----------------
//
// A code carries its own event, so scanning is a complete check-in from anywhere
// in the app: no need to find the project first. Unlike the per-event Check in
// button, this one has NO event context, so it cannot fall back to an asserted
// check-in — where there is no scanner it explains the native-camera path
// instead.

export async function scanEntryView() {
  const root = el('<div class="stack"></div>');
  const card = el('<div class="card stack center"></div>');
  card.append(el('<h2>Scan a code</h2>'));
  card.append(el('<p class="muted">Point your camera at someone\'s code, or at the event\'s sign.</p>'));
  card.append(spinner());
  root.append(card, el(`<a class="act ghost block" href="${esc(scanReturnHash())}">Cancel</a>`));
  mount(root);

  // Detached: the scanner stays open for as long as someone holds the camera up,
  // and the router must never queue behind that (issues/STALE_VIEW_RACE.md).
  (async () => {
    const res = await scanQR();
    if (!root.isConnected) return;      // they left while it was open
    if (res.text) {
      const hash = parseScan(res.text);
      if (hash) { location.hash = hash; return; }
      mount(scanRetryCard('That isn\'t an Active Impact code.',
        'Look for the code on someone\'s phone, or the sheet at the check-in table.'));
      return;
    }
    if (res.cancelled) { location.hash = scanReturnHash(); return; }
    mount(noScannerCard());
  })();
}

// Read something, but not ours. Offer another go rather than a dead end.
function scanRetryCard(title, detail) {
  const root = el('<div class="stack"></div>');
  const c = el('<div class="card stack center"></div>');
  c.append(el(`<h2>${esc(title)}</h2>`));
  c.append(el(`<p class="muted">${esc(detail)}</p>`));
  const again = el('<button class="act primary">Scan again</button>');
  again.onclick = () => scanEntryView();
  c.append(again);
  root.append(c, el('<a class="act ghost block" href="#/">Home</a>'));
  return root;
}

// No in-app scanner (Safari today). NOT a toast: on this browser it is the
// permanent answer, and the native-camera path is the actual instruction. An iPhone's camera
// never opens a link in its Home Screen app, but in Safari, whose sign-in is its own.
function noScannerCard() {
  const root = el('<div class="stack"></div>');
  const c = el('<div class="card stack center"></div>');
  c.append(el('<h2>Use your camera app</h2>'));
  if (isIOS() && isStandalone()) {
    c.append(el('<p class="muted">Your iPhone\'s camera opens our codes in Safari, not in this app. Safari has its own sign-in, so sign in there before you scan someone\'s code.</p>'));
    c.append(el('<p class="muted">To check in yourself, open the event here and tap <strong>Check in</strong>, then show your code to the leader.</p>'));
  } else {
    c.append(el('<p class="muted">This browser can\'t scan inside the app, but our codes are ordinary links, so your phone\'s own camera works. Point it at the event\'s code, on its sign or the organizer\'s phone, and Active Impact will open right here.</p>'));
    c.append(el('<p class="muted small">On the event page you can also tap <strong>Check in</strong> directly.</p>'));
  }
  root.append(c, el('<a class="act primary block" href="#/">Home</a>'));
  return root;
}
