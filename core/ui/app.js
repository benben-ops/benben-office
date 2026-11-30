/* ============================================================
   Email-Tasks v3 — APP (rendering + interakcie, žiadny backend)
   ============================================================ */
/* (krok 12b, 16. 11. 2026) súbor rozdelený bez zmeny logiky – tu ostáva základ (pomôcky, stav, filtre, ľavé menu, karta mailu, renderCenter);
   ďalšie časti v poradí načítania (krok 12b, 16. 11. 2026): app_moduly.js, app_pohlady.js, app_nastavenia.js, app_pripady.js, app_mail.js, app_asistent.js, app_start.js */

const $  = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => Array.from(r.querySelectorAll(s));

// 401 guard — pri expirovanej/chýbajúcej session presmeruj na login
const _origFetch = window.fetch.bind(window);
window.fetch = (...a) => _origFetch(...a).then(r => {
  if (r.status === 401) { location.href = '/login.html'; throw new Error('unauthorized'); }
  return r;
});
const esc = s => (s==null?'':String(s)).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));   // 30. 11. 2026 (bezpečnosť O8): aj úvodzovky – esc sa používa aj v atribútoch
// Markdown → bezpečné HTML (marked + DOMPurify, lokálne vendor). Fallback = escaped plain text.
// 30. 11. 2026 (bezpečnosť O2): cudzi = true pre text, ktorý nenapísala aplikácia ani prihlásený používateľ (telo mailu, výstup AI nad cudzím obsahom)
// → bez data-*, style, class, id, name a bez formulárových prvkov, aby text nevedel podstrčiť ovládacie prvky aplikácie.
const MD_CUDZI = { ALLOW_DATA_ATTR:false, FORBID_ATTR:['style','class','id','name'], FORBID_TAGS:['style','form','input','button','select','textarea'], ADD_ATTR:['target'] };
if (window.DOMPurify && DOMPurify.addHook) DOMPurify.addHook('afterSanitizeAttributes', n => { if (n.hasAttribute && n.hasAttribute('target')) n.setAttribute('rel', 'noopener noreferrer'); });
function renderMD(text, cudzi){
  if (text==null || text==='') return '';
  const raw = String(text);
  try {
    if (window.marked && window.DOMPurify) {
      const html = marked.parse(raw, { breaks:true, gfm:true });
      return DOMPurify.sanitize(html, cudzi ? MD_CUDZI : { ADD_ATTR:['target'] });
    }
  } catch(e) { /* fallthrough na plain */ }
  return esc(raw);
}
// ---- Prílohy ----
function fmtSize(b){ b=b||0; if(b<1024) return b+' B'; if(b<1048576) return Math.round(b/1024)+' KB'; return (b/1048576).toFixed(1)+' MB'; }
function attIcon(mime){ mime=mime||''; if(mime.startsWith('image/'))return '🖼️'; if(mime.includes('pdf'))return '📄'; if(mime.includes('word')||mime.includes('opendocument.text'))return '📝'; if(mime.includes('sheet')||mime.includes('excel')||mime.includes('csv'))return '📊'; if(mime.includes('zip')||mime.includes('rar')||mime.includes('compress')||mime.includes('tar'))return '🗜️'; if(mime.startsWith('audio/'))return '🎵'; if(mime.startsWith('video/'))return '🎬'; return '📎'; }
function attachmentsHTML(m){
  const atts = (m && m.attachments) || [];
  if(!atts.length) return '';
  const images = atts.filter(a=>a.is_image);
  const files  = atts.filter(a=>!a.is_image);
  let html = `<div class="modal-atts"><div class="atts-head">${Tx('📎 Prílohy (${atts.length})', {'atts.length': atts.length})}</div>`;
  if(images.length) html += `<div class="atts-imgs">${images.map(a=>
    `<a href="${a.url}" target="_blank" rel="noopener" title="${esc(a.filename)}"><img src="${a.url}" alt="${esc(a.filename)}" loading="lazy"></a>`).join('')}</div>`;
  if(files.length) html += `<div class="atts-files">${files.map(a=>
    `<a class="att-file" href="${a.url}" target="_blank" rel="noopener" download="${esc(a.filename)}"><span class="att-ic">${attIcon(a.mime_type)}</span><span class="att-name">${esc(a.filename)}</span><span class="att-size">${fmtSize(a.size_bytes)}</span></a>`).join('')}</div>`;
  return html + `</div>`;
}

// Triage v2 (12. 10. 2026, plán plan-spravy-ui-v2 §D): selectedMail null = AI panel zatvorený, kým sa nevyberie mail; group = zoskupenie zoznamu
let state = { view:'triage', selectedMail: null, filter:'all', mailState:'unread', search:'', sort:'priority', group:'flat', copOpen:false, casesAll:false, account:null, asstThread:null };
try { const _g = localStorage.getItem('v6.group'); if (_g) state.group = _g; } catch (e) {}
// V6: aktívny pohľad prežije location.reload() po akciách (predtým vždy návrat na Triage)
try { const _v = localStorage.getItem('v6.view'); if (_v) state.view = _v; } catch (e) {}
// Portál (18. 11. 2026): samostatná stránka /portal (ui/portal.html) = rozcestník inštalácie. Prvé otvorenie aplikácie v tejto karte
// (= po prihlásení) alebo príchod s ?vstup=1 začína úvodnou stránkou používateľa; bez výberu (alebo keď ju prehliadač ešte nepozná) ide na Portál.
const VSTUP = /[?&]vstup=1(&|$)/.test(location.search);
try {
  const prve = !location.hash && (VSTUP || sessionStorage.getItem('v6.uvod') !== '1');
  sessionStorage.setItem('v6.uvod', '1');
  if (prve) { const u = localStorage.getItem('v6.uvod.view'); if (u && u !== 'portal') state.view = u; else location.replace('/portal?vstup=1'); }
} catch (e) {}
if (VSTUP) { try { history.replaceState(null, '', location.pathname + location.hash); } catch (e) {} }
{ const _hv = /^#view:([a-z0-9_:-]+)$/.exec(location.hash || ''); if (_hv) { state.view = _hv[1]; try { localStorage.setItem('v6.view', state.view); history.replaceState(null, '', location.pathname); } catch (e) {} } }   // dlaždica Portálu → pohľad
if (location.hash === '#messages') state.view = 'messages';
if (location.hash === '#hlasenia') state.view = 'hlasenia';
if (/^#mod:[a-z0-9_-]+$/.test(location.hash||'')) { state.view = location.hash.slice(1); state.modAuto = state.view; }   // 9. 11. 2026: dlaždica portálu → modul (hlas: automaticky otvorí hlasovú stránku)   // F1 ranný súhrn (6. 11. 2026): odkaz z Telegram správy na stránku Hlásenia (ui/reports.js)   // F10 (12. 10. 2026): priamy odkaz na Správy (widget ⤢, upozornenia)
if (/^#case\//.test(location.hash||'')) { try { state.caseId = decodeURIComponent(location.hash.slice(6)).trim().toLowerCase(); state.view = 'case'; } catch(e){} }   // detail prípadu (upozornenia: office.local/#case/<id>)
if (/^#dok\/[A-Za-z0-9_-]{1,40}$/.test(location.hash||'')) { state.view = 'mod:dokumenty'; state.dokId = location.hash.slice(5); }   // modul Dokumenty (18. 11. 2026): trvalý odkaz na doklad /#dok/<id> (ui/dokumenty.js)
if (/^#hladaj\//.test(location.hash||'')) { try { state.search = decodeURIComponent(location.hash.slice(8)).trim(); if (state.search) state.view = 'search'; history.replaceState(null, '', location.pathname); } catch(e){} }   // 25. 11. 2026: odkaz „Otvoriť všetky“ z mobilu → hľadanie vo všetkých priečinkoch (ui/hladanie.js)
if (state.view === 'search' && !state.search) state.view = 'triage';
if (state.view === 'case' && !state.caseId) state.view = 'cases';
// Multi-account: rozlíšenie účtov v zozname (badge + filter) sa zapne až pri 2+ účtoch
const MULTI_ACCT = (typeof ACCOUNTS!=='undefined' && ACCOUNTS.length>1);
const acctLabel = id => ((typeof ACCOUNTS!=='undefined'?ACCOUNTS:[]).find(a=>a.id===id)||{}).label || '';

/* ---------- FILTRE + HĽADANIE ---------- */
// Predikáty konzistentné s rail-pohľadmi (respond=do, waiting=wait).
const FILTERS = {
  all:   { label:Tx('Všetko'),    fn: () => true },
  crit:  { label:Tx('Kritické'),  fn: m => m.priority==='crit' },
  high:  { label:Tx('Dôležité'),  fn: m => m.priority==='high' },
  do:    { label:Tx('Odpovedať'), fn: m => m.ai_kind==='do' && !['info','noise'].includes(m.priority) },
  wait:  { label:Tx('Čaká', null, 'ui_kostra'),      fn: m => m.ai_kind==='wait' },
  noise: { label:Tx('Šum'),       fn: m => m.priority==='noise' },
  spam:  { label:'Spam/Phishing', fn: m => /phish|spam|podvod|scam/i.test(m.ai_verdict||'') },
  cases: { label:Tx('Prípady'),   fn: m => m.case!=null && m.case!=='' },
  decide:{ label:Tx('Na rozhodnutie'), fn: m => m.unread && !!m.proposal },   // Triage v2: riadok „Dnes" — neprečítané s návrhom AI
  // v7: dynamické filtre podľa návrhu AI (autoproc)
  prop_read: { label:Tx('Navrhnuté na prečítanie'), fn: m => m.proposal && m.proposal.action==='mark_read' },
  prop_arch: { label:Tx('Návrh: archív'),    fn: m => m.proposal && m.proposal.action==='archive' },
  prop_del:  { label:Tx('Návrh: kôš'),       fn: m => m.proposal && m.proposal.action==='delete' },
  prop_pick: { label:Tx('Návrh: vyber akciu'), fn: m => m.proposal && m.proposal.action==='none' },
};
// Skupiny, ktoré majú hromadné „Vymazať odporúčané" (Kôš, istota ≥ 90 %)
const BATCH_DELETE_GROUPS = { noise:Tx('Šum'), spam:'Spam/Phishing' };
const CHIPS = [
  { k:'all', t:Tx('Všetko') }, { k:'crit', t:Tx('🔴 Kritické') }, { k:'high', t:Tx('🟠 Dôležité') },
  { k:'do', t:Tx('✍️ Odpovedať') }, { k:'wait', t:Tx('⏳ Čaká') }, { k:'noise', t:Tx('⚪ Šum') },
  { k:'spam', t:'🚨 Spam/Phishing' }, { k:'cases', t:Tx('🗂️ Prípady') },
  { k:'prop_read', t:Tx('⚡ Navrhnuté na prečítanie') }, { k:'prop_arch', t:Tx('⚡ Návrh: archív') },
  { k:'prop_del', t:Tx('⚡ Návrh: kôš') }, { k:'prop_pick', t:Tx('⚡ Návrh: vyber') },
];
function matchSearch(m, q) {
  if (!q) return true;
  q = q.toLowerCase();
  return `${m.from} ${m.dom} ${m.subj} ${m.snip} ${m.ai_verdict||''}`.toLowerCase().includes(q);
}
function triageList() {
  const f = (FILTERS[state.filter] || FILTERS.all).fn;
  const sm = state.mailState || 'unread';
  let list = MAILS.filter(m => f(m) && matchSearch(m, state.search) && (!state.account || m.acct===state.account)
                 && (sm==='all' || (sm==='unread' ? m.unread : !m.unread)));
  // 'priority' = poradie zo servera (unread → AI priorita → čas); 'time' = podľa príchodu (ako Gmail)
  if (state.sort === 'time') list = list.slice().sort((a,b) => (b.ts||0) - (a.ts||0));
  return list;
}

/* ---------- MOBILNÁ NAV (off-canvas drawer) ---------- */
function closeRail(){ const r=document.querySelector('.rail'), b=document.getElementById('railBackdrop'); if(r) r.classList.remove('open'); if(b) b.classList.remove('show'); }
function toggleRail(){ const r=document.querySelector('.rail'), b=document.getElementById('railBackdrop'); if(!r) return; const open=r.classList.toggle('open'); if(b) b.classList.toggle('show', open); }

/* ---------- LEFT RAIL ---------- */
function renderRail() {
  const views = [
    { id:'assistant', ic:'🤖', label:Tx('AI Asistent'),  count: '' },
    { id:'triage',  ic:'⚡', label:'Triage',        count: MAILS.length },
    ...(window.Groups ? [Groups.navItem()] : []),   // F3 (5. 11. 2026): 🧩 Skupiny (ui/groups.js) — počet skupín s neprečítanými
    { id:'respond', ic:'✍️', label:Tx('Treba odpovedať'), count: MAILS.filter(m=>m.ai_kind==='do' && m.priority!=='info' && m.priority!=='noise').length },
    { id:'drafts',  ic:'✉️', label:Tx('Navrhnuté odpovede'), count: (typeof DRAFTS!=='undefined'?DRAFTS.length:0) },
    { id:'waiting', ic:'⏳', label:Tx('Čaká na mňa'),    count: MAILS.filter(m=>m.ai_kind==='wait').length },
    { id:'tasks',   ic:'✓',  label:Tx('Úlohy'),          count: TASKS.today.length+TASKS.week.length+TASKS.later.length },
    { id:'calendar',ic:'📅', label:Tx('Kalendár'),       count: (typeof EVENTS!=='undefined'?EVENTS.length:0) },
    { id:'cases',   ic:'🗂️', label:Tx('Prípady'),        count: CASES.length },
    ...(moduleByKey('msg') ? [{ id:'messages', ic:'💬', label:Tx('Správy'), count: (window.Messages && Messages.unread()) || '' }] : []),   // F8 (30. 9. 2026)
    { id:'shared',  ic:'👥', label:Tx('Zdieľané'),       count: '' },   // F1 (5. 11. 2026): reálny počet dopĺňa Counts.applyRail (predtým natvrdo 2)
    { id:'archive', ic:'🗄️', label:Tx('Archív'),         count: '' },
    { id:'sent',    ic:'📤', label:Tx('Odoslaná pošta'), count: (window.Sent && Sent.count()) || '' },   // Odoslaná pošta (23. 10. 2026): ui/sent.js, počet za sent.window_days
    { id:'trash',   ic:'🗑️', label:Tx('Kôš'),            count: '' },
  ];
  // data-driven nav z povolených modulov (pred Nastaveniami)
  (window.MODULES||[]).forEach(m => { if (m.nav) views.push({ id:'mod:'+m.key, ic:m.nav.ic||'🧩', label:m.nav.label||m.name||m.key, count:'' }); });
  if (window.Reports && Reports.navItem()) views.push(Reports.navItem());   // F1 ranný súhrn (6. 11. 2026): 🌅 Hlásenia (ui/reports.js) — od 25. 11. 2026 len správca
  if (window.Komunikacia && Komunikacia.navItem()) views.push(Komunikacia.navItem());   // menu Komunikácia v1 (16. 11. 2026): 💬 Komunikácia — len správca (ui/komunikacia.js)
  if (window.Stroj && Stroj.navItem()) views.push(Stroj.navItem());   // 19. 11. 2026: 🖥 Hardvér a systém — len správca (ui/stroj.js)
  if (window.CentralaPohlad && CentralaPohlad.navItem()) views.push(CentralaPohlad.navItem());   // 19. 11. 2026: 🛰 Centrála — len správca (ui/centrala_pohlad.js)
  views.push({ id:'settings', ic:'⚙️', label:Tx('Nastavenia'), count: '' });
  if (window.Counts) Counts.applyRail(views);   // F1 (5. 11. 2026): jednotné počítadlá + tooltipy, Zdieľané skryté pri 0 (ui/counts.js)
  $('#nav').innerHTML = views.map(v => `
    <button class="nav-item ${(state.view===v.id || (state.view==='case' && v.id==='cases'))?'active':''}" data-view="${v.id}" title="${esc(v.title||'')}">
      <span class="ic">${v.ic}</span><span>${v.label}</span>${v.count!==''&&v.count!=null?`<span class="count">${v.count}</span>`:''}
    </button>`).join('');

  $('#accounts').innerHTML = ACCOUNTS.map(a => `
    <div class="acct ${state.account===a.id?'active':''}" data-acct="${esc(a.id)}" title="${state.account===a.id?Tx('Klikni pre zrušenie filtra účtu'):Tx('Zobraziť len tento účet')}">
      <span class="dot" style="background:${a.color}"></span>
      <span class="who">${esc(a.label)}<small>${esc(a.email)}</small></span>
      <span class="count">${MAILS.filter(m=>m.acct===a.id && m.unread).length}</span>
    </div>`).join('') + (state.account?`<button class="acct-clear" data-acct-clear>${Tx('✕ Zrušiť filter účtu')}</button>`:'');

  // Triage v2 §D7: zoznam prípadov zbaliteľný (predvolene 6 + „všetky"), legenda počtov pri účtoch (neprečítané)
  const accH = document.querySelector('.rail-section h4 + #accounts'); if (accH && accH.previousElementSibling) accH.previousElementSibling.innerHTML = Tx('Účty <small style="font-weight:600;letter-spacing:0;text-transform:none;color:var(--ink-3)">· číslo = neprečítané</small>');
  const CM = 6, cs = state.casesAll ? CASES : CASES.slice(0, CM);
  $('#cases-mini').innerHTML = cs.map(c => `
    <button class="case-mini" data-case-open="${esc(c.id)}" title="${esc(c.title)} · ${esc(c.sub||'')}">
      <span class="tagdot" style="background:${c.color}"></span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.title)}</span>${c.new_since>0?`<span class="count" style="margin-left:auto;font-size:10px;color:#2563EB" title="${Tx('nové správy od poslednej AI analýzy')}">${c.new_since}</span>`:''}
    </button>`).join('') + (CASES.length > CM ? `<button class="acct-clear" data-cases-all>${state.casesAll ? Tx('▴ Zbaliť') : Tx('▾ Všetky prípady (${CASES.length})', {'CASES.length': CASES.length})}</button>` : '');
}

/* ---------- MAIL CARD ---------- */
// 17. 11. 2026 (mapa tokov pošty §4 bod 6): skutočný stav mailu PRED hodnotením AI – zodpovedané / vybavené / návrh – neodoslaný
// (štítok verdiktu AI ostáva; predtým po odpovedi aj po Hotovo svietilo len „✦ Treba odpovedať“). Používa karta aj okno správy.
function mailStateChips(m) {
  let s = '';
  if (m.replied) s += `<span class="vchip stav-ok" title="${Tx('Na tento mail už odišla odpoveď (z aplikácie alebo z Odoslanej pošty)')}">${Tx('✓ zodpovedané')}</span>`;
  else if (m.handled && m.handled_auto) s += `<span class="vchip stav-ok" title="${esc(Tx('Vybavil automat') + ': ' + (m.handled_auto.dovod || m.handled_auto.kto || ''))}">${Tx('✔ vybavené – auto')}</span>`;   // 27. 11. 2026: kontrola vykonaného
  else if (m.handled) s += `<span class="vchip stav-ok" title="${Tx('Označené ako vybavené (✔ Hotovo)')}">${Tx('✔ vybavené')}</span>`;
  if (m.draft) s += `<span class="vchip stav-navrh" title="${Tx('K mailu je pripravený návrh odpovede – ešte neodoslaný; nájdeš ho v Navrhnutých odpovediach')}">${Tx('✍ návrh – neodoslaný')}</span>`;
  return s;
}
function mailCard(m) {
  const p = PRIORITY[m.priority];
  const vk = { do:'do', wait:'wait', case:'case' }[m.ai_kind] || 'ai';
  let status;
  if (m.ai_done) status = `<span class="vchip ${vk}">✦ ${esc(m.ai_verdict)}</span><span class="vchip conf">${Tx('istota ${Math.round(m.confidence*100)} %', {'Math.round(m.confidence*100)': Math.round(m.confidence*100)})}</span>`;
  else if (m.unread) status = `<span class="vchip wait">${Tx('⏳ čaká na spracovanie')}</span>`;
  else status = `<span class="vchip conf">${Tx('✓ prečítané')}</span>`;
  status = mailStateChips(m) + status;   // 17. 11. 2026: skutočný stav pred verdiktom AI
  if (m.proposal) {
    const PL = { mark_read:Tx('prečítané', null, 'ui_kostra'), archive:Tx('archív'), delete:Tx('kôš'), none:Tx('vyber akciu'), policy:Tx('policy odosielateľa') };
    status += `<span class="vchip ai prop" title="${Tx('Len návrh AI — nič sa nevykonalo. ${1}', {1: esc(m.proposal.reason||'')})}">${Tx('⚡ návrh: ${1}', {1: PL[m.proposal.action]||esc(m.proposal.action)})}</span>`;
  }
  // Triage v2 §D3: pás podľa priority, šum stlmený, jeden riadok štítkov (návrh + istota + prípad), role len ikonou s tooltipom
  return `
  <div class="card prio-${esc(m.priority)} ${!m.unread?'read':''} ${state.selectedMail===m.id?'sel':''}" data-mail="${m.id}">
    <div class="pstrip" style="background:${p.color}"></div>
    <div class="left">${window.Bulk?Bulk.cb(m):''}
      <div class="pin" style="background:${p.color}">${p.dot}</div>
    </div>
    <div class="mid">
      <div class="row1">${window.Policy?Policy.starBtn(m):''}${MULTI_ACCT?`<span class="acct-dot" style="background:${m.acct_color}" title="${Tx('Účet: ${esc(acctLabel(m.acct))}', {'esc(acctLabel(m.acct))': esc(acctLabel(m.acct))})}"></span>`:''}<span class="from">${esc(m.from)}</span><span class="dom">${esc(m.dom)}</span>${m.unread?`<span class="unread-dot" title="${Tx('neprečítané', null, 'ui_kostra')}"></span>`:''}</div>
      <div class="subj">${esc(m.subj)}</div>
      <div class="snip">${esc(m.snip)}</div>
      <div class="verdict">
        ${status}
        ${m.case?`<span class="vchip case" title="${Tx('Patrí do sledovaného prípadu ${esc(m.case)}', {'esc(m.case)': esc(m.case)})}">🗂️ ${esc(caseTitle(m.case))}</span>`:''}${window.Groups?Groups.chip(m):''}${window.Flow?Flow.chip(m):''}
        ${m.has_attachment?`<span class="vchip att" title="${Tx('Obsahuje prílohu')}">📎</span>`:''}${window.Roles&&Roles.chipsIcon?Roles.chipsIcon(m):''}
      </div>
    </div>
    <div class="right2">
      <span class="time">${esc(m.time)}</span>
      <div class="quick">
        ${!m.case?`<button class="iconbtn" data-case-add data-from="${esc(m.from_addr||'')}" data-domain="${esc(m.domain||'')}" title="${Tx('Pridať medzi sledované prípady (auto: e-mail pri gmail/freemail, inak doména)')}">🗂️</button>`:''}
        ${m.unread
          ? `<button class="iconbtn" data-card-act="mark_read" title="${Tx('Označiť ako prečítané')}">✓</button>`
          : `<button class="iconbtn" data-card-act="mark_unread" title="${Tx('Označiť ako neprečítané')}">◐</button>`}
        <button class="iconbtn" data-card-act="create_task" title="${Tx('Vytvoriť úlohu')}">＋</button>
        ${window.Counts?Counts.doneBtn(m):''}
        <button class="iconbtn" data-card-act="archive" title="${Tx('Archív')}">⌫</button>
        <button class="iconbtn" data-del="${m.id}" title="${Tx('Vymazať do Koša')}">🗑️</button>
      </div>
    </div>
  </div>`;
}
const caseTitle = id => (CASES.find(c=>c.id===id)||{}).title || id;

/* ---------- VIEWS ---------- */
function renderCenter() {
  const c = $('#center');
  if (state.view!=='case' && /^#case\//.test(location.hash||'')) { try { history.replaceState(null, '', location.pathname+location.search); } catch(e){} }
  if (state.view!=='mod:dokumenty' && /^#dok\//.test(location.hash||'')) { try { history.replaceState(null, '', location.pathname+location.search); } catch(e){} }   // odkaz na doklad patrí len modulu Dokumenty
  if (state.view==='case')     { c.innerHTML = viewCaseDetail(); mountCaseDetail(); return; }   // detail prípadu (#case/<id>)
  if (state.view==='triage')   { c.innerHTML = viewTriage(); loadPendingWrites(); return; }
  if (state.view==='search')   { c.innerHTML = window.Hladanie ? Hladanie.view() : ''; if(window.Hladanie) Hladanie.mount(); return; }   // 25. 11. 2026: hľadanie vo všetkých priečinkoch, po sekciách (ui/hladanie.js)
  if (state.view==='drafts')   return c.innerHTML = viewDrafts();
  if (state.view==='groups')   { c.innerHTML = window.Groups ? Groups.view() : ''; if(window.Groups) Groups.mount(); return; }   // F3 (5. 11. 2026): 🧩 Skupiny (ui/groups.js)
  if (state.view==='respond')  return c.innerHTML = window.Counts ? Counts.view('respond') : viewList(Tx('Treba odpovedať'),Tx('Maily, kde AI navrhuje tvoju odpoveď'), MAILS.filter(m=>m.ai_kind==='do' && !['info','noise'].includes(m.priority) && (!state.account || m.acct===state.account)));   // F1 (5. 11. 2026): bez vybavených/odpovedaných
  if (state.view==='waiting')  return c.innerHTML = window.Counts ? Counts.view('waiting') : viewList(Tx('Čaká na mňa'),Tx('Sleduje sa, follow-up radar aktívny'), MAILS.filter(m=>m.ai_kind==='wait' && (!state.account || m.acct===state.account)));   // F1 (5. 11. 2026): bez vybavených
  if (state.view==='tasks')    { c.innerHTML = viewTasks(); if(window.TasksX) TasksX.mount(); return; }   // F2 (5. 11. 2026): Hotové, výber, hromadne (ui/bulk_tasks.js)
  if (state.view==='calendar') return c.innerHTML = viewCalendar();
  if (state.view==='settings') { c.innerHTML = viewSettings(); if(window.Centrala) Centrala.mount(); loadAccounts(); jaSpravca().then(a => { if(!a) return; loadAdminModules(); if(window.Users) Users.mount(); if(window.AiMotor) AiMotor.mount(); }); if(window.Policy) Policy.mount(); if(window.Roles) Roles.mount(); if(window.Tokens) Tokens.mount(); if(window.Audit) Audit.mount(); if(window.Groups) Groups.mountSettings(); if(window.Flow) Flow.mountSettings(); if(window.GroupsAuto) GroupsAuto.mountSettings(); if(window.Reports) Reports.mountSettings(); return; }   // F2: Audit (ui/audit.js); F3: Skupiny (groups.auto); F4: lehota wait.days; 25. 11. 2026: moduly, používatelia a AI motor len správcovi (jaSpravca v ui/app_nastavenia.js)
  if (state.view==='centrala') { c.innerHTML = window.CentralaPohlad ? CentralaPohlad.view() : '<div id="centralaBox"></div>'; if(window.CentralaPohlad) CentralaPohlad.mount(); else if(window.Centrala) Centrala.mount(); return; }   // 19. 11. 2026: 🛰 Centrála – vlastný pohľad (len správca; služba nesprávcovi údaje nevydá)
  if (state.view==='stroj') { c.innerHTML = window.Stroj ? Stroj.view() : ''; if(window.Stroj) Stroj.mount(); return; }   // 19. 11. 2026: 🖥 Hardvér a systém – stav tohto počítača (len správca; ui/stroj.js sa po načítaní vykreslí sám)
  if (state.view==='komunikacia') { c.innerHTML = window.Komunikacia ? Komunikacia.view() : ''; if(window.Komunikacia) Komunikacia.mount(); return; }   // menu Komunikácia v1 (16. 11. 2026): osoby, profily, poistka
  if (state.view==='hlasenia') { c.innerHTML = window.Reports ? Reports.view() : ''; if(window.Reports) Reports.mount(); return; }   // F1 ranný súhrn (6. 11. 2026): 🌅 Hlásenia (ui/reports.js)
  if (state.view==='portal')   { location.href = '/portal'; return; }   // Portál je samostatná stránka (18. 11. 2026)
  if (state.view==='cases')    { c.innerHTML = viewCases(); if(window.Cases) Cases.mount(); return; }
  if (state.view==='messages') { c.innerHTML = '<div id="msgRoot"></div>'; if(window.Messages) Messages.mount(); return; }   // F8 Správy
  if (state.view==='shared')   return c.innerHTML = viewShared();
  if (state.view==='archive')  { c.innerHTML = viewList(Tx('🗄️ Archív'),Tx('Načítavam…'), []); loadFolder('archived',Tx('🗄️ Archív')); return; }
  if (state.view==='trash')    { c.innerHTML = viewList(Tx('🗑️ Kôš'),Tx('Načítavam…'), []); loadFolder('trash',Tx('🗑️ Kôš')); return; }
  if (state.view==='sent')     { c.innerHTML = '<div id="sentRoot"></div>'; if(window.Sent) Sent.mount(); return; }   // Odoslaná pošta (23. 10. 2026)
  if (state.view==='assistant') { c.innerHTML = viewAssistant(); asstInit(); return; }
  if (state.view && state.view.indexOf('mod:')===0) {
    const k = state.view.slice(4);
    c.innerHTML = viewModule(k);
    if (k==='ekonomika') loadEko();
    if (k==='dokumenty' && window.Dokumenty) Dokumenty.mount();   // modul Dokumenty (18. 11. 2026): 📎 archív dokladov (ui/dokumenty.js)
    if (k==='vysledky' && window.Vysledky) Vysledky.mount();   // modul Výsledky (20. 11. 2026): 📊 čo kancelária spravila (ui/vysledky.js)
    if (k==='mcp' && window.Mcp) Mcp.mount();   // modul MCP (26. 11. 2026): 🔌 MCP pripojenia a ich stav (ui/mcp.js)
    if (k==='projekty' && window.Projekty) Projekty.mount();   // modul Projekty (19. 11. 2026): 🧭 zoznam projektov a stav centrály (ui/projekty.js)
    if (k==='automatizacia' && window.Automatizacia) Automatizacia.mount();   // A1 (9. 11. 2026): 🤖 AUTOMATIZÁCIA (ui/automatizacia.js) — načíta prehľad/register/pravidlá
    return;
  }
}
