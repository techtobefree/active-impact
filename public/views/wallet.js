// Wallet: balance hero, tip form, ledger, and what I have claimed.
import { api, currentUser } from '../api.js';
import {
  el, esc, mount, addForm, statusPill, emptyState, spinner,
  toast, toastErr, fmtDateTime, fmtDuration, TOKEN_RULE, keptThere,
} from '../ui.js';
import { refresh, refreshMe } from '../app.js';
import { nameFirst } from '../name.js';
import { blockButton } from './social.js';

// What a ledger row's kind is called on screen: what happened, in plain words.
// ('spend' is only in rows from before T12; it reads as what it was.)
const KIND_WORDS = { earn: 'Earned', tip: 'Tip', burn: 'Spent', spend: 'Spent' };

// A small kind chip for a ledger row, colored like a pill.
function kindChip(kind) {
  const cls = kind === 'earn' ? 'green' : kind === 'tip' ? 'amber' : 'muted';
  return `<span class="pill ${cls}">${esc(KIND_WORDS[kind] || kind)}</span>`;
}

// Where a row's tokens came from or went: the event they were earned at, the
// person a tip went to or came from, the item they were spent or tipped on. A
// burn has no person at all: the tokens went out of existence, so the row names
// the item rather than an innocent bystander as the recipient.
function whatFor(e) {
  const inbound = e.direction === 'in';
  const parts = [];
  if (e.event) parts.push(`at <a href="#/events/${esc(e.event.id)}">${esc(e.event.project_title)}</a>`);
  else if (e.kind === 'earn') parts.push('for service');
  if (e.counterparty) {
    parts.push(`${inbound ? 'from' : 'to'} <a href="#/u/${esc(e.counterparty.id)}">${esc(e.counterparty.display_name)}</a>`);
  }
  if (e.item) parts.push(`${e.kind === 'tip' ? 'for' : 'on'} <a href="#/catalog/${esc(e.item.id)}">${esc(e.item.title)}</a>`);
  return parts.join(' ');
}

// One ledger row: direction arrow + amount, what happened and where, the time
// served for an earning, note, time, and under a note from someone who does not
// follow me, the way to stop them.
function ledgerRow(e) {
  const inbound = e.direction === 'in';
  const served = e.minutes != null ? `<div class="muted small">${esc(fmtDuration(e.minutes))} of service</div>` : '';
  const note = e.note ? `<div class="muted small">${esc(e.note)}</div>` : '';
  const amtColor = inbound ? 'var(--green)' : 'var(--red)';
  const row = el(`<div class="card row" style="align-items:flex-start">
    <div class="grow">
      <div class="row wrap" style="gap:.4rem">${kindChip(e.kind)}<span>${whatFor(e)}</span></div>
      ${served}
      ${note}
      <div class="muted small">${esc(fmtDateTime(e.created_at))}</div>
    </div>
    <div style="font-weight:700;white-space:nowrap;color:${amtColor}">${inbound ? '▲ +' : '▼ −'}${esc(e.amount)} 🪙</div>
  </div>`);
  if (e.sender_blocked != null) {
    const who = { ...e.counterparty, is_blocked: e.sender_blocked };
    row.querySelector('.grow').append(blockButton(who,
      `Block ${who.display_name}? They can no longer tip or invite you, or see what you do.`, refresh));
  }
  return row;
}

// Something I claimed (claimant view), or with `who` somebody's claim on one of my offers
// (incomingRow). Settled on arrival, so there is nothing to chase and nothing to cancel:
// the row is a receipt (T11).
function myClaimRow(c, who = '') {
  const item = c.item || {};
  return el(`<div class="card row" style="align-items:flex-start">
    <div class="grow">
      <div><a href="#/catalog/${esc(item.id)}">${esc(item.title || 'Item')}</a></div>
      <div class="muted small">${who ? who + ' · ' : ''}${c.price_tokens === 0 ? 'free' : esc(c.price_tokens) + ' 🪙 spent'}${c.decided_at ? ' · ' + esc(fmtDateTime(c.decided_at)) : ''}</div>
    </div>
    ${c.status === 'redeemed' ? '' : `<div class="stack center" style="gap:.4rem">${statusPill(c.status)}</div>`}
  </div>`);
}

// Somebody claiming one of my own offers (poster view). No buttons: I cannot
// refuse a claim on a listing I have not withdrawn (T6), and the tokens are
// already gone rather than owed to me (T4).
function incomingRow(c) {
  const claimant = c.claimant;
  return myClaimRow(c, claimant
    ? `<a href="#/u/${esc(claimant.id)}">${esc(claimant.display_name)}</a>`
    : '<span class="muted">someone</span>');
}

function label(text) { return el(`<div class="section-label">${esc(text)}</div>`); }

export async function walletView() {
  mount(spinner());

  const me = (await refreshMe()) || currentUser();
  const balance = (me && me.balance != null) ? me.balance : 0;

  let ledger = [], mine = [], incoming = [];
  try {
    [ledger, mine, incoming] = await Promise.all([
      api('/tokens/ledger'),
      api('/claims?role=claimant'),
      api('/claims?role=poster'),
    ]);
  } catch (e) {
    if (e && e.detail === 'unauthorized') throw e; // app.js already redirected
    // Offline: the screen says so (app.js, errorCard), not an empty ledger it does not know.
    if (e && e.offline) throw e;
    toastErr(e);
  }

  // ---- balance hero ----
  const hero = el(`<section class="card center stack">
    <div class="section-label" style="margin-top:0">Your balance</div>
    <div style="font-size:2.6rem;font-weight:800;color:var(--green);line-height:1">🪙 ${esc(balance)}</div>
    <p class="muted small">An impact token is a token of appreciation: you earn 1 for each hour of service. It is not money. Spend tokens in the catalog, or tip them to someone.</p>
  </section>`);

  // ---- give tokens ----
  // How tokens are given, each a tap away: to someone who registered a need, in the Catalog
  // (whoever does not need theirs gives them to those who do), and to a person, from their
  // page. The email box stays, for people who know each other's.
  const give = el(`<section class="card stack">
    <h2 style="margin:0">Give tokens</h2>
    <p class="muted small">Don't need yours? Give them to someone who registered a need.</p>
    <a class="act primary block" href="#/catalog/needs">🙏 Needs in the Catalog</a>
    <p class="muted small">To tip a person, tap their name anywhere in the app, then Tip tokens on their page.</p>
  </section>`);
  const tipForm = addForm({
    title: 'Tip by email',
    submit: 'Tip 🪙',
    fields: [
      { name: 'to_email', label: 'To (email)', required: true, placeholder: 'their email', hint: 'For someone whose email you know.',
        attrs: { autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false', inputmode: 'email' },
        transform: (v) => v.toLowerCase().replace(/\s+/g, '') },
      { name: 'amount', label: 'Amount', type: 'number', required: true, min: 1, step: 1, placeholder: '1' },
      { name: 'note', label: 'Note (optional)', placeholder: 'thanks for the help!' },
    ],
    onSubmit: async (body) => {
      // Errors propagate to addForm, which attributes them to the exact field
      // (unknown user -> To, insufficient balance -> Amount).
      if (!(await nameFirst())) return false;   // their wallet says who tipped
      await api('/tokens/tip', { body });
      toast(`Tipped ${body.amount} 🪙`);
      await refreshMe();
      refresh();
    },
  });

  // ---- ledger ---- empty, to a guest: where a guest's tokens from another device are (keptThere).
  const ledgerNodes = ledger.length
    ? ledger.map(ledgerRow)
    : [emptyState('Nothing in your ledger yet. Volunteer an hour to earn your first token.'), keptThere()];

  // ---- what I claimed (claimant) ----
  const mineNodes = mine.length
    ? mine.map((c) => myClaimRow(c))
    : [emptyState('You haven’t claimed anything yet.')];

  // ---- what people claimed from me (poster) ----
  const incomingNodes = incoming.length
    ? incoming.map(incomingRow)
    : [emptyState('Nobody has claimed one of your offers yet.')];

  const root = el('<div class="stack"></div>');
  root.append(
    hero,
    give,
    tipForm,
    label('Ledger'),
    ...(ledger.some((e) => e.minutes != null) ? [el(`<div class="muted small">${esc(TOKEN_RULE)}</div>`)] : []),
    ...ledgerNodes,
    label('What I claimed'),
    ...mineNodes,
    label('Claimed from my offers'),
    ...incomingNodes,
  );
  mount(root);
}
