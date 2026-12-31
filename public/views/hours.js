// Hours served anywhere (docs/design/DOMAIN.md § Logged hours): #/hours/new logs service done
// where no event of ours is, #/hours/:id is the link to send the supervisor there, or its code
// to show them, and #/confirm/:token is the page that supervisor opens, on their phone, with no
// account.
import { api, apiBlobURL } from '../api.js';
import { aboutLine, el, esc, mount, addForm, spinner, fmtDate, fmtDuration, fmtPhone, emptyState, errMessage,
  keptHere } from '../ui.js';
import { refresh } from '../app.js';
import { nameForHours } from '../name.js';

// A served_on date is a plain day, said at noon so no time zone moves it to its neighbour.
export const dayOf = (day) => fmtDate(day + 'T12:00');

// The next shift at the same place, from an entry's own page and from its card on My service.
export const againLink = (h) => `<a class="act ghost block" href="#/hours/new/${esc(h.id)}">Log another shift</a>`;

// The person sends the link themselves, by their own mail or text: the app sends no mail.
const linkFor = (h) => `${location.origin}/#/confirm/${h.confirm_token}`;

// #/hours/new: the day defaults to today, as the person's own calendar has it, and may not
// be later (the API allows one day more, for those east of UTC, and the field does not).
// #/hours/new/:id logs another shift at entry :id's place: where, what and who come filled,
// and the date, hours and reflection are each shift's own: a weekly
// volunteer does not type the rest again for every date.
export async function newView(again) {
  let last = {};
  if (again) {
    mount(spinner());
    // Not fetched, or since deleted: the blank form, which still logs the shift.
    last = (await api('/me/hours').catch(() => [])).find((x) => String(x.id) === again) || {};
  }
  const d = new Date();
  const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const form = addForm({
    title: 'Log your service hours',
    submit: 'Save, then show the code',
    fields: [
      { name: 'organization', label: 'Where you served', required: true, placeholder: 'A library, a school, a shelter', value: last.organization },
      { name: 'what', label: 'What you did', type: 'textarea', rows: 3, required: true, value: last.what },
      { name: 'reflection', label: 'Reflection (optional)', type: 'textarea', rows: 4,
        hint: 'Some schools take hours only with one: what you learned, or why it mattered. It prints on your record.' },
      { name: 'served_on', label: 'Date', type: 'date', required: true, value: today, attrs: { max: today } },
      { name: 'hours', label: 'Hours', type: 'number', required: true, min: 0.25, step: 0.25, attrs: { max: 24 } },
      { name: 'supervisor', label: 'Your supervisor there', required: true, value: last.supervisor },
      { name: 'supervisor_contact', label: 'Their email or phone (optional)', value: last.supervisor_contact, allowClear: true,
        hint: 'You send them a link; they confirm your hours with one tap, with no account. With them now? Leave it blank: they scan a code on your phone.' },
    ],
    onSubmit: async (body) => {
      body.minutes = Math.round(body.hours * 60);
      delete body.hours;
      if (!(await nameForHours(body.supervisor))) return false;   // they read it, and it heads the record
      const h = await api('/hours', { body });
      location.hash = '#/hours/' + h.id;
    },
  });
  // The button says what Save leads to: the code, her contact left blank as they are beside her,
  // or the link to send them.
  const contact = form.querySelector('[name=supervisor_contact]');
  const btn = form.querySelector('button[type=submit]');
  const say = () => {
    btn.textContent = contact.value.trim() ? 'Save, then send the link' : 'Save, then show the code';
  };
  contact.addEventListener('input', say);
  say();
  const root = el('<div class="stack"></div>');
  root.append(el(`<div class="card stack"><p style="margin:0">Logged hours go on your record, My service, for
    whoever must accept them, and are on no public page.</p>
    <p class="small muted" style="margin:0">Already signed on paper? Keep that sheet for your school. Here,
    hours read confirmed once your supervisor taps Confirm on their phone.</p></div>`),
    form);
  mount(root);
}

// #/hours/:id: the link, with the ways to send it to the contact she gave, and its code for the
// supervisor beside her to scan with their phone's camera, which opens the confirm page there
// (x2VOL's reviews: "verify on the spot"). The code is shown open when she gave no contact.
export async function sendView(id) {
  mount(spinner());
  let h;
  try {
    h = (await api('/me/hours')).find((x) => String(x.id) === String(id));
  } catch (e) {
    mount(emptyState(errMessage(e)));
    return;
  }
  if (!h) { mount(emptyState('Not found.')); return; }
  const link = linkFor(h);
  const words = `Hello ${h.supervisor}, I served ${fmtDuration(h.minutes)} at ${h.organization} on ${dayOf(h.served_on)}. `
    + 'Could you confirm it with one tap, no account needed? ' + link;
  const contact = h.supervisor_contact;
  const send = !contact ? ''
    : contact.includes('@')
    ? `<a class="act primary block" href="mailto:${esc(contact)}?subject=${encodeURIComponent('Please confirm my service hours')}&body=${encodeURIComponent(words)}">✉ Email it to ${esc(contact)}</a>`
    : `<a class="act primary block" href="sms:${esc(contact)}?body=${encodeURIComponent(words)}">💬 Text it to ${esc(fmtPhone(contact))}</a>`;
  const root = el(`<div class="stack"><div class="card stack">
    <h2 style="margin:0">Send ${esc(h.supervisor)} the link</h2>
    <p style="margin:0">${esc(fmtDuration(h.minutes))} at ${esc(h.organization)}, ${esc(dayOf(h.served_on))}.
    ${h.confirmed ? 'Already confirmed.' : `${esc(h.supervisor)} opens the link on their phone and confirms with one tap, with no account.`}</p>
    ${send}
    <button class="act block" data-share>Share</button>
    <input class="link" readonly aria-label="The link" value="${esc(link)}">
    <button class="act ghost block" data-copy>Copy</button>
    ${againLink(h)}
    <a class="act ghost block" href="#/me">Done</a></div></div>`);
  root.querySelector('p').after(keptHere());   // a guest's entry is this browser's alone
  // No contact given: she stands beside them, so the code comes first, open.
  if (!h.confirmed) root[contact ? 'append' : 'prepend'](codeCard(h, !contact));
  root.querySelector('[data-share]').onclick = async () => {
    try {
      if (navigator.share) await navigator.share({ title: 'Please confirm my service hours', text: words });
      else await navigator.clipboard.writeText(link);
    } catch { /* closed the share sheet */ }
  };
  root.querySelector('[data-copy]').onclick = async (ev) => {
    try { await navigator.clipboard.writeText(link); ev.target.textContent = 'Copied'; }
    catch { root.querySelector('input.link').select(); }
  };
  mount(root);
}

// The link as a code, loaded when first shown (an authed fetch, as a check-in code's).
function codeCard(h, open) {
  const det = el(`<details class="card"${open ? ' open' : ''}><summary>With ${esc(h.supervisor)} now? Show them a code</summary>
    <div class="stack center" style="margin-top:.75rem"><div class="qr"><img alt="The code that opens the link"></div>
    <p class="muted small center" style="margin:0">They scan it with their phone's camera and confirm there, with no account.</p></div></details>`);
  let loaded = false;
  const load = () => {
    if (!det.open || loaded) return;
    loaded = true;
    apiBlobURL(`/hours/${h.id}/qr.svg`)
      .then((u) => { det.querySelector('img').src = u; })
      .catch(() => { det.querySelector('.qr').replaceWith(el('<div class="muted">Code unavailable</div>')); });
  };
  det.addEventListener('toggle', load);
  load();
  return det;
}

// #/confirm/:token: whose hours, then one form. Who they are on this phone may be known to
// the app (a guest), but is not asked: the hours, the name and the organization come prefilled
// from what the person typed, and one tap confirms; hours they saw were fewer or more, they
// change them first, and the person's record shows theirs.
export async function confirmView(token) {
  mount(spinner());
  let h;
  try {
    h = await api('/hours/confirm/' + encodeURIComponent(token));
  } catch (e) {
    mount(emptyState(e && e.detail === 'not_found' ? 'This link is not one we know. Ask for it again.' : errMessage(e)));
    return;
  }
  const what = `${h.person.display_name} logged ${fmtDuration(h.minutes)} of service at ${h.organization}, ${dayOf(h.served_on)}.`;
  const root = el('<div class="stack"></div>');
  const card = el(`<div class="card stack"><h2 style="margin:0">Confirm service hours</h2>
    <p style="margin:0">${esc(what)}</p><p class="muted" style="margin:0;white-space:pre-wrap">${esc(h.what)}</p></div>`);
  root.append(card);
  // Whoever opens it did not choose us: what to do if it is wrong, and who is asking.
  const foot = el('<div></div>');
  if (!h.mine) foot.append(el(`<p class="small muted center">Not right? Tell ${esc(h.person.display_name)}.</p>`));
  foot.append(aboutLine());
  const post = () => el(`<div class="card stack"><p style="margin:0">Do volunteers help you often? Post your next shift
    or service day, free and with no account: they sign up from your link and check in by QR, and their hours go on a
    record they can print. Anyone can see what you post.</p>
    <a class="act block" href="#/projects/new">Post a shift or service day</a></div>`);
  // The hours she confirmed, which may not be those logged above them.
  const done = (c) => {
    card.append(el(`<p style="margin:0"><strong>You confirmed ${esc(fmtDuration(c.minutes))}. Thank you, ${esc(c.name)}.</strong></p>`));
    foot.before(post());
  };
  if (h.confirmed) {
    const c = h.confirmed;
    const as = c.minutes !== h.minutes ? ` as ${fmtDuration(c.minutes)}` : '';
    card.append(el(`<p style="margin:0">✓ Confirmed${esc(as)} by ${esc(c.name)}, ${esc(c.title)}, on ${esc(fmtDate(c.at))}.</p>`));
  } else if (h.mine) {
    // Her own phone: she may not confirm for herself, so the page sends her to the link to send.
    card.append(el(`<p style="margin:0">These are your hours. ${esc(h.supervisor)} confirms them, not you.</p>
      <a class="act block" href="#/hours/${esc(h.mine)}">Send the link</a>`));
  } else {
    root.insertBefore(addForm({
      title: 'The hours you saw, and your details for whoever checks them with you',
      submit: '✓ Confirm these hours',
      fields: [
        { name: 'hours', label: 'Hours', type: 'number', required: true, min: 0.25, step: 0.25,
          value: Math.round(h.minutes / 0.6) / 100, attrs: { max: 24 },
          hint: `As ${h.person.display_name} logged them. Fewer or more? Change it.` },
        { name: 'name', label: 'Your name', required: true, value: h.supervisor },
        { name: 'organization', label: 'Organization', required: true, value: h.organization },
        { name: 'title', label: 'Your title', required: true },
        { name: 'phone', label: 'Your phone', type: 'tel', required: true,
          hint: 'Needed, so the school can check these hours with you. A work or front desk number is fine.' },
      ],
      onSubmit: async (body) => {
        body.minutes = Math.round(body.hours * 60);
        delete body.hours;
        const r = await api('/hours/confirm/' + encodeURIComponent(token), { body });
        root.querySelector('form').remove();
        done(r.confirmed);
      },
    }), card.nextSibling);
  }
  root.append(foot);
  mount(root);
}

// Taking back an entry, from My service: confirmed or not, the link then finds nothing.
export async function deleteHours(h) {
  const lost = h.confirmed ? `${h.confirmed.name}'s confirmation goes with them.` : 'Their link stops working.';
  if (!window.confirm(`Delete these hours? ${lost}`)) return;
  await api('/hours/' + h.id, { method: 'DELETE' });
  refresh();
}
