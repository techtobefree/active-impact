// Hours served anywhere (docs/design/DOMAIN.md § Logged hours): #/hours/new logs service done
// where no event of ours is, #/hours/:id is the link to send the supervisor there, and
// #/confirm/:token is the page that supervisor opens, on their phone, with no account.
import { api } from '../api.js';
import { el, esc, mount, addForm, spinner, fmtDate, fmtDuration, fmtPhone, emptyState, errMessage } from '../ui.js';
import { refresh } from '../app.js';

// A served_on date is a plain day, said at noon so no time zone moves it to its neighbour.
export const dayOf = (day) => fmtDate(day + 'T12:00');

// The person sends the link themselves, by their own mail or text: the app sends no mail.
const linkFor = (h) => `${location.origin}/#/confirm/${h.confirm_token}`;

// #/hours/new: the day defaults to today, as the person's own calendar has it, and may not
// be later (the API allows one day more, for those east of UTC, and the field does not).
export function newView() {
  const d = new Date();
  const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const form = addForm({
    title: 'Log hours served elsewhere',
    submit: 'Save, then send the link',
    fields: [
      { name: 'organization', label: 'Where you served', required: true, placeholder: 'A library, a school, a shelter' },
      { name: 'what', label: 'What you did', type: 'textarea', rows: 3, required: true },
      { name: 'served_on', label: 'Date', type: 'date', required: true, value: today, attrs: { max: today } },
      { name: 'hours', label: 'Hours', type: 'number', required: true, min: 0.25, step: 0.25, attrs: { max: 24 } },
      { name: 'supervisor', label: 'Your supervisor there', required: true },
      { name: 'supervisor_contact', label: 'Their email or phone', required: true,
        hint: 'You send them a link; they confirm your hours with one tap, with no account.' },
    ],
    onSubmit: async (body) => {
      body.minutes = Math.round(body.hours * 60);
      delete body.hours;
      const h = await api('/hours', { body });
      location.hash = '#/hours/' + h.id;
    },
  });
  const root = el('<div class="stack"></div>');
  root.append(el(`<div class="card stack"><p style="margin:0">Logged hours go on your record, My service, for
    whoever must accept them. They earn no 🪙 (a leader's scan at an event does), and are on no public page.</p></div>`),
    form);
  mount(root);
}

// #/hours/:id: the link, with the ways to send it to the contact she gave.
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
  const mail = h.supervisor_contact.includes('@');
  const send = mail
    ? `<a class="act primary block" href="mailto:${esc(h.supervisor_contact)}?subject=${encodeURIComponent('Please confirm my service hours')}&body=${encodeURIComponent(words)}">✉ Email it to ${esc(h.supervisor_contact)}</a>`
    : `<a class="act primary block" href="sms:${esc(h.supervisor_contact)}?body=${encodeURIComponent(words)}">💬 Text it to ${esc(fmtPhone(h.supervisor_contact))}</a>`;
  const root = el(`<div class="stack"><div class="card stack">
    <h2 style="margin:0">Send ${esc(h.supervisor)} the link</h2>
    <p style="margin:0">${esc(fmtDuration(h.minutes))} at ${esc(h.organization)}, ${esc(dayOf(h.served_on))}.
    ${h.confirmed ? 'Already confirmed.' : `${esc(h.supervisor)} opens the link on their phone and confirms with one tap, with no account.`}</p>
    ${send}
    <button class="act block" data-share>Share</button>
    <input class="link" readonly aria-label="The link" value="${esc(link)}">
    <button class="act ghost block" data-copy>Copy</button>
    <a class="act ghost block" href="#/me">Done</a></div></div>`);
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

// #/confirm/:token: whose hours, then one form. Who they are on this phone may be known to
// the app (a guest), but is not asked: the hours, the name and the organization come prefilled
// from what the person typed, and one tap confirms; hours they saw were fewer or more, they
// change them first (human's walk as Linda, 12-20), and the person's record shows theirs.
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
  const post = () => el(`<div class="card stack"><p style="margin:0">Active Impact is where a service project is posted
    and its hours are kept.</p><a class="act block" href="#/projects/new">Post a project</a></div>`);
  // The hours she confirmed, which may not be those logged above them (human's walk, 12-20 04:48).
  const done = (c) => {
    card.append(el(`<p style="margin:0"><strong>You confirmed ${esc(fmtDuration(c.minutes))}. Thank you, ${esc(c.name)}.</strong></p>`));
    root.append(post());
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
        { name: 'phone', label: 'Your phone', type: 'tel', required: true },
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
  mount(root);
}

// Taking back an entry, from My service: confirmed or not, the link then finds nothing.
export async function deleteHours(h) {
  if (!window.confirm('Delete these hours? Their link stops working.')) return;
  await api('/hours/' + h.id, { method: 'DELETE' });
  refresh();
}
