// Create account, or Sign in: one convert flow (SERVICE_LOG.md §4, §7), two forms.
// The app is always signed in (guest or real), so both post to /auth/convert from
// the guest you are. Create account attaches credentials to this guest (or, when
// the email has an account and the password is right, signs into it); Sign in only
// signs in (sign_in), so a mistyped email never makes an account. Either way what
// the guest did comes along. The app sends no mail, so a forgotten password is reset by hand
// (app/reset_password.py): a sign-in that fails says whom to write.
// POST /auth/convert: 401 = wrong email or password; 409 not_a_guest (already real)
// -> just go home; 422 = bad shape (surfaced per field by addForm).
import { api, setSession, currentUser, getToken, popReturn, peekReturn } from '../api.js';
import { el, esc, mount, addForm, keptThere, nameProblem } from '../ui.js';
import { ensureSession, refreshMe } from '../app.js';

// Live guards for the traps real users hit: stray spaces (often re-inserted by
// autofill) and phone auto-capitalization in the email field.
const emailField = {
  name: 'email', label: 'Email', required: true, placeholder: 'you@example.com',
  attrs: { autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false', inputmode: 'email', autocomplete: 'email' },
  transform: (v) => v.toLowerCase().replace(/\s+/g, ''),
  validate: (v) => {
    if (v.length > 254) return 'At most 254 characters.';
    if (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v)) return null;
    return "That doesn't look like an email address, like jordan@example.com.";
  },
};
const displayField = () => {
  const me = currentUser();
  return {
    name: 'display_name', label: 'Your name (optional)', placeholder: 'The name people know you by',
    hint: 'Your name is on your public page, which anyone can open. '
      + (me && me.display_name ? `Leave it blank to keep ${me.display_name}.` : 'Leave it blank to keep the name you have.'),
    validate: nameProblem,
  };
};
const passwordField = (autocomplete) => ({
  name: 'password', label: 'Password', type: 'password', required: true, placeholder: 'your password',
  attrs: { autocomplete },
  validate: (v) => {
    const chars = [...v].length; // code points, what the server counts
    if (chars < 1) return 'Password is required.';
    if (chars > 72) return 'At most 72 characters.';
    if (v !== v.trim()) return 'Starts or ends with a space, which is easy to mistype later. Remove it.';
    return null;
  },
});

const forgot = () => el('<p class="small muted forgot">Forgot your password? Write to '
  + '<a href="mailto:hello@sidekick.center">hello@sidekick.center</a> from your account’s email.</p>');

// One form: mode 'create' or 'signin'. `onSuccess(data, mode)` overrides the
// default (return-to navigation). A sign-in that fails says, under the error, whom to write for a
// forgotten password, and where what a guest did on another device is (keptThere): the same whatever was typed, and once a screen,
// so none where one already shows (Me's, for a guest with no service).
function convertForm({ mode, onSuccess }) {
  const signIn = mode === 'signin';
  const form = addForm({
    fields: signIn
      ? [emailField, passwordField('current-password')]
      : [emailField, displayField(), passwordField('new-password')],
    submit: signIn ? 'Sign in' : 'Create account',
    keep: 'account',   // one email and name, typed on Me or on the sign-in screen, in either form
    onSubmit: async (body) => {
      if (signIn) body.sign_in = true;
      try {
        // Convert turns THE GUEST YOU ARE into an account, so it needs a session.
        // On a cold open (or straight after sign-out) the guest mint can still be
        // in flight while someone submits: wait for it rather than 401ing on a
        // filled-in form. Single-flight, so this never mints a spare guest.
        if (!getToken()) await ensureSession();
        const data = await api('/auth/convert', { body, authChallenge: true });
        setSession(data.token, data.user);
        await refreshMe();
        if (onSuccess) onSuccess(data, mode); else location.hash = popReturn();
      } catch (e) {
        // Already a real account (a rare race): nothing to convert; go home.
        if (e && e.detail === 'not_a_guest') { await refreshMe(); location.hash = '#/'; return; }
        // Creating, a 401 can only mean the email has an account: say so, there.
        if (!signIn && e && e.detail === 'invalid_credentials') throw { ...e, detail: 'email_taken' };
        if (signIn && e && e.detail === 'invalid_credentials') {
          const under = form.querySelector('.field-error');
          if (!document.querySelector('#view .kept-there')) under.after(keptThere());
          if (!form.querySelector('.forgot')) under.after(forgot());
        }
        throw e; // let addForm surface invalid_credentials / 422 per field
      }
    },
  });
  return form;
}

// The account card: Create account or Sign in, each under its own heading, a tap
// apart. The guest's Me and #/login|#/register show it.
export function accountCard({ start = 'create', onSuccess } = {}) {
  const card = el('<div class="card stack"></div>');
  const SAY = {
    create: ['Create an account to save your service', 'Your hours, posts and name come with you, on any phone or computer.',
      'Already have an account?', 'Sign in', 'signin'],
    signin: ['Sign in', 'With your account’s email and password. What you did here as a guest comes with you.',
      'New here?', 'Create an account', 'create'],
  };
  const show = (mode) => {
    const [title, line, ask, other, otherMode] = SAY[mode];
    const swap = el(`<div class="row"><span class="muted grow">${esc(ask)}</span></div>`);
    const btn = el(`<button class="act">${esc(other)}</button>`);
    btn.onclick = () => show(otherMode);
    swap.append(btn);
    card.replaceChildren(
      el(`<h2 style="margin:0">${esc(title)}</h2>`),
      el(`<p class="muted" style="margin:0">${esc(line)}</p>`),
      swap,
      convertForm({ mode, onSuccess }),
      // A parent beside a teenager about to sign up.
      mode === 'create' ? el('<p class="small center"><a href="/for-parents/">What parents should know</a></p>') : '',
    );
  };
  show(start);
  return card;
}

// #/login opens on Sign in, #/register on Create account. A real user is
// redirected home by the router; a guest stays and sees the card.
export async function convertView() {
  const me = currentUser();
  if (getToken() && me && me.is_guest === false) { location.hash = '#/'; return; }

  const root = el('<div class="stack"></div>');
  // Arrived via a scanned check-in QR? Reassure them the scan worked.
  if ((peekReturn() || '').startsWith('#/c/')) {
    root.append(el('<p class="banner info">✅ Your check-in code was scanned. Sign in or create your account and we’ll take you straight to the waiver.</p>'));
  }
  root.append(accountCard({ start: location.hash === '#/register' ? 'create' : 'signin' }));
  mount(root);
}
