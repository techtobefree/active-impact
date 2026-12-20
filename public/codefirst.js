// A student leaves an event with her code in a leader's hands, not after (the walk as Maya,
// 12-20: Check out let her go before anyone had scanned her, and her hours were left unverified
// with nobody around to verify them).
//
// Check out asks codeFirst(eventId) before it checks anyone out. If no leader's scan backs her
// check-in there, it opens her code, says who could scan it, and puts Check out below it, for
// when they have. Someone a leader's scan backs, one who leads the event herself (her own scan
// of anyone there backs her), and one not checked in there at all, are not asked.
//
// await codeFirst(eventId) -> true to go on and check out, false if she stayed (Close).
import { api, apiBlobURL, currentUser } from './api.js';
import { el, esc } from './ui.js';

export async function codeFirst(eventId) {
  // Read now, not from the screen: a leader may have scanned her since it was drawn.
  let open;
  try { open = (await api(`/events/${eventId}`)).my_open_participation; } catch { return true; }
  if (!open || open.backed || open.leads) return true;
  return askCode(eventId, open.leaders || []);
}

// "Ana Ruiz", "Ana Ruiz or Ben Cho", "Ana Ruiz, Ben Cho or Cy Li".
const either = (names) => new Intl.ListFormat('en', { type: 'disjunction' }).format(names);

function askCode(eventId, leaders) {
  const names = leaders.map((l) => l.display_name);
  const me = currentUser() || {};
  const head = names.length === 1 ? `${names[0]} hasn't scanned you yet` : 'No leader has scanned you yet';
  const to = names.length > 1 ? `Show this to ${either(names)} before you go` : 'Show this before you go';
  return new Promise((resolve) => {
    const box = el(`<dialog class="ask-name code-first">
      <form class="stack center">
        <h2>${esc(head)}</h2>
        <div class="qr"><img alt="My personal check-in QR code"></div>
        ${me.display_name ? `<div><strong>${esc(me.display_name)}</strong></div>` : ''}
        <p class="muted">${esc(to)}: their scan verifies your hours and releases your tokens.</p>
        <button class="act block" value="out">Check out</button>
        <button class="act ghost block" value="close">Close</button>
      </form>
    </dialog>`);
    const done = (ok) => { box.close(); box.remove(); resolve(ok); };
    box.addEventListener('cancel', (e) => { e.preventDefault(); done(false); });   // Escape
    box.querySelector('form').onsubmit = (e) => {
      e.preventDefault();
      done(!e.submitter || e.submitter.value === 'out');
    };
    const img = box.querySelector('img');
    apiBlobURL(`/events/${eventId}/my-qr.svg`)
      .then((u) => { img.src = u; })
      .catch(() => { box.querySelector('.qr').replaceChildren(el('<div class="muted">Code unavailable</div>')); });
    document.body.append(box);
    box.showModal();
  });
}
