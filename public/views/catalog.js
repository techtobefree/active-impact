// Catalog: offers|needs list, create (offer/need), detail with role-aware actions.
import { api, apiBlobURL, currentUser } from '../api.js';
import {
  el, esc, mount, clear, spinner, emptyState, statusPill, fmtDate, fmtDateTime, fmtAt,
  addForm, imagesStrip, toast, toastErr, errMessage, pressed, localDT, shareButton, keptHere,
  deviceWord, reportLine, seenBy,
} from '../ui.js';
import { refresh, refreshMe } from '../app.js';
import { phoneCard } from './social.js';
import { nameFirst } from '../name.js';

// ---- shared card bits -------------------------------------------------------

function coverEl(imageId) {
  const im = el('<img class="cover" alt="" />');
  apiBlobURL(`/images/${imageId}`).then((u) => { im.src = u; }).catch(() => {});
  return im;
}

// Price for an offer (🪙 N or "free"); a "need" badge otherwise.
function priceEl(item) {
  if (item.kind === 'offer') {
    const txt = item.price_tokens === 0 ? 'free' : `🪙 ${item.price_tokens}`;
    return el(`<span class="tokens">${esc(txt)}</span>`);
  }
  return el('<span class="pill amber">need</span>');
}

// How many are left to claim, as a neighbor reads it ("×6" said nothing).
function quantityTag(item) {
  return item.quantity != null ? el(`<span class="tag">${esc(`${item.quantity} left`)}</span>`) : null;
}

// Open until, for an offer its giver bound by a time: its time alone when it is today.
function untilText(item) {
  if (!item.open_until) return '';
  const today = fmtDate(new Date().toISOString());
  const at = fmtAt(item.open_until, today);
  return fmtDate(item.open_until) === today ? `${at} today` : at;
}

function posterLine(item) {
  const p = item.poster;
  if (!p) return null;
  return el(`<p class="small muted">by <a href="#/u/${esc(p.id)}">${esc(p.display_name)}</a></p>`);
}

// A list card: the whole card is the link (like projectCard). Cover, plain title,
// status pill, price/need + quantity, and the poster as PLAIN muted text (a nested
// <a> inside the card <a> is invalid and would break the link — the poster stays a
// real profile link only on the item DETAIL page). On the poster's own page, no "by".
export function listCardEl(item, { by = true } = {}) {
  const card = el(`<a class="card" href="#/catalog/${item.id}" style="display:block"></a>`);
  if (item.cover_image_id) card.append(coverEl(item.cover_image_id));
  const titleRow = el('<div class="row"></div>');
  titleRow.append(el(`<h3 class="grow">${esc(item.title)}</h3>`));
  titleRow.append(el(statusPill(item.status)));
  card.append(titleRow);
  const meta = el('<div class="row wrap"></div>');
  meta.append(priceEl(item));
  const q = quantityTag(item);
  if (q) meta.append(q);
  if (item.open_until && item.status === 'active') meta.append(el(`<span class="small muted">until ${esc(untilText(item))}</span>`));
  card.append(meta);
  if (by && item.poster) card.append(el(`<p class="small muted">by ${esc(item.poster.display_name)}</p>`));
  return card;
}

function inlineError(e) {
  const card = el('<div class="card stack center"></div>');
  card.append(el(`<p>${esc(errMessage(e))}</p>`));
  card.append(el('<a class="act" href="#/catalog">Back to catalog</a>'));
  return card;
}

// ---- list -------------------------------------------------------------------

// #/catalog opens on Offers, #/catalog/needs on Needs; a tab tapped says which in the address
// (replaced, not a new entry), so Back to the list finds the tab it left.
export async function listView(tab) {
  let kind = tab === 'needs' ? 'need' : 'offer';
  let query = '';

  const offerTab = el('<button class="act grow">Offers</button>');
  const needTab = el('<button class="act grow">Needs</button>');
  const tabs = el('<div class="row"></div>');
  tabs.append(offerTab, needTab);

  const search = el('<input class="grow" type="search" placeholder="Search…" aria-label="Search catalog" />');
  const post = el('<button class="act primary">＋ Post</button>');
  post.onclick = () => { location.hash = newHash(kind); };
  const controls = el('<div class="row"></div>');
  controls.append(search, post);

  const results = el('<div class="stack"></div>');

  // `bare`: the tab holds nothing at all, so a search misses whatever is typed (as Home's, projects.js).
  function renderResults(items, bare) {
    clear(results);
    if (!items.length) {
      results.append(emptyState(
        !bare ? 'Nothing matches your search.'
          : kind === 'offer' ? 'No offers yet. Post the first one.'
          : 'No needs yet. Post the first one.',
      ));
      return;
    }
    for (const it of items) results.append(listCardEl(it));
  }

  let loadSeq = 0;   // the newest tab or search owns the list, however late an older one answers

  async function load() {
    const mine = ++loadSeq;
    pressed(offerTab, kind === 'offer');
    pressed(needTab, kind === 'need');
    clear(results);
    results.append(spinner());
    try {
      // Server-side search: client filtering would only ever see the first page.
      const words = query.trim();
      const items = await api(`/catalog?kind=${kind}${words ? `&q=${encodeURIComponent(words)}` : ''}`);
      if (mine !== loadSeq) return;
      const bare = !items.length && (!words || !(await api(`/catalog?kind=${kind}`)).length);
      if (mine === loadSeq) renderResults(items, bare);
    } catch (e) {
      if (mine !== loadSeq) return;
      clear(results);
      results.append(emptyState(errMessage(e)));
      toastErr(e);
    }
  }

  let searchTimer;
  const show = (k) => {
    if (kind === k) return;
    kind = k;
    history.replaceState(history.state, '', k === 'need' ? '#/catalog/needs' : '#/catalog');
    load();
  };
  offerTab.onclick = () => show('offer');
  needTab.onclick = () => show('need');
  search.oninput = () => {
    query = search.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(load, 250);
  };

  const wrap = el('<div class="stack"></div>');
  wrap.append(tabs, controls, results);
  mount(wrap);
  await load();
}

// A person's open offers, on their page (#/u/:id): nothing when they have none.
export function offersSection(userId) {
  const wrap = el('<div class="stack"></div>');
  api(`/catalog?kind=offer&poster=${encodeURIComponent(userId)}`)
    .then((items) => {
      if (!items || !items.length || !wrap.isConnected) return;
      wrap.append(el('<div class="section-label">Offers</div>'));
      for (const it of items) wrap.append(listCardEl(it, { by: false }));
    })
    .catch(() => { /* a bonus on their page: never break it */ });
  return wrap;
}

// ---- create -----------------------------------------------------------------

// An offer's quantity is how many claims it takes (app/catalog.py: each claim takes one, and
// it closes at none left), not the trays or loaves it holds: said under the box.
function quantityField(more) {
  return {
    name: 'quantity', label: 'Quantity (optional)', type: 'number', min: 1, ...more,
    hint: 'How many times it can be claimed. Each claim takes one, and it closes when none are left. Blank: no limit.',
  };
}

// An offer's time bound, as quantity is its count: past it, it closes (catalog.close_ended).
function openUntilField(more) {
  return {
    name: 'open_until', label: 'Open until (optional)', type: 'datetime-local',
    hint: 'After this, nobody can claim it, as when you close it. Blank: open until you close it.',
    validate: (v) => (new Date(v).getTime() <= Date.now() ? 'That time has passed. Pick a later one, or leave it blank.' : null),
    ...more,
  };
}
// Sent as the instant it is; cleared, as none.
function openUntilBody(body) {
  if ('open_until' in body) body.open_until = body.open_until ? new Date(body.open_until).toISOString() : null;
}

// The form's address says which kind it is opened on, as the list's says its tab.
const newHash = (kind) => (kind === 'need' ? '#/catalog/new/need' : '#/catalog/new');

export async function newView(asked) {
  let kind = asked === 'need' ? 'need' : 'offer';

  const intro = el(`<div class="card stack">
    <h1>Post to the catalog</h1>
    <p class="muted">Share an offer others can claim, or a need others can support with tokens.</p>
  </div>`);

  const offerBtn = el('<button class="act grow">🎁 Offer</button>');
  const needBtn = el('<button class="act grow">🙏 Need</button>');
  const toggle = el('<div class="row"></div>');
  toggle.append(offerBtn, needBtn);

  const helper = el('<p class="muted small"></p>');
  // Tokens cannot shovel a walk: what needs hands is a service project (D8).
  const hands = el('<p class="small">Need people to come and help (snow, a move)? '
    + '<a href="#/projects/new">Post a service project</a> with a day and place, so they can say they\'re coming.</p>');
  const formBox = el('<div></div>');

  function buildForm() {
    pressed(offerBtn, kind === 'offer');
    pressed(needBtn, kind === 'need');
    hands.classList.toggle('hidden', kind !== 'need');
    // Before it is posted: who sees it, then how an offer is claimed or a need given to.
    helper.textContent = `${seenBy()} ` + (kind === 'offer'
      ? 'Free unless you set a price. A price in tokens keeps it for people who have served, or were given tokens by someone who did. '
        + 'Claiming is instant, and the tokens are used up, not paid to you.'
      : 'People give to it by tipping tokens on it, which come to you.');

    // Toggling offer/need rebuilds the form: what is typed is kept across it, as across screens.
    const fields = [
      {
        name: 'title', label: 'Title', required: true,
        placeholder: kind === 'offer' ? 'Homemade sourdough loaf' : 'Need groceries this week',
      },
      {
        name: 'description', label: 'Description', type: 'textarea', rows: 5,
        placeholder: kind === 'offer'
          ? 'When and where to pick it up, the day too: "back door, weekdays 6:30 to 7 pm". Any terms.'
          : 'What you need it for: "lunches for the kids until payday".',
      },
    ];
    if (kind === 'offer') {
      fields.push({ name: 'price_tokens', label: 'Price 🪙 (0 = free)', type: 'number', required: true, min: 0, value: 0 });
      fields.push(quantityField({ placeholder: 'e.g. 3' }));
      fields.push(openUntilField());
    }

    const form = addForm({
      fields,
      submit: 'Post',
      keep: 'catalog-post',   // one post being written, whichever address opened the form
      onSubmit: async (body) => {
        body.kind = kind;
        // Offers must carry price_tokens (0 allowed); needs must omit it.
        if (kind === 'need') delete body.price_tokens;
        openUntilBody(body);
        if (!(await nameFirst())) return false;
        const item = await api('/catalog', { body });
        location.hash = `#/catalog/${item.id}`;
      },
    });
    clear(formBox);
    formBox.append(form);
  }

  const choose = (k) => {
    if (kind === k) return;
    kind = k;
    history.replaceState(history.state, '', newHash(k));
    buildForm();
  };
  offerBtn.onclick = () => choose('offer');
  needBtn.onclick = () => choose('need');
  buildForm();

  const wrap = el('<div class="stack"></div>');
  wrap.append(intro, toggle, helper, hands, formBox);
  mount(wrap);
}

// ---- detail -----------------------------------------------------------------

export async function detailView(id) {
  mount(spinner());
  let detail;
  try {
    detail = await api(`/catalog/${id}`);
  } catch (e) {
    mount(inlineError(e));
    return;
  }

  const me = currentUser();
  const isPoster = !!(detail.poster && me && detail.poster.id === me.id);

  const wrap = el('<div class="stack"></div>');

  // Header card
  const head = el('<div class="card stack"></div>');
  if (detail.cover_image_id) head.append(coverEl(detail.cover_image_id));
  head.append(el(`<h1>${esc(detail.title)}</h1>`));
  const meta = el('<div class="row wrap"></div>');
  meta.append(priceEl(detail));
  const q = quantityTag(detail);
  if (q) meta.append(q);
  meta.append(el(statusPill(detail.status)));
  head.append(meta);
  if (detail.open_until && detail.status === 'active') head.append(el(`<p class="small" style="margin:0">Open until ${esc(untilText(detail))}</p>`));
  const pl = posterLine(detail);
  if (pl) head.append(pl);
  if (detail.description) {
    const desc = el('<p style="white-space:pre-wrap"></p>');
    desc.textContent = detail.description;
    head.append(desc);
  }
  head.append(imagesStrip('catalog_item', Number(id), detail.image_ids, { canEdit: isPoster, onChange: refresh, primaryId: detail.cover_image_id }));
  // Her first claimers are her own people: the shop's page, her church group, the neighbors.
  if (detail.status === 'active') head.append(shareButton(detail.title, location.origin + '/#/catalog/' + id, 'act block'));
  // A guest who posted it, told as it posts that only this phone can edit or close it (Rosa's
  // shop's tablet, then her phone at home).
  if (isPoster) head.append(keptHere('Only this phone or browser can edit or close this listing.'));
  wrap.append(head);

  if (isPoster) {
    // This phone, if it could buzz when someone claims this and does not yet.
    if (detail.kind === 'offer' && detail.status === 'active') {
      wrap.append(phoneCard({
        askOnly: true,
        offText: `Get a notification on this ${deviceWord()} when someone claims this, even when the app is closed.`,
      }));
    }
    // Who claimed this, and when. Nothing to act on: a claim is already settled
    // by the time it appears here (T11). Tokens only where some were spent.
    wrap.append(el('<div class="section-label">Claimed</div>'));
    if (detail.burned_tokens) {
      wrap.append(el(
        `<div class="card"><strong>${esc(detail.burned_tokens)} 🪙 spent here</strong>`
        + '<div class="small muted">Tokens people earned through service, spent here and used up.</div></div>'
      ));
    }
    const claimsBox = el('<div class="stack"></div>');
    wrap.append(claimsBox);

    // Manage: quick close, and the edit form closed behind Edit listing (editListing).
    wrap.append(el('<div class="section-label">Manage listing</div>'));
    if (detail.status === 'active') {
      const close = el('<button class="act block">Close listing</button>');
      close.onclick = async () => {
        if (!confirm('Close this listing? People can no longer claim it.')) return;
        try {
          await api(`/catalog/${id}`, { method: 'PATCH', body: { status: 'closed' } });
          toast('Listing closed');
          refresh();
        } catch (e) { toastErr(e); }
      };
      wrap.append(close);
    }
    wrap.append(editListing(id, detail));

    mount(wrap);
    fillClaims(claimsBox, id);
    return;
  }

  if (detail.kind === 'offer') {
    wrap.append(offerViewerCard(id, detail));
  } else {
    wrap.append(needTipCard(id, detail));
  }
  wrap.append(reportLine(detail.kind, `/#/catalog/${id}`, detail.title));
  mount(wrap);
}

// Edit listing, a button: tapped, the form in its place, with Cancel (as editEventControl,
// projects.js). The giver's page opens on who claimed it, not on a form.
function editListing(id, detail) {
  const wrap = el('<div></div>');
  const open = el('<button class="act ghost block">Edit listing</button>');
  open.onclick = () => {
    const form = buildEditForm(id, detail);
    const cancel = el('<button class="act ghost block">Cancel</button>');
    cancel.onclick = () => { form.forget(); refresh(); };
    wrap.replaceChildren(form, cancel);
  };
  wrap.append(open);
  return wrap;
}

function buildEditForm(id, detail) {
  const fields = [
    { name: 'title', label: 'Title', required: true, value: detail.title },
    { name: 'description', label: 'Description', type: 'textarea', rows: 5, value: detail.description || '', allowClear: true },
  ];
  if (detail.kind === 'offer') {
    fields.push({ name: 'price_tokens', label: 'Price 🪙 (0 = free)', type: 'number', required: true, min: 0, value: detail.price_tokens });
  }
  if (detail.quantity != null || detail.kind === 'offer') {
    fields.push(quantityField({ value: detail.quantity, allowClear: true }));   // blank: no limit
  }
  if (detail.kind === 'offer') {
    // A past time is the server's to refuse, and only where it would reopen the listing.
    fields.push(openUntilField({ value: localDT(detail.open_until), allowClear: true, validate: undefined }));
  }
  fields.push({
    name: 'status', label: 'Status', type: 'select', value: detail.status,
    options: [{ value: 'active', text: 'Active' }, { value: 'closed', text: 'Closed' }],
  });

  return addForm({
    title: 'Edit listing',
    fields,
    submit: 'Save changes',
    onSubmit: async (body) => {
      if (body.open_until === localDT(detail.open_until)) delete body.open_until;   // left as it was
      openUntilBody(body);
      await api(`/catalog/${id}`, { method: 'PATCH', body });
      toast('Listing updated');
      refresh();
    },
  });
}

async function fillClaims(box, itemId) {
  clear(box);
  box.append(spinner());
  try {
    const claims = await api('/claims?role=poster&status=redeemed');
    const mine = (claims || []).filter((c) => c.item_id === Number(itemId));
    clear(box);
    if (!mine.length) {
      box.append(el('<p class="muted small">Nobody has claimed this yet.</p>'));
      return;
    }
    for (const claim of mine) box.append(claimRow(claim));
  } catch (e) {
    clear(box);
    box.append(el(`<p class="muted small">${esc(errMessage(e))}</p>`));
  }
}

// A record, not a decision: who claimed it and when, and what it cost them when
// it cost anything. No buttons on purpose: the poster has nothing to approve (T6).
function claimRow(claim) {
  const row = el('<div class="card row wrap"></div>');
  const c = claim.claimant || {};
  const info = el('<div class="grow"></div>');
  info.append(el(`<div><a href="#/u/${esc(c.id)}">${esc(c.display_name)}</a></div>`));
  info.append(el(`<div class="small muted">${esc(
    claim.price_tokens > 0 ? `claimed this, ${claim.price_tokens} 🪙 spent` : 'claimed this'
  )}</div>`));
  row.append(info);
  row.append(el(`<div class="small muted">${esc(fmtDateTime(claim.decided_at || claim.created_at))}</div>`));
  return row;
}

function offerViewerCard(id, detail) {
  const card = el('<div class="card stack"></div>');
  const mc = detail.my_claim;
  const giver = (detail.poster && detail.poster.display_name) || 'The giver';

  // A claim is settled the moment it exists, so this says what happens next,
  // once, in plain words: token talk only when tokens were spent.
  if (mc && mc.status === 'redeemed') {
    card.append(el('<p><strong>It\'s yours to collect.</strong></p>'));
    card.append(el(`<p>${esc(giver)} has been told. Show this screen when you pick it up.</p>`));
    const when = fmtDate(mc.decided_at || mc.created_at);
    card.append(el(`<p class="small muted">${esc(
      mc.price_tokens > 0 ? `Claimed ${when}, ${mc.price_tokens} 🪙 spent` : `Claimed ${when}`,
    )}</p>`));
  } else if (mc) {
    // Pre-T11 history: a claim someone declined or the claimant called off.
    card.append(el(`<p class="muted small">Your last claim ${statusPill(mc.status)}</p>`));
  }

  if (detail.status !== 'active') {
    if (!mc) card.append(el('<p class="muted">This listing is closed.</p>'));
    return card;
  }

  const free = detail.price_tokens === 0;
  const again = mc && mc.status === 'redeemed';
  const price = free ? '' : ` for ${detail.price_tokens} 🪙`;
  const label = again ? `Claim another${price}` : `Claim${free ? ' (free)' : price}`;
  // Claimed already, a second is not what the screen asks of her next: one loaf of six, for six
  // families. Claim another stays, as plain as Share.
  const claim = el(`<button class="act${again ? '' : ' primary'} block">${esc(label)}</button>`);
  claim.onclick = async () => {
    if (!(await nameFirst())) return;
    // Free or priced, it is settled the moment it is made: ask first, and say under what name
    // the giver will see it (the one nameFirst just settled).
    const told = `${giver} will be told it's yours to collect, and will see you as ${currentUser().display_name}.`;
    const ask = free
      ? `Claim this for free?\n\n${told}`
      : `Claim this for ${detail.price_tokens} 🪙?\n\nThe tokens are spent straight away, and this cannot be undone. ${told}`;
    if (!confirm(ask)) return;
    claim.disabled = true;
    try {
      await api(`/catalog/${id}/claim`, { method: 'POST' });
      await refreshMe();        // the balance in the app bar just changed
      refresh();                // the card now says what happens next
    } catch (e) {
      if (e && e.detail === 'insufficient_balance') { claim.disabled = false; toast("You don't have enough tokens yet"); }
      else { toastErr(e); if (e && e.status === 409) refresh(); else claim.disabled = false; }
    }
  };
  card.append(claim);
  return card;
}

function needTipCard(id, detail) {
  const card = el('<div class="card stack"></div>');
  card.append(el('<h3>Tip tokens</h3>'));
  card.append(el('<p class="muted small">Support this need: tokens go straight to the poster.</p>'));

  const form = addForm({
    fields: [
      { name: 'amount', label: 'Amount 🪙', type: 'number', required: true, min: 1, placeholder: '5' },
      { name: 'note', label: 'Note (optional)', placeholder: 'Thanks for posting this!' },
    ],
    submit: 'Tip 🪙',
    onSubmit: async (body) => {
      body.to_user_id = detail.poster.id;
      body.catalog_item_id = Number(id);
      if (!(await nameFirst())) return false;   // their wallet says who tipped
      await api('/tokens/tip', { body });
      toast('Tokens tipped!');
      form.reset();
      await refreshMe();
    },
  });
  card.append(form);
  return card;
}
