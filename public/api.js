// API client + session storage. One fetch helper with centralized 401 handling.
const TOKEN_KEY = 'ai_token';
const USER_KEY = 'ai_user';
const RETURN_KEY = 'ai_return';

export function getToken() { return localStorage.getItem(TOKEN_KEY); }
export function currentUser() {
  try { return JSON.parse(localStorage.getItem(USER_KEY)); } catch { return null; }
}
export function setSession(token, user) {
  localStorage.setItem(TOKEN_KEY, token);
  if (user) localStorage.setItem(USER_KEY, JSON.stringify(user));
}
export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}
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
// EventSource cannot send the Bearer header. Calls onEvent(name) for each event
// the server sends (its keepalive comments are skipped). A dropped connection
// (a deploy, a phone's network) is opened again after 3 s, and the server's first
// event on connect catches the screen up; a 4xx (not allowed, no session) stops it.
export function watch(path, onEvent) {
  const ctl = new AbortController();
  (async () => {
    while (!ctl.signal.aborted) {
      try {
        const tok = getToken();
        const res = await fetch('/api' + path, {
          headers: tok ? { Authorization: 'Bearer ' + tok } : {}, signal: ctl.signal,
        });
        if (res.status >= 400 && res.status < 500) return;
        if (!res.ok) throw new Error(String(res.status));
        const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
        let buf = '';
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += value;
          let end;
          while ((end = buf.indexOf('\n\n')) >= 0) {
            const name = buf.slice(0, end).match(/^event: ?(.*)$/m);
            buf = buf.slice(end + 2);
            if (name) onEvent(name[1]);
          }
        }
      } catch { /* dropped, or stopped: the loop decides */ }
      if (!ctl.signal.aborted) await new Promise((r) => setTimeout(r, 3000));
    }
  })();
  return () => ctl.abort();
}
