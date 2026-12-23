// API client + session storage. One fetch helper with centralized 401 handling.
const TOKEN_KEY = 'ai_token';
const USER_KEY = 'ai_user';
const OUT_KEY = 'ai_signed_out';
const RETURN_KEY = 'ai_return';

export function getToken() { return localStorage.getItem(TOKEN_KEY); }
export function currentUser() {
  try { return JSON.parse(localStorage.getItem(USER_KEY)); } catch { return null; }
}
export function setSession(token, user) {
  localStorage.removeItem(OUT_KEY);
  localStorage.setItem(TOKEN_KEY, token);
  if (user) localStorage.setItem(USER_KEY, JSON.stringify(user));
}
export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}
// The server keeps the session in a cookie too, and gives it back to a page whose storage
// is empty. A sign-out that reached no server left that cookie: remembered here until the
// next session, so the next one asked for is a fresh one.
export function markSignedOut() { localStorage.setItem(OUT_KEY, '1'); }
export function signedOut() { return localStorage.getItem(OUT_KEY) !== null; }
export function stashReturn(hash) { sessionStorage.setItem(RETURN_KEY, hash || location.hash || '#/'); }
export function popReturn() {
  const r = sessionStorage.getItem(RETURN_KEY);
  sessionStorage.removeItem(RETURN_KEY);
  return r && r !== '#/login' && r !== '#/register' ? r : '#/';
}
export function peekReturn() { return sessionStorage.getItem(RETURN_KEY); }
// Signing out ENDS the previous journey: a return-to stashed by an expiry back
// then must not drag the next person who signs in on this device to that screen.
export function clearReturn() { sessionStorage.removeItem(RETURN_KEY); }

// api(path, {method, body}) -> parsed JSON (or null on 204).
// Throws {status, detail} on non-2xx, {offline:true} on network failure.
// A 401 clears the session, stashes the current route, and routes to #/login.
export async function api(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json' };
  const tok = getToken();
  if (tok) headers['Authorization'] = 'Bearer ' + tok;
  let res;
  try {
    res = await fetch('/api' + path, {
      method: opts.method || (opts.body ? 'POST' : 'GET'),
      headers: { ...headers, ...(opts.headers || {}) },
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw { offline: true, detail: 'offline' };
  }
  if (res.status === 401) {
    // Auth-challenge endpoints (convert / login) return 401 to mean "wrong
    // credentials", NOT "your session died" — even though a guest bearer token
    // rides along. Surface the server detail without nuking the guest session so
    // the user can simply retry the password.
    if (opts.authChallenge) {
      let detail = 'unauthorized';
      try { const d = await res.json(); if (d && d.detail) detail = d.detail; } catch { /* keep default */ }
      throw { status: 401, detail };
    }
    // A 401 WITH a bearer token = the session expired. Clear it and stash the
    // route, but DON'T navigate here: a submit-time expiry would wipe whatever
    // the user has typed. The error surfaces in place ("Your session expired"),
    // and the router's auth-gate redirects on the next navigation; view-load
    // failures are redirected by render()'s catch (sessionExpired flag).
    if (tok) {
      clearSession();
      stashReturn();
      throw { status: 401, detail: 'invalid_token', sessionExpired: true };
    }
    // No token = a form error (e.g. wrong password): surface the server's detail.
    let detail = 'unauthorized';
    try { const d = await res.json(); if (d && d.detail) detail = d.detail; } catch { /* keep default */ }
    throw { status: 401, detail };
  }
  if (res.status === 204) return null;
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('json') ? await res.json() : await res.text();
  if (!res.ok) throw { status: res.status, detail: (data && data.detail) || 'error' };
  return data;
}

// Fetch an authed binary (image) and return an object URL. Caller revokes it.
export async function apiBlobURL(path) {
  const tok = getToken();
  const res = await fetch('/api' + path, { headers: tok ? { Authorization: 'Bearer ' + tok } : {} });
  if (!res.ok) throw { status: res.status };
  return URL.createObjectURL(await res.blob());
}

// watch(path, onEvent) -> stop(): server-sent events, read over fetch because
// EventSource cannot send the Bearer header. Calls onEvent(name, data) for each event
// the server sends, its data parsed (its keepalive comments are skipped); the server's
// first event on connect catches the screen up. Only a page someone is looking at holds
// one: hidden, it is closed; seen again, it opens at once. One that drops or cannot open
// (a deploy, a phone's signal dying with no `online` event) is opened again after a
// random wait under 1 s, doubling with each failure to at most 10 s, and back to 1 s
// once the server speaks. A 4xx (not allowed, no session) stops it.
const RETRY_MS = 1000;
const RETRY_CAP_MS = 10_000;
export function watch(path, onEvent) {
  let ctl = null;
  let retry = null;
  let failures = 0;
  const close = () => {
    clearTimeout(retry); retry = null;
    if (ctl) { ctl.abort(); ctl = null; }
  };
  const open = async () => {
    close();
    if (document.hidden) return;
    const mine = ctl = new AbortController();
    try {
      const tok = getToken();
      const res = await fetch('/api' + path, {
        headers: tok ? { Authorization: 'Bearer ' + tok } : {}, signal: mine.signal,
      });
      if (res.status >= 400 && res.status < 500) { stop(); return; }
      if (!res.ok) throw new Error(String(res.status));
      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
      let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += value;
        let end;
        while ((end = buf.indexOf('\n\n')) >= 0) {
          const block = buf.slice(0, end);
          buf = buf.slice(end + 2);
          const name = block.match(/^event: ?(.*)$/m);
          if (!name) continue;
          const data = block.match(/^data: ?(.*)$/m);
          failures = 0;
          onEvent(name[1], data ? JSON.parse(data[1]) : null);
        }
      }
    } catch { /* dropped, cut off, or closed: below decides */ }
    if (ctl !== mine) return;   // closed (hidden, stopped): whoever closed it decides
    ctl = null;
    retry = setTimeout(open, Math.random() * Math.min(RETRY_CAP_MS, RETRY_MS * 2 ** failures++));
  };
  const seen = () => { if (document.hidden) close(); else if (!ctl) open(); };
  function stop() {
    document.removeEventListener('visibilitychange', seen);
    close();
  }
  document.addEventListener('visibilitychange', seen);
  open();
  return stop;
}
