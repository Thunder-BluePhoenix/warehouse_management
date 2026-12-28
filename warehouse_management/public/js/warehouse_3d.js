/* Warehouse 3D — Vue 3 (CDN) + Three.js. Ported from Warehouse Theatre 3D v2.0.0 (MIT, (c) 2026 Aravind G)
   Mirrors every feature from wt-app.js v1.0.0
   Depends on: Vue 3 global build + THREE (loaded before this script)

   Warehouse Theatre 3D is used under the MIT License:

   Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
   documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
   rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
   persons to whom the Software is furnished to do so, subject to the following conditions:

   The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
   Software.

   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
   WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
   COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
   OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE. */
(function () {
'use strict';

const { createApp, defineComponent, ref, reactive, computed, watch, onMounted, onUnmounted, nextTick } = Vue;

/* ─────────────────────────────────────────────────────────────
   HELPERS & CONSTANTS
───────────────────────────────────────────────────────────── */
// Fill colours. p = null means "stocked but no capacity/weight limit set" (nothing to measure against);
// p > 100 means over capacity (allowed by the ledger, flagged here).
const NOCAP = 0x64748b, NOCAP_H = '#64748b', OVER = 0x991b1b, OVER_H = '#b91c1c';
const FC  = p => p==null?NOCAP:p>100?OVER:p>=90?0xf87171:p>=70?0xfb923c:p>=40?0xfacc15:0x4ade80;
const FCH = p => p==null?NOCAP_H:p>100?OVER_H:p>=90?'#f87171':p>=70?'#fb923c':p>=40?'#facc15':'#4ade80';
const UCH = ['#60a5fa','#4ade80','#fbbf24','#f87171','#a78bfa','#34d399'];
const fmt  = n => (parseFloat(n)||0).toLocaleString('en-IN',{maximumFractionDigits:1});
const fmtK = n => { n=parseFloat(n)||0; return n>=1000?(n/1000).toFixed(1)+'K':fmt(n); };

// Fill % of a level = its tightest constraint: each UOM with a capacity, and the weight limit if set.
// Not capped at 100 (over-capacity shows). Returns null when nothing is configured to measure against.
function lvFill(lv) {
  const parts = (lv.uoms||[]).filter(u=>u.cap>0).map(u=>u.qty/u.cap*100);
  if (lv.max_kg>0) parts.push((lv.kg||0)/lv.max_kg*100);
  return parts.length ? Math.round(Math.max(...parts)) : null;
}
function lvHasStock(lv) { return (lv.uoms||[]).some(u=>u.qty>0); }
function fillText(lv) { const p=lvFill(lv); return !lvHasStock(lv)&&!p ? 'Empty' : p==null ? 'No capacity' : p+'%'; }
function slotFill(sl) {
  const known = sl.levels.map(lvFill).filter(p=>p!=null);
  if (!known.length) return null;
  if (prof(sl.ws).bay_fill !== 'Share of Levels Used') return Math.max(...known);  // racks: the fullest level
  // stacks of single items (WMS Settings > Slot Colour): amber while any level is free, red only when all are full
  // ponytail: the share is shown through the existing colour bands (70-89 % reads as amber)
  const share = known.reduce((a, p) => a + Math.min(p, 100), 0) / known.length;
  return share >= 100 ? Math.max(...known) : share > 0 ? Math.min(89, Math.max(70, Math.round(share))) : 0;
}
// What is on a level, in a word: its single serial (or that serial's first shown field, e.g. a registration)
function lvTag(lv) {
  const sns = lv.serials || [];
  if (sns.length !== 1) return '';
  return (sns[0].fields && sns[0].fields.length) ? sns[0].fields[0].value : sns[0].sn;
}
// ── Colour by (WMS Settings > Features): Fill, or a view the server colours level by level (api/insights.py) ──
// store.colors = {level: [index in store.legend, text]}; a higher index needs more attention
const hexInt = h => parseInt(h.slice(1), 16);
const byFill = () => !store.colorBy || store.colorBy === 'Fill';
const SPOT = 'Best spot', SPACE_API = 'warehouse_management.api.space.';  // the spots found for one item glow like a view
// Lists filled by the server: {rows:[{title, text, warehouse, floor, slot, move, args, bad}], note, none, act, legend, levels, path}.
// `ask` is a form over the list; its answers go along as arguments. The levels glow while the list is open.
const PANELS = {
  route:{label:'🚶 Walking route', api:'route.get_route'},
  quarantine:{label:'🔬 Waiting for inspection', api:'quarantine.get_waiting'},
  danger:{label:'🧯 Danger check', api:'danger.get_danger'},
  replay:{label:'🕰 Warehouse replay', api:'replay.get_day', slide:'days_back'},
  fit:{label:'📐 Will it fit?', api:'fit.get_fit', ask:[['purchase_order','Purchase Order',{}], ['item_code','or an item',{}], ['qty','Quantity',{type:'number', step:'any', min:0}]]},
  docks:{label:'🚚 Dock appointments', api:'docks.get_appointments'},
  gaps:{label:'🛍 Missing from the shelves', api:'shop.get_gaps'},
  sizes:{label:'👕 Size grid', api:'shop.get_sizes'},
  losses:{label:'🔎 Losses and theft watch', api:'losses.get_losses'},
  story:{label:'📜 Where did it go?', api:'history.get_story', ask:[['code','Item, serial no or batch',{}]]},
};
const LISTS = {...Object.fromEntries(Object.entries(PANELS).map(([k,p])=>[k, p.label.slice(p.label.indexOf(' ')+1)])), problems:'Open problems', owners:'Zone owners', spots:'Find the best spot', bookings:'Booked levels', tidy:'Tidy-up plan'};
const fillHex = lv => lv.shelf ? shelfHex(lv) : FCH(lvFill(lv));  // on a shop's shelf full is good, in a rack it is not
function lvPaint(lv) {  // {on: coloured at all, hex}
  if (byFill()) return {on:!!lv.shelf || lvHasStock(lv), hex:fillHex(lv)};
  const c = store.colors[lv.wh];
  return {on:!!c || lvHasStock(lv), hex:(c && store.legend[c[0]] || {}).color || NOCAP_H};
}
function lvColInt(lv) {  // the same for 3D
  const p = lvPaint(lv);
  return !p.on ? (store.isDark ? 0x101827 : 0xe8edf5) : byFill() && !lv.shelf ? FC(lvFill(lv)) : hexInt(p.hex);
}
const toteIt = t => ({tote:t, c:'🧺 '+t, n:'Tote'});  // a whole tote, dragged as an item is
function lvNote(lv) { const c = !byFill() && store.colors[lv.wh]; return c ? c[1] : ''; }  // e.g. its value
// ── problem pins and zone owners (WMS Settings > Features; api/problems.py, api/owners.py) ──
const PROBLEMS_API = 'warehouse_management.api.problems.', WALL_API = 'warehouse_management.api.wall.';
const pinsAt = (...whs) => store.problems.filter(p=>whs.includes(p.location));
const panelIs = key => store.listOpen===key && store.panel && store.panel.key===key;
const safetyPoints = () => panelIs('danger') ? store.panel.rows.filter(r=>r.point) : [];
const walkPath = () => panelIs('route') && store.panel.path || [];
function openId() { return store.mapMode ? store.mapRoot : store.curGrp && store.curGrp.id; }
function ownerOf(lv) {  // the area this level belongs to, with its person
  const o=store.owners, a=o && o.level_area[lv.wh];
  return a ? o.areas.find(x=>x.warehouse===a) : null;
}
function curWs() {  // the WMS Settings of what is open
  if (!store.mapMode) return store.ws;
  const root = store.mapData && store.mapData.nodes.find(n=>n.id===store.mapData.root);
  return (root && root.ws) || store.defaultWs;
}
function legendItems() {
  const shelf=store.slots.some(s=>s.levels.some(v=>v.shelf)), rack=store.slots.some(s=>s.levels.some(v=>!v.shelf));
  return byFill() ? [...(rack||!shelf ? Object.entries(TONE_CLR).map(([t,c])=>({color:c, label:TONE_NAME[t]})) : []), ...(shelf ? SHELF_CLR.map(([color,label])=>({color,label})) : [])]
    : [...store.legend, {color:NOCAP_H, label:'No data'}];
}
function hasStock(sl) { return sl.levels.some(lvHasStock); }
// Quantities in different UOMs are never added together: {Nos: 12, Kg: 340}
function qtyByUom(levels) {
  const m = {};
  levels.forEach(l=>(l.uoms||[]).forEach(u=>{ if (u.qty) m[u.u]=(m[u.u]||0)+u.qty; }));
  return m;
}
function fmtUoms(m, max=2) {
  const e = Object.entries(m).sort((a,b)=>b[1]-a[1]);
  if (!e.length) return '—';
  const shown = e.slice(0,max).map(([u,q])=>fmtK(q)+' '+u).join(' · ');
  return e.length>max ? shown+' +'+(e.length-max) : shown;
}
function zoneLabel(sl) { return (sl.zone_path||[]).length ? sl.zone_path.join(' › ')+' › ' : ''; }
function lvKey(sl,lv)  { return sl.wh+'__'+lv.wh; }

/* ─────────────────────────────────────────────────────────────
   FRAPPE API  (auto-detect desk vs www)
───────────────────────────────────────────────────────────── */
const API_PREFIX = 'warehouse_management.api.warehouse_3d.';
const SETUP_API_PREFIX = 'warehouse_management.api.warehouse_3d_setup.';

// what the server said, as plain text ('' for nothing)
function serverText(r) {
  try {
    return JSON.parse(r._server_messages).map(m=>new DOMParser().parseFromString(JSON.parse(m).message||'', 'text/html').body.textContent).join(' ');
  } catch(e) { return ''; }
}
function apiCall(fullMethod, args={}) {
  if (window.frappe && frappe.call) {
    return new Promise((res,rej) => frappe.call({
      method: fullMethod, args,
      callback: r => r.exc ? rej(new Error(r.exc)) : res(r.message),
      error: rej,
    }));
  }
  // www / PWA context: always POST with the session CSRF token (write endpoints are POST-only;
  // www/warehouse-3d.html captures the token Frappe injects at its <!-- csrf_token --> marker into WT3D_CSRF).
  const body = {};
  for (const [k,v] of Object.entries(args||{})) {
    if (v !== null && v !== undefined && v !== '') body[k] = v;
  }
  return fetch('/api/method/' + fullMethod, {
    method:'POST', credentials:'same-origin', cache:'no-store',
    headers:{'Accept':'application/json','Content-Type':'application/json','X-Frappe-CSRF-Token':window.WT3D_CSRF || ''},
    body: JSON.stringify(body),
  })
    .then(r => r.json())
    .then(r => {
      const said = serverText(r);
      if (r.message === undefined) throw new Error(said||r.exception||'API error');
      if (said) notify(said, 'orange');  // e.g. a weight limit that only warns
      return r.message;
    });
}

function call(method, args={}) { return apiCall(API_PREFIX + method, args); }
function appVisible() { const a=document.getElementById('wt-app'); return !!(a && a.offsetParent!==null); }
function notify(message, indicator='green') {
  if (window.frappe && frappe.show_alert) { frappe.show_alert({message, indicator}, 5); return; }
  store.toast = {message, indicator};
  clearTimeout(notify._t);
  notify._t = setTimeout(()=>{ store.toast = null; }, 5000);
}
// A WMS Settings by name; without one, the selected floor's, else the default. Each warehouse follows its own,
// else its nearest parent's, else the default (the server sends which as `ws`).
function prof(ws) { return store.profiles[ws || store.ws || store.defaultWs] || {}; }
// Display names of the location roles (WMS Settings > Location Labels, e.g. Pillar for Floor). Only what is shown
// changes: wt_warehouse_type keeps the role values. l() is the lower-case form for use inside a sentence.
// `ws`: the WMS Settings of the warehouse being named, when it is not the selected floor.
function L(role, plural, ws) {
  const s = (prof(ws).labels || {})[role] || role;
  return plural ? (/[^aeiou]y$/i.test(s) ? s.slice(0, -1) + 'ies' : /lf$/i.test(s) ? s.slice(0, -1) + 'ves' : s + 's') : s;
}
function l(role, plural, ws) { return L(role, plural, ws).toLowerCase(); }
function shortWh(wh) { return (wh||'').replace(/\s*-\s*[A-Z0-9]{1,8}$/,''); }
const POLL_MS = 30000;
// Desk live refresh: stock events are published to the floor's own document room (see warehouse_rules),
// so follow the floor on screen. Frappe checks read permission on subscribe and throttles it to 1/s.
function watchFloor(id) {
  if (!(window.frappe && frappe.realtime && frappe.realtime.doc_subscribe)) return;
  if (watchFloor.cur && watchFloor.cur !== id) frappe.realtime.doc_unsubscribe('Warehouse', watchFloor.cur);
  watchFloor.cur = id;
  const subscribe = () => {
    if (watchFloor.cur !== id) return;
    if (frappe.flags.doc_subscribe) { setTimeout(subscribe, 1100); return; }
    frappe.realtime.doc_subscribe('Warehouse', id);
  };
  subscribe();
}  // standalone page refresh (no socket there); desk pages use realtime events
function callSetup(method, args={}) { return apiCall(SETUP_API_PREFIX + method, args); }

/* ─────────────────────────────────────────────────────────────
   CSS  (same as wt-app.js, injected once)
───────────────────────────────────────────────────────────── */
const CSS = `
#wt-app.dark{--wt-bg:#0c0e14;--wt-bg2:#13151e;--wt-bg3:#1a1e2a;--wt-border:rgba(255,255,255,.08);--wt-text:#fff;--wt-text2:rgba(255,255,255,.6);--wt-text3:rgba(255,255,255,.3);--wt-sb:rgba(10,12,18,.96);--wt-card:rgba(255,255,255,.04);--wt-cb:rgba(255,255,255,.08);--wt-accent:#3b82f6;--wt-accent2:#60a5fa;--wt-pill:rgba(255,255,255,.06);--wt-pillb:rgba(255,255,255,.1);--wt-floor:0x0a0c12;--wt-grid:#181c28}
#wt-app.light{--wt-bg:#f0f2f5;--wt-bg2:#fff;--wt-bg3:#f7f9fc;--wt-border:#e2e8f0;--wt-text:#1a202c;--wt-text2:#4a5568;--wt-text3:#a0aec0;--wt-sb:#fff;--wt-card:#fff;--wt-cb:#e2e8f0;--wt-accent:#2563eb;--wt-accent2:#3b82f6;--wt-pill:#eff6ff;--wt-pillb:#dbeafe;--wt-floor:0xf0f2f5;--wt-grid:#dde1e7}
#wt-app{width:100%;height:100%;display:flex;flex-direction:column;background:var(--wt-bg);font-family:-apple-system,"Inter",sans-serif;font-size:12px;color:var(--wt-text);position:relative;overflow:hidden;transition:background .3s}
#wt-app{--wt-sbw:300px}
#wt-sb-grip{position:absolute;top:0;right:0;width:7px;height:100%;cursor:col-resize;z-index:16}
#wt-sb-grip:hover,#wt-sb-grip.on{background:var(--wt-accent);opacity:.45}
#wt-cw{flex:1;position:relative;min-height:0;margin-left:var(--wt-sbw)}
#wt-c{display:block;width:100%;height:100%}
#wt-top{position:absolute;top:0;left:var(--wt-sbw);right:0;display:flex;align-items:center;gap:10px;padding:9px 14px;background:linear-gradient(to bottom,rgba(12,14,20,.97) 55%,transparent);z-index:10;pointer-events:none}
#wt-app.light #wt-top{background:rgba(240,242,245,.95);backdrop-filter:blur(4px)}
#wt-search-wrap{position:relative;pointer-events:all;flex:1;max-width:280px}
#wt-mob-menu{display:none;width:30px;height:30px;border-radius:7px;border:1px solid rgba(255,255,255,.15);background:rgba(255,255,255,.08);cursor:pointer;align-items:center;justify-content:center;font-size:14px;pointer-events:all;flex-shrink:0}
#wt-app.light #wt-mob-menu{border-color:rgba(0,0,0,.12);background:rgba(0,0,0,.05)}
#wt-desk-link{height:28px;padding:0 10px;border-radius:7px;border:1px solid rgba(255,255,255,.15);background:rgba(255,255,255,.08);color:var(--wt-text);font-size:12px;font-weight:600;display:flex;align-items:center;text-decoration:none;white-space:nowrap;pointer-events:all;flex-shrink:0}
#wt-desk-link:hover{background:rgba(255,255,255,.16)}
#wt-app.light #wt-desk-link{border-color:rgba(0,0,0,.12);background:rgba(0,0,0,.05)}
@media(max-width:600px){
  #wt-app{--wt-sbw:0px}
  #wt-top{left:0;flex-wrap:wrap;padding:6px 8px;gap:5px;background:var(--wt-bg);border-bottom:1px solid var(--wt-border)}
  #wt-brand{display:none}
  .wt-sep{display:none}
  #wt-search-wrap{order:3;flex:1 1 100%;max-width:100%}
  .wt-pills{margin-left:0;gap:4px}
  .wt-pill{min-width:38px;padding:2px 6px}
  .wt-pv{font-size:12px}
  .wt-pl{font-size:8px}
  .wt-sw-btn{height:28px;padding:0 10px;font-size:11px}
  #wt-bot{left:0;justify-content:center;padding:8px 10px}
  #wt-hint{display:none}
  #wt-legend{flex-wrap:wrap;justify-content:center;gap:6px 10px}
  #wt-view2d{left:0;top:80px}
  #wt-cw{margin-left:0}
  #wt-sb{width:min(280px,82vw);transform:translateX(-100%);transition:transform .28s cubic-bezier(.34,1.56,.64,1),background .3s}
  #wt-sb.mobile-open{transform:translateX(0)}
  #wt-sb-overlay{display:none;position:absolute;inset:0;background:rgba(0,0,0,.5);z-index:14}
  #wt-sb-overlay.show{display:block}
  #wt-mob-menu{display:flex}
  #wt-dp{width:min(260px,82vw)}
  #wt-cfg-modal{width:min(330px,calc(100vw - 24px))}
  #wt-aisle-picker-box{width:min(340px,calc(100vw - 32px));min-width:0}
  .wt-3d-wrap-mobile{top:52px!important}
}
#wt-aisle-picker{position:absolute;inset:0;background:rgba(0,0,0,.65);z-index:80;display:flex;align-items:center;justify-content:center}
#wt-aisle-picker-box{background:#13151e;border:1px solid rgba(255,255,255,.1);border-radius:14px;padding:20px;min-width:280px;max-width:360px;box-shadow:0 24px 64px rgba(0,0,0,.6);animation:wtCfgIn .2s cubic-bezier(.34,1.56,.64,1)}
.wt-aisle-picker-title{font-size:14px;font-weight:700;color:#fff;margin-bottom:4px}
.wt-aisle-picker-sub{font-size:11px;color:rgba(255,255,255,.35);margin-bottom:14px}
.wt-aisle-gap-btn{width:100%;height:40px;border-radius:8px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);color:#fff;font-size:12px;font-weight:600;cursor:pointer;display:flex;align-items:center;padding:0 14px;gap:10px;margin-bottom:6px;transition:all .15s}
.wt-aisle-gap-btn:hover{background:rgba(59,130,246,.2);border-color:#3b82f6;color:#93c5fd}
.wt-aisle-gap-icon{font-size:16px}
.wt-aisle-cancel{width:100%;height:32px;border-radius:7px;border:1px solid rgba(255,255,255,.1);background:transparent;color:rgba(255,255,255,.4);font-size:11px;cursor:pointer;margin-top:6px}
.wt-aisle-cancel:hover{background:rgba(255,255,255,.06);color:rgba(255,255,255,.7)}
#wt-aisle-ctrl{position:absolute;bottom:60px;left:50%;transform:translateX(-50%);z-index:20;display:none;flex-direction:column;align-items:center;gap:8px;pointer-events:all}
#wt-aisle-ctrl.show{display:flex}
.wt-aisle-pad{display:grid;grid-template-columns:repeat(3,42px);grid-template-rows:repeat(2,42px);gap:5px}
.wt-aisle-key{width:42px;height:42px;border-radius:9px;border:1px solid rgba(255,255,255,.25);background:rgba(15,18,30,.88);color:#fff;font-size:16px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;user-select:none;backdrop-filter:blur(6px);touch-action:none}
.wt-aisle-key{width:36px;height:36px;border-radius:8px;border:1px solid rgba(255,255,255,.2);background:rgba(255,255,255,.1);color:#fff;font-size:13px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;user-select:none;backdrop-filter:blur(4px)}
.wt-aisle-key:active{background:rgba(255,255,255,.25)}
.wt-aisle-key.empty{background:transparent;border:none;pointer-events:none}
#wt-exit-aisle{height:28px;padding:0 14px;border-radius:7px;border:1px solid rgba(248,113,113,.4);background:rgba(248,113,113,.15);color:#f87171;font-size:10px;font-weight:700;cursor:pointer;display:flex;align-items:center;gap:5px}
#wt-exit-aisle:hover{background:rgba(248,113,113,.28)}
#wt-aisle-hint{font-size:9px;color:rgba(255,255,255,.35);text-align:center;line-height:1.6}
#wt-search{width:100%;height:28px;border-radius:7px;border:1px solid var(--wt-border);background:var(--wt-card);color:var(--wt-text);font-size:11px;padding:0 28px 0 28px;outline:none;transition:border-color .15s}
#wt-search::placeholder{color:var(--wt-text3)}
#wt-search:focus{border-color:var(--wt-accent)}
#wt-search-ico{position:absolute;left:8px;top:50%;transform:translateY(-50%);font-size:11px;color:var(--wt-text3);pointer-events:none}
#wt-search-clear{position:absolute;right:7px;top:50%;transform:translateY(-50%);font-size:11px;color:var(--wt-text3);cursor:pointer;background:none;border:none;padding:0;line-height:1}
#wt-search-clear:hover{color:var(--wt-text)}
#wt-hits{position:absolute;top:32px;left:0;width:min(440px,calc(100vw - 32px));max-height:min(560px,70vh);overflow-y:auto;background:var(--wt-bg2);border:1px solid var(--wt-border);border-radius:8px;box-shadow:0 8px 24px rgba(0,0,0,.35);z-index:40}
.wt-found{padding:8px 10px;border-bottom:1px solid var(--wt-border);font-size:12px;color:var(--wt-text)}
.wt-found-hd{display:flex;gap:8px;align-items:flex-start;justify-content:space-between}.wt-found-hd .wt-pb-fix{margin:0;flex:none}.wt-found-hd .wt-hit-where{display:block}
.wt-found-sum{margin:3px 0 4px;color:var(--wt-text2)}.wt-found-sum b{color:var(--wt-text)}
.wt-place{display:flex;gap:8px;width:100%;text-align:left;background:none;border:0;border-radius:5px;padding:4px 6px;color:var(--wt-text);font:inherit;font-size:11px;cursor:pointer}
.wt-place:hover:not(:disabled){background:var(--wt-card)}.wt-place:disabled{cursor:default}
.wt-place b{min-width:38px;text-align:right}.wt-place b.neg{color:#ef4444}.wt-place span{color:var(--wt-text2)}.wt-place i{display:block;font-style:normal;color:#d97706}
.wt-hit-kind{font-size:9px;font-weight:700;color:var(--wt-accent2);text-transform:uppercase}
.wt-hit-where{font-size:10px;color:var(--wt-text2);margin-top:2px}
.wt-hit-more{padding:6px 10px;font-size:10px;color:var(--wt-text3)}
#wt-list{position:absolute;right:0;top:0;bottom:0;width:min(300px,100%);background:var(--wt-bg2);border-left:1px solid var(--wt-border);z-index:21;overflow-y:auto;padding:12px}
.wt-list-hd{display:flex;justify-content:space-between;align-items:center;font-size:14px;margin-bottom:10px}
.wt-list-hd button{width:28px;height:28px;border:none;border-radius:6px;background:var(--wt-card);color:var(--wt-text2);cursor:pointer}
.wt-pb{font-size:11px;line-height:1.45;border:1px solid #f59e0b66;border-left:3px solid #f59e0b;border-radius:6px;padding:7px 9px;margin-bottom:8px;overflow-wrap:anywhere}
.wt-pb.late{border-color:#ef444466;border-left-color:#ef4444}
.wt-pb-open{float:right;text-decoration:none;color:inherit;padding:0 4px}
.wt-pb-where{display:block;border:none;background:none;padding:0;color:var(--wt-accent2);font-weight:700;font-size:11px;cursor:pointer;text-align:left}
.wt-pb-meta{opacity:.7;font-size:10px}p.wt-pb-meta{margin-bottom:8px}
.wt-pb-photos{display:flex;gap:5px;flex-wrap:wrap;margin-top:5px}
.wt-pb-photos img{width:52px;height:52px;object-fit:cover;border-radius:5px;display:block}
.wt-pb-fix{margin:6px 6px 0 0;height:26px;padding:0 10px;border-radius:5px;border:1px solid #16a34a;background:none;color:#16a34a;font-size:11px;font-weight:700;cursor:pointer}
.wt-im-pb{margin-bottom:10px;color:#4a5568}
.wt-own{display:flex;flex-direction:column;gap:2px;width:100%;text-align:left;font-size:12px;color:var(--wt-text);background:var(--wt-card);border:1px solid var(--wt-cb);border-radius:7px;padding:8px 10px;margin-bottom:7px;font-family:inherit}
.wt-list-f{display:grid;gap:8px;margin-bottom:12px;font-size:12px}.wt-list-f label{display:grid;gap:3px}
.wt-list-f input,.wt-list-f select{height:32px;padding:0 8px;border:1px solid var(--wt-border);border-radius:6px;background:var(--wt-card);color:var(--wt-text);font:inherit}
button.wt-own{cursor:pointer}button.wt-own:hover{border-color:var(--wt-accent)}
.wt-own.none{border-style:dashed}
.wt-own-bad i{font-style:normal;font-size:10px;font-weight:700;color:#fff;background:#b45309;border-radius:4px;padding:1px 6px;margin:2px 4px 0 0;display:inline-block}
.wt-own-ok{font-size:10px;color:#22c55e;font-weight:700}
.wt-stack-btn{background:rgba(20,184,166,.14)!important;color:#0d9488!important;border:1px solid rgba(20,184,166,.45)!important;border-radius:6px;height:26px;padding:0 10px}
#wt-app.dark .wt-stack-btn{color:#5eead4!important}.wt-stack-btn.on{background:#0d9488!important;color:#fff!important}
#wt-live{position:absolute;top:92px;left:calc(var(--wt-sbw) + (100% - var(--wt-sbw)) / 2);transform:translateX(-50%);z-index:9;display:flex;align-items:center;gap:10px;max-width:calc(100% - var(--wt-sbw) - 24px);padding:6px 14px;border-radius:99px;background:var(--wt-bg2);border:1px solid var(--wt-border);color:var(--wt-text);font-size:12px;box-shadow:0 4px 18px rgba(0,0,0,.18);white-space:nowrap;overflow:hidden}
.wt-live-dot{width:8px;height:8px;border-radius:50%;background:#ef4444;animation:wt-pulse 1.4s infinite}.wt-live-n{font-weight:700}
.wt-live-last{color:var(--wt-text2);overflow:hidden;text-overflow:ellipsis;animation:wt-sold .6s}@keyframes wt-sold{from{opacity:0;transform:translateY(8px)}}
@media (prefers-reduced-motion:reduce){.wt-live-dot,.wt-live-last{animation:none}}
@media (max-width:600px){#wt-live{top:auto;bottom:118px;font-size:11px;padding:5px 11px;gap:7px}}
.wt-sizes{width:100%;border-collapse:separate;border-spacing:3px;font-size:11px;margin-top:4px}.wt-sizes th{font-weight:600;color:var(--wt-text2);text-align:left}.wt-sizes thead th{text-align:center}
.wt-sizes button{width:100%;min-width:30px;padding:5px 2px;border-radius:5px;border:1px solid rgba(34,197,94,.5);background:rgba(34,197,94,.16);color:var(--wt-text);font:inherit;font-weight:700;cursor:pointer}
.wt-sizes i{font-style:normal;font-weight:400;opacity:.7}.wt-sizes button.gone{background:#dc2626;border-color:#dc2626;color:#fff}.wt-sizes button.out{background:transparent;border-color:var(--wt-border);opacity:.6}
#wt-app.wall{--wt-sbw:0px;cursor:default}
#wt-app.wall #wt-sb,#wt-app.wall #wt-top,#wt-app.wall #wt-bot,#wt-app.wall #wt-dp,#wt-app.wall .wt-g-nav,#wt-app.wall #wt-tt{display:none}
#wt-wall{position:absolute;inset:0;z-index:25;pointer-events:none;color:var(--wt-text);font-size:clamp(12px,1.05vw,24px)}
.wt-wall-top{display:flex;align-items:center;gap:2em;padding:1em 1.5em;background:linear-gradient(to bottom,var(--wt-bg) 55%,transparent)}
.wt-wall-top h1{font-size:2.4em;font-weight:800;margin:0;color:inherit}
.wt-wall-n{font-size:.9em;color:var(--wt-text2)}.wt-wall-n b{display:block;font-size:1.8em;color:var(--wt-text);line-height:1.1}
.wt-wall-clock{margin-left:auto;font-size:2.2em;font-weight:700;font-variant-numeric:tabular-nums}
.wt-wall-top button,.wt-wall-top a{pointer-events:all;background:none;border:none;color:var(--wt-text2);font-size:1.4em;cursor:pointer;text-decoration:none}
.wt-wall-side{position:absolute;right:1.5em;top:6.5em;width:22em;max-width:40vw}
.wt-wall-side h2{font-size:.85em;letter-spacing:.08em;text-transform:uppercase;color:var(--wt-text2);margin:1em 0 .5em}
.wt-wall-al{background:var(--wt-bg2);border-left:.3em solid #f59e0b;border-radius:.4em;padding:.5em .8em;margin-bottom:.4em}
.wt-wall-al.problem,.wt-wall-al.overfull{border-color:#ef4444}.wt-wall-al.refill{border-color:#3b82f6}
.wt-wall-al b,.wt-wall-al span{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.wt-wall-al span{color:var(--wt-text2);font-size:.9em}
.wt-wall-mv{padding:.15em 0;color:var(--wt-text2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.wt-wall-mv b{color:var(--wt-text)}.wt-wall-mv i{font-style:normal;font-variant-numeric:tabular-nums}
.wt-wall-dots{position:absolute;bottom:1.2em;left:50%;transform:translateX(-50%);display:flex;gap:.6em}
.wt-wall-dots i{width:.7em;height:.7em;border-radius:50%;background:var(--wt-text3)}.wt-wall-dots i.on{background:#3b82f6}
#wt-toast{position:absolute;bottom:56px;left:50%;transform:translateX(-50%);z-index:120;padding:8px 14px;border-radius:8px;font-size:12px;font-weight:600;color:#fff;box-shadow:0 8px 24px rgba(0,0,0,.35)}
#wt-switcher{display:flex;align-items:center;gap:6px;pointer-events:all;margin-left:8px}
.wt-sw-group{display:flex;background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.12);border-radius:8px;padding:2px;gap:2px}
#wt-app.light .wt-sw-group{background:rgba(0,0,0,.06);border-color:rgba(0,0,0,.1)}
.wt-sw-btn{height:24px;padding:0 9px;border-radius:5px;border:none;font-size:10px;font-weight:700;cursor:pointer;background:transparent;color:rgba(255,255,255,.5);transition:all .18s;display:flex;align-items:center;gap:3px;white-space:nowrap;line-height:1}
#wt-app.light .wt-sw-btn{color:rgba(0,0,0,.45)}
.wt-sw-btn.act{background:#3b82f6;color:#fff;box-shadow:0 2px 8px rgba(59,130,246,.4)}
.wt-sw-btn:not(.act):hover{background:rgba(255,255,255,.1);color:#fff}
#wt-app.light .wt-sw-btn:not(.act):hover{background:rgba(0,0,0,.08);color:#1a202c}
.wt-theme-btn{width:28px;height:28px;border-radius:7px;border:1px solid rgba(255,255,255,.15);background:rgba(255,255,255,.08);cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:13px;transition:all .18s;padding:0;line-height:1}
#wt-app.light .wt-theme-btn{border-color:rgba(0,0,0,.12);background:rgba(0,0,0,.05)}
.wt-theme-btn:hover{background:rgba(255,255,255,.18)}
#wt-app.light .wt-theme-btn:hover{background:rgba(0,0,0,.1)}
#wt-brand{font-size:13px;font-weight:700;color:var(--wt-text)}
.wt-sep{width:1px;height:18px;background:var(--wt-border)}
.wt-pills{display:flex;gap:5px;margin-left:auto;pointer-events:all}
.wt-pill{background:var(--wt-pill);border:1px solid var(--wt-pillb);border-radius:7px;padding:3px 9px;display:flex;flex-direction:column;align-items:center;min-width:46px;transition:all .3s}
.wt-pv{font-size:13px;font-weight:800;line-height:1.1;color:var(--wt-text)}
.wt-pl{font-size:8px;color:rgba(255,255,255,.35);font-weight:600;letter-spacing:.4px;margin-top:1px}
.wt-pill.occ .wt-pv{color:#fb923c}.wt-pill.free .wt-pv{color:#4ade80}.wt-pill.qty .wt-pv{color:#60a5fa;font-size:11px}
.wt-pill.load{animation:wt-pulse 1.2s ease-in-out infinite}.wt-pill.load .wt-pv{font-size:11px}
@keyframes wt-pulse{50%{opacity:.5}}
#wt-bot{position:absolute;bottom:0;left:var(--wt-sbw);right:0;display:flex;align-items:flex-end;justify-content:space-between;padding:9px 14px;background:linear-gradient(to top,rgba(12,14,20,.97) 55%,transparent);z-index:10;pointer-events:none}
#wt-hint{flex:0 0 190px;font-size:9px;color:rgba(255,255,255,.25);line-height:1.8}
#wt-app.light #wt-bot{background:linear-gradient(to top,rgba(240,242,245,.97) 55%,transparent)}
#wt-app.light #wt-hint,#wt-app.light .wt-li{color:var(--wt-text2)}
#wt-legend{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:4px 8px;align-items:center}
.wt-colorby{display:flex;align-items:center;gap:6px;margin:0;font-size:11px;font-weight:600;color:var(--wt-text2);white-space:nowrap;pointer-events:all}
.wt-colorby select{width:auto;height:26px;border-radius:6px;border:1px solid var(--wt-border);background:var(--wt-bg3);color:var(--wt-text);font-size:11px;padding:0 6px}
.wt-li{white-space:nowrap;display:flex;align-items:center;gap:4px;font-size:9px;color:rgba(255,255,255,.4)}
.wt-lb{width:10px;height:10px;border-radius:2px;flex-shrink:0}
#wt-sb{position:absolute;left:0;top:0;bottom:0;width:var(--wt-sbw);background:var(--wt-sb);border-right:1px solid var(--wt-border);overflow:hidden;z-index:15;display:flex;flex-direction:column;transition:background .3s,border-color .3s}
#wt-sb::-webkit-scrollbar{width:3px}
#wt-sb::-webkit-scrollbar-thumb{background:rgba(255,255,255,.08);border-radius:10px}
.wt-sb-brand{padding:10px 10px 7px;font-size:12px;font-weight:800;color:var(--wt-text);border-bottom:1px solid var(--wt-border);flex-shrink:0}
.wt-sb-label{padding:9px 10px 2px;font-size:8px;font-weight:700;letter-spacing:1.2px;color:var(--wt-text3);text-transform:uppercase;display:block}
.wt-g-item{padding:7px 10px;cursor:pointer;border-left:3px solid transparent;border-bottom:1px solid var(--wt-border);transition:background .1s}
.wt-g-item:hover{background:var(--wt-card)}
.wt-g-item.act{background:var(--wt-pill);border-left-color:var(--wt-accent)}
.wt-g-name{font-size:11px;font-weight:700;color:var(--wt-text);display:block}
.wt-g-item.act .wt-g-name{color:var(--wt-accent2)}
.wt-g-meta{font-size:9px;color:var(--wt-text3)}
#wt-sb-list{flex:1 1 auto;min-height:0;overflow-y:auto;padding:4px 0}
.wt-t-filter{padding:6px 8px;border-bottom:1px solid var(--wt-border)}
.wt-t-filter input{width:100%;box-sizing:border-box;background:var(--wt-card);border:1px solid var(--wt-border);border-radius:6px;padding:5px 8px;color:var(--wt-text);font-size:11px;outline:none}
.wt-t-row{display:flex;align-items:center;gap:5px;padding:5px 8px 5px 6px;cursor:pointer;border-left:3px solid transparent;white-space:nowrap}
.wt-t-row:hover{background:var(--wt-card)}
.wt-t-row.act{background:var(--wt-pill);border-left-color:var(--wt-accent)}
.wt-t-row.act .wt-t-name{color:var(--wt-accent2)}
.wt-t-tw{width:12px;flex:none;text-align:center;color:var(--wt-text3);font-size:10px}
.wt-t-name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;font-size:11.5px;color:var(--wt-text)}
.wt-t-row.floor .wt-t-name{font-weight:700}
.wt-t-meta{flex:none;font-size:9px;color:var(--wt-text3)}
#wt-map-hover{position:absolute;z-index:30;pointer-events:none;background:rgba(12,14,20,.92);color:#e2e8f0;border:1px solid rgba(255,255,255,.12);border-radius:6px;padding:5px 9px;font-size:11px;font-weight:700;white-space:nowrap}
#wt-map-hover span{display:block;font-weight:400;font-size:9px;color:#94a3b8;margin-top:1px}
#wt-map-panel{position:absolute;right:12px;top:56px;width:250px;z-index:30;background:var(--wt-sb);border:1px solid var(--wt-border);border-radius:10px;padding:12px;box-shadow:0 12px 32px rgba(0,0,0,.35)}
.wt-mp-title{font-size:12px;font-weight:700;color:var(--wt-text);margin-bottom:4px}
.wt-mp-title span{color:#f59e0b;font-weight:600}
.wt-mp-hint{font-size:10px;color:var(--wt-text3);margin-bottom:8px;line-height:1.4}
.wt-mp-name{font-size:12px;font-weight:700;color:var(--wt-accent2);margin:6px 0}
.wt-mp-grid{display:grid;grid-template-columns:1fr 1fr;gap:6px 8px;margin-bottom:10px}
.wt-mp-grid label{display:flex;flex-direction:column;gap:3px;font-size:10px;color:var(--wt-text3)}
.wt-mp-grid input,.wt-mp-grid select{background:var(--wt-card);border:1px solid var(--wt-border);border-radius:5px;padding:5px 6px;color:var(--wt-text);font-size:11px;width:100%;box-sizing:border-box}
.wt-mp-btns{display:flex;gap:6px}
.wt-mp-btns button{flex:1;height:30px;border-radius:6px;font-size:11px;font-weight:700;cursor:pointer;border:1px solid var(--wt-border)}
.wt-mp-save{background:var(--wt-accent);color:#fff;border-color:var(--wt-accent)!important}
.wt-mp-save:disabled{opacity:.45;cursor:default}
.wt-mp-cancel{background:var(--wt-card);color:var(--wt-text)}
.wt-map-edit-btn{background:rgba(245,158,11,.16)!important;color:#fbbf24!important;border:1px solid rgba(245,158,11,.45)!important;border-radius:6px;height:26px;padding:0 10px}
.wt-t-empty{padding:14px 10px;font-size:11px;color:var(--wt-text3)}  /* only the list scrolls; the buttons below stay put */
.wt-sb-foot{margin-top:auto;flex-shrink:0;padding:8px 10px;border-top:1px solid rgba(255,255,255,.06);background:var(--wt-sb)}
.wt-sb-tools{max-height:40%;overflow-y:auto;overscroll-behavior:contain}  /* the warehouses stay in sight however many features are on */
a.wt-sb-btn{text-decoration:none;box-sizing:border-box}.wt-sb-btn+.wt-sb-btn{margin-top:6px}
.wt-sb-btn{width:100%;height:28px;border-radius:6px;border:1px solid rgba(59,130,246,.4);background:rgba(59,130,246,.1);color:#60a5fa;font-size:10px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:4px;line-height:1}
.wt-sb-btn:hover{background:rgba(59,130,246,.2)}
#wt-tt{position:absolute;background:var(--wt-bg2);border:1px solid var(--wt-border);border-radius:9px;padding:9px 11px;pointer-events:none;z-index:50;min-width:155px;box-shadow:0 4px 16px rgba(0,0,0,.18)}
#wt-tt-title{font-size:11px;font-weight:700;margin-bottom:5px;color:var(--wt-text)}
.wt-tt-row{display:flex;align-items:center;gap:5px;margin-bottom:2px}
.wt-tt-dot{width:7px;height:7px;border-radius:50%;flex-shrink:0}
.wt-tt-lbl{font-size:9px;color:var(--wt-text2);flex:1}
.wt-tt-val{font-size:9px;font-weight:700}
.wt-tt-bar{height:3px;background:var(--wt-cb);border-radius:2px;margin-top:6px;overflow:hidden}
.wt-tt-fill{height:100%;border-radius:2px}
#wt-dp{position:absolute;right:0;top:0;bottom:0;width:216px;background:var(--wt-bg2);border-left:1px solid var(--wt-border);transform:translateX(100%);transition:transform .3s cubic-bezier(.34,1.56,.64,1);z-index:20;overflow-y:auto;padding:12px}
#wt-dp::-webkit-scrollbar{width:3px}
#wt-dp::-webkit-scrollbar-thumb{background:var(--wt-border);border-radius:10px}
#wt-dp.open{transform:translateX(0)}
#wt-dp-x{position:absolute;top:8px;right:8px;background:var(--wt-card);border:none;border-radius:5px;color:var(--wt-text2);width:22px;height:22px;cursor:pointer;font-size:12px;line-height:1;display:flex;align-items:center;justify-content:center;padding:0;flex-shrink:0}
#wt-dp-x:hover{background:var(--wt-cb)}
.wt-dp-title{font-size:13px;font-weight:800;margin-bottom:1px;padding-right:26px;color:var(--wt-text)}
.wt-dp-sub{font-size:9px;color:var(--wt-text3);margin-bottom:12px}
.wt-dp-sec{font-size:8px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:var(--wt-text3);margin-bottom:6px;margin-top:10px;display:block}
.wt-dp-lv{background:var(--wt-card);border:1px solid var(--wt-cb);border-radius:8px;padding:8px;margin-bottom:6px;cursor:pointer;transition:border-color .15s}
.wt-dp-lv:hover{border-color:var(--wt-accent)}
.wt-dp-lv.sel{border-color:#3b82f6;background:rgba(59,130,246,.08)}
.wt-dp-lv-hdr{display:flex;align-items:center;justify-content:space-between;margin-bottom:5px}
.wt-dp-lv-name{font-size:10px;font-weight:700;color:var(--wt-text)}
.wt-dp-lv-pct{font-size:10px;font-weight:800}
.wt-urow{display:flex;align-items:center;gap:5px;margin-bottom:4px}
.wt-ulbl{font-size:8px;color:var(--wt-text2);min-width:28px}
.wt-utrack{flex:1;height:4px;background:var(--wt-cb);border-radius:2px;overflow:hidden}
.wt-ufill{height:100%;border-radius:2px;transition:width .5s}
.wt-uval{font-size:8px;color:var(--wt-text2);min-width:52px;text-align:right}
.wt-ucap-inp{width:44px;height:18px;background:var(--wt-card);border:1px solid var(--wt-border);border-radius:4px;color:var(--wt-text);font-size:9px;padding:0 4px;outline:none;text-align:right}
.wt-ucap-inp:focus{border-color:#3b82f6}
.wt-divider{height:1px;background:var(--wt-border);margin:10px 0}
.wt-dp-items-lbl{font-size:8px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:var(--wt-text3);margin:8px 0 5px;display:block}
.wt-dp-item{display:flex;align-items:center;justify-content:space-between;padding:5px 7px;background:var(--wt-card);border-radius:5px;margin-bottom:3px;border:1px solid var(--wt-cb)}
.wt-dp-item.grab{cursor:grab;user-select:none}
.wt-dp-item.grab>div:first-child{flex:1;min-width:0}
.wt-mv{height:24px;margin-left:7px;padding:0 8px;border-radius:5px;border:1px solid var(--wt-cb);background:var(--wt-accent,#3b82f6);color:#fff;font-size:10px;font-weight:700;cursor:grab;touch-action:none;user-select:none}
#wt-im-tbl .wt-mv{display:block;margin:4px 0 0}
#wt-im-totes{display:flex;flex-wrap:wrap;gap:8px 18px;margin-bottom:10px;font-size:12px;color:#4a5568}
.wt-mv-chip{position:fixed;z-index:200;transform:translate(12px,12px);pointer-events:none;display:flex;flex-direction:column;padding:6px 10px;border-radius:7px;background:#f59e0b;color:#1a202c;font-size:11px;box-shadow:0 8px 24px rgba(0,0,0,.35)}
div.wt-drop{outline:2px solid #f59e0b}
rect.wt-drop{stroke:#f59e0b!important;stroke-width:3px!important}
#wt-mv-ov{position:absolute;inset:0;background:rgba(0,0,0,.6);z-index:110;display:flex;align-items:center;justify-content:center;padding:12px}
#wt-mv-box{width:100%;max-width:360px;max-height:92%;overflow:auto;display:flex;flex-direction:column;gap:10px;padding:16px;border-radius:12px;background:var(--wt-bg2);border:1px solid var(--wt-border);color:var(--wt-text);font-size:12px}
#wt-mv-box label:not(.chk){display:flex;flex-direction:column;gap:4px;color:var(--wt-text2)}
#wt-mv-box select,#wt-mv-box input[type=number]{height:36px;padding:0 8px;border-radius:7px;border:1px solid var(--wt-border);background:var(--wt-bg3);color:var(--wt-text);font-size:14px;width:100%;box-sizing:border-box}
#wt-mv-box fieldset{border:1px solid var(--wt-border);border-radius:7px;max-height:180px;overflow:auto;margin:0;padding:6px 10px}
#wt-mv-box .chk{display:flex;align-items:center;gap:8px;min-height:28px}
.wt-mv-h{font-size:15px;font-weight:700}
.wt-mv-sub{color:var(--wt-text2)}
.wt-mv-err{color:#ef4444;font-weight:600}
.wt-mv-ft{display:flex;justify-content:flex-end;gap:8px}
@media (max-width:600px){#wt-app.moving #wt-dp{opacity:.1;pointer-events:none}}
.wt-dp-icode{font-size:9px;font-weight:700;color:var(--wt-accent2)}
.wt-dp-imeta{font-size:8px;color:var(--wt-text3);margin-top:1px}
.wt-dp-iqty{font-size:10px;font-weight:800;color:#4ade80}
.wt-cfg-btn{width:100%;height:28px;border-radius:6px;border:none;background:#3b82f6;color:#fff;font-size:10px;font-weight:700;cursor:pointer;margin-top:8px;display:flex;align-items:center;justify-content:center;gap:4px;line-height:1}
.wt-cfg-btn:hover{background:#2563eb}
#wt-cfg-ov{display:none;position:absolute;inset:0;background:rgba(0,0,0,.6);z-index:80;align-items:center;justify-content:center}
#wt-cfg-ov.open{display:flex}
#wt-cfg-modal{background:#13151e;border:1px solid rgba(255,255,255,.1);border-radius:12px;width:330px;max-height:82%;display:flex;flex-direction:column;box-shadow:0 24px 64px rgba(0,0,0,.6);overflow:hidden;animation:wtCfgIn .2s cubic-bezier(.34,1.56,.64,1)}
@keyframes wtCfgIn{from{opacity:0;transform:scale(.93)}to{opacity:1;transform:none}}
.wt-cfg-hdr{display:flex;align-items:center;justify-content:space-between;padding:12px 14px;border-bottom:1px solid rgba(255,255,255,.07);flex-shrink:0}
.wt-cfg-hdr-title{font-size:13px;font-weight:700}
.wt-x-btn{width:22px;height:22px;border-radius:5px;border:1px solid var(--wt-cb);background:var(--wt-card);color:var(--wt-text2);font-size:12px;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;line-height:1;flex-shrink:0}
.wt-x-btn:hover{background:rgba(255,255,255,.14)}
.wt-cfg-body{flex:1;overflow-y:auto;padding:14px}
.wt-cfg-body::-webkit-scrollbar{width:3px}
.wt-cfg-body::-webkit-scrollbar-thumb{background:rgba(255,255,255,.08);border-radius:10px}
.wt-cfg-slabel{font-size:9px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:rgba(255,255,255,.28);margin-bottom:8px;display:block}
.wt-cfg-preview{display:flex;align-items:flex-end;gap:3px;height:52px;padding:6px 8px;background:rgba(255,255,255,.02);border-radius:7px;border:1px solid rgba(255,255,255,.06);margin-bottom:10px}
.wt-cfg-pv-lv{border-radius:3px;border:1px solid rgba(255,255,255,.12);transition:all .3s cubic-bezier(.34,1.56,.64,1)}
.wt-cfg-lv-row{display:flex;align-items:center;gap:8px;padding:7px 10px;background:rgba(255,255,255,.04);border-radius:7px;border:1px solid rgba(255,255,255,.07);margin-bottom:4px}
.wt-cfg-lv-name{font-size:10px;font-weight:700;flex:1}
.wt-cfg-lv-wh{font-size:9px;color:rgba(255,255,255,.3)}
.wt-del-btn{width:20px;height:20px;border-radius:4px;border:none;background:rgba(248,113,113,.15);color:#f87171;font-size:11px;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;line-height:1;flex-shrink:0}
.wt-del-btn:hover{background:rgba(248,113,113,.28)}
.wt-cfg-add-btn{width:100%;height:30px;border-radius:7px;border:1px dashed rgba(59,130,246,.4);background:rgba(59,130,246,.06);color:#60a5fa;font-size:10px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:4px;line-height:1;margin-top:4px}
.wt-cfg-add-btn:hover{background:rgba(59,130,246,.14)}
.wt-cfg-field{display:flex;flex-direction:column;gap:4px;margin-top:12px}
.wt-cfg-field label{font-size:10px;color:rgba(255,255,255,.5)}
.wt-cfg-field input{height:32px;padding:0 10px;border-radius:7px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);color:#fff;font-size:11px;outline:none}
.wt-cfg-field input:focus{border-color:#3b82f6}
.wt-slot-pick{padding:8px 10px;background:rgba(255,255,255,.04);border-radius:7px;margin-bottom:5px;cursor:pointer;border:1px solid rgba(255,255,255,.07);transition:border-color .12s}
.wt-slot-pick:hover{border-color:rgba(255,255,255,.2)}
.wt-slot-pick-name{font-size:11px;font-weight:700}
.wt-slot-pick-meta{font-size:9px;color:rgba(255,255,255,.35);margin-top:1px}
.wt-cfg-footer{display:flex;justify-content:flex-end;gap:8px;padding:10px 14px;border-top:1px solid rgba(255,255,255,.07);flex-shrink:0}
.wt-btn-cancel{height:32px;padding:0 14px;border-radius:7px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.04);color:rgba(255,255,255,.6);font-size:11px;cursor:pointer;display:flex;align-items:center;justify-content:center;line-height:1}
.wt-btn-cancel:hover{background:rgba(255,255,255,.08)}
.wt-btn-save{height:32px;padding:0 16px;border-radius:7px;border:none;background:#3b82f6;color:#fff;font-size:11px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;line-height:1}
.wt-btn-save:hover{background:#2563eb}
.wt-loading{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;flex-direction:column;gap:12px;z-index:5}
.wt-spinner{width:28px;height:28px;border:2px solid rgba(255,255,255,.1);border-top-color:#3b82f6;border-radius:50%;animation:wtSpin .7s linear infinite}
@keyframes wtSpin{to{transform:rotate(360deg)}}
.wt-loading-text{font-size:12px;color:rgba(255,255,255,.4)}
#wt-im-ov{display:none;position:absolute;inset:0;background:rgba(0,0,0,.55);z-index:90;align-items:center;justify-content:center}
#wt-im-ov.open{display:flex}
#wt-im{background:#fff;color:#1a202c;border-radius:16px;width:90%;max-width:780px;max-height:88%;display:flex;flex-direction:column;box-shadow:0 24px 80px rgba(0,0,0,.35);overflow:hidden;animation:wtImIn .22s cubic-bezier(.34,1.56,.64,1)}
@keyframes wtImIn{from{opacity:0;transform:scale(.94)}to{opacity:1;transform:none}}
#wt-im-hdr{display:flex;align-items:flex-start;justify-content:space-between;padding:18px 20px 14px;border-bottom:1px solid #e2e8f0;flex-shrink:0}
#wt-im-lvtabs{display:flex;gap:6px;margin-top:10px;flex-wrap:wrap}
.wt-im-lvtab{font-size:11px;font-weight:700;padding:4px 10px;border-radius:6px;border:1.5px solid #e2e8f0;background:#f7fafc;color:#4a5568;cursor:pointer;transition:all .15s}
.wt-im-lvtab:hover{border-color:#3b82f6;color:#2b6cb0}
.wt-im-lvtab.active{background:#ebf8ff;border-color:#3b82f6;color:#2b6cb0}
#wt-im-title{font-size:17px;font-weight:800;color:#1a202c;line-height:1.2}
#wt-im-sub{font-size:12px;color:#718096;margin-top:3px}
.wt-im-x{width:28px;height:28px;border-radius:7px;border:1px solid #e2e8f0;background:#f7fafc;color:#4a5568;font-size:13px;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;line-height:1;flex-shrink:0}
.wt-im-x:hover{background:#edf2f7}
#wt-im-body{overflow-y:auto;padding:16px 20px;flex:1}
#wt-im-body::-webkit-scrollbar{width:4px}
#wt-im-body::-webkit-scrollbar-thumb{background:#e2e8f0;border-radius:10px}
.wt-im-stats{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:16px}
.wt-im-stat{background:#f7fafc;border-radius:10px;padding:12px 14px}
.wt-im-stat-lbl{font-size:10px;font-weight:700;letter-spacing:.6px;text-transform:uppercase;color:#a0aec0;margin-bottom:5px}
.wt-im-stat-val{font-size:22px;font-weight:800;color:#1a202c;line-height:1}
.wt-im-stat-val.blue{color:#2b6cb0}
.wt-im-stat-val.green{color:#276749}
.wt-im-tbl-wrap{overflow-x:auto}
#wt-im-tbl{width:100%;border-collapse:collapse;font-size:12px;min-width:600px}
#wt-im-tbl thead tr{background:#f7fafc}
#wt-im-tbl th{padding:8px 10px;font-size:10px;font-weight:700;color:#718096;border-bottom:2px solid #e2e8f0;text-align:left;white-space:nowrap}
#wt-im-tbl th:nth-child(n+5){text-align:right}
#wt-im-tbl td{padding:8px 10px;border-bottom:1px solid #edf2f7;color:#4a5568;vertical-align:middle}
#wt-im-tbl td:nth-child(n+5){text-align:right;font-variant-numeric:tabular-nums}
#wt-im-tbl tbody tr:hover{background:#f7fafc}
.wt-im-icode{color:#2b6cb0;font-weight:700;text-decoration:none;font-size:12px}
.wt-im-icode:hover{text-decoration:underline}
.wt-im-iname{max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#2d3748}
.wt-im-grp{color:#718096;max-width:140px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wt-im-uom{background:#ebf8ff;color:#0c447c;font-size:10px;font-weight:700;padding:2px 6px;border-radius:5px}
.wt-im-qty{font-weight:700;color:#2b6cb0}
.wt-im-res{color:#c05621}
.wt-im-avl{color:#276749}
.wt-im-dim{color:#cbd5e0}
.wt-im-val{font-weight:700;color:#276749}
.wt-im-idx{color:#cbd5e0;text-align:center;width:28px}
.wt-im-empty{text-align:center;padding:28px;color:#a0aec0;font-size:13px}
#wt-view2d{position:absolute;left:var(--wt-sbw);right:0;top:44px;bottom:0;overflow:auto;display:none;background:var(--wt-bg)}
#wt-view2d::-webkit-scrollbar{width:5px}
#wt-view2d::-webkit-scrollbar-thumb{background:var(--wt-border);border-radius:10px}
.wt-g-empty{padding:32px;color:var(--wt-text3);font-size:13px}
.wt-g-head{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;justify-content:space-between;padding:12px 16px 4px}
.wt-g-nav{position:sticky;top:0;z-index:6;display:flex;align-items:center;gap:8px;padding:8px 16px;background:color-mix(in srgb,var(--wt-bg) 88%,transparent);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);border-bottom:1px solid var(--wt-border)}
.wt-g-up{flex:0 1 auto;min-width:34px;display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 12px 0 8px;border-radius:8px;border:1px solid var(--wt-border);background:var(--wt-bg2);color:var(--wt-text);font:700 12px/1 inherit;cursor:pointer;max-width:42%;transition:border-color .12s,color .12s,background .12s}
.wt-g-up svg{flex:none;width:16px;height:16px}
.wt-g-up span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wt-g-up:hover{border-color:var(--wt-accent);color:var(--wt-accent);background:color-mix(in srgb,var(--wt-accent) 10%,var(--wt-bg2))}
.wt-g-trail{flex:1 1 0;min-width:0;display:flex;align-items:center;gap:2px;overflow-x:auto;scrollbar-width:none;white-space:nowrap;font-size:12px}
.wt-g-trail::-webkit-scrollbar{display:none}
.wt-g-trail a{flex:none;padding:4px 6px;border-radius:6px;color:var(--wt-text2);cursor:pointer;text-decoration:none}
.wt-g-trail a:hover{background:var(--wt-bg2);color:var(--wt-accent)}
.wt-g-trail i{flex:none;font-style:normal;color:var(--wt-text3)}
.wt-g-trail b{flex:none;padding:4px 6px;color:var(--wt-text)}
.wt-g-sib{flex:0 1 auto;min-width:0;display:flex;align-items:center;border:1px solid var(--wt-border);border-radius:8px;overflow:hidden;background:var(--wt-bg2)}
.wt-g-sib button{flex:none;width:30px;height:30px;border:0;background:transparent;color:var(--wt-text);font-size:16px;cursor:pointer}
.wt-g-sib button:hover:not(:disabled){background:color-mix(in srgb,var(--wt-accent) 14%,transparent);color:var(--wt-accent)}
.wt-g-sib button:disabled{opacity:.3;cursor:default}
.wt-g-sib select{flex:1 1 auto;min-width:56px;max-width:260px;text-overflow:ellipsis;height:30px;border:0;border-left:1px solid var(--wt-border);border-right:1px solid var(--wt-border);background:transparent;color:var(--wt-text);font:600 12px inherit;padding:0 6px;cursor:pointer}
.wt-g-sib select option{background:var(--wt-bg2);color:var(--wt-text)}
.wt-g-title{display:flex;align-items:center;gap:8px;min-width:0;flex:1 1 200px}
.wt-g-title h2{margin:0;font-size:18px;font-weight:800;color:var(--wt-text);word-break:break-word;line-height:1.25}
.wt-g-flash{animation:wtFlash 1.8s ease-out}
@keyframes wtFlash{0%,30%{box-shadow:0 0 0 3px var(--wt-accent),0 0 22px color-mix(in srgb,var(--wt-accent) 55%,transparent)}100%{box-shadow:0 0 0 0 transparent}}
.wt-g-grid.go-down{animation:wtGo .22s ease-out;--gx:0;--gy:10px}
.wt-g-grid.go-up{animation:wtGo .22s ease-out;--gx:0;--gy:-10px}
.wt-g-grid.go-next{animation:wtGo .22s ease-out;--gx:16px;--gy:0}
.wt-g-grid.go-prev{animation:wtGo .22s ease-out;--gx:-16px;--gy:0}
@keyframes wtGo{from{opacity:0;transform:translate(var(--gx),var(--gy))}}
@media (prefers-reduced-motion:reduce){.wt-g-grid[class*=go-],.wt-g-flash{animation:none}}
.wt-g-wrap.cards{height:auto;min-height:100%}
.wt-g-nav.wt-nav3d{position:absolute;left:0;right:0;top:46px;z-index:9;border-top:1px solid var(--wt-border)}
@media (max-width:600px){.wt-g-nav{padding:6px 10px;gap:6px}.wt-g-up span{display:none}.wt-g-up{padding:0 8px}.wt-g-sib select{max-width:110px}.wt-g-title h2{font-size:16px}}
.wt-g-meta{font-size:11px;color:var(--wt-text3)}
.wt-g-chip{display:inline-block;font-size:9px;font-weight:800;letter-spacing:.02em;text-transform:uppercase;padding:2px 6px;border-radius:5px;white-space:nowrap;color:var(--c);background:color-mix(in srgb,var(--c) 16%,transparent);border:1px solid color-mix(in srgb,var(--c) 45%,transparent)}
.wt-g-chip.sm{font-size:8px;padding:1px 4px}
.wt-g-modes{display:flex;border:1px solid var(--wt-border);border-radius:8px;overflow:hidden}
.wt-g-modes button{background:transparent;border:0;color:var(--wt-text2);font-size:12px;font-weight:700;padding:5px 12px;cursor:pointer}
.wt-g-modes button.on{background:var(--wt-accent);color:#fff}
.wt-g-legend{display:flex;flex-wrap:wrap;gap:4px 12px;padding:2px 16px 8px;font-size:10px;color:var(--wt-text3)}
.wt-g-legend i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:4px;vertical-align:-1px}
.wt-g-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px;padding:4px 16px 24px;align-items:start}
.wt-g-zone{grid-column:1/-1;font-size:11px;font-weight:800;color:var(--wt-text2);padding-top:6px;border-bottom:1px solid var(--wt-border)}
.wt-g-card{background:var(--wt-bg2);border:1.5px solid var(--wt-cb);border-top:3px solid var(--c);border-radius:12px;padding:10px;min-width:0}
.wt-g-card-hd{display:flex;align-items:center;gap:6px;cursor:pointer}
.wt-g-card-hd:hover .wt-g-name{color:var(--wt-accent)}
.wt-g-name{flex:1;min-width:0;font-size:12px;font-weight:800;color:var(--wt-text);word-break:break-word}
.wt-g-go{color:var(--wt-text3);font-weight:800}
.wt-g-stats{display:flex;flex-wrap:wrap;gap:2px 10px;font-size:10px;color:var(--wt-text3);margin:6px 0 5px}
.wt-g-bar{height:3px;background:var(--wt-cb);border-radius:2px;overflow:hidden;margin-bottom:8px}
.wt-g-bar i{display:block;height:100%;border-radius:2px}
.wt-g-tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));gap:5px}
.wt-g-tile{display:flex;flex-direction:column;gap:2px;padding:5px 6px;border-radius:7px;cursor:pointer;background:var(--wt-card);border:1px solid var(--wt-cb);border-left:3px solid var(--c);min-width:0}
.wt-g-tile:hover{border-color:var(--wt-accent)}
.wt-g-more{border-style:dashed;border-left-width:1px;justify-content:center;text-align:center}
.wt-g-loadmore{border:0;text-align:center;font-weight:600;color:var(--wt-text3);padding:12px 0}
.wt-g-tile-name{font-size:10px;font-weight:700;color:var(--wt-text);word-break:break-word;line-height:1.2}
.wt-g-tile-meta{font-size:9px;color:var(--wt-text3)}
.wt-g-card.f-low,.wt-g-tile.f-low{background:rgba(74,222,128,.12)}
.wt-g-card.f-mid,.wt-g-tile.f-mid{background:rgba(250,204,21,.12)}
.wt-g-card.f-high,.wt-g-tile.f-high{background:rgba(251,146,60,.14)}
.wt-g-card.f-full,.wt-g-tile.f-full{background:rgba(248,113,113,.14)}
.wt-g-card.f-over,.wt-g-tile.f-over{background:rgba(185,28,28,.22)}
.wt-g-card.f-nocap,.wt-g-tile.f-nocap{background:rgba(100,116,139,.14)}
.wt-g-card{transition:box-shadow .12s,opacity .12s}
.wt-g-card:hover{box-shadow:0 6px 18px rgba(0,0,0,.22)}
.wt-g-card.quiet{opacity:.6}
.wt-g-card.quiet:hover,.wt-g-card.quiet:focus-within{opacity:1}
.wt-g-card.dim,.wt-g-tile.dim{opacity:.25}
.wt-g-card-hd:focus-visible,.wt-g-tile:focus-visible{outline:2px solid var(--wt-accent);outline-offset:2px;border-radius:6px}
.wt-g-zone span{color:var(--wt-text3);font-weight:700;margin-left:4px}
.wt-g-kpis{display:flex;flex-wrap:wrap;gap:6px;padding:2px 16px 8px}
.wt-g-kpi{display:flex;flex-direction:column;align-items:center;min-width:58px;padding:4px 10px;border-radius:8px;background:var(--wt-bg2);border:1px solid var(--wt-border)}
.wt-g-kpi b{font-size:15px;line-height:1.2;color:var(--wt-text)}
.wt-g-kpi span{font-size:9px;font-weight:700;letter-spacing:.03em;text-transform:uppercase;color:var(--wt-text3);white-space:nowrap}
.wt-g-lg-t{font-size:9px;font-weight:800;letter-spacing:.04em;text-transform:uppercase;color:var(--wt-text2)}
.wt-g-lg-t:not(:first-child){margin-left:8px}
.wt-g-legend i.ring{background:transparent;border:2px solid var(--c)}
.wt-g-legend i.e{background:transparent;border:1px solid var(--wt-text3)}
.wt-g-wrap{display:flex;flex-direction:column;height:100%}
.wt-g-head,.wt-g-kpis,.wt-g-legend,.wt-g-grid,.wt-b-racks{flex:none}
.wt-b-racks{padding:4px 16px 24px}.wt-b-show{display:inline-flex;margin-bottom:8px}
.wt-b-rack h3{font-size:14px;font-weight:700;color:var(--wt-text);margin:10px 0 6px}.wt-b-rack h3 span{font-size:12px;font-weight:500;color:var(--wt-text2);margin-left:10px}
.wt-b-front{display:flex;align-items:flex-end;gap:6px;overflow-x:auto;padding-bottom:6px}
.wt-b-col{display:flex;flex-direction:column;gap:4px;flex:none;min-width:104px;max-width:200px}
.wt-b-bin{display:flex;flex-direction:column;align-items:flex-start;justify-content:center;gap:1px;height:62px;padding:4px 8px;text-align:left;cursor:pointer;overflow:hidden;color:var(--wt-text);border:1px solid var(--c);border-left-width:6px;border-radius:6px;background:color-mix(in srgb,var(--c) 18%,var(--wt-bg2))}
.wt-b-bin.empty{--c:var(--wt-border);border-style:dashed;border-left-width:1px;background:transparent;color:var(--wt-text3)}
.wt-b-bin.dim{opacity:.2}.wt-b-bin:focus-visible{outline:2px solid var(--wt-accent);outline-offset:1px}
.wt-b-bin small{font-size:10px;color:var(--wt-text2)}.wt-b-bin b,.wt-b-bin span{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wt-b-bin b{font-size:13px;line-height:1.25}.wt-b-bin span{font-size:12px;color:var(--wt-text2)}
.wt-b-name{font-size:11px;font-weight:700;text-align:center;color:var(--wt-text2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wt-g-plan{position:relative;flex:1;min-height:300px;overflow:hidden}
.wt-g-plan svg{width:100%;height:100%;display:block;touch-action:none;cursor:grab;user-select:none}
.wt-g-plan svg:active{cursor:grabbing}
.wt-p-grid{stroke:var(--wt-border)}
#wt-view2d svg text{letter-spacing:0}  /* the plan is drawn in metres: the desk's spacing in px would be metres wide */
.wt-p-grid2{stroke:var(--wt-text3);opacity:.35}
.wt-p-site{fill:none}
.wt-p-box{cursor:pointer;stroke-width:1.3;transition:stroke-width .1s}
.wt-p-box:hover{stroke-width:2.6}
.wt-p-box.sel{stroke-width:3;stroke:var(--wt-accent)}
.wt-p-bay{cursor:pointer;stroke-width:1;fill-opacity:.6}
.wt-p-bay.empty{fill:var(--wt-bg);stroke:var(--wt-text3)}
.wt-p-bay.lvbg{fill:var(--wt-bg)}
.wt-p-bay:hover{stroke-width:2.6}
.wt-p-name,.wt-p-type,.wt-p-bayname{paint-order:stroke;stroke:var(--wt-bg);stroke-width:.22em;stroke-linejoin:round}
.wt-p-name{fill:var(--wt-text);font-weight:800;pointer-events:none}
.wt-p-type{font-weight:800;text-transform:uppercase;pointer-events:none}
.wt-p-bayname{fill:var(--wt-text);font-weight:700;pointer-events:none}
.wt-p-lv{cursor:pointer;stroke:var(--wt-text3);stroke-width:.6;fill-opacity:.75}
.wt-p-lv.empty{fill:var(--wt-card)}
.wt-p-lv.thin{stroke:none}
.wt-p-lv:hover{stroke:var(--wt-accent);stroke-width:2}
.wt-p-lvname{fill:var(--wt-text);font-weight:800;pointer-events:none;paint-order:stroke;stroke:var(--wt-bg);stroke-width:.2em;stroke-linejoin:round}
.wt-g-zoom{position:absolute;right:14px;top:10px;display:flex;flex-direction:column;border:1px solid var(--wt-border);border-radius:9px;overflow:hidden;background:var(--wt-bg2);box-shadow:0 4px 14px rgba(0,0,0,.2)}
.wt-g-zoom button{width:34px;height:32px;border:0;background:transparent;color:var(--wt-text);cursor:pointer;font-size:17px;font-weight:700}
.wt-g-zoom button+button{border-top:1px solid var(--wt-border)}
.wt-g-zoom button:hover{background:var(--wt-pill)}
.wt-g-sel{position:absolute;left:14px;right:62px;top:10px;display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;padding:8px 10px;border-radius:10px;background:var(--wt-bg2);border:1px solid var(--wt-border);box-shadow:0 4px 14px rgba(0,0,0,.2);font-size:12px;color:var(--wt-text2);max-width:640px}
.wt-g-sel b{color:var(--wt-text);word-break:break-word}
.wt-g-sel button{margin-left:auto;background:var(--wt-accent);color:#fff;border:0;border-radius:7px;padding:4px 12px;font-weight:700;cursor:pointer}
.wt-g-tip{position:absolute;z-index:3;width:236px;pointer-events:none;padding:9px 11px;border-radius:10px;background:var(--wt-bg2);border:1px solid var(--wt-border);box-shadow:0 8px 24px rgba(0,0,0,.3);font-size:11px;color:var(--wt-text2);display:flex;flex-direction:column;gap:4px}
.wt-g-tip-hd{display:flex;align-items:center;gap:6px}
.wt-g-tip-hd b{color:var(--wt-text);font-size:12px;word-break:break-word}
.wt-g-tip .wt-g-bar{margin:2px 0 0}
.wt-g-tip-ft{font-size:9px;color:var(--wt-text3)}
.wt-g-scale{position:absolute;left:14px;bottom:10px;display:flex;align-items:center;gap:6px;font-size:10px;font-weight:700;color:var(--wt-text2);pointer-events:none}
.wt-g-scale i{display:block;height:6px;border:2px solid var(--wt-text2);border-top:0}
.wt-g-hint{position:absolute;right:14px;bottom:10px;font-size:10px;color:var(--wt-text3);pointer-events:none}
@media (max-width:600px){#wt-view2d{left:0}.wt-g-grid{grid-template-columns:1fr;padding:4px 10px 20px}.wt-g-head{padding:10px 10px 4px}.wt-g-legend{padding:2px 10px 6px}.wt-g-kpis{padding:2px 10px 6px}.wt-g-kpi{min-width:0;padding:3px 8px}.wt-g-hint{display:none}}
.wt-2d-levels{width:100%;margin-top:5px;display:flex;flex-direction:column;gap:3px}
.wt-badge{font-size:8px;font-weight:800;padding:1px 5px;border-radius:4px;margin-left:3px;background:rgba(100,116,139,.2);color:#94a3b8;white-space:nowrap}.wt-badge.red{background:rgba(248,113,113,.18);color:#f87171}.wt-badge.orange{background:rgba(251,146,60,.18);color:#fb923c}.wt-badge.blue{background:rgba(96,165,250,.18);color:#60a5fa}.wt-badge.green{background:rgba(74,222,128,.18);color:#4ade80}
.wt-2d-lv-row{display:flex;align-items:center;gap:4px;padding:3px 4px;border-radius:4px;background:rgba(255,255,255,.05);cursor:pointer;transition:background .12s}
.wt-2d-lv-row:hover{background:rgba(255,255,255,.1)}
#wt-app.light .wt-2d-lv-row{background:rgba(0,0,0,.04)}
#wt-app.light .wt-2d-lv-row:hover{background:rgba(0,0,0,.08)}
.wt-2d-lv-dot{width:6px;height:6px;border-radius:50%;flex-shrink:0}
.wt-2d-lv-name{font-size:9px;font-weight:700;color:var(--wt-text2);flex:1;text-align:left}
.wt-2d-lv-qty{font-size:9px;font-weight:700;font-variant-numeric:tabular-nums}
#wt-app.light #wt-dp{color:#1a202c}
#wt-app.light .wt-dp-title{color:#1a202c}
#wt-app.light .wt-dp-sub{color:#718096}
#wt-app.light .wt-dp-sec{color:#a0aec0}
#wt-app.light .wt-dp-lv-name{color:#1a202c}
#wt-app.light .wt-dp-items-lbl{color:#a0aec0}
#wt-app.light .wt-dp-icode{color:#2b6cb0}
#wt-app.light .wt-dp-imeta{color:#718096}
#wt-app.light .wt-x-btn{color:#2d3748;background:#edf2f7;border:1.5px solid #cbd5e0;font-weight:900}
#wt-app.light .wt-x-btn:hover{background:#e2e8f0}
#wt-app.light #wt-dp-x{color:#2d3748;background:#e2e8f0;border:1.5px solid #a0aec0}
#wt-app.light .wt-dp-lv{background:#f7fafc;border-color:#e2e8f0}
#wt-app.light .wt-dp-lv:hover{background:#edf2f7}
#wt-app.light .wt-divider{background:#e2e8f0}
#wt-fp-ov{display:none;position:absolute;inset:0;background:rgba(0,0,0,.6);z-index:95;align-items:center;justify-content:center}
#wt-fp-ov.open{display:flex}
#wt-fp-modal{position:relative;background:#13151e;border:1px solid rgba(255,255,255,.1);border-radius:14px;width:680px;max-width:95vw;max-height:88vh;display:flex;flex-direction:column;box-shadow:0 24px 80px rgba(0,0,0,.6);overflow:hidden;animation:wtFpIn .22s cubic-bezier(.34,1.56,.64,1)}
@keyframes wtFpIn{from{opacity:0;transform:scale(.94)}to{opacity:1;transform:none}}
#wt-fp-hdr{display:flex;align-items:flex-start;justify-content:space-between;padding:14px 16px;border-bottom:1px solid rgba(255,255,255,.07);flex-shrink:0}
#wt-fp-title{font-size:14px;font-weight:700;color:#fff}
#wt-fp-subtitle{font-size:10px;color:rgba(255,255,255,.35);margin-top:2px}
#wt-fp-body{flex:1;overflow-y:auto;padding:16px}
#wt-fp-body::-webkit-scrollbar{width:4px}
#wt-fp-body::-webkit-scrollbar-thumb{background:rgba(255,255,255,.1);border-radius:10px}
#wt-fp-footer{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-top:1px solid rgba(255,255,255,.07);flex-shrink:0}
#wt-fp-footer-left{font-size:10px;color:rgba(255,255,255,.3)}
#wt-fp-footer-right{display:flex;gap:8px}
.wt-fp-row-wrap{background:rgba(255,255,255,.03);border:1px solid rgba(255,255,255,.07);border-radius:10px;margin-bottom:10px;overflow:hidden;transition:border-color .12s,background .12s}
.wt-fp-row-wrap.drag-over{border-color:#3b82f6;background:rgba(59,130,246,.06)}
.wt-fp-row-handle{cursor:grab;color:rgba(255,255,255,.3);font-size:13px;padding:2px 4px;user-select:none;flex-shrink:0}
.wt-fp-row-handle:hover{color:rgba(255,255,255,.6)}
.wt-fp-row-handle:active{cursor:grabbing}
.wt-fp-row-hdr{display:flex;align-items:center;gap:8px;padding:8px 12px;background:rgba(255,255,255,.04);border-bottom:1px solid rgba(255,255,255,.06)}
.wt-fp-row-lbl{font-size:10px;font-weight:700;color:rgba(255,255,255,.5);letter-spacing:.5px;flex:1}
.wt-fp-row-lbl input{background:transparent;border:none;border-bottom:1px solid rgba(255,255,255,.15);color:#fff;font-size:10px;font-weight:700;width:120px;outline:none;padding:1px 3px}
.wt-fp-row-lbl input:focus{border-bottom-color:#3b82f6}
.wt-fp-row-del{width:22px;height:22px;border-radius:4px;border:none;background:rgba(248,113,113,.15);color:#f87171;font-size:11px;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;line-height:1;flex-shrink:0}
.wt-fp-row-del:hover{background:rgba(248,113,113,.28)}
.wt-fp-cells{display:flex;gap:8px;padding:10px 12px;flex-wrap:wrap;align-items:stretch}
.wt-fp-cell{background:rgba(255,255,255,.04);border:1.5px dashed rgba(255,255,255,.12);border-radius:8px;padding:8px;min-width:130px;flex:1;display:flex;flex-direction:column;gap:6px;position:relative;transition:border-color .15s}
.wt-fp-cell:hover{border-color:rgba(59,130,246,.4)}
.wt-fp-cell.assigned{border-style:solid;border-color:#3b82f6;background:rgba(59,130,246,.08)}
.wt-fp-cell.is-aisle{background:repeating-linear-gradient(-45deg,rgba(255,255,255,.02) 0,rgba(255,255,255,.02) 2px,transparent 2px,transparent 8px);border-style:dashed;border-color:rgba(255,255,255,.08)}
.wt-fp-cell-top{display:flex;align-items:center;justify-content:space-between;gap:4px}
.wt-fp-cell-lbl{font-size:9px;color:rgba(255,255,255,.3);font-weight:600}
.wt-fp-span-sel{height:22px;padding:0 5px;border-radius:4px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.06);color:#fff;font-size:10px;outline:none;width:52px}
.wt-fp-cell-del{width:18px;height:18px;border-radius:3px;border:none;background:rgba(248,113,113,.12);color:#f87171;font-size:10px;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;line-height:1;flex-shrink:0}
.wt-fp-wh-sel{width:100%;padding:5px 8px;border-radius:6px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);color:#fff;font-size:10px;outline:none;cursor:pointer}
.wt-fp-wh-sel:focus{border-color:#3b82f6}
.wt-fp-aisle-chk{display:flex;align-items:center;gap:4px;font-size:9px;color:rgba(255,255,255,.35);cursor:pointer}
.wt-fp-aisle-chk input{width:auto;cursor:pointer}
.wt-fp-add-cell{height:28px;border-radius:6px;border:1px dashed rgba(59,130,246,.3);background:rgba(59,130,246,.05);color:#60a5fa;font-size:10px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:3px;min-width:80px;flex-shrink:0}
.wt-fp-add-cell:hover{background:rgba(59,130,246,.12)}
.wt-fp-add-row{width:100%;height:36px;border-radius:8px;border:1.5px dashed rgba(59,130,246,.3);background:rgba(59,130,246,.04);color:#60a5fa;font-size:11px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:5px;transition:background .12s;margin-top:4px}
.wt-fp-add-row:hover{background:rgba(59,130,246,.12)}
.wt-fp-preview-wrap{margin-bottom:12px}
.wt-fp-preview-lbl{font-size:9px;font-weight:700;letter-spacing:.8px;text-transform:uppercase;color:rgba(255,255,255,.25);margin-bottom:6px}
.wt-fp-preview{display:flex;flex-direction:column;gap:4px;padding:10px;background:rgba(0,0,0,.2);border-radius:8px}
.wt-fp-prev-row{display:flex;gap:4px}
.wt-fp-prev-cell{height:28px;border-radius:4px;border:1px solid rgba(255,255,255,.1);display:flex;align-items:center;justify-content:center;font-size:9px;font-weight:700;color:#fff;flex:1;overflow:hidden;white-space:nowrap;padding:0 4px}
.wt-fp-prev-cell.empty{background:rgba(255,255,255,.03);color:rgba(255,255,255,.2);border-style:dashed}
.wt-fp-prev-cell.filled{background:rgba(59,130,246,.2);border-color:rgba(59,130,246,.5);color:#93c5fd}
.wt-fp-prev-cell.aisle{background:repeating-linear-gradient(-45deg,rgba(255,255,255,.03) 0,rgba(255,255,255,.03) 2px,transparent 2px,transparent 6px);color:rgba(255,255,255,.2)}
.wt-fp-save-ok{position:absolute;top:12px;left:50%;transform:translateX(-50%) translateY(-10px);display:flex;align-items:center;gap:6px;font-size:11px;color:#4ade80;padding:8px 14px;background:#132b1d;border:1px solid rgba(74,222,128,.35);border-radius:8px;box-shadow:0 10px 30px rgba(0,0,0,.45);z-index:30;opacity:0;pointer-events:none;transition:opacity .2s ease,transform .2s ease;white-space:nowrap}
.wt-fp-save-ok.show{opacity:1;transform:translateX(-50%) translateY(0)}
.wt-fp-gap-ctrl{display:flex;align-items:center;gap:6px;margin-left:auto}
.wt-fp-gap-lbl{font-size:9px;color:rgba(255,255,255,.3);white-space:nowrap}
.wt-fp-gap-val{font-size:9px;color:#60a5fa;font-weight:700;min-width:18px;text-align:right}
.wt-fp-gap-slider{-webkit-appearance:none;width:70px;height:3px;border-radius:2px;background:rgba(255,255,255,.12);outline:none;cursor:pointer}
.wt-fp-gap-slider::-webkit-slider-thumb{-webkit-appearance:none;width:12px;height:12px;border-radius:50%;background:#3b82f6;cursor:pointer}
.wt-fp-row-gap-line{height:0;transition:height .3s cubic-bezier(.34,1.56,.64,1);background:transparent;display:flex;align-items:center;justify-content:center;overflow:hidden;margin:0 12px}
.wt-fp-row-gap-line.has-gap{border:1px dashed rgba(59,130,246,.25);border-radius:4px;background:rgba(59,130,246,.03)}
.wt-fp-gap-line-lbl{font-size:9px;color:rgba(59,130,246,.4);white-space:nowrap}
#wt-search-tag{display:none;align-items:center;gap:5px;background:rgba(59,130,246,.15);border:1px solid rgba(59,130,246,.4);border-radius:6px;padding:2px 8px;font-size:10px;font-weight:700;color:#60a5fa;pointer-events:all;margin-left:4px}
#wt-search-tag.on{display:flex}
#wt-search-tag-x{cursor:pointer;font-size:11px;margin-left:2px;opacity:.7}
#wt-search-tag-x:hover{opacity:1}
#wt-setup{width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:var(--wt-bg);overflow-y:auto;padding:30px 16px}
#wt-setup.over{position:absolute;inset:0;z-index:200;background:rgba(8,10,16,.72);align-items:flex-start}
.wt-setup-choice{width:100%;text-align:left;font:inherit;cursor:pointer}
.wt-setup-choice span{display:block}
.wt-setup-choice .wt-setup-icon{display:flex}
.wt-setup-choice:hover,.wt-setup-choice:focus-visible{border-color:#3b82f6}
.wt-setup-form{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:16px}
.wt-setup-form label{display:block;margin:0;font-size:12px;font-weight:600;color:var(--wt-text2)}
.wt-setup-form .wide{grid-column:1/-1}
.wt-setup-form input,.wt-setup-form select{display:block;width:100%;height:34px;margin-top:4px;padding:0 10px;box-sizing:border-box;border-radius:7px;border:1px solid var(--wt-border);background:var(--wt-bg3);color:var(--wt-text);font-size:13px}
.wt-setup-form small{display:block;margin-top:4px;font-weight:400;color:var(--wt-text2)}
#wt-setup-card{background:var(--wt-bg2);border:1px solid var(--wt-border);border-radius:16px;width:100%;max-width:640px;padding:28px 28px 24px;box-shadow:0 24px 64px rgba(0,0,0,.18)}
.wt-setup-steps{display:flex;align-items:center;gap:6px;margin-bottom:22px}
.wt-setup-step{display:flex;align-items:center;gap:6px;flex:1}
.wt-setup-dot{width:24px;height:24px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:700;flex-shrink:0}
.wt-setup-dot.done{background:#4ade80;color:#063a1c}
.wt-setup-dot.active{background:#3b82f6;color:#fff}
.wt-setup-dot.todo{background:var(--wt-card);color:var(--wt-text3);border:1px solid var(--wt-border)}
.wt-setup-line{flex:1;height:2px;background:var(--wt-border)}
.wt-setup-line.done{background:#4ade80}
.wt-setup-label{font-size:11px;color:var(--wt-text3);white-space:nowrap}
.wt-setup-h3{font-size:17px;font-weight:800;color:var(--wt-text);margin-bottom:4px}
.wt-setup-sub{font-size:13px;color:var(--wt-text2);margin-bottom:16px;line-height:1.5}
.wt-setup-hint{background:rgba(59,130,246,.1);border:1px solid rgba(59,130,246,.25);border-radius:8px;padding:10px 12px;font-size:12px;color:#60a5fa;margin-bottom:16px;display:flex;gap:8px;align-items:flex-start;line-height:1.5}
.wt-setup-row{display:flex;align-items:center;gap:10px;padding:10px 12px;background:var(--wt-card);border-radius:8px;margin-bottom:8px;border:1px solid var(--wt-border)}
.wt-setup-icon{width:30px;height:30px;border-radius:7px;display:flex;align-items:center;justify-content:center;flex-shrink:0;font-size:14px;background:rgba(59,130,246,.15)}
.wt-setup-info{flex:1;min-width:0}
.wt-setup-name{font-size:13px;font-weight:700;color:var(--wt-text)}
.wt-setup-meta{font-size:11px;color:var(--wt-text3);margin-top:1px}
.wt-setup-select{height:32px;padding:0 10px;border-radius:6px;border:1px solid var(--wt-border);background:var(--wt-bg2);font-size:12px;color:var(--wt-text);min-width:130px}
.wt-setup-actions{display:flex;justify-content:space-between;align-items:center;margin-top:18px;padding-top:14px;border-top:1px solid var(--wt-border)}
.wt-setup-btn{height:34px;padding:0 18px;border-radius:8px;font-size:12px;font-weight:700;cursor:pointer;border:1px solid var(--wt-border);background:var(--wt-card);color:var(--wt-text2)}
.wt-setup-btn:hover{background:var(--wt-cb)}
.wt-setup-btn-primary{background:#3b82f6;color:#fff;border:none}
.wt-setup-btn-primary:hover{background:#2563eb}
.wt-setup-btn-primary:disabled{opacity:.5;cursor:not-allowed}
.wt-setup-summary-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:18px}
.wt-setup-stat{background:var(--wt-card);border:1px solid var(--wt-border);border-radius:10px;padding:14px 10px;text-align:center}
.wt-setup-stat-val{font-size:22px;font-weight:800;color:#60a5fa}
.wt-setup-stat-lbl{font-size:10px;color:var(--wt-text3);margin-top:3px;text-transform:uppercase;letter-spacing:.5px}
.wt-setup-empty{text-align:center;padding:40px 20px}
.wt-setup-empty-icon{font-size:40px;margin-bottom:12px;opacity:.4}

/* Manage Warehouses (CRUD) */
#wt-wm-ov{display:none;position:absolute;inset:0;background:rgba(0,0,0,.6);z-index:85;align-items:center;justify-content:center}
#wt-wm-ov.open{display:flex}
#wt-wm-modal{background:#13151e;border:1px solid rgba(255,255,255,.1);border-radius:12px;width:400px;max-width:calc(100vw - 24px);max-height:82%;display:flex;flex-direction:column;box-shadow:0 24px 64px rgba(0,0,0,.6);overflow:hidden;animation:wtCfgIn .2s cubic-bezier(.34,1.56,.64,1)}
.wt-wm-body{flex:1;overflow-y:auto;padding:10px 14px 14px}
.wt-wm-body::-webkit-scrollbar{width:3px}
.wt-wm-body::-webkit-scrollbar-thumb{background:rgba(255,255,255,.08);border-radius:10px}
.wt-wm-add-btn{width:100%;height:32px;border-radius:7px;border:1px dashed rgba(59,130,246,.4);background:rgba(59,130,246,.06);color:#60a5fa;font-size:11px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:5px;margin-bottom:10px}
.wt-wm-add-btn:hover{background:rgba(59,130,246,.14)}
.wt-wm-search-wrap{position:relative;margin-bottom:8px}
.wt-wm-search{width:100%;height:32px;border-radius:7px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);color:#fff;font-size:11px;padding:0 28px;outline:none;box-sizing:border-box;transition:border-color .15s}
.wt-wm-search::placeholder{color:rgba(255,255,255,.3)}
.wt-wm-search:focus{border-color:#3b82f6}
.wt-wm-search-ico{position:absolute;left:9px;top:50%;transform:translateY(-50%);font-size:11px;color:rgba(255,255,255,.3);pointer-events:none}
.wt-wm-search-clear{position:absolute;right:7px;top:50%;transform:translateY(-50%);font-size:11px;color:rgba(255,255,255,.35);cursor:pointer;background:none;border:none;padding:2px;line-height:1}
.wt-wm-search-clear:hover{color:#fff}
.wt-wm-count{font-size:9px;color:rgba(255,255,255,.3);margin-bottom:8px;padding:0 2px}
.wt-wm-row{display:flex;align-items:center;gap:8px;padding:8px 9px;background:rgba(255,255,255,.04);border-radius:7px;border:1px solid rgba(255,255,255,.07);margin-bottom:5px}
.wt-wm-row-main{flex:1;min-width:0}
.wt-wm-row-name{font-size:11px;font-weight:700;color:#fff;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wt-wm-row-meta{font-size:9px;color:rgba(255,255,255,.35);margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wt-wm-badge{font-size:8px;font-weight:800;letter-spacing:.4px;text-transform:uppercase;padding:2px 6px;border-radius:10px;flex-shrink:0}
.wt-wm-badge.Building{background:rgba(167,139,250,.18);color:#a78bfa}
.wt-wm-badge.Floor{background:rgba(96,165,250,.18);color:#60a5fa}
.wt-wm-badge.Slot{background:rgba(74,222,128,.18);color:#4ade80}
.wt-wm-badge.Zone{background:rgba(45,212,191,.18);color:#2dd4bf}
.wt-wm-badge.Level{background:rgba(251,191,36,.18);color:#fbbf24}
.wt-wm-badge.Tote{background:rgba(244,114,182,.18);color:#f472b6}
.wt-wm-badge.disabled{background:rgba(248,113,113,.18);color:#f87171}
.wt-wm-icon-btn{width:24px;height:24px;border-radius:5px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);color:rgba(255,255,255,.6);font-size:11px;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;flex-shrink:0}
.wt-wm-icon-btn:hover{background:rgba(255,255,255,.14);color:#fff}
.wt-wm-icon-btn.danger:hover{background:rgba(248,113,113,.2);color:#f87171}
.wt-wm-empty{text-align:center;padding:30px 10px;color:rgba(255,255,255,.3);font-size:11px}

/* Warehouse create/edit form */
#wt-whform-ov{display:none;position:absolute;inset:0;background:rgba(0,0,0,.65);z-index:90;align-items:center;justify-content:center}
#wt-whform-ov.open{display:flex}
#wt-whform-modal{background:#13151e;border:1px solid rgba(255,255,255,.1);border-radius:12px;width:360px;max-width:calc(100vw - 24px);max-height:86%;display:flex;flex-direction:column;box-shadow:0 24px 64px rgba(0,0,0,.6);overflow:hidden;animation:wtCfgIn .2s cubic-bezier(.34,1.56,.64,1)}
.wt-whform-body{flex:1;overflow-y:auto;padding:14px}
.wt-whform-body::-webkit-scrollbar{width:3px}
.wt-whform-body::-webkit-scrollbar-thumb{background:rgba(255,255,255,.08);border-radius:10px}
.wt-whform-field{display:flex;flex-direction:column;gap:4px;margin-bottom:12px}
.wt-whform-field label{font-size:10px;color:rgba(255,255,255,.5);font-weight:600}
.wt-whform-field input,.wt-whform-field select{height:32px;padding:0 10px;border-radius:7px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);color:#fff;font-size:11px;outline:none;width:100%;box-sizing:border-box}
.wt-whform-field input:focus,.wt-whform-field select:focus{border-color:#3b82f6}
.wt-whform-field select option{background:#13151e;color:#fff}
.wt-whform-hint{font-size:9px;color:rgba(255,255,255,.3)}
.wt-whform-row2{display:flex;gap:8px}
.wt-whform-row2>.wt-whform-field{flex:1}
.wt-whform-check{display:flex;align-items:center;gap:7px;font-size:11px;color:rgba(255,255,255,.7);margin-bottom:12px;cursor:pointer}
.wt-whform-check input{width:14px;height:14px;flex-shrink:0}
.wt-whform-uom-row{display:flex;gap:6px;align-items:center;margin-bottom:6px}
.wt-whform-uom-row select{flex:1.4;height:30px;border-radius:6px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);color:#fff;font-size:10px;padding:0 8px}
.wt-whform-uom-row input{flex:1;height:30px;border-radius:6px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);color:#fff;font-size:10px;padding:0 8px;outline:none;box-sizing:border-box}
.wt-whform-err{background:rgba(248,113,113,.12);border:1px solid rgba(248,113,113,.3);color:#f87171;font-size:10px;padding:8px 10px;border-radius:7px;margin-bottom:12px;line-height:1.5}
.wt-whform-footer{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:10px 14px;border-top:1px solid rgba(255,255,255,.07);flex-shrink:0}
.wt-whform-footer-right{display:flex;gap:8px}
.wt-btn-danger-text{background:none;border:none;color:#f87171;font-size:10px;cursor:pointer;padding:6px 4px}
.wt-btn-danger-text:hover{text-decoration:underline}
.wt-btn-save:disabled,.wt-btn-delete:disabled{opacity:.6;cursor:default}

/* Delete confirmation */
#wt-whdel-ov{display:none;position:absolute;inset:0;background:rgba(0,0,0,.7);z-index:95;align-items:center;justify-content:center}
#wt-whdel-ov.open{display:flex}
#wt-whdel-box{background:#13151e;border:1px solid rgba(255,255,255,.1);border-radius:12px;width:290px;max-width:calc(100vw - 24px);padding:18px;box-shadow:0 24px 64px rgba(0,0,0,.6)}
.wt-whdel-title{font-size:13px;font-weight:700;margin-bottom:6px;color:#fff}
.wt-whdel-msg{font-size:11px;color:rgba(255,255,255,.5);margin-bottom:16px;line-height:1.5}
.wt-whdel-actions{display:flex;justify-content:flex-end;gap:8px}
.wt-btn-delete{height:32px;padding:0 14px;border-radius:7px;border:none;background:#dc2626;color:#fff;font-size:11px;font-weight:700;cursor:pointer}
.wt-btn-delete:hover{background:#b91c1c}
@media(max-width:600px){
  #wt-wm-modal{width:calc(100vw - 24px)}
  #wt-whform-modal{width:calc(100vw - 24px)}
}
`;

/* ─────────────────────────────────────────────────────────────
   STORE  (shared reactive state)
───────────────────────────────────────────────────────────── */
const FORM_EXTRAS = { custom_wms_settings:'', wt_render_mode:'', wt_bay_type:'', wt_max_weight_kg:0, wt_weight_limit_action:'Warn', wt_length:0, wt_breadth:0, wt_pos_x:'', wt_pos_y:'', wt_rotation:'0' };

const store = reactive({
  isDark: true,
  curView: '3d',
  groups: [],
  curGrp: null,
  slots: [],
  loading: false,
  searchQuery: '',
  selKey: null,
  dpOpen: false,
  dpData: null,
  imOpen: false,
  imData: null,
  imKeepTabs: false,
  cfgOpen: false,
  cfgSlot: null,
  cfgLvs: [],
  // Setup wizard
  setupChecking: true,
  setupComplete: false,
  setupStep: 1,
  setupMode: null,   // 'new' (build a layout) or 'map' (label the warehouses that are there)
  setupOpen: false,  // the wizard over a map that is already set up, to add a layout
  setupNew: {company:'', building:'Main Building', floor:'Ground Floor', bays:'A-D', rows:10, tiers:4, uom:'', capacity:''},
  setupPreview: null,
  setupMade: null,
  setupScan: null,
  setupMapping: {},
  setupSaving: false,
  setupSummary: null,
  fpOpen: false,
  fpRows: [],
  fpAllSlots: [],
  fpGroup: null,
  fpSaveOk: false,
  fpDragIdx: null,
  fpDragOverIdx: null,
  fpSaving: false,
  ttVisible: false,
  ttX: 0,
  ttY: 0,
  ttData: null,
  threeReady: false,
  sidebarOpen: false,
  // the map: a warehouse and everything under it, drawn in place; Edit layout drags blocks (metres, half-metre steps)
  mapMode: false, mapRoot: null, mapData: null, mapLoading: null, mapEdit: false, mapSel: null, mapDirty: {}, mapHover: null,
  navDir: '', navFrom: null,  // the nav bar: which way you last moved, and what you came up from
  // left pane: the warehouse tree, a level at a time
  treeRoots: [], treeCompanies: 1, treeKids: {}, treeOpen: {}, treeLoading: {}, treeSel: null, treeFilter: '',
  aisleMode: false,
  aislePickerOpen: false,
  aisleGaps: [],
  _aisleStartX: 0,
  canEdit: false,
  canMove: false,    // may this user post stock transfers
  mvDrag: null,      // the item being dragged: {it, slot, lv, x, y, over: {slot, lv} | null}
  mv: null,          // the Move dialog: {it, slot, lv, target, qty, batch, serials, info, error, saving}
  canReport: false,  // may this user report a problem
  canBook: false,    // may this user book a level
  spot: {item:'', qty:1, rows:null, busy:false},  // Find the best spot
  plans: {},         // {floor: {url, width, x, y}}: its drawing, under the racks
  bookings: [], bookLv: null, bookFor: '', bookHours: '',  // booked levels, and the one about to be booked
  tidy: null,        // {moves, freed}
  glow: null,        // {name, at}: what is coloured by a list instead of a view
  panel: null, panelArgs: {}, panelBusy: false,  // the list the server filled, and what was asked
  problems: [],      // open problems of what is on screen (get_problems)
  owners: null,      // {areas, level_area} of what is on screen (get_owners)
  listOpen: null,    // the list over the map, one of LISTS
  wall: null,        // the live wall screen: {floors, at, title, moves, alerts, picks, moves_today, error}
  profiles: {},      // every WMS Settings by name: {labels, bay_fill, views, view_default, health, moves, problems, …}
  stack: null,       // floors one above the other: null until somebody chooses, then true or false
  live: null,        // today's sales of what is open: {count, amount, moves, since} (api/shop.py)
  colorBy: null, legend: [], colors: {},  // Colour by; null until the first floor picks its settings' default
  defaultWs: null,   // the default WMS Settings
  ws: null,          // the WMS Settings the selected floor follows
  canView: true,
  // Manage Warehouses (CRUD)
  whManageOpen: false,
  whManageList: [],
  whManageLoading: false,
  whManageSearch: '',
  whFormOpen: false,
  whFormMode: 'create',   // 'create' | 'edit'
  whFormLoading: false,
  whFormSaving: false,
  whFormError: '',
  whFormLockType: false,  // true when opened via "+ Add level" - context is fixed to Level under a known Slot
  whForm: {
    name: null, warehouse_name: '', company: '', wt_warehouse_type: 'Slot',
    parent_warehouse: '', is_group: true, wt_row: 0, wt_col: 0, wt_row_gap: 0,
    uom_capacities: [],
  },
  whParentOptions: [],
  whCompanies: [],
  whUomOptions: [],
  whDeleteTarget: null,
  whDeleting: false,
  whBayTypes: [],
  imAllItems: {},     // level warehouse -> full item list, loaded on demand
  v2Mode: '',  // 2D: cards, plan or bins; '' until one is chosen: where 2D opens (mode() in View2D)
  searchHits: [],     // serial / batch / item hits across floors (server)
  found: null,        // the same by item, with totals: {items, others, more}
  foundAll: null,     // the item whose places are all shown
  searchOpen: false,
  toast: null,
  ready: false, pendingHit: null,  // a level another page asked for ({floor, slot, warehouse}) before the map was up
});

/* ─────────────────────────────────────────────────────────────
   COMPUTED HELPERS
───────────────────────────────────────────────────────────── */
function filteredSlots() {  // 2D greys out the others
  if (!store.searchQuery) return store.slots;
  const q = store.searchQuery.toLowerCase();
  const hitWh = new Set(store.searchHits.map(h=>h.warehouse));
  return store.slots.filter(sl =>
    sl.levels.some(lv => hitWh.has(lv.wh) ||
      (lv.items||[]).some(it =>
        (it.c||'').toLowerCase().includes(q) ||
        (it.n||'').toLowerCase().includes(q)
      )
    )
  );
}

function hudStats() {
  const slots = store.slots;
  const bins  = slots.flatMap(sl => sl.levels);
  const total = bins.length;
  const occ   = bins.filter(lvHasStock).length;
  const byUom = qtyByUom(bins);
  return { total, occ, free: total-occ, qty: fmtUoms(byUom, 1), qtyTitle: fmtUoms(byUom, 20) };
}

/* ─────────────────────────────────────────────────────────────
   THREE.JS ENGINE  (extracted from WarehouseTheatreApp)
───────────────────────────────────────────────────────────── */
class ThreeEngine {
  constructor() {
    this.meshMap = {};
    this.theta=.65; this.phi=.78; this.radius=28; this.panX=0; this.panZ=0;
    this.tT=.65; this.tP=.78; this.tR=28; this.tPX=0; this.tPZ=0;
    this.panY=0; this.tPY=0;  // the height looked at: the middle of stacked floors
    this.drag=false; this.rDrag=false; this.lx=0; this.ly=0;
    this.hovKey=null;
    this._animRunning=false;
    this.aisleMode=false;
    this.lit={};  // {mesh key: until when it glows} on the wall screen
  }

  init(canvas, cwEl) {
    const THREE = window.THREE;
    this.canvas=canvas; this.cwEl=cwEl;
    this.renderer = new THREE.WebGLRenderer({canvas, antialias:true, alpha:false});
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio,2));
    this.renderer.shadowMap.enabled=true;
    this.renderer.shadowMap.type=THREE.PCFSoftShadowMap;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color();
    this.scene.fog = new THREE.Fog(0,50,130);
    this.camera = new THREE.PerspectiveCamera(45,1,.1,200);
    this.camera.position.set(14,18,24);
    this.camera.lookAt(0,0,0);
    this.scene.add(new THREE.AmbientLight(0xffffff,.4));
    const dL = new THREE.DirectionalLight(0xffffff,.8);
    dL.position.set(12,22,12); dL.castShadow=true;
    dL.shadow.mapSize.set(2048,2048);
    dL.shadow.camera.left=-30; dL.shadow.camera.right=30;
    dL.shadow.camera.top=30; dL.shadow.camera.bottom=-30;
    this.scene.add(dL);
    const fL = new THREE.DirectionalLight(0x4060ff,.25);
    fL.position.set(-10,6,-10); this.scene.add(fL);
    this.ptL = new THREE.PointLight(0x60a5fa,.5,60);
    this.ptL.position.set(0,16,0); this.scene.add(this.ptL);
    const fl = new THREE.Mesh(
      new THREE.PlaneGeometry(80,80),
      new THREE.MeshStandardMaterial({roughness:.95,metalness:.05})
    );
    fl.rotation.x=-Math.PI/2; fl.position.y=-.02; fl.receiveShadow=true;
    this.scene.add(fl); this.floorMesh=fl;
    this.paintTheme();
    const gc = store.isDark?0x181c28:0xdde1e7;
    this.grid=new THREE.GridHelper(80,40,gc,gc); this.scene.add(this.grid);
    this.dirLight=dL; this.maxR=60;
    this.rootGrp = new THREE.Group();
    this.scene.add(this.rootGrp);
    this._sizeRenderer();
    this._startAnimate();
    // The loop stops while the viewer is hidden (other desk page, background tab, 2D view);
    // coming back resizes the canvas or fires visibilitychange, which restarts it.
    new ResizeObserver(()=>{ this._sizeRenderer(); this._startAnimate(); }).observe(cwEl);
    document.addEventListener('visibilitychange', ()=>this._startAnimate());
    store.threeReady=true;
  }

  // background, fog and ground in the colours of the theme; the grid follows in setExtent
  paintTheme() {
    const bg=store.isDark?0x0c0e14:0xf0f2f5;
    this.scene.background.setHex(bg); this.scene.fog.color.setHex(bg); this.renderer.setClearColor(bg,1);
    this.floorMesh.material.color.setHex(store.isDark?0x0a0c12:0xa3a6ab);
  }

  _sizeRenderer() {
    const w=this.cwEl.clientWidth, h=this.cwEl.clientHeight;
    if (!w||!h) return;
    this.renderer.setSize(w,h,false);
    this.camera.aspect=w/h;
    this.camera.updateProjectionMatrix();
  }

  _startAnimate() {
    if (this._animRunning) return;
    if (!this._visible()) return;
    this._animRunning=true;
    const loop=()=>{
      if (!this._visible()) { this._animRunning=false; return; }
      requestAnimationFrame(loop);
      const t=performance.now()*.001;
      this.theta  +=(this.tT -this.theta) *.08;
      this.phi    +=(this.tP -this.phi)   *.08;
      this.radius +=(this.tR -this.radius)*.08;
      this.panX   +=(this.tPX-this.panX)  *.08;
      this.panZ   +=(this.tPZ-this.panZ)  *.08;
      this.panY   +=(this.tPY-this.panY)  *.08;
      this._updateCamera();
      if (store.wall) this.tT+=.0012;
      this._glow();
      this.ptL.position.x=Math.sin(t*.35)*7;
      this.ptL.position.z=Math.cos(t*.35)*7;
      this.renderer.render(this.scene,this.camera);
    };
    loop();
  }

  // the wall screen: goods moved here; the search: goods are here
  light(levels, ms=9000) {
    Object.entries(this.meshMap).forEach(([k,d])=>{ if (levels.includes(d.lv.wh)) this.lit[k]=performance.now()+ms; });
  }
  _glow() {
    const now=performance.now();
    Object.entries(this.lit).forEach(([k,until])=>{
      const d=this.meshMap[k];
      if (!d || now>until) { delete this.lit[k]; if (d) this.highlight(store.selKey); return; }
      d.shellM.material.color.setHex(until===Infinity ? 0x38bdf8 : 0xfde047);  // found by the search : just moved
      d.shellM.material.opacity=.35+.45*Math.abs(Math.sin(now*.004));
    });
  }

  // a pin over each level with an open problem; one on a whole slot stands on its top level
  drawPins() {
    if (!this.rootGrp) return;
    (this.pins||[]).forEach(sp=>{ this.rootGrp.remove(sp); sp.material.map.dispose(); sp.material.dispose(); });
    this.pins=[];
    if (this.path) { this.rootGrp.remove(this.path); this.path.geometry.dispose(); this.path.material.dispose(); this.path=null; }
    const points=safetyPoints(), walk=walkPath();
    if (!store.problems.length && !points.length && walk.length<2 && !store.searchHits.length) return;
    this.rootGrp.updateWorldMatrix(true, true);
    const all=Object.values(this.meshMap), done=new Set(), THREE=window.THREE;
    const spot=wh=>all.find(x=>x.lv.wh===wh) || all.filter(x=>x.slot.wh===wh).pop();
    points.forEach(p=>{
      const d=spot(p.warehouse); if (!d) return;
      const sp=this.label(p.title, .024, '#86efac'); sp.material.sizeAttenuation=false;
      this.rootGrp.worldToLocal(d.proxy.getWorldPosition(sp.position)); sp.position.y+=.9;
      this.rootGrp.add(sp); this.pins.push(sp);
    });
    const stops=walk.map(spot).filter(Boolean).map(d=>{ const v=this.rootGrp.worldToLocal(d.proxy.getWorldPosition(new THREE.Vector3())); v.y=.15; return v; });
    if (stops.length>1) {
      this.path=new THREE.Line(new THREE.BufferGeometry().setFromPoints(stops), new THREE.LineBasicMaterial({color:0x22c55e, depthTest:false}));
      this.path.renderOrder=5; this.rootGrp.add(this.path);
    }
    store.problems.forEach(p=>{
      const d=all.find(x=>x.lv.wh===p.location) || all.filter(x=>x.slot.wh===p.location).pop();
      if (!d || done.has(p.location)) return;
      done.add(p.location);
      const n=pinsAt(p.location).length;
      const sp=this.label('⚠ '+(n>1?n+' problems':p.type), .024, p.overdue?'#fca5a5':'#fde68a');
      sp.material.sizeAttenuation=false;  // the same size on screen however far away: .024 of the distance
      this.rootGrp.worldToLocal(d.proxy.getWorldPosition(sp.position));
      sp.position.y+=.6;
      this.rootGrp.add(sp); this.pins.push(sp);
    });
    const at={};  // one pin on each rack or stand, however many of its levels hold it
    store.searchHits.forEach(h=>{ const d=spot(h.warehouse); if (d) (at[d.slot.wh]=at[d.slot.wh]||{d, hs:[]}).hs.push(h); });
    Object.values(at).forEach(({d, hs})=>{
      const one=hs.every(h=>h.item && h.item===hs[0].item && h.kind===hs[0].kind);
      const sp=this.label('📍 '+(one ? fmt(hs.reduce((n,h)=>n+h.qty, 0)) : hs.length>1 ? new Set(hs.map(h=>h.ref)).size+' found' : hs[0].ref), .026, '#7dd3fc');
      sp.material.sizeAttenuation=false; sp.center.set(.5, -.7); sp.renderOrder=11;  // above a problem's pin
      this.rootGrp.worldToLocal(d.proxy.getWorldPosition(sp.position)); sp.position.y+=.6;
      this.rootGrp.add(sp); this.pins.push(sp);
    });
  }

  _visible() {
    return !document.hidden && !!this.cwEl && this.cwEl.offsetParent!==null && store.curView==='3d';
  }

  _clear() {
    // free GPU memory of the previous floor: removing meshes alone leaks their geometries and materials
    this.rootGrp.traverse(o=>{
      if (o.isInstancedMesh) o.dispose();
      if (o.geometry) o.geometry.dispose();
      if (o.material) (Array.isArray(o.material)?o.material:[o.material]).forEach(m=>{ if (m.map) m.map.dispose(); m.dispose(); });
    });
    while (this.rootGrp.children.length) this.rootGrp.remove(this.rootGrp.children[0]);
  }

  _updateCamera() {
    if (this.aisleMode) {
      // First-person: camera stays at aisle height, looks along Z axis
      this.camera.position.set(this.fpX, this.fpY, this.fpZ);
      this.camera.lookAt(this.fpX + Math.sin(this.fpYaw), this.fpY + this.fpPitch, this.fpZ + Math.cos(this.fpYaw));
      return;
    }
    this.camera.position.set(
      this.panX+this.radius*Math.sin(this.phi)*Math.sin(this.theta),
      this.panY+this.radius*Math.cos(this.phi),
      this.panZ+this.radius*Math.sin(this.phi)*Math.cos(this.theta)
    );
    this.camera.lookAt(this.panX,this.panY,this.panZ);
  }

  enterAisleView(aisleZ) {
    // Position camera at human height in the aisle
    this.aisleMode = true;
    this.fpX = 0;
    this.fpY = 2.2;  // ~human eye height
    this.fpZ = aisleZ;
    this.fpYaw = Math.PI; // looking along -Z (down the aisle)
    this.fpPitch = 0;
    this.fpSpeed = 0.15;
    store.aisleMode = true;
  }

  exitAisleView() {
    this.aisleMode = false;
    store.aisleMode = false;
    // Restore orbit view
    this.tT=.65; this.tP=.78; this.tR=28; this.tPX=0; this.tPZ=0;
  }

  moveAisle(forward, strafe, turnY, turnX) {
    if (!this.aisleMode) return;
    this.fpYaw += turnY * 0.02;
    this.fpPitch = Math.max(-0.8, Math.min(0.8, this.fpPitch + turnX * 0.02));
    this.fpX += Math.sin(this.fpYaw) * forward * this.fpSpeed + Math.cos(this.fpYaw) * strafe * this.fpSpeed;
    this.fpZ += Math.cos(this.fpYaw) * forward * this.fpSpeed - Math.sin(this.fpYaw) * strafe * this.fpSpeed;
  }

  buildScene(slots, keepCamera=false) {
    const THREE=window.THREE;
    this._clear();
    this.meshMap={}; this.blockMap={}; this._tgt=this.rootGrp;
    if (!keepCamera) this.setExtent(30);
    const parking = store.curGrp?.render_mode === 'Parking';
    store.selKey=null;
    const baseMat =new THREE.MeshStandardMaterial({color:store.isDark?0x1a2235:0xdde3ef,roughness:.8,metalness:.25});
    const pilMat  =new THREE.MeshStandardMaterial({color:store.isDark?0x2d3a52:0xc5cdd8,roughness:.7,metalness:.4});
    const shelfMat=new THREE.MeshStandardMaterial({color:store.isDark?0x22304a:0xcfd6e0,roughness:.9});
    this.paintTheme();
    this._mats={baseMat, pilMat, shelfMat};
    // slots by their X/Y when set, else on the row/column grid (slotPlaces), centred on the origin
    const lay=this.slotPlaces(slots), shop=prof(store.curGrp?.ws).shop;
    if (shop && slots.length) {
      const g=new THREE.Group(), pl=Object.fromEntries(Object.entries(lay.places).map(([k,p])=>[k,{...p, x:p.x+1, y:p.y+1}]));
      g.position.set(-lay.w/2-1, 0, -lay.d/2-1); this.rootGrp.add(g); this._tgt=g; this.shopGround(slots, pl, lay.w+2, lay.d+2.4, shop); this._tgt=this.rootGrp;
      if (!keepCamera) { this.setExtent(Math.max(20, lay.w*.95, lay.d*1.1)); this.tT=.45; this.tP=.95; }
    }
    slots.forEach(sl=>{
      const p=lay.places[sl.wh];
      this._slotMeshes(sl, p.x+p.w/2-lay.w/2, p.y+p.d/2-lay.d/2, parking, p.w, p.d);
    });
    this.drawPins();
    this._startAnimate();
  }

  // one slot's meshes at (cx, cz) in this._tgt: a rack of shelves, or a parking pillar with its bays
  _slotMeshes(sl, cx, cz, parking, w=2.2, d=2.2) {
    const THREE=window.THREE, SW=2.2, SD=2.2, LVH=1.0, BASE=.1;
    const {baseMat, pilMat} = this._mats;
    const shelfMat = this._mats.shelfMat;
    const nL=sl.levels.length;
    if (parking) { this._parkingSlot(sl, cx, cz, SW, SD, BASE, baseMat, pilMat); return; }
    if (shopOf(sl)) { this.fixture(sl, cx, cz, w, d, shopOf(sl)); return; }
      const base=new THREE.Mesh(new THREE.BoxGeometry(SW,BASE,SD),baseMat);
      base.position.set(cx,BASE/2,cz); base.castShadow=true; base.receiveShadow=true;
      this._tgt.add(base);
      [[-1,-1],[-1,1],[1,-1],[1,1]].forEach(([dx,dz])=>{
        const p=new THREE.Mesh(new THREE.BoxGeometry(.06,nL*LVH+BASE,.06),pilMat);
        p.position.set(cx+dx*(SW/2-.04),(nL*LVH+BASE)/2,cz+dz*(SD/2-.04));
        p.castShadow=true; this._tgt.add(p);
      });
      sl.levels.forEach((lv,li)=>{
        const lp=lvFill(lv), hs=lvPaint(lv).on;
        const col=lvColInt(lv);
        const y0=BASE+li*LVH;
        const shelf=new THREE.Mesh(new THREE.BoxGeometry(SW,.024,SD),shelfMat);
        shelf.position.set(cx,y0+.012,cz); this._tgt.add(shelf);
        const shell=new THREE.Mesh(
          new THREE.BoxGeometry(SW-.08,LVH-.03,SD-.08),
          new THREE.MeshStandardMaterial({color:hs?col:(store.isDark?0x0f1520:0xdde3ef),transparent:true,opacity:hs?.13:.06,side:THREE.BackSide,roughness:.3,depthWrite:false})
        );
        shell.position.set(cx,y0+LVH/2,cz); this._tgt.add(shell);
        let fillM=null;
        if (hs){
          const fh=Math.max(.05,(Math.min(lp==null?35:lp,100)/100)*(LVH-.12));
          fillM=new THREE.Mesh(
            new THREE.BoxGeometry(SW-.26,fh,SD-.26),
            new THREE.MeshStandardMaterial({color:col,roughness:.38,metalness:.14,emissive:col,emissiveIntensity:.2})
          );
          fillM.position.set(cx,y0+.06+fh/2,cz); fillM.castShadow=true;
          this._tgt.add(fillM);
        }
        const proxy=new THREE.Mesh(
          new THREE.BoxGeometry(SW-.06,LVH-.02,SD-.06),
          new THREE.MeshBasicMaterial({transparent:true,opacity:0,depthWrite:false})
        );
        proxy.position.set(cx,y0+LVH/2,cz);
        proxy.userData={slot:sl,lv,key:lvKey(sl,lv)};
        this._tgt.add(proxy);
        this.meshMap[lvKey(sl,lv)]={fillM,shellM:shell,proxy,lv,slot:sl,li,col};
      });
  }

  // Parking layout: the slot is a pillar and its levels are bays side by side on the ground around it.
  _parkingSlot(sl, cx, cz, SW, SD, BASE, baseMat, pilMat) {
    const THREE=window.THREE;
    const n=Math.max(1,sl.levels.length), gc=Math.ceil(Math.sqrt(n)), gr=Math.ceil(n/gc);
    const cw=SW/gc, cd=SD/gr;
    const post=new THREE.Mesh(new THREE.BoxGeometry(.14,1.4,.14),pilMat);
    post.position.set(cx,.7,cz); post.castShadow=true; this._tgt.add(post);
    sl.levels.forEach((lv,li)=>{
      const lp=lvFill(lv), hs=lvPaint(lv).on;
      const col=lvColInt(lv);
      const bx=cx-SW/2+cw*(li%gc)+cw/2, bz=cz-SD/2+cd*Math.floor(li/gc)+cd/2;
      const pad=new THREE.Mesh(new THREE.BoxGeometry(cw-.1,BASE,cd-.1),baseMat);
      pad.position.set(bx,BASE/2,bz); pad.receiveShadow=true; this._tgt.add(pad);
      const shell=new THREE.Mesh(
        new THREE.BoxGeometry(cw-.16,.7,cd-.16),
        new THREE.MeshStandardMaterial({color:hs?col:(store.isDark?0x0f1520:0xdde3ef),transparent:true,opacity:hs?.13:.06,side:THREE.BackSide,roughness:.3,depthWrite:false})
      );
      shell.position.set(bx,BASE+.35,bz); this._tgt.add(shell);
      let fillM=null;
      if (hs){
        const h=.25+.45*(Math.min(lp==null?60:lp,100)/100);  // occupied bay: a block sized by fill
        fillM=new THREE.Mesh(
          new THREE.BoxGeometry(cw-.3,h,cd-.3),
          new THREE.MeshStandardMaterial({color:col,roughness:.38,metalness:.14,emissive:col,emissiveIntensity:.2})
        );
        fillM.position.set(bx,BASE+h/2,bz); fillM.castShadow=true; this._tgt.add(fillM);
      }
      const proxy=new THREE.Mesh(
        new THREE.BoxGeometry(cw-.1,.8,cd-.1),
        new THREE.MeshBasicMaterial({transparent:true,opacity:0,depthWrite:false})
      );
      proxy.position.set(bx,BASE+.4,bz);
      proxy.userData={slot:sl,lv,key:lvKey(sl,lv)};
      this._tgt.add(proxy);
      this.meshMap[lvKey(sl,lv)]={fillM,shellM:shell,proxy,lv,slot:sl,li,col};
    });
  }


  // ── the map: a whole site drawn in place (any warehouse with its subtree) ──
  // Sizes are metres. A warehouse stands at (X, Y) from its parent's top-left corner, length along X and breadth along
  // Y (Rotation 90 swaps them). Warehouses with no position are packed in rows after the placed ones, so the map works
  // before anyone lays it out. A Floor draws its slots (racks or parking bays) inside its footprint, scaled to fit.
  setExtent(size) {
    const THREE=window.THREE, R=Math.max(20, size);
    this.maxR=R*2.4; this.tR=Math.min(this.maxR, R*1.3); this.tPX=0; this.tPZ=0; this.tPY=0;
    this.camera.far=R*8; this.camera.updateProjectionMatrix();
    this.scene.fog.near=R*1.6; this.scene.fog.far=R*5;
    const span=Math.max(80, R*3);
    this.floorMesh.scale.set(span/80, span/80, 1);
    this.scene.remove(this.grid); this.grid.geometry.dispose();
    const gc = store.isDark?0x181c28:0xdde1e7;
    this.grid=new THREE.GridHelper(span, Math.round(span/2), gc, gc); this.scene.add(this.grid);
    const sc=this.dirLight.shadow.camera, h=Math.max(30, R*0.8);
    sc.left=-h; sc.right=h; sc.top=h; sc.bottom=-h; sc.far=R*6; sc.updateProjectionMatrix();
    this.dirLight.position.set(R*0.5, R, R*0.5);
  }

  label(text, metres, color='#e2e8f0') {
    const THREE=window.THREE, c=document.createElement('canvas'), x=c.getContext('2d'), px=48;
    x.font=`700 ${px}px -apple-system,Inter,sans-serif`;
    const w=Math.ceil(x.measureText(text).width)+24; c.width=w; c.height=px+18;
    x.font=`700 ${px}px -apple-system,Inter,sans-serif`;
    x.fillStyle='rgba(12,14,20,.72)'; x.fillRect(0,0,w,c.height);
    x.fillStyle=color; x.textBaseline='middle'; x.fillText(text,12,c.height/2+2);
    const sp=new THREE.Sprite(new THREE.SpriteMaterial({map:new THREE.CanvasTexture(c),depthTest:false,transparent:true}));
    const h=metres; sp.scale.set(h*w/c.height, h, 1); sp.renderOrder=10;
    return sp;
  }

  // where each slot of a floor stands, in the floor's own metres from its top-left corner: by its X/Y when set,
  // else on the row/column grid (row gaps kept)
  slotPlaces(slots) {
    const SW=2.2, SD=2.2, GAP=.6, out={};
    const placed=slots.some(s=>s.x!=null || s.y!=null);
    if (placed) {
      let w=0, d=0;
      slots.forEach(s=>{
        const sw=parseFloat(s.length)||SW, sd=parseFloat(s.breadth)||SD, x=parseFloat(s.x)||0, y=parseFloat(s.y)||0;
        out[s.wh]={x, y, w:sw, d:sd}; w=Math.max(w, x+sw); d=Math.max(d, y+sd);
      });
      // slots still without a position go on a grid below the placed ones
      const rest=slots.filter(s=>s.x==null && s.y==null);
      rest.forEach((s,i)=>{ const x=(i%6)*(SW+GAP), y=d+GAP+Math.floor(i/6)*(SD+GAP); out[s.wh]={x, y, w:SW, d:SD}; });
      if (rest.length) { w=Math.max(w, Math.min(rest.length,6)*(SW+GAP)-GAP); d+=GAP+Math.ceil(rest.length/6)*(SD+GAP)-GAP; }
      return {places:out, w:Math.max(w, SW), d:Math.max(d, SD)};
    }
    const cols=Math.max(...slots.map(s=>s.col),0)+1, maxRow=Math.max(...slots.map(s=>s.row),0), rowZ={};
    let z=0;
    for (let r=0;r<=maxRow;r++){ rowZ[r]=z; const rs=slots.filter(s=>s.row===r); z+=SD+GAP+(rs.length?(parseFloat(rs[0].row_gap)||0):0); }
    slots.forEach(s=>{ out[s.wh]={x:s.col*(SW+GAP), y:rowZ[s.row]||0, w:SW, d:SD}; });
    return {places:out, w:Math.max(cols*(SW+GAP)-GAP, SW), d:Math.max(z-GAP, SD)};
  }

  buildMap(data, keepCamera=false) {
    const THREE=window.THREE;
    this._clear();
    this.meshMap={}; this.blockMap={}; store.selKey=null;
    this.paintTheme();
    const stack=stackOn(), {nodes, kids, root}=mapLayout(data, stack), W=root._w, D=root._d;
    let tall=0;
    const TONE=store.isDark?[0x1d2a44,0x22324f,0x1a2438,0x253555]:[0xdfe7f3,0xd3deee,0xe8eef7,0xcbd7ea];
    const draw=(n, frame, depth)=>{
      const grp=new THREE.Group(); grp.position.set(n._x||0, n._lift||0, n._y||0); frame.add(grp);
      tall=Math.max(tall, n._lift||0);
      const y=.02+depth*.03;
      const pad=new THREE.Mesh(new THREE.BoxGeometry(n._w, .04, n._d),
        new THREE.MeshStandardMaterial({color:n._lift!=null&&store.isDark?0x475569:TONE[depth%TONE.length], roughness:.95, transparent:true, opacity:depth?0.9:0.55}));
      pad.position.set(n._w/2, y, n._d/2); pad.receiveShadow=true; grp.add(pad);
      const edge=new THREE.LineSegments(new THREE.EdgesGeometry(pad.geometry),
        new THREE.LineBasicMaterial({color:store.isDark?0x3b82f6:0x2563eb, transparent:true, opacity:depth?0.55:0.3}));
      edge.position.copy(pad.position); grp.add(edge);
      const alone=n.type==='Floor' && (kids[n.parent]||[]).length===1;  // an area's one floor: the area's label says it
      if (n._lift!=null) {  // a floor of a stack: its slab, posts down to the one below, and its name beside it
        const slab=boxM(n._w, .16, n._d, paint(store.isDark?0x334155:0xe2e8f0)); slab.position.set(n._w/2, y-.1, n._d/2); grp.add(slab);
        if (n._lift) [[0,0],[1,0],[0,1],[1,1]].forEach(([a,b])=>{ const post=boxM(.09, n._rise, .09, paint(0x94a3b8, {transparent:true, opacity:.55})); post.castShadow=false; post.position.set(a*n._w, y-.1-n._rise/2, b*n._d); grp.add(post); });
        const gone=(n._slots||[]).flatMap(s=>s.levels).filter(v=>v.shelf && !lvHasStock(v)).length;
        const tag=this.label(n.label+(gone?'  ·  '+gone+' empty':''), Math.max(.9, n._w*.045)); tag.position.set(-tag.scale.x/2-.6, 1, n._d); grp.add(tag);
      } else if (n.id!==data.root && !alone) {
        const lbl=this.label(n.label, Math.max(.6, Math.min(depth<=1?3:1.6, Math.min(n._w,n._d)*.12)));
        const roof=Math.max(0, ...(kids[n.id]||[]).map(k=>k._lift||0));  // stacked floors: the name stands on top
        lbl.position.set(roof ? n._w/2 : Math.min(n._w/2, lbl.scale.x/2+.3), roof ? roof+4.5 : 1.2+depth*.15, .2); grp.add(lbl);
      }
      this.blockMap[n.id]={grp, pad, edge, node:n, frame, kind:'node', parent:n.parent};
      pad.userData={block:n.id};
      const content=new THREE.Group();
      if (String(n.rotation)==='90') { content.position.set(n._w,0,0); content.rotation.y=-Math.PI/2; }
      grp.add(content);
      if (n.type==='Floor') {
        const fl=new THREE.Group(); fl.scale.setScalar(n._scale||1); const [ix,iz]=n._lift!=null ? n._in : [0,0], sc=n._scale||1;  // a smaller floor of a stack stands in its middle
        fl.position.set(.5*sc+ix, 0, .5*sc+iz);
        content.add(fl);
        const pl=store.plans[n.id];
        if (pl) new THREE.TextureLoader().load(pl.url, t=>{  // the drawing of the floor, under its racks
          const w=pl.width, d=w*t.image.height/t.image.width;
          const sheet=new THREE.Mesh(new THREE.PlaneGeometry(w, d), new THREE.MeshBasicMaterial({map:t, transparent:true, opacity:.7}));
          sheet.rotation.x=-Math.PI/2; sheet.position.set(pl.x+w/2, y+.03, pl.y+d/2); fl.add(sheet);
        });
        const parking=n.render_mode==='Parking', shop=prof(n.ws).shop;
        if (shop && (n._slots||[]).length) { this._tgt=new THREE.Group(); this._tgt.position.set(-.5-ix/sc, y+.02, -.5-iz/sc); fl.add(this._tgt); this.shopGround(n._slots, Object.fromEntries(Object.entries(n._layout.places).map(([k,p])=>[k,{...p, x:p.x+.5+ix/sc, y:p.y+.5+iz/sc}])), ...(n._lift!=null ? [n._w, n._d].map(v=>v/(n._scale||1)) : [n._layout.w+1, n._layout.d+1]), shop); }
        this._mats=this._mats||{};
        this._mats.baseMat=new THREE.MeshStandardMaterial({color:store.isDark?0x1a2235:0xdde3ef,roughness:.8,metalness:.25});
        this._mats.pilMat=new THREE.MeshStandardMaterial({color:store.isDark?0x2d3a52:0xc5cdd8,roughness:.7,metalness:.4});
        this._mats.shelfMat=new THREE.MeshStandardMaterial({color:store.isDark?0x22304a:0xcfd6e0,roughness:.9});
        (n._slots||[]).forEach(sl=>{
          const p=n._layout.places[sl.wh], sg=new THREE.Group(); sg.position.set(p.x, y+.04, p.y); fl.add(sg);
          this._tgt=sg;
          this._slotMeshes(sl, p.w/2, p.d/2, parking, p.w, p.d);
          const hit=new THREE.Mesh(new THREE.BoxGeometry(p.w,.05,p.d), new THREE.MeshBasicMaterial({transparent:true,opacity:0,depthWrite:false}));
          hit.position.set(p.w/2,.03,p.d/2); hit.userData={block:'slot:'+sl.wh}; sg.add(hit);
          this.blockMap['slot:'+sl.wh]={grp:sg, pad:hit, node:{id:sl.wh, label:sl.label, x:p.x, y:p.y, _x:p.x, _y:p.y, slot:true}, frame:fl, kind:'slot', floor:n};
        });
      } else {
        (kids[n.id]||[]).forEach(k=>draw(k, content, depth+1));
      }
    };
    const world=new THREE.Group(); world.position.set(-W/2, 0, -D/2); this.rootGrp.add(world);
    this.mapWorld=world;
    draw(root, world, 0);
    this._tgt=this.rootGrp;
    this.drawPins();
    if (!keepCamera) {
      this.setExtent(Math.max(W, D));
      if (tall) { this.tT=.55; this.tP=1.08; this.tPY=tall/2; }
      else { this.tT=0; this.tP=.5; }  // from the front and high: the map reads like a plan, its top edge at the top
      // far enough that the whole site fits this screen, a narrow phone included
      const vf=this.camera.fov*Math.PI/360, hf=Math.atan(Math.tan(vf)*(this.camera.aspect||1));
      const fit=tall ? Math.max((W/2+D*.35)/Math.tan(hf), (tall/2+D*.3+1.5)/Math.tan(vf))*1.2 : Math.max((W/2)/Math.tan(hf), (D/2)/Math.tan(vf))*1.15;
      this.maxR=Math.max(this.maxR, fit*1.5); this.tR=fit;
      // a tall narrow screen sits the camera further out than setExtent's fog: push the fog and far plane back
      this.scene.fog.near=Math.max(this.scene.fog.near, fit*1.1);
      this.scene.fog.far=Math.max(this.scene.fog.far, this.maxR*1.3);
      this.camera.far=Math.max(this.camera.far, this.maxR*2); this.camera.updateProjectionMatrix();
    }
    this._startAnimate();
  }

  highlight(key) {
    store.selKey=key;
    const selLv=key?this.meshMap[key]?.lv:null;
    Object.entries(this.meshMap).forEach(([k,d])=>{
      const isSel=k===key, same=selLv&&!d.shop&&d.lv.label===selLv.label;
      const hs=lvPaint(d.lv).on, col=lvColInt(d.lv);
      if (d.fillM){
        d.fillM.material.color.setHex(isSel?0xffffff:same?0xd0d8ff:col);
        d.fillM.material.emissive.setHex(isSel?0x3b82f6:same?0x1e3a8a:col);
        d.fillM.material.emissiveIntensity=isSel?.6:same?.28:.2;
      }
      d.shellM.material.color.setHex(isSel?0x3b82f6:same?0x1e40af:hs?col:d.shop?0xdde3ef:0x0f1520);
      d.shellM.material.opacity=isSel?.4:same?.22:hs?.13:.06;
    });
  }

  springIn() {
    let t=0;
    const ease=v=>1-(1-v)**3;
    const step=()=>{
      t=Math.min(1,t+.05);
      this.rootGrp.scale.setScalar(ease(t));
      if(t<1) requestAnimationFrame(step);
    };
    this.rootGrp.scale.setScalar(.01);
    requestAnimationFrame(step);
  }

  // the level an item is dragged over: orange on top of the usual colours
  markDrop(key) {
    this.highlight(store.selKey);
    const d=key && this.meshMap[key];
    if (d) { d.shellM.material.color.setHex(0xf59e0b); d.shellM.material.opacity=.75; }
  }

  bindMouse(cwEl, onHover, onClick) {
    const rc=new window.THREE.Raycaster();
    const mouse=new window.THREE.Vector2();
    this.levelAt=(x,y)=>{
      const r=cwEl.getBoundingClientRect();
      mouse.set(((x-r.left)/r.width)*2-1,-((y-r.top)/r.height)*2+1);
      rc.setFromCamera(mouse,this.camera);
      const hit=rc.intersectObjects(Object.values(this.meshMap).map(d=>d.proxy))[0];
      return hit ? this.meshMap[hit.object.userData.key] : null;
    };
    const ground=new window.THREE.Plane(new window.THREE.Vector3(0,1,0), 0), hitPt=new window.THREE.Vector3();
    const groundAt=(e)=>{
      const r=cwEl.getBoundingClientRect();
      mouse.set(((e.clientX-r.left)/r.width)*2-1,-((e.clientY-r.top)/r.height)*2+1);
      rc.setFromCamera(mouse,this.camera);
      return rc.ray.intersectPlane(ground, hitPt) ? hitPt.clone() : null;
    };
    const blockAt=(e)=>{
      const r=cwEl.getBoundingClientRect();
      mouse.set(((e.clientX-r.left)/r.width)*2-1,-((e.clientY-r.top)/r.height)*2+1);
      rc.setFromCamera(mouse,this.camera);
      const bh=rc.intersectObjects(Object.values(this.blockMap||{}).map(b=>b.pad));
      return bh.length ? bh[0].object.userData.block : null;
    };
    cwEl.addEventListener('mousedown',e=>{
      if (store.mapMode && store.mapEdit && e.button===0) this.hovBlock=blockAt(e);  // the block under the pointer now
      if (store.mapMode && store.mapEdit && e.button===0 && this.hovBlock && this.blockMap[this.hovBlock]
          && this.hovBlock!==store.mapRoot) {
        const b=this.blockMap[this.hovBlock], at=groundAt(e);
        if (at) {
          const local=b.frame.worldToLocal(at);
          this.blockDrag={id:this.hovBlock, dx:local.x-b.grp.position.x, dz:local.z-b.grp.position.z};
          actions.mapSelect(this.hovBlock);
          e.preventDefault(); return;
        }
      }
      this.drag=true; this.rDrag=e.button===2;
      this.lx=e.clientX; this.ly=e.clientY; e.preventDefault();
    });
    window.addEventListener('mousemove',e=>{
      if (!this.blockDrag) return;
      const b=this.blockMap[this.blockDrag.id], at=groundAt(e);
      if (!b || !at) return;
      const local=b.frame.worldToLocal(at), snap=v=>Math.max(0, Math.round(v*2)/2);  // half-metre steps
      const x=snap(local.x-this.blockDrag.dx), z=snap(local.z-this.blockDrag.dz);
      b.grp.position.x=x; b.grp.position.z=z;
      actions.mapMoved(this.blockDrag.id, x, z);
    });
    window.addEventListener('mouseup',()=>{ this.blockDrag=null; });
    window.addEventListener('touchend',()=>{ this.blockDrag=null; });
    cwEl.addEventListener('contextmenu',e=>e.preventDefault());
    window.addEventListener('mouseup',()=>{this.drag=false;});
    window.addEventListener('mousemove',e=>{
      if (!this.drag) return;
      const dx=e.clientX-this.lx, dy=e.clientY-this.ly;
      this.lx=e.clientX; this.ly=e.clientY;
      if (this.aisleMode) {
        this.moveAisle(0, 0, -dx, -dy);
      } else if (this.rDrag){
        this.tPX-=dx*.014*Math.cos(this.theta);
        this.tPZ+=dx*.014*Math.sin(this.theta);
      } else {
        this.tT-=dx*.008;
        this.tP=Math.max(.08,Math.min(1.45,this.tP+dy*.008));
      }
    });
    cwEl.addEventListener('wheel',e=>{
      e.preventDefault();
      this.tR=Math.max(5,Math.min(this.maxR,this.tR+e.deltaY*this.maxR/1500));
    },{passive:false});
    cwEl.addEventListener('touchstart',e=>{
      if (store.mapMode && store.mapEdit && e.touches.length===1) {  // a finger on a block moves it, as the mouse does
        const t=e.touches[0], id=blockAt(t);
        if (id && id!==store.mapRoot && this.blockMap[id]) {
          const at=groundAt(t);
          if (at) {
            const b=this.blockMap[id], local=b.frame.worldToLocal(at);
            this.blockDrag={id, dx:local.x-b.grp.position.x, dz:local.z-b.grp.position.z};
            actions.mapSelect(id); return;
          }
        }
      }
      if (e.touches.length===2) this.ltD=Math.hypot(e.touches[0].clientX-e.touches[1].clientX,e.touches[0].clientY-e.touches[1].clientY);
      else { this.ltX=e.touches[0].clientX; this.ltY=e.touches[0].clientY; }
    },{passive:true});
    cwEl.addEventListener('touchmove',e=>{
      e.preventDefault();
      if (this.blockDrag) {
        const b=this.blockMap[this.blockDrag.id], at=groundAt(e.touches[0]);
        if (b && at) {
          const local=b.frame.worldToLocal(at), snap=v=>Math.max(0, Math.round(v*2)/2);
          const x=snap(local.x-this.blockDrag.dx), z=snap(local.z-this.blockDrag.dz);
          b.grp.position.x=x; b.grp.position.z=z; actions.mapMoved(this.blockDrag.id, x, z);
        }
        return;
      }
      if (e.touches.length===2){
        const d=Math.hypot(e.touches[0].clientX-e.touches[1].clientX,e.touches[0].clientY-e.touches[1].clientY);
        this.tR=Math.max(5,Math.min(this.maxR,this.tR-(d-this.ltD)*this.maxR/750)); this.ltD=d;
      } else {
        const dx=e.touches[0].clientX-this.ltX, dy=e.touches[0].clientY-this.ltY;
        this.tT-=dx*.01; this.tP=Math.max(.08,Math.min(1.45,this.tP+dy*.01));
        this.ltX=e.touches[0].clientX; this.ltY=e.touches[0].clientY;
      }
    },{passive:false});
    cwEl.addEventListener('mousemove',e=>{
      if (this.drag){onHover(null,0,0); return;}
      const r=cwEl.getBoundingClientRect();
      mouse.set(((e.clientX-r.left)/r.width)*2-1,-((e.clientY-r.top)/r.height)*2+1);
      rc.setFromCamera(mouse,this.camera);
      const hits=(store.mapMode && store.mapEdit) ? [] : rc.intersectObjects(Object.values(this.meshMap).map(d=>d.proxy));
      if (hits.length){
        this.hovKey=hits[0].object.userData.key; this.hovBlock=null; store.mapHover=null;
        onHover(this.meshMap[this.hovKey],e.clientX-r.left,e.clientY-r.top);
        cwEl.style.cursor='pointer';
      } else {
        this.hovKey=null; onHover(null,0,0);
        const bh=store.mapMode ? rc.intersectObjects(Object.values(this.blockMap||{}).map(b=>b.pad)) : [];
        this.hovBlock=bh.length ? bh[0].object.userData.block : null;
        const b=this.hovBlock && this.blockMap[this.hovBlock];
        store.mapHover = b && this.hovBlock!==store.mapRoot ? {label:b.node.label, x:e.clientX-r.left, y:e.clientY-r.top} : null;
        cwEl.style.cursor = b ? (store.mapEdit && this.hovBlock!==store.mapRoot ? 'move' : 'pointer') : 'grab';
      }
    });
    // Single click → highlight + side panel only
    cwEl.addEventListener('click',()=>{
      if (!this.hovKey && this.hovBlock) { actions.mapSelect(this.hovBlock); return; }
      if (!this.hovKey) return;
      const d=this.meshMap[this.hovKey];
      if (!d) return;
      onClick(d, store.selKey===this.hovKey, false);
    });
    // Double click → open full item modal
    cwEl.addEventListener('dblclick',()=>{
      const blk=!this.hovKey && this.hovBlock && this.blockMap[this.hovBlock];
      if (blk && blk.kind==='node' && !store.mapEdit && this.hovBlock!==store.mapRoot) { actions.drillMap(blk.node); return; }
      if (!this.hovKey) return;
      const d=this.meshMap[this.hovKey];
      if (!d) return;
      onClick(d, false, true);
    });
  }
}

/* ─────────────────────────────────────────────────────────────
   THE SHOP LOOK (WMS Settings > Enable the Shop Look): a slot is drawn as its fixture, with one piece of goods for
   every share of what is on it, so an empty place on the map is an empty place on the shelf. The shelf's edge carries
   the colour of the open view. Sizes are metres.
───────────────────────────────────────────────────────────── */
const PALETTE = [0xef4444,0xf97316,0xf59e0b,0x84cc16,0x22c55e,0x14b8a6,0x0ea5e9,0x6366f1,0xa855f7,0xec4899,0xf43f5e,0xeab308];
const NAMED = {black:0x27272a, white:0xf8fafc, blue:0x2563eb, navy:0x1e3a8a, red:0xdc2626, maroon:0x7f1d1d, green:0x16a34a, olive:0x65733a,
  pink:0xf472b6, yellow:0xfacc15, orange:0xf97316, purple:0x9333ea, grey:0x9ca3af, gray:0x9ca3af, brown:0x78350f, beige:0xd6c7a1, cream:0xf5ecd7,
  apple:0xdc2626, banana:0xfacc15, mango:0xfbbf24, tomato:0xef4444, spinach:0x15803d, lemon:0xfde047, onion:0x9d4a6c, potato:0xb08d57, carrot:0xf97316, grape:0x6b21a8, milk:0xf8fafc, water:0x7dd3fc};
function goodsHex(it) {  // the colour in its name, else one that stays the same for the item
  const t=(it.n||it.c||'').toLowerCase(), named=Object.keys(NAMED).find(k=>new RegExp('\\b'+k).test(t));
  if (named) return NAMED[named];
  let h=0; for (const ch of it.c||t) h=(h*31+ch.charCodeAt(0))>>>0;
  return PALETTE[h%PALETTE.length];
}
const SHELF_CLR = [['#22c55e','Shelf full'], ['#facc15','Shelf low'], ['#ef4444','Shelf empty']];
function shelfHex(lv) { const p=lvFill(lv)||0; return SHELF_CLR[!lvHasStock(lv)||p<=0 ? 2 : p<35 ? 1 : 0][0]; }
const shopOf = sl => prof(sl.ws).shop;
// what stands on n places of a level: [item or null], each item together and its gaps after it
function facings(lv, n) {
  const its=(lv.items||[]).filter(i=>i.a>0||i.max).slice().sort((a,b)=>a.c<b.c?-1:1), room=i=>Math.max(i.max||0, i.a, 1);
  const all=its.reduce((s,i)=>s+room(i), 0), p=lvFill(lv), out=[];
  its.forEach(i=>{
    const places=Math.max(1, Math.round(n*room(i)/all)), full=i.max ? i.a/i.max : p==null ? .8 : Math.min(p,100)/100;
    const stand=i.a>0 ? Math.max(1, Math.round(places*Math.min(full,1))) : 0;
    for (let j=0;j<places;j++) out.push(j<stand ? i : null);
  });
  return out.slice(0, n);
}
// the shapes goods can have, in a box of 1 x 1 x 1: [[shape, size, middle, more]], several parts make one piece
const isTin = it => ((it.c||'').length+(it.c||'').charCodeAt((it.c||'x').length-1))%3===0;
const CUBE = T => new T.BoxGeometry(1,1,1), ROD = T => new T.CylinderGeometry(.5,.5,1,14), GLOSS = {mat:{roughness:.3}};
const LOOKS = {
  'Box':[[CUBE, [1,1,1]]],
  'Can':[[ROD, [.9,.86,.8], [0,.43,0], GLOSS]],
  'Bottle':[[ROD, [.8,.66,.62], [0,.33,0], GLOSS], [ROD, [.3,.24,.24], [0,.76,0], GLOSS], [ROD, [.36,.08,.28], [0,.92,0], {c:0xf1f5f9}]],
  'Book':[[CUBE, [.42,1,.8], [-.26,.5,0]], [CUBE, [.36,.9,.8], [.16,.45,0]]],
  'Flat Pack':[[CUBE, [1,.92,.12], [0,.46,.2], GLOSS], [CUBE, [.88,.76,.02], [0,.48,.275], {c:0x0f172a, mat:{roughness:.15, metalness:.3}}]],
  'Ball':[[T => new T.SphereGeometry(.5,16,12), [1,1,1], [0,.5,0], {round:1, mat:{roughness:.45}}]],
  'Furniture':[[CUBE, [1,.34,.95], [0,.27,0], {mat:{roughness:.95}}], [CUBE, [1,.72,.24], [0,.64,-.36], {mat:{roughness:.95}}], [CUBE, [.12,.5,.95], [-.45,.4,0], {mat:{roughness:.95}}],
    [CUBE, [.12,.5,.95], [.45,.4,0], {mat:{roughness:.95}}], [CUBE, [.9,.1,.8], [0,.05,0], {c:0x44403c}]],
  'Big Item':[[CUBE, [.9,1,.9], [0,.5,0], GLOSS], [CUBE, [.03,.5,.04], [.34,.55,.47], {c:0x334155}]],
};
const boxM = (w,h,d,mat) => { const m=new window.THREE.Mesh(new window.THREE.BoxGeometry(w,h,d), mat); m.castShadow=m.receiveShadow=true; return m; };
const paint = (color, more={}) => new window.THREE.MeshStandardMaterial({color, roughness:.7, metalness:.05, ...more});

Object.assign(ThreeEngine.prototype, {
  put(m, x, y, z) { m.position.set(x,y,z); this._tgt.add(m); return m; },

  // many copies of one shape in one draw call: [{x,y,z, s:[sx,sy,sz], ry, rz, c}]
  many(geo, list, more) {
    const THREE=window.THREE;
    if (!list.length) { geo.dispose(); return; }
    const m=new THREE.InstancedMesh(geo, paint(0xffffff, {roughness:.55, ...more}), list.length), o=new THREE.Object3D(), c=new THREE.Color();
    list.forEach((p,i)=>{
      o.position.set(p.x,p.y,p.z); o.rotation.set(p.rx||0, p.ry||0, p.rz||0); o.scale.set(...(p.s||[1,1,1])); o.updateMatrix();
      m.setMatrixAt(i, o.matrix); m.setColorAt(i, c.setHex(p.c));
    });
    m.castShadow=true; this._tgt.add(m);
  },

  // a board with words, readable from both sides
  board(text, height, {bg='#2563eb', fg='#ffffff', width, image}={}) {
    const THREE=window.THREE, c=document.createElement('canvas'), x=c.getContext('2d'), px=64, font=`700 ${px}px -apple-system,Inter,sans-serif`;
    x.font=font; c.width=Math.ceil(x.measureText(text).width)+70; c.height=112;
    x.fillStyle=bg; x.beginPath();
    if (x.roundRect) x.roundRect(0,0,c.width,c.height,22); else x.rect(0,0,c.width,c.height);
    x.fill(); x.font=font; x.fillStyle=fg; x.textBaseline='middle'; x.fillText(text,35,c.height/2+4);
    const t=new THREE.CanvasTexture(c); t.anisotropy=8;
    let h=height, w=h*c.width/c.height;
    if (width && w>width) { h*=width/w; w=width; }
    const mat=new THREE.MeshBasicMaterial({map:t, transparent:true}), g=new THREE.Group();
    [0, Math.PI].forEach(ry=>{ const f=new THREE.Mesh(new THREE.PlaneGeometry(w,h), mat); f.rotation.y=ry; f.position.z=ry?-.012:.012; g.add(f); });
    if (image) new THREE.TextureLoader().load(image, tx=>{  // a logo takes the place of the words
      const iw=h*tx.image.width/tx.image.height;
      g.children.forEach(f=>{ f.scale.x=iw/w; f.material=new THREE.MeshBasicMaterial({map:tx, transparent:true}); });
    });
    return g;
  },

  // one level of a fixture: its coloured edge, the glow around it, and what the mouse meets
  shelfPart(sl, lv, li, box, edge) {
    const THREE=window.THREE, {x,y,z,w,h,d}=box, on=lvPaint(lv).on, col=lvColInt(lv);
    let fillM=null;
    if (on) {
      fillM=new THREE.Mesh(new THREE.BoxGeometry(...edge.size), paint(col, {emissive:col, emissiveIntensity:.2, roughness:.4}));
      this.put(fillM, ...edge.at);
    }
    const shell=this.put(new THREE.Mesh(new THREE.BoxGeometry(w,h,d),
      new THREE.MeshStandardMaterial({color:on?col:0xdde3ef, transparent:true, opacity:!on?.06:lv.shelf&&!lvHasStock(lv)?.4:.13, side:THREE.BackSide, depthWrite:false})), x,y,z);
    const proxy=new THREE.Mesh(new THREE.BoxGeometry(w,h,d), new THREE.MeshBasicMaterial({transparent:true, opacity:0, depthWrite:false}));
    proxy.userData={slot:sl, lv, key:lvKey(sl,lv)}; this.put(proxy, x,y,z);
    this.meshMap[lvKey(sl,lv)]={fillM, shellM:shell, proxy, lv, slot:sl, li, col, shop:true};
  },
  goodsHex(it, lv) { return byFill() ? goodsHex(it) : lvColInt(lv); },

  fixture(sl, cx, cz, w, d, shop) {
    const kind=sl.fixture || (sl.levels.length ? (shop.fixture||'Shelf') : 'Table');
    const home=this._tgt, g=new window.THREE.Group(); g.position.set(cx,0,cz); home.add(g); this._tgt=g;
    const turned=d>w && kind!=='Entrance' && kind!=='Till';  // long side along X, whichever way it stands
    if (turned) { g.rotation.y=Math.PI/2; [w,d]=[d,w]; }
    const top=({'Shelf':this.gondola, 'Fridge':this.fridge, 'Clothes Rail':this.rail, 'Table':this.table, 'Fruit Stand':this.crates, 'Display Table':this.displayTable, 'Glass Case':this.glassCase, 'Wall Hooks':this.hooks, 'Drawers':this.drawers, 'Pallet':this.pallet, 'Floor Display':this.floorDisplay, 'Till':this.till, 'Entrance':this.entrance}[kind]||this.gondola).call(this, sl, w, d, shop);
    if (top && !['Till','Entrance'].includes(kind) && sl.label) {
      const b=this.board(sl.label, .34, {bg:sl.colour||shop.colour, width:w*.8}); b.position.set(0, top+.32, 0); g.add(b);
    }
    this._tgt=home;
  },

  // goods in the shape their Item says (Drawn on the Map As), else a packet or a tin: [{it, x, y, z, w, h, d, ry}], y at the bottom
  goods(lv, list) {
    const THREE=window.THREE, by={};
    list.forEach(p=>{ if (p.it) { const k=LOOKS[p.it.look] ? p.it.look : isTin(p.it) ? 'Can' : 'Box'; (by[k]=by[k]||[]).push(p); } });
    Object.entries(by).forEach(([k, ps])=>LOOKS[k].forEach(([geo, [w,h,d], [dx,y,dz]=[0,.5,0], more={}])=>this.many(geo(THREE), ps.map(p=>{
      const s=more.round ? Math.min(p.w, p.h, p.d) : 0, c=Math.cos(p.ry||0), n=Math.sin(p.ry||0), ox=dx*p.w, oz=dz*p.d;
      return {x:p.x+ox*c+oz*n, y:p.y+(s ? s/2 : y*p.h), z:p.z+oz*c-ox*n, ry:p.ry||0, s:s ? [s,s,s] : [w*p.w, h*p.h, d*p.d], c:(byFill() && more.c) || this.goodsHex(p.it, lv)};
    }), more.mat)));
  },

  // packets and bottles side by side; `sides` 1 or 2
  shelfGoods(lv, y, w, d, h, sides, seed) {
    const step=.24, list=[], n=Math.min(60, Math.max(3, Math.floor((w-.1)/step)));
    const pitch=(w-.1)/n, deep=sides>1 ? d/2-.09 : d-.12;
    for (let s=0;s<sides;s++) facings(lv, n).forEach((it,i)=>{
      if (!it) return;
      const x=-w/2+.05+pitch*(i+.5);
      const hh=h*(.62+.22*(((it.c||'').length*7+seed)%5)/5), z=sides>1 ? (s?-1:1)*(d/4+.02) : .02;
      list.push({it, x, y, z, w:pitch*.88, h:hh, d:deep});
    });
    this.goods(lv, list);
  },

  gondola(sl, w, d) {
    const LH=.46, base=.14, n=Math.max(1, sl.levels.length), H=base+n*LH, body=paint(store.isDark?0xdbe2ea:0xb9c2ce, {roughness:.8});
    this.put(boxM(w, base, d, paint(0xcbd5e1)), 0, base/2, 0);
    this.put(boxM(w, H, .05, body), 0, H/2, 0);
    [-1,1].forEach(s=>this.put(boxM(.05, H, d*.96, body), s*(w/2-.025), H/2, 0));
    sl.levels.forEach((lv,i)=>{
      const y=base+i*LH, deep=d*(i ? .92 : 1);
      this.put(boxM(w-.08, .025, deep, body), 0, y+.028, 0);  // the board hides the coloured edge but for its front
      this.shelfPart(sl, lv, i, {x:0,y:y+LH/2,z:0,w,h:LH-.02,d:d+.04}, {size:[w-.06,.05,deep+.03], at:[0,y,0]});
      this.shelfGoods(lv, y+.04, w-.12, deep, LH-.09, 2, i);
    });
    this.put(boxM(w, .04, d*.5, body), 0, H, 0);
    return H;
  },

  fridge(sl, w, d) {
    const LH=.5, base=.22, n=Math.max(1, sl.levels.length), H=base+n*LH+.18, body=paint(0x1e293b, {roughness:.35, metalness:.4});
    this.put(boxM(w, base, d, body), 0, base/2, 0);
    this.put(boxM(w, .18, d, body), 0, H-.09, 0);
    this.put(boxM(w, H, .06, paint(0xe0f2fe, {emissive:0x7dd3fc, emissiveIntensity:.45})), 0, H/2, -d/2+.03);
    [-1,1].forEach(s=>this.put(boxM(.06, H, d, body), s*(w/2-.03), H/2, 0));
    sl.levels.forEach((lv,i)=>{
      const y=base+i*LH;
      this.put(boxM(w-.12, .02, d-.14, paint(0xe2e8f0)), 0, y, 0);
      this.shelfPart(sl, lv, i, {x:0,y:y+LH/2,z:0,w,h:LH-.02,d:d+.03}, {size:[w-.12,.05,.04], at:[0,y,d/2-.05]});
      this.shelfGoods(lv, y+.02, w-.14, d-.16, LH-.1, 1, i+2);
    });
    const doors=Math.max(1, Math.round(w/.9));
    const glass=new window.THREE.Mesh(new window.THREE.PlaneGeometry(w-.1, H-base-.18), new window.THREE.MeshStandardMaterial({color:0xbae6fd, transparent:true, opacity:.16, roughness:.05, metalness:.3, depthWrite:false}));
    this.put(glass, 0, base+(H-base-.18)/2, d/2);
    for (let i=0;i<=doors;i++) this.put(boxM(.035, H-base-.18, .035, body), -w/2+.05+(w-.1)*i/doors, base+(H-base-.18)/2, d/2);
    return H;
  },

  // garments on a bar; two levels hang one above the other
  rail(sl, w, d) {
    const THREE=window.THREE, n=Math.max(1, sl.levels.length), LH=n>1?1.0:1.45, steel=()=>paint(0xcbd5e1, {metalness:.85, roughness:.25}), H=.12+n*LH;
    [-1,1].forEach(s=>{ this.put(boxM(.045, H, .045, steel()), s*(w/2-.06), H/2, 0); this.put(boxM(.07, .05, Math.min(d,.9), steel()), s*(w/2-.06), .025, 0); });
    if (!this.shirt || !this.shirt.attributes.position) {  // a T-shirt seen from the side of the rail
      const s=new THREE.Shape([[-.13,0],[-.05,.02],[.05,.02],[.13,0],[.26,-.16],[.19,-.23],[.14,-.17],[.15,-.66],[-.15,-.66],[-.14,-.17],[-.19,-.23],[-.26,-.16]].map(p=>new THREE.Vector2(...p)));
      this.shirt=new THREE.ExtrudeGeometry(s, {depth:.035, bevelEnabled:false}); this.shirt.rotateY(Math.PI/2);
    }
    sl.levels.forEach((lv,i)=>{
      const y=.12+(i+1)*LH-.08, spots=Math.min(50, Math.max(4, Math.floor((w-.2)/.085))), list=[], long=n>1?1.12:1.5;
      this.put(boxM(w-.1, .035, .035, steel()), 0, y, 0);
      facings(lv, spots).forEach((it,k)=>{ if (it) list.push({x:-w/2+.12+(w-.24)*(k+.5)/spots, y:y-.05, z:0, ry:.16*Math.sin(k*2.3), s:[1, long*(1+.05*Math.sin(k*1.7)), Math.min(1.45, d*.9)], c:this.goodsHex(it, lv)}); });
      this.shelfPart(sl, lv, i, {x:0,y:y-LH/2+.06,z:0,w,h:LH-.04,d:Math.min(d,.95)}, {size:[w-.02,.06,.07], at:[0,y+.045,0]});
      this.many(this.shirt.clone(), list, {roughness:.85, side:THREE.DoubleSide});
    });
    return H;
  },

  // folded piles on tables, one level beside the other
  table(sl, w, d) {
    const n=Math.max(1, sl.levels.length), H=.72, wood=()=>paint(0xc89b6d, {roughness:.6}), part=w/n;
    this.put(boxM(w, .06, d, wood()), 0, H, 0);
    [[-1,-1],[-1,1],[1,-1],[1,1]].forEach(([a,b])=>this.put(boxM(.07, H, .07, wood()), a*(w/2-.08), H/2, b*(d/2-.08)));
    sl.levels.forEach((lv,i)=>{
      const x0=-w/2+part*i, cols=Math.max(2, Math.floor(part/.36)), rows=Math.max(1, Math.floor(d/.42)), high=5, list=[];
      facings(lv, cols*rows*high).forEach((it,k)=>{
        const pile=Math.floor(k/high); if (it) list.push({x:x0+part*((pile%cols)+.5)/cols, y:H+.06+(k%high)*.055, z:-d/2+d*(Math.floor(pile/cols)+.5)/rows, ry:.05*Math.sin(k*3), s:[.28,.05,.32], c:this.goodsHex(it, lv)});
      });
      this.shelfPart(sl, lv, i, {x:x0+part/2,y:H+.2,z:0,w:part-.02,h:.42,d}, {size:[part-.04,.05,d+.03], at:[x0+part/2,H-.01,0]});
      this.many(new window.THREE.BoxGeometry(1,1,1), list, {roughness:.9});
    });
    return H+.42;
  },

  // tilted crates of fruit and vegetables
  crates(sl, w, d) {
    const THREE=window.THREE, n=Math.max(1, sl.levels.length), wood=()=>paint(0xa9763f, {roughness:.8}), part=w/n, H=.62;
    this.put(boxM(w, H, d*.8, paint(0x3f6212)), 0, H/2, 0);
    sl.levels.forEach((lv,i)=>{
      const cx=-w/2+part*(i+.5), g=new THREE.Group(), home=this._tgt; g.position.set(cx, H+.1, 0); g.rotation.x=.24; home.add(g); this._tgt=g;
      this.put(boxM(part-.06, .05, d-.06, wood()), 0, 0, 0);
      [-1,1].forEach(s=>{ this.put(boxM(part-.06, .17, .035, wood()), 0, .07, s*(d/2-.05)); this.put(boxM(.035, .17, d-.06, wood()), s*(part/2-.05), .07, 0); });
      const cols=Math.max(3, Math.floor((part-.14)/.15)), rows=Math.max(3, Math.floor((d-.14)/.15)), list=[];
      facings(lv, cols*rows*2).forEach((it,k)=>{
        const up=k%2, at=Math.floor(k/2); if (it) list.push({x:-(part-.16)/2+(part-.16)*((at%cols)+.5)/cols+up*.06, y:.1+up*.1, z:-(d-.16)/2+(d-.16)*(Math.floor(at/cols)+.5)/rows+up*.05, c:this.goodsHex(it, lv)});
      });
      this.many(new THREE.SphereGeometry(.082, 10, 8), list, {roughness:.45});
      this._tgt=home;
      this.shelfPart(sl, lv, i, {x:cx,y:H+.18,z:0,w:part-.03,h:.5,d}, {size:[part-.05,.07,.04], at:[cx,H-.05,d/2+.02]});
    });
    return H+.55;
  },

  // a clean table with every piece on its own: phones, screens, gifts
  displayTable(sl, w, d) {
    const n=Math.max(1, sl.levels.length), H=.82, part=w/n, white=()=>paint(0xf1f5f9, {roughness:.35});
    this.put(boxM(w, .05, d, white()), 0, H, 0);
    [-1,1].forEach(s=>this.put(boxM(.06, H, d*.7, white()), s*(w/2-.2), H/2, 0));
    sl.levels.forEach((lv,i)=>{
      const x0=-w/2+part*i, cols=Math.max(2, Math.floor(part/.36)), rows=Math.max(1, Math.floor(d/.5)), cw=part/cols, cd=d/rows;
      this.shelfPart(sl, lv, i, {x:x0+part/2,y:H+.24,z:0,w:part-.02,h:.46,d}, {size:[part-.04,.04,d+.03], at:[x0+part/2,H-.02,0]});
      this.goods(lv, facings(lv, cols*rows).map((it,k)=>({it, x:x0+cw*((k%cols)+.5), y:H+.03, z:-d/2+cd*(Math.floor(k/cols)+.5), w:cw*.62, h:.24, d:Math.min(cd*.5,.3)})));
    });
    return H+.4;
  },

  // small and valuable things on lit trays behind glass
  glassCase(sl, w, d) {
    const n=Math.max(1, sl.levels.length), LH=.3, base=.62, H=base+n*LH+.06, wood=paint(0x3b2a20, {roughness:.45});
    this.put(boxM(w, base, d, wood), 0, base/2, 0);
    this.put(boxM(w, .05, d, wood), 0, H-.025, 0);
    [[-1,-1],[-1,1],[1,-1],[1,1]].forEach(([a,b])=>this.put(boxM(.035, H-base, .035, paint(0xd4af37, {metalness:.8, roughness:.3})), a*(w/2-.02), (H+base)/2, b*(d/2-.02)));
    sl.levels.forEach((lv,i)=>{
      const y=base+i*LH, cols=Math.max(4, Math.min(24, Math.floor((w-.1)/.16))), rows=Math.max(2, Math.floor(d/.2)), cw=(w-.12)/cols, cd=(d-.12)/rows;
      this.put(boxM(w-.06, .02, d-.06, paint(0xfaf5ef, {emissive:0xfff7ed, emissiveIntensity:.35})), 0, y+.03, 0);
      this.shelfPart(sl, lv, i, {x:0,y:y+LH/2,z:0,w,h:LH-.02,d:d+.02}, {size:[w-.05,.04,d+.02], at:[0,y+.005,0]});
      this.goods(lv, facings(lv, cols*rows).map((it,k)=>({it, x:-w/2+.06+cw*((k%cols)+.5), y:y+.04, z:-d/2+.06+cd*(Math.floor(k/cols)+.5), w:cw*.5, h:.09, d:cd*.5})));
    });
    const glass=new window.THREE.Mesh(new window.THREE.BoxGeometry(w-.01, H-base-.05, d-.01), new window.THREE.MeshStandardMaterial({color:0xe0f2fe, transparent:true, opacity:.14, roughness:.05, metalness:.3, depthWrite:false}));
    this.put(glass, 0, (H+base)/2-.02, 0);
    return H;
  },

  // a board with hooks: tools, cables, cards, toys. Seen from both sides
  hooks(sl, w, d) {
    const n=Math.max(1, sl.levels.length), LH=.48, base=.16, H=base+n*LH+.05, steel=()=>paint(0x94a3b8, {metalness:.8, roughness:.3});
    this.put(boxM(w, base, Math.min(d,.8), paint(0x475569)), 0, base/2, 0);
    this.put(boxM(w, H-base, .05, paint(store.isDark?0xcbd5e1:0xaab4c2, {roughness:.9})), 0, (H+base)/2, 0);
    sl.levels.forEach((lv,i)=>{
      const y=base+i*LH, cols=Math.max(3, Math.min(40, Math.floor((w-.1)/.2))), cw=(w-.1)/cols, list=[], rods=[], its=facings(lv, cols*3);
      [1,-1].forEach(s=>{
        for (let c=0;c<cols;c++) rods.push({x:-w/2+.05+cw*(c+.5), y:y+LH-.07, z:s*.17, s:[.012,.012,.3], c:0xe2e8f0});
        its.forEach((it,k)=>{ const c=Math.floor(k/3), h=.22+.1*((c*5+i)%4)/4; list.push({it, x:-w/2+.05+cw*(c+.5), y:y+LH-.09-h, z:s*(.09+.09*(k%3)), w:cw*.74, h, d:.05}); });
      });
      this.many(new window.THREE.BoxGeometry(1,1,1), rods, {metalness:.8, roughness:.3});
      this.shelfPart(sl, lv, i, {x:0,y:y+LH/2,z:0,w,h:LH-.02,d:Math.min(d,.75)}, {size:[w-.02,.035,.09], at:[0,y+LH-.01,0]});
      this.goods(lv, list);
    });
    this.put(boxM(w, .05, .1, steel()), 0, H, 0);
    return H;
  },

  // a cabinet of drawers: medicines, screws, spare parts. A closed front has goods, an open dark one is empty
  drawers(sl, w, d) {
    const n=Math.max(1, sl.levels.length), LH=.4, base=.12, H=base+n*LH+.05, body=paint(0xe2e8f0, {roughness:.5});
    this.put(boxM(w, H, d*.9, body), 0, H/2, 0);
    sl.levels.forEach((lv,i)=>{
      const y=base+i*LH, cols=Math.max(3, Math.min(30, Math.floor((w-.06)/.3))), cw=(w-.06)/cols, rh=(LH-.06)/2, fronts=[], grips=[];
      facings(lv, cols*2).forEach((it,k)=>[1,-1].forEach(s=>{
        const x=-w/2+.03+cw*((k%cols)+.5), yy=y+.05+rh*(Math.floor(k/cols)+.5);
        fronts.push({x, y:yy, z:s*(d*.45+(it?.012:-.004)), s:[cw*.9,rh*.86,.04], c:it?this.goodsHex(it, lv):0x475569});
        if (it) grips.push({x, y:yy+rh*.12, z:s*(d*.45+.042), s:[cw*.34,.02,.03], c:0xf8fafc});
      }));
      this.many(new window.THREE.BoxGeometry(1,1,1), fronts, {roughness:.5});
      this.many(new window.THREE.BoxGeometry(1,1,1), grips, {metalness:.7, roughness:.3});
      this.shelfPart(sl, lv, i, {x:0,y:y+LH/2,z:0,w,h:LH-.02,d:d+.04}, {size:[w+.01,.04,d*.9+.02], at:[0,y+.01,0]});
    });
    return H;
  },

  // cartons on wooden pallets, one level beside the other
  pallet(sl, w, d) {
    const n=Math.max(1, sl.levels.length), part=w/n, wood=()=>paint(0xb08d57, {roughness:.85});
    sl.levels.forEach((lv,i)=>{
      const x0=-w/2+part*i, cx=x0+part/2, cols=Math.max(2, Math.floor((part-.1)/.42)), rows=Math.max(1, Math.floor(d/.42)), cw=(part-.12)/cols, cd=(d-.06)/rows;
      [-1,0,1].forEach(s=>this.put(boxM(part-.1, .09, .1, wood()), cx, .045, s*(d/2-.08)));
      for (let k=0;k<5;k++) this.put(boxM((part-.1)/6, .03, d-.04, wood()), x0+.05+(part-.1)*(k+.5)/5, .105, 0);
      this.shelfPart(sl, lv, i, {x:cx,y:.66,z:0,w:part-.04,h:1.08,d}, {size:[part-.08,.04,d+.02], at:[cx,.02,0]});
      // from the bottom up, so that an empty place is on top
      const its=facings(lv, cols*rows*3);
      this.goods(lv, its.filter(Boolean).map((it,k)=>({it, x:x0+.06+cw*((k%cols)+.5), y:.125+.34*Math.floor(k/(cols*rows)), z:-d/2+.03+cd*(Math.floor(k/cols)%rows+.5), w:cw*.95, h:.32, d:cd*.95})));
    });
    return 1.2;
  },

  // big pieces that stand on their own: sofas, machines, bicycles
  floorDisplay(sl, w, d) {
    const n=Math.max(1, sl.levels.length), part=w/n;
    this.put(boxM(w, .08, d, paint(0xe7e0d6, {roughness:.9})), 0, .04, 0);
    sl.levels.forEach((lv,i)=>{
      const x0=-w/2+part*i, cx=x0+part/2, cols=Math.max(1, Math.round(part/1.5)), cw=part/cols;
      this.shelfPart(sl, lv, i, {x:cx,y:.6,z:0,w:part-.04,h:1.05,d}, {size:[part-.05,.05,d+.03], at:[cx,.03,0]});
      this.goods(lv, facings(lv, cols).map((it,k)=>({it:it&&{...it, look:it.look||'Furniture'}, x:x0+cw*(k+.5), y:.08, z:0, w:Math.min(cw*.84,1.9), h:it&&it.look==='Big Item'?1.45:.85, d:Math.min(d*.8,.95)})));
    });
    return sl.levels.some(lv=>(lv.items||[]).some(i=>i.look==='Big Item')) ? 1.6 : 1.25;
  },

  till(sl, w, d, shop) {
    const dark=()=>paint(0x334155, {roughness:.4});
    this.put(boxM(w, .8, d*.55, paint(0xf8fafc)), 0, .4, 0);
    this.put(boxM(w, .12, d*.55+.02, paint(new window.THREE.Color(shop.colour).getHex())), 0, .62, 0);
    this.put(boxM(w*.6, .03, d*.4, dark()), -w*.15, .83, 0);
    this.put(boxM(.05, .35, .05, dark()), w*.32, 1.0, 0);
    const s=this.put(boxM(.42, .28, .03, paint(0x0f172a, {emissive:0x38bdf8, emissiveIntensity:.8})), w*.32, 1.25, 0); s.rotation.y=.35;
    const b=this.board(sl.label||'Till', .26, {bg:'#0f172a'}); b.position.set(0, 1.85, 0); this._tgt.add(b);
    this.put(boxM(.03, .95, .03, dark()), 0, 1.3, 0);
  },

  entrance(sl, w, d, shop) {
    const THREE=window.THREE, c=new THREE.Color(shop.colour).getHex(), H=2.5;
    [-1,1].forEach(s=>this.put(boxM(.16, H, .2, paint(c)), s*(w/2-.08), H/2, 0));
    this.put(boxM(w, .5, .24, paint(c)), 0, H-.05, 0);
    const mat=this.put(boxM(w-.3, .02, d, paint(c, {transparent:true, opacity:.35})), 0, .02, 0); mat.castShadow=false;
    const b=this.board(shop.logo?' ':(sl.label||'Welcome'), .42, {bg:shop.logo?'#ffffff':shop.colour, width:w*.9, image:shop.logo}); b.scale.z=11; b.position.set(0, H-.05, 0); this._tgt.add(b);
  },

  // the ground of a shop floor: light tiles, a glass wall around it, and each department's own carpet and name
  shopGround(slots, places, w, d, shop) {
    const THREE=window.THREE, c=document.createElement('canvas'); c.width=c.height=64;
    const x=c.getContext('2d'), [a,b]=store.isDark?['#8d8a86','#827f7b']:['#aea89d','#a29b90'];  // the lights are strong and a little blue
    x.fillStyle=a; x.fillRect(0,0,64,64); x.fillStyle=b; x.fillRect(0,0,32,32); x.fillRect(32,32,32,32);
    const t=new THREE.CanvasTexture(c); t.wrapS=t.wrapT=THREE.RepeatWrapping; t.repeat.set(w/1.6, d/1.6);
    const tiles=new THREE.Mesh(new THREE.PlaneGeometry(w, d), paint(0xffffff, {map:t, roughness:.95, metalness:0})); tiles.rotation.x=-Math.PI/2; tiles.receiveShadow=true;
    this.put(tiles, w/2, .012, d/2);
    const tint=new THREE.Color(shop.colour).getHex(), glass=()=>new THREE.MeshStandardMaterial({color:tint, transparent:true, opacity:.16, roughness:.1, depthWrite:false, side:THREE.DoubleSide});
    const wall=(ww,h,x0,z0,ry)=>{ const m=new THREE.Mesh(new THREE.PlaneGeometry(ww,h), glass()); m.rotation.y=ry; this.put(m, x0, h/2, z0); const e=boxM(ry?.05:ww, .05, ry?ww:.05, paint(tint)); this.put(e, x0, h, z0); };
    wall(w, 1.3, w/2, 0, 0); wall(d, 1.3, 0, d/2, Math.PI/2); wall(d, 1.3, w, d/2, Math.PI/2);
    const areas={};
    slots.forEach(sl=>{
      const key=(sl.zone_path||[]).join(' › '), p=places[sl.wh]; if (!key || !p) return;
      const r=areas[key]=areas[key]||{x0:1e9,y0:1e9,x1:-1e9,y1:-1e9,colour:sl.colour,label:sl.zone_path[sl.zone_path.length-1]};
      r.x0=Math.min(r.x0,p.x); r.y0=Math.min(r.y0,p.y); r.x1=Math.max(r.x1,p.x+p.w); r.y1=Math.max(r.y1,p.y+p.d);
    });
    Object.values(areas).forEach((r,i)=>{
      const col=r.colour ? hexInt(r.colour) : PALETTE[(i*5+7)%PALETTE.length], m=.45, rw=r.x1-r.x0+2*m, rd=r.y1-r.y0+2*m;
      const carpet=new THREE.Mesh(new THREE.PlaneGeometry(rw, rd), paint(col, {transparent:true, opacity:.3, roughness:.95})); carpet.rotation.x=-Math.PI/2; carpet.receiveShadow=true;
      this.put(carpet, (r.x0+r.x1)/2, .02+i*.0006, (r.y0+r.y1)/2);
      const name=this.board(r.label, .62, {bg:'#'+col.toString(16).padStart(6,'0'), width:rw*.9}).children[0].clone(); name.rotation.set(-Math.PI/2,0,0);
      this.put(name, (r.x0+r.x1)/2, .032+i*.0006, r.y1+m+.36);
    });
  },
});

const engine = new ThreeEngine();
let layoutSeq = 0;  // the same for the new layout's preview
let colorSeq = 0;  // the colours being loaded: an answer that a newer request overtook is dropped
let mapSeq = 0;  // the map being loaded: a page that lands after another map (or a Floor) was opened is dropped
// Where each warehouse of a map goes, in metres from its parent's corner (_x, _y), and its size (_w, _d): placed ones
// where they were put, the rest packed in rows below; a Floor fits its slots (_layout, _scale). The 3D map and the
// 2D plan both draw from it. It writes onto data's nodes: pass the 2D view a copy that is not reactive.
// Stacked floors (WMS Settings > Enable Stacked Floors): each building that has them on shows its floors one above the
// other, by Floor Number. Off while the layout is edited, and in 2D.
const floorsIn = (n, kids) => n.type==='Building' && prof(n.ws).stacked ? (kids[n.id]||[]).filter(k=>k.type==='Floor') : [];
function canStack() {
  const nodes=store.mapMode && store.mapData ? store.mapData.nodes : [], kids={};
  nodes.forEach(n=>{ (kids[n.parent]=kids[n.parent]||[]).push(n); });
  return nodes.filter(n=>floorsIn(n, kids).length>1);
}
function stackOn() { const can=canStack(); return !store.mapEdit && !!can.length && (store.stack==null ? can.some(n=>prof(n.ws).stacked.first) : store.stack); }
function mapLayout(data, stack=false) {
  const nodes=Object.fromEntries(data.nodes.map(n=>[n.id, n]));
  const kids={};
  data.nodes.forEach(n=>{ if (n.id!==data.root && nodes[n.parent]) (kids[n.parent]=kids[n.parent]||[]).push(n); });
  const PAD=2, GAP=3, LEAF=[8,5];
  const measure=(n)=>{
    const L=parseFloat(n.length)||0, B=parseFloat(n.breadth)||0;
    if (n.type==='Floor') {
      const slots=data.slots[n.id]||[];
      n._slots=slots; n._layout=engine.slotPlaces(slots);
      const cw=n._layout.w+1, cd=n._layout.d+1;  // half a metre round the racks
      n._scale=(L&&B)?Math.min(L/cw, B/cd):1;
      return [L||cw, B||cd];
    }
    const ks=kids[n.id]||[];
    if (!ks.length) return [L||LEAF[0], B||LEAF[1]];
    ks.forEach(k=>{ const [w,d]=measure(k); [k._w,k._d]=String(k.rotation)==='90'?[d,w]:[w,d]; });
    let maxX=0, maxY=0;
    const pile=stack ? floorsIn(n, kids) : [];
    ks.forEach(k=>{ k._lift=null; });
    if (pile.length>1 && pile.length===ks.length) {
      const w=Math.max(...ks.map(k=>k._w)), d=Math.max(...ks.map(k=>k._d)), rise=Math.max(4.2, Math.min(9, Math.max(w,d)*.3));
      const at=k=>k.floor_no==null ? pile.indexOf(k) : k.floor_no;
      [...pile].sort((a,b)=>at(a)-at(b)).forEach((k,i)=>{ Object.assign(k, {_in:[(w-k._w)/2, (d-k._d)/2], _x:PAD, _y:PAD, _w:w, _d:d, _lift:i*rise, _rise:rise}); });
      return [w+2*PAD, d+2*PAD];
    }
    ks.filter(k=>k.x!=null||k.y!=null).forEach(k=>{
      k._x=parseFloat(k.x)||0; k._y=parseFloat(k.y)||0; maxX=Math.max(maxX,k._x+k._w); maxY=Math.max(maxY,k._y+k._d);
    });
    const free=ks.filter(k=>k.x==null&&k.y==null);
    if (free.length) {  // packed in rows below what is placed
      const area=free.reduce((a,k)=>a+k._w*k._d,0);
      const rowW=Math.max(L, maxX, Math.sqrt(area)*1.5, ...free.map(k=>k._w+2*PAD));
      let x=PAD, y=maxY?maxY+GAP:PAD, rowH=0;
      free.forEach(k=>{
        if (x>PAD && x+k._w>rowW) { x=PAD; y+=rowH+GAP; rowH=0; }
        k._x=x; k._y=y; x+=k._w+GAP; rowH=Math.max(rowH,k._d);
        maxX=Math.max(maxX,k._x+k._w); maxY=Math.max(maxY,k._y+k._d);
      });
    }
    return [L||maxX+PAD, B||maxY+PAD];
  };
  const root=nodes[data.root];
  const [W,D]=measure(root);
  root._w=W; root._d=D;
  return {nodes, kids, root};
}

// the open view drawn again: the map of a warehouse, or one Floor's racks; what the search found is lit and pinned
function redraw(keepCamera=false) {
  if (store.mapMode && store.mapData) engine.buildMap(store.mapData, keepCamera);
  else engine.buildScene(store.slots, keepCamera);
  if (store.searchHits.length) engine.light(store.searchHits.map(h=>h.warehouse), Infinity);  // as long as the search is on
}

/* ─────────────────────────────────────────────────────────────
   ACTIONS  (business logic, shared across components)
───────────────────────────────────────────────────────────── */
const actions = {
  /* ── SETUP WIZARD ── */
  async checkSetup() {
    store.setupChecking = true;
    try {
      const access = await callSetup('is_setup_complete');
      store.setupComplete = !!access;
    } catch(e) {
      console.error('WT3D: setup check failed', e);
      store.setupComplete = false;
    } finally {
      store.setupChecking = false;
    }
  },

  async setupChoose(mode) {
    store.setupMode = mode; store.setupStep = 2; store.setupMade = null;
    if (mode==='map') { store.setupScan = null; await actions.runScan(); return; }
    await actions.loadFormLists();
    if (!store.setupNew.company) {
      const mine = window.frappe && frappe.defaults && frappe.defaults.get_user_default('Company');
      store.setupNew.company = (store.whCompanies.find(c=>c.name===mine) || store.whCompanies[0] || {}).name || '';
    }
    await actions.previewLayout();
  },

  // the wizard over the open map: the building of the open floor is the likely one to add to
  async openNewLayout() {
    let b;
    try { if (store.curGrp?.parent_id) b = await call('get_warehouse_detail',{warehouse:store.curGrp.parent_id}); }
    catch(e) { console.error('WT: building', e); }
    if (b && b.wt_warehouse_type!=='Building') b = null;
    store.setupNew = {...store.setupNew, floor:'', bays:'', ...(b ? {building:b.warehouse_name, company:b.company} : {})};
    store.setupOpen = true;
    actions.setupChoose('new');
  },

  async previewLayout() {
    const f = store.setupNew, seq = ++layoutSeq;
    store.setupPreview = null;
    if (![f.company, f.building, f.floor, f.bays, f.rows, f.tiers].every(Boolean)) return;
    try {
      const p = await callSetup('create_layout', {...f, capacity:f.capacity||0, preview:1});
      if (seq===layoutSeq) store.setupPreview = p;
    } catch(e) {
      console.error('WT3D: layout preview failed', e);
      if (seq===layoutSeq) store.setupPreview = {problem:'This layout cannot be created. Check your permission to create warehouses.'};
    }
  },

  async createLayout() {
    store.setupSaving = true;
    try {
      const made = await callSetup('create_layout', {...store.setupNew, capacity:store.setupNew.capacity||0});
      store.setupMade = made;
      store.setupSummary = {Building:1, Floor:1, Slot:made.slots, Level:made.levels};
      store.setupStep = 3;
    } catch(e) {
      console.error('WT3D: layout failed', e);
      notify('The layout was not created. Nothing was changed.', 'red');
    } finally {
      store.setupSaving = false;
    }
  },

  async runScan() {
    store.loading = true;
    try {
      const result = await callSetup('scan_warehouse_tree');
      store.setupScan = result;
      // Seed default mapping by best-guess: last depth = Level, first = Building, etc.
      const mapping = {};
      if (result && result.depths && result.depths.length) {
        const depths = result.depths.map(d=>d.depth).sort((a,b)=>a-b);
        const roleSeq = ['Building','Floor','Slot','Level'];
        const offset = Math.max(0, roleSeq.length - depths.length);
        depths.forEach((d, i) => {
          mapping[d] = roleSeq[Math.min(i + offset, roleSeq.length-1)];
        });
      }
      store.setupMapping = mapping;
      store.setupStep = 2;
    } catch(e) {
      console.error('WT3D: scan failed', e);
      notify('Scan failed: '+e.message, 'red');
    } finally {
      store.loading = false;
    }
  },

  setMappingRole(depth, role) {
    if (role === 'Skip') {
      delete store.setupMapping[depth];
    } else {
      store.setupMapping[depth] = role;
    }
  },

  async confirmMapping() {
    store.setupSaving = true;
    try {
      const mapping = Object.entries(store.setupMapping).map(([depth, role]) => ({ depth: parseInt(depth), role }));
      if (!mapping.length) {
        notify('Assign at least one level before continuing.', 'orange');
        store.setupSaving = false;
        return;
      }
      await callSetup('apply_depth_mapping', { mapping: JSON.stringify(mapping) });
      const summary = await callSetup('get_setup_summary');
      store.setupSummary = summary;
      store.setupStep = 3;
    } catch(e) {
      console.error('WT3D: apply mapping failed', e);
      notify('Save failed: '+e.message, 'red');
    } finally {
      store.setupSaving = false;
    }
  },

  async finishSetup() {
    store.setupComplete = true; store.setupOpen = false;
    store.treeKids = {}; store.treeOpen = {};  // the tree as it is now
    if (store.setupMade) store.pendingHit = {floor: store.setupMade.floor};
    await actions.loadGroups();
  },

  setupGoBack() {
    if (store.setupOpen) store.setupOpen = false;
    else store.setupStep = 1;
  },


  async enterAisleView(gapIndex=null) {
    if (!store.slots.length) return;
    const SW=2.2, SD=2.2, GAP=.6;

    // Row Z positions must stay in sync with buildScene(): dense row indices
    // 0..maxRow, using each row's row_gap where a real slot exists there.
    const maxSlotRow=Math.max(...store.slots.map(s=>s.row),0);
    const maxCol=Math.max(...store.slots.map(s=>s.col),0);

    // Prefer the explicit editor layout (which rows were marked "Aisle") over
    // inferring aisles from gaps in slot row numbers - see fpSetCellAisle/wt_floor_layout.
    let savedRows=null;
    try {
      const saved = store.curGrp ? await call('get_floor_layout',{group_warehouse:store.curGrp.id}) : null;
      if (saved && Array.isArray(saved) && saved.length) savedRows=saved;
    } catch(e){ console.error('WT: failed to load floor layout for aisle view', e); }

    const aisleRowIdxs = savedRows
      ? savedRows.reduce((acc,row,ri)=>{ if ((row.cells||[]).some(c=>c.aisle)) acc.push(ri); return acc; }, [])
      : [];

    const maxRow = Math.max(maxSlotRow, aisleRowIdxs.length ? Math.max(...aisleRowIdxs) : 0);
    let cumZ=0;
    const rowZOffset={};
    for (let r=0;r<=maxRow;r++){
      rowZOffset[r]=cumZ;
      const rowSlots=store.slots.filter(s=>s.row===r);
      const rowGap=rowSlots.length?(parseFloat(rowSlots[0].row_gap)||0):0;
      cumZ+=SD+GAP+rowGap;
    }
    const totalDepth=cumZ-GAP;
    const oz=-totalDepth/2;
    const ox=-((maxCol+1)*(SW+GAP)-GAP)/2;
    const startX=ox+(maxCol/2)*(SW+GAP);

    let aisleGaps=[];
    if (aisleRowIdxs.length) {
      // Explicit mode: one stop per row the user actually marked "Aisle" in the editor.
      aisleGaps = aisleRowIdxs.map(ri => ({
        label: savedRows[ri].label || `Aisle Row ${ri+1}`,
        z: oz + (rowZOffset[ri]||0) + SD/2,
      }));
    } else {
      // Fallback for floors with no saved layout yet: infer from gaps between
      // consecutive populated row numbers, same as before.
      const rows=[...new Set(store.slots.map(s=>s.row))].sort((a,b)=>a-b);
      aisleGaps.push({ label: `Before Row ${rows[0]+1}`, z: oz+(rowZOffset[rows[0]]||0)-2 });
      for (let i=0;i<rows.length-1;i++){
        const r0=rows[i], r1=rows[i+1];
        const z0=oz+(rowZOffset[r0]||0)+SD;
        const z1=oz+(rowZOffset[r1]||0);
        aisleGaps.push({ label: `Aisle between Row ${r0+1} & Row ${r1+1}`, z: (z0+z1)/2 });
      }
      aisleGaps.push({ label: `After Row ${rows[rows.length-1]+1}`, z: oz+(rowZOffset[rows[rows.length-1]]||0)+SD+2 });
    }

    store.aisleGaps = aisleGaps;
    store.aisleGapIndex = null;

    // If only one gap or specific gap requested, enter directly
    if (gapIndex !== null) {
      this._startAisleAt(aisleGaps[gapIndex], startX);
    } else if (aisleGaps.length === 1) {
      this._startAisleAt(aisleGaps[0], startX);
    } else {
      // Show gap picker
      store.aislePickerOpen = true;
      store._aisleStartX = startX;
    }
  },

  enterAisleGap(index) {
    store.aislePickerOpen = false;
    const gap = store.aisleGaps[index];
    actions._startAisleAt(gap, store._aisleStartX);
  },

  _startAisleAt(gap, startX) {
    engine.aisleMode = true;
    engine.fpX = startX;
    engine.fpY = 2.0;
    engine.fpZ = gap.z;
    engine.fpYaw = Math.PI/2;
    engine.fpPitch = 0;
    engine.fpSpeed = 0.18;
    store.aisleMode = true;
    store.aislePickerOpen = false;

    const keys={};
    const onKeyDown=e=>{if(store.aisleMode)keys[e.code]=true;};
    const onKeyUp=e=>{keys[e.code]=false;};
    const moveLoop=()=>{
      if(!store.aisleMode) return;
      if(!appVisible()){ actions.exitAisleView(); return; }
      const fwd=(keys['KeyW']||keys['ArrowUp']?1:0)-(keys['KeyS']||keys['ArrowDown']?1:0);
      const str=(keys['KeyD']||keys['ArrowRight']?1:0)-(keys['KeyA']||keys['ArrowLeft']?1:0);
      if(fwd||str) engine.moveAisle(fwd,str,0,0);
      requestAnimationFrame(moveLoop);
    };
    document.addEventListener('keydown',onKeyDown);
    document.addEventListener('keyup',onKeyUp);
    store._aisleKeyDown=onKeyDown;
    store._aisleKeyUp=onKeyUp;
    moveLoop();
  },

  exitAisleView() {
    engine.exitAisleView();
    if (store._aisleKeyDown) document.removeEventListener('keydown', store._aisleKeyDown);
    if (store._aisleKeyUp)   document.removeEventListener('keyup',   store._aisleKeyUp);
  },

  async loadGroups() {
    store.loading=true;
    try {
      try {
        const access = await call('get_user_access');
        store.canEdit = !!(access && access.can_edit);
        store.canView = !!(access && access.can_view);
        store.canMove = !!(access && access.can_move);
        store.canReport = !!(access && access.can_report);
        store.canBook = !!(access && access.can_book);
        store.profiles = (access && access.profiles) || {};
        store.defaultWs = access && access.default;
      } catch(e) {
        console.error('WT: access check failed', e);
        store.canEdit = false;
        store.canView = false;
      }
      const groups = await call('get_warehouse_groups');
      store.groups = groups||[];
      await actions.loadTree();
      const hit = store.pendingHit; store.pendingHit = null;
      const wall = !window.frappe && new URLSearchParams(location.search).get('wall');
      if (wall) await actions.startWall(wall);
      else if (hit && hit.floor) await actions.goToHit(hit);
      else if (store.groups.length) await actions.selectGroup(store.groups[0]);
      store.ready = true;
    } catch(e){ console.error('WT: groups', e); }
    finally { store.loading=false; }
  },

  // ── the tree in the left pane ──
  async loadTree() {
    try {
      store.treeRoots = (await call('get_tree')) || [];
      store.treeCompanies = new Set(store.treeRoots.map(r=>r.company)).size;  // more than one: name it on the top rows
      // one level opened, as the tree reads best: the company's warehouses and what they hold
      for (const r of store.treeRoots) if (r.children) await actions.toggleNode(r, true);
    } catch(e) { console.error('WT: tree', e); }
  },

  async toggleNode(n, open=null) {
    const want = open===null ? !store.treeOpen[n.id] : open;
    if (want && !store.treeKids[n.id]) {
      store.treeLoading[n.id]=true;
      try { store.treeKids[n.id] = (await call('get_tree',{parent:n.id})) || []; }
      catch(e) { console.error('WT: tree', e); store.treeKids[n.id]=[]; }
      finally { store.treeLoading[n.id]=false; }
    }
    store.treeOpen[n.id]=want;
  },

  // a Floor opens its 3D layout; any other warehouse with children opens below it
  async clickNode(n) {
    store.treeSel = n.id;
    if (n.type==='Floor') {
      await actions.selectGroup({id:n.id, name:n.label, render_mode:n.render_mode, ws:n.ws, slot_count:n.slot_count});
    } else {
      if (n.children && !store.treeOpen[n.id]) actions.toggleNode(n, true);
      await actions.openMap(n);
    }
  },

  // open the tree down to a warehouse (after a search or the first floor)
  async revealInTree(id) {
    try {
      const path = (await call('get_path',{warehouse:id})) || [];
      for (const p of path) {
        const node = [...store.treeRoots, ...Object.values(store.treeKids).flat()].find(x=>x.id===p);
        if (node) await actions.toggleNode(node, true);
      }
      store.treeSel = id;
    } catch(e) { console.error('WT: tree path', e); }
  },

  // ── Colour by ──
  // colours for what is open; back to Fill when its settings do not offer the chosen view
  async loadColors(warehouse, ws) {
    const p = prof(ws), views = p.views || [];
    if (store.glow && store.colorBy===store.glow.name && warehouse===store.glow.at) return;  // what was found keeps glowing
    store.glow=null;
    if (store.colorBy===null) store.colorBy = p.view_default || 'Fill';
    if (store.colorBy!=='Fill' && !views.includes(store.colorBy)) store.colorBy = 'Fill';
    const seq = ++colorSeq, view = store.colorBy;
    if (view==='Fill') { store.legend=[]; store.colors={}; return; }
    try {
      const d = await apiCall('warehouse_management.api.insights.get_level_colors', {warehouse, view});
      if (seq===colorSeq) { store.legend=d.legend; store.colors=d.levels; }
    } catch(e) {
      if (seq!==colorSeq) return;
      console.error('WT: colours', e); notify('Could not colour the map by '+view, 'red');
      store.colorBy='Fill'; store.legend=[]; store.colors={};
    }
  },
  // the pins and owners of what is open; the map is drawn already and gets them when they land
  async loadExtras(warehouse, ws, keepOwners=false) {
    const p=prof(ws), live=()=>openId()===warehouse;
    if (!keepOwners) { store.problems=[]; store.owners=null; }
    if (!keepOwners) { store.plans={}; store.bookings=[]; store.tidy=null; store.bookLv=null; }
    if (store.listOpen && !(PANELS[store.listOpen] ? (p.panels||[]).includes(store.listOpen) : p[store.listOpen])) store.listOpen=null;
    if (!keepOwners) store.panelArgs={};
    if (PANELS[store.listOpen]) actions.loadPanel(); else store.panel=null;
    const load=async (on, method, put)=>{
      if (!on) return;
      try { const d=await apiCall(method, {warehouse}); if (live()) put(d); }
      catch(e) { console.error('WT: '+method, e); }
    };
    await Promise.all([
      load(p.problems, PROBLEMS_API+'get_problems', d=>{ store.problems=d||[]; if (store.curView==='3d') engine.drawPins(); }),
      load(p.owners && (!keepOwners || store.listOpen==='owners'), 'warehouse_management.api.owners.get_owners', d=>{ store.owners=d; }),
      load(p.plans && !keepOwners, 'warehouse_management.api.warehouse_3d.get_plans', d=>{ store.plans=d||{}; if (store.curView==='3d' && Object.keys(store.plans).length) redraw(true); }),
      load(p.bookings, SPACE_API+'get_bookings', d=>{ store.bookings=d||[]; }),
      load(p.tidy && store.listOpen==='tidy', SPACE_API+'get_tidy_plan', d=>{ store.tidy=d; }),
    ]);
  },
  reloadExtras() { const id=openId(); return id && actions.loadExtras(id, curWs(), true); },

  // colour the map by what a list found, until another view is chosen
  glowUp(name, legend, levels) {
    colorSeq++;  // a view still on its way must not paint over it
    store.glow={name, at:openId()}; store.legend=legend; store.colors=levels; store.colorBy=name;
    if (store.curView==='3d') redraw(true);
  },
  async loadPanel(args) {
    const key=store.listOpen, P=PANELS[key], at=openId();
    if (args) store.panelArgs=args;
    store.panelBusy=true;
    try {
      const d=await apiCall('warehouse_management.api.'+P.api, {warehouse:at, ...store.panelArgs});
      if (store.listOpen!==key || openId()!==at) return;
      store.panel={key, ...d};
      if (d.levels) actions.glowUp(LISTS[key], d.legend, d.levels);
      else if (store.curView==='3d') engine.drawPins();
    } catch(e) { store.panel=null; notify(e.message||'Could not open the list', 'red'); }
    finally { store.panelBusy=false; }
  },

  async doRow(d) {  // a button that came with a row of the list
    if (!confirm(d.ask)) return;
    try {
      const r=await apiCall('warehouse_management.api.'+d.method, d.args);
      notify(r.message); if (r.link) window.open(r.link, '_blank');
      actions.loadPanel();
    } catch(e) { notify(e.message||'Could not do it', 'red'); }
  },

  // ── space: best spot, bookings, tidy-up ──
  async findSpots() {
    const s=store.spot, at=openId();
    s.busy=true; s.rows=null;
    try {
      const rows=await apiCall(SPACE_API+'get_best_spots', {warehouse:at, item_code:s.item.trim(), qty:s.qty});
      s.rows=rows; s.at=at;
      actions.glowUp(SPOT, [{color:'#22d3ee', label:'Best spot'}, {color:'#0e7490', label:'Also good'}],
        Object.fromEntries(rows.map((r,i)=>[r.warehouse, [i?1:0, (i+1)+'. '+r.text]])));
    } catch(e) { notify(e.message||'Could not look for a spot', 'red'); }
    finally { s.busy=false; }
  },
  askBook(lv) { store.bookLv=lv; store.bookFor=''; store.bookHours=''; if (store.listOpen!=='bookings') actions.openList('bookings'); },
  async doBook() {
    try {
      await apiCall(SPACE_API+'book', {levels:store.bookLv.wh, booked_for:store.bookFor, hours:store.bookHours||0});
      notify('Booked '+shortWh(store.bookLv.wh)); store.bookLv=null;
    } catch(e) { notify(e.message||'Could not book it', 'red'); }
    actions.reloadExtras();
  },
  async endBooking(b, arrived) {
    try { await apiCall(SPACE_API+'end_booking', {name:b.name, arrived:arrived?1:0}); notify(arrived?'Marked as arrived':'Released'); }
    catch(e) { notify(e.message||'Could not save', 'red'); }
    actions.reloadExtras();
  },
  async tidyMove(m) {
    let at=actions.findLevel(m.source);
    if (!at) { await actions.goToHit({floor:m.floor, slot:m.slot, warehouse:m.source}); at=actions.findLevel(m.source); }
    if (at) actions.openMove({c:m.item_code, n:m.item_name}, at.slot, at.lv, m.target||'');
  },

  reportProblem(location) {
    if (!window.frappe) { window.location.href='/app/wms-scan?task=problem&location='+encodeURIComponent(location); return; }
    frappe.require('/assets/warehouse_management/js/wm_desk.js', ()=>window.wm.report_problem({location}, ()=>actions.reloadExtras()));
  },
  async fixProblem(p) {
    if (!confirm(`${p.type} at ${p.label}: is it fixed?`)) return;
    try { await apiCall(PROBLEMS_API+'mark_fixed', {name:p.name}); notify('Marked as fixed'); }
    catch(e) { if (!window.frappe) notify(e.message||'Could not save', 'red'); }
    actions.reloadExtras();
  },
  openList(which) { store.listOpen = store.listOpen===which ? null : which; store.sidebarOpen=false; if (store.listOpen) { actions.closeDP(); actions.reloadExtras(); } },
  openArea(a) {
    const floor=store.groups.find(g=>g.id===a.warehouse);
    return floor ? actions.selectGroup(floor) : actions.openMap({id:a.warehouse});
  },

  // ── the live wall screen: /warehouse-3d?wall=<warehouse>, floor after floor ──
  async startWall(warehouse) {
    store.wall={floors:[], at:-1, title:'', moves:[], alerts:[], picks:null, moves_today:0, error:''};
    try { store.wall.floors = await apiCall(WALL_API+'get_floors', {warehouse}); }
    catch(e) { store.wall.error=e.message; return; }
    if (navigator.wakeLock) navigator.wakeLock.request('screen').catch(()=>0);  // keep the TV awake where the browser can
    await actions.nextWallFloor();
    setInterval(()=>actions.lookAtWall(), 10000);
  },
  async nextWallFloor() {
    const w=store.wall;
    clearTimeout(actions._wallT);
    w.at=(w.at+1)%w.floors.length;
    const f=w.floors[w.at];
    if (w.floors.length>1) actions._wallT=setTimeout(()=>actions.nextWallFloor(), f.seconds*1000);
    const g=store.groups.find(x=>x.id===f.id);
    Object.assign(w, {title:g?g.name:'', since:null, looks:0, moves:[], alerts:[], picks:null, error:g?'':'This floor has no racks to show'});
    if (!g) return;
    if (store.curGrp?.id!==g.id) await actions.selectGroup(g);
    await actions.lookAtWall();
  },
  async lookAtWall() {
    const w=store.wall, f=w.floors[w.at];
    if (!f || w.busy===f.id) return;
    w.busy=f.id;
    try {
      const d=await apiCall(WALL_API+'get_wall', {floor:f.id, since:w.since, alerts:w.looks%6 ? 0 : 1});  // alerts change slowly
      if (w.floors[w.at]!==f) return;
      w.error='';
      const first=!w.since;
      Object.assign(w, {since:d.now, looks:w.looks+1, picks:d.picks, sales:d.sales, moves_today:d.moves_today, moves:[...d.moves, ...w.moves].slice(0, 8)});
      if (d.alerts) w.alerts=d.alerts;
      if (d.moves.length) {
        if (!first) await actions.refreshCurrentFloor();
        engine.light(d.moves.flatMap(m=>m.levels));
      }
    } catch(e) { if (w.floors[w.at]===f) w.error=e.message||'No connection'; }
    finally { if (w.busy===f.id) w.busy=null; }
  },

  async setColorBy(view) {
    const id = store.mapMode ? store.mapRoot : store.curGrp && store.curGrp.id;
    // the old colours do not fit the new view: Fill until it lands
    store.legend=[]; store.colors={}; store.colorBy=view;
    if (id) await actions.loadColors(id, curWs());
    if (store.curView==='3d') redraw(true);
  },

  // ── the map ──
  async openMap(n) {
    if (Object.keys(store.mapDirty).length && !confirm('Leave the layout without saving it?')) return;
    store.mapMode=true; store.mapRoot=n.id; store.mapEdit=false; store.mapSel=null; store.mapDirty={};
    store.curGrp=null; store.treeSel=n.id; store.dpOpen=false; store.sidebarOpen=false;
    store.loading=true; store.mapLoading=null;
    const seq=++mapSeq;
    let next=null;
    try {
      const data = await call('get_map',{warehouse:n.id});
      if (seq!==mapSeq) return;
      await actions.loadColors(n.id, (data.nodes.find(x=>x.id===data.root)||{}).ws);
      if (seq!==mapSeq) return;
      store.mapData=data;
      store.slots=Object.values(data.slots||{}).flat();  // the counts at the top cover the whole map
      if (store.curView==='3d') { redraw(); engine.springIn(); }  // 2D draws itself from mapData
      actions.loadExtras(n.id, curWs());
      next=data.next;
    } catch(e){ console.error('WT: map', e); notify('Could not load the map: '+(e.message||e), 'red'); }
    finally { if (seq===mapSeq) store.loading=false; }
    // a big site: the rest of the racks come a page at a time, and the map fills in as each one lands
    const live=()=>seq===mapSeq && store.mapMode && store.mapRoot===n.id;
    while (next!=null && live()) {
      store.mapLoading={done:Object.keys(store.mapData.slots).length, total:store.mapData.floors};
      try {
        const pg = await call('get_map',{warehouse:n.id, start:next});
        if (!live()) break;
        store.mapData={...store.mapData, slots:{...store.mapData.slots, ...pg.slots}};
        store.slots=Object.values(store.mapData.slots).flat();
        if (store.curView==='3d' && !store.mapEdit) { const sel=store.mapSel; redraw(true); if (sel) actions.mapSelect(sel); }
        next=pg.next;
      } catch(e){ console.error('WT: map page', e); notify('Could not load the rest of the map: '+(e.message||e), 'red'); break; }
    }
    if (seq===mapSeq) store.mapLoading=null;
  },

  // the open map again, after a sale. ponytail: a site that loads in pages waits until it is opened again
  async refreshMap() {
    const id=store.mapRoot, seq=mapSeq, ok=()=>seq===mapSeq && store.mapMode && store.mapRoot===id && !store.mapEdit && !store.loading;
    if (!ok() || store.mapLoading) return;
    const data=await call('get_map',{warehouse:id});
    if (data.next!=null) return;
    await actions.loadColors(id, curWs());
    if (!ok()) return;
    store.mapData=data; store.slots=Object.values(data.slots||{}).flat();
    if (store.curView!=='3d') return;
    const key=store.selKey, sel=store.mapSel; redraw(true);
    if (sel) actions.mapSelect(sel);
    if (key && engine.meshMap[key]) { engine.highlight(key); if (store.dpOpen) store.dpData=engine.meshMap[key]; }
  },

  async drillMap(node) {
    if (node.type==='Floor') {
      await actions.selectGroup({id:node.id, name:node.label, render_mode:node.render_mode, ws:node.ws});
    } else {
      await actions.openMap({id:node.id, label:node.label});
      actions.revealInTree(node.id);
    }
  },

  mapSelect(id) {
    store.mapSel=id;
    Object.entries(engine.blockMap||{}).forEach(([k,b])=>{
      if (b.edge) { b.edge.material.color.setHex(k===id?0xf59e0b:(store.isDark?0x3b82f6:0x2563eb)); b.edge.material.opacity=k===id?1:.55; }
    });
  },

  mapNode(id) {
    const b = engine.blockMap?.[id];
    if (!b) return null;
    if (b.kind==='slot') {
      for (const list of Object.values(store.mapData.slots)) { const sl=list.find(x=>x.wh===b.node.id); if (sl) return sl; }
      return null;
    }
    return store.mapData.nodes.find(n=>n.id===id) || null;
  },

  mapMoved(id, x, z) {
    const n = actions.mapNode(id);
    if (!n) return;
    // the first move among blocks that were auto-arranged fixes them all where they stand, so none of them jumps
    const b = engine.blockMap[id];
    const fix = (obj, px, py) => {
      if (obj.x!=null || obj.y!=null) return;
      obj.x=px; obj.y=py;
      const w=obj.wh||obj.id;
      store.mapDirty[w] = Object.assign(store.mapDirty[w]||{warehouse:w}, {x:px, y:py});
    };
    if (b.kind==='slot') {
      (b.floor._slots||[]).forEach(sl=>{ const p=b.floor._layout.places[sl.wh]; if (p) fix(sl, p.x, p.y); });
    } else {
      store.mapData.nodes.filter(k=>k.parent===b.parent && k.id!==store.mapRoot).forEach(k=>fix(k, k._x||0, k._y||0));
    }
    n.x=x; n.y=z;
    const wh = n.wh || n.id;
    store.mapDirty[wh] = Object.assign(store.mapDirty[wh]||{warehouse:wh}, {x, y:z});
  },

  mapField(field, value) {
    const n = actions.mapNode(store.mapSel);
    if (!n) return;
    const v = field==='rotation' ? String(value) : (value==='' || value==null ? null : parseFloat(value));
    n[field] = v;
    const wh = n.wh || n.id;
    store.mapDirty[wh] = Object.assign(store.mapDirty[wh]||{warehouse:wh}, {[field]: v==null ? 0 : v});
    const sel=store.mapSel;
    redraw(true);
    actions.mapSelect(sel);
  },

  async mapSave() {
    const rows = Object.values(store.mapDirty);
    if (!rows.length) { store.mapEdit=false; return; }
    try {
      await call('save_positions', {positions: JSON.stringify(rows)});
      notify(`Layout saved (${rows.length})`);
      store.mapDirty={}; store.mapEdit=false;
      await actions.openMap({id:store.mapRoot});
    } catch(e) { notify('Could not save the layout: '+(e.message||e), 'red'); }
  },

  async mapCancel() {
    store.mapDirty={};
    await actions.openMap({id:store.mapRoot});
  },

  async selectGroup(g) {
    if (store.mapMode && Object.keys(store.mapDirty).length && !confirm('Leave the layout without saving it?')) return;
    store.mapMode=false; store.mapData=null; store.mapEdit=false; store.mapHover=null;
    store.curGrp=g;
    if (store.treeSel!==g.id) actions.revealInTree(g.id);
    store.ws=g.ws;
    store.imAllItems={};
    watchFloor(g.id);
    store.dpOpen=false;
    store.imOpen=false;
    store.sidebarOpen=false;
    store.loading=true;
    try {
      const [slots] = await Promise.all([call('get_slots',{group_warehouse:g.id}), actions.loadColors(g.id, g.ws)]);
      store.slots=slots||[];
      if (openId()===g.id) actions.loadExtras(g.id, g.ws);
      if (store.curView==='3d') {
        redraw();
        engine.springIn();
      } else {
        // 2D will re-render reactively
      }
    } catch(e){ console.error('WT: slots', e); }
    finally { store.loading=false; }
  },

  openDP(d) {
    store.dpData=d;
    store.dpOpen=true;
  },

  closeDP() {
    store.dpOpen=false;
    store.imOpen=false;
    engine.highlight(null);
    store.selKey=null;
  },

  openItemModal(d, keepTabs=false) {
    store.imData=d;
    store.imKeepTabs=keepTabs;
    store.imOpen=true;
  },

  closeItemModal() {
    store.imOpen=false;
  },

  open2DModal(slotWh) {
    const sl=store.slots.find(s=>s.wh===slotWh);
    if (!sl) return;
    const defaultLv=sl.levels.find(l=>(l.uoms||[]).some(u=>u.qty>0))||sl.levels[0];
    if (!defaultLv) return;
    actions.openDP({slot:sl,lv:defaultLv});
    actions.openItemModal({slot:sl,lv:defaultLv},true);
  },

  open2DModalLevel(slotWh, lvWh) {
    const sl=store.slots.find(s=>s.wh===slotWh);
    if (!sl) return;
    const lv=sl.levels.find(l=>l.wh===lvWh);
    if (!lv) return;
    actions.openDP({slot:sl,lv});
    actions.openItemModal({slot:sl,lv},true);
  },

  switchModalLevel(slotWh, lvWh) {
    const sl=store.slots.find(s=>s.wh===slotWh);
    if (!sl) return;
    const lv=sl.levels.find(l=>l.wh===lvWh);
    if (!lv) return;
    actions.openItemModal({slot:sl,lv},true);
  },

  clickLv(slotWh, lvWh) {
    const d=Object.values(engine.meshMap).find(x=>x.slot.wh===slotWh&&x.lv.wh===lvWh);
    if (!d) return;
    const k=lvKey(d.slot,d.lv), wasSel=store.selKey===k;
    engine.highlight(wasSel?null:k);
    if (!wasSel){ actions.openDP(d); actions.openItemModal(d); }
  },

  updateCap(slotWh, lvWh, ui, val) {
    store.slots.forEach(sl=>{
      if (sl.wh!==slotWh) return;
      sl.levels.forEach(lv=>{ if(lv.wh===lvWh) lv.uoms[ui].cap=parseFloat(val)||0; });
    });
    if (store.curView==='3d') redraw();
    const d=Object.values(engine.meshMap).find(x=>x.slot.wh===slotWh&&x.lv.wh===lvWh);
    if (d){ const k=lvKey(d.slot,d.lv); engine.highlight(k); store.selKey=k; actions.openDP(d); }
    const lv=store.slots.find(s=>s.wh===slotWh)?.levels.find(l=>l.wh===lvWh);
    if (lv) call('save_uom_capacity',{warehouse:lvWh,uom:lv.uoms[ui].u,capacity:parseFloat(val)||0}).catch(()=>{});
  },

  openCfg(slotWh) {
    store.cfgSlot=slotWh?store.slots.find(s=>s.wh===slotWh):null;
    store.cfgLvs=store.cfgSlot?JSON.parse(JSON.stringify(store.cfgSlot.levels)):[];
    store.cfgOpen=true;
  },

  closeCfg() { store.cfgOpen=false; },

  // Levels (stack levels) are now created/edited/deleted through the same
  // create_warehouse/update_warehouse/delete_warehouse endpoints used by
  // Manage Warehouses, so "Configure slot" is just a slot-scoped view over
  // the same Level CRUD instead of its own separate save/delete pathway.
  addBinToSlot() {
    if (!store.cfgSlot) return;
    actions.openWhForm('create', null, store.cfgSlot.wh);
  },

  editBinFromSlot(lvWh) {
    actions.openWhForm('edit', lvWh);
  },

  deleteBinFromSlot(lv) {
    actions.confirmDeleteWh({ name: lv.wh, warehouse_name: lv.label });
  },

  // Keeps the Configure Slot modal's snapshot in sync after a Level create/
  // edit/delete happens in a modal stacked on top of it.
  refreshCfgFromSlots() {
    if (!store.cfgOpen || !store.cfgSlot) return;
    const updated = store.slots.find(s => s.wh === store.cfgSlot.wh);
    store.cfgSlot = updated || null;
    store.cfgLvs = updated ? JSON.parse(JSON.stringify(updated.levels)) : [];
  },

  async saveCfg(labelVal) {
    if (!store.cfgSlot){ actions.closeCfg(); return; }
    const newLabel = (labelVal||'').trim();
    if (newLabel && newLabel !== store.cfgSlot.label) {
      try {
        await call('update_warehouse', {
          warehouse: store.cfgSlot.wh,
          data: JSON.stringify({ warehouse_name: newLabel }),
        });
        notify(L('Slot') + ' renamed', 'green');
        await actions.loadGroups();
        if (store.curGrp) await actions.selectGroup(store.curGrp);
      } catch(e) {
        notify('Rename failed: '+e.message, 'red');
        return; // keep the modal open so the label edit isn't lost
      }
    }
    actions.closeCfg();
  },

  /* ── MANAGE WAREHOUSES (CRUD) ── */
  async openWhManage() {
    store.whManageOpen = true;
    store.whManageSearch = '';
    await actions.loadWhManageList();
  },

  closeWhManage() { store.whManageOpen = false; store.whManageSearch = ''; },

  clearWhManageSearch() { store.whManageSearch = ''; },

  async loadWhManageList() {
    store.whManageLoading = true;
    try {
      store.whManageList = (await call('get_warehouse_manage_list')) || [];
    } catch(e) {
      console.error('WT: manage list', e);
      notify('Failed to load warehouses: '+e.message, 'red');
    } finally {
      store.whManageLoading = false;
    }
  },

  async openWhForm(mode, warehouseName=null, presetParent=null) {
    store.whFormError = '';
    store.whFormMode = mode;
    store.whFormOpen = true;
    store.whFormLockType = !!presetParent;

    await actions.loadFormLists();
    if (!store.whBayTypes.length) {
      try {
        const rows = await apiCall('frappe.client.get_list', {doctype:'Bay Type', fields:JSON.stringify(['name']), limit_page_length:0});
        store.whBayTypes = (rows||[]).map(r=>r.name);
      } catch(e){ console.error('WT: bay types', e); }
    }

    if (mode === 'edit' && warehouseName) {
      store.whFormLoading = true;
      try {
        const d = await call('get_warehouse_detail', {warehouse: warehouseName});
        store.whForm = {
          name: d.name,
          ws: d.ws,  // the WMS Settings it follows, for the role names below
          warehouse_name: d.warehouse_name || '',
          company: d.company || '',
          wt_warehouse_type: d.wt_warehouse_type || 'Slot',
          parent_warehouse: d.parent_warehouse || '',
          is_group: !!d.is_group,
          wt_row: d.wt_row || 0,
          wt_col: d.wt_col || 0,
          wt_row_gap: d.wt_row_gap || 0,
          uom_capacities: (d.uom_capacities||[]).map(r=>({uom:r.uom, capacity:r.capacity})),
          custom_wms_settings: d.custom_wms_settings || '', wt_render_mode: d.wt_render_mode || '', wt_bay_type: d.wt_bay_type || '', wt_max_weight_kg: d.wt_max_weight_kg || 0, wt_weight_limit_action: d.wt_weight_limit_action || 'Warn', wt_length: d.wt_length || 0, wt_breadth: d.wt_breadth || 0, wt_pos_x: d.wt_placed ? d.wt_pos_x : '', wt_pos_y: d.wt_placed ? d.wt_pos_y : '', wt_rotation: d.wt_rotation || '0',
        };
      } catch(e) {
        store.whFormError = 'Failed to load warehouse: '+e.message;
      } finally {
        store.whFormLoading = false;
      }
    } else if (presetParent) {
      // "+ Add level" from Configure Slot - creating a Level directly under a known Slot.
      store.whFormLoading = true;
      try {
        const parentDetail = await call('get_warehouse_detail', {warehouse: presetParent});
        store.whForm = {
          name: null, warehouse_name: '',
          company: parentDetail.company || store.whCompanies[0]?.name || '',
          wt_warehouse_type: 'Level', parent_warehouse: presetParent, is_group: false,
          wt_row: 0, wt_col: 0, wt_row_gap: 0, uom_capacities: [], ...FORM_EXTRAS,
        };
      } catch(e) {
        store.whFormError = 'Failed to load ' + l('Slot') + ': ' + e.message;
        store.whForm = {
          name: null, warehouse_name: '', company: store.whCompanies[0]?.name || '',
          wt_warehouse_type: 'Level', parent_warehouse: presetParent, is_group: false,
          wt_row: 0, wt_col: 0, wt_row_gap: 0, uom_capacities: [], ...FORM_EXTRAS,
        };
      } finally {
        store.whFormLoading = false;
      }
    } else {
      store.whForm = {
        name: null, warehouse_name: '',
        company: store.whCompanies[0]?.name || '',
        wt_warehouse_type: 'Slot', parent_warehouse: '', is_group: false,
        wt_row: 0, wt_col: 0, wt_row_gap: 0, uom_capacities: [], ...FORM_EXTRAS,
      };
    }
    await actions.refreshWhParentOptions();
  },

  closeWhForm() { store.whFormOpen = false; },

  async refreshWhParentOptions() {
    const t = store.whForm.wt_warehouse_type;
    try {
      store.whParentOptions = await call('get_parent_warehouse_options', {
        wt_warehouse_type: t, company: store.whForm.company || undefined,
      }) || [];
    } catch(e) {
      console.error('WT: parent options', e);
      store.whParentOptions = [];
    }
  },

  onWhTypeChange() {
    store.whForm.is_group = store.whForm.wt_warehouse_type !== 'Level';
    store.whForm.parent_warehouse = '';
    actions.refreshWhParentOptions();
  },

  async loadFormLists() {
    if (!store.whCompanies.length) {
      try { store.whCompanies = (await call('get_companies')) || []; } catch(e){ console.error('WT: companies', e); }
    }
    if (!store.whUomOptions.length) {
      try { store.whUomOptions = (await call('get_uom_list')) || []; } catch(e){ console.error('WT: uoms', e); }
    }
  },

  addWhUomRow() { store.whForm.uom_capacities.push({uom:'', capacity:0}); },
  removeWhUomRow(i) { store.whForm.uom_capacities.splice(i,1); },

  async saveWh() {
    if (!store.whForm.warehouse_name?.trim()) { store.whFormError = 'Warehouse Name is required.'; return; }
    if (!store.whForm.company) { store.whFormError = 'Company is required.'; return; }

    store.whFormSaving = true;
    store.whFormError = '';
    const payload = {
      warehouse_name: store.whForm.warehouse_name.trim(),
      company: store.whForm.company,
      wt_warehouse_type: store.whForm.wt_warehouse_type,
      parent_warehouse: store.whForm.parent_warehouse || null,
      is_group: store.whForm.is_group ? 1 : 0,
      wt_row: store.whForm.wt_row || 0,
      wt_col: store.whForm.wt_col || 0,
      wt_row_gap: store.whForm.wt_row_gap || 0,
      uom_capacities: (store.whForm.uom_capacities||[]).filter(r=>r.uom),
      custom_wms_settings: store.whForm.custom_wms_settings || null,
      wt_render_mode: store.whForm.wt_render_mode || null,
      wt_bay_type: store.whForm.wt_bay_type || null,
      wt_max_weight_kg: store.whForm.wt_max_weight_kg || 0,
      wt_weight_limit_action: store.whForm.wt_weight_limit_action || 'Warn',
      wt_length: store.whForm.wt_length || 0,
      wt_breadth: store.whForm.wt_breadth || 0,
      wt_pos_x: store.whForm.wt_pos_x === '' ? null : store.whForm.wt_pos_x,
      wt_pos_y: store.whForm.wt_pos_y === '' ? null : store.whForm.wt_pos_y,
      wt_rotation: store.whForm.wt_rotation || '0',
    };
    try {
      if (store.whFormMode === 'edit') {
        await call('update_warehouse', {warehouse: store.whForm.name, data: JSON.stringify(payload)});
        notify('Warehouse updated', 'green');
      } else {
        await call('create_warehouse', {data: JSON.stringify(payload)});
        notify('Warehouse created', 'green');
      }
      store.whFormOpen = false;
      if (store.whManageOpen) await actions.loadWhManageList();
      await actions.loadGroups();
      if (store.curGrp) await actions.selectGroup(store.curGrp);
      actions.refreshCfgFromSlots();
    } catch(e) {
      store.whFormError = e.message || 'Save failed.';
    } finally {
      store.whFormSaving = false;
    }
  },

  confirmDeleteWh(row) { store.whDeleteTarget = row; },
  cancelDeleteWh() { store.whDeleteTarget = null; },

  async deleteWh() {
    if (!store.whDeleteTarget) return;
    store.whDeleting = true;
    try {
      const res = await call('delete_warehouse', {warehouse: store.whDeleteTarget.name});
      notify(res.message || 'Warehouse deleted', res.disabled?'orange':'green');
      if (store.whFormOpen && store.whForm.name === store.whDeleteTarget.name) store.whFormOpen = false;
      store.whDeleteTarget = null;
      if (store.whManageOpen) await actions.loadWhManageList();
      await actions.loadGroups();
      if (store.curGrp) await actions.selectGroup(store.curGrp);
      actions.refreshCfgFromSlots();
    } catch(e) {
      notify('Delete failed: '+e.message, 'red');
    } finally {
      store.whDeleting = false;
    }
  },

  toggleTheme() {
    store.isDark=!store.isDark;
    const app=document.getElementById('wt-app');
    app.classList.toggle('dark',store.isDark);
    app.classList.toggle('light',!store.isDark);
    if (store.curView==='3d' && store.slots.length) redraw();
  },

  toggleSidebar() {
    store.sidebarOpen = !store.sidebarOpen;
  },

  setView(v) {
    if (v==='2d' && store.mapEdit) { notify('Save or cancel the layout first', 'orange'); return; }
    store.curView=v;
    const cw3d=document.getElementById('wt-cw');
    const v2d=document.getElementById('wt-view2d');
    const isMobile=window.innerWidth<=600;
    if(cw3d) cw3d.style.display=v==='3d'?'block':'none';
    if(v2d){
      v2d.style.display=v==='2d'?'block':'none';
      v2d.style.top=isMobile ? ((document.getElementById('wt-top')||{}).offsetHeight||80)+'px' : '';  // below the top bar, however tall it wraps
    }
    if (v==='3d' && (store.slots.length || store.mapMode)) redraw();
    engine._startAnimate();
  },

  async applySearch(q) {
    store.searchQuery=q?q.toLowerCase():'';
    store.searchHits=[]; store.found=null; store.foundAll=null; engine.lit={};
    if (q && q.length>=2) {
      try {
        const d = await call('search',{query:q});
        if (store.searchQuery !== q.toLowerCase()) return;  // a newer search superseded this one
        store.found = d;
        store.searchHits = [...d.items.flatMap(i=>i.places), ...d.others].filter(h=>h.warehouse);
      } catch(e){ console.error('WT: search', e); notify('Could not search: '+(e.message||e), 'red'); }
    }
    store.searchOpen = !!store.found;
    if (store.curView==='3d') redraw();
    // 2D re-renders reactively. A single hit on this floor: go straight to it.
    const here = store.searchHits.filter(h=>h.floor && h.floor===store.curGrp?.id);
    if (here.length===1 && store.searchHits.length===1 && !store.found.items.length) { store.searchOpen=false; actions.focusLevel(here[0].slot, here[0].warehouse); }
  },

  clearSearch() {
    store.searchQuery='';
    store.searchHits=[]; store.found=null; engine.lit={};
    store.searchOpen=false;
    if (store.curView==='3d') redraw();
  },

  // the whole story of an item, serial no or batch, beside the map
  openStory(code) {
    store.searchOpen=false; store.panelArgs={code};
    if (store.listOpen==='story') actions.loadPanel(); else actions.openList('story');
  },

  async goToHit(h) {
    store.searchOpen=false;
    if (h.view && h.view!==store.curView) actions.setView(h.view);
    if (!h.floor) { notify(`That location is not part of a 3D ${l('Floor')} layout`, 'orange'); return; }
    if (store.curGrp?.id !== h.floor) {
      const g = store.groups.find(x=>x.id===h.floor);
      if (!g) { notify(`That ${l('Floor')} is not available to you`, 'orange'); return; }
      await actions.selectGroup(g);
    }
    if (h.slot) actions.focusLevel(h.slot, h.warehouse);
  },

  focusLevel(slotWh, lvWh) {
    if (store.curView==='3d') {
      const d=Object.values(engine.meshMap).find(x=>x.slot.wh===slotWh&&x.lv.wh===lvWh);
      if (d) { engine.highlight(lvKey(d.slot,d.lv)); actions.openDP(d); }
    } else {
      actions.open2DModalLevel(slotWh, lvWh);
    }
  },

  async loadAllItems(wh) {
    try { store.imAllItems[wh] = (await call('get_level_items',{warehouse:wh})) || []; }
    catch(e){ notify('Failed to load items: '+e.message, 'red'); }
  },

  // Desk only: the dialog is a Frappe form dialog shared with the Warehouse form (public/js/wm_desk.js)
  splitArea(wh) {
    frappe.require('/assets/warehouse_management/js/wm_desk.js', ()=>window.wm.split_area(wh, ()=>actions.refreshCurrentFloor()));
  },

  async syncPutaway(slotWh) {
    try {
      const r = await call('sync_putaway_rules',{warehouse:slotWh});
      const skipped = (r.skipped||[]).length;
      notify(`Putaway rules: ${r.created} created, ${r.updated} updated`+(skipped?`, ${skipped} skipped (capacity below stock)`:''), skipped?'orange':'green');
    } catch(e){ notify('Putaway sync failed: '+e.message, 'red'); }
  },

  // Re-read the open floor in place (live refresh): keeps the selection, no spring animation.
  async refreshCurrentFloor() {
    if (!store.curGrp || store.loading || store.aisleMode || store.fpOpen || store.cfgOpen || store.whFormOpen) return;
    const keep = store.selKey;
    try {
      const g = store.curGrp;
      const [slots] = await Promise.all([call('get_slots',{group_warehouse:g.id}), actions.loadColors(g.id, g.ws)]);
      store.slots = slots || [];
      store.imAllItems = {};
      actions.loadExtras(g.id, g.ws, true);
      if (store.curView==='3d') {
        redraw(true);
        if (keep && engine.meshMap[keep]) {
          engine.highlight(keep);
          if (store.dpOpen) store.dpData = engine.meshMap[keep];
        }
      }
    } catch(e){ console.error('WT: refresh', e); }
  },

  // ── Move an item: drag it onto another level, or press Move and choose one. Both open the Move dialog. ──
  redraw() { redraw(); },
  editLayout() { const was=stackOn(); store.mapEdit=true; store.mapHover=null; if (was) redraw(); },
  canMoveFrom(slot) { return !!(store.canMove && !store.mapEdit && slot && prof(slot.ws).moves && !(slot.levels||[]).some(v=>v.shelf)); },  // not over an unsaved layout

  findLevel(wh) {
    for (const slot of store.slots) { const lv=slot.levels.find(x=>x.wh===wh); if (lv) return {slot, lv}; }
    return null;
  },

  // the level under the pointer: a row or a shape that names one, else a rack of the 3D view
  dropAt(x, y) {
    const el=document.elementFromPoint(x, y);
    if (!el) return {};
    const named=el.closest('[data-lv]');
    if (named) return {el:named, ...actions.findLevel(named.getAttribute('data-lv'))};
    const d=el.closest('#wt-cw') && engine.levelAt(x, y);
    return d ? {key:lvKey(d.slot,d.lv), slot:d.slot, lv:d.lv} : {};
  },

  // pointer events, so a mouse and a finger work the same. A row is dragged by mouse only: a finger scrolls it.
  dragItem(e, it, slot, lv) {
    const grip=e.target.closest('.wt-mv');
    actions._dragged=false;
    if (e.button || !actions.canMoveFrom(slot) || (!grip && e.pointerType!=='mouse')) return;
    const x0=e.clientX, y0=e.clientY;
    let mark=null;
    const unmark=()=>{ if (mark) mark.classList.remove('wt-drop'); mark=null; };
    const move=(ev)=>{
      if (ev.pointerId!==e.pointerId) return;
      if (!store.mvDrag) {
        if (Math.hypot(ev.clientX-x0, ev.clientY-y0)<6) return;  // still a click
        actions._dragged=true; store.imOpen=false; store.ttVisible=false;
        store.mvDrag={it, x:0, y:0, over:null};
      }
      const at=actions.dropAt(ev.clientX, ev.clientY);
      // its own level only takes it back from a tote
      const ok=at.lv && (at.lv.wh!==lv.wh || it.t), key=ok && at.key || null;
      if (key!==store.mvDrag.key) engine.markDrop(key);
      unmark(); if (ok && at.el) { mark=at.el; mark.classList.add('wt-drop'); }
      Object.assign(store.mvDrag, {x:ev.clientX, y:ev.clientY, key, over:ok ? {slot:at.slot, lv:at.lv} : null});
    };
    const end=(ev)=>{
      if (ev.type==='keydown' ? ev.key!=='Escape' : ev.pointerId!==e.pointerId) return;
      ['pointermove','pointerup','pointercancel'].forEach(t=>window.removeEventListener(t, t==='pointermove'?move:end));
      window.removeEventListener('keydown', end, true);
      setTimeout(()=>{ actions._dragged=false; }, 50);  // past the click that a drag back onto the button ends with
      unmark();
      const drag=store.mvDrag;
      store.mvDrag=null;
      if (!drag) return;
      if (ev.type==='keydown') ev.stopPropagation();  // Escape drops the item, not the panel
      engine.markDrop(null);
      if (ev.type==='pointerup' && drag.over) actions.openMove(it, slot, lv, drag.over.lv.wh);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', end);
    window.addEventListener('pointercancel', end);
    window.addEventListener('keydown', end, true);
  },

  clickMove(it, slot, lv) { if (!actions._dragged) actions.openMove(it, slot, lv, ''); },

  async openMove(it, slot, lv, target) {
    store.mv={it, slot, lv, target, qty:'', batch:'', serials:[], info:null, error:'', saving:false};
    if (it.tote) return;  // it goes as it is: nothing to choose
    const mv=store.mv;  // what is written to it once the answer is in; it may be closed by then
    try {
      const info=await apiCall('warehouse_management.api.move.get_movable', {item_code:it.c, level:lv.wh, tote:it.t||null});
      Object.assign(mv, {info, qty:info.has_batch_no ? '' : info.free});
    } catch(e) { mv.error=e.message||'Could not read the stock'; }
  },

  async doMove() {
    const mv=store.mv, serial=mv.info && mv.info.has_serial_no;
    mv.saving=true; mv.error='';
    const toast=store.toast;
    try {
      let done;
      if (mv.it.tote) {
        await apiCall('warehouse_management.api.move.move_tote', {tote:mv.it.tote, level:mv.lv.wh, target:mv.target});
        done=`Moved tote ${mv.it.tote} to ${shortWh(mv.target)}`;
      } else {
        const r=await apiCall('warehouse_management.api.move.move_item', {
          item_code:mv.it.c, level:mv.lv.wh, tote:mv.it.t||null, target:mv.target, qty:serial ? mv.serials.length : mv.qty,
          serial_no:serial ? mv.serials.join('\n') : null, batch_no:mv.batch||null,
        });
        done=`Moved ${fmt(r.qty)} ${mv.info.stock_uom} of ${mv.it.c} to ${shortWh(mv.target)} (${r.stock_entry})`;
      }
      store.mv=null; store.ttVisible=false;
      // a warning from the server stays on screen
      if (store.toast===toast) notify(done);
      await actions.refreshLevels([mv.lv.wh, mv.target]);
      if (store.listOpen==='tidy') actions.reloadExtras();
    } catch(e) { mv.error=e.message||'The move was not posted'; }
    finally { mv.saving=false; }
  },

  // read again what changed at these levels: the open floor, or on a map the floors they are on
  async refreshLevels(whs) {
    if (store.mapMode && store.mapData) {
      try {
        const floors=Object.keys(store.mapData.slots).filter(f=>store.mapData.slots[f].some(sl=>sl.levels.some(lv=>whs.includes(lv.wh))));
        const fresh=await Promise.all(floors.map(f=>call('get_slots',{group_warehouse:f})));
        floors.forEach((f,i)=>{ store.mapData.slots[f]=fresh[i]; });
        store.slots=Object.values(store.mapData.slots).flat();
        store.imAllItems={};
        if (store.curView==='3d') redraw(true);
      } catch(e){ console.error('WT: refresh', e); }
    } else await actions.refreshCurrentFloor();
    if (store.selKey && engine.meshMap[store.selKey]) engine.highlight(store.selKey);
    const now=store.dpOpen && store.dpData && actions.findLevel(store.dpData.lv.wh);
    if (now) store.dpData=now;
  },

  // Floor Plan
  async fpOpen(group, currentSlots) {
    if (!group) {
      notify('Select a warehouse group first', 'orange');
      return;
    }
    store.fpGroup=group;
    store.fpAllSlots=currentSlots||[];

    // 1) Build a fallback grid purely from actual slot positions (wh/row/col/row_gap).
    //    This is always correct for real slots, but has no memory of aisle markers,
    //    column spans, or custom row labels - those live only in the saved layout JSON.
    const byPos={};
    currentSlots.forEach(sl=>{
      const r=sl.row||0, c=sl.col||0;
      if(!byPos[r]) byPos[r]={};
      byPos[r][c]=sl;
    });
    const rowIdxs=Object.keys(byPos).map(Number).sort((a,b)=>a-b);
    let fallbackRows;
    if (rowIdxs.length){
      fallbackRows=rowIdxs.map(ri=>{
        const colIdxs=Object.keys(byPos[ri]).map(Number).sort((a,b)=>a-b);
        const firstSlot=byPos[ri][colIdxs[0]];
        return {
          label:`Row ${ri+1}`,
          cells:colIdxs.map(ci=>({wh:byPos[ri][ci].wh,span:1,aisle:false})),
          gap:parseFloat(firstSlot.row_gap)||0,
        };
      });
    } else {
      fallbackRows=[{label:'Row 1',cells:[{wh:'',span:1,aisle:false}],gap:0}];
    }
    store.fpRows=fallbackRows;
    store.fpSaveOk=false;
    store.fpOpen=true;

    // 2) Try to load the saved editor layout (aisle flags, spans, labels) and use it
    //    as-is, since it already encodes aisle cells at their correct grid position.
    //    Slots not present in the saved layout are intentionally left out - use
    //    "+ Add row" / "+ Cell" to place them explicitly.
    try {
      const saved = await call('get_floor_layout',{group_warehouse:group.id});
      if (saved && Array.isArray(saved) && saved.length) {
        const knownWh = new Set(currentSlots.map(sl=>sl.wh));
        const mergedRows = saved.map(row=>({
          label: row.label || 'Row',
          gap: parseFloat(row.gap)||0,
          cells: (row.cells||[]).map(cell=>{
            const wh = (!cell.aisle && cell.wh && knownWh.has(cell.wh)) ? cell.wh : '';
            return { wh, span: parseInt(cell.span)||1, aisle: !!cell.aisle };
          }),
        }));
        if (mergedRows.length) store.fpRows = mergedRows;
      }
    } catch(e){
      console.error('WT: failed to load saved floor layout, using slot positions only', e);
    }
  },

  fpClose() { store.fpOpen=false; clearTimeout(store._fpSaveOkTimer); store.fpSaveOk=false; },

  fpAddRow() {
    store.fpRows.push({label:`Row ${store.fpRows.length+1}`,cells:[{wh:'',span:1,aisle:false}],gap:0});
  },

  fpDelRow(ri) { store.fpRows.splice(ri,1); },
  fpAddCell(ri) { store.fpRows[ri].cells.push({wh:'',span:1,aisle:false}); },
  fpDelCell(ri,ci) { store.fpRows[ri].cells.splice(ci,1); },
  fpSetCellWh(ri,ci,val) { store.fpRows[ri].cells[ci].wh=val; },
  fpSetCellSpan(ri,ci,val) { store.fpRows[ri].cells[ci].span=parseInt(val)||1; },
  fpSetCellAisle(ri,ci,val) { store.fpRows[ri].cells[ci].aisle=val; if(val) store.fpRows[ri].cells[ci].wh=''; },
  fpSetRowLabel(ri,val) { store.fpRows[ri].label=val; },
  fpSetRowGap(ri,val) { store.fpRows[ri].gap=parseFloat(val)||0; },

  fpRowDragStart(ri, ev) {
    store.fpDragIdx = ri;
    if (ev?.dataTransfer) {
      ev.dataTransfer.effectAllowed = 'move';
      try { ev.dataTransfer.setData('text/plain', String(ri)); } catch(e){ /* some browsers refuse setData; the drag still works */ }
    }
  },
  fpRowDragOver(ri) {
    if (store.fpDragIdx === null || store.fpDragIdx === ri) return;
    store.fpDragOverIdx = ri;
  },
  fpRowDragLeave(ri) {
    if (store.fpDragOverIdx === ri) store.fpDragOverIdx = null;
  },
  fpRowDrop(ri) {
    const from = store.fpDragIdx;
    store.fpDragOverIdx = null;
    store.fpDragIdx = null;
    if (from === null || from === ri) return;
    const rows = store.fpRows;
    const [moved] = rows.splice(from, 1);
    rows.splice(ri, 0, moved);
  },
  fpRowDragEnd() {
    store.fpDragIdx = null;
    store.fpDragOverIdx = null;
  },

  async fpSave() {
    store.fpSaving=true;
    try {
      const saves=[];
      store.fpRows.forEach((row,ri)=>{
        row.cells.forEach((cell,ci)=>{
          if (cell.wh && !cell.aisle){
            saves.push(call('save_slot_position',{warehouse:cell.wh,row:ri,col:ci,row_gap:row.gap||0}));
          }
        });
      });
      // Persist the full editor grid (row labels, spans, aisle markers) separately -
      // aisle cells have no warehouse to save a position for, so without this the
      // "Aisle" checkbox state is lost the moment the editor is reopened.
      saves.push(call('save_floor_layout',{group_warehouse:store.fpGroup.id, layout:JSON.stringify(store.fpRows)}));
      await Promise.all(saves);
      store.fpSaveOk=true;
      clearTimeout(store._fpSaveOkTimer);
      store._fpSaveOkTimer=setTimeout(()=>{store.fpSaveOk=false;},3000);
      notify(L('Floor') + ' plan saved', 'green');
      await actions.selectGroup(store.fpGroup);
    } catch(e){
      notify('Save failed: '+e.message, 'red');
    } finally {
      store.fpSaving=false;
    }
  },
};

/* ─────────────────────────────────────────────────────────────
   COMPONENT: Sidebar
───────────────────────────────────────────────────────────── */
const TreeNode = defineComponent({
  name: 'TreeNode',
  props: { node: Object, depth: Number },
  setup(props) {
    const shown = computed(()=>{
      const f = store.treeFilter.trim().toLowerCase();
      if (!f) return true;
      const own = (props.node.label||'').toLowerCase().includes(f) || (props.node.id||'').toLowerCase().includes(f);
      const below = (id)=> (store.treeKids[id]||[]).some(k=>(k.label||'').toLowerCase().includes(f) || below(k.id));
      return own || below(props.node.id);
    });
    return { store, actions, shown };
  },
  template: `
    <div v-if="shown" class="wt-t">
      <div :class="['wt-t-row', store.treeSel===node.id?'act':'', node.type==='Floor'?'floor':'']"
        :style="{paddingLeft:(6+depth*13)+'px'}" :title="node.id" @click="actions.clickNode(node)">
        <span class="wt-t-tw" @click.stop="node.children && actions.toggleNode(node)">{{
          node.children ? (store.treeLoading[node.id] ? '…' : store.treeOpen[node.id] ? '▾' : '▸') : '·' }}</span>
        <span class="wt-t-name">{{node.label}}</span>
        <span class="wt-t-meta" v-if="depth===0 && store.treeCompanies>1">{{node.company}}</span>
        <span class="wt-t-meta" v-else-if="node.type==='Floor'">{{node.slot_count||0}} {{l('Slot', (node.slot_count||0)!==1, node.ws)}}</span>
        <span class="wt-t-meta" v-else-if="node.type">{{L(node.type, false, node.ws)}}</span>
        <span class="wt-t-meta" v-else-if="node.children">{{node.children}}</span>
      </div>
      <template v-if="store.treeOpen[node.id]">
        <TreeNode v-for="k in (store.treeKids[node.id]||[])" :key="k.id" :node="k" :depth="depth+1"/>
      </template>
    </div>
  `,
});

// the left pane's width: dragged from its right edge, remembered on this device
const SBW_KEY = 'wt3d_sidebar_width';
function setSidebarWidth(px) {
  const w = Math.max(240, Math.min(560, Math.round(px)));
  document.getElementById('wt-app')?.style.setProperty('--wt-sbw', w + 'px');
  return w;
}

const Sidebar = defineComponent({
  name: 'Sidebar',
  components: { TreeNode },
  setup() {
    const grip = ref(false);
    onMounted(()=>{
      let saved = 0;
      try { saved = parseInt(localStorage.getItem(SBW_KEY)) || 0; } catch(e) { /* private window */ }
      if (saved) setSidebarWidth(saved);
    });
    function startResize(e) {
      e.preventDefault();
      grip.value = true;
      const left = document.getElementById('wt-app').getBoundingClientRect().left;
      let w = 0;
      const move = (ev)=>{ w = setSidebarWidth((ev.touches ? ev.touches[0].clientX : ev.clientX) - left); };
      const up = ()=>{
        grip.value = false;
        window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up);
        window.removeEventListener('touchmove', move); window.removeEventListener('touchend', up);
        try { if (w) localStorage.setItem(SBW_KEY, w); } catch(err) { /* private window */ }
      };
      window.addEventListener('mousemove', move); window.addEventListener('mouseup', up);
      window.addEventListener('touchmove', move, {passive:false}); window.addEventListener('touchend', up);
    }
    // the Health Check of what is open, where its WMS Settings enable it
    const health = computed(()=>{
      const id = store.mapMode ? store.mapRoot : store.curGrp && store.curGrp.id;
      return id && prof(curWs()).health ? '/app/wms-health?warehouse='+encodeURIComponent(id) : null;
    });
    const has = computed(()=>openId() ? prof(curWs()) : {});
    return {PANELS,  store, actions, grip, startResize, health, has, openId };
  },
  template: `
    <div>
      <div id="wt-sb-overlay" :class="store.sidebarOpen?'show':''" @click="actions.toggleSidebar()"></div>
      <div id="wt-sb" :class="store.sidebarOpen?'mobile-open':''">
        <div id="wt-sb-grip" :class="grip?'on':''" @mousedown="startResize" @touchstart="startResize" title="Drag to resize"></div>
        <div class="wt-sb-brand">Warehouse Map</div>
        <div class="wt-t-filter"><input v-model="store.treeFilter" placeholder="Filter warehouses"></div>
        <div id="wt-sb-list">
          <TreeNode v-for="r in store.treeRoots" :key="r.id" :node="r" :depth="0"/>
          <div v-if="!store.treeRoots.length" class="wt-t-empty">No warehouses to show</div>
        </div>
        <div class="wt-sb-foot wt-sb-tools" v-if="health || has.problems || has.owners || has.wall || has.spots || has.bookings || has.tidy || has.bank || (has.panels||[]).length || has.trial || (has.reports||[]).length">
          <a v-if="health" class="wt-sb-btn" :href="health">✚ Health Check</a>
          <button v-if="has.problems" class="wt-sb-btn" @click="actions.openList('problems')">⚠ Open problems{{store.problems.length?' ('+store.problems.length+')':''}}</button>
          <button v-if="has.owners" class="wt-sb-btn" @click="actions.openList('owners')">👤 Zone owners</button>
          <button v-if="has.spots" class="wt-sb-btn" @click="actions.openList('spots')">✨ Find the best spot</button>
          <button v-if="has.bookings" class="wt-sb-btn" @click="actions.openList('bookings')">🎟 Booked levels{{store.bookings.length?' ('+store.bookings.length+')':''}}</button>
          <button v-if="has.tidy" class="wt-sb-btn" @click="actions.openList('tidy')">🧹 Tidy-up plan</button>
          <button v-for="p in has.panels||[]" :key="p" class="wt-sb-btn" @click="actions.openList(p)">{{PANELS[p].label}}</button>
          <a v-if="has.trial" class="wt-sb-btn" target="_blank" :href="'/app/layout-trial/new'+(store.curGrp && !store.mapMode ? '?floor='+encodeURIComponent(store.curGrp.id) : '')">🧪 Layout trial</a>
          <a v-for="r in has.reports||[]" :key="r" class="wt-sb-btn" :href="'/app/query-report/'+encodeURIComponent(r)+'?warehouse='+encodeURIComponent(openId())">📊 {{r}}</a>
          <a v-if="has.bank" class="wt-sb-btn" target="_blank" :href="'/api/method/warehouse_management.api.planning.get_bank_report?warehouse='+encodeURIComponent(openId())">🏦 Bank and insurance report</a>
          <a v-if="has.wall" class="wt-sb-btn" target="_blank" :href="'/warehouse-3d?wall='+encodeURIComponent(openId())">📺 Live wall screen</a>
        </div>
        <div class="wt-sb-foot" v-if="store.canEdit">
          <button class="wt-sb-btn"
            @click="actions.fpOpen(store.curGrp, store.slots)">⋹ Edit {{l('Floor')}} plan</button>
          <button class="wt-sb-btn" @click="actions.openCfg(null)">⚙ Configure {{l('Slot')}}</button>
          <button class="wt-sb-btn" @click="actions.openNewLayout()">＋ New {{l('Floor')}} with racks</button>
          <button class="wt-sb-btn" @click="actions.openWhManage()">🏬 Manage warehouses</button>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: TopBar
───────────────────────────────────────────────────────────── */
const MapPanel = defineComponent({
  name: 'MapPanel',
  setup() {
    const sel = computed(()=> store.mapSel ? actions.mapNode(store.mapSel) : null);
    const isSlot = computed(()=> !!(store.mapSel && store.mapSel.startsWith('slot:')));
    const dirty = computed(()=> Object.keys(store.mapDirty).length);
    const num = (v)=> v==null || v==='' ? '' : Math.round(parseFloat(v)*100)/100;
    const size = (v)=> parseFloat(v) ? num(v) : '';  // 0 is "auto": the map sizes it from what it holds
    return { store, actions, sel, isSlot, dirty, num, size };
  },
  template: `
    <div>
      <div v-if="store.mapHover && !store.mapEdit" id="wt-map-hover" :style="{left:(store.mapHover.x+14)+'px', top:(store.mapHover.y+10)+'px'}">
        {{store.mapHover.label}}<span>double-click to open</span>
      </div>
      <div v-if="store.mapMode && store.mapEdit" id="wt-map-panel">
        <div class="wt-mp-title">Edit layout <span v-if="dirty">· {{dirty}} changed</span></div>
        <div class="wt-mp-hint">Drag a block on the ground (half-metre steps), or type exact values. Positions are metres from the parent's top-left corner.</div>
        <template v-if="sel">
          <div class="wt-mp-name">{{sel.label}}</div>
          <div class="wt-mp-grid">
            <label>X (m)<input type="number" step="0.5" :value="num(sel.x)" @change="actions.mapField('x', $event.target.value)"></label>
            <label>Y (m)<input type="number" step="0.5" :value="num(sel.y)" @change="actions.mapField('y', $event.target.value)"></label>
            <template v-if="!isSlot">
              <label>Length (m)<input type="number" step="0.5" min="0" :value="size(sel.length)" placeholder="auto" @change="actions.mapField('length', $event.target.value)"></label>
              <label>Breadth (m)<input type="number" step="0.5" min="0" :value="size(sel.breadth)" placeholder="auto" @change="actions.mapField('breadth', $event.target.value)"></label>
              <label>Rotation<select :value="String(sel.rotation||'0')" @change="actions.mapField('rotation', $event.target.value)"><option value="0">0°</option><option value="90">90°</option></select></label>
            </template>
          </div>
        </template>
        <div v-else class="wt-mp-hint">Click a block to edit it.</div>
        <div class="wt-mp-btns">
          <button class="wt-mp-save" :disabled="!dirty" @click="actions.mapSave()">Save layout</button>
          <button class="wt-mp-cancel" @click="actions.mapCancel()">Cancel</button>
        </div>
      </div>
    </div>
  `,
});

const TopBar = defineComponent({
  name: 'TopBar',
  setup() {
    const hud = computed(()=>hudStats());
    const searchVal = ref('');
    let timer;
    function onSearch(e) {
      searchVal.value=e.target.value;
      clearTimeout(timer);
      timer=setTimeout(()=>actions.applySearch(e.target.value.trim()),300);
    }
    function clearSearch() {
      searchVal.value='';
      actions.clearSearch();
    }
    const again = () => { const q=searchVal.value.trim(); if (q && !store.searchOpen) actions.applySearch(q); };  // the stock may have moved
    const canStory = () => (prof(curWs()).panels||[]).includes('story');
    const placesOf = it => store.found.items.length<4 || store.foundAll===it.code ? it.places : it.places.slice(0,3);
    const whereIs = h => [h.floor_name, ...(h.zone_path||[]), h.slot_label, shortWh(h.warehouse), h.tote ? '🧺 '+h.tote : ''].filter((x,i,a)=>x && a.indexOf(x)===i).join(' › ');
    // the standalone page (/warehouse-3d, opened from the apps screen) has no desk navbar: offer the way back
    return { canStack, stackOn, store, hud, searchVal, onSearch, clearSearch, again, canStory, placesOf, whereIs, actions, fmtK, fmt, shortWh, inDesk: !!window.frappe };
  },
  template: `
    <div id="wt-top">
      <a v-if="!inDesk" id="wt-desk-link" href="/app" title="Back to the desk">← Desk</a>
      <button id="wt-mob-menu" @click="actions.toggleSidebar()" aria-label="Menu">☰</button>
      <div id="wt-switcher">
        <div class="wt-sw-group">
          <button :class="['wt-sw-btn', store.curView==='3d'?'act':'']" @click="actions.setView('3d')">⬡ 3D</button>
          <button :class="['wt-sw-btn', store.curView==='2d'?'act':'']" @click="actions.setView('2d')">⊞ 2D</button>
        </div>
        <button class="wt-theme-btn" @click="actions.toggleTheme()">{{store.isDark?'🌙':'☀️'}}</button>
        <button v-if="store.curView==='3d' && !store.mapEdit && canStack().length" :class="['wt-sw-btn', 'wt-stack-btn', stackOn()?'on':'']" :aria-pressed="stackOn()"
          @click="store.stack=!stackOn(); actions.redraw()" title="Show the floors of a building one above the other">🏢 Stacked {{l('Floor', 1)}}</button>
        <button v-if="store.mapMode && store.canEdit && !store.mapEdit && store.curView==='3d'" class="wt-sw-btn wt-map-edit-btn"
          @click="actions.editLayout()" title="Drag areas and bays to where they stand">✎ Edit layout</button>
        <button v-if="store.curView==='3d' && !store.aisleMode && !store.mapMode"
          class="wt-sw-btn" style="background:rgba(99,102,241,.2);color:#a5b4fc;border:1px solid rgba(99,102,241,.4);border-radius:6px;height:26px;padding:0 10px"
          @click="actions.enterAisleView()" title="Enter aisle walk-through view">
          👁 Aisle View
        </button>
        <button v-if="store.aisleMode" id="wt-exit-aisle" @click="actions.exitAisleView()">✕ Exit Aisle</button>
      </div>
      <div id="wt-search-wrap">
        <span id="wt-search-ico">🔍</span>
        <input id="wt-search" type="text" placeholder="Search item, serial or batch…" autocomplete="off"
          :value="searchVal" @input="onSearch" @focus="again"/>
        <button v-if="searchVal" id="wt-search-clear" @click="clearSearch">✕</button>
        <div v-if="store.searchOpen" id="wt-hits">
          <div v-for="it in store.found.items" :key="it.code" class="wt-found">
            <div class="wt-found-hd"><div><b>{{it.name}}</b><span v-if="it.name!==it.code" class="wt-hit-where">{{it.code}}</span></div>
              <button v-if="canStory()" class="wt-pb-fix" @click="actions.openStory(it.code)">Where did it go?</button></div>
            <div class="wt-found-sum"><b>{{fmt(it.total)}} {{it.uom}}</b> in stock<template v-if="it.places.length">, <b>{{fmt(it.free)}}</b> free</template></div>
            <button v-for="(h,i) in placesOf(it)" :key="i" class="wt-place" :disabled="!h.floor" @click="actions.goToHit(h)">
              <b :class="h.qty<0?'neg':''">{{fmt(h.qty)}}</b><span>{{whereIs(h)}}<i v-if="h.note"> {{h.note}}</i></span></button>
            <button v-if="placesOf(it).length<it.places.length" class="wt-pb-fix" @click="store.foundAll=it.code">Show all {{it.places.length}} places</button>
          </div>
          <div v-for="(h,i) in store.found.others" :key="'o'+i" class="wt-found">
            <div class="wt-found-hd"><div><span class="wt-hit-kind">{{h.kind}}</span> <b>{{h.ref}}</b><span v-if="h.item" class="wt-hit-where">{{h.item}}</span></div>
              <button v-if="canStory() && ['Serial No','Batch'].includes(h.kind)" class="wt-pb-fix" @click="actions.openStory(h.ref)">Where did it go?</button></div>
            <button v-if="h.warehouse" class="wt-place" :disabled="!h.floor" @click="actions.goToHit(h)"><b v-if="h.kind==='Batch'">{{fmt(h.qty)}}</b><span>{{whereIs(h)}}</span></button>
            <div v-else class="wt-found-sum">Not in stock now</div>
          </div>
          <div v-if="store.found.more" class="wt-hit-more">Only the first {{store.found.items.length}} items are shown. Type more of the name or code.</div>
          <div v-if="!store.found.items.length && !store.found.others.length" class="wt-hit-more">Nothing found for “{{store.searchQuery}}”.</div>
        </div>
      </div>
      <div id="wt-search-tag" :class="store.searchQuery?'on':''">
        <span>{{store.searchQuery}}</span>
        <span id="wt-search-tag-x" @click="clearSearch">✕</span>
      </div>
      <div class="wt-pills">
        <div class="wt-pill"><div class="wt-pv">{{hud.total}}</div><div class="wt-pl">{{L('Level', 1)}}</div></div>
        <div class="wt-pill occ"><div class="wt-pv">{{hud.occ}}</div><div class="wt-pl">Active</div></div>
        <div class="wt-pill free"><div class="wt-pv">{{hud.free}}</div><div class="wt-pl">Empty</div></div>
        <div class="wt-pill qty" :title="hud.qtyTitle"><div class="wt-pv">{{hud.qty}}</div><div class="wt-pl">Stock</div></div>
        <div v-if="store.mapLoading" class="wt-pill load" :title="'Loading the racks a page at a time'"><div class="wt-pv">{{store.mapLoading.done}}/{{store.mapLoading.total}}</div><div class="wt-pl">{{L('Floor', 1)}}…</div></div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: BottomBar (3D only)
───────────────────────────────────────────────────────────── */
// what the colours mean, and the switch between the views WMS Settings offers here
const ColorBy = defineComponent({
  name: 'ColorBy',
  setup(){ return {store, actions, views: computed(()=>[...(prof(curWs()).views || []), ...(store.glow && store.colorBy===store.glow.name ? [store.glow.name] : [])])}; },
  template: `
    <label v-if="views.length" class="wt-colorby">Colour by
      <select :value="store.colorBy" @change="actions.setColorBy($event.target.value)">
        <option v-for="v in ['Fill', ...views]" :key="v" :value="v">{{v}}</option>
      </select>
    </label>`,
});

// today's sales over the map; the shelves that just sold light up
const Live = defineComponent({
  name: 'Live',
  setup(){
    const at=computed(()=>!store.wall && openId() && prof(curWs()).live ? openId() : null);
    let t;
    async function look() {
      const id=at.value; if (!id || document.hidden || !appVisible()) return;
      try {
        const was=store.live && store.live.id===id ? store.live : null;
        const d=await apiCall('warehouse_management.api.shop.get_live', {warehouse:id, since:was && was.now});
        if (at.value!==id) return;
        store.live={...d, id, moves:[...d.moves, ...(was ? was.moves : [])].slice(0, 5)};
        if (!d.moves.length) return;
        if (was) await (store.mapMode ? actions.refreshMap() : actions.refreshCurrentFloor());
        engine.light(d.moves.flatMap(m=>m.levels));
      } catch(e) { console.error('WT: live sales', e); }
    }
    watch(at, ()=>{ store.live=null; look(); }, {immediate:true});
    onMounted(()=>{ t=setInterval(look, 10000); });
    onUnmounted(()=>clearInterval(t));
    return {store, at, fmt};
  },
  template: `
    <div v-if="at && store.live && store.curView==='3d' && !store.mapEdit" id="wt-live" role="status">
      <span class="wt-live-dot"></span><b>Live</b>
      <span v-if="store.live.amount" class="wt-live-n">{{store.live.amount}}</span>
      <span class="wt-live-n">{{fmt(store.live.count)}} sold today</span>
      <span v-if="store.live.moves.length" :key="store.live.moves[0].at" class="wt-live-last">{{store.live.moves[0].label}}: {{store.live.moves[0].text}}</span>
    </div>`,
});

const BottomBar = defineComponent({
  name: 'BottomBar',
  components: {ColorBy},
  setup(){ return {store, legendItems}; },
  template: `
    <div id="wt-bot" v-if="store.curView==='3d'">
      <div id="wt-hint">Left drag · orbit &nbsp;|&nbsp; Right drag · pan &nbsp;|&nbsp; Scroll · zoom<br>Click · highlight &amp; side panel &nbsp;|&nbsp; Double click · full stock details</div>
      <div id="wt-legend">
        <ColorBy/>
        <span v-for="x in legendItems()" :key="x.label" class="wt-li"><span class="wt-lb" :style="{background:x.color}"></span>{{x.label}}</span>
        <span class="wt-li"><span class="wt-lb" style="background:var(--wt-card);border:1px solid var(--wt-text3)"></span>Empty</span>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: Tooltip
───────────────────────────────────────────────────────────── */
const Tooltip = defineComponent({
  name: 'Tooltip',
  setup(){
    return { store, UCH, fmt, lvFill, fillText, zoneLabel, lvNote };
  },
  computed:{
    uoms(){ return this.store.ttData?.lv?.uoms||[]; },
    lp(){ return this.store.ttData?lvFill(this.store.ttData.lv):0; },
    bar(){ return Math.min(this.lp==null?0:this.lp,100); },
    clr(){ const hs=(this.uoms).some(u=>u.qty>0); return hs?fillHex(this.store.ttData.lv):'rgba(255,255,255,.2)'; },
  },
  template: `
    <div id="wt-tt" v-if="store.ttVisible"
      :style="{left:store.ttX+'px', top:store.ttY+'px', display:'block'}">
      <div id="wt-tt-title" v-if="store.ttData">
        {{zoneLabel(store.ttData.slot)}}{{store.ttData.slot.label}} · {{store.ttData.lv.label}} · {{fillText(store.ttData.lv)}}
        <div v-if="lvNote(store.ttData.lv)">{{store.colorBy}}: {{lvNote(store.ttData.lv)}}</div>
      </div>
      <div v-if="uoms.length">
        <div v-for="(u,i) in uoms" :key="i" class="wt-tt-row">
          <span class="wt-tt-dot" :style="{background:UCH[i]}"></span>
          <span class="wt-tt-lbl">{{u.u}}</span>
          <span class="wt-tt-val" :style="{color:UCH[i]}">{{fmt(u.qty)}}/{{u.cap>0?fmt(u.cap):'∞'}}</span>
        </div>
      </div>
      <div v-else style="font-size:9px;color:var(--wt-text3);margin-top:2px">Empty {{l('Level')}}</div>
      <div v-if="store.ttData && store.ttData.lv.max_kg>0" class="wt-tt-row">
        <span class="wt-tt-dot" style="background:#94a3b8"></span>
        <span class="wt-tt-lbl">Weight</span>
        <span class="wt-tt-val">{{fmt(store.ttData.lv.kg)}}{{store.ttData.lv.kg_partial?'+':''}}/{{fmt(store.ttData.lv.max_kg)}} kg</span>
      </div>
      <div v-if="store.ttData && store.ttData.lv.bay_type" style="font-size:9px;color:var(--wt-text2);margin-top:2px">Bay type: {{store.ttData.lv.bay_type}}</div>
      <div class="wt-tt-bar"><div class="wt-tt-fill" :style="{width:bar+'%',background:clr}"></div></div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: DetailPanel (right slide-in panel)
───────────────────────────────────────────────────────────── */
// open problems, each with its photos and a Fixed button
const Problems = defineComponent({
  name: 'Problems',
  props: ['rows', 'where'],  // where: name the place too (the list over the map)
  setup(){ return {store, actions, day:(d)=>new Date(d+'T00:00').toLocaleDateString(undefined, {day:'numeric', month:'short'})}; },
  template: `
    <div v-for="p in rows" :key="p.name" :class="['wt-pb', p.overdue?'late':'']">
      <div><b>⚠ {{p.type}}</b><a class="wt-pb-open" :href="'/app/warehouse-problem/'+encodeURIComponent(p.name)" target="_blank" :aria-label="'Open '+p.name">↗</a></div>
      <button v-if="where" class="wt-pb-where" @click="actions.goToHit({floor:p.floor, slot:p.slot, warehouse:p.location})">{{p.label}}</button>
      <div v-if="p.description">{{p.description}}</div>
      <div class="wt-pb-meta">{{p.assigned_to || 'Nobody assigned'}}<span v-if="p.due"> · {{p.overdue?'overdue since':'by'}} {{day(p.due)}}</span></div>
      <div v-if="p.photos.length" class="wt-pb-photos">
        <a v-for="(u,i) in p.photos" :key="i" :href="u" target="_blank"><img :src="u" :alt="p.type+', photo '+(i+1)" loading="lazy"></a>
      </div>
      <button v-if="store.canReport" class="wt-pb-fix" @click="actions.fixProblem(p)">✓ Fixed</button>
    </div>`,
});

// the list over the map: every open problem, or every area with its person
const ListPanel = defineComponent({
  name: 'ListPanel',
  components: {Problems},
  setup(){
    // the colours and the walk belong to their list: they go when it closes
    watch(()=>store.listOpen, (now, was)=>{ if (PANELS[was] && store.glow && store.glow.name===LISTS[was]) actions.setColorBy('Fill'); });
    const dayBack=n=>{ const d=new Date(); d.setDate(d.getDate()-n); return n ? d.toLocaleDateString(undefined, {weekday:'short', day:'numeric', month:'short', year:'numeric'}) : 'Today'; };
    const ask=reactive({});
    watch(()=>store.panelArgs, a=>{ if (a.code) ask.code=a.code; });
    return {store, actions, LISTS, PANELS, ask, back: ref(0), dayBack, fmt, shortWh, prof, curWs, day:(d)=>new Date(d.replace(' ','T')).toLocaleString(undefined, {day:'numeric', month:'short', hour:'2-digit', minute:'2-digit'})};
  },
  template: `
    <div v-if="store.listOpen" id="wt-list" role="dialog" :aria-label="LISTS[store.listOpen]">
      <div class="wt-list-hd"><b>{{LISTS[store.listOpen]}}</b>
        <button @click="store.listOpen=null" aria-label="Close">✕</button></div>
      <template v-if="store.listOpen==='problems'">
        <Problems :rows="store.problems" where="1"/>
        <div v-if="!store.problems.length" class="wt-pb-meta">Nothing is reported here.</div>
        <button v-if="store.canReport" class="wt-cfg-btn" @click="actions.reportProblem(store.mapMode?store.mapRoot:store.curGrp.id)">⚠ Report a problem</button>
      </template>
      <template v-else-if="store.listOpen==='spots'">
        <form class="wt-list-f" @submit.prevent="actions.findSpots()">
          <label>Item code<input v-model="store.spot.item" required autocomplete="off"></label>
          <label>Quantity<input type="number" step="any" min="0" inputmode="decimal" v-model="store.spot.qty" required></label>
          <button class="wt-cfg-btn" :disabled="store.spot.busy">{{store.spot.busy?'Looking…':'Light up the best spots'}}</button>
        </form>
        <button v-for="(r,i) in store.spot.rows||[]" :key="r.warehouse" class="wt-own" @click="actions.goToHit(r)"><b>{{i+1}}. {{shortWh(r.warehouse)}}</b><span class="wt-pb-meta">{{r.text}}</span></button>
        <div v-if="store.spot.rows && !store.spot.rows.length" class="wt-pb-meta">No {{l('Level')}} here has room for it.</div>
      </template>
      <template v-else-if="store.listOpen==='bookings'">
        <form v-if="store.bookLv" class="wt-list-f" @submit.prevent="actions.doBook()">
          <b>Book {{shortWh(store.bookLv.wh)}}</b>
          <label>For<input v-model="store.bookFor" placeholder="A delivery, an order or a supplier" required></label>
          <label>Hours<input type="number" min="0" step="any" v-model="store.bookHours" placeholder="As in WMS Settings"></label>
          <button class="wt-cfg-btn">Book it</button>
        </form>
        <div v-for="b in store.bookings" :key="b.name" class="wt-own">
          <b>{{b.booked_for || b.item_code || 'Booked'}}</b>
          <button class="wt-pb-where" @click="actions.goToHit({floor:b.floor, slot:b.slot, warehouse:b.location})">{{shortWh(b.location)}}</button>
          <span class="wt-pb-meta">until {{day(b.until)}} · {{b.by}}</span>
          <div v-if="store.canBook"><button class="wt-pb-fix" @click="actions.endBooking(b, true)">✓ Arrived</button> <button class="wt-pb-fix" @click="actions.endBooking(b)">Release</button></div>
        </div>
        <div v-if="!store.bookings.length" class="wt-pb-meta">Nothing is booked. Click a {{l('Level')}} on the map, then Book.</div>
      </template>
      <template v-else-if="PANELS[store.listOpen]">
        <form v-if="PANELS[store.listOpen].ask" class="wt-list-f" @submit.prevent="actions.loadPanel({...ask})">
          <label v-for="[f, label, more] in PANELS[store.listOpen].ask" :key="f">{{label}}<input v-model="ask[f]" v-bind="more" autocomplete="off"></label>
          <button class="wt-cfg-btn" :disabled="store.panelBusy">{{store.panelBusy?'Looking…':'Show'}}</button>
        </form>
        <label v-if="PANELS[store.listOpen].slide" class="wt-list-f">{{dayBack(back)}}
          <input type="range" dir="rtl" min="0" :max="prof(curWs()).replay_days" v-model.number="back" :aria-label="'Days back'" @change="actions.loadPanel({[PANELS[store.listOpen].slide]:back})"></label>
        <template v-if="store.panel && store.panel.key===store.listOpen">
          <button v-if="Object.keys(store.panelArgs).length && !PANELS[store.listOpen].ask && !PANELS[store.listOpen].slide" class="wt-pb-fix" @click="actions.loadPanel({})">‹ Back</button>
          <p v-if="store.panel.note" class="wt-pb-meta">{{store.panel.note}}</p>
          <div v-for="(r,i) in store.panel.rows" :key="i" class="wt-own">
            <b>{{r.title}}</b><span v-if="r.text" class="wt-pb-meta">{{r.text}}</span>
            <table v-if="r.grid" class="wt-sizes"><thead><tr><th></th><th v-for="c in r.grid.cols" :key="c">{{c}}</th></tr></thead>
              <tbody><tr v-for="ln in r.grid.lines" :key="ln.label"><th>{{ln.label}}</th>
                <td v-for="c in r.grid.cols" :key="c"><button v-if="ln.cells[c]" :class="ln.cells[c].shelf ? '' : ln.cells[c].behind ? 'gone' : 'out'" @click="actions.goToHit(ln.cells[c])"
                  :aria-label="ln.label+' '+c+': '+fmt(ln.cells[c].shelf)+' on the shelf, '+fmt(ln.cells[c].behind)+' behind'">{{fmt(ln.cells[c].shelf)}}<i>/{{fmt(ln.cells[c].behind)}}</i></button></td></tr></tbody></table>
            <span v-if="r.bad" class="wt-own-bad"><i>Needs attention</i></span>
            <div><button v-if="r.warehouse" class="wt-pb-fix" @click="actions.goToHit(r)">Show</button>
              <button v-if="r.args" class="wt-pb-fix" @click="actions.loadPanel(r.args)">Open</button>
              <button v-if="r.do" class="wt-pb-fix" @click="actions.doRow(r.do)">{{r.do.label}}</button>
              <button v-if="r.move && store.canMove && prof(curWs()).moves" class="wt-pb-fix" @click="actions.tidyMove({...r.move, source:r.warehouse, floor:r.floor, slot:r.slot})">{{store.panel.act||'Move'}}</button>
              <a v-if="r.link" class="wt-pb-fix" target="_blank" :href="r.link">Open</a></div>
          </div>
          <div v-if="!store.panel.rows.length" class="wt-pb-meta">{{store.panel.none}}</div>
          <a v-if="store.panel.new" class="wt-cfg-btn" target="_blank" :href="'/app/'+store.panel.new.toLowerCase().replaceAll(' ','-')+'/new'">+ {{store.panel.new}}</a>
        </template>
      </template>
      <template v-else-if="store.listOpen==='tidy' && store.tidy">
        <p v-if="store.tidy.moves.length" class="wt-pb-meta">{{store.tidy.moves.length}} move{{store.tidy.moves.length>1?'s':''}}, and you get {{store.tidy.freed.length}} empty {{l('Level', store.tidy.freed.length!==1)}} back.</p>
        <div v-else class="wt-pb-meta">Nothing to tidy: no half-used {{l('Level')}} fits into another.</div>
        <div v-for="(m,i) in store.tidy.moves" :key="i" class="wt-own">
          <b>{{fmt(m.qty)}} {{m.uom}} {{m.item_name}}</b><span>{{shortWh(m.source)}} → {{shortWh(m.target)}}</span>
          <div><button class="wt-pb-fix" @click="actions.goToHit({floor:m.floor, slot:m.slot, warehouse:m.source})">Show</button> <button v-if="store.canMove && prof(curWs()).moves" class="wt-pb-fix" @click="actions.tidyMove(m)">Move</button></div>
        </div>
      </template>
      <template v-else-if="store.listOpen==='owners' && store.owners">
        <component :is="a.warehouse?'button':'div'" v-for="a in store.owners.areas" :key="a.warehouse||''" :class="['wt-own', a.warehouse?'':'none']" @click="a.warehouse && actions.openArea(a)">
          <b>{{a.label || 'No one is responsible'}}</b><span v-if="a.person">👤 {{a.person}}</span>
          <span class="wt-pb-meta">{{a.levels}} {{l('Level', a.levels!==1)}}<template v-if="a.used!=null"> · {{Math.round(a.used/a.levels*100)}}% in use</template></span>
          <span v-if="a.uncounted || a.overfull || a.problems" class="wt-own-bad">
            <i v-if="a.problems">⚠ {{a.problems}} open problem{{a.problems>1?'s':''}}</i>
            <i v-if="a.overfull">{{a.overfull}} overfull</i>
            <i v-if="a.uncounted">{{a.uncounted}} not counted in time</i></span>
          <span v-else-if="a.warehouse && (a.uncounted!=null || a.overfull!=null || a.problems!=null)" class="wt-own-ok">✓ Nothing to do</span>
        </component>
      </template>
      <div v-else class="wt-pb-meta">Loading…</div>
    </div>`,
});

// the live wall screen's own bars; the map behind it is the ordinary 3D view
const Wall = defineComponent({
  name: 'Wall',
  setup(){
    const now=ref(new Date());
    onMounted(()=>setInterval(()=>{ now.value=new Date(); }, 1000));
    const ICON={problem:'⚠', overfull:'▲', expiry:'⏳', refill:'⇪'};
    return {store, now, ICON, hud:computed(hudStats), time:(d)=>new Date(d).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}),
      at:(s)=>s.slice(11, 16), full:()=>document.documentElement.requestFullscreen().catch(()=>0)};
  },
  template: `
    <div id="wt-wall">
      <div class="wt-wall-top">
        <h1>{{store.wall.title}}</h1>
        <div class="wt-wall-n"><b>{{hud.occ}}/{{hud.total}}</b>{{L('Level', 1)}} in use</div>
        <div class="wt-wall-n"><b>{{store.wall.moves_today}}</b>Moves today</div>
        <div v-if="store.wall.sales" class="wt-wall-n"><b>{{store.wall.sales.amount || store.wall.sales.count}}</b>Sold today</div>
        <div v-if="store.wall.picks && store.wall.picks.lists" class="wt-wall-n"><b>{{store.wall.picks.done}}/{{store.wall.picks.lines}}</b>Lines picked · {{store.wall.picks.lists}} open pick{{store.wall.picks.lists>1?'s':''}}</div>
        <div class="wt-wall-clock">{{time(now)}}</div>
        <button @click="full()" title="Full screen" aria-label="Full screen">⛶</button>
        <a href="/warehouse-3d" title="Close the wall screen" aria-label="Close the wall screen">✕</a>
      </div>
      <div class="wt-wall-side">
        <div v-if="store.wall.error" class="wt-wall-al overfull">{{store.wall.error}}</div>
        <template v-if="store.wall.alerts.length"><h2>Needs attention</h2>
          <div v-for="(a,i) in store.wall.alerts.slice(0, 7)" :key="i" :class="['wt-wall-al', a.kind]">
            <b>{{ICON[a.kind]}} {{a.title}}</b><span>{{a.label}}<template v-if="a.text"> · {{a.text}}</template></span></div>
          <div v-if="store.wall.alerts.length>7" class="wt-wall-mv">and {{store.wall.alerts.length-7}} more</div></template>
        <template v-if="store.wall.moves.length"><h2>Just moved</h2>
          <div v-for="(m,i) in store.wall.moves" :key="m.at+i" class="wt-wall-mv"><i>{{at(m.at)}}</i> <b>{{m.label}}</b> {{m.text}}</div></template>
      </div>
      <div v-if="store.wall.floors.length>1" class="wt-wall-dots"><i v-for="(f,i) in store.wall.floors" :key="f.id" :class="i===store.wall.at?'on':''"></i></div>
    </div>`,
});

const DetailPanel = defineComponent({
  name: 'DetailPanel',
  components: {Problems},
  setup(){
    return { pinsAt, ownerOf, prof, store, UCH, fmt, fillHex, fmtK, lvFill, lvKey, actions, lvNote, fillText, zoneLabel, lvHasStock, toteIt, inDesk: !!window.frappe };
  },
  computed:{
    d(){ return this.store.dpData; },
    lp(){ return this.d?lvFill(this.d.lv):0; },
    hs(){ return this.d?(this.d.lv.uoms||[]).some(u=>u.qty>0):false; },
    moves(){ return !!this.d && actions.canMoveFrom(this.d.slot); },
  },
  template: `
    <div id="wt-dp" :class="store.dpOpen?'open':''">
      <button id="wt-dp-x" @click="actions.closeDP()">✕</button>
      <template v-if="d">
        <div class="wt-dp-title">{{d.slot.label}} — {{d.lv.label}}</div>
        <div class="wt-dp-sub">{{zoneLabel(d.slot)}}{{d.lv.wh}} · {{fillText(d.lv)}}<span v-if="d.lv.bay_type"> · {{d.lv.bay_type}} bay</span><span v-if="d.lv.area"> · area {{fmt(d.lv.area)}}</span></div>
        <div v-if="lvNote(d.lv)" class="wt-dp-sub">{{store.colorBy}}: <b>{{lvNote(d.lv)}}</b></div>
        <div v-if="d.lv.shelf" class="wt-dp-sub">Worked out from till sales. {{d.lv.shelf.checked ? 'Last checked '+new Date(d.lv.shelf.checked.replace(' ','T')).toLocaleString(undefined, {day:'numeric', month:'short', hour:'2-digit', minute:'2-digit'}) : 'Not checked yet'}}</div>
        <div v-if="ownerOf(d.lv)" class="wt-dp-sub">👤 Responsible: <b>{{ownerOf(d.lv).person}}</b></div>
        <div v-for="b in store.bookings.filter(b=>b.location===d.lv.wh)" :key="b.name" class="wt-dp-sub">🎟 Booked for <b>{{b.booked_for || b.item_code}}</b></div>
        <Problems :rows="pinsAt(d.lv.wh, d.slot.wh)"/>
        <template v-if="d.lv.totes?.length">
          <div v-if="!moves" class="wt-dp-sub">🧺 {{d.lv.totes.length}} tote{{d.lv.totes.length>1?'s':''}}: {{d.lv.totes.join(', ')}}</div>
          <div v-else v-for="t in d.lv.totes" :key="t" class="wt-dp-item grab" @pointerdown="actions.dragItem($event, toteIt(t), d.slot, d.lv)">
            <div><div class="wt-dp-icode">🧺 {{t}}</div><div class="wt-dp-imeta">Tote, with everything in it</div></div>
            <button class="wt-mv" :aria-label="'Move tote '+t" title="Drag onto another level, or click to choose one" @click="actions.clickMove(toteIt(t), d.slot, d.lv)">Move</button>
          </div>
        </template>
        <div v-if="d.lv.badges?.length" class="wt-dp-sub"><span v-for="b in d.lv.badges" :key="b.label" :class="['wt-badge', b.color]" style="margin:0 4px 0 0">{{b.label}}</span></div>
        <template v-if="(d.slot.details||[]).length || (d.lv.details||[]).length">
          <span class="wt-dp-sec">Details</span>
          <div v-for="(x,xi) in [...(d.slot.details||[]), ...(d.lv.details||[])]" :key="xi" class="wt-dp-sub">{{x.label}}: <b>{{x.value}}</b></div>
        </template>

        <span class="wt-dp-sec">UOM fill</span>
        <div v-if="!d.lv.uoms?.length" style="font-size:10px;color:rgba(255,255,255,.3);margin-bottom:8px">No UOMs configured</div>
        <div v-for="(u,ui) in (d.lv.uoms||[])" :key="ui" class="wt-urow" style="margin-bottom:6px">
          <div class="wt-ulbl">{{u.u}}</div>
          <div class="wt-utrack"><div class="wt-ufill" :style="{width:(u.cap>0?Math.min(100,Math.round(u.qty/u.cap*100)):100)+'%',background:UCH[ui]}"></div></div>
          <div class="wt-uval">{{fmt(u.qty)}}/<input v-if="store.canEdit && !d.lv.shelf" class="wt-ucap-inp" type="number" :value="u.cap" min="0"
            @change="actions.updateCap(d.slot.wh, d.lv.wh, ui, $event.target.value)"/><span v-else>{{u.cap>0?fmt(u.cap):'∞'}}</span></div>
        </div>

        <template v-if="d.lv.max_kg>0 || d.lv.kg>0">
          <span class="wt-dp-sec">Weight</span>
          <div class="wt-urow" style="margin-bottom:6px">
            <div class="wt-ulbl">kg</div>
            <div class="wt-utrack"><div class="wt-ufill" :style="{width:(d.lv.max_kg>0?Math.min(100,Math.round(d.lv.kg/d.lv.max_kg*100)):100)+'%',background:d.lv.max_kg>0&&d.lv.kg>d.lv.max_kg?'#b91c1c':'#94a3b8'}"></div></div>
            <div class="wt-uval">{{fmt(d.lv.kg)}}{{d.lv.kg_partial?'+':''}}/{{d.lv.max_kg>0?fmt(d.lv.max_kg):'∞'}}</div>
          </div>
          <div v-if="d.lv.kg_partial" style="font-size:9px;color:var(--wt-text3);margin-bottom:6px">Some items here have no weight set</div>
        </template>

        <div class="wt-divider"></div>
        <template v-if="d.lv.serials?.length">
          <span class="wt-dp-items-lbl">Serial Nos ({{d.lv.serials.length}})</span>
          <div v-for="x in d.lv.serials" :key="x.sn" class="wt-dp-item">
            <div>
              <div class="wt-dp-icode">{{x.sn}}</div>
              <div class="wt-dp-imeta">{{x.item}}<span v-for="f in x.fields" :key="f.label"> · {{f.label}}: {{f.value}}</span></div>
            </div>
          </div>
        </template>
        <span class="wt-dp-items-lbl">Items in {{l('Level', 0, d.slot.ws)}}</span>
        <div v-if="!d.lv.items?.length" style="font-size:10px;color:rgba(255,255,255,.3)">No stock</div>
        <div v-if="moves && d.lv.items?.length" class="wt-dp-imeta" style="margin:-2px 0 5px">Drag an item onto another {{l('Level', 0, d.slot.ws)}} to move it</div>
        <div v-for="it in (d.lv.items||[])" :key="it.c+'|'+(it.t||'')" :class="['wt-dp-item', moves?'grab':'']" @pointerdown="actions.dragItem($event, it, d.slot, d.lv)">
          <div>
            <div class="wt-dp-icode">{{it.c}}</div>
            <div class="wt-dp-imeta">{{it.n}} · {{it.u}}<span v-if="it.t"> · 🧺 {{it.t}}</span></div>
          </div>
          <div class="wt-dp-iqty">{{fmt(it.a)}}</div>
          <button v-if="moves" class="wt-mv" :aria-label="'Move '+it.c" title="Drag onto another level, or click to choose one" @click="actions.clickMove(it, d.slot, d.lv)">Move</button>
        </div>

        <div class="wt-divider"></div>
        <span class="wt-dp-sec">All {{l('Level', 1, d.slot.ws)}} — {{d.slot.label}}</span>
        <div v-for="lv2 in d.slot.levels" :key="lv2.wh"
          :data-lv="lv2.wh" :class="['wt-dp-lv', lvKey(d.slot,lv2)===store.selKey?'sel':'']"
          @click="actions.clickLv(d.slot.wh, lv2.wh)">
          <div class="wt-dp-lv-hdr">
            <div class="wt-dp-lv-name">{{lv2.label}} — {{lv2.wh}}</div>
            <div class="wt-dp-lv-pct"
              :style="{color:lvHasStock(lv2)?fillHex(lv2):'rgba(255,255,255,.2)'}">
              {{fillText(lv2)}}
            </div>
          </div>
          <div v-for="(u,ui) in (lv2.uoms||[])" :key="ui" class="wt-urow">
            <div class="wt-ulbl">{{u.u}}</div>
            <div class="wt-utrack">
              <div class="wt-ufill" :style="{width:(u.cap>0?Math.min(100,Math.round(u.qty/u.cap*100)):100)+'%',background:UCH[ui]}"></div>
            </div>
            <div class="wt-uval">{{fmt(u.qty)}}/{{u.cap>0?fmt(u.cap):'∞'}}</div>
          </div>
        </div>

        <button v-if="store.canBook && prof(d.slot.ws).bookings && !store.bookings.some(b=>b.location===d.lv.wh)" class="wt-cfg-btn" style="background:#0e7490" @click="actions.askBook(d.lv)">🎟 Book this {{l('Level', 0, d.slot.ws)}}</button>
        <button v-if="store.canReport && prof(d.slot.ws).problems" class="wt-cfg-btn" style="background:#b45309" @click="actions.reportProblem(d.lv.wh)">⚠ Report a problem</button>
        <button v-if="store.canEdit && !d.lv.shelf" class="wt-cfg-btn" @click="actions.openCfg(d.slot.wh)">⚙ Configure stack {{l('Level', 1, d.slot.ws)}}</button>
        <button v-if="store.canEdit && !d.lv.shelf" class="wt-cfg-btn" style="background:#475569" @click="actions.syncPutaway(d.slot.wh)"
          :title="'Create or update ERPNext Putaway Rules from this ' + l('Slot', 0, d.slot.ws) + '\\'s capacities'">⇄ Sync putaway rules</button>
        <button v-if="store.canEdit && inDesk && !d.lv.shelf" class="wt-cfg-btn" style="background:#475569" @click="actions.splitArea(d.lv.wh)"
          :title="'Carve a new area out of this ' + l('Level', 0, d.slot.ws) + ' and move some stock into it'">✂ Split this area</button>
      </template>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: ItemModal (light popup with level tabs)
───────────────────────────────────────────────────────────── */
const ItemModal = defineComponent({
  name: 'ItemModal',
  components: {Problems},
  setup(){
    return { pinsAt, ownerOf, prof, store, fmt, fmtK, actions, lvFill, fmtUoms, qtyByUom, toteIt };
  },
  computed:{
    d(){ return this.store.imData; },
    sl(){ return this.d?.slot; },
    lv(){ return this.d?.lv; },
    items(){ const lv=this.d?.lv; return lv ? (this.store.imAllItems[lv.wh] || lv.items || []) : []; },
    itemCount(){ return this.d?.lv?.item_count || this.items.length; },
    truncated(){ return this.itemCount > this.items.length; },
    totalQty(){ const m={}; this.items.forEach(it=>{ m[it.u]=(m[it.u]||0)+(parseFloat(it.a)||0); }); return fmtUoms(m, 3); },
    totalVal(){ return this.items.reduce((s,it)=>s+(parseFloat(it.stock_value)||0),0); },
    moves(){ return !!this.sl && actions.canMoveFrom(this.sl); },
    showTabs(){ return this.sl && this.sl.levels.length>1 && this.store.imKeepTabs; },
  },
  template: `
    <div id="wt-im-ov" :class="store.imOpen?'open':''" @click.self="actions.closeItemModal()">
      <div id="wt-im">
        <div id="wt-im-hdr">
          <div style="flex:1;min-width:0">
            <div id="wt-im-title">{{sl?.label}} — {{lv?.label}}</div>
            <div id="wt-im-sub" v-if="lv">{{lv.wh}} · Stock: {{fmtUoms(qtyByUom([lv]), 4)}}</div>
            <div id="wt-im-lvtabs" v-if="showTabs">
              <button v-for="tab in sl.levels" :key="tab.wh"
                :class="['wt-im-lvtab', tab.wh===lv.wh?'active':'']"
                @click="actions.switchModalLevel(sl.wh, tab.wh)">{{tab.label}}</button>
            </div>
          </div>
          <button class="wt-im-x" @click="actions.closeItemModal()">✕</button>
        </div>
        <div id="wt-im-body" v-if="d">
          <div class="wt-im-stats">
            <div class="wt-im-stat">
              <div class="wt-im-stat-lbl">ITEMS</div>
              <div class="wt-im-stat-val">{{itemCount}}</div>
            </div>
            <div class="wt-im-stat">
              <div class="wt-im-stat-lbl">TOTAL QTY</div>
              <div class="wt-im-stat-val blue" style="font-size:16px">{{totalQty}}</div>
            </div>
            <div class="wt-im-stat">
              <div class="wt-im-stat-lbl">STOCK VALUE</div>
              <div class="wt-im-stat-val green">₹{{Math.round(totalVal).toLocaleString('en-IN')}}</div>
            </div>
          </div>
          <div v-if="truncated" style="margin-bottom:10px;font-size:12px;color:#4a5568">
            Showing the top {{items.length}} of {{itemCount}} items (totals cover the rows shown).
            <button class="wt-im-lvtab" style="margin-left:6px" @click="actions.loadAllItems(lv.wh)">Show all {{itemCount}}</button>
          </div>
          <div v-if="lv && lv.serials && lv.serials.length" style="margin-bottom:10px;font-size:12px;color:#4a5568">
            <b>Serial Nos:</b>
            <span v-for="(x,xi) in lv.serials" :key="x.sn">{{xi?', ':' '}}<b>{{x.sn}}</b><span v-for="f in x.fields" :key="f.label"> ({{f.label}}: {{f.value}})</span></span>
            <span v-for="b in (lv.badges||[])" :key="b.label" :class="['wt-badge', b.color]">{{b.label}}</span>
          </div>
          <div v-if="lv && ownerOf(lv)" style="margin-bottom:10px;font-size:12px;color:#4a5568">👤 Responsible: <b>{{ownerOf(lv).person}}</b></div>
          <div v-if="lv && prof(sl.ws).problems" class="wt-im-pb">
            <Problems :rows="pinsAt(lv.wh, sl.wh)"/>
            <button v-if="store.canReport" class="wt-im-lvtab" @click="actions.reportProblem(lv.wh)">⚠ Report a problem</button>
          </div>
          <div v-if="moves && lv && lv.totes && lv.totes.length" id="wt-im-totes">
            <span v-for="t in lv.totes" :key="t">🧺 <b>{{t}}</b>
              <button class="wt-mv" :aria-label="'Move tote '+t" title="Drag onto another level, or click to choose one" @pointerdown="actions.dragItem($event, toteIt(t), sl, lv)" @click="actions.clickMove(toteIt(t), sl, lv)">Move tote</button></span>
          </div>
          <div class="wt-im-tbl-wrap">
            <table id="wt-im-tbl">
              <thead><tr>
                <th style="color:#718096;width:28px">#</th>
                <th>Item Code</th><th>Item Name</th><th>Group</th><th>UOM</th><th>Tote</th>
                <th>Actual</th><th>Reserved</th><th>Available</th>
                <th>Rate ₹</th><th>Value ₹</th>
              </tr></thead>
              <tbody>
                <tr v-if="!items.length">
                  <td colspan="11" class="wt-im-empty">No items with stock in this level</td>
                </tr>
                <tr v-for="(it,i) in items" :key="it.c+'|'+(it.t||'')">
                  <td class="wt-im-idx">{{i+1}}</td>
                  <td><a class="wt-im-icode" :href="'/app/item/'+encodeURIComponent(it.c)" target="_blank">{{it.c}}</a>
                    <button v-if="moves" class="wt-mv" :aria-label="'Move '+it.c" title="Drag onto another level, or click to choose one" @pointerdown="actions.dragItem($event, it, sl, lv)" @click="actions.clickMove(it, sl, lv)">Move</button></td>
                  <td class="wt-im-iname" :title="it.n||''">{{it.n||''}}</td>
                  <td class="wt-im-grp" :title="it.g||''">{{it.g||'—'}}</td>
                  <td><span class="wt-im-uom">{{it.u||''}}</span></td>
                  <td class="wt-im-grp">{{it.t||'—'}}</td>
                  <td class="wt-im-qty">{{fmt(it.a)}}</td>
                  <td :class="(it.r>0)?'wt-im-res':'wt-im-dim'">{{it.r>0?fmt(it.r):'—'}}</td>
                  <td :class="((parseFloat(it.a)||0)-(parseFloat(it.r)||0)>0)?'wt-im-avl':'wt-im-dim'">{{fmt((parseFloat(it.a)||0)-(parseFloat(it.r)||0))}}</td>
                  <td style="color:#718096">{{(parseFloat(it.rate)||0)>0?fmt(it.rate):'—'}}</td>
                  <td class="wt-im-val">{{(parseFloat(it.stock_value)||0)>0?Math.round(parseFloat(it.stock_value)).toLocaleString('en-IN'):'—'}}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: ConfigModal
───────────────────────────────────────────────────────────── */
const ConfigModal = defineComponent({
  name: 'ConfigModal',
  setup(){
    const labelVal = ref('');
    watch(()=>store.cfgSlot, s=>{ labelVal.value=s?.label||''; });
    return { store, actions, lvFill, fillHex, labelVal };
  },
  template: `
    <div id="wt-cfg-ov" :class="store.cfgOpen?'open':''" @click.self="actions.closeCfg()">
      <div id="wt-cfg-modal">
        <div class="wt-cfg-hdr">
          <div class="wt-cfg-hdr-title">{{store.cfgSlot?'Configure: '+store.cfgSlot.label:'Select '+l('Slot')}}</div>
          <button class="wt-x-btn" @click="actions.closeCfg()">✕</button>
        </div>
        <div class="wt-cfg-body">
          <template v-if="!store.cfgSlot">
            <span class="wt-cfg-slabel">Select a {{l('Slot')}} to configure</span>
            <div v-for="sl in store.slots" :key="sl.wh" class="wt-slot-pick" @click="actions.openCfg(sl.wh)">
              <div class="wt-slot-pick-name">{{sl.label}}</div>
              <div class="wt-slot-pick-meta">{{sl.levels.length}} levels</div>
            </div>
          </template>
          <template v-else>
            <span class="wt-cfg-slabel">Stack preview ({{store.cfgLvs.length}} {{l('Level', 1)}})</span>
            <div class="wt-cfg-preview">
              <div v-for="lv in store.cfgLvs" :key="lv.wh" style="flex:1;display:flex;align-items:flex-end;height:100%">
                <div class="wt-cfg-pv-lv"
                  :style="{width:'100%',height:Math.max(10,Math.round((Math.min(lvFill(lv)==null?30:lvFill(lv),100)/100)*38))+'px',background:(lv.uoms||[]).some(u=>u.qty>0)?fillHex(lv):'rgba(255,255,255,.07)'}"
                  :title="lv.label"></div>
              </div>
            </div>
            <span class="wt-cfg-slabel">{{L('Level', 1)}}</span>
            <div v-for="(lv,i) in store.cfgLvs" :key="lv.wh" class="wt-cfg-lv-row">
              <div>
                <div class="wt-cfg-lv-name">{{lv.label}}</div>
                <div class="wt-cfg-lv-wh">{{lv.wh}}</div>
              </div>
              <button class="wt-wm-icon-btn" title="Edit bin" @click="actions.editBinFromSlot(lv.wh)">✎</button>
              <button class="wt-del-btn" title="Delete bin" @click="actions.deleteBinFromSlot(lv)">✕</button>
            </div>
            <button class="wt-cfg-add-btn" @click="actions.addBinToSlot()">+ Add {{l('Level')}}</button>
            <span class="wt-whform-hint" style="display:block;margin-top:4px">{{L('Level', 1)}} are leaf warehouses under this {{l('Slot')}}; add, edit or delete them the same way as in Manage Warehouses.</span>
            <div class="wt-cfg-field">
              <label>{{L('Slot')}} label</label>
              <input v-model="labelVal"/>
            </div>
          </template>
        </div>
        <div class="wt-cfg-footer">
          <button class="wt-btn-cancel" @click="actions.closeCfg()">Cancel</button>
          <button class="wt-btn-save" @click="actions.saveCfg(labelVal)">Save</button>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: WarehouseManageModal  (list + CRUD entry points)
───────────────────────────────────────────────────────────── */
const WarehouseManageModal = defineComponent({
  name: 'WarehouseManageModal',
  setup(){
    const filteredList = computed(()=>{
      const q = store.whManageSearch.trim().toLowerCase();
      if (!q) return store.whManageList;
      return store.whManageList.filter(row => (
        (row.warehouse_name||'').toLowerCase().includes(q) ||
        (row.name||'').toLowerCase().includes(q) ||
        (row.parent_warehouse||'').toLowerCase().includes(q) ||
        (row.company||'').toLowerCase().includes(q) ||
        (row.wt_warehouse_type||'').toLowerCase().includes(q) ||
        (row.wt_warehouse_type ? L(row.wt_warehouse_type, 0, row.ws) : '').toLowerCase().includes(q)
      ));
    });
    return { store, actions, filteredList };
  },
  template: `
    <div id="wt-wm-ov" :class="store.whManageOpen?'open':''" @click.self="actions.closeWhManage()">
      <div id="wt-wm-modal">
        <div class="wt-cfg-hdr">
          <div class="wt-cfg-hdr-title">Manage Warehouses</div>
          <button class="wt-x-btn" @click="actions.closeWhManage()">✕</button>
        </div>
        <div class="wt-wm-body">
          <button class="wt-wm-add-btn" @click="actions.openWhForm('create')">+ New warehouse</button>

          <div class="wt-wm-search-wrap">
            <span class="wt-wm-search-ico">🔍</span>
            <input class="wt-wm-search" v-model="store.whManageSearch"
              placeholder="Search by name, parent, company, or type…"/>
            <button v-if="store.whManageSearch" class="wt-wm-search-clear"
              @click="actions.clearWhManageSearch()">✕</button>
          </div>
          <div v-if="store.whManageSearch && !store.whManageLoading" class="wt-wm-count">
            {{filteredList.length}} of {{store.whManageList.length}} warehouses
          </div>

          <div v-if="store.whManageLoading" class="wt-wm-empty">Loading…</div>
          <div v-else-if="!store.whManageList.length" class="wt-wm-empty">No warehouses yet. Create one to get started.</div>
          <div v-else-if="!filteredList.length" class="wt-wm-empty">No warehouses match "{{store.whManageSearch}}".</div>
          <template v-else>
            <div v-for="row in filteredList" :key="row.name" class="wt-wm-row">
              <span class="wt-wm-badge" :class="row.disabled?'disabled':row.wt_warehouse_type">{{row.disabled?'Disabled':(row.wt_warehouse_type?L(row.wt_warehouse_type, 0, row.ws):'—')}}</span>
              <div class="wt-wm-row-main">
                <div class="wt-wm-row-name">{{row.warehouse_name}}</div>
                <div class="wt-wm-row-meta">{{row.parent_warehouse || 'Top level'}}</div>
              </div>
              <button class="wt-wm-icon-btn" title="Edit" @click="actions.openWhForm('edit', row.name)">✎</button>
              <button class="wt-wm-icon-btn danger" title="Delete" @click="actions.confirmDeleteWh(row)">🗑</button>
            </div>
          </template>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: WarehouseFormModal  (create / edit)
───────────────────────────────────────────────────────────── */
const WarehouseFormModal = defineComponent({
  name: 'WarehouseFormModal',
  setup(){ return { store, actions }; },
  template: `
    <div id="wt-whform-ov" :class="store.whFormOpen?'open':''" @click.self="actions.closeWhForm()">
      <div id="wt-whform-modal">
        <div class="wt-cfg-hdr">
          <div class="wt-cfg-hdr-title">{{store.whFormMode==='edit'?'Edit Warehouse':'New Warehouse'}}</div>
          <button class="wt-x-btn" @click="actions.closeWhForm()">✕</button>
        </div>
        <div class="wt-whform-body">
          <div v-if="store.whFormLoading" class="wt-wm-empty">Loading…</div>
          <template v-else>
            <div v-if="store.whFormError" class="wt-whform-err">{{store.whFormError}}</div>

            <div class="wt-whform-field">
              <label>Warehouse Name *</label>
              <input v-model="store.whForm.warehouse_name" placeholder="e.g. G1"/>
            </div>

            <div class="wt-whform-field">
              <label>Company *</label>
              <select v-model="store.whForm.company" @change="actions.refreshWhParentOptions()">
                <option value="" disabled>Select company…</option>
                <option v-for="c in store.whCompanies" :key="c.name" :value="c.name">{{c.name}}</option>
              </select>
            </div>

            <div class="wt-whform-field">
              <label>Warehouse Type (3D) *</label>
              <select v-model="store.whForm.wt_warehouse_type" :disabled="store.whFormLockType" @change="actions.onWhTypeChange()">
                <option value="Building">{{L('Building', 0, store.whForm.ws)}}</option>
                <option value="Floor">{{L('Floor', 0, store.whForm.ws)}}</option>
                <option value="Zone">{{L('Zone', 0, store.whForm.ws)}} (zone / aisle / rack; nestable)</option>
                <option value="Slot">{{L('Slot', 0, store.whForm.ws)}}</option>
                <option value="Level">{{L('Level', 0, store.whForm.ws)}}</option>
              </select>
              <span class="wt-whform-hint" v-if="!store.whFormLockType">Role of this warehouse in the 3D view</span>
              <span class="wt-whform-hint" v-else>Adding a {{l('Level')}} to this {{l('Slot')}}</span>
            </div>

            <div class="wt-whform-field">
              <label>Parent Warehouse</label>
              <select v-model="store.whForm.parent_warehouse" :disabled="store.whFormLockType">
                <option value="">— none —</option>
                <option v-for="p in store.whParentOptions" :key="p.name" :value="p.name">{{p.warehouse_name}}</option>
              </select>
              <span class="wt-whform-hint" v-if="!store.whParentOptions.length && !store.whFormLockType">
                No {{store.whForm.wt_warehouse_type==='Building'?'root warehouse':'eligible parent'}} found for this company yet.
              </span>
            </div>

            <label class="wt-whform-check" v-if="store.whForm.wt_warehouse_type!=='Level'">
              <input type="checkbox" v-model="store.whForm.is_group"/>
              Is Group Warehouse
            </label>

            <template v-if="store.whForm.wt_warehouse_type==='Slot'">
              <div class="wt-whform-row2">
                <div class="wt-whform-field">
                  <label>WT Row</label>
                  <input type="number" v-model.number="store.whForm.wt_row"/>
                </div>
                <div class="wt-whform-field">
                  <label>WT Column</label>
                  <input type="number" v-model.number="store.whForm.wt_col"/>
                </div>
              </div>
              <div class="wt-whform-field">
                <label>Row Gap (3D)</label>
                <input type="number" step="0.1" v-model.number="store.whForm.wt_row_gap"/>
                <span class="wt-whform-hint">Extra spacing after this row in the 3D floor view</span>
              </div>
              <div class="wt-whform-row2">
                <div class="wt-whform-field">
                  <label>Length (m)</label>
                  <input type="number" min="0" step="0.1" v-model.number="store.whForm.wt_length"/>
                </div>
                <div class="wt-whform-field">
                  <label>Breadth (m)</label>
                  <input type="number" min="0" step="0.1" v-model.number="store.whForm.wt_breadth"/>
                </div>
              </div>
              <span class="wt-whform-hint" style="display:block;margin:-6px 0 12px">How large the map draws it, once it has a place on the map</span>
            </template>

            <div class="wt-whform-field">
              <label>WMS Settings</label>
              <select v-model="store.whForm.custom_wms_settings">
                <option value="">— from the parent, else {{store.defaultWs}} —</option>
                <option v-for="n in Object.keys(store.profiles)" :key="n" :value="n">{{n}}</option>
              </select>
              <span class="wt-whform-hint">Labels, slot colour, weight and hold rules for this warehouse and everything under it</span>
            </div>

            <div class="wt-whform-field" v-if="store.whForm.wt_warehouse_type==='Floor'">
              <label>3D Layout</label>
              <select v-model="store.whForm.wt_render_mode">
                <option value="">Rack (default)</option>
                <option value="Rack">Rack</option>
                <option value="Parking">Parking</option>
              </select>
              <span class="wt-whform-hint">Parking draws each {{l('Slot')}}'s {{l('Level', 1)}} side by side on the ground</span>
            </div>

            <template v-if="store.whForm.wt_warehouse_type==='Level'">
              <div class="wt-whform-field">
                <label>Bay Type</label>
                <select v-model="store.whForm.wt_bay_type">
                  <option value="">— any item —</option>
                  <option v-for="b in store.whBayTypes" :key="b" :value="b">{{b}}</option>
                </select>
                <span class="wt-whform-hint">Items with a Required Bay Type may only be stored in matching levels</span>
              </div>
              <div class="wt-whform-row2">
                <div class="wt-whform-field">
                  <label>Max Weight (kg)</label>
                  <input type="number" min="0" v-model.number="store.whForm.wt_max_weight_kg"/>
                </div>
                <div class="wt-whform-field">
                  <label>When exceeded</label>
                  <select v-model="store.whForm.wt_weight_limit_action"><option>Warn</option><option>Block</option></select>
                </div>
              </div>
              <div class="wt-whform-row2">
                <div class="wt-whform-field">
                  <label>Length</label>
                  <input type="number" min="0" step="0.1" v-model.number="store.whForm.wt_length"/>
                </div>
                <div class="wt-whform-field">
                  <label>Breadth</label>
                  <input type="number" min="0" step="0.1" v-model.number="store.whForm.wt_breadth"/>
                </div>
              </div>
              <span class="wt-whform-hint" style="display:block;margin:-6px 0 12px">Length × Breadth = area of a floor area (e.g. a scrap pile)</span>
            </template>
            <div class="wt-whform-row2">
              <div class="wt-whform-field">
                <label>X on the map (m)</label>
                <input type="number" min="0" step="0.5" placeholder="auto" v-model="store.whForm.wt_pos_x"/>
              </div>
              <div class="wt-whform-field">
                <label>Y on the map (m)</label>
                <input type="number" min="0" step="0.5" placeholder="auto" v-model="store.whForm.wt_pos_y"/>
              </div>
              <div class="wt-whform-field">
                <label>Rotation</label>
                <select v-model="store.whForm.wt_rotation"><option value="0">0°</option><option value="90">90°</option></select>
              </div>
            </div>
            <span class="wt-whform-hint" style="display:block;margin:-6px 0 12px">Where it stands on its parent's map, in metres from the parent's top-left corner. Blank: the map arranges it. Or drag it with ✎ Edit layout.</span>

            <div class="wt-whform-field" v-if="store.whForm.wt_warehouse_type==='Level'">
              <label>WT UOM Capacities</label>
              <div v-for="(row,i) in store.whForm.uom_capacities" :key="i" class="wt-whform-uom-row">
                <select v-model="row.uom">
                  <option value="" disabled>UOM…</option>
                  <option v-for="u in store.whUomOptions" :key="u" :value="u">{{u}}</option>
                </select>
                <input type="number" v-model.number="row.capacity" placeholder="Capacity"/>
                <button class="wt-del-btn" @click="actions.removeWhUomRow(i)">✕</button>
              </div>
              <button class="wt-cfg-add-btn" @click="actions.addWhUomRow()">+ Add UOM capacity</button>
            </div>
          </template>
        </div>
        <div class="wt-whform-footer">
          <button v-if="store.whFormMode==='edit'" class="wt-btn-danger-text"
            @click="actions.confirmDeleteWh({name:store.whForm.name, warehouse_name:store.whForm.warehouse_name})">Delete warehouse</button>
          <span v-else></span>
          <div class="wt-whform-footer-right">
            <button class="wt-btn-cancel" @click="actions.closeWhForm()">Cancel</button>
            <button class="wt-btn-save" :disabled="store.whFormSaving" @click="actions.saveWh()">{{store.whFormSaving?'Saving…':'Save'}}</button>
          </div>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: WarehouseDeleteConfirm
───────────────────────────────────────────────────────────── */
const WarehouseDeleteConfirm = defineComponent({
  name: 'WarehouseDeleteConfirm',
  setup(){ return { store, actions }; },
  template: `
    <div id="wt-whdel-ov" :class="store.whDeleteTarget?'open':''" @click.self="actions.cancelDeleteWh()">
      <div id="wt-whdel-box" v-if="store.whDeleteTarget">
        <div class="wt-whdel-title">Delete "{{store.whDeleteTarget.warehouse_name}}"?</div>
        <div class="wt-whdel-msg">A warehouse that still holds or expects stock can't be removed. One with only past transactions will be disabled instead of permanently deleted. Warehouses with child warehouses can't be deleted until the children are removed or reassigned.</div>
        <div class="wt-whdel-actions">
          <button class="wt-btn-cancel" @click="actions.cancelDeleteWh()">Cancel</button>
          <button class="wt-btn-delete" :disabled="store.whDeleting" @click="actions.deleteWh()">{{store.whDeleting?'Deleting…':'Delete'}}</button>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: FloorPlanModal
───────────────────────────────────────────────────────────── */
const FloorPlanModal = defineComponent({
  name: 'FloorPlanModal',
  setup(){
    function shortName(wh){ return wh.replace(/\s*-\s*[A-Z]{2,6}$/,'').split('/').pop().trim(); }
    return { store, actions, shortName };
  },
  template: `
    <div id="wt-fp-ov" :class="store.fpOpen?'open':''" @click.self="actions.fpClose()">
      <div id="wt-fp-modal">
        <div id="wt-fp-hdr">
          <div>
            <div id="wt-fp-title">Floor Plan — {{store.fpGroup?.name}}</div>
            <div id="wt-fp-subtitle">{{store.fpAllSlots.length}} slot warehouses available</div>
          </div>
          <button class="wt-x-btn" @click="actions.fpClose()">✕</button>
        </div>
        <div class="wt-fp-save-ok" :class="store.fpSaveOk?'show':''">✓ Layout saved! Reload 3D view to see changes.</div>
        <div id="wt-fp-body">
          <!-- Preview -->
          <div class="wt-fp-preview-wrap">
            <div class="wt-fp-preview-lbl">Layout preview</div>
            <div class="wt-fp-preview">
              <div v-if="!store.fpRows.length" style="font-size:10px;color:rgba(255,255,255,.2);text-align:center;padding:8px">No rows yet</div>
              <div v-for="row in store.fpRows" :key="row.label" class="wt-fp-prev-row">
                <div v-for="cell in row.cells" :key="cell.wh||Math.random()"
                  :class="['wt-fp-prev-cell', cell.aisle?'aisle':cell.wh?'filled':'empty']"
                  :style="{flex:cell.span}">
                  {{cell.aisle?'▥':cell.wh?shortName(cell.wh):'·'}}
                </div>
              </div>
            </div>
          </div>
          <!-- Rows -->
          <div v-for="(row, ri) in store.fpRows" :key="ri" class="wt-fp-row-wrap"
            :class="store.fpDragOverIdx===ri?'drag-over':''"
            @dragover.prevent="actions.fpRowDragOver(ri)"
            @dragleave="actions.fpRowDragLeave(ri)"
            @drop.prevent="actions.fpRowDrop(ri)">
            <div class="wt-fp-row-hdr">
              <span class="wt-fp-row-handle" title="Drag to reorder"
                draggable="true"
                @dragstart="actions.fpRowDragStart(ri,$event)"
                @dragend="actions.fpRowDragEnd()">⠿</span>
              <div class="wt-fp-row-lbl">
                <input :value="row.label" placeholder="Row label" @change="actions.fpSetRowLabel(ri,$event.target.value)"/>
              </div>
              <div class="wt-fp-gap-ctrl">
                <span class="wt-fp-gap-lbl">Row gap</span>
                <input type="range" class="wt-fp-gap-slider" min="0" max="5" step="0.5"
                  :value="row.gap||0" @input="actions.fpSetRowGap(ri,$event.target.value)"/>
                <span class="wt-fp-gap-val">{{row.gap||0}}</span>
              </div>
              <button class="wt-fp-row-del" @click="actions.fpDelRow(ri)">✕</button>
            </div>
            <div class="wt-fp-cells">
              <div v-for="(cell, ci) in row.cells" :key="ci"
                :class="['wt-fp-cell', cell.wh?'assigned':'', cell.aisle?'is-aisle':'']">
                <div class="wt-fp-cell-top">
                  <span class="wt-fp-cell-lbl">Col {{ci+1}} · span</span>
                  <select class="wt-fp-span-sel" @change="actions.fpSetCellSpan(ri,ci,$event.target.value)">
                    <option v-for="s in [1,2,3,4]" :key="s" :selected="cell.span===s">{{s}}</option>
                  </select>
                  <button class="wt-fp-cell-del" @click="actions.fpDelCell(ri,ci)">✕</button>
                </div>
                <div v-if="cell.aisle" style="text-align:center;font-size:9px;color:rgba(255,255,255,.25);padding:4px">Aisle / gap</div>
                <select v-else class="wt-fp-wh-sel" @change="actions.fpSetCellWh(ri,ci,$event.target.value)">
                  <option value="">— unassigned —</option>
                  <option v-for="sl in store.fpAllSlots" :key="sl.wh" :value="sl.wh" :selected="cell.wh===sl.wh">
                    {{shortName(sl.wh)}}
                  </option>
                </select>
                <label class="wt-fp-aisle-chk">
                  <input type="checkbox" :checked="cell.aisle" @change="actions.fpSetCellAisle(ri,ci,$event.target.checked)"/>
                  Aisle
                </label>
              </div>
              <button class="wt-fp-add-cell" @click="actions.fpAddCell(ri)">+ Cell</button>
            </div>
            <div :class="['wt-fp-row-gap-line', (row.gap||0)>0?'has-gap':'']"
              :style="{height:(row.gap||0)>0?Math.round((row.gap||0)*8)+'px':'0px'}">
              <span v-if="(row.gap||0)>0" class="wt-fp-gap-line-lbl">↕ {{row.gap}} unit gap</span>
            </div>
          </div>
          <button class="wt-fp-add-row" @click="actions.fpAddRow()">+ Add row</button>
        </div>
        <div id="wt-fp-footer">
          <div id="wt-fp-footer-left">Drag rows to reorder • Assign slot warehouses to cells</div>
          <div id="wt-fp-footer-right">
            <button class="wt-btn-cancel" @click="actions.fpClose()">Cancel</button>
            <button class="wt-btn-save" :disabled="store.fpSaving" @click="actions.fpSave()">
              {{store.fpSaving?'Saving…':'Save layout'}}
            </button>
          </div>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: View2D
───────────────────────────────────────────────────────────── */
// The type of a warehouse in a word (WMS Settings > Location Labels), and its colour on cards, chips and the plan
const TYPE_CLR = {Building:'#3b82f6', Floor:'#8b5cf6', Zone:'#14b8a6', Slot:'#f59e0b', Level:'#64748b', Tote:'#ec4899'};
function typeClr(t) { return TYPE_CLR[t] || '#94a3b8'; }
function typeName(t, ws, isGroup) { return t ? L(t, false, ws) : (isGroup===0 ? 'Warehouse' : 'Group'); }
function escHtml(v) { return String(v==null?'':v).replace(/[&<>"]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }
const byName = (a,b)=>String(a).localeCompare(String(b), undefined, {numeric:true});
// How full a warehouse or bay is, in a word ('' when it holds no bays): the same bands as the 3D colours
const TONE_CLR = {low:'#22c55e', mid:'#eab308', high:'#f97316', full:'#ef4444', over:'#b91c1c', nocap:'#64748b'};
const TONE_NAME = {low:'Low', mid:'Mid', high:'High', full:'Full', over:'Over', nocap:'No capacity'};
function toneOf(st) {
  const p=st.fill;
  // Colour by: a bay takes its level that needs most attention; what holds many bays stays neutral
  if (!byFill()) return st.band!=null ? 'b'+st.band : st.used ? 'nodata' : 'empty';
  if (st.shelf) return !st.used||p<=0 ? 'full' : p<35 ? 'mid' : 'low';  // in a shop it is the empty one that needs somebody
  return !st.bays?'':!st.used?'empty':p==null?'nocap':p>100?'over':p>=90?'full':p>=70?'high':p>=40?'mid':'low';
}
const toneClr = t => /^b\d/.test(t) ? (store.legend[+t.slice(1)]||{}).color : t==='nodata' ? NOCAP_H : TONE_CLR[t];
const toneBg = t => /^b\d/.test(t) ? {background:`color-mix(in srgb,${toneClr(t)} 22%,transparent)`} : {};
// a level's own part of its name: "RKY-01-P01-B2-L0" in bay "RKY-01-P01-B2" is "L0"
function lvShort(lv, sl) {
  const t=String(lv.label||lv.wh).split('/').pop(), b=sl.label||shortWh(sl.wh);
  return t.startsWith(b) && t.length>b.length ? t.slice(b.length).replace(/^[-_ /]+/, '') || t : t;
}
const TYPE_ORDER = ['Building','Floor','Zone','Slot','Level','Tote'];
const typePlural = (t, ws, isGroup)=> t ? L(t, true, ws) : typeName(t, ws, isGroup)+'s';

/* ─────────────────────────────────────────────────────────────
   NAV BAR — where you are, in 3D and 2D alike: up to the parent, the trail to any ancestor, and across to the
   parent's other children. Going up points out what you came from (2D rings its card, 3D its block).
───────────────────────────────────────────────────────────── */
// what is open: the map's root, else the selected Floor
function navCur(){
  if (store.mapMode && store.mapData) {
    const n = store.mapData.nodes.find(x=>x.id===store.mapData.root);
    return n ? {id:n.id, ws:n.ws} : null;
  }
  return store.curGrp ? {id:store.curGrp.id, ws:store.curGrp.ws} : null;
}
const NavBar = defineComponent({
  name: 'NavBar',
  props: { where: String },
  setup(props){
    const cur = computed(()=> navCur());
    const curId = computed(()=> cur.value && cur.value.id);
    const path = ref([]), sibs = ref([]);
    watch(curId, async (id)=>{
      if (!id) { path.value = []; return; }
      try { path.value = (await call('get_path', {warehouse:id})) || []; } catch(e) { path.value = []; }
    }, {immediate:true});
    const parent = computed(()=> path.value[path.value.length-1] || null);
    const trail = computed(()=> path.value.length<=3 ? path.value : [path.value[0], '…', ...path.value.slice(-2)]);
    const bar = ref(null);
    watch(parent, async (par)=>{
      nextTick(()=>{ const t=bar.value && bar.value.querySelector('.wt-g-trail'); if (t) t.scrollLeft=t.scrollWidth; });  // a long trail shows its nearest end
      sibs.value = [];
      if (!par) return;
      try { sibs.value = ((await call('get_tree', {parent:par})) || []).filter(n=>n.is_group); } catch(e) { sibs.value = []; }
    }, {immediate:true});
    const sibAt = computed(()=> sibs.value.findIndex(n=>n.id===curId.value));
    const label = computed(()=>{ const s=sibs.value[sibAt.value]; return (s && s.label) || (curId.value ? shortWh(curId.value) : ''); });

    function up(id){
      if (!id || !curId.value) return;
      const i = path.value.indexOf(id);
      store.navFrom = {to:id, from:path.value[i+1] || curId.value}; store.navDir='up';
      actions.drillMap({id, label:shortWh(id)});
    }
    function goSib(step){
      const n = sibs.value[sibAt.value+step];
      if (!n) return;
      store.navDir = step<0 ? 'prev' : 'next';
      actions.drillMap({id:n.id, label:n.label||shortWh(n.id), type:n.type, render_mode:n.render_mode, ws:cur.value.ws});
    }
    function goTo(id){ const i=sibs.value.findIndex(n=>n.id===id); if (i>=0) goSib(i-sibAt.value); }

    // 3D: once the parent is drawn, the block you came from lights up for a moment
    let lit = 0;
    watch(()=>store.mapMode && store.mapData && store.mapData.root, (root)=>{
      const nf = store.navFrom;
      if (props.where!=='3d' || !nf || root!==nf.to) return;
      store.navFrom = null;
      setTimeout(()=>{
        if (store.mapEdit || !engine.blockMap || !engine.blockMap[nf.from]) return;
        actions.mapSelect(nf.from);
        clearTimeout(lit); lit = setTimeout(()=>{ if (store.mapSel===nf.from && !store.mapEdit) actions.mapSelect(null); }, 2200);
      }, 250);
    });

    // Alt+↑ goes up, Alt+← / Alt+→ to the previous or next one alongside
    function onKey(e){
      if (!e.altKey || e.target.closest?.('input,textarea,select,[contenteditable]')) return;
      if (e.key==='ArrowUp' && parent.value) { e.preventDefault(); up(parent.value); }
      else if (e.key==='ArrowLeft' && sibAt.value>0) { e.preventDefault(); goSib(-1); }
      else if (e.key==='ArrowRight' && sibAt.value>=0 && sibAt.value<sibs.value.length-1) { e.preventDefault(); goSib(1); }
    }
    // 3D: the bar sits just under the top bar, which floats over the scene and wraps taller on a phone
    const topH = ref(46);
    const measure = ()=>{ const t=document.getElementById('wt-top'); if (t) topH.value = t.offsetHeight; };
    let sized;  // its buttons come and go with what is open
    onMounted(()=>{ document.addEventListener('keydown', onKey); window.addEventListener('resize', measure); measure();
      const t=document.getElementById('wt-top'); if (t && window.ResizeObserver) (sized=new ResizeObserver(measure)).observe(t); });
    onUnmounted(()=>{ document.removeEventListener('keydown', onKey); window.removeEventListener('resize', measure); if (sized) sized.disconnect(); clearTimeout(lit); });
    return { store, bar, topH, curId, label, parent, trail, sibs, sibAt, up, goSib, goTo, shortWh };
  },
  template: `
    <nav v-if="parent" ref="bar" :class="['wt-g-nav', where==='3d'?'wt-nav3d':'']" :style="where==='3d'?{top:topH+'px'}:null" aria-label="Where you are">
      <button class="wt-g-up" @click="up(parent)" :title="'Up to '+shortWh(parent)+' (Alt+↑)'" aria-label="Up one level">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/></svg>
        <span>{{shortWh(parent)}}</span>
      </button>
      <div class="wt-g-trail">
        <template v-for="(id,i) in trail" :key="i">
          <i v-if="id==='…'">…</i><a v-else @click="up(id)" :title="id">{{shortWh(id)}}</a><i>›</i>
        </template>
        <b>{{label}}</b>
      </div>
      <div v-if="sibs.length>1 && sibAt>=0" class="wt-g-sib">
        <button :disabled="sibAt<=0" @click="goSib(-1)" :title="sibAt>0?(sibs[sibAt-1].label||sibs[sibAt-1].id)+' (Alt+←)':''" aria-label="Previous">‹</button>
        <select :value="curId" @change="goTo($event.target.value)" :title="(sibAt+1)+' of '+sibs.length+' in '+shortWh(parent)" aria-label="Jump to">
          <option v-for="(n,i) in sibs" :key="n.id" :value="n.id">{{i+1}}/{{sibs.length}} · {{n.label||n.id}}</option>
        </select>
        <button :disabled="sibAt>=sibs.length-1" @click="goSib(1)" :title="sibAt<sibs.length-1?(sibs[sibAt+1].label||sibs[sibAt+1].id)+' (Alt+→)':''" aria-label="Next">›</button>
      </div>
    </nav>
  `,
});

const View2D = defineComponent({
  name: 'View2D',
  components: { NavBar, ColorBy },
  setup(){
    // What 2D draws: the open map, else the selected Floor, in the shape get_map returns. A copy: mapLayout writes on it.
    const src = computed(()=>{
      if (store.mapMode && store.mapData) return structuredClone(Vue.toRaw(store.mapData));
      const g = store.curGrp;
      if (!g) return null;
      return {root:g.id, nodes:[{id:g.id, label:g.name||shortWh(g.id), type:'Floor', is_group:1, render_mode:g.render_mode, ws:g.ws}],
        slots:{[g.id]: structuredClone(Vue.toRaw(store.slots))}};
    });
    const lay = computed(()=> src.value && src.value.nodes.length ? {...mapLayout(src.value), src:src.value} : null);
    const hits = computed(()=> store.searchQuery ? new Set(filteredSlots().map(s=>s.wh)) : null);

    const slotsUnder = (n)=> n.type==='Floor' ? (lay.value.src.slots[n.id]||[]) : (lay.value.kids[n.id]||[]).flatMap(slotsUnder);
    // "x% full" and "Avg fill": the average fill of every level with a capacity, empty ones at 0. Not slotFill, which is
    // the bay tile's colour rule (the fullest level of a rack, a 70-89 band for a part-used stack) and overstates it.
    function stats(slots){
      const known = slots.flatMap(s=>s.levels.map(lvFill)).filter(p=>p!=null);
      const bands = !byFill() && slots.length===1 ? slots[0].levels.map(lv=>(store.colors[lv.wh]||[])[0]).filter(b=>b!=null) : [];
      return {bays:slots.length, used:slots.filter(hasStock).length, shelf:slots.length>0 && slots.every(s=>s.levels.length && s.levels.every(v=>v.shelf)), band: bands.length ? Math.max(...bands) : null,
        fill: known.length ? Math.round(known.reduce((a,b)=>a+b,0)/known.length) : null,
        hit: !hits.value || slots.some(s=>hits.value.has(s.wh))};
    }
    const nodeItem = (n)=>{ const st=stats(slotsUnder(n));
      return {kind:'node', id:n.id, label:n.label||shortWh(n.id), type:n.type, isGroup:n.is_group, ws:n.ws, node:n, st, tone:toneOf(st)}; };
    const bayItem = (sl)=>{ const st=stats([sl]);
      return {kind:'bay', id:sl.wh, label:sl.label||shortWh(sl.wh), type:'Slot', ws:sl.ws, slot:sl,
        group:(sl.zone_path||[]).join(' › '), st, tone:toneOf(st)}; };
    function childrenOf(it){
      if (it.kind==='bay') return [];
      if (it.type==='Floor') return [...(lay.value.src.slots[it.id]||[])]
        .sort((a,b)=>byName(zoneLabel(a)+'\u0000'+(a.label||a.wh), zoneLabel(b)+'\u0000'+(b.label||b.wh))).map(bayItem);
      return [...(lay.value.kids[it.id]||[])].sort((a,b)=>byName(a.label||a.id, b.label||b.id)).map(nodeItem);
    }
    // two levels at a time: the open warehouse's children as cards, and theirs inside each card
    const view = computed(()=>{
      if (!lay.value) return null;
      const root = nodeItem(lay.value.root);
      const cards = childrenOf(root).map(c=>({...c, kids: childrenOf(c)}));
      if (root.type!=='Floor') {  // bays keep their order on the floor; anything else: by type, the busiest first
        const rank=(c)=>{ const i=TYPE_ORDER.indexOf(c.type); return i<0 ? TYPE_ORDER.length+(c.isGroup===0?1:0) : i; };
        cards.sort((a,b)=> rank(a)-rank(b) || b.st.used-a.st.used || (b.st.fill||0)-(a.st.fill||0) || b.st.bays-a.st.bays || byName(a.label,b.label));
        cards.forEach(c=>{ c.group=typePlural(c.type, c.ws, c.isGroup); });
      }
      const counts={};
      cards.forEach(c=>{ if (c.group) counts[c.group]=(counts[c.group]||0)+1; });
      return {root, cards, counts, kpis:kpisOf(root)};
    });
    // the summary strip: what is inside the open warehouse, every level down, and how its bays are used
    function kpisOf(root){
      const per={}, walk=(n)=>(lay.value.kids[n.id]||[]).forEach(k=>{
        const t=typePlural(k.type, k.ws, k.is_group);
        per[t]=per[t]||{v:0, one:typeName(k.type, k.ws, k.is_group)}; per[t].v++; walk(k);
      });
      walk(root.node);
      const out=Object.entries(per).map(([many, p])=>({label:p.v===1?p.one:many, v:p.v})), st=root.st;
      if (st.bays) out.push({label:L('Slot', true, root.ws), v:st.bays},
        {label:'In use', v:st.used, clr:st.used?TONE_CLR.low:null}, {label:'Empty', v:st.bays-st.used});
      if (st.fill!=null) out.push({label:'Avg fill', v:st.fill+'%', clr:FCH(st.fill)});
      return out;
    }

    // infinite scroll: cards are drawn a page at a time, the next page once the end of the list scrolls into sight
    // a search glides the plan to the first bay it finds
    watch(hits, (h)=>{
      if (!h || !h.size || mode.value!=='plan') return;
      nextTick(()=>{ const el=svgEl.value && [...svgEl.value.querySelectorAll('rect.wt-p-bay')].find(r=>h.has(r.getAttribute('data-bay'))); if (el) zoomTo(el); });
    });
    const PAGE=40, TILES=24, shown=ref(PAGE), more=ref(null);
    watch(()=>view.value && view.value.root.id, ()=>{ shown.value=PAGE; });
    const io=new IntersectionObserver(es=>{ if (es.some(e=>e.isIntersecting) && view.value && shown.value<(mode.value==='bins' ? racks.value : view.value.cards).length) shown.value+=PAGE; }, {rootMargin:'400px'});
    watch(more, (el, old)=>{ if (old) io.unobserve(old); if (el) io.observe(el); });

    function open(it){
      if (it.kind==='bay') return actions.open2DModal(it.id);
      store.navDir='down';
      actions.drillMap({id:it.id, label:it.label, type:it.type, render_mode:it.node.render_mode, ws:it.ws});
    }
    // back up from a child: its card scrolls into sight and rings for a moment
    const flash = ref(null); let flashT = 0;
    watch(()=>view.value && view.value.root.id, ()=>{
      const nf = store.navFrom;
      if (store.curView!=='2d' || !nf || !view.value || view.value.root.id!==nf.to) return;  // still on the way up: wait for the parent
      store.navFrom = null;
      if (mode.value!=='cards') return;
      const i = view.value.cards.findIndex(c=>c.id===nf.from);
      if (i>=shown.value) shown.value = i+1;
      nextTick(()=>{
        const el = [...document.querySelectorAll('#wt-view2d [data-card]')].find(e=>e.dataset.card===nf.from);
        if (!el) return;
        el.scrollIntoView({block:'center', behavior:'smooth'});
        flash.value = nf.from; clearTimeout(flashT); flashT = setTimeout(()=>{ flash.value = null; }, 1900);
      });
    });
    function setMode(m){ store.v2Mode=m; }
    // cards unless WMS Settings open the bins; the bins only where they are enabled
    const bins = computed(()=> lay.value && prof(lay.value.root.ws).bins || null);
    const mode = computed(()=>{ const m=store.v2Mode || (bins.value && bins.value.first ? 'bins' : 'cards'); return m==='bins' && !bins.value ? 'cards' : m; });

    // ── the bins: each rack from the front, its slots side by side, the highest level on top ──
    const binShow = ref('all');  // all, empty or stock
    const racks = computed(()=>{
      if (mode.value!=='bins' || !lay.value) return [];
      const by={};
      for (const f of Object.values(lay.value.nodes).filter(n=>n.type==='Floor'))
        for (const sl of slotsUnder(f)) {
          const zone=sl.zone_path||[];  // a floor without zones: its rows are the racks
          const name=[f.id===lay.value.root.id && zone.length ? '' : f.label||shortWh(f.id), ...(zone.length ? zone : ['row '+((sl.row||0)+1)])].filter(Boolean).join(' › ');
          (by[f.id+'\u0000'+name] ||= {name, ws:sl.ws, slots:[]}).slots.push(sl);
        }
      return Object.entries(by).sort((a,b)=>byName(a[1].name, b[1].name)).map(([key, r])=>{
        r.slots.sort((a,b)=>byName(a.label||a.wh, b.label||b.wh));
        const lvs=r.slots.flatMap(s=>s.levels);
        return {key, ...r, total:lvs.length, used:lvs.filter(lvHasStock).length};
      });
    });
    function binText(lv){
      const its=(lv.items||[]).filter(i=>i.a>0), one=its[0];
      if (!one) return lvHasStock(lv) ? lvQty(lv) : '';
      const what=bins.value.shows;
      if (what==='Quantity') return lvQty(lv);
      const name=what==='Item Name' ? one.n||one.c : one.c;
      return its.length>1 ? name+' +'+(its.length-1) : lvTag(lv)||name;
    }
    const binHit = (lv, sl)=> (!hits.value || hits.value.has(sl.wh)) && (binShow.value==='all' || lvHasStock(lv)===(binShow.value==='stock'));
    function fillClr(st){ return st.fill==null ? 'var(--wt-border)' : FCH(st.fill); }
    function lvColor(lv){ const p=lvPaint(lv); return p.on?p.hex:'var(--wt-border)'; }
    function lvQty(lv){ return fmtUoms(qtyByUom([lv]), 1); }

    // ── the plan: the same layout as the 3D map, flat and to scale (SVG, metres) ──
    const svgEl = ref(null), vb = reactive({x:0, y:0, w:100, h:60}), sel = ref(null);
    // screen pixels per metre, measured once a pan or zoom settles: a label too small to read is left out until you zoom in
    const ppm = ref(0); let ppmT=0;
    function measure(){ const r=svgEl.value && svgEl.value.getBoundingClientRect(); if (r && r.width) ppm.value=Math.min(r.width/vb.w, r.height/vb.h); }
    const remeasure=()=>{ clearTimeout(ppmT); ppmT=setTimeout(measure, 120); };
    watch(()=>[vb.w, vb.h, mode.value, store.curView], remeasure);
    window.addEventListener('resize', remeasure);
    const readable=(size, px)=> !ppm.value || size*ppm.value>=px;
    function fit(smooth){
      if (!lay.value) return;
      const r=lay.value.root, m=Math.max(r._w, r._d)*.04, t={x:-m, y:-m, w:r._w+2*m, h:r._d+2*m};
      if (smooth) glide(t); else Object.assign(vb, t);
    }
    watch(()=>lay.value && lay.value.root.id, ()=>{ sel.value=null; fit(); }, {immediate:true});
    // the grid and scale bar: a round step (0.5 m … 100 m) about 28 px apart at the current zoom
    const gridStep = computed(()=>{
      const k = ppm.value || (lay.value ? 980/Math.max(lay.value.root._w, 1) : 10);
      return [.5,1,2,5,10,20,50,100,200].find(v=>v*k>=28) || 200;
    });
    const scaleBar = computed(()=>{
      if (!ppm.value) return null;
      const m=[1,2,5,10,20,50,100,200,500].find(v=>v*ppm.value>=70) || 500;
      return {px:Math.round(m*ppm.value), label:m+' m'};
    });
    const FLOOR_LABEL = 1.1;  // metres: the most a Floor's name takes above it
    const slotByWh = computed(()=> lay.value ? Object.fromEntries(Object.values(lay.value.src.slots).flat().map(sl=>[sl.wh, sl])) : {});
    const planSvg = computed(()=>{
      if (!lay.value) return '';
      const pinned=new Set(store.problems.map(p=>p.slot)), points=safetyPoints(), walk=walkPath();
      const out=[], kids=lay.value.kids, R=lay.value.root, px=1/(ppm.value||10);  // px: one screen pixel in metres
      const g=gridStep.value, G=g*5, ext=Math.max(R._w, R._d);
      out.push(`<defs><pattern id="wt-pg" width="${g}" height="${g}" patternUnits="userSpaceOnUse"><path d="M${g} 0H0V${g}" fill="none" class="wt-p-grid" stroke-width="${px}"/></pattern>`
        +`<pattern id="wt-pG" width="${G}" height="${G}" patternUnits="userSpaceOnUse"><rect width="${G}" height="${G}" fill="url(#wt-pg)"/><path d="M${G} 0H0V${G}" fill="none" class="wt-p-grid2" stroke-width="${px}"/></pattern></defs>`);
      out.push(`<rect x="${-ext*2}" y="${-ext*2}" width="${ext*5}" height="${ext*5}" fill="url(#wt-pG)"/>`);
      const draw=(n, depth)=>{
        const st=stats(slotsUnder(n)), c=typeClr(n.type), name=n.label||shortWh(n.id), tn=typeName(n.type,n.ws,n.is_group);
        const ks=kids[n.id]||[], tone=toneClr(toneOf(st)), rx=Math.min(n._w, n._d, 6*px*4)*.08+2*px;
        out.push(`<g transform="translate(${n._x||0},${n._y||0})"${st.hit?'':' opacity=".25"'}>`);
        if (!depth) {  // the open warehouse: its boundary on the grid
          out.push(`<rect class="wt-p-site" width="${n._w}" height="${n._d}" rx="${rx}" stroke="${c}" stroke-dasharray="${6*px} ${4*px}" stroke-width="${1.5*px}"/>`);
        } else {  // a block: solid, tinted by how full it is, a strip of its type's colour along the top
          const base = depth%2 ? 'var(--wt-bg2)' : 'var(--wt-bg3)';
          const fill = tone ? `color-mix(in srgb,${tone} ${ks.length||n.type!=='Floor'?14:30}%,${base})` : base;
          out.push(`<rect class="wt-p-box${sel.value===n.id?' sel':''}" data-id="${escHtml(n.id)}" width="${n._w}" height="${n._d}" rx="${rx}" style="fill:${fill}" stroke="${c}" vector-effect="non-scaling-stroke"/>`);
          out.push(`<rect width="${n._w}" height="${Math.min(4*px, n._d*.25)}" rx="${rx}" fill="${c}" pointer-events="none"/>`);
          // a Floor's name sits just above it (its racks fill it); anything else's in the room above what it holds,
          // less the band its Floors' names take
          const above = n.type==='Floor';
          const band = ks.some(k=>k.type==='Floor') ? FLOOR_LABEL*1.25 : 0;
          const room = above ? FLOOR_LABEL/.75 : ks.length && String(n.rotation)!=='90' ? Math.min(...ks.map(k=>k._y))-band : n._d*.3;
          const size=(txt, extra)=>Math.min(depth<=1?3:1.6, room*.75, n._w*.92/(.56*(txt.length+extra)));
          const code=name.split(' ')[0];
          const pick=[[name, tn], [name, ''], [code, '']].map(([t, ty])=>({t, ty, fs:size(t, ty?ty.length*.75+2:0)})).find(o=>o.fs>0 && readable(o.fs, 8));
          if (pick) out.push(`<text class="wt-p-name" x="${above?0:pick.fs*.45}" y="${above?-pick.fs*.3:pick.fs*1.1+3*px}" font-size="${pick.fs}">${escHtml(pick.t)}${pick.ty?`<tspan class="wt-p-type" dx="${pick.fs*.5}" font-size="${pick.fs*.68}" fill="${c}">${escHtml(pick.ty)}</tspan>`:''}</text>`);
        }
        out.push(String(n.rotation)==='90' ? `<g transform="translate(${n._w},0) rotate(90)">` : '<g>');
        if (n.type==='Floor') {
          const s=n._scale||1;
          out.push(`<g transform="translate(${.5*s},${.5*s}) scale(${s})">`);
          const pl=store.plans[n.id]; if (pl) out.push(`<image href="${escHtml(pl.url)}" x="${pl.x}" y="${pl.y}" width="${pl.width}" opacity=".6" pointer-events="none"/>`);
          (n._slots||[]).forEach(sl=>{
            const p=n._layout.places[sl.wh], clr=toneClr(toneOf(stats([sl]))), dim=hits.value && !hits.value.has(sl.wh);
            const lvs=sl.levels||[], showLv=lvs.length>0;  // every bay shows its levels; their names wait until readable
            const bn=sl.label||shortWh(sl.wh), bfs=Math.min(.45, p.d*(showLv?.15:.4), p.w*.94/(.6*Math.max(4,bn.length)));
            out.push(`<g${dim?' opacity=".2"':''}>`);
            out.push(`<rect class="wt-p-bay${!clr?' empty':showLv?' lvbg':''}" data-bay="${escHtml(sl.wh)}" x="${p.x}" y="${p.y}" width="${p.w}" height="${p.d}" rx=".15"${clr?` fill="${clr}" stroke="${clr}"`:''} vector-effect="non-scaling-stroke"/>`);
            if (showLv) {  // ground level at the bottom, as in the rack
              const top=p.d*.2, ins=Math.min(p.w, p.d)*.06, hh=(p.d-top-ins)/lvs.length, thin=!readable(hh*s, 4);
              lvs.forEach((lv, i)=>{
                const y=p.y+p.d-ins-(i+1)*hh, paint=lvPaint(lv), has=lvHasStock(lv), lc=paint.on?paint.hex:null;
                out.push(`<rect class="wt-p-lv${has?'':' empty'}${thin?' thin':''}" data-bay="${escHtml(sl.wh)}" data-lv="${escHtml(lv.wh)}" x="${p.x+ins}" y="${y+hh*.06}" width="${p.w-2*ins}" height="${hh*.88}" rx=".08"${lc?` fill="${lc}"`:''} vector-effect="non-scaling-stroke"/>`);
                const ln=lvShort(lv, sl), w=p.w-4*ins, tag0=has?(lvTag(lv)||lvQty(lv)):'';
                const fit=(len)=>Math.min(hh*.55, .3, w/(.6*len));
                const tag=tag0 && fit(ln.length+tag0.length+1)>=fit(ln.length)*.7 ? tag0 : '', lfs=fit(ln.length+(tag?tag.length+1:0));
                if (readable(lfs*s, 7)) out.push(`<text class="wt-p-lvname" x="${p.x+ins*2}" y="${y+hh*.5+lfs*.35}" font-size="${lfs}">${escHtml(ln)}${tag?`<tspan dx="${lfs*.6}" font-weight="600">${escHtml(tag)}</tspan>`:''}</text>`);
              });
            }
            if (bfs>.1 && readable(bfs*s, 8)) out.push(`<text class="wt-p-bayname" x="${p.x+p.w/2}" y="${showLv?p.y+p.d*.1+bfs*.35:p.y+p.d/2+bfs*.35}" font-size="${bfs}" text-anchor="middle">${escHtml(bn)}</text>`);
            if (pinned.has(sl.wh)) { const c=Math.min(p.w, p.d)*.16; out.push(`<g pointer-events="none"><circle cx="${p.x+p.w-c}" cy="${p.y+c}" r="${c}" fill="#f59e0b"/><text x="${p.x+p.w-c}" y="${p.y+c*1.5}" font-size="${c*1.5}" font-weight="800" fill="#1c1917" text-anchor="middle">!</text></g>`); }
            const pt=points.filter(q=>q.slot===sl.wh || q.warehouse===sl.wh);
            if (pt.length) { const c=Math.min(p.w, p.d)*.16; out.push(`<g><title>${escHtml(pt.map(q=>q.title).join(', '))}</title><circle cx="${p.x+c}" cy="${p.y+c}" r="${c}" fill="#16a34a"/><text x="${p.x+c}" y="${p.y+c*1.5}" font-size="${c*1.5}" font-weight="800" fill="#fff" text-anchor="middle">${escHtml(pt[0].title[0])}</text></g>`); }
            out.push('</g>');
          });
          const stops=walk.map(wh=>(n._slots||[]).find(sl=>(sl.levels||[]).some(lv=>lv.wh===wh))).filter(Boolean).map(sl=>{ const p=n._layout.places[sl.wh]; return `${p.x+p.w/2},${p.y+p.d/2}`; });
          if (stops.length>1) out.push(`<polyline points="${stops.join(' ')}" fill="none" stroke="#22c55e" stroke-width="${3*px/s}" stroke-linejoin="round" pointer-events="none"/>`);
          out.push('</g>');
        } else ks.forEach(k=>draw(k, depth+1));
        out.push('</g></g>');
      };
      draw(R, 0);
      return out.join('');
    });
    const selItem = computed(()=>{
      if (!sel.value || !lay.value || !lay.value.nodes[sel.value]) return null;
      return nodeItem(lay.value.nodes[sel.value]);
    });
    // a glide to a view box: fit, the zoom buttons and a click on a block
    let anim=0;
    function glide(t){
      cancelAnimationFrame(anim);
      const s={x:vb.x, y:vb.y, w:vb.w, h:vb.h}, t0=performance.now();
      const step=(now)=>{ const k=Math.min(1, (now-t0)/280), e=1-Math.pow(1-k, 3);
        for (const key of ['x','y','w','h']) vb[key]=s[key]+(t[key]-s[key])*e;
        if (k<1) anim=requestAnimationFrame(step); };
      anim=requestAnimationFrame(step);
    }
    function zoomTo(el){  // the block on screen, back into metres (rotation included), with a margin
      const m=svgEl.value.getScreenCTM().inverse(), r=el.getBoundingClientRect();
      const a=new DOMPoint(r.left, r.top).matrixTransform(m), b=new DOMPoint(r.right, r.bottom).matrixTransform(m);
      const w=b.x-a.x, h=b.y-a.y, pad=Math.max(w, h)*.15;
      glide({x:a.x-pad, y:a.y-pad, w:w+2*pad, h:h+2*pad});
    }
    function zoomBy(f){
      const w=Math.min(Math.max(vb.w*f, 2), lay.value.root._w*4), h=vb.h*w/vb.w;
      glide({x:vb.x+(vb.w-w)/2, y:vb.y+(vb.h-h)/2, w, h});
    }
    // the hover card: what is under the pointer, without waiting for the browser's tooltip
    const hover = ref(null);
    function hoverAt(e){
      if (e.pointerType==='touch' || ptrs.size) { hover.value=null; return; }
      const bay=e.target.closest && e.target.closest('[data-bay]'), box=!bay && e.target.closest && e.target.closest('[data-id]');
      const sl=bay && slotByWh.value[bay.getAttribute('data-bay')], lv=sl && sl.levels.find(x=>x.wh===bay.getAttribute('data-lv'));
      const it = lv ? {kind:'lv', label:(sl.label||shortWh(sl.wh))+' › '+lvShort(lv, sl), type:'Level', ws:sl.ws, lv,
          st:{bays:1, used:lvHasStock(lv)?1:0, fill:lvFill(lv)}}
        : sl ? bayItem(sl)
        : box && lay.value.nodes[box.getAttribute('data-id')] ? nodeItem(lay.value.nodes[box.getAttribute('data-id')]) : null;
      if (!it) { hover.value=null; return; }
      const r=svgEl.value.getBoundingClientRect(), x=e.clientX-r.left, y=e.clientY-r.top;
      hover.value={it, x:x>r.width-260?x-250:x+14, y:y>r.height-120?y-100:y+14};
    }
    // pan with a drag, zoom with the wheel or a pinch; a click picks a block and glides to it, a double click (or Open) goes in
    const ptrs=new Map(); let moved=0, pinch=0;
    const unit=()=>{ const r=svgEl.value.getBoundingClientRect(); return Math.max(vb.w/r.width, vb.h/r.height); };
    function zoom(f, cx, cy){
      cancelAnimationFrame(anim);
      const r=svgEl.value.getBoundingClientRect(), k=unit();
      const px=vb.x+(cx-r.left-(r.width-vb.w/k)/2)*k, py=vb.y+(cy-r.top-(r.height-vb.h/k)/2)*k;  // the point under the pointer stays put
      const w=Math.min(Math.max(vb.w*f, 2), lay.value.root._w*4), s=w/vb.w;
      Object.assign(vb, {x:px-(px-vb.x)*s, y:py-(py-vb.y)*s, w, h:vb.h*s});
    }
    function onWheel(e){ e.preventDefault(); hover.value=null; zoom(Math.exp(e.deltaY*.0015), e.clientX, e.clientY); }
    function onDown(e){ ptrs.set(e.pointerId, {x:e.clientX, y:e.clientY}); moved=0; hover.value=null; if (ptrs.size===2) { const [a,b]=[...ptrs.values()]; pinch=Math.hypot(a.x-b.x,a.y-b.y); } }
    function onMove(e){
      const p=ptrs.get(e.pointerId); if (!p) return hoverAt(e);
      cancelAnimationFrame(anim);
      if (ptrs.size===2) {
        ptrs.set(e.pointerId, {x:e.clientX, y:e.clientY});
        const [a,b]=[...ptrs.values()], d=Math.hypot(a.x-b.x,a.y-b.y);
        if (pinch && d) zoom(pinch/d, (a.x+b.x)/2, (a.y+b.y)/2);
        pinch=d; moved=99; return;
      }
      const k=unit(), dx=e.clientX-p.x, dy=e.clientY-p.y;
      moved+=Math.abs(dx)+Math.abs(dy);
      if (moved>4) { vb.x-=dx*k; vb.y-=dy*k; }
      ptrs.set(e.pointerId, {x:e.clientX, y:e.clientY});
    }
    function onUp(e){ ptrs.delete(e.pointerId); if (ptrs.size<2) pinch=0; }
    function onLeave(e){ onUp(e); hover.value=null; }
    function onClick(e){
      if (moved>4) return;
      const bay=e.target.closest('[data-bay]');
      if (bay && bay.getAttribute('data-lv')) return actions.open2DModalLevel(bay.getAttribute('data-bay'), bay.getAttribute('data-lv'));
      if (bay) return actions.open2DModal(bay.getAttribute('data-bay'));
      const box=e.target.closest('[data-id]');
      if (box) zoomTo(box);
      sel.value = box ? box.getAttribute('data-id') : null;
    }
    function onDbl(e){
      const box=e.target.closest('[data-id]');
      const id=box && box.getAttribute('data-id');
      if (id && id!==lay.value.root.id && lay.value.nodes[id]) open(nodeItem(lay.value.nodes[id]));
    }

    return { pinsAt, store, actions, view, flash, open, setMode, mode, bins, binShow, racks, binText, binHit, lvShort, lvPaint, fillClr, lvColor, lvQty, lvTag, lvHasStock, typeClr, typeName, shortWh, fmtUoms, qtyByUom,
      TYPE_CLR, prof, legendItems, lvNote, toneBg, shown, more, TILES, svgEl, vb, planSvg, selItem, fit, onWheel, onDown, onMove, onUp, onLeave, onClick, onDbl, hover, zoomBy, scaleBar, sel };
  },
  template: `
    <div id="wt-view2d" :style="{display:store.curView==='2d'?'block':'none'}">
      <div v-if="!view" class="wt-g-empty">Pick a warehouse in the tree.</div>
      <div v-else :class="['wt-g-wrap', mode!=='plan'?'cards':'']">
        <NavBar v-if="store.curView==='2d'" where="2d"/>
        <div class="wt-g-head">
          <div class="wt-g-title">
            <h2>{{view.root.label}}</h2>
            <span class="wt-g-chip" :style="{'--c':typeClr(view.root.type)}">{{typeName(view.root.type, view.root.ws, view.root.isGroup)}}</span>
          </div>
          <div class="wt-g-modes">
            <button :class="{on:mode==='cards'}" @click="setMode('cards')">▦ Cards</button>
            <button :class="{on:mode==='plan'}" @click="setMode('plan')">⌗ Plan</button>
            <button v-if="bins" :class="{on:mode==='bins'}" @click="setMode('bins')">▤ Bins</button>
          </div>
        </div>
        <div v-if="view.kpis.length" class="wt-g-kpis">
          <div v-for="k in view.kpis" :key="k.label" class="wt-g-kpi"><b :style="k.clr?{color:k.clr}:null">{{k.v}}</b><span>{{k.label}}</span></div>
        </div>
        <div class="wt-g-legend">
          <span class="wt-g-lg-t">Type</span>
          <span v-for="(c,t) in TYPE_CLR" :key="t"><i class="ring" :style="{'--c':c}"></i>{{L(t, false, view.root.ws)}}</span>
          <ColorBy v-if="(prof(view.root.ws).views||[]).length"/><span v-else class="wt-g-lg-t">Fill</span>
          <span v-for="x in legendItems()" :key="x.label"><i :style="{background:x.color}"></i>{{x.label}}</span>
          <span><i class="e"></i>Empty</span>
        </div>

        <div v-if="mode==='bins'" :key="'b'+view.root.id" class="wt-b-racks">
          <div class="wt-g-modes wt-b-show">
            <button v-for="(t,k) in {all:'All', empty:'Empty', stock:'With stock'}" :key="k" :class="{on:binShow===k}" @click="binShow=k">{{t}}</button>
          </div>
          <div v-if="!racks.length" class="wt-g-empty">No {{l('Slot', true, view.root.ws)}} inside {{view.root.label}}.</div>
          <section v-for="r in racks.slice(0, shown)" :key="r.key" class="wt-b-rack">
            <h3>{{r.name}}<span>{{r.total-r.used}} of {{r.total}} empty</span></h3>
            <div class="wt-b-front">
              <div v-for="sl in r.slots" :key="sl.wh" class="wt-b-col">
                <button v-for="lv in [...sl.levels].reverse()" :key="lv.wh" :data-lv="lv.wh" :class="['wt-b-bin', lvPaint(lv).on?'':'empty', binHit(lv, sl)?'':'dim']"
                  :style="lvPaint(lv).on?{'--c':lvPaint(lv).hex}:null" @click="actions.open2DModalLevel(sl.wh, lv.wh)"
                  :title="(sl.label||shortWh(sl.wh))+' › '+lvShort(lv, sl)+' · '+(lvHasStock(lv)?fmtUoms(qtyByUom([lv]), 3):'Empty')+(lvNote(lv)?' · '+lvNote(lv):'')">
                  <small>{{lvShort(lv, sl)}}<template v-if="pinsAt(lv.wh).length"> ⚠</template></small>
                  <b>{{binText(lv)||'—'}}</b>
                  <span v-if="lvHasStock(lv) && bins.shows!=='Quantity'">{{lvQty(lv)}}</span>
                </button>
                <div class="wt-b-name">{{sl.label||shortWh(sl.wh)}}</div>
              </div>
            </div>
          </section>
          <div v-if="shown<racks.length" ref="more" class="wt-g-zone wt-g-loadmore">Showing {{shown}} of {{racks.length}} · scroll for more</div>
        </div>
        <div v-else-if="mode!=='plan'" :key="view.root.id" :class="['wt-g-grid', store.navDir?'go-'+store.navDir:'']">
          <div v-if="!view.cards.length" class="wt-g-empty">Nothing inside {{view.root.label}}.</div>
          <template v-for="(c,i) in view.cards.slice(0, shown)" :key="c.id">
            <div v-if="c.group && c.group!==(view.cards[i-1]||{}).group" class="wt-g-zone">{{c.group}}<span>{{view.counts[c.group]}}</span></div>
            <div :data-card="c.id" :class="['wt-g-card', c.tone?'f-'+c.tone:'', flash===c.id?'wt-g-flash':'', c.st.used?'':'quiet', c.st.hit?'':'dim']" :style="{'--c':typeClr(c.type), ...toneBg(c.tone)}">
              <div class="wt-g-card-hd" role="button" tabindex="0" @click="open(c)" @keydown.enter="open(c)" :title="c.kind==='bay'?'Open the stock':'Open '+c.label">
                <span class="wt-g-chip" :style="{'--c':typeClr(c.type)}">{{typeName(c.type, c.ws, c.isGroup)}}</span>
                <span class="wt-g-name">{{c.label}}</span>
                <span class="wt-g-go">{{c.kind==='bay'?'◫':'›'}}</span>
              </div>
              <div class="wt-g-stats">
                <span v-if="c.kind!=='bay'">{{c.kids.length}} inside</span>
                <span v-if="c.st.bays && c.kind!=='bay'">{{c.st.used}}/{{c.st.bays}} {{l('Slot', true, c.ws)}} with stock</span>
                <span v-if="c.kind==='bay'">{{c.st.used?fmtUoms(qtyByUom(c.slot.levels),2):'Empty'}}</span>
                <span v-if="c.st.fill!=null && c.st.used" :style="{color:fillClr(c.st), fontWeight:700}">{{c.st.fill}}% full</span>
              </div>
              <div class="wt-g-bar"><i :style="{width:(c.st.fill||0)+'%', background:fillClr(c.st)}"></i></div>
              <div v-if="c.kind==='bay'" class="wt-2d-levels">
                <div v-for="lv in [...c.slot.levels].reverse()" :key="lv.wh" :data-lv="lv.wh" class="wt-2d-lv-row" @click.stop="actions.open2DModalLevel(c.id, lv.wh)">
                  <div class="wt-2d-lv-dot" :style="{background:lvColor(lv)}"></div>
                  <span class="wt-g-chip sm" :style="{'--c':typeClr('Level')}">{{L('Level', false, c.ws)}}</span>
                  <div class="wt-2d-lv-name">{{lv.label.split('/').pop()}}</div>
                  <div class="wt-2d-lv-qty" :style="{color:lvHasStock(lv)?lvColor(lv):'var(--wt-text3)'}" :title="(lv.serials||[]).map(x=>x.sn).join(', ')">
                    {{lvHasStock(lv)?(lvTag(lv)||lvQty(lv)):'—'}}
                  </div>
                  <span v-for="b in (lv.badges||[])" :key="b.label" :class="['wt-badge', b.color]">{{b.label}}</span>
                  <span v-if="pinsAt(lv.wh).length" class="wt-badge orange" :title="pinsAt(lv.wh).map(p=>p.type).join(', ')">⚠ {{pinsAt(lv.wh)[0].type}}</span>
                </div>
              </div>
              <div v-else-if="c.kids.length" class="wt-g-tiles">
                <div v-for="k in c.kids.slice(0, TILES)" :key="k.id" :class="['wt-g-tile', k.tone?'f-'+k.tone:'', k.st.hit?'':'dim']"
                  :style="{'--c':typeClr(k.type), ...toneBg(k.tone)}" role="button" tabindex="0" @click="open(k)" @keydown.enter="open(k)"
                  :title="typeName(k.type,k.ws,k.isGroup)+' · '+k.label+(k.st.bays?' · '+k.st.used+'/'+k.st.bays+' with stock':'')">
                  <span class="wt-g-tile-name">{{k.label}}</span>
                  <span class="wt-g-tile-meta">{{k.kind==='bay' ? (k.st.used?fmtUoms(qtyByUom(k.slot.levels),1):'—') : typeName(k.type,k.ws,k.isGroup)+(k.st.bays?' · '+k.st.used+'/'+k.st.bays:'')}}</span>
                </div>
                <div v-if="c.kids.length>TILES" class="wt-g-tile wt-g-more" role="button" tabindex="0" @click="open(c)" @keydown.enter="open(c)">
                  <span class="wt-g-tile-name">+{{c.kids.length-TILES}} more</span><span class="wt-g-tile-meta">Open to see all</span>
                </div>
              </div>
            </div>
          </template>
          <div v-if="shown<view.cards.length" ref="more" class="wt-g-zone wt-g-loadmore">Showing {{shown}} of {{view.cards.length}} · scroll for more</div>
        </div>

        <div v-else class="wt-g-plan">
          <svg ref="svgEl" :viewBox="vb.x+' '+vb.y+' '+vb.w+' '+vb.h" preserveAspectRatio="xMidYMid meet"
            @wheel="onWheel" @pointerdown="onDown" @pointermove="onMove" @pointerup="onUp" @pointercancel="onUp" @pointerleave="onLeave"
            @click="onClick" @dblclick="onDbl" v-html="planSvg"></svg>
          <div class="wt-g-zoom">
            <button @click="zoomBy(.6)" title="Zoom in">+</button>
            <button @click="zoomBy(1/.6)" title="Zoom out">−</button>
            <button @click="fit(true); sel=null" title="Fit the whole plan">⤢</button>
          </div>
          <div v-if="hover" class="wt-g-tip" :style="{left:hover.x+'px', top:hover.y+'px'}">
            <div class="wt-g-tip-hd"><span class="wt-g-chip sm" :style="{'--c':typeClr(hover.it.type)}">{{typeName(hover.it.type, hover.it.ws, hover.it.isGroup)}}</span><b>{{hover.it.label}}</b></div>
            <div v-if="hover.it.kind==='lv'">{{lvHasStock(hover.it.lv) ? (lvTag(hover.it.lv) ? lvTag(hover.it.lv)+' · ' : '')+fmtUoms(qtyByUom([hover.it.lv]), 3) : 'Empty'}}</div>
            <div v-if="hover.it.kind==='lv' && lvNote(hover.it.lv)">{{store.colorBy}}: {{lvNote(hover.it.lv)}}</div>
            <div v-else-if="hover.it.kind==='bay'">{{hover.it.st.used ? fmtUoms(qtyByUom(hover.it.slot.levels), 3) : 'Empty'}}</div>
            <div v-else-if="hover.it.st.bays">{{hover.it.st.used}}/{{hover.it.st.bays}} {{l('Slot', true, hover.it.ws)}} with stock</div>
            <div v-else>No {{l('Slot', true, hover.it.ws)}} inside</div>
            <template v-if="hover.it.st.fill!=null && hover.it.st.used">
              <div class="wt-g-bar"><i :style="{width:Math.min(hover.it.st.fill,100)+'%', background:fillClr(hover.it.st)}"></i></div>
              <div :style="{color:fillClr(hover.it.st), fontWeight:700}">{{hover.it.st.fill}}% full</div>
            </template>
            <div class="wt-g-tip-ft">{{hover.it.kind!=='node' ? 'Click to open the stock' : 'Click to zoom · double-click to open'}}</div>
          </div>
          <div v-if="scaleBar" class="wt-g-scale"><i :style="{width:scaleBar.px+'px'}"></i>{{scaleBar.label}}</div>
          <div v-if="selItem" class="wt-g-sel">
            <span class="wt-g-chip" :style="{'--c':typeClr(selItem.type)}">{{typeName(selItem.type, selItem.ws, selItem.isGroup)}}</span>
            <b>{{selItem.label}}</b>
            <span v-if="selItem.st.bays">{{selItem.st.used}}/{{selItem.st.bays}} {{l('Slot', true, selItem.ws)}} with stock</span>
            <span v-if="selItem.st.fill!=null" :style="{color:fillClr(selItem.st), fontWeight:700}">{{selItem.st.fill}}% full</span>
            <button @click="open(selItem)">Open ›</button>
          </div>
          <div class="wt-g-hint">Drag to move · wheel or pinch to zoom · click to zoom in · double-click to open</div>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: View3D  (Three.js canvas + event wiring)
───────────────────────────────────────────────────────────── */
const View3D = defineComponent({
  name: 'View3D',
  components: { NavBar },
  setup(){
    onMounted(()=>{
      const canvas=document.getElementById('wt-c');
      const cwEl=document.getElementById('wt-cw');
      engine.init(canvas, cwEl);
      engine.bindMouse(cwEl,
        // hover
        (d, x, y)=>{
          if (!d){ store.ttVisible=false; return; }
          store.ttVisible=true;
          store.ttData=d;
          const tw=180;
          store.ttX=x+tw>cwEl.clientWidth?x-tw-12:x+12;
          store.ttY=y>160?y-110:y+10;
        },
        // click — single: highlight + side panel only | double: open full item modal
        (d, wasSel, isDouble)=>{
          if (isDouble) {
            // Double click → open full item modal
            engine.highlight(lvKey(d.slot,d.lv));
            actions.openDP(d);
            actions.openItemModal(d);
          } else {
            // Single click → highlight + side panel only
            engine.highlight(wasSel?null:lvKey(d.slot,d.lv));
            if (wasSel){ actions.closeDP(); }
            else { actions.openDP(d); actions.closeItemModal(); }
          }
        }
      );
    });
    let moveInterval = null;
    function startMove(dir) {
      stopMove();
      const move = () => {
        if (dir==='fwd')   engine.moveAisle(1,0,0,0);
        if (dir==='back')  engine.moveAisle(-1,0,0,0);
        if (dir==='left')  engine.moveAisle(0,-1,0,0);
        if (dir==='right') engine.moveAisle(0,1,0,0);
      };
      move();
      moveInterval = setInterval(move, 80);
    }
    function stopMove() {
      if (moveInterval) { clearInterval(moveInterval); moveInterval=null; }
    }
    return { store, engine, startMove, stopMove };
  },
  template: `
    <div id="wt-cw" :style="{display:store.curView==='3d'?'block':'none'}">
      <canvas id="wt-c"></canvas>
      <NavBar v-if="store.curView==='3d'" where="3d"/>
      <div id="wt-aisle-ctrl" :class="store.aisleMode?'show':''">
        <div id="wt-aisle-hint">Drag to look · WASD or buttons to move</div>
        <div class="wt-aisle-pad">
          <div class="wt-aisle-key empty"></div>
          <div class="wt-aisle-key"
            @mousedown="startMove('fwd')" @mouseup="stopMove()" @mouseleave="stopMove()"
            @touchstart.prevent="startMove('fwd')" @touchend.prevent="stopMove()">▲</div>
          <div class="wt-aisle-key empty"></div>
          <div class="wt-aisle-key"
            @mousedown="startMove('left')" @mouseup="stopMove()" @mouseleave="stopMove()"
            @touchstart.prevent="startMove('left')" @touchend.prevent="stopMove()">◄</div>
          <div class="wt-aisle-key"
            @mousedown="startMove('back')" @mouseup="stopMove()" @mouseleave="stopMove()"
            @touchstart.prevent="startMove('back')" @touchend.prevent="stopMove()">▼</div>
          <div class="wt-aisle-key"
            @mousedown="startMove('right')" @mouseup="stopMove()" @mouseleave="stopMove()"
            @touchstart.prevent="startMove('right')" @touchend.prevent="stopMove()">►</div>
        </div>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: Loading Overlay
───────────────────────────────────────────────────────────── */
const Toast = defineComponent({
  name: 'Toast',
  setup(){ return {store}; },
  template: `
    <div id="wt-toast" v-if="store.toast"
      :style="{background:{red:'#b91c1c',orange:'#c2410c',green:'#15803d'}[store.toast.indicator]||'#334155'}">
      {{store.toast.message}}
    </div>
  `,
});

const MoveItem = defineComponent({
  name: 'MoveItem',
  setup(){
    const m = computed(()=> store.mv);
    const places = computed(()=> !store.mv ? [] : store.slots.flatMap(slot=>slot.levels
      .filter(lv=>lv.wh!==store.mv.lv.wh || store.mv.it.t)
      .map(lv=>({wh:lv.wh, name:zoneLabel(slot)+slot.label+' · '+shortWh(lv.wh)}))));
    const max = computed(()=>{
      const mv=store.mv, i=mv && mv.info;
      if (!i) return 0;
      return i.has_batch_no && !i.has_serial_no ? (i.batches.find(b=>b.name===mv.batch)||{free:0}).free : i.free;
    });
    const qty = computed(()=> store.mv && store.mv.info && store.mv.info.has_serial_no ? store.mv.serials.length : parseFloat(store.mv && store.mv.qty)||0);
    const ready = computed(()=> !!(store.mv && store.mv.target && (store.mv.it.tote || (store.mv.info && qty.value>0 && qty.value<=max.value))));
    const box = ref(null);
    watch(()=>store.mv && (store.mv.info || store.mv.it.tote), (i)=>{ if (i) nextTick(()=>{
      const el=box.value && (store.mv.it.tote && store.mv.target ? box.value.querySelector('.wt-setup-btn-primary') : box.value.querySelectorAll('select,input')[store.mv && store.mv.target?1:0]);
      if (el) el.focus();
    }); });
    return { store, actions, m, places, max, qty, ready, box, fmt, shortWh };
  },
  template: `
    <div v-if="store.mvDrag" class="wt-mv-chip" :style="{left:store.mvDrag.x+'px', top:store.mvDrag.y+'px'}">
      <b>{{store.mvDrag.it.c}}</b><span>{{store.mvDrag.over ? '→ '+store.mvDrag.over.slot.label+' · '+store.mvDrag.over.lv.label : 'Drop it on a '+l('Level')}}</span>
    </div>
    <div v-if="m" id="wt-mv-ov" @click.self="store.mv=null">
      <form id="wt-mv-box" ref="box" role="dialog" aria-modal="true" :aria-label="m.it.tote ? 'Move tote' : 'Move item'" @submit.prevent="ready && !m.saving && actions.doMove()">
        <div class="wt-mv-h">Move {{m.it.c}}</div>
        <div class="wt-mv-sub">{{m.it.n}} · from {{m.slot.label}} · {{m.lv.label}}<span v-if="m.it.t"> · tote {{m.it.t}}</span></div>
        <div v-if="!m.info && !m.error && !m.it.tote" class="wt-mv-sub" role="status">Reading the stock…</div>
        <label v-if="m.info || m.it.tote">To
          <select v-model="m.target" required><option value="" disabled>Choose a {{l('Level')}}</option><option v-for="p in places" :key="p.wh" :value="p.wh">{{p.name}}</option></select></label>
        <template v-if="m.info">
          <fieldset v-if="m.info.has_serial_no"><legend>Serial nos ({{m.serials.length}} chosen)</legend>
            <label v-for="s in m.info.serials" :key="s" class="chk"><input type="checkbox" :value="s" v-model="m.serials"> {{s}}</label></fieldset>
          <template v-else>
            <label v-if="m.info.has_batch_no">Batch
              <select v-model="m.batch" required @change="m.qty=max"><option value="" disabled>Choose a batch</option>
                <option v-for="b in m.info.batches" :key="b.name" :value="b.name" :disabled="!b.free">{{b.name}} · {{fmt(b.free)}} free{{b.expiry?' · expires '+b.expiry:''}}</option></select></label>
            <label>Quantity ({{m.info.stock_uom}})<input type="number" inputmode="decimal" step="any" min="0" :max="max" v-model="m.qty" required></label>
          </template>
          <div class="wt-mv-sub">{{fmt(m.info.have)}} {{m.info.stock_uom}} here, {{fmt(m.info.free)}} free to move.<span v-if="m.info.free<m.info.have"> The rest is promised to orders, picks or holds.</span></div>
          <div v-if="qty>max && (m.batch || !m.info.has_batch_no || m.info.has_serial_no)" class="wt-mv-err" role="alert">Only {{fmt(max)}} can be moved.</div>
        </template>
        <div v-if="m.error" class="wt-mv-err" role="alert">{{m.error}}</div>
        <div class="wt-mv-sub">{{m.it.tote ? 'Everything in the tote goes with it. Its stock stays booked in the tote.' : 'This posts a stock transfer in ERPNext.'}}</div>
        <div class="wt-mv-ft">
          <button type="button" class="wt-setup-btn" @click="store.mv=null">Cancel</button>
          <button class="wt-setup-btn wt-setup-btn-primary" :disabled="!ready || m.saving">{{m.saving ? 'Moving…' : 'Move'}}</button>
        </div>
      </form>
    </div>
  `,
});

const Loading = defineComponent({
  name: 'Loading',
  setup(){ return {store}; },
  template: `
    <div class="wt-loading" v-if="store.loading">
      <div class="wt-spinner"></div>
      <div class="wt-loading-text">Loading warehouse data…</div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: AislePicker
───────────────────────────────────────────────────────────── */
const AislePicker = defineComponent({
  name: 'AislePicker',
  setup(){ return { store, actions }; },
  template: `
    <div id="wt-aisle-picker" v-if="store.aislePickerOpen" @click.self="store.aislePickerOpen=false">
      <div id="wt-aisle-picker-box">
        <div class="wt-aisle-picker-title">👁 Choose an Aisle</div>
        <div class="wt-aisle-picker-sub">Select which aisle gap to walk through</div>
        <button v-for="(gap, i) in store.aisleGaps" :key="i"
          class="wt-aisle-gap-btn"
          @click="actions.enterAisleGap(i)">
          <span class="wt-aisle-gap-icon">🚶</span>
          {{gap.label}}
        </button>
        <button class="wt-aisle-cancel" @click="store.aislePickerOpen=false">Cancel</button>
      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   COMPONENT: SetupWizard
   Scans the customer's existing Warehouse parent_warehouse tree
   by depth (no relabeling) and lets a System Manager assign a
   Building/Floor/Zone/Slot/Level role per depth level, or builds
   a new building, floor and racks from a few numbers.
───────────────────────────────────────────────────────────── */
const SetupWizard = defineComponent({
  name: 'SetupWizard',
  setup(){
    let t;
    const preview = ()=>{ store.setupPreview=null; clearTimeout(t); t=setTimeout(actions.previewLayout, 400); };
    const ready = computed(()=> store.setupPreview && !store.setupPreview.problem);
    const roleIcon = { Building:'🏢', Floor:'🗂️', Zone:'🧭', Slot:'📦', Level:'🧱', Tote:'🧺' };
    return { store, actions, roleIcon, preview, ready };
  },
  template: `
    <div id="wt-setup" :class="store.setupOpen?'over':''">
      <div id="wt-setup-card">

        <div class="wt-setup-steps">
          <div class="wt-setup-step">
            <div :class="['wt-setup-dot', store.setupStep>1?'done':'active']">{{store.setupStep>1?'✓':'1'}}</div>
            <span class="wt-setup-label">Start</span>
          </div>
          <div :class="['wt-setup-line', store.setupStep>1?'done':'']"></div>
          <div class="wt-setup-step">
            <div :class="['wt-setup-dot', store.setupStep>2?'done':(store.setupStep===2?'active':'todo')]">{{store.setupStep>2?'✓':'2'}}</div>
            <span class="wt-setup-label">{{store.setupMode==='map' ? 'Map levels' : 'Describe it'}}</span>
          </div>
          <div :class="['wt-setup-line', store.setupStep>2?'done':'']"></div>
          <div class="wt-setup-step">
            <div :class="['wt-setup-dot', store.setupStep===3?'active':'todo']">3</div>
            <span class="wt-setup-label">Done</span>
          </div>
        </div>

        <template v-if="store.setupStep===1">
          <div class="wt-setup-h3">Set up your warehouse map</div>
          <div class="wt-setup-sub">How would you like to start?</div>
          <button class="wt-setup-row wt-setup-choice" @click="actions.setupChoose('new')">
            <span class="wt-setup-icon">🏗️</span>
            <span class="wt-setup-info"><span class="wt-setup-name">Create a new layout</span>
              <span class="wt-setup-meta">Say how many racks you have. The building, floor and every shelf are created for you.</span></span>
          </button>
          <button class="wt-setup-row wt-setup-choice" @click="actions.setupChoose('map')">
            <span class="wt-setup-icon">🗂️</span>
            <span class="wt-setup-info"><span class="wt-setup-name">Use my existing warehouses</span>
              <span class="wt-setup-meta">Your racks and shelves are already warehouses in ERPNext. Say which is which; nothing is renamed or moved.</span></span>
          </button>
        </template>

        <form v-else-if="store.setupStep===2 && store.setupMode==='new'" @submit.prevent="ready && actions.createLayout()" @input="preview" @change="preview">
          <div class="wt-setup-h3">Describe the {{l('Floor')}}</div>
          <div class="wt-setup-sub">You can move racks and change limits on the map later.</div>
          <div class="wt-setup-form">
            <label v-if="store.whCompanies.length>1" class="wide">Company
              <select v-model="store.setupNew.company"><option v-for="c in store.whCompanies" :key="c.name" :value="c.name">{{c.name}}</option></select></label>
            <label>{{L('Building')}}<input v-model="store.setupNew.building" required></label>
            <label>{{L('Floor')}}<input v-model="store.setupNew.floor" required placeholder="e.g. First Floor"></label>
            <label class="wide">Racks<input v-model="store.setupNew.bays" required placeholder="e.g. E-H">
              <small>One name per rack: a range or a list, such as A-D or A,B,F. Each name is used once per company.</small></label>
            <label>Positions along each rack<input type="number" min="1" v-model.number="store.setupNew.rows" required></label>
            <label>Shelves high<input type="number" min="1" v-model.number="store.setupNew.tiers" required></label>
            <label>Each shelf holds up to<input type="number" min="0" step="any" v-model.number="store.setupNew.capacity" placeholder="optional"></label>
            <label>Unit<select v-model="store.setupNew.uom" :required="!!store.setupNew.capacity"><option value="">–</option><option v-for="u in store.whUomOptions" :key="u" :value="u">{{u}}</option></select></label>
          </div>
          <div class="wt-setup-hint" role="status">
            <span v-if="store.setupPreview && store.setupPreview.problem">⚠️ {{store.setupPreview.problem}}</span>
            <span v-else-if="ready">{{store.setupPreview.new_building ? 'Creates' : 'Adds to '+store.setupNew.building+':'}}
              {{store.setupPreview.slots}} {{l('Slot', store.setupPreview.slots!==1)}} and {{store.setupPreview.levels}} {{l('Level', store.setupPreview.levels!==1)}}, named {{store.setupPreview.sample.join(', ')}}.</span>
            <span v-else>Fill in the fields to see what will be created.</span>
          </div>
          <div class="wt-setup-actions">
            <button type="button" class="wt-setup-btn" @click="actions.setupGoBack()">{{store.setupOpen ? 'Cancel' : '← Back'}}</button>
            <button class="wt-setup-btn wt-setup-btn-primary" :disabled="!ready || store.setupSaving">{{store.setupSaving ? 'Creating…' : 'Create layout'}}</button>
          </div>
        </form>

        <template v-else-if="store.loading && !store.setupScan">
          <div class="wt-setup-empty">
            <div class="wt-setup-empty-icon">⏳</div>
            <div class="wt-setup-h3">Scanning your warehouses…</div>
            <div class="wt-setup-sub">Reading your existing warehouse tree. Nothing is changed yet.</div>
          </div>
        </template>

        <template v-else-if="store.setupScan && !store.setupScan.depths.length">
          <div class="wt-setup-empty">
            <div class="wt-setup-empty-icon">📭</div>
            <div class="wt-setup-h3">No warehouses found</div>
            <div class="wt-setup-sub">Go back and create a new layout instead.</div>
            <button class="wt-setup-btn" @click="actions.setupGoBack()">← Back</button>
          </div>
        </template>

        <template v-else-if="store.setupStep===2 && store.setupScan">
          <div class="wt-setup-h3">Map your warehouse hierarchy</div>
          <div class="wt-setup-sub">We found your existing warehouse tree below. Assign a role to each depth — no warehouses will be renamed or moved.</div>
          <div class="wt-setup-hint">
            <span>ℹ️</span>
            <span>Pick the levels that represent physical storage. Choose "Skip level" for any depth that doesn't apply — for example a level used only for accounting grouping.</span>
          </div>

          <div v-for="d in store.setupScan.depths" :key="d.depth" class="wt-setup-row" :style="{marginLeft:(Math.min(d.depth-1,4)*16)+'px'}">
            <div class="wt-setup-icon">{{roleIcon[store.setupMapping[d.depth]] || '➖'}}</div>
            <div class="wt-setup-info">
              <div class="wt-setup-name">{{d.sample_names.slice(0,3).join(', ')}}<span v-if="d.count>3">…</span></div>
              <div class="wt-setup-meta">depth {{d.depth}} · {{d.count}} warehouse{{d.count===1?'':'s'}}{{d.is_leaf?' · leaf nodes':''}}</div>
            </div>
            <select class="wt-setup-select"
              :value="store.setupMapping[d.depth] || 'Skip'"
              @change="actions.setMappingRole(d.depth, $event.target.value)">
              <option value="Building">{{L('Building')}}</option>
              <option value="Floor">{{L('Floor')}}</option>
              <option value="Zone">{{L('Zone')}} (can repeat)</option>
              <option value="Slot">{{L('Slot')}}</option>
              <option value="Level">{{L('Level')}}</option>
              <option value="Skip">Skip level</option>
            </select>
          </div>

          <div class="wt-setup-actions">
            <button class="wt-setup-btn" @click="actions.setupGoBack()">← Back</button>
            <button class="wt-setup-btn wt-setup-btn-primary" :disabled="store.setupSaving" @click="actions.confirmMapping()">
              {{store.setupSaving?'Saving…':'Continue →'}}
            </button>
          </div>
        </template>

        <template v-else-if="store.setupStep===3">
          <div class="wt-setup-h3">You're all set</div>
          <div class="wt-setup-sub">{{!store.setupMade ? "Your warehouse hierarchy has been mapped. Here's what we configured:"
            : store.setupMade.queued ? 'The shelves are being created in the background. Refresh the map in a few minutes to see them all:' : 'Your layout is ready:'}}</div>

          <div class="wt-setup-summary-grid">
            <div class="wt-setup-stat">
              <div class="wt-setup-stat-val">{{store.setupSummary?.Building || 0}}</div>
              <div class="wt-setup-stat-lbl">{{L('Building', 1)}}</div>
            </div>
            <div class="wt-setup-stat">
              <div class="wt-setup-stat-val">{{store.setupSummary?.Floor || 0}}</div>
              <div class="wt-setup-stat-lbl">{{L('Floor', 1)}}</div>
            </div>
            <div class="wt-setup-stat">
              <div class="wt-setup-stat-val">{{store.setupSummary?.Slot || 0}}</div>
              <div class="wt-setup-stat-lbl">{{L('Slot', 1)}}</div>
            </div>
            <div class="wt-setup-stat">
              <div class="wt-setup-stat-val">{{store.setupSummary?.Level || 0}}</div>
              <div class="wt-setup-stat-lbl">{{L('Level', 1)}}</div>
            </div>
          </div>

          <div class="wt-setup-hint">
            <span>💡</span>
            <span>You can fine-tune {{l('Slot')}} positions any time from "Edit {{l('Floor')}} plan", and configure per-UOM capacity from "Configure {{l('Slot')}}" in the sidebar.</span>
          </div>

          <div class="wt-setup-actions">
            <span></span>
            <button class="wt-setup-btn wt-setup-btn-primary" @click="actions.finishSetup()">Open Warehouse Map →</button>
          </div>
        </template>

      </div>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   ROOT APP COMPONENT
───────────────────────────────────────────────────────────── */
const App = defineComponent({
  name: 'WarehouseTheatreVue',
  components: { Sidebar, TopBar, BottomBar, Tooltip, MapPanel, DetailPanel, ListPanel, Live, Wall, ItemModal, ConfigModal, FloorPlanModal, WarehouseManageModal, WarehouseFormModal, WarehouseDeleteConfirm, View3D, View2D, Loading, AislePicker, SetupWizard, MoveItem, Toast },
  setup(){
    onMounted(async ()=>{
      // Keyboard shortcuts
      document.addEventListener('keydown', e=>{
        if (e.key==='Escape' && appVisible()){
          if (store.searchOpen) { store.searchOpen=false; return; }
          if (store.mv) { store.mv=null; return; }
          actions.closeDP();
          actions.closeCfg();
          actions.closeItemModal();
          actions.fpClose();
          actions.clearSearch();
          if (store.whDeleteTarget) actions.cancelDeleteWh();
          else if (store.whFormOpen) actions.closeWhForm();
          else if (store.whManageOpen) actions.closeWhManage();
          store.sidebarOpen=false;
        }
      });
      await actions.checkSetup();
      if (store.setupComplete) {
        await actions.loadGroups();
      }
      // Live refresh of the open floor when stock moves
      if (window.frappe && frappe.realtime) {
        let t;
        frappe.realtime.on('wt3d_stock_changed', data=>{
          if (!store.curGrp || !(data.floors||[]).includes(store.curGrp.id)) return;
          clearTimeout(t);
          t = setTimeout(()=>{ if (appVisible()) actions.refreshCurrentFloor(); }, 1500);
        });
      } else {
        setInterval(()=>{ if (!document.hidden && appVisible()) actions.refreshCurrentFloor(); }, POLL_MS);
      }
    });
    return { store };
  },
  template: `
    <div id="wt-app" :class="[store.isDark?'dark':'light', store.mvDrag?'moving':'', store.wall?'wall':'']">
      <template v-if="store.setupChecking">
        <div class="wt-loading" style="position:relative;height:100%">
          <div class="wt-spinner"></div>
          <div class="wt-loading-text">Loading Warehouse Map…</div>
        </div>
      </template>
      <template v-else-if="!store.setupComplete">
        <SetupWizard/>
        <Toast/>
      </template>
      <template v-else>
        <Sidebar/>
        <View3D/>
        <View2D/>
        <TopBar/>
        <BottomBar/>
        <Tooltip/>
        <MapPanel/>
        <DetailPanel/>
        <ListPanel/>
        <Live/>
        <Wall v-if="store.wall"/>
        <ItemModal/>
        <ConfigModal/>
        <FloorPlanModal/>
        <WarehouseManageModal/>
        <WarehouseFormModal/>
        <WarehouseDeleteConfirm/>
        <AislePicker/>
        <SetupWizard v-if="store.setupOpen"/>
        <MoveItem/>
        <Toast/>
        <Loading/>
      </template>
    </div>
  `,
});

/* ─────────────────────────────────────────────────────────────
   PUBLIC API  (same interface as wt-app.js)
───────────────────────────────────────────────────────────── */
window.WarehouseTheatre3D = {
  engine, store, actions,  // for the browser console and UI tests
  goTo(hit) { if (store.ready) actions.goToHit(hit); else store.pendingHit = hit; },  // {floor, slot, warehouse, view}
  init(mountId) {
    // Inject CSS once
    if (!document.getElementById('wt-style')) {
      const style = document.createElement('style');
      style.id = 'wt-style';
      style.textContent = CSS;
      document.head.appendChild(style);
    }
    // Mount Vue app
    setTimeout(()=>{
      const app = createApp(App);
      Object.assign(app.config.globalProperties, { L, l });  // role labels in every template
      app.mount('#'+mountId);
    }, 80);
  }
};

})();
