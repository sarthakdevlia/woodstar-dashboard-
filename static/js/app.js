"use strict";

/* ================================================================
   WoodStar orders — the browser side.
   The server decides everything that matters (who may tick what, who
   sees money); this file draws the screens and mirrors the rules only
   to grey out buttons. Categories, steps and standard wording arrive
   with the page so they live in one place (jobs/catalog.py, stages.py).
================================================================= */
const BOOT = JSON.parse(document.getElementById('bootstrap').textContent);
const CATEGORIES = BOOT.categories, STAGES = BOOT.stages, SHOP = BOOT.shop, TEMPLATE_DEFAULTS = BOOT.templateDefaults;
const FIELD_LABEL = {brand:'Brand', thickness:'Thickness', size:'Size', pack:'Pack size', qty:'Quantity'};
const REFRESH_MS = 25000;                  // how often the page checks for other people's ticks

let ME = Object.assign({duties:[]}, BOOT.me);
let DB = {jobs:[], workers:[], roster:{}, sent:{}, templates:{}, whatsapp:null, chats:null, material:null, staff:null};
let loaded = false;

/* ================================================================
   Talking to the server
================================================================= */
const csrf = () => (document.cookie.match(/(?:^|; )csrftoken=([^;]+)/) || [])[1] || '';
async function api(method, path, body){
  let res;
  try {
    res = await fetch('/api/v1/' + path, {method, credentials:'same-origin',
      headers:{'Content-Type':'application/json', 'X-CSRFToken':csrf()}, body: body === undefined ? undefined : JSON.stringify(body)});
  } catch (e) { throw new Error('No connection. Check the internet and try again.'); }
  let data = null;
  try { data = await res.json(); } catch (e) {}
  // signed out, or the account was switched off: back to the sign-in page
  if (res.status === 401 || (res.status === 403 && data && /credentials/i.test(data.message || ''))) { location.href = '/login/?next=/'; throw new Error('Please sign in again.'); }
  if (!res.ok || !data || !data.success) {
    const err = new Error((data && data.message) || 'Something went wrong. Please try again.');
    err.errors = data && data.errors; throw err;
  }
  return data.data;
}
function firstError(err){
  const walk = v => typeof v === 'string' ? v : Array.isArray(v) ? v.map(walk).find(Boolean) : v && typeof v === 'object' ? Object.values(v).map(walk).find(Boolean) : '';
  return (err.errors && walk(err.errors)) || err.message;
}
function takeTeam(t){ DB.workers = t.workers; DB.owners = t.owners || []; DB.roster = t.roster; DB.sent = t.sent; DB.auto = t.auto; ME.duties = ME.is_owner ? STAGES.map(s => s.key) : (t.roster[ME.id] || []); }
function takeJob(j){ const i = DB.jobs.findIndex(x => x.no === j.no); if (i < 0) DB.jobs.unshift(j); else DB.jobs[i] = j; state.detail = j; }
async function refresh(quiet){
  try {
    const s = await api('GET', 'state/' + (state.all ? '?scope=all' : ''));
    ME = s.me; DB.jobs = s.jobs; DB.templates = s.templates; DB.whatsapp = s.whatsapp; DB.chats = s.chats; DB.material = s.material; takeTeam(s); loaded = true;
    // don't redraw under someone who is typing
    const typing = document.activeElement && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && document.activeElement.id !== 'q';
    readDraft();                                                       // keep what was typed on an order form before it repaints
    if (!quiet || (!typing && state.view !== 'chats')) render();          // the chat screen repaints itself, piece by piece
    else nav();
    if (quiet && state.view === 'job' && state.job) loadJob(state.job, true);   // someone else may have ticked: refresh its audit trail too
  } catch (e) { if (!quiet) toast(e.message, true); }
}

/* ================================================================
   Helpers
================================================================= */
const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cat = k => CATEGORIES.find(c => c.key === k);
const stage = k => STAGES.find(s => s.key === k);
const doneCount = j => STAGES.filter(s => j.stages[s.key]).length;
const nextStage = j => STAGES.find(s => !j.stages[s.key]);                       // the step it is waiting for
const statusOf = j => STAGES[Math.max(0, doneCount(j) - 1)];                     // the step it has reached
const rupees = n => '₹' + Number(n || 0).toLocaleString('en-IN');
const phoneFmt = p => p ? `+91 ${p.slice(0, 5)} ${p.slice(5)}` : '';
const dayLabel = d => new Date(d).toLocaleDateString('en-IN', {weekday:'long', day:'numeric', month:'long'});
const shortDate = iso => new Date(iso).toLocaleDateString('en-IN', {day:'numeric', month:'short'});
function when(iso){
  const d = new Date(iso), diff = (Date.now() - d) / 36e5;
  const t = d.toLocaleTimeString('en-IN', {hour:'numeric', minute:'2-digit'});
  if (diff < 24 && d.getDate() === new Date().getDate()) return `Today, ${t}`;
  if (diff < 48) return `Yesterday, ${t}`;
  return d.toLocaleDateString('en-IN', {day:'numeric', month:'short'}) + ', ' + t;
}
const itemsShort = j => j.items.map(i => `${i.cat === 'other' ? i.brand : cat(i.cat).label} ${i.thickness || i.size || i.pack || ''} × ${i.qty}`).join(', ');
const fieldLabel = (c, f) => (c.labels && c.labels[f]) || FIELD_LABEL[f];        // "Other" calls its two details Item and Size / details
function toast(msg, bad){ const t = $('#toast'); t.textContent = msg; t.className = 'show' + (bad ? ' bad' : ''); clearTimeout(t._h); t._h = setTimeout(() => t.className = '', 3600); }
const trackUrl = j => location.origin + j.track;
const fill = (text, values) => text.replace(/\{(\w+)\}/g, (m, k) => values[k] ?? m);

/* who is signed in, and what they may tick today */
const state = {view:'board', job:null, detail:null, q:'', all:false, draft:null, lastCat:'ply', tplLang:{work:'en', thanks:'en', update:'en', part:'en', birthday:'en', anniversary:'en'}, tplDraft:{}, deliver:null, dq:{}, matTab:'check', picked:{}, placed:null};
const isOwner = () => ME.is_owner;
const duties = id => DB.roster[id] || [];
const myDuties = () => ME.duties || [];
const onDuty = key => DB.workers.filter(w => duties(w.id).includes(key));
const waitingFor = keys => DB.jobs.filter(j => { const n = nextStage(j); return n && keys.includes(n.key); });
const wording = (key, lang) => (DB.templates[key] || TEMPLATE_DEFAULTS[key])[lang];

function customerMessage(j){
  const lang = j.lang === 'hi' ? 'hi' : 'en', st = statusOf(j);
  return fill(wording('update', lang), {name:j.customer.name, order:j.no, status:partSaid(j, lang === 'hi') || (lang === 'hi' ? st.labelHi : st.label), link:trackUrl(j), shop:SHOP.name});
}
/* An order going out in parts: some items handed over, the Delivered step not yet ticked. */
const canDeliver = () => isOwner() || myDuties().some(k => k === 'dispatch' || k === 'delivered');
const leftOf = i => i.qty - (i.delivered || 0);
const unitOf = i => i.unit || cat(i.cat).unit;                 // an "Other" item carries its own unit
const partOf = j => { const gone = j.items.reduce((n, i) => n + (i.delivered || 0), 0), all = j.items.reduce((n, i) => n + i.qty, 0);
  return gone && gone < all && !j.stages.delivered; };
function partSaid(j, hi){                                     // the same words the server sends (material.part_delivered)
  if (!partOf(j)) return '';
  const listed = parts => parts.slice(0, 5).join('; ') + (parts.length > 5 ? (hi ? ` और ${parts.length - 5} और` : ` and ${parts.length - 5} more`) : '');
  const onOrder = i => i.source === 'supplier' && !(i.purchase && i.purchase.status === 'received');
  const unit = unitOf;
  const gone = listed(j.items.filter(i => i.delivered).map(i => hi ? `${itemName(i)} — ${i.qty} में से ${i.delivered} ${unit(i)}` : `${itemName(i)} — ${i.delivered} of ${i.qty} ${unit(i)}`));
  const left = listed(j.items.filter(i => leftOf(i) > 0).map(i => `${itemName(i)} — ${leftOf(i)} ${unit(i)}` + (onOrder(i) ? (hi ? ' (ऑर्डर पर)' : ' (on order)') : '')));
  return hi ? `आंशिक डिलीवरी। अब तक पहुँचा: ${gone}। बाकी: ${left}` : `Partly delivered. Delivered so far: ${gone}. Still to come: ${left}`;
}
const partPill = j => partOf(j) ? '<span class="pill warn">Partly delivered</span>' : '';
const waCustomer = j => `https://wa.me/91${j.customer.phone}?text=${encodeURIComponent(customerMessage(j))}`;
/* The WhatsApp button on an order. With the shop's own number connected it sends the update
   from that number; until then it opens WhatsApp on this phone with the message written. */
const waReady = () => !!(DB.whatsapp && DB.whatsapp.ready);
const waButton = j => waReady()
  ? '<button class="btn btn--wa" data-wasend="update">Send update on WhatsApp</button>'
  : `<a class="btn btn--wa" href="${waCustomer(j)}" target="_blank" rel="noopener">Send update on WhatsApp</a>`;
function workMessage(w){
  const d = duties(w.id), hi = w.lang === 'hi';
  // one line each: a template blank cannot hold line breaks
  const duty = d.map(k => hi ? stage(k).dutyHi : stage(k).duty).join(hi ? ' और ' : ' and ') || (hi ? 'आज कोई काम नहीं दिया गया' : 'no duty set for today');
  const jobs = waitingFor(d.filter(k => k !== 'received')).map(j => `${j.no} ${j.customer.name}`).join('; ') || (hi ? 'अभी कोई नहीं' : 'none yet');
  return fill(wording('work', w.lang) || wording('work', 'en'), {name:w.name, date:new Date().toLocaleDateString(hi ? 'hi-IN' : 'en-IN', {day:'numeric', month:'long'}), duty, orders:jobs, shop:SHOP.name});
}

/* ================================================================
   Rules (mirrored from jobs/permissions.py — the server has the last word)
   - a worker ticks only the steps of the duty they were given today
   - steps go in order
   - only the owner un-ticks, changes duties, and sees money
================================================================= */
function can(j, key){
  const idx = STAGES.findIndex(s => s.key === key), st = STAGES[idx], done = !!j.stages[key];
  if (!myDuties().includes(key)) { const who = onDuty(key).map(w => w.name).join(' or '); return {ok:false, msg:`"${st.label}" is ${who ? who + "'s" : "nobody's"} duty today, not yours.`}; }
  if (done && !isOwner()) return {ok:false, msg:'Only the owner can undo a completed step.'};
  if (!done && idx > 0 && !j.stages[STAGES[idx - 1].key]) return {ok:false, msg:`"${STAGES[idx - 1].label}" has to be done first.`};
  if (done && STAGES.slice(idx + 1).some(s => j.stages[s.key])) return {ok:false, msg:'Undo the later steps first.'};
  return {ok:true};
}
async function toggle(j, key){
  const v = can(j, key); if (!v.ok) return toast(v.msg, true);
  const st = stage(key), undo = !!j.stages[key];
  try {
    takeJob(await api(undo ? 'DELETE' : 'PUT', `jobs/${j.number}/stages/${key}/`));
    toast(undo ? `${st.label} undone` : `${j.no}: ${st.label} ✓ — the customer's tracking page is updated`);
  } catch (e) { toast(e.message, true); }
  render();
}

/* ================================================================
   Views
================================================================= */
const VIEWS = [
  {k:'board', t:'Plyboard'}, {k:'list', t:'Orders'}, {k:'directory', t:'Customers', owner:true}, {k:'new', t:'+ New order'}, {k:'material', t:'Material ordered', material:true}, {k:'team', t:"Today's team"},
  {k:'chats', t:'Customer chats', chats:true}, {k:'messages', t:'WhatsApp messages', owner:true}, {k:'reports', t:'Reports', owner:true}, {k:'staff', t:'Staff & logins', owner:true},
];
function nav(){
  const fresh = chat.list ? chat.list.filter(isNew).length : 0;
  const toOrder = materialAllowed() ? openJobs().reduce((n, j) => n + j.items.filter(i => !i.purchase && i.source !== 'stock').length, 0) : 0;
  $('#nav').innerHTML = VIEWS.filter(v => (!v.owner || isOwner()) && (!v.chats || chatsAllowed()) && (!v.material || materialAllowed())).map(v => `<button data-view="${v.k}" class="${state.view === v.k || (v.k === 'list' && ['job', 'edit'].includes(state.view)) || (v.k === 'directory' && state.view === 'customer') ? 'on' : ''}">${v.t}${v.chats && fresh ? ` <span class="pill ok">${fresh}</span>` : ''}${v.material && toOrder ? ` <span class="pill warn" title="Items not yet in stock or ordered">${toOrder}</span>` : ''}</button>`).join('');
  $('#who-duty').textContent = isOwner() ? 'Owner' : (myDuties().map(k => stage(k).label).join(' + ') || 'no duty today');
}
function go(view, job){
  state.view = view; state.job = job || null; location.hash = job ? `${view}/${job}` : view;
  if (view === 'job') loadJob(job);
  if (view === 'staff') loadStaff();
  if (view === 'reports') loadReports();
  if (view === 'directory') loadDirectory();
  if (view === 'customer') loadCustomer(job);
  if (view === 'chats') openChats(job);
  render(); scrollTo(0, 0);
}
async function loadJob(no, again){
  if (!again) { if (state.detail && state.detail.no === no && state.detail.log) return; state.detail = null; }
  try {
    const j = await api('GET', `jobs/${no.replace(/\D/g, '')}/`); if (state.job !== no) return;
    const typing = document.activeElement && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
    takeJob(j); if (!again || !typing) render();
  }
  catch (e) { if (state.job === no) { state.detail = {no, missing:true}; render(); } }
}
async function loadDirectory(){
  if (!isOwner()) return;
  try { DB.directory = (await api('GET', 'directory/')).results; if (state.view === 'directory') render(); } catch (e) { toast(e.message, true); }
}
async function loadCustomer(phone){
  if (!isOwner() || !phone) return;
  DB.customer = null; state.custEdit = false;
  try { DB.customer = await api('GET', `directory/${phone}/`); if (state.view === 'customer') render(); }
  catch (e) { DB.customer = {missing:true}; if (state.view === 'customer') render(); }
}
const dayMonth = v => { if (!v) return '—'; const [m, d] = v.split('-'); return `${+d} ${MONTHS[+m - 1]}`; };
function viewDirectory(){
  if (!isOwner()) return '<h1 class="h1">Customers</h1><p class="sub">The customer list is for the owner.</p>';
  const head = `<div class="row between"><div><h1 class="h1">Customers</h1><p class="sub">Everyone WoodStar has taken an order from, past and present. Tap a name for everything they have ordered.</p></div></div>
    <div class="search" style="max-width:420px;margin-top:12px"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg><input id="dir-q" value="${esc(state.dirQ || '')}" placeholder="Search name, firm, phone or address" autocomplete="off"></div>`;
  if (!DB.directory) return head + '<div class="loading">Opening the directory…</div>';
  return head + `<div id="dir-list">${directoryRows()}</div>`;
}
function directoryRows(){
  const q = (state.dirQ || '').trim().toLowerCase(), digits = q.replace(/\D/g, '');
  const found = DB.directory.filter(c => !q || c.name.toLowerCase().includes(q) || (c.address || '').toLowerCase().includes(q) || (digits && c.phone.includes(digits)));
  return `<p class="muted" style="margin:12px 0 0">${found.length} of ${DB.directory.length} customer${DB.directory.length === 1 ? '' : 's'}</p>
  <div class="card" style="margin-top:8px;overflow-x:auto"><table><thead><tr><th>Name</th><th>Phone</th><th>Address</th><th>Orders</th><th>Last order</th><th>Total value</th><th>Balance due</th></tr></thead>
  <tbody>${found.map(c => `<tr class="click" data-cust="${c.phone}"><td><b>${esc(c.name)}</b></td><td>${phoneFmt(c.phone)}</td><td>${esc(c.address || '—')}</td><td class="mono">${c.orders}</td>
    <td>${new Date(c.last).toLocaleDateString('en-IN', {day:'numeric', month:'short', year:'numeric'})}</td><td class="mono">${rupees(c.value)}</td><td class="mono">${c.due > 0 ? rupees(c.due) : '—'}</td></tr>`).join('')
    || '<tr><td colspan="7" class="muted">No one matches that search.</td></tr>'}</tbody></table></div>`;
}
function viewCustomer(){
  if (!isOwner()) return '<h1 class="h1">Customers</h1><p class="sub">The customer list is for the owner.</p>';
  const back = '<p class="tag" style="margin:0"><a href="#directory" data-view="directory" style="text-decoration:none">← Customers</a></p>';
  if (!DB.customer) return back + '<div class="loading">Opening…</div>';
  if (DB.customer.missing) return back + '<p>No orders on that number.</p>';
  const c = DB.customer.customer, orders = DB.customer.orders;
  const info = state.custEdit
    ? `<div class="form" style="margin-top:6px"><label class="f">Name<input id="c-name" value="${esc(c.name)}" maxlength="120"></label><label class="f">Address<input id="c-address" value="${esc(c.address || '')}" maxlength="200" placeholder="e.g. Talwandi, Kota"></label></div>
       <div class="row" style="margin-top:10px"><button class="btn btn--dark btn--sm" data-custsave>Save</button><button class="btn btn--sm" data-custedit>Cancel</button></div>`
    : `<dl class="kv" style="margin:10px 0 0"><dt>Phone</dt><dd><a href="tel:+91${esc(c.phone)}">${phoneFmt(c.phone)}</a> · <a href="https://wa.me/91${esc(c.phone)}" target="_blank" rel="noopener">WhatsApp</a></dd>
       <dt>Address</dt><dd>${esc(c.address || '—')}</dd><dt>Birthday</dt><dd>${dayMonth(c.birthday)}</dd><dt>Anniversary</dt><dd>${dayMonth(c.anniversary)}</dd></dl>`;
  const rows = orders.map(j => { const st = statusOf(j), n = doneCount(j);
    return `<tr class="click" data-open="${j.no}"><td><b>${j.no}</b></td><td>${new Date(j.createdAt).toLocaleDateString('en-IN', {day:'numeric', month:'short', year:'numeric'})}</td>
      <td style="max-width:320px">${esc(itemsShort(j))}</td><td><span class="pill ${n === STAGES.length ? 'ok' : n >= 3 ? 'info' : ''}">${esc(st.label)}</span> ${partPill(j)}</td>
      <td class="mono">${rupees(j.amount)}</td><td class="mono">${j.amount - j.advance > 0 ? rupees(j.amount - j.advance) : '—'}</td></tr>`; }).join('');
  return `<div class="row between"><div>${back}<h1 class="h1">${esc(c.name)}</h1><p class="sub">${c.orders} order${c.orders === 1 ? '' : 's'} · total ${rupees(c.value)}${c.due > 0 ? ` · balance due ${rupees(c.due)}` : ''}</p></div>
    <div class="row">${state.custEdit ? '' : '<button class="btn" data-custedit>Edit name / address</button>'}${myDuties().includes('received') ? '<button class="btn btn--gold" data-custnew>+ New order for them</button>' : ''}</div></div>
  <div class="card sec" style="margin-top:14px"><span class="tag">Details</span>${info}</div>
  <div class="card" style="margin-top:14px;overflow-x:auto"><div class="sec"><b>Orders</b></div><table><thead><tr><th>Order no.</th><th>Taken on</th><th>Items</th><th>Reached</th><th>Value</th><th>Balance</th></tr></thead>
    <tbody>${rows || '<tr><td colspan="6" class="muted">No orders yet.</td></tr>'}</tbody></table></div>`;
}
async function loadReports(){
  if (!isOwner()) return;
  const kind = state.rperiod || 'week';
  try { DB.reports = await api('GET', `reports/?period=${kind}`); if (state.view === 'reports') render(); } catch (e) { toast(e.message, true); }
}
function viewReports(){
  if (!isOwner()) return '<h1 class="h1">Reports</h1><p class="sub">Reports are for the owner.</p>';
  const kind = state.rperiod || 'week', R = DB.reports;
  const tabs = `<div class="tabs">${[['week', 'Weekly'], ['month', 'Monthly']].map(([k, t]) => `<button class="${kind === k ? 'on' : ''}" data-rperiod="${k}">${t}</button>`).join('')}</div>`;
  const head = `<div class="row between"><div><h1 class="h1">Reports</h1><p class="sub">Orders delivered each ${kind === 'week' ? 'week (Monday to Sunday)' : 'month'}, with a download for Excel and a printable page to save as PDF. Every order also stays searchable under Orders.</p></div>${tabs}</div>`;
  if (!R || R.kind !== kind) return head + '<div class="loading">Making the report…</div>';
  const msgs = c => Object.entries(c).filter(([, n]) => n).map(([k, n]) => `${R.names[k]} ${n}`).join(' · ') || '—';
  const q = r => `?period=${kind}&start=${r.start}`;
  const rows = R.rows.map(r => `<tr><td><b>${esc(r.label)}</b></td><td class="mono">${r.taken}</td><td class="mono">${r.delivered}</td><td class="mono">${rupees(r.value)}</td>
    <td><span class="mono">${r.sent}</span><div class="muted" style="font-size:11.5px">${esc(msgs(r.messages))}</div></td>
    <td style="white-space:nowrap"><a class="btn btn--sm" href="/reports/csv/${q(r)}">Download CSV</a> <a class="btn btn--sm" href="/reports/print/${q(r)}" target="_blank" rel="noopener">Print / PDF</a></td></tr>`).join('');
  return `${head}
  <div class="kpis"><div class="card kpi"><small>WhatsApp messages sent, all time</small><b>${R.total.sent}</b></div>
    <div class="card kpi" style="grid-column:span 3"><small>By kind</small><div style="margin-top:6px">${esc(msgs(R.total.messages))}</div></div></div>
  <div class="card" style="margin-top:14px;overflow-x:auto"><table class="items"><thead><tr><th>${kind === 'week' ? 'Week' : 'Month'}</th><th>Orders taken</th><th>Delivered</th><th>Value delivered</th><th>WhatsApp sent</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
  <p class="muted" style="font-size:12.5px;margin:12px 0 0">Messages counted from the dashboard's own records: thank-you, order updates, part deliveries, morning work messages and wishes. Replies from the assistant on the shop's number are counted on the SD Ventures side, not here.</p>`;
}
async function loadStaff(){
  if (!isOwner()) return;
  try { DB.staff = (await api('GET', 'staff/')).results; if (state.view === 'staff') render(); } catch (e) { toast(e.message, true); }
}

/* ---- customer chats: the shop's WhatsApp conversations, read and answered through the
   platform that answers the number (jobs/chats.py). Nothing is stored here. */
const chat = {list:null, error:'', thread:null, draft:''};
const SEEN_KEY = 'woodstar.chats.seen';
const seen = (() => { try { return JSON.parse(localStorage.getItem(SEEN_KEY)) || {}; } catch (e) { return {}; } })();
const isNew = c => seen[c.id] !== c.updated_at;                // changed since this browser last opened it
const markSeen = c => { seen[c.id] = c.updated_at; try { localStorage.setItem(SEEN_KEY, JSON.stringify(seen)); } catch (e) {} };
const chatsAllowed = () => !!(DB.chats && DB.chats.allowed);
const chatsOn = () => chatsAllowed() && DB.chats.ready;
const waPhone = p => p.length === 12 ? `+${p.slice(0, 2)} ${p.slice(2, 7)} ${p.slice(7)}` : '+' + p;
function openChats(id){
  if (!chatsOn()) return;
  if (!id || !chat.thread || chat.thread.id !== id) { chat.thread = null; chat.draft = ''; }
  loadChats(true);
  if (id) loadChat(id);
}
async function loadChats(quiet){
  if (!chatsOn()) return;
  try { chat.list = (await api('GET', 'chats/')).results; chat.error = ''; }
  catch (e) { chat.error = e.message; if (!quiet) toast(e.message, true); }
  nav();
  const el = $('#chatlist'); if (el && state.view === 'chats') el.innerHTML = chatListHTML();
}
async function loadChat(id, quiet){
  try {
    const t = await api('GET', `chats/${id}/`);
    if (state.view !== 'chats' || state.job !== id) return;
    const grew = !chat.thread || chat.thread.id !== id || chat.thread.messages.length !== t.messages.length || chat.thread.can_reply !== t.can_reply || chat.thread.staff_handling !== t.staff_handling;
    chat.thread = t; markSeen(t);
    if (!quiet) render();
    else if (grew) {                                               // new messages while it is open: add them without disturbing a half-typed reply
      const typing = document.activeElement && document.activeElement.id === 'chat-reply';
      if (typing) { const m = $('#msgs'); m.innerHTML = messagesHTML(t); m.scrollTop = m.scrollHeight; } else render();
    }
  } catch (e) { if (!quiet && state.job === id) { chat.thread = {id, missing:true, error:e.message, messages:[]}; render(); } }
}
function chatListHTML(){
  if (chat.error && !chat.list) return `<p class="empty">${esc(chat.error)}</p>`;
  if (!chat.list) return '<p class="empty">Loading chats…</p>';
  if (!chat.list.length) return '<p class="empty">Nobody has written yet.</p>';
  return chat.list.map(c => `<button class="chatrow ${c.id === state.job ? 'on' : ''} ${isNew(c) ? 'new' : ''}" data-chat="${c.id}">
      <span class="nm">${esc(c.name || waPhone(c.phone))}</span><span class="tm">${when(c.updated_at)}</span>
      <span class="ph">${waPhone(c.phone)}</span>
      ${c.orders.length || c.staff_handling ? `<span class="tags">${c.orders.slice(0, 2).map(o => `<span class="pill ${o.done ? 'ok' : ''}">${o.no} · ${esc(o.status)}</span>`).join('')}${c.staff_handling ? '<span class="pill info">Staff replying</span>' : ''}</span>` : ''}
    </button>`).join('');
}
function messagesHTML(t){
  return t.messages.map(m => `<div class="msg ${m.out ? 'ours' : 'theirs'} ${m.failed ? 'failed' : ''}"><div class="b">${esc(m.body)}${/^https:\/\//.test(m.media) ? `${m.body ? '<br>' : ''}<a href="${esc(m.media)}" target="_blank" rel="noopener">Open the photo or file</a>` : ''}</div>
      <small>${m.out ? (m.by === 'staff' ? 'Staff' : 'Assistant') + ' · ' : ''}${when(m.at)}${m.failed ? ' · not delivered' : ''}</small></div>`).join('')
    || '<p class="empty">No messages in this chat yet.</p>';
}
function threadHTML(){
  const t = chat.thread;
  if (!state.job) return '<p class="empty">Choose a chat on the left to read it and reply.</p>';
  if (!t) return '<p class="empty">Opening the chat…</p>';
  if (t.missing) return `<p class="empty">${esc(t.error)}<br><button class="btn btn--sm" data-chatback style="margin-top:10px">Back to all chats</button></p>`;
  return `<div class="thread__head"><button class="btn btn--sm chatback" data-chatback>← Chats</button>
      <div class="grow"><b style="font-size:16px">${esc(t.name || waPhone(t.phone))}</b><div class="muted" style="font-size:12.5px">${waPhone(t.phone)}${t.staff_handling ? ' · the assistant is waiting while staff reply' : ''}</div></div>
      ${t.orders.map(o => `<a class="pill ${o.done ? 'ok' : ''}" href="#job/${o.no}" data-open="${o.no}">${o.no} · ${esc(o.status)}</a>`).join('')}
      ${myDuties().includes('received') ? '<button class="btn btn--sm" data-chatorder>+ New order</button>' : ''}</div>
    <div class="msgs" id="msgs">${messagesHTML(t)}</div>
    ${t.can_reply ? `<div class="reply"><textarea id="chat-reply" rows="2" maxlength="4096" placeholder="Write a reply — it goes from the shop's WhatsApp number">${esc(chat.draft)}</textarea><button class="btn btn--wa" data-chatsend>Send</button></div>`
      : '<p class="note" style="margin:12px;border-radius:10px">WhatsApp lets the shop reply freely only within 24 hours of the customer\'s last message. This customer has to write first; then you can answer here.</p>'}`;
}
function viewChats(){
  const head = '<h1 class="h1">Customer chats</h1>';
  if (!chatsAllowed()) return `${head}<p class="sub">Customer chats are answered by the owner, or by whoever has "Order received" as their duty today.</p>`;
  if (!DB.chats.ready) return `${head}<p class="note" style="margin:14px 0 0">Customer chats are not connected yet. They appear here once the dashboard has been given its sign-in for the WhatsApp assistant (PLATFORM_EMAIL and PLATFORM_PASSWORD in the service settings).</p>`;
  return `${head}<p class="sub">Everyone who has written to the shop's WhatsApp number. The assistant answers first; a reply from here goes from the same number and the assistant then stays quiet on that chat for a while.</p>
  <div class="chats ${state.job ? 'has-open' : ''}"><aside class="chatlist" id="chatlist">${chatListHTML()}</aside><section class="thread" id="thread">${threadHTML()}</section></div>`;
}

function filtered(){
  const q = state.q.trim().toLowerCase();
  return q ? DB.jobs.filter(j => [j.no, j.customer.name, j.customer.phone, j.site].join(' ').toLowerCase().includes(q)) : DB.jobs;
}

const boardScope = () => { try { const v = localStorage.getItem('wsBoardScope'); return v === 'week' || v === 'month' ? v : 'all'; } catch (e) { return 'all'; } };
const boardPeriod = () => { try { return localStorage.getItem('wsBoardPeriod') === 'month' ? 'month' : 'week'; } catch (e) { return 'week'; } };
function periodStart(kind){                                   // Monday of this week, or the 1st of this month
  const d = new Date(new Date().toDateString());
  if (kind === 'month') d.setDate(1); else d.setDate(d.getDate() - (d.getDay() + 6) % 7);
  return d;
}
function viewBoard(){
  const scope = boardScope(), from = scope === 'all' ? null : periodStart(scope), mine = myDuties();
  // This week / this month: a fresh board of the orders taken in it. Older orders still in
  // progress are not hidden away: a line offers them. Everything: the board as it always was.
  const older = from ? filtered().filter(j => new Date(j.createdAt) < from && !j.stages.delivered) : [];
  let jobs = from ? filtered().filter(j => new Date(j.createdAt) >= from)
    : filtered().filter(j => !j.stages.delivered || new Date(j.stages.delivered.at) >= periodStart(boardPeriod()));   // older ones: Orders and Reports
  if (from && state.showOlder) jobs = jobs.concat(older);
  const open = jobs.filter(j => doneCount(j) < STAGES.length);
  const awaiting = jobs.filter(j => j.stages.ordered && !j.stages.arrived);
  const ready = jobs.filter(j => j.stages.arrived && !j.stages.dispatch);
  const late = open.filter(j => new Date(j.due) < new Date(new Date().toDateString()));
  const due = jobs.reduce((a, j) => a + Math.max(0, (j.amount || 0) - (j.advance || 0)), 0);
  const cols = STAGES.map(s => {
    const here = jobs.filter(j => statusOf(j).key === s.key).sort((a, b) => a.number - b.number);   // an order sits in the step it has reached
    const pick = s.key !== 'delivered' || from ? '' : `<span class="periods">${[['week', 'This week'], ['month', 'This month']].map(([k, t]) => `<button class="${boardPeriod() === k ? 'on' : ''}" data-bperiod="${k}">${t}</button>`).join('')}</span>`;
    return `<div class="col"><h3>${esc(s.label)}${pick} <span>${here.length}</span></h3>
      ${here.map(j => cardHTML(j, mine)).join('') || '<p class="muted" style="font-size:12px;margin:6px 4px">Nothing here.</p>'}</div>`;
  }).join('');
  const mineCount = isOwner() ? 0 : waitingFor(mine).length;
  return `<div class="row between"><div><h1 class="h1">Plyboard</h1><p class="sub">${isOwner() ? 'Every order, in the step it has reached. Click an order to open it.'
      : mine.length ? `Your duty today: <b>${mine.map(k => stage(k).label).join(' and ')}</b>. ${mineCount} order${mineCount === 1 ? ' is' : 's are'} waiting for you (outlined in gold).` : 'You have no duty set for today — ask the owner.'}</p></div>
    ${myDuties().includes('received') ? '<button class="btn btn--gold" data-view="new">+ New order</button>' : ''}</div>
    <div class="row between" style="margin-top:12px;gap:10px"><div class="tabs">${[['week', 'This week'], ['month', 'This month'], ['all', 'Everything']].map(([k, t]) => `<button class="${scope === k ? 'on' : ''}" data-bscope="${k}">${t}</button>`).join('')}</div>
      ${isOwner() ? `<div class="row"><a class="btn btn--sm" href="/board/csv/?period=${scope}">Save as CSV</a><a class="btn btn--sm" href="/board/print/?period=${scope}" target="_blank" rel="noopener">Save as PDF</a></div>` : ''}</div>
    ${older.length ? `<p class="note" style="margin:12px 0 0">${older.length} order${older.length === 1 ? '' : 's'} taken before ${scope === 'week' ? 'this week' : 'this month'} ${older.length === 1 ? 'is' : 'are'} still in progress. <a href="#board" data-older>${state.showOlder ? 'Hide them' : 'Show them'}</a></p>` : ''}
    <div class="kpis">
      <div class="card kpi"><small>Open orders</small><b>${open.length}</b></div>
      <div class="card kpi"><small>Waiting for material to arrive</small><b>${awaiting.length}</b></div>
      <div class="card kpi"><small>Material in, ready to dispatch</small><b>${ready.length}</b></div>
      ${isOwner() ? `<div class="card kpi"><small>Balance due (orders shown)</small><b class="mono">${rupees(due)}</b></div>` : `<div class="card kpi"><small>Past promised date</small><b>${late.length}</b></div>`}
    </div>
    ${jobs.length || from ? `<div class="board">${cols}</div>` : `<div class="card sec"><b>No orders yet.</b><p class="sub">${state.q ? 'Nothing matches that search.' : 'The first one starts with "+ New order".'}</p></div>`}`;
}
function cardHTML(j, mine){
  const n = nextStage(j), late = n && new Date(j.due) < new Date(new Date().toDateString());
  const forMe = n && !isOwner() && mine.includes(n.key);
  return `<div class="jc ${forMe ? 'mine' : ''}" data-open="${j.no}">
    <div class="no">${j.no}</div><div class="nm">${esc(j.customer.name)}</div>
    <div class="it">${esc(itemsShort(j))}</div>
    <div class="nx">${n ? `Next: <b>${esc(n.label)}</b>${onDuty(n.key).length ? ' · ' + esc(onDuty(n.key).map(w => w.name).join(', ')) : ''}` : '<span class="pill ok">Completed</span>'}</div>
    ${partOf(j) ? `<div style="margin-top:6px">${partPill(j)}</div>` : ''}
    <div class="ft"><span>${esc(j.mode)} · due ${shortDate(j.due)}</span>${late ? '<span class="pill bad">Late</span>' : ''}</div></div>`;
}

function viewList(){
  const jobs = filtered().slice().sort((a, b) => b.number - a.number);
  return `<div class="row between"><div><h1 class="h1">Orders</h1><p class="sub">${jobs.length} order${jobs.length === 1 ? '' : 's'}${state.q ? ` matching "${esc(state.q)}"` : ''}. ${state.all ? 'Showing every order.' : 'Orders delivered more than two weeks ago are hidden.'}
      <a href="#list" data-all>${state.all ? 'Hide old ones' : 'Show them'}</a></p></div>
    ${myDuties().includes('received') ? '<button class="btn btn--gold" data-view="new">+ New order</button>' : ''}</div>
  <div class="card" style="margin-top:16px;overflow-x:auto"><table>
    <thead><tr><th>Order no.</th><th>Customer</th><th>Items</th><th>Progress</th><th>Now at</th><th>Due</th>${isOwner() ? '<th>Balance</th>' : ''}</tr></thead>
    <tbody>${jobs.map(j => { const n = doneCount(j), st = statusOf(j);
      return `<tr class="click" data-open="${j.no}"><td><b>${j.no}</b></td><td><b>${esc(j.customer.name)}</b><br><span class="muted">${phoneFmt(j.customer.phone)}</span></td>
      <td style="max-width:320px">${esc(itemsShort(j))}</td>
      <td><div class="prog">${STAGES.map(s => `<i class="${j.stages[s.key] ? 'on' : ''}"></i>`).join('')}</div></td>
      <td><span class="pill ${n === STAGES.length ? 'ok' : n >= 3 ? 'info' : ''}">${esc(st.label)}</span></td>
      <td class="mono">${shortDate(j.due)}</td>
      ${isOwner() ? `<td class="mono">${rupees(Math.max(0, j.amount - j.advance))}</td>` : ''}</tr>`; }).join('') || `<tr><td colspan="7" class="muted">No orders match.</td></tr>`}</tbody></table></div>`;
}

const currentJob = () => DB.jobs.find(x => x.no === state.job) || (state.detail && state.detail.no === state.job && !state.detail.missing ? state.detail : null);
function viewJob(){
  const j = currentJob();
  if (!j) return state.detail && state.detail.missing ? `<p>Order not found. <a href="#list" data-view="list">Back to Orders</a></p>` : '<div class="loading">Opening the order…</div>';
  const next = nextStage(j), log = state.detail && state.detail.no === j.no ? state.detail.log : null;
  const tiles = STAGES.map(s => {
    const d = j.stages[s.key], v = can(j, s.key), who = onDuty(s.key).map(w => w.name).join(', ');
    return `<div class="pstage ${d ? 'done' : ''} ${next && next.key === s.key ? 'next' : ''}">
      <div class="nm">${esc(s.label)}</div><div class="today">Today: ${esc(who || 'nobody assigned')}</div>
      <div class="who">${d ? `✓ ${esc(d.by)}<br>${when(d.at)}` : next && next.key === s.key ? 'Waiting for this step' : '—'}</div>
      <button class="btn btn--sm ${d ? '' : 'btn--dark'}" data-tick="${s.key}" ${v.ok ? '' : 'disabled'} title="${esc(v.ok ? '' : v.msg)}">${d ? 'Undo' : 'Mark done'}</button></div>`;
  }).join('');
  const rows = j.items.map(i => { const c = cat(i.cat), [tone, said] = itemState(i);
    const marks = materialAllowed() && !i.purchase ? `<span class="srcbtns">${SOURCES.filter(([k]) => k && k !== i.source).map(([k, t]) => `<button class="btn btn--sm" data-src="${i.id}:${k}">${t}</button>`).join('')}</span>` : '';
    const gone = !i.delivered ? '' : i.delivered >= i.qty ? '<div class="pill ok" style="margin-top:4px">All delivered ✓</div>' : `<div class="pill warn" style="margin-top:4px">${i.delivered} of ${i.qty} delivered</div>`;
    return `<tr><td>${c.label}</td><td>${esc(i.brand || '—')}</td><td>${esc(i.thickness || '—')}</td><td>${esc(i.size || i.pack || '—')}</td><td class="mono"><b>${i.qty}</b> ${unitOf(i)}${gone}</td><td><span class="pill ${tone}">${esc(said)}</span>${marks}</td></tr>`; }).join('');
  const someLeft = j.items.some(i => leftOf(i) > 0);
  const deliveries = (j.deliveries || []).slice().reverse().map(dv => `<li><span><b>${esc(when(dv.at))}</b> · ${esc(dv.by)}<br>${dv.lines.map(l => { const it = j.items.find(i => i.id === l.item_id); return it ? `${esc(itemName(it))} — ${l.qty} ${unitOf(it)}` : ''; }).filter(Boolean).join('<br>')}</span>
      <span class="row" style="gap:6px;flex-wrap:nowrap">${canDeliver() ? `<button class="btn btn--sm" data-deledit="${dv.id}">Edit</button>` : ''}${isOwner() ? `<button class="btn btn--sm btn--ghost" data-delrm="${dv.id}">Remove</button>` : ''}</span></li>`).join('');
  return `<div class="row between"><div><p class="tag" style="margin:0"><a href="#list" data-view="list" style="text-decoration:none">← Orders</a></p>
      <h1 class="h1">${j.no} · ${esc(j.customer.name)} ${partPill(j)}</h1><p class="sub">Received ${when(j.createdAt)} · ${esc(j.mode)} · promised ${new Date(j.due).toLocaleDateString('en-IN', {weekday:'short', day:'numeric', month:'short'})}</p></div>
    <div class="row">${waButton(j)}${canEdit() ? `<button class="btn" data-editjob="${j.no}">Edit order</button>` : ''}<button class="btn" data-print="${j.no}">Print order</button><a class="btn" href="${esc(j.track)}" target="_blank" rel="noopener">See what the customer sees</a></div></div>
  <div class="card sec" style="margin-top:16px"><div class="row between" style="margin-bottom:12px"><b>Process</b><span class="muted" style="font-size:12.5px">Each step is ticked by whoever has that duty today, in order. The customer's tracking page follows every tick.</span></div><div class="stages">${tiles}</div></div>
  <div class="detail">
    <div class="card"><div class="sec row between"><b>Items</b><span class="muted" style="font-size:12.5px">Material: ${esc(materialSummary(j))}${materialAllowed() ? ' · <a href="#material" data-view="material">Material ordered</a>' : ''}</span></div><div style="overflow-x:auto"><table class="items"><thead><tr><th>Category</th><th>Brand</th><th>Thickness</th><th>Size / pack</th><th>Quantity</th><th>Material</th></tr></thead><tbody>${rows}</tbody></table></div>
      ${canDeliver() && !j.stages.delivered && someLeft ? `<div class="sec row between" style="gap:10px"><span class="muted" style="font-size:12.5px">Going out in parts? Record how many of each item go now; the customer is told what came and what is still to come. Tick "Delivered" above once everything has gone.</span><button class="btn btn--dark btn--sm" data-delopen>Record delivery</button></div>` : ''}
      ${deliveries ? `<div class="sec"><span class="tag">Deliveries</span><ul class="audit">${deliveries}</ul></div>` : ''}
      ${j.notes ? `<div class="sec"><span class="tag">Notes</span><p style="margin:6px 0 0">${esc(j.notes)}</p></div>` : ''}
      <div class="sec"><span class="tag">What the customer is sent</span><div class="bubble">${esc(customerMessage(j))}<small>WhatsApp · order update · ${j.lang === 'hi' ? 'Hindi' : 'English'}</small></div>
        ${waReady() ? `<p class="muted" style="font-size:12.5px;margin:10px 0 0">Goes from the shop's WhatsApp number when you press the green button. Nothing is sent by itself except the thank-you when the order is saved.</p>
        <div class="row" style="margin-top:10px"><button class="btn btn--sm" data-wasend="thanks">Send the thank-you again</button><a class="btn btn--sm btn--ghost" href="${waCustomer(j)}" target="_blank" rel="noopener">Open in my own WhatsApp instead</a></div>` : ''}</div></div>
    <div class="card">
      <div class="sec"><span class="tag">Customer</span><dl class="kv" style="margin:10px 0 0"><dt>Name</dt><dd>${esc(j.customer.name)}</dd><dt>Phone</dt><dd><a href="tel:+91${esc(j.customer.phone)}">${phoneFmt(j.customer.phone)}</a></dd>
        <dt>Site</dt><dd>${esc(j.site || '—')}</dd><dt>Carpenter / ref.</dt><dd>${esc(j.contractor || '—')}</dd></dl></div>
      ${isOwner() ? `<div class="sec"><span class="tag">Payment (owner only)</span><dl class="kv" style="margin:10px 0 0"><dt>Order value</dt><dd class="mono">${rupees(j.amount)}</dd><dt>Advance</dt><dd class="mono">${rupees(j.advance)}</dd><dt>Balance</dt><dd class="mono">${rupees(Math.max(0, j.amount - j.advance))} ${j.amount > 0 && j.amount - j.advance <= 0 ? '<span class="pill ok">Paid</span>' : ''}</dd></dl>
        <div class="pay"><label class="f">Order value (₹)<input id="p-amount" inputmode="numeric" value="${esc(j.amount || '')}"></label><label class="f">Received so far (₹)<input id="p-advance" inputmode="numeric" value="${esc(j.advance || '')}"></label><button class="btn btn--sm" data-pay style="margin-bottom:3px">Save</button></div></div>` : ''}
      <div class="sec"><span class="tag">Audit trail</span><ul class="audit">${log ? log.slice().reverse().map(l => `<li><span>${esc(l.txt)}</span><span>${when(l.at)}</span></li>`).join('') : '<li class="muted">Loading…</li>'}</ul></div>
    </div>
  </div>
  ${isOwner() ? `<div class="row" style="margin-top:16px;justify-content:flex-end"><button class="btn btn--sm" data-deljob="${j.no}" style="color:var(--bad);border-color:var(--bad)">Delete order</button></div>` : ''}
  ${state.deliver === j.no ? deliverBox(j) : ''}`;
}
function deliverBox(j){
  const dv = state.deliverEdit ? (j.deliveries || []).find(x => x.id === state.deliverEdit) : null;
  if (state.deliverEdit && !dv) return '';                       // removed meanwhile
  const had = i => { const l = dv && dv.lines.find(x => x.item_id === i.id); return l ? l.qty : 0; };
  const most = i => leftOf(i) + had(i);                          // what is left, plus what this delivery already took
  const rows = j.items.filter(i => most(i) > 0);
  return `<div class="dlg" data-delcancel><div class="dlg__box" role="dialog" aria-label="${dv ? 'Change delivery' : 'Record delivery'}">
    <div class="row between"><div><b style="font-size:17px">${dv ? `Change the delivery of ${esc(when(dv.at))}` : 'Record delivery'} · ${j.no}</b><div class="muted">${esc(j.customer.name)} — ${dv ? `correct how many of each item went in this delivery. 0 takes an item off it.` : 'how many of each item are going now?'}</div></div><button class="x" data-delcancel aria-label="Close">×</button></div>
    <div style="overflow-x:auto;margin-top:12px"><table class="items"><thead><tr><th>Item</th><th>Ordered</th><th>Delivered so far</th><th>${dv ? 'In this delivery' : 'Going now'}</th></tr></thead><tbody>
    ${rows.map(i => `<tr><td>${esc(itemName(i))}</td><td class="mono">${i.qty} ${unitOf(i)}</td><td class="mono">${i.delivered || 0}</td>
      <td><span class="qty"><input type="text" inputmode="numeric" pattern="[0-9]*" maxlength="6" data-dq="${i.id}" data-had="${had(i)}" value="${esc(state.dq[i.id] ?? '')}" placeholder="0" style="width:84px"><span>of ${most(i)}</span></span> <button class="btn btn--sm btn--ghost" data-dqall="${i.id}:${most(i)}">All</button></td></tr>`).join('')}
    </tbody></table></div>
    <label class="row" style="margin-top:14px;gap:8px;font-weight:600"><input type="checkbox" id="dq-notify" ${!waReady() ? 'disabled' : dv ? '' : 'checked'}> ${dv ? 'Send the customer the corrected figures on WhatsApp' : 'Send the customer a WhatsApp message'}${waReady() ? '' : " (the shop's number is not connected)"}</label>
    <div class="row" style="margin-top:16px;justify-content:flex-end"><button class="btn" data-delcancel>Cancel</button><button class="btn btn--gold" data-delsave="${j.no}">${dv ? 'Save changes' : 'Save delivery'}</button></div>
  </div></div>`;
}

/* ---- new order */
function blankDraft(){ return {name:'', phone:'', site:'', contractor:'', mode:'Pickup', lang:'en', due:new Date(Date.now() + 864e5).toISOString().slice(0, 10), notes:'', amount:'', advance:'', bday:'', anniv:'', items:[]}; }
const canEdit = () => myDuties().includes('received');             // the owner has every duty
const formDraft = () => state.view === 'edit' ? state.edit : state.draft;
function editDraft(j){
  return {no:j.no, name:j.customer.name, phone:j.customer.phone, site:j.site || '', contractor:j.contractor || '', mode:j.mode, lang:j.lang, due:j.due,
    notes:j.notes || '', amount:j.amount || '', advance:j.advance || '', bday:j.customer.birthday || '', anniv:j.customer.anniversary || '',
    items:j.items.map(i => ({...i, locked:i.purchase ? i.purchase.code : ''}))};
}
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function dayPick(key, value){                                  // value "MM-DD" or ''
  const [m, dd] = (value || '').split('-');
  return `<span class="row" style="gap:6px;flex-wrap:nowrap"><select id="f-${key}-d" aria-label="Day"><option value="">Day</option>${Array.from({length:31}, (_, i) => String(i + 1).padStart(2, '0')).map(v => `<option value="${v}" ${v === dd ? 'selected' : ''}>${+v}</option>`).join('')}</select>
    <select id="f-${key}-m" aria-label="Month"><option value="">Month</option>${MONTHS.map((t, i) => { const v = String(i + 1).padStart(2, '0'); return `<option value="${v}" ${v === m ? 'selected' : ''}>${t}</option>`; }).join('')}</select></span>`;
}
async function knownCustomer(phone){
  try {
    const c = await api('GET', `customers/${phone}/`), d = state.draft; if (!d || !$('#f-phone') || $('#f-phone').value.trim() !== phone) return;   // typed on since
    readDraft();
    let filled = false;
    for (const [k, v] of [['bday', c.birthday], ['anniv', c.anniversary]]) {
      if (!v || d[k]) continue;
      d[k] = v; const [m, dd] = v.split('-'); $(`#f-${k}-d`).value = dd; $(`#f-${k}-m`).value = m; filled = true;
    }
    if (filled) toast('Birthday / anniversary filled in from this customer\'s earlier order.');
  } catch (err) { /* nothing known: leave the form alone */ }
}
function viewNew(){
  const editing = state.view === 'edit';
  if (!myDuties().includes('received')) return `<h1 class="h1">${editing ? 'Edit order' : 'New order'}</h1><p class="sub">Orders are ${editing ? 'edited' : 'created'} by whoever has "Order received" as their duty today${onDuty('received').length ? ` (${esc(onDuty('received').map(w => w.name).join(', '))})` : ''}, or by the owner.</p>`;
  const d = editing ? state.edit : state.draft || (state.draft = blankDraft());
  if (!d) return `<p>Open the order first. <a href="#list" data-view="list">Orders</a></p>`;
  const lines = d.items.map((it, i) => { const c = cat(it.cat);
    if (it.locked) return `<div class="line" data-line="${i}"><div class="cat">${c.label}<small>On ${esc(it.locked)}</small></div>
      <div style="grid-column:2/-1;align-self:center">${esc(itemLine(it))} <span class="muted" style="font-size:12.5px">· on ${esc(it.locked)} with the supplier, so it cannot be changed here. Cancel that purchase to change it.</span></div></div>`;
    return `<div class="line" data-line="${i}"><div class="cat">${c.label}<small>${c.fields.map(f => fieldLabel(c, f)).join(', ')}</small></div>
      ${c.fields.map(f => f === 'qty'
        ? `<label>Quantity<span class="qty"><input type="text" inputmode="numeric" pattern="[0-9]*" maxlength="6" data-f="qty" value="${esc(it.qty || '')}" placeholder="0">${c.units
            ? `<select data-f="unit" aria-label="Unit" style="width:auto;padding-left:8px;padding-right:24px">${c.units.map(u => `<option ${u === unitOf(it) ? 'selected' : ''}>${u}</option>`).join('')}</select>`
            : `<span>${c.unit}</span>`}</span></label>`
        : `<label>${fieldLabel(c, f)}<input list="dl-${c.key}-${f}" data-f="${f}" value="${esc(it[f] || '')}" placeholder="${(c[f] || []).length ? 'Choose or type' : 'Type it in'}" maxlength="60"><datalist id="dl-${c.key}-${f}">${(c[f] || []).map(b => `<option value="${esc(b)}">`).join('')}</datalist></label>`
      ).join('')}
      ${'<span></span>'.repeat(Math.max(0, 4 - c.fields.length))}
      <label>Material<select data-f="source">${SOURCES.map(([k, t]) => `<option value="${k}" ${k === (it.source || '') ? 'selected' : ''}>${t}</option>`).join('')}</select></label>
      <button class="x" data-remove="${i}" title="Remove this item">×</button></div>`; }).join('');
  return `<div class="row between"><div>${editing ? `<p class="tag" style="margin:0"><a href="#job/${d.no}" data-open="${d.no}" style="text-decoration:none">← ${d.no}</a></p><h1 class="h1">Edit ${d.no}</h1><p class="sub">Change what was taken down wrong. Ticked steps, the order number and the customer's tracking link stay as they are, and nothing is sent on WhatsApp.</p>`
      : `<h1 class="h1">New order</h1><p class="sub">Fill in the customer, add what they're buying, save — the order goes onto the Plyboard as "Order received".</p>`}</div></div>
  <div class="card sec" style="margin-top:16px"><div class="form">
    <label class="f">Customer name *<input id="f-name" value="${esc(d.name)}" placeholder="e.g. Rajesh Meena" autocomplete="off" maxlength="120"><span class="err" id="e-name"></span></label>
    <label class="f">Phone (WhatsApp) *<input id="f-phone" value="${esc(d.phone)}" inputmode="numeric" maxlength="10" placeholder="10-digit mobile number"><span class="err" id="e-phone"></span></label>
    <label class="f">Site<input id="f-site" value="${esc(d.site)}" placeholder="e.g. Kunhadi" maxlength="120"></label>
    <label class="f">Carpenter / reference<input id="f-contractor" value="${esc(d.contractor)}" placeholder="optional" maxlength="80"></label>
    <label class="f">Pickup or delivery<select id="f-mode">${['Pickup', 'Delivery'].map(m => `<option ${m === d.mode ? 'selected' : ''}>${m}</option>`).join('')}</select></label>
    <label class="f">Promised date<input type="date" id="f-due" value="${esc(d.due)}"><span class="err" id="e-due"></span></label>
    <label class="f">WhatsApp messages in<select id="f-lang">${BOOT.langs.map(([k, t]) => `<option value="${k}" ${k === d.lang ? 'selected' : ''}>${t}</option>`).join('')}</select></label>
    <label class="f">Birthday <span class="muted" style="font-weight:600">(optional — for a wish on the day)</span>${dayPick('bday', d.bday)}<span class="err" id="e-bday"></span></label>
    <label class="f">Anniversary <span class="muted" style="font-weight:600">(optional)</span>${dayPick('anniv', d.anniv)}<span class="err" id="e-anniv"></span></label>
  </div></div>
  <div class="card sec" style="margin-top:14px">
    <div class="row between"><b>Items</b><span class="muted" style="font-size:12.5px">Tap a category to add a line. Brands and sizes suggest as you type; anything else can be typed in.</span></div>
    <div class="catbar" style="margin-top:12px">${CATEGORIES.map(c => `<button class="catbtn" data-add="${c.key}">+ ${c.label}</button>`).join('')}</div>
    ${lines || '<p class="muted" style="margin:14px 0 0">No items yet.</p>'}
    <div class="row" style="margin-top:12px"><select class="in" id="add-cat" style="width:auto" aria-label="Kind of item">${CATEGORIES.map(c => `<option value="${c.key}" ${c.key === state.lastCat ? 'selected' : ''}>${c.label}</option>`).join('')}</select>
      <button class="btn btn--dark btn--sm" data-additem>+ Add item</button></div>
    <span class="err" id="e-items"></span>
  </div>
  <div class="card sec" style="margin-top:14px"><div class="form">
    <label class="f">Notes for the team<textarea id="f-notes" rows="2" maxlength="500" placeholder="e.g. customer wants delivery before 11 am">${esc(d.notes)}</textarea></label>
    ${isOwner() ? `<div class="form" style="grid-template-columns:1fr 1fr"><label class="f">Order value (₹)<input id="f-amount" inputmode="numeric" value="${esc(d.amount)}" placeholder="optional"></label><label class="f">Advance received (₹)<input id="f-advance" inputmode="numeric" value="${esc(d.advance)}" placeholder="optional"></label></div>` : '<p class="muted" style="margin:0">Order value and advance are entered by the owner.</p>'}
  </div></div>
  <div class="row" style="margin-top:16px;justify-content:flex-end">${editing ? `<button class="btn" data-open="${d.no}">Cancel</button><button class="btn btn--gold" data-create>Save changes</button>`
    : '<button class="btn" data-clear>Clear</button><button class="btn btn--gold" data-create>Save order</button>'}</div>`;
}
function readDraft(){
  const d = formDraft(); if (!d || !['new', 'edit'].includes(state.view)) return;
  ['name', 'phone', 'site', 'contractor', 'mode', 'lang', 'due', 'notes', 'amount', 'advance'].forEach(k => { const el = $('#f-' + k); if (el) d[k] = el.value; });
  ['bday', 'anniv'].forEach(k => { const dd = $(`#f-${k}-d`), mm = $(`#f-${k}-m`); if (dd && mm) d[k] = dd.value || mm.value ? `${mm.value}-${dd.value}` : ''; });
  document.querySelectorAll('[data-line]').forEach(row => { const it = d.items[+row.dataset.line]; row.querySelectorAll('[data-f]').forEach(inp => it[inp.dataset.f] = inp.value); });
}
async function createJob(btn){
  readDraft(); const d = formDraft(), editing = state.view === 'edit'; let bad = false;
  const set = (id, msg) => { $(id).textContent = msg; if (msg) bad = true; };
  set('#e-name', d.name.trim() ? '' : 'Enter the customer\'s name.');
  set('#e-phone', /^[6-9]\d{9}$/.test(d.phone.trim()) ? '' : 'Enter a 10-digit mobile number.');
  set('#e-due', d.due ? '' : 'Choose the promised date.');
  set('#e-items', !d.items.length ? 'Add at least one item.' : d.items.some(i => !(+i.qty > 0)) ? 'Every item needs a quantity.'
    : d.items.some(i => i.cat === 'other' && !(i.brand || '').trim()) ? 'Give every "Other" item a name.' : '');
  if (bad) return toast('Check the highlighted fields.', true);
  const body = {customer_name:d.name.trim(), customer_phone:d.phone.trim(), site:d.site.trim(), contractor:d.contractor.trim(), mode:d.mode, lang:d.lang, due:d.due, notes:d.notes.trim(),
    items:d.items.map(i => { const o = {category:i.cat, source:i.source || ''}; if (i.id) o.id = i.id; cat(i.cat).fields.forEach(f => o[f] = f === 'qty' ? Math.round(+i.qty) : (i[f] || '').trim()); if (cat(i.cat).units) o.unit = unitOf(i); return o; })};
  if (isOwner()) { body.amount = +d.amount || 0; body.advance = +d.advance || 0; }
  for (const [k, field] of [['bday', 'birthday'], ['anniv', 'anniversary']]) {        // both parts, or neither
    const [m, dd] = (d[k] || '').split('-'), half = !!m !== !!dd;
    $(`#e-${k}`).textContent = half ? 'Pick both the day and the month.' : '';
    if (half) return toast('Check the highlighted fields.', true);
    body[field] = m && dd ? `${m}-${dd}` : '';
  }
  btn.disabled = true;
  if (editing) {
    try { const j = await api('PATCH', `jobs/${d.no.replace(/\D/g, '')}/`, body); takeJob(j); state.edit = null; toast(`${j.no} saved.`); return go('job', j.no); }
    catch (e) { btn.disabled = false; return toast(firstError(e), true); }
  }
  try {
    const j = await api('POST', 'jobs/', body);
    takeJob(j); state.draft = null;
    const th = j.thanks || {};
    toast(th.sent ? `${j.no} created — thank-you sent to ${j.customer.name} on WhatsApp` : waReady() ? `${j.no} created. Thank-you not sent: ${th.reason}` : `${j.no} created — send the customer their tracking link`, !th.sent && waReady());
    go('job', j.no);
  } catch (e) { btn.disabled = false; toast(firstError(e), true); }
}

/* ---- material: what is in the godown, what is bought from suppliers, and those purchases.
   Ticking "Material ordered" / "Material ready" on an order stays the staff's own job. */
const SOURCES = [['', 'Not checked'], ['stock', 'In stock'], ['supplier', 'On order']];
const materialAllowed = () => !!(DB.material && DB.material.allowed);
const openJobs = () => DB.jobs.filter(j => !j.stages.delivered);
function itemName(i){
  const c = cat(i.cat), details = c.fields.filter(f => f !== 'qty').map(f => i[f]).filter(Boolean);
  return `${i.cat === 'other' ? '' : c.label + ': '}${details.join(' · ')}`;
}
function itemLine(i){
  const c = cat(i.cat), details = c.fields.filter(f => f !== 'qty').map(f => i[f]).filter(Boolean);
  return `${i.cat === 'other' ? '' : c.label + ': '}${details.join(' · ')} × ${i.qty} ${unitOf(i)}`;
}
function itemState(i){
  const p = i.purchase;
  if (p) return p.status === 'received' ? ['ok', `Received · ${p.code}`] : ['info', `Ordered · ${p.supplier}${p.expected ? ', due ' + shortDate(p.expected) : ''}`];
  return i.source === 'stock' ? ['ok', 'In stock'] : i.source === 'supplier' ? ['warn', 'On order'] : ['', 'Not checked'];
}
function materialSummary(j){
  const n = {stock:0, received:0, ordered:0, order:0, unchecked:0};
  j.items.forEach(i => n[i.purchase ? i.purchase.status : i.source === 'stock' ? 'stock' : i.source === 'supplier' ? 'order' : 'unchecked']++);
  return [[n.stock, 'in stock'], [n.received, 'received'], [n.ordered, 'ordered'], [n.order, 'on order'], [n.unchecked, 'not checked']]
    .filter(([c]) => c).map(([c, t]) => `${c} ${t}`).join(' · ');
}
/* the purchase as the supplier reads it: no customer names, only what to send */
function poMessage(p, reminder){
  const lines = p.items.map((it, n) => `${n + 1}. ${it.line}`).join('\n');
  return reminder
    ? `Namaste ${p.supplier.name}, a reminder about our order ${p.code} of ${shortDate(p.created_at)}:\n${lines}\nPlease tell us when it will be delivered. — ${SHOP.name}`
    : `Namaste ${p.supplier.name},\nOrder from ${SHOP.name} (${p.code}):\n${lines}${p.expected ? `\nPlease deliver by ${new Date(p.expected).toLocaleDateString('en-IN', {weekday:'short', day:'numeric', month:'short'})}.` : ''}${p.note ? '\n' + p.note : ''}\nThank you.`;
}
const waSupplier = (p, reminder) => `<a class="btn btn--wa btn--sm" href="https://wa.me/91${esc(p.supplier.phone)}?text=${encodeURIComponent(poMessage(p, reminder))}" target="_blank" rel="noopener">${reminder ? 'Send reminder' : 'Send order'} on WhatsApp</a>`;
const jobHead = j => `<div class="row between"><span><a href="#job/${j.no}" data-open="${j.no}"><b>${j.no}</b></a> ${esc(j.customer.name)}${j.site ? ` <span class="muted">· ${esc(j.site)}</span>` : ''}</span><span class="muted" style="font-size:12.5px">promised ${shortDate(j.due)}</span></div>`;
const emptyCard = (title, more) => `<div class="card sec" style="margin-top:12px"><b>${title}</b>${more ? `<p class="sub">${more}</p>` : ''}</div>`;
function poCard(p){
  const late = p.status === 'ordered' && p.expected && new Date(p.expected) < new Date(new Date().toDateString());
  return `<div class="card sec po ${state.placed === p.id ? 'fresh' : ''}"><div class="row between"><div><b style="font-size:16px">${p.code} · ${esc(p.supplier.name)}</b>
      <div class="muted" style="font-size:12.5px">Placed ${when(p.created_at)} by ${esc(p.created_by)}${p.expected ? ` · expected ${shortDate(p.expected)}` : ''}${p.status === 'received' ? ` · received ${when(p.received_at)} by ${esc(p.received_by)}` : ''}${p.supplier.phone ? ' · ' + phoneFmt(p.supplier.phone) : ''}</div></div>
      ${late ? '<span class="pill bad">Late</span>' : p.status === 'received' ? '<span class="pill ok">Received</span>' : '<span class="pill info">Ordered</span>'}</div>
    <ul class="worklist">${p.items.map(it => `<li><span>${esc(it.line)}</span><a href="#job/${it.job}" data-open="${it.job}">${it.job}</a></li>`).join('')}</ul>
    ${p.note ? `<p class="muted" style="margin:8px 0 0;font-size:13px">${esc(p.note)}</p>` : ''}
    ${p.status === 'ordered' ? `<div class="row" style="margin-top:12px">${p.supplier.phone ? waSupplier(p, false) + waSupplier(p, true) : '<span class="muted" style="font-size:12.5px">Add this supplier\'s number under Suppliers to message them.</span>'}
      <button class="btn btn--dark btn--sm" data-recv="${p.id}">Mark received</button><button class="btn btn--sm btn--ghost" data-cancelpo="${p.id}">Cancel</button></div>` : ''}</div>`;
}
function viewMaterial(){
  const head = '<h1 class="h1">Material ordered</h1>';
  if (!materialAllowed()) return `${head}<p class="sub">Material is handled by the owner, or by whoever has "Order received", "Material ordered" or "Material ready" as a duty today.</p>`;
  const M = DB.material, jobs = openJobs();
  const unchecked = jobs.filter(j => j.items.some(i => !i.purchase && !i.source));
  const toOrder = jobs.filter(j => j.items.some(i => !i.purchase && i.source === 'supplier'));
  const ordered = M.purchases.filter(p => p.status === 'ordered'), received = M.purchases.filter(p => p.status === 'received');
  const count = list => list.length ? ` <span class="pill">${list.length}</span>` : '';
  const tabs = [['check', 'Check stock', count(unchecked)], ['order', 'On order', count(toOrder)], ['ordered', 'Ordered', count(ordered)], ['received', 'Received', ''], ['suppliers', 'Suppliers', '']];
  let body;
  if (state.matTab === 'check') body = `<p class="sub">Items nobody has checked yet. Mark each one in stock, or on order from a supplier.</p>
    ${unchecked.map(j => `<div class="card sec" style="margin-top:12px">${jobHead(j)}<ul class="worklist">${j.items.filter(i => !i.purchase && !i.source).map(i => `<li><span>${esc(itemLine(i))}</span><span class="srcbtns"><button class="btn btn--sm" data-src="${i.id}:stock">In stock</button><button class="btn btn--sm" data-src="${i.id}:supplier">On order</button></span></li>`).join('')}</ul></div>`).join('')
      || emptyCard('Everything is checked.')}`;
  else if (state.matTab === 'order') body = `<p class="sub">Items to buy, by customer order. Tick the ones going to one supplier, then place the purchase.</p>
    ${toOrder.map(j => `<div class="card sec" style="margin-top:12px">${jobHead(j)}<ul class="worklist">${j.items.filter(i => !i.purchase && i.source === 'supplier').map(i => `<li><label class="pick"><input type="checkbox" data-pick="${i.id}" ${state.picked[i.id] ? 'checked' : ''}> ${esc(itemLine(i))}</label><button class="btn btn--sm btn--ghost" data-src="${i.id}:stock">In stock after all</button></li>`).join('')}</ul></div>`).join('')
      || emptyCard('Nothing to order.', 'Items marked "On order" appear here until they are on a purchase.')}
    ${toOrder.length ? `<div class="card sec" style="margin-top:14px"><b>Place a purchase</b>
      ${M.suppliers.length ? `<div class="form" style="grid-template-columns:repeat(3,1fr);margin-top:12px">
        <label class="f">Supplier<select id="po-supplier">${M.suppliers.map(s => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></label>
        <label class="f">Expected on (optional)<input type="date" id="po-expected"></label>
        <label class="f">Note for the supplier (optional)<input id="po-note" maxlength="300" placeholder="e.g. deliver to the godown before 11 am"></label></div>
        <div class="row" style="margin-top:12px"><button class="btn btn--gold" data-place>Place purchase with the ticked items</button></div>`
      : '<p class="sub">Add a supplier first, under <a href="#material" data-mattab="suppliers">Suppliers</a>.</p>'}</div>` : ''}`;
  else if (state.matTab === 'ordered') body = `<p class="sub">Purchases waiting to arrive. Mark one received when the material is in, then tick "Material ready" on the orders it was for.</p>
    ${ordered.map(poCard).join('') || emptyCard('Nothing waiting.')}`;
  else if (state.matTab === 'received') body = `<p class="sub">Purchases received in the last two weeks.</p>${received.map(poCard).join('') || emptyCard('Nothing received recently.')}`;
  else body = `<p class="sub">The people WoodStar buys from. A WhatsApp number lets you send them a purchase from your phone.</p>
    <div class="card" style="margin-top:12px;overflow-x:auto"><table class="staff"><thead><tr><th>Name</th><th>WhatsApp number</th><th></th></tr></thead><tbody>
      ${M.suppliers.map(s => `<tr><td><input class="in" maxlength="80" value="${esc(s.name)}" data-supname="${s.id}"></td><td><input class="in" style="width:140px" inputmode="numeric" maxlength="10" value="${esc(s.phone)}" placeholder="10-digit number" data-supphone="${s.id}"></td><td><button class="btn btn--sm" data-supsave="${s.id}">Save</button></td></tr>`).join('') || '<tr><td colspan="3" class="muted">No suppliers yet.</td></tr>'}</tbody></table></div>
    <div class="card sec" style="margin-top:14px"><b>Add a supplier</b><div class="form supadd" style="margin-top:12px">
      <label class="f">Name<input id="sup-name" maxlength="80" placeholder="e.g. Sharma Traders" autocomplete="off"></label>
      <label class="f">WhatsApp number (optional)<input id="sup-phone" inputmode="numeric" maxlength="10" placeholder="10-digit mobile number"></label>
      <button class="btn btn--dark" data-supadd>Add</button></div></div>`;
  return `${head}<div class="tabs mattabs">${tabs.map(([k, t, c]) => `<button class="${state.matTab === k ? 'on' : ''}" data-mattab="${k}">${t}${c}</button>`).join('')}</div>${body}`;
}
async function materialCall(method, path, body, done){
  try {
    const r = await api(method, path, body);
    if (r && r.allowed !== undefined) DB.material = r;
    if (r && r.no) takeJob(r);
    toast(done); await refresh(true); return r;
  } catch (e) { toast(firstError(e), true); }
}

/* ---- today's team: who does what today, and the message each one gets */
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];       // Monday = 0, as the server counts
const AUTO_SAID = {sent:['ok', 'Sent by itself'], nothing:['', 'Nothing waiting · no message'], no_duty:['', 'No duty today · no message'],
  no_phone:['warn', 'No WhatsApp number · not sent'], failed:['bad', 'Could not send']};
function autoCard(){
  const a = DB.auto; if (!a) return '';
  const problem = !waReady() ? "WoodStar's WhatsApp number is not connected to this dashboard yet."
    : !a.approved ? 'WhatsApp has not approved the "Worker\'s daily work" message yet. Submit it under WhatsApp messages; approval usually takes a day.' : '';
  const days = a.days.map(d => WEEKDAYS[d]).join(', ');
  return `<div class="card sec" style="margin-top:14px">
    <div class="row between"><div><b>Send each worker their work by itself</b><div class="muted" style="font-size:12.5px">Every chosen morning, from WoodStar's WhatsApp number. Only workers with orders waiting at their step get a message.</div></div>
      <button class="btn btn--sm ${a.on ? 'btn--dark' : ''}" data-autoon>${a.on ? 'On' : 'Off'}</button></div>
    <div class="row" style="margin-top:12px;gap:10px;flex-wrap:wrap;align-items:center">
      <label class="f" style="margin:0">Time<select data-autotime>${a.times.map(t => `<option ${t === a.time ? 'selected' : ''}>${t}</option>`).join('')}</select></label>
      <div class="duties" style="margin:0">${WEEKDAYS.map((w, i) => `<button class="duty ${a.days.includes(i) ? 'on' : ''}" data-autoday="${i}">${w}</button>`).join('')}</div></div>
    ${problem ? `<p class="note" style="margin:12px 0 0;background:var(--warn-bg);border-color:#f3d7a6;color:#7a4a00">${problem}</p>`
      : `<p class="muted" style="margin:10px 0 0;font-size:12.5px">${a.on ? `Goes at ${a.time} on ${days || 'no day'}. Change a duty before then and the message follows it.` : 'Off: nothing is sent by itself.'}</p>`}
  </div>`;
}
const autoLine = (w, owner) => {
  const r = DB.auto && DB.auto.today[w.id]; if (!r) return '';
  const [cls, said] = owner && r.status === 'no_duty' ? ['', 'No steps picked · no message'] : AUTO_SAID[r.status] || ['', r.status];
  return `<div class="muted" style="font-size:12.5px;margin-top:6px"><span class="pill ${cls}">${said}${r.status === 'sent' ? ' ' + when(r.at).replace('Today, ', '') : ''}</span>${r.status === 'failed' && r.detail ? ' ' + esc(r.detail) : ''}</div>`;
};
async function saveAuto(change){
  const a = Object.assign({}, DB.auto, change);
  try { takeTeam(await api('PUT', 'roster/auto/', {on:a.on, time:a.time, days:a.days})); render(); }
  catch (err) { toast(firstError(err), true); }
}
function viewTeam(){
  const uncovered = STAGES.filter(s => !onDuty(s.key).length);
  const card = (w, owner) => {
    const d = duties(w.id), work = waitingFor(d.filter(k => k !== 'received')), s = DB.sent[w.id];
    return `<div class="card sec wk">
      <div class="wk__head"><div><div class="wk__name">${esc(w.name)}${owner ? ' <span class="pill">Owner</span>' : ''}</div><div class="muted">${w.phone ? phoneFmt(w.phone) : 'no WhatsApp number'} · ${w.lang === 'hi' ? 'Hindi' : 'English'}</div></div>
        ${owner ? '' : s ? `<span class="pill ok">Sent ${when(s.at).replace('Today, ', '')}</span>` : '<span class="pill warn">Not sent yet</span>'}</div>${autoLine(w, owner)}
      <span class="tag" style="margin-top:12px">${owner ? 'Steps in the morning message' : 'Duty today'}</span>
      ${owner ? '<div class="muted" style="font-size:12.5px;margin-top:4px">The owner ticks every step anyway; these only pick which orders the message lists. Kept until changed.</div>' : ''}
      <div class="duties">${STAGES.map(st => `<button class="duty ${d.includes(st.key) ? 'on' : ''}" data-duty="${w.id}:${st.key}" ${isOwner() ? '' : 'disabled'}>${esc(st.label)}</button>`).join('')}</div>
      <span class="tag" style="margin-top:14px">Orders waiting for ${esc(w.name)} (${work.length})</span>
      <ul class="worklist">${work.map(j => `<li><span><a href="#job/${j.no}" data-open="${j.no}"><b>${j.no}</b></a> ${esc(j.customer.name)} — ${esc(nextStage(j).label)}</span><span class="muted">${esc(j.mode)}</span></li>`).join('') || '<li class="muted">Nothing waiting right now.</li>'}</ul>
      ${isOwner() || w.id === ME.id ? `<span class="tag" style="margin-top:14px">Message ${esc(w.name)} gets</span>
      <div class="bubble">${esc(workMessage(w))}<small>WhatsApp · daily work</small></div>` : ''}
      ${isOwner() && !owner ? `<div class="row" style="margin-top:12px">${w.phone ? `<a class="btn btn--wa btn--sm" href="https://wa.me/91${esc(w.phone)}?text=${encodeURIComponent(workMessage(w))}" target="_blank" rel="noopener" data-sentone="${w.id}">Send to ${esc(w.name)} on WhatsApp</a>` : '<span class="muted" style="font-size:12.5px">Add a WhatsApp number under Staff &amp; logins to send this.</span>'}</div>` : ''}
    </div>`; };
  const cards = (isOwner() ? DB.owners.map(o => card(o, true)) : []).concat(DB.workers.map(w => card(w))).join('');
  return `<div class="row between"><div><h1 class="h1">Today's team</h1><p class="sub">${dayLabel(new Date())} · ${DB.workers.length} worker${DB.workers.length === 1 ? '' : 's'}. ${isOwner() ? 'Tap a duty to give it or take it away; each worker ticks only the steps of their duty. Tomorrow starts with today\'s duties.' : 'Your duty for today is set by the owner.'}</p></div>
    ${isOwner() ? '<button class="btn" data-view="staff">Staff &amp; logins</button>' : ''}</div>
  ${DB.workers.length && uncovered.length ? `<p class="note" style="margin:14px 0 0;background:var(--warn-bg);border-color:#f3d7a6;color:#7a4a00"><b>Nobody is on ${uncovered.map(s => s.label).join(', ')} today.</b> Orders waiting for ${uncovered.length === 1 ? 'that step' : 'those steps'} can only be ticked by the owner.</p>` : ''}
  ${isOwner() ? autoCard() + '<p class="note" style="margin:14px 0 0">"Send to … on WhatsApp" opens WhatsApp on this phone with the message ready, one worker at a time — for a day the automatic message is off, or to send again after changing a duty.</p>' : ''}
  ${cards ? `<div class="team">${cards}</div>` : ''}
  ${DB.workers.length ? '' : `<div class="card sec" style="margin-top:16px"><b>No workers yet.</b><p class="sub">${isOwner() ? 'Add each worker under Staff &amp; logins; they then appear here to be given a duty.' : ''}</p></div>`}`;
}

/* ---- WhatsApp wording */
function checkWording(key, text){
  const T = TEMPLATE_DEFAULTS[key], used = [...text.matchAll(/\{(\w+)\}/g)].map(m => m[1]);
  const unknown = used.filter(b => !T.blanks.includes(b));
  if (unknown.length) return `{${unknown[0]}} is not one of the blanks.`;
  const missing = T.required.filter(b => !used.includes(b));
  if (missing.length) return `It must include {${missing[0]}}.`;
  const repeated = T.blanks.filter(b => used.filter(u => u === b).length > 1);
  if (repeated.length) return `Use {${repeated[0]}} only once — WhatsApp needs each blank to appear just once.`;
  if (/^\s*\{/.test(text) || /\}\s*$/.test(text)) return 'It cannot begin or end with a blank — WhatsApp refuses that.';
  if (text.trim().length < 30) return 'Too short — at least 30 characters.';
  if (text.trim().length > 700) return 'Too long — at most 700 characters.';
  return '';
}
const tplSample = () => ({name:'Ramesh', date:new Date().toLocaleDateString('en-IN', {day:'numeric', month:'long'}), duty:'Order material from suppliers', orders:'WS-1045 Priya Agarwal; WS-1046 Suresh Kumawat', shop:SHOP.name,
  order:'WS-1043', status:'Material ready', link:location.origin + '/t/…',
  delivered:'Plywood: Excelent · 12 mm · 7 × 3 ft — 40 of 70 sheets', pending:'Plywood: Excelent · 12 mm · 7 × 3 ft — 30 sheets; Laminate: Liner o/w · 0.92 mm — 50 sheets (on order)'});
const SENT_BY_NUMBER = ['thanks', 'update', 'work', 'part', 'birthday', 'anniversary'];             // these go from the shop's number, so WhatsApp must approve them
const APPROVAL = {not_submitted:['warn', 'Not sent for approval'], pending:['info', "Waiting for WhatsApp's approval"], approved:['ok', 'Approved by WhatsApp'],
  rejected:['bad', 'Rejected by WhatsApp'], failed:['bad', 'Could not be submitted']};
function viewMessages(){
  if (!isOwner()) return '<h1 class="h1">WhatsApp messages</h1><p class="sub">Only the owner can change the wording.</p>';
  const wa = DB.whatsapp || {messages:{}};
  const block = key => { const T = TEMPLATE_DEFAULTS[key], lang = state.tplLang[key], saved = wording(key, lang), text = state.tplDraft[key + lang] ?? saved, problem = checkWording(key, text);
    const a = SENT_BY_NUMBER.includes(key) && wa.messages[key] ? wa.messages[key][lang] : null;
    const canSubmit = a && wa.ready && text === saved && !problem && a.status !== 'pending' && (a.status === 'not_submitted' || a.status === 'failed' || a.status === 'rejected' || a.edited);
    const approval = !a ? '' : `<div class="row" style="margin-top:14px;padding-top:12px;border-top:1px solid var(--line)">
        <span class="pill ${APPROVAL[a.status][0]}">${APPROVAL[a.status][1]}</span>
        ${a.edited && a.status !== 'not_submitted' ? '<span class="pill warn">Wording changed since — submit it again</span>' : ''}
        <button class="btn btn--wa btn--sm" data-wasubmit="${key}" ${canSubmit ? '' : 'disabled'}>Submit to WhatsApp for approval</button></div>
      ${a.reason ? `<p class="err" style="margin:8px 0 0">${esc(a.reason)}</p>` : ''}
      <p class="muted" style="font-size:12.5px;margin:8px 0 0">${!wa.ready ? "Approval starts once the shop's number is connected." : a.status === 'approved' && !a.edited ? 'This is the wording customers are sent.'
        : a.in_use ? 'The earlier approved wording keeps going out until this one is approved.' : 'Nothing can be sent in this language until WhatsApp approves it; the other language is used if that one is approved.'}</p>`;
    return `<div class="card sec" style="margin-top:16px"><div class="row between"><div><b style="font-size:16px">${T.title}</b><div class="muted">Goes to: ${T.to}</div></div>
      <div class="row"><div class="tabs"><button class="${lang === 'en' ? 'on' : ''}" data-tpllang="${key}:en">English</button><button class="${lang === 'hi' ? 'on' : ''}" data-tpllang="${key}:hi">Hindi</button></div>
        <span class="pill ${text === saved ? 'ok' : 'warn'}" data-tplstate="${key}">${text === saved ? (saved === T[lang] ? 'Standard wording' : 'Your wording') : 'Not saved'}</span></div></div>
      <div class="tpl" style="margin-top:14px"><div>
        <label class="f">Wording<textarea rows="5" data-tpl="${key}">${esc(text)}</textarea></label>
        <span class="err" data-tplerr="${key}">${esc(problem)}</span>
        <div class="tag" style="margin:4px 0 6px">Blanks you can use (tap to add)</div>
        <div class="blanks">${T.blanks.map(b => `<button class="blank" data-blank="${key}:${b}">{${b}}</button>`).join('')}</div>
        <div class="row" style="margin-top:12px"><button class="btn btn--dark btn--sm" data-tplsave="${key}">Save wording</button><button class="btn btn--sm" data-tplreset="${key}">Back to the standard wording</button></div>
        ${approval}
      </div><div><span class="tag">Preview</span><div class="bubble" data-tplprev="${key}">${esc(fill(text, tplSample()))}<small>WhatsApp</small></div>
        <p class="muted" style="font-size:12.5px;margin:10px 0 0">${a ? 'Sent from the shop\'s WhatsApp number. A changed wording has to be approved by WhatsApp again before it is used.' : "This wording fills the message when you press a worker's WhatsApp button in Today's team; it opens in your own WhatsApp."}</p></div></div></div>`; };
  const top = !wa.ready
    ? `<p class="note" style="margin:14px 0 0">Sending from the shop's own WhatsApp number is not switched on yet. Until it is, the WhatsApp buttons open WhatsApp on your own phone with the message written, and no thank-you goes by itself.</p>`
    : `<div class="card sec" style="margin-top:14px"><div class="row between"><div><b>The shop's WhatsApp number is connected</b><div class="muted">The thank-you goes by itself when an order is saved. An order update goes only when someone presses the WhatsApp button on an order.</div></div>
        <button class="btn btn--sm" data-warefresh>Check approvals now</button></div>
      <div class="row between" style="margin-top:12px;padding-top:12px;border-top:1px solid var(--line)"><div><b>Customers asking where their order is</b>
        <div class="muted">${wa.via_assistant ? "The assistant on the shop's number does this: a customer who says hi or asks about their order is sent the step it has reached, found by their phone number. Everyone else is answered as usual." : wa.replies_on ? 'Anyone who messages the number is sent the step their order has reached, found by their phone number.' : 'Switch this on and anyone who messages the number is sent the step their order has reached, found by their phone number.'}</div></div>
        ${wa.via_assistant || wa.replies_on ? '<span class="pill ok">On</span>' : `<button class="btn btn--dark btn--sm" data-wareplies ${wa.can_reply ? '' : 'disabled title="Needs WHATSAPP_WEBHOOK_SECRET in the service settings"'}>Switch on</button>`}</div></div>`;
  return `<h1 class="h1">WhatsApp messages</h1><p class="sub">The messages the dashboard writes. Words in {curly brackets} are filled in for each person.</p>
  ${top}
  ${block('thanks')}${block('update')}${block('part')}${block('work')}
  <div class="card sec" style="margin-top:22px"><div class="row between"><div><b style="font-size:16px">Birthday &amp; anniversary wishes</b>
      <div class="muted">Sent by themselves on the day, at the morning-message time, to customers whose dates were entered on an order. Once a year each. WhatsApp counts wishes as marketing messages — ask customers before entering their dates.</div></div>
    <button class="btn btn--sm ${wa.greetings_on ? 'btn--dark' : ''}" data-greet>${wa.greetings_on ? 'On' : 'Off'}</button></div></div>
  ${block('birthday')}${block('anniversary')}`;
}

/* ---- staff & logins (owner) */
function viewStaff(){
  if (!isOwner()) return '<h1 class="h1">Staff &amp; logins</h1><p class="sub">Only the owner can manage accounts.</p>';
  const rows = (DB.staff || []).map(u => `<tr class="${u.is_active ? '' : 'off'}">
      <td><b>${esc(u.name)}</b><br><span class="muted">${esc(u.username)}</span></td>
      <td><select data-staff="${u.id}:role">${BOOT.roles.map(([k, t]) => `<option value="${k}" ${u.role === k ? 'selected' : ''}>${t}</option>`).join('')}</select></td>
      <td><input class="in" style="width:130px" inputmode="numeric" maxlength="10" value="${esc(u.phone)}" placeholder="10-digit number" data-staff="${u.id}:phone"></td>
      <td><select data-staff="${u.id}:lang">${BOOT.langs.map(([k, t]) => `<option value="${k}" ${u.lang === k ? 'selected' : ''}>${t}</option>`).join('')}</select></td>
      <td>${u.is_active ? '<span class="pill ok">Can sign in</span>' : '<span class="pill">Switched off</span>'}</td>
      <td style="white-space:nowrap"><button class="btn btn--sm" data-staffpass="${u.id}">New password</button> <button class="btn btn--sm btn--ghost" data-staffactive="${u.id}">${u.is_active ? 'Switch off' : 'Switch on'}</button></td></tr>`).join('');
  return `<div class="row between"><div><h1 class="h1">Staff &amp; logins</h1><p class="sub">Everyone who can sign in. An <b>Owner</b> sees money, sets duties and manages accounts; a <b>Worker</b> ticks the steps of the duty they are given in Today's team.</p></div>
    <button class="btn" data-view="team">Today's team</button></div>
  <div class="card" style="margin-top:16px;overflow-x:auto"><table class="staff">
    <thead><tr><th>Name / username</th><th>Role</th><th>WhatsApp number</th><th>Message language</th><th>Status</th><th></th></tr></thead>
    <tbody>${DB.staff ? rows : '<tr><td colspan="6" class="muted">Loading…</td></tr>'}</tbody></table></div>
  <div class="card sec" style="margin-top:16px"><b>Add a person</b>
    <div class="form" style="grid-template-columns:repeat(3,1fr);margin-top:12px">
      <label class="f">Name<input id="s-name" placeholder="e.g. Ramesh" maxlength="80" autocomplete="off"></label>
      <label class="f">Username (to sign in)<input id="s-username" placeholder="e.g. ramesh" autocapitalize="none" autocomplete="off" maxlength="30"></label>
      <label class="f">Password (8 or more characters)<input id="s-password" type="text" autocomplete="off" maxlength="128"></label>
      <label class="f">Role<select id="s-role">${BOOT.roles.slice().reverse().map(([k, t]) => `<option value="${k}">${t}</option>`).join('')}</select></label>
      <label class="f">WhatsApp number<input id="s-phone" inputmode="numeric" maxlength="10" placeholder="10-digit mobile number"></label>
      <label class="f">Message language<select id="s-lang">${BOOT.langs.slice().reverse().map(([k, t]) => `<option value="${k}">${t}</option>`).join('')}</select></label>
    </div>
    <div class="row" style="margin-top:12px"><button class="btn btn--dark" data-staffadd>Add and let them sign in</button><span class="err" id="s-err"></span></div>
    <p class="muted" style="font-size:12.5px;margin:10px 0 0">Tell them their username and password yourself. A person who leaves is switched off, not deleted, so the audit trail keeps their name.</p></div>`;
}
async function patchStaff(id, body, done){
  try { const u = await api('PATCH', `staff/${id}/`, body); DB.staff = DB.staff.map(x => x.id === u.id ? u : x); toast(done || 'Saved.'); await refresh(true); }
  catch (e) { toast(firstError(e), true); }
  render();
}

function printJob(no){
  const j = DB.jobs.find(x => x.no === no);
  $('#print').innerHTML = `<div class="pc"><div style="display:flex;justify-content:space-between"><div><h2>${esc(SHOP.name)}</h2><div>${esc(SHOP.address)} · ${esc(SHOP.phone)}</div></div><div style="text-align:right"><h2>${j.no}</h2><div>${new Date(j.createdAt).toLocaleDateString('en-IN')}</div></div></div>
    <p><b>Customer:</b> ${esc(j.customer.name)} · ${phoneFmt(j.customer.phone)}<br><b>Site:</b> ${esc(j.site || '—')} · <b>${esc(j.mode)}</b> · promised ${new Date(j.due).toLocaleDateString('en-IN')}</p>
    <table style="width:100%;border-collapse:collapse"><tr><th>Category</th><th>Brand</th><th>Thickness</th><th>Size / pack</th><th>Qty</th></tr>
    ${j.items.map(i => `<tr><td>${cat(i.cat).label}</td><td>${esc(i.brand || '—')}</td><td>${esc(i.thickness || '—')}</td><td>${esc(i.size || i.pack || '—')}</td><td>${i.qty} ${unitOf(i)}</td></tr>`).join('')}</table>
    ${j.notes ? `<p><b>Notes:</b> ${esc(j.notes)}</p>` : ''}
    <table style="width:100%;border-collapse:collapse;margin-top:10px"><tr>${STAGES.map(s => `<th>${s.label}</th>`).join('')}</tr><tr>${STAGES.map(s => `<td style="height:34px">${j.stages[s.key] ? '✓ ' + esc(j.stages[s.key].by) : ''}</td>`).join('')}</tr></table>
    <p style="margin-top:10px">Track your order: ${esc(trackUrl(j))}</p></div>`;
  print();
}

/* ================================================================
   Router + events
================================================================= */
function render(){
  nav();
  if (!loaded) return;
  const v = state.view;
  $('#app').innerHTML = v === 'board' ? viewBoard() : v === 'list' ? viewList() : v === 'job' ? viewJob() : v === 'new' || v === 'edit' ? viewNew() : v === 'material' ? viewMaterial() : v === 'team' ? viewTeam() : v === 'chats' ? viewChats() : v === 'messages' ? viewMessages() : v === 'reports' ? viewReports() : v === 'directory' ? viewDirectory() : v === 'customer' ? viewCustomer() : viewStaff();
  const m = $('#msgs'); if (m) m.scrollTop = m.scrollHeight;               // a chat opens at its newest message
}
function fromHash(){
  const [v, j] = location.hash.replace('#', '').split('/');
  state.view = ['board', 'list', 'job', 'new', 'material', 'team', 'chats', 'messages', 'staff', 'reports', 'directory', 'customer'].includes(v) ? v : v === 'edit' && j ? 'job' : 'board';
  state.job = j || null;
  if (state.view === 'job' && state.job) loadJob(state.job);
  if (state.view === 'staff') loadStaff();
  if (state.view === 'reports') loadReports();
  if (state.view === 'directory') loadDirectory();
  if (state.view === 'customer') loadCustomer(state.job);
  if (state.view === 'chats') openChats(state.job);
  render();
}
$('#q').addEventListener('input', e => { state.q = e.target.value; if (!['board', 'list'].includes(state.view)) state.view = 'list'; render(); });
document.addEventListener('input', e => {
  if (e.target.id === 'chat-reply') { chat.draft = e.target.value; return; }
  if (e.target.id === 'dir-q') { state.dirQ = e.target.value; const l = $('#dir-list'); if (l && DB.directory) l.innerHTML = directoryRows(); return; }
  if (e.target.dataset.dq) { state.dq[e.target.dataset.dq] = e.target.value; return; }   // kept across a background repaint
  if (e.target.id === 'f-phone' && state.view === 'new' && /^[6-9]\d{9}$/.test(e.target.value.trim())) { knownCustomer(e.target.value.trim()); return; }
  const key = e.target.dataset.tpl; if (!key) return;                       // live preview while the wording is typed
  const lang = state.tplLang[key], saved = wording(key, lang); state.tplDraft[key + lang] = e.target.value;
  $(`[data-tplerr="${key}"]`).textContent = checkWording(key, e.target.value);
  $(`[data-tplprev="${key}"]`).innerHTML = esc(fill(e.target.value, tplSample())) + '<small>WhatsApp</small>';
  const pill = $(`[data-tplstate="${key}"]`); pill.textContent = e.target.value === saved ? 'Saved' : 'Not saved'; pill.className = 'pill ' + (e.target.value === saved ? 'ok' : 'warn');
});
document.addEventListener('change', e => {
  if (e.target.dataset.pick) { state.picked[e.target.dataset.pick] = e.target.checked; return; }
  if ('autotime' in e.target.dataset) { saveAuto({time:e.target.value}); return; }
  const s = e.target.dataset.staff; if (!s) return;
  const [id, field] = s.split(':'), value = e.target.value.trim();
  if (field === 'phone' && value && !/^[6-9]\d{9}$/.test(value)) { toast('Enter a 10-digit mobile number.', true); return; }
  patchStaff(+id, {[field]:value});
});
document.addEventListener('click', async e => {
  const t = e.target.closest('[data-view],[data-open],[data-tick],[data-add],[data-additem],[data-chat],[data-chatback],[data-chatsend],[data-chatorder],[data-remove],[data-create],[data-clear],[data-print],[data-all],[data-pay],[data-duty],[data-sentone],[data-tpllang],[data-blank],[data-tplsave],[data-tplreset],[data-wasend],[data-wasubmit],[data-warefresh],[data-wareplies],[data-staffadd],[data-staffpass],[data-staffactive],[data-mattab],[data-src],[data-place],[data-recv],[data-cancelpo],[data-supadd],[data-supsave],[data-autoon],[data-autoday],[data-deljob],[data-editjob],[data-delopen],[data-deledit],[data-delcancel],[data-delsave],[data-dqall],[data-delrm],[data-greet],[data-bperiod],[data-rperiod],[data-bscope],[data-older],[data-cust],[data-custedit],[data-custsave],[data-custnew]');
  if (!t) return;
  const d = t.dataset;
  if (d.view) { e.preventDefault(); readDraft(); return go(d.view); }
  if ('autoon' in d) return saveAuto({on:!DB.auto.on});
  if (d.autoday) { const n = +d.autoday, days = DB.auto.days.includes(n) ? DB.auto.days.filter(x => x !== n) : [...DB.auto.days, n].sort(); return saveAuto({days}); }
  if (d.mattab) { e.preventDefault(); state.matTab = d.mattab; state.placed = null; return render(); }
  if ('delopen' in d) { state.deliver = currentJob().no; state.deliverEdit = null; state.dq = {}; return render(); }
  if (d.deledit) {                                                // reopen a saved delivery with its own quantities
    const j = currentJob(), dv = (j.deliveries || []).find(x => x.id === +d.deledit); if (!dv) return;
    state.deliver = j.no; state.deliverEdit = dv.id; state.dq = Object.fromEntries(dv.lines.map(l => [l.item_id, String(l.qty)]));
    return render();
  }
  if ('delcancel' in d) { if (e.target !== t) return; state.deliver = state.deliverEdit = null; return render(); }   // a click inside the box is not a click on its backdrop
  if (d.dqall) { const [id, n] = d.dqall.split(':'); $(`[data-dq="${id}"]`).value = state.dq[id] = n; return; }
  if (d.delsave) {
    const editing = state.deliverEdit, notify = !!($('#dq-notify') || {}).checked;
    const all = [...document.querySelectorAll('[data-dq]')].map(inp => ({item_id:+inp.dataset.dq, qty:Math.max(0, Math.round(+inp.value || 0)), had:+inp.dataset.had || 0}));
    const lines = editing ? all.filter(l => l.qty !== l.had) : all.filter(l => l.qty);
    if (!lines.length) return toast(editing ? 'Nothing was changed.' : 'Enter how many of each item are going now.', true);
    if (editing && !all.some(l => l.qty) && !confirm('Every quantity is 0, so this delivery will be removed. Go ahead?')) return;
    t.disabled = true;
    try {
      const body = {lines:lines.map(({item_id, qty}) => ({item_id, qty})), notify};
      const j = editing ? await api('PATCH', `deliveries/${editing}/`, body) : await api('POST', `jobs/${d.delsave.replace(/\D/g, '')}/deliveries/`, body);
      takeJob(j); state.deliver = state.deliverEdit = null;
      const n = j.notice || {}, done = !editing ? 'Delivery saved' : (j.deliveries || []).some(x => x.id === editing) ? 'Delivery changed' : 'Delivery removed';
      toast(!n.asked ? `${done}.` : n.sent ? `${done} — ${j.customer.name} told on WhatsApp.` : `${done}. WhatsApp not sent: ${n.reason}`, n.asked && !n.sent);
      render(); refresh(true);
    } catch (err) { t.disabled = false; toast(firstError(err), true); }
    return;
  }
  if (d.delrm) {
    if (!confirm('Remove this delivery? Its quantities go back to "still to come". The customer is not told.')) return;
    try { takeJob(await api('DELETE', `deliveries/${d.delrm}/`)); toast('Delivery removed.'); render(); } catch (err) { toast(firstError(err), true); }
    return;
  }
  if (d.src) {
    const [id, source] = d.src.split(':'); t.disabled = true;
    await materialCall('PUT', `items/${id}/source/`, {source}, source === 'stock' ? 'Marked in stock.' : 'Marked on order.');
    return render();
  }
  if ('place' in d) {
    const ids = Object.keys(state.picked).filter(k => state.picked[k] && document.querySelector(`[data-pick="${k}"]`)).map(Number);
    if (!ids.length) return toast('Tick the items going to this supplier.', true);
    t.disabled = true;
    const r = await materialCall('POST', 'purchases/', {supplier_id:+$('#po-supplier').value, item_ids:ids, expected:$('#po-expected').value || null, note:$('#po-note').value.trim()}, 'Purchase placed. Send it to the supplier on WhatsApp.');
    if (r) { state.picked = {}; state.placed = r.placed; state.matTab = 'ordered'; }
    return render();
  }
  if (d.recv) {
    if (!confirm('Has all of this material arrived? Tick "Material ready" on each order yourself when it is ready.')) return;
    t.disabled = true; await materialCall('POST', `purchases/${d.recv}/received/`, undefined, 'Marked received.'); return render();
  }
  if (d.cancelpo) {
    if (!confirm('Cancel this purchase? Its items go back on the On order list.')) return;
    t.disabled = true; await materialCall('DELETE', `purchases/${d.cancelpo}/`, undefined, 'Purchase cancelled.'); return render();
  }
  if ('supadd' in d || d.supsave) {
    const name = (d.supsave ? $(`[data-supname="${d.supsave}"]`) : $('#sup-name')).value.trim();
    const phone = (d.supsave ? $(`[data-supphone="${d.supsave}"]`) : $('#sup-phone')).value.trim();
    if (!name) return toast('Enter the supplier\'s name.', true);
    if (phone && !/^[6-9]\d{9}$/.test(phone)) return toast('Enter a 10-digit mobile number.', true);
    await materialCall(d.supsave ? 'PATCH' : 'POST', d.supsave ? `suppliers/${d.supsave}/` : 'suppliers/', {name, phone}, d.supsave ? 'Saved.' : `${name} added.`);
    return render();
  }
  if (d.open) { e.preventDefault(); return go('job', d.open); }
  if (d.tick) return toggle(currentJob(), d.tick);
  if (d.add || 'additem' in d) {                                            // a category button, or "+ Add item" with the kind picked beside it
    const c = cat(d.add || $('#add-cat').value), it = {cat:c.key}; readDraft();
    c.fields.forEach(f => it[f] = ''); formDraft().items.push(it); state.lastCat = c.key; render();
    const rows = document.querySelectorAll('[data-line]'); rows[rows.length - 1].querySelector('input').focus(); return; }
  if (d.remove) { readDraft(); formDraft().items.splice(+d.remove, 1); return render(); }
  if (d.editjob) { const j = currentJob(); if (!j) return; state.edit = editDraft(j); return go('edit', j.no); }
  if ('create' in d) return createJob(t);
  if ('clear' in d) { state.draft = null; return render(); }
  if (d.print) return printJob(d.print);
  if (d.deljob) {
    const j = currentJob();
    if (!j || !confirm(`Delete ${j.no} (${j.customer.name}) for good? Its items, steps and history are erased, and the customer's tracking link stops showing it. This cannot be undone.`)) return;
    t.disabled = true;
    try {
      await api('DELETE', `jobs/${j.no.replace(/\D/g, '')}/`);
      DB.jobs = DB.jobs.filter(x => x.no !== j.no); state.detail = null;
      toast(`${j.no} deleted.`); go('list'); refresh(true);
    } catch (err) { t.disabled = false; toast(firstError(err), true); }
    return;
  }
  if ('all' in d) { e.preventDefault(); state.all = !state.all; return refresh(); }
  if ('pay' in d) {
    const amount = +$('#p-amount').value || 0, advance = +$('#p-advance').value || 0;
    if (amount < 0 || advance < 0) return toast('Amounts cannot be negative.', true);
    try { takeJob(await api('PATCH', `jobs/${state.job.replace(/\D/g, '')}/`, {amount, advance})); toast('Payment saved.'); } catch (err) { toast(firstError(err), true); }
    return render();
  }
  if (d.duty) {
    if (!isOwner()) return;
    const [id, key] = d.duty.split(':');
    try { takeTeam(await api('PUT', 'roster/', {user_id:+id, stage:key, on:!duties(id).includes(key)})); } catch (err) { toast(err.message, true); }
    return render();
  }
  if (d.sentone) {                                                          // the link itself opens WhatsApp
    try { takeTeam(await api('POST', 'roster/sent/', {user_ids:[+d.sentone]})); } catch (err) { toast(err.message, true); }
    return render();
  }
  if (d.chat) { e.preventDefault(); return go('chats', d.chat); }
  if ('chatback' in d) return go('chats');
  if ('chatorder' in d) {                                                   // an order for the person in this chat
    const t = chat.thread; state.draft = blankDraft(); state.draft.name = t.name || ''; state.draft.phone = t.phone.slice(-10);
    return go('new');
  }
  if ('chatsend' in d) {
    const body = chat.draft.trim(), id = state.job; if (!body) return;
    t.disabled = true;
    try { const sent = await api('POST', `chats/${id}/reply/`, {body}); if (chat.thread && chat.thread.id === id) chat.thread.messages.push(sent); chat.draft = ''; loadChats(true); }
    catch (err) { toast(err.message, true); }
    return render();
  }
  if (d.wasend) {                                                           // from the shop's number, now
    const j = currentJob(); t.disabled = true;
    try { takeJob(await api('POST', `jobs/${j.number}/messages/`, {kind:d.wasend})); toast(d.wasend === 'thanks' ? `Thank-you sent to ${j.customer.name}` : `Update sent to ${j.customer.name}: ${statusOf(j).label}`); }
    catch (err) { toast(err.message, true); loadJob(j.no, true); }
    return render();
  }
  if (d.wasubmit || 'warefresh' in d || 'wareplies' in d) {
    if ('wareplies' in d && !confirm("Switch this on only if this WhatsApp number is used for WoodStar alone.\n\nEvery message sent to the number will be answered from here with the sender's order status. Continue?")) return;
    const path = d.wasubmit ? `whatsapp/templates/${d.wasubmit}/${state.tplLang[d.wasubmit]}/submit/` : 'warefresh' in d ? 'whatsapp/refresh/' : 'whatsapp/replies/';
    t.disabled = true;
    try { const r = await api('POST', path); DB.templates = r.templates; DB.whatsapp = r.whatsapp; toast(d.wasubmit ? 'Sent to WhatsApp for approval. It usually answers within a few hours.' : 'warefresh' in d ? 'Approvals checked.' : 'Replies are on.'); }
    catch (err) { toast(err.message, true); await refresh(true); }
    return render();
  }
  if (d.bscope) { try { localStorage.setItem('wsBoardScope', d.bscope); } catch (err) {} state.showOlder = false; return render(); }
  if ('older' in d) { e.preventDefault(); state.showOlder = !state.showOlder; return render(); }
  if (d.cust) { e.preventDefault(); return go('customer', d.cust); }
  if ('custedit' in d) { state.custEdit = !state.custEdit; return render(); }
  if ('custsave' in d) {
    const name = $('#c-name').value.trim(), address = $('#c-address').value.trim();
    if (!name) return toast('Enter a name.', true);
    t.disabled = true;
    try { DB.customer = await api('PATCH', `directory/${state.job}/`, {name, address}); DB.directory = null; state.custEdit = false; toast('Saved.'); }
    catch (err) { t.disabled = false; toast(firstError(err), true); }
    return render();
  }
  if ('custnew' in d) {
    const c = DB.customer.customer;
    state.draft = {...blankDraft(), name:c.name, phone:c.phone, site:c.address || '', bday:c.birthday || '', anniv:c.anniversary || ''};
    return go('new');
  }
  if (d.bperiod) { try { localStorage.setItem('wsBoardPeriod', d.bperiod); } catch (err) {} return render(); }
  if (d.rperiod) { state.rperiod = d.rperiod; DB.reports = null; loadReports(); return render(); }
  if ('greet' in d) {
    t.disabled = true;
    try { const r = await api('PUT', 'whatsapp/greetings/', {on:!(DB.whatsapp || {}).greetings_on}); DB.templates = r.templates; DB.whatsapp = r.whatsapp; toast(r.whatsapp.greetings_on ? 'Wishes switched on.' : 'Wishes switched off.'); }
    catch (err) { toast(firstError(err), true); }
    return render();
  }
  if (d.tpllang) { const [key, lang] = d.tpllang.split(':'); state.tplLang[key] = lang; return render(); }
  if (d.blank) { const [key, b] = d.blank.split(':'), ta = $(`[data-tpl="${key}"]`);
    const at = ta.selectionStart ?? ta.value.length; ta.value = ta.value.slice(0, at) + `{${b}}` + ta.value.slice(ta.selectionEnd ?? at);
    ta.dispatchEvent(new Event('input', {bubbles:true})); ta.focus(); return; }
  if (d.tplsave) {
    const key = d.tplsave, lang = state.tplLang[key], text = $(`[data-tpl="${key}"]`).value, problem = checkWording(key, text);
    if (problem) return toast(problem, true);
    try { DB.templates = await api('PUT', `templates/${key}/${lang}/`, {body:text}); delete state.tplDraft[key + lang]; toast('Wording saved.'); } catch (err) { toast(firstError(err), true); }
    return render();
  }
  if (d.tplreset) {
    const key = d.tplreset, lang = state.tplLang[key];
    try { DB.templates = await api('DELETE', `templates/${key}/${lang}/`); delete state.tplDraft[key + lang]; toast('Back to the standard wording.'); } catch (err) { toast(err.message, true); }
    return render();
  }
  if ('staffadd' in d) {
    const v = id => $(id).value.trim(), body = {name:v('#s-name'), username:v('#s-username'), password:$('#s-password').value, role:v('#s-role'), phone:v('#s-phone'), lang:v('#s-lang')};
    const problem = !body.name ? 'Enter their name.' : !/^[a-zA-Z0-9_.-]{3,30}$/.test(body.username) ? 'Username: 3–30 letters, numbers, dots, dashes or underscores.'
      : body.password.length < 8 ? 'The password needs 8 or more characters.' : body.phone && !/^[6-9]\d{9}$/.test(body.phone) ? 'Enter a 10-digit mobile number.' : '';
    if (problem) return $('#s-err').textContent = problem;
    try { const u = await api('POST', 'staff/', body); DB.staff = (DB.staff || []).concat(u).sort((a, b) => a.name.localeCompare(b.name)); toast(`${u.name} can now sign in.`); await refresh(true); render(); }
    catch (err) { $('#s-err').textContent = firstError(err); }
    return;
  }
  if (d.staffpass) {
    const u = DB.staff.find(x => x.id === +d.staffpass), pw = prompt(`New password for ${u.name} (8 or more characters):`);
    if (pw === null) return;
    if (pw.length < 8) return toast('The password needs 8 or more characters.', true);
    return patchStaff(u.id, {password:pw}, `Password changed for ${u.name}.`);
  }
  if (d.staffactive) {
    const u = DB.staff.find(x => x.id === +d.staffactive);
    if (u.is_active && !confirm(`Switch off ${u.name}'s login? They will be signed out and taken off the team.`)) return;
    return patchStaff(u.id, {is_active:!u.is_active}, u.is_active ? `${u.name} can no longer sign in.` : `${u.name} can sign in again.`);
  }
});
// Ctrl+Enter sends a chat reply; plain Enter keeps writing
document.addEventListener('keydown', e => { if (e.target.id === 'chat-reply' && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('[data-chatsend]').click(); } });
addEventListener('hashchange', () => { const want = location.hash.replace('#', ''); if (want !== `${state.view}${state.job ? '/' + state.job : ''}`) fromHash(); });
// stay in step with the other phones and the counter computer
setInterval(() => { if (document.visibilityState === 'visible') refresh(true); }, REFRESH_MS);
// chats move faster than orders: while that screen is open, look every few seconds; otherwise just keep the count fresh
setInterval(() => {
  if (document.visibilityState !== 'visible' || !chatsOn()) return;
  if (state.view === 'chats') { loadChats(true); if (state.job) loadChat(state.job, true); }
}, 8000);
setInterval(() => { if (document.visibilityState === 'visible' && state.view !== 'chats') loadChats(true); }, 60000);
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') refresh(true); });

fromHash();
refresh().then(() => {
  if (state.view === 'job' && state.job) loadJob(state.job);
  if (state.view === 'chats') openChats(state.job); else loadChats(true);
});
