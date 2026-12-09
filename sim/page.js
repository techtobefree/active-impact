// Runs in every page a person opens, before the app (an init script). It draws the screen as
// compact text for `look` (sim/README.md): visible words in reading order, each control on its own
// line with a short ref. Ported from Lit's sim/page.js (itself TK Homes'), cut to this app.
(() => {
  if (window.__sim) return;

  // What the person copies (Share copies the link where the browser can't share it), so they can
  // paste it into a text.
  const clip = navigator.clipboard;
  if (clip && clip.writeText) {
    const write = clip.writeText.bind(clip);
    clip.writeText = (t) => { window.__simCopied?.(String(t)); return write(t).catch(() => {}); };
  }

  // Printing (the lead screen's Print sign, a record): the world takes the page as it prints, and
  // a sign printed is up from then on (sim/people.py). Chrome here prints nothing.
  window.print = () => { window.__simPrint?.(); };

  // Their phone as it is (sim/people.py): an iPhone's Safari has no Web Push and no Notification
  // at all; added to the Home Screen it opens standalone, and has both.
  const phone = window.__simPhone || {};

  // A phone's Share opens its share sheet (sim/people.py: a pop-up of the title and the link, to
  // text or copy), as Safari's and Android's Chrome do; Chrome on Linux, a desktop's here, has none.
  if (phone.device === 'iphone' || phone.device === 'android') {
    navigator.share = async (data = {}) => {
      const shared = await window.__simShare({ title: String(data.title || ''), text: String(data.text || ''), url: String(data.url || '') });
      if (!shared) throw new DOMException('Share canceled', 'AbortError');
    };
    navigator.canShare = (data) => !!data && ['title', 'text', 'url'].some((k) => data[k]);
  }
  if (phone.device === 'iphone' && !phone.installed) {
    delete window.PushManager;
    delete window.Notification;
    // a secure page's only: a new tab's first blank page has none
    if (window.ServiceWorkerRegistration) delete ServiceWorkerRegistration.prototype.pushManager;
  }
  if (phone.installed) {
    const media = window.matchMedia.bind(window);
    window.matchMedia = (q) => (/display-mode/.test(q)
      ? { matches: /standalone/.test(q), media: q, onchange: null, addListener() {}, removeListener() {},
        addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false }
      : media(q));
    Object.defineProperty(Navigator.prototype, 'standalone', { get: () => true, configurable: true });
  }

  // Notifications: the browser asks once (a pop-up they answer) and keeps the answer; a push
  // subscription is an endpoint of the world's push service (sim/push.py), its keys the world's.
  if (window.Notification) {
    const state = () => {
      const yes = (window.__simAllowed || {}).notifications;
      return yes === true ? 'granted' : yes === false ? 'denied' : 'default';
    };
    Object.defineProperty(Notification, 'permission', { get: state, configurable: true });
    Notification.requestPermission = async (done) => {
      if (state() === 'default') (window.__simAllowed ||= {}).notifications = await window.__simAsk('notifications');
      done?.(state());
      return state();
    };
  }
  if (window.PushManager) {
    const b64 = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    const bytes = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
    const subscription = (s) => s && {
      endpoint: s.endpoint,
      expirationTime: null,
      options: { userVisibleOnly: true, applicationServerKey: bytes(s.server).buffer },
      getKey: (name) => bytes(name === 'p256dh' ? s.p256dh : s.auth).buffer,
      toJSON: () => ({ endpoint: s.endpoint, expirationTime: null, keys: { p256dh: s.p256dh, auth: s.auth } }),
      unsubscribe: () => window.__simUnsubscribe(),
    };
    PushManager.prototype.subscribe = async function subscribe(options = {}) {
      if (Notification.permission !== 'granted') throw new DOMException('Registration failed - permission denied', 'NotAllowedError');
      const key = options.applicationServerKey;
      const raw = typeof key === 'string' ? key
        : b64(key instanceof ArrayBuffer ? new Uint8Array(key) : new Uint8Array(key.buffer, key.byteOffset, key.byteLength));
      return subscription(await window.__simSubscribe(raw));
    };
    PushManager.prototype.getSubscription = async function getSubscription() {
      return subscription(await window.__simSubscription());
    };
    PushManager.prototype.permissionState = async function permissionState() {
      return Notification.permission === 'default' ? 'prompt' : Notification.permission;
    };
  }

  // Where the person is: the browser asks them once (sim/people.py, a pop-up they answer), then
  // gives the position of the place the world says they are at.
  const geo = navigator.geolocation;
  if (geo) {
    const fail = (err, code, message) => err && err({ code, message, PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 });
    const locate = (ok, err) => {
      window.__simAsk('location').then((yes) => {
        if (!yes) return fail(err, 1, 'User denied Geolocation');
        return window.__simWhere().then((at) => (at
          ? ok({ coords: { latitude: at.lat, longitude: at.lon, accuracy: 12, altitude: null, altitudeAccuracy: null, heading: null, speed: null }, timestamp: Date.now() })
          : fail(err, 2, 'Position unavailable')));
      });
    };
    geo.getCurrentPosition = locate;
    geo.watchPosition = (ok, err) => { locate(ok, err); return 1; };
    geo.clearWatch = () => {};
  }

  // The phone's camera: asked for once, then it shows what the world has it pointed at (sim scan:
  // another person's screen, a printed sign), else the room, a grey blur.
  const camera = { shot: null, streams: [] };
  const media = navigator.mediaDevices;
  if (media && media.getUserMedia) {
    const real = media.getUserMedia.bind(media);
    const view = document.createElement('canvas');
    view.width = 720; view.height = 1280;
    const paint = () => {
      const g = view.getContext('2d');
      g.fillStyle = '#8a8a86'; g.fillRect(0, 0, view.width, view.height);
      const im = camera.shot;
      if (im && im.complete && im.naturalWidth) {
        const k = Math.min(view.width / im.naturalWidth, view.height / im.naturalHeight);
        const w = im.naturalWidth * k, h = im.naturalHeight * k;
        g.drawImage(im, (view.width - w) / 2, (view.height - h) / 2, w, h);
      }
    };
    setInterval(() => { if (camera.streams.some((s) => s.active)) paint(); }, 100);
    media.getUserMedia = async (want) => {
      if (!want || !want.video) return real(want);
      if (!(await window.__simAsk('camera'))) throw new DOMException('Permission denied', 'NotAllowedError');
      camera.shot = null;   // opened afresh, it shows the room until it is pointed at something
      paint();
      const stream = view.captureStream(15);
      camera.streams.push(stream);
      return stream;
    };
  }

  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const cut = (s, n) => (s.length > n ? `${s.slice(0, n - 3)}...` : s);
  const quote = (s) => `"${s.replace(/"/g, "'")}"`;

  // The browser's own bubble on a form it won't send ("Please fill out this field."): not part of
  // the page, but a person sees it for a few seconds over the first field that is wrong.
  const flashes = [];
  let lastInvalid = 0;
  document.addEventListener('invalid', (e) => {
    if (performance.now() - lastInvalid < 100) return;
    lastInvalid = performance.now();
    flashes.push(`${labelOf(e.target) || 'a field'}: ${e.target.validationMessage}`);
  }, true);

  // What set this page going to another (an action's line waits for it to load, sim/people.py):
  // a form sent, unless the page's own script sends it, or a page its script or a link opens.
  const doc = Math.random().toString(36).slice(2), going = [];
  document.addEventListener('submit', (e) => going.push(e), true);
  window.navigation?.addEventListener('navigate', (e) => {
    if (!e.destination.sameDocument && !e.downloadRequest) going.push(null);
  });

  const seen = (el) => !el.closest('[aria-hidden=true],[inert]')
    && !(el.checkVisibility && !el.checkVisibility({ opacityProperty: true, visibilityProperty: true }));
  const shown = (el) => { if (!seen(el)) return false; const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const NATIVE = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=tab],[role=checkbox],[role=switch],[role=radio]';
  // A label stands for what it labels when that is hidden: a day's box drawn as its label ("Mo").
  // The first a person sees of its labels, so the one control reads once, as a screen reader has
  // it: Me's Dark mode is labelled by its words and by the switch drawn around it.
  const stands = (el) => el.tagName === 'LABEL' && el.control && !shown(el.control)
    && [...el.control.labels].find(shown) === el;
  const isControl = (el) => (el.matches(NATIVE) && !(el.type === 'hidden')) || stands(el);
  const SKIP = new Set(['SCRIPT', 'STYLE', 'TEMPLATE', 'NOSCRIPT', 'HEAD', 'svg']);
  const BLOCK = /^(block|flex|grid|list-item|table|table-row|table-caption|flow-root)$/;

  // A photo of the world's set (sim/photos), known by its colors in a 4 by 4 grid, as the app
  // shrinks and re-encodes it; anything else is an image, by its alt.
  const signature = (im) => {
    const c = document.createElement('canvas');
    c.width = c.height = 4;
    const g = c.getContext('2d');
    g.imageSmoothingQuality = 'high';
    g.drawImage(im, 0, 0, 4, 4);
    return [...g.getImageData(0, 0, 4, 4).data].filter((_, i) => i % 4 !== 3);
  };
  const known = new WeakMap();
  const photoOf = (im) => {
    const set = window.__simPhotos || [];
    if (!set.length || !im.complete || !im.naturalWidth) return null;
    const was = known.get(im);
    if (was && was.src === im.currentSrc) return was.shows;
    let shows = null;
    try {
      const sig = signature(im);
      let best = Infinity;
      for (const p of set) {
        const d = sig.reduce((t, v, i) => t + Math.abs(v - p.sig[i]), 0) / sig.length;
        if (d < best) { best = d; shows = d < 24 ? p.shows : null; }
      }
    } catch { shows = null; }   // an image from elsewhere: not readable, so not one of ours
    known.set(im, { src: im.currentSrc, shows });
    return shows;
  };
  const imageText = (im) => {
    const shows = photoOf(im);
    return shows ? `[photo: ${shows}]` : `[image${im.alt ? ` ${quote(im.alt)}` : ''}]`;
  };

  // A control's own words, leaving out the controls inside it.
  const ownText = (el) => {
    let out = '';
    const walk = (n) => {
      if (n.nodeType === 3) { out += n.data; return; }
      if (n.nodeType !== 1 || SKIP.has(n.tagName) || (n !== el && isControl(n)) || !shown(n)) return;
      if (n.tagName === 'IMG') { const t = photoOf(n) ? imageText(n) : n.alt; if (t) out += ` ${t} `; }
      out += ' '; n.childNodes.forEach(walk); out += ' ';
    };
    el.childNodes.forEach(walk);
    return clean(out);
  };
  const labelOf = (el) => clean(el.getAttribute('aria-label'))
    || clean([...(el.labels || [])].map((l) => ownText(l)).join(' '))
    || clean(el.getAttribute('placeholder')) || clean(el.getAttribute('title'));

  // A date or time box is a picker a person sets, and reads what it holds as a person does, never
  // its value's format (sim/people.py picked() takes their words).
  const PICKERS = { 'datetime-local': 'date and time picker', date: 'date picker', time: 'time picker' };
  const picked = (el) => {
    const [day, at] = el.type === 'time' ? ['2000-01-01', el.value] : el.value.split('T');
    const o = el.type === 'time' ? {} : { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' };
    if (el.type !== 'date') Object.assign(o, { hour: 'numeric', minute: '2-digit' });
    return new Date(`${day}T${at || '00:00'}`).toLocaleString('en-US', o);
  };

  const describe = (shownEl) => {
    const el = stands(shownEl) ? shownEl.control : shownEl;
    const tag = el.tagName, type = (el.getAttribute('type') || '').toLowerCase(), role = el.getAttribute('role');
    let kind = '', name = '';
    const extra = [];
    if (tag === 'INPUT' && ['checkbox', 'radio'].includes(type)) { kind = type; name = labelOf(el); extra.push(el.checked ? 'checked' : 'unchecked'); }
    else if (tag === 'INPUT' && ['button', 'submit', 'reset'].includes(type)) { kind = 'button'; name = el.value; }
    else if (tag === 'INPUT' || tag === 'TEXTAREA') {
      kind = PICKERS[type] || (['password', 'file'].includes(type) ? type : 'textbox');
      name = labelOf(el);
      if (type === 'file') extra.push(el.files && el.files.length ? 'a photo picked' : 'empty');  // its value is the browser's own path
      else if (el.value && PICKERS[type]) extra.push(`= ${quote(picked(el))}`);
      else if (el.value) extra.push(type === 'password' ? `${el.value.length} characters typed` : `= ${quote(cut(clean(el.value), 120))}`);
      else {   // empty, with the grey placeholder a person sees in it
        const ph = el.matches(':placeholder-shown') ? clean(el.getAttribute('placeholder')) : '';
        extra.push(ph && ph !== name ? `empty, placeholder ${quote(ph)}` : 'empty');
      }
      if (el.readOnly) extra.push('read-only');
    } else if (tag === 'SELECT') {
      kind = 'select'; name = labelOf(el);
      const sel = el.selectedOptions[0];
      if (sel) extra.push(`= ${quote(clean(sel.text))}`);
      extra.push(`${el.options.length} options: ${[...el.options].slice(0, 15).map((o) => clean(o.text)).join(' | ')}${el.options.length > 15 ? ' | ...' : ''}`);
    } else {
      kind = tag === 'A' || role === 'link' ? 'link' : tag === 'BUTTON' || role === 'button' ? 'button' : tag === 'SUMMARY' ? 'button' : role || '';
      name = clean(el.getAttribute('aria-label')) || ownText(el) || clean(el.getAttribute('title'));
      if (tag === 'SUMMARY') extra.push(el.parentElement.open ? 'open' : 'closed');
      if (role === 'checkbox' || role === 'switch') extra.push(el.getAttribute('aria-checked') === 'true' ? 'on' : 'off');
      const pressed = el.getAttribute('aria-pressed');  // a toggle: a tap grid's hour, filled or empty
      if (pressed) extra.push(pressed === 'true' ? 'on' : pressed === 'mixed' ? 'part on' : 'off');
    }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') extra.push('disabled');
    if (el.getAttribute('aria-current') && el.getAttribute('aria-current') !== 'false') extra.push('current');
    if (document.activeElement === el && el !== document.body) extra.push('focused');
    return { kind, name: cut(name, 140), extra };
  };

  // Shapes that move with no words in them: a spinner while a page loads.
  const moving = (el) => !clean(el.textContent) && [el, ...el.querySelectorAll('*')]
    .filter((x) => x.getAnimations().some((an) => an.playState === 'running')).length;

  // A line the page says that something worked (a status, or the app's toast: ui.js toast()),
  // each as a person's eye catches it once: what each says when last told (by an action's line,
  // or a look).
  const told = new WeakMap();
  const statuses = () => [...document.querySelectorAll('[role=status],#toast')]
    .filter((e) => shown(e) && clean(e.textContent)).map((e) => [e, clean(e.textContent)]);

  // The screen as text, and its controls in the order listed, each with the ref refFor gives it.
  function scan(refFor = () => '') {
    const lines = [], controls = [];
    let cur = '';
    const flush = () => { const t = clean(cur); if (t) lines.push(t); cur = ''; };
    const control = (el) => {
      const d = describe(el);
      controls.push({ el, ...d });
      flush();
      lines.push(`[${refFor(el, d)}] ${[d.kind, d.name ? quote(d.name) : '(no label)'].filter(Boolean).join(' ')}${d.extra.length ? ` (${d.extra.join(', ')})` : ''}`);
    };
    const inner = (n) => { for (const c of n.children) if (!SKIP.has(c.tagName)) { if (isControl(c)) { if (shown(c)) { control(c); inner(c); } } else if (seen(c)) inner(c); } };
    const walk = (n, struck) => {
      if (n.nodeType === 3) { if (n.data.trim()) cur += struck ? ` ~~${clean(n.data)}~~ ` : n.data; return; }
      if (n.nodeType !== 1 || SKIP.has(n.tagName)) return;
      const ctl = isControl(n);
      if (!(ctl ? shown(n) : seen(n))) return;
      const cs = getComputedStyle(n), block = BLOCK.test(cs.display) || n.tagName === 'BR';
      if (block) flush();
      if (ctl) { control(n); inner(n); return; }
      if (n.tagName === 'LABEL' && n.control) { inner(n); if (block) flush(); return; }   // its words name the field
      const shapes = block && moving(n), named = clean(n.getAttribute('aria-label'));
      if (shapes) { lines.push(`[animation: ${shapes} shape${shapes > 1 ? 's' : ''}${named ? ` ${quote(named)}` : ''}]`); return; }
      if (/^H[1-6]$/.test(n.tagName)) { lines.push(`# ${clean(n.innerText)}`); return; }
      if (n.tagName === 'IMG') { cur += ` ${imageText(n)} `; return; }
      n.childNodes.forEach((c) => walk(c, struck || /line-through/.test(cs.textDecorationLine)));
      if (block) flush();
    };
    // A layer over the whole screen (the app's scanner, a code held up, a dialog over the dimmed
    // page) is all a person sees.
    const cover = document.querySelector('dialog:modal') || [...document.body.children].reverse().find((e) => {
      if (getComputedStyle(e).position !== 'fixed' || !seen(e)) return false;
      const r = e.getBoundingClientRect();
      return r.width >= innerWidth * 0.9 && r.height >= innerHeight * 0.9;
    });
    walk(cover || document.body, false);
    flush();
    return { lines, controls };
  }

  // Each ref a look gave, with the control as it was shown: { el, kind, name }. A control keeps its
  // ref while it is the same element showing the same thing, or one put in its place showing the
  // same, the only one so on the page (a grid redrawn from the page a tap answered: a person sees
  // the same button); anything else takes the next number, which runs on across the person's pages
  // (sim/people.py keeps it).
  const refs = new Map(), refOf = new WeakMap(), byLook = new Map();  // kind and name: the last ref
  const looks = (c) => `${c.kind}\n${c.name}`;
  const once = (controls) => {
    const n = new Map();
    for (const c of controls) n.set(looks(c), (n.get(looks(c)) || 0) + 1);
    return (c) => n.get(looks(c)) === 1;
  };
  const inPlaceOf = (el, c, alone) => {  // the ref of the control el was put in place of, if any
    const ref = byLook.get(looks(c)), was = refs.get(ref);
    if (!alone(c) || refOf.get(el) || !was || was.el.isConnected) return null;
    was.el = el; refOf.set(el, ref);
    return ref;
  };
  let next = 1;
  window.__sim = {
    look(from = next) {
      next = Math.max(next, from);
      const alone = once(scan().controls);
      const { lines } = scan((el, d) => {
        const was = refs.get(refOf.get(el));
        if (was && was.kind === d.kind && was.name === d.name) return refOf.get(el);
        const kept = inPlaceOf(el, d, alone);
        if (kept) return kept;
        const ref = `e${next++}`;
        refs.set(ref, { el, kind: d.kind, name: d.name }); refOf.set(el, ref); byLook.set(looks(d), ref);
        return ref;
      });
      for (const [e, t] of statuses()) told.set(e, t);
      return [`page: ${location.pathname}${location.search}${location.hash}`, ...lines].join('\n');
    },
    // The status lines new since last told: what an action's line says the page now shows.
    said() {
      return statuses().filter(([e, t]) => told.get(e) !== t).map(([e, t]) => { told.set(e, t); return t; });
    },
    get next() { return next; },
    // A new turn: no screen seen yet.
    forget() { refs.clear(); byLook.clear(); next = 1; },
    // The screen as look reads it, with no refs given: what wait watches for a change.
    screen() { return [location.href, ...scan().lines].join('\n'); },
    flashes() { return flashes.splice(0); },
    // Before an action, this page and how often it has been set going; after it, whether it was.
    mark() { return [doc, going.length]; },
    state(n) { return [doc, document.readyState, going.slice(n).some((e) => !e?.defaultPrevented)]; },
    // A target is a ref a look gave (e7) or a control's name ("Sign in"); found holds it. A ref whose
    // control is not on the screen now as it was shown is `gone`: nothing is done.
    find(target) {
      if (/^e\d+$/.test(target)) {
        const was = refs.get(target), { controls } = scan(), alone = once(controls);
        let now = was && controls.find((c) => c.el === was.el);
        if (was && !now && byLook.get(looks(was)) === target) {
          now = controls.find((c) => looks(c) === looks(was) && inPlaceOf(c.el, c, alone));
        }
        if (!now || now.kind !== was.kind || now.name !== was.name) return { gone: true };
        this.found = was.el; return { ok: true };
      }
      const want = clean(target).toLowerCase(), { controls } = scan();
      // A name's words, an icon before them set aside ("👤 Me" is Me, not one of two for "Me")
      const words = (s) => s.toLowerCase().replace(/^[^\p{L}\p{N}]+/u, '');
      let hits = controls.filter((c) => c.name.toLowerCase() === want);
      if (!hits.length) hits = controls.filter((c) => words(c.name) === words(want));
      if (!hits.length) hits = controls.filter((c) => c.name.toLowerCase().includes(want));
      if (!hits.length) {  // no control so named: the words on screen, tapped where they are
        const words = [...document.querySelectorAll('body *')].filter((e) => !SKIP.has(e.tagName)
          && shown(e) && [...e.childNodes].some((n) => n.nodeType === 3 && clean(n.data).toLowerCase().includes(want)));
        if (words.length === 1) { this.found = words[0]; return { ok: true }; }
      }
      if (hits.length !== 1) return { error: hits.length ? `${hits.length} controls match ${quote(target)}: ${hits.map((c) => quote(c.name)).join(', ')}. Use a ref from look.` : `nothing on screen called ${quote(target)}. Look again.` };
      this.found = hits[0].el; return { ok: true };
    },
    found: null,
    // The camera (sim scan): pointed at a picture, a data URL; whether the app has it open.
    point(src) {
      const im = new Image();
      im.src = src;
      return im.decode().then(() => { camera.shot = im; });
    },
    cameraOpen() { return camera.streams.some((s) => s.active); },
    // A photo's colors (sim/people.py works out the world's set's with it).
    signature(src) {
      const im = new Image();
      im.src = src;
      return im.decode().then(() => signature(im));
    },
  };
})();
