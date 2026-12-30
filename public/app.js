// Active Impact PWA — boot, hash router, chrome. No build step.
import * as auth from './views/auth.js';
import * as records from './views/records.js';
import * as projects from './views/projects.js';
import * as checkin from './views/checkin.js';
import * as catalog from './views/catalog.js';
import * as wallet from './views/wallet.js';
import * as profile from './views/profile.js';
import * as hours from './views/hours.js';
import * as social from './views/social.js';
import { api, getToken, currentUser, setSession, signedOut, stashReturn, watch } from './api.js';
import { el, mount, errMessage } from './ui.js';
import { unchosen } from './name.js';

// Route kinds: AUTH = the convert/"save account" screen (a real user is bounced
// home; a guest stays). Everything else is protected — a GUEST token counts as
// authed (SERVICE_LOG.md §7: the app is always "signed in"), so only a truly
// token-less visitor is sent to the convert screen.
const AUTH = 'auth';

// [regex, viewFn, kind]. Captures pass to the view as args.
const routes = [
  // HOME is THE feed (FEED.md F2): projects, each carrying its event's photos.
  [/^#\/$/, projects.listView],
  [/^#\/log$/, records.logView],                    // log a service (photo + caption)
  [/^#\/log\/(\d+)$/, records.logView],             // …straight to a named event
  [/^#\/r\/(\d+)$/, records.recordView],            // one record (share / deep link)
  [/^#\/login$/, auth.convertView, AUTH],           // "Save your log / Sign in" (convert)
  [/^#\/register$/, auth.convertView, AUTH],        // same convert screen
  [/^#\/projects$/, projects.listView],             // the same screen as #/ (legacy path)
  [/^#\/projects\/new$/, projects.newView],
  [/^#\/projects\/(\d+)$/, projects.detailView],
  // Lead/QR/roster/close/who's-coming are PER-EVENT (a project has many events).
  [/^#\/events\/(\d+)\/lead(?:\/(coming))?$/, projects.leadView],   // …opened at Who's coming
  // The event's own check-in: the Check in button's screen when there is no
  // camera to scan with (CHECKIN_PROOF.md §7.1).
  [/^#\/events\/(\d+)\/checkin$/, checkin.eventCheckinView],
  [/^#\/events\/(\d+)$/, projects.eventDetailView],
  // Deliberately loose: a mangled QR/URL code must reach the check-in view's
  // friendly "invalid code" card, not silently fall through to the home screen.
  [/^#\/c\/(.+)$/, checkin.checkinView],
  // PEER check-in: a person's code + the event it was shown for. Strict on the
  // event id (it is ours to generate), loose on the token (same reasoning as above).
  [/^#\/s\/([^/]+)\/(\d+)$/, checkin.scanView],
  // The app bar's scanner — check in from anywhere, because the code carries
  // its own event (CHECKIN_PROOF.md §7.1b).
  [/^#\/scan$/, checkin.scanEntryView],
  [/^#\/catalog$/, catalog.listView],
  [/^#\/catalog\/(needs)$/, catalog.listView],          // …opened on Needs (the wallet's way to give)
  [/^#\/catalog\/new$/, catalog.newView],
  [/^#\/catalog\/new\/(need)$/, catalog.newView],     // …opened on Need (from the Needs tab)
  [/^#\/catalog\/(\d+)$/, catalog.detailView],
  [/^#\/wallet$/, wallet.walletView],
  [/^#\/hours\/new(?:\/(\d+))?$/, hours.newView],   // log hours served where no event of ours is
  [/^#\/hours\/(\d+)$/, hours.sendView],           // …and the link to send its supervisor
  [/^#\/confirm\/(.+)$/, hours.confirmView],        // the supervisor's page: one tap, no account
  [/^#\/me$/, profile.meView],
  [/^#\/me\/sample$/, profile.sampleView],         // what My service shows, before any hours
  [/^#\/u\/(\d+)$/, profile.userView],
  // The social layer (SOCIAL.md §5): who follows whom, and the bell's screen.
  [/^#\/u\/(\d+)\/followers$/, social.followersView],
  [/^#\/u\/(\d+)\/following$/, social.followingView],
  [/^#\/notifications$/, social.notificationsView],
];

// The bell's unread dot. Derived server-side from my watermark (SOCIAL.md S6), and
// said by the page's stream each time it changes for me, so there is nothing to keep
// in sync here: paint what the server says.
function paintBell(unread) {
  const bell = document.getElementById('bell');
  if (!bell) return;
  bell.classList.toggle('has-unread', unread > 0);
  bell.dataset.count = unread > 99 ? '99+' : String(unread || '');
  // The dot is drawn by CSS, which a screen reader (and the sim's look) never hears.
  bell.setAttribute('aria-label', unread > 0 ? `Notifications, ${bell.dataset.count} new` : 'Notifications');
}

export function updateBalance(me) {
  const b = document.getElementById('balance');
  if (!b || !me || me.balance == null) return;
  b.textContent = '🪙 ' + me.balance;
  b.classList.toggle('hidden', !me.balance);   // none yet: "🪙 0" read as money (is this crypto?)
}

// Refresh the cached self (and topbar balance). Call after any token movement.
export async function refreshMe() {
  if (!getToken()) return null;
  try {
    const me = await api('/me');
    setSession(getToken(), me);
    updateBalance(me);
    return me;
  } catch {
    return null;
  }
}

// Ensure we hold a valid session: validating an existing token, else silently
// creating a GUEST (SERVICE_LOG.md §4), or taking back the one the server's cookie
// holds, when the browser emptied this page's storage (not after a sign-out).
//
// SINGLE-FLIGHT: boot calls this, and so does the router when a route arrives
// before boot has finished (a QR deep link on a first run). Sharing the one
// in-flight promise means that never mints two guests.
let sessionInFlight = null;
export function ensureSession() {
  if (!sessionInFlight) {
    sessionInFlight = _ensureSession().finally(() => { sessionInFlight = null; });
  }
  return sessionInFlight;
}

async function _ensureSession() {
  if (getToken()) {
    const me = await refreshMe(); // validates; a dead token (401) is cleared here
    if (me) return;
    // Token still present ⇒ /me failed transiently (offline), NOT a dead session:
    // keep it rather than clobbering a valid account with a throwaway guest.
    if (getToken()) return;
  }
  try {
    const data = await api('/auth/guest', { method: 'POST', body: signedOut() ? { fresh: true } : undefined });
    setSession(data.token, data.user);
    updateBalance(data.user);
  } catch {
    // offline: the view will surface the error
  }
}

// Everyone is signed in (guest or real), so the chrome is always shown. Just
// pick the active tab and toggle the ＋ Log FAB (feed + record detail only).
// Where the app-bar scanner should put you back when you cancel it. Tracked from
// the routes you actually visit, so it works for a tap from anywhere AND for a
// cold deep link to #/scan (which just falls back home).
let lastNonScanHash = '#/';
export function scanReturnHash() { return lastNonScanHash; }

function updateChrome(hash) {
  const topbar = document.getElementById('topbar');
  const nav = document.getElementById('nav');
  const fab = document.getElementById('fab-log');
  topbar.classList.remove('hidden');
  nav.classList.remove('hidden');
  if (hash !== '#/scan') lastNonScanHash = hash;
  const active = hash.startsWith('#/catalog') ? 'catalog'
    : hash.startsWith('#/wallet') ? 'wallet'
    : (hash.startsWith('#/me') || hash.startsWith('#/u/') || hash.startsWith('#/hours/')) ? 'me'
    : (hash === '#/login' || hash === '#/register' || hash === '#/scan' || hash === '#/notifications'
       || hash.startsWith('#/c/') || hash.startsWith('#/confirm/') || hash.startsWith('#/s/')) ? ''
    : 'home'; // #/, #/projects…, #/events…, #/log, #/r/… — all one feed now
  nav.querySelectorAll('a').forEach((a) => a.classList.toggle('active', a.dataset.tab === active));
  // ＋ Log rides along wherever a photo makes sense: the feed, a project, a record.
  // Not on an event's page, whose own "＋ Post a photo here" is the one way there;
  // nor on forms, auth, check-in or the lead hub.
  const canLog = hash === '#/' || hash === '#/projects'
    || /^#\/projects\/\d+$/.test(hash) || hash.startsWith('#/r/');
  // Nor for a guest who has done nothing yet: a camera on a first screen asked "why?" of a
  // parent. Me offers the same in words.
  const me = currentUser();
  if (fab) fab.classList.toggle('hidden', !canLog || !me || unchosen(me));
  updateBalance(me);
}

function errorCard(e) {
  const card = el('<div class="card stack center"></div>');
  card.append(el(`<p>${errMessage(e)}</p>`));
  const back = el('<button class="act">Back home</button>');
  back.onclick = () => { location.hash = '#/'; };
  card.append(back);
  return card;
}

// Views are SERIALIZED. Every view fetches first and mounts second, so two
// overlapping renders race to paint: tap a project card and then a nav tab, and
// the card's slower page can land on top of the tab you actually chose. Queueing
// the view calls means the newest render always mounts last. (Correcting it
// afterwards instead — re-rendering when the hash moved — is worse: it wipes a
// form the user has already typed into.) Nothing ever awaits render(), so the
// queue cannot deadlock; a rejected render still passes the baton on.
let queue = Promise.resolve();
// Has any route painted yet? Boot uses this: on a slow connection a hashchange
// (or a deep link) can render BEFORE the guest mint finishes, and boot's own
// render() would then wipe a form the user has already started typing into.
let hasRendered = false;

async function runView(view, groups) {
  try {
    await view(...groups);
  } catch (e) {
    if (e && e.sessionExpired) { location.hash = '#/login'; return; } // dead session mid-load
    mount(errorCard(e));
  }
}

export function render() {
  // A newer build waits for the next screen (rule 1, below): this render replaces
  // the screen anyway, so the new build draws it instead.
  if (stale()) return reload();
  listen();
  const hash = location.hash || '#/';
  hasRendered = true;
  const match = routes.find(([re]) => re.test(hash));
  if (!match) { location.hash = '#/'; return queue; }
  const [re, view, kind] = match;
  const me = currentUser();
  if (kind === AUTH) {
    // The convert screen: a real (non-guest) account is already saved -> home.
    // A guest stays put (do NOT redirect a guest away from convert).
    if (getToken() && me && me.is_guest === false) { location.hash = '#/'; return queue; }
  } else if (!getToken()) {
    // No token YET. On a first run the guest mint is usually still in flight —
    // a scanned QR opens the app and the deep link can beat it — so WAIT for the
    // session instead of bouncing to the convert screen. Being asked to sign up
    // because the network was slow is the exact friction guests exist to remove.
    window.scrollTo(0, 0);
    updateChrome(hash);
    const groups = hash.match(re).slice(1);
    const gated = async () => {
      await ensureSession();
      if (getToken()) return runView(view, groups);
      stashReturn(hash); location.hash = '#/login';  // genuinely offline
    };
    queue = queue.then(gated, gated);
    return queue;
  }
  // The chrome is synchronous, so it moves with the tap rather than waiting in
  // the queue behind a slow fetch.
  window.scrollTo(0, 0);
  updateChrome(hash);
  const groups = hash.match(re).slice(1);
  queue = queue.then(() => runView(view, groups), () => runView(view, groups));
  return queue;
}

// re-run the current route (in-place refresh after a mutation)
export function refresh() { return render(); }

// Auto-reload an open tab when a new build is deployed, so it never runs stale
// code. The page's stream says the build each time it connects (a deploy restarts the
// server, so every open page reconnects to the new one). Two safety rules:
// 1. NEVER reload while the user has typed into a form (a reload would wipe it);
//    reload at the next screen instead (render), or the next connect.
// 2. Purge SW caches before reloading so the reload fetches the NEW bundle,
//    never the old cached shell (belt-and-braces with the network-first SW).
let BUILD = null;    // the build this page loaded with
let latest = null;   // the build the server last said
// Typing: a field's value other than what it came with (addForm sets both). Not a switch or a
// choice, whose value is 'on' whatever it says (Me's Dark mode), and which a reload does not lose.
function formIsDirty() {
  return [...document.querySelectorAll('#view input:not([type=checkbox]):not([type=radio]), #view textarea')]
    .some((i) => i.value !== '' && i.value !== i.defaultValue);
}
const stale = () => BUILD !== null && latest !== null && latest !== BUILD;
async function reload() {
  if ('caches' in window) {
    try { const ks = await caches.keys(); await Promise.all(ks.map((k) => caches.delete(k))); } catch { /* ignore */ }
  }
  location.reload();
}
function sawBuild(version) {
  if (BUILD === null) BUILD = version;
  latest = version;
  if (stale() && !formIsDirty()) reload();
}

// The page's stream (GET /me/stream, G7): the build on connect, and the bell's count on
// connect and each time it changes for me. No timer asks for either. watch() holds it
// only while the page is seen. One per session: a new token (signing out, signing in)
// closes the old session's and opens its own.
let stream = null;
function listen() {
  const token = getToken();
  if (stream && stream.token === token) return;
  if (stream) stream.stop();
  stream = token && {
    token,
    stop: watch('/me/stream', (name, data) => {
      if (name === 'version') { sawBuild(data); backOnline(); }
      else if (name === 'unread') paintBell(data);
    }),
  };
}

// Back online, the browser's `online` or the page's stream connecting again (its first word is
// the build): a screen that said it was offline, wherever its view put the words (errMessage, the
// one place they are), loads again by itself. Never over typing (formIsDirty), as a new build.
function backOnline() {
  if (document.getElementById('view').textContent.includes(errMessage({ offline: true })) && !formIsDirty()) render();
}
window.addEventListener('online', backOnline);

window.addEventListener('hashchange', render);
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

(async () => {
  // Record the build we loaded with now: a tab opened hidden has no stream until seen.
  try {
    const r = await fetch('/api/version', { cache: 'no-store' });
    const { version } = r.ok ? await r.json() : {};
    if (BUILD === null && version) BUILD = version;
  } catch { /* offline: the stream's first word is it */ }
  // Guarantee a session BEFORE the first render so the app is always signed in.
  // A first visit is no different from any other: the bare address opens Home,
  // the one feed, which asks for no location; a link opens what it names.
  await ensureSession();
  listen();
  if (!location.hash) {
    location.hash = '#/';
  } else if (!hasRendered) {
    // Only if nothing painted while the session was being minted — re-rendering
    // over a screen the user is already using would throw away their typing.
    render();
  }
})();
