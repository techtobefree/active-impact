// Nobody acts under a name they did not know they had (F8).
//
// A guest starts under a name the app made up for it (auth._new_handle), so it can
// use everything at once. The first time it does something others will see as its
// own (posts a project, an offer or a need, RSVPs, checks in, claims, logs a
// service or hours served elsewhere, invites, tips or follows someone), nameFirst() says the name that will
// show and lets them put their own, right there, once. Whatever they put, the
// made-up name kept included, goes through PATCH /me, which marks the name chosen
// (/me's name_chosen). Someone who chose a name, and anyone with an account, is
// never asked.
//
// await nameFirst() -> true to go on with the action, false if they backed out.
import { api, currentUser, getToken, setSession } from './api.js';
import { el, esc, errMessage, nameProblem } from './ui.js';
import { refreshMe } from './app.js';

// A guest who has not been asked yet: they have done nothing others see as theirs.
export const unchosen = (me) => !!me && me.is_guest === true && me.name_chosen !== true;

export async function nameFirst() {
  if (!unchosen(currentUser())) return true;
  // The copy held here may be older than a name chosen since, or an account.
  const me = await refreshMe();
  if (!unchosen(me)) return true;
  return askName(me.display_name);
}

function askName(madeUp) {
  return new Promise((resolve) => {
    const box = el(`<dialog class="ask-name">
      <form class="stack">
        <h2>People will see you as ${esc(madeUp)}</h2>
        <p class="muted">The app made up that name for you. Put your own, so people know it's you.</p>
        <div><label for="ask-name">Your name</label>
          <input id="ask-name" name="display_name" autocomplete="name" placeholder="The name people know you by">
          <div class="field-msg hidden"></div></div>
        <button class="act primary block" value="mine">Use this name</button>
        <button class="act block" value="keep">Keep ${esc(madeUp)}</button>
        <button class="act ghost block" value="cancel">Cancel</button>
      </form>
    </dialog>`);
    const form = box.querySelector('form');
    const input = form.elements.display_name;
    const msg = form.querySelector('.field-msg');
    const say = (text) => { msg.textContent = text; msg.classList.remove('hidden'); };
    const done = (ok) => { box.close(); box.remove(); resolve(ok); };

    box.addEventListener('cancel', (e) => { e.preventDefault(); done(false); });  // Escape
    input.addEventListener('input', () => msg.classList.add('hidden'));
    form.onsubmit = async (e) => {
      e.preventDefault();
      const choice = e.submitter ? e.submitter.value : 'mine';   // Enter in the box
      if (choice === 'cancel') { done(false); return; }
      const name = choice === 'keep' ? madeUp : input.value.trim();
      if (!name) { say(`Put your name, or keep ${madeUp}.`); input.focus(); return; }
      if (nameProblem(name)) { say(nameProblem(name)); input.focus(); return; }
      for (const b of form.querySelectorAll('button')) b.disabled = true;
      try {
        const me = await api('/me', { method: 'PATCH', body: { display_name: name } });
        setSession(getToken(), me);
        done(true);
      } catch (ex) {
        say(errMessage(ex));
        for (const b of form.querySelectorAll('button')) b.disabled = false;
      }
    };
    document.body.append(box);
    box.showModal();
  });
}
