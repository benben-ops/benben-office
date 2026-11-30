/* ui/bulk_cases.js — F2 (5. 11. 2026, plán ux-audit §4 „Prípady (zoznam)" + „Detail prípadu" + §6):
   zoznam: filter stavu (Akcia / Úloha / Čaká / Vyriešené / Info), triedenie podľa otvorených akcií, výber kariet +
   „Vyriešené / Zrušiť sledovanie" (potvrdenie v stránke); detail: checkbox pri akcii + „vybrať všetky (N)", lišta
   Hotovo / Zamietnuť / Zmeniť na… / Späť → POST /api/case_action type=action_status_bulk (src/modules/cases_bulk.py).
   app.js sa NEMENÍ: modul obaľuje Cases.mount / Cases.mountDetail / Cases.applyFilter z ui/cases.js (načítaný skôr).
   Globály z app.js: $, esc, toast, CASES, CASE_STATE, ACTION_KIND, refreshCaseDetail, renderCenter. */
(function(){
  const S = { state:'all', sort:'mails', ids:new Set(), pending:null, det:{ ids:new Set(), last:null, pending:null } };
  const post = (path, body) => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body||{})}).then(r=>r.json()).catch(()=>null);
  const findCase = id => (typeof CASES!=='undefined' ? CASES : []).find(c => c.id===id);
  const ST = (typeof CASE_STATE!=='undefined') ? CASE_STATE : { action_pending:{t:Tx('Akcia')}, task_active:{t:Tx('Úloha')}, awaiting_reply:{t:Tx('Čaká', null, 'ui_ulohy_pripady')}, resolved:{t:Tx('Vyriešené')}, info:{t:'Info'} };

  /* ---------- zoznam ---------- */
  function listBar(){
    const all = (typeof CASES!=='undefined' ? CASES : []);
    const cnt = k => all.filter(c => k==='all' || c.state===k).length;
    const n = S.ids.size, vis = visibleCases(), allSel = vis.length && vis.every(id => S.ids.has(id));
    const pend = S.pending ? `<div class="bulk-confirm"><span>${esc(S.pending.type==='resolve' ? Tx('Označiť ${S.pending.ids.length} prípadov ako vyriešené?', {'S.pending.ids.length': S.pending.ids.length}) : Tx('Zrušiť sledovanie ${S.pending.ids.length} prípadov? (zmiznú zo zoznamu)', {'S.pending.ids.length': S.pending.ids.length}))}</span><button class="btn btn-approve btn-sm" data-cx-yes>${Tx('Áno')}</button><button class="btn btn-ghost btn-sm" data-cx-no>${Tx('Nie')}</button></div>` : '';
    return `<div class="bulk-bar" id="casesBar">
      <select class="tri-sel" data-cx-state title="${Tx('Filter stavu prípadu')}"><option value="all" ${S.state==='all'?'selected':''}>${Tx('Stav: všetky (${1})', {1: cnt('all')})}</option>${Object.keys(ST).map(k => `<option value="${k}" ${S.state===k?'selected':''}>${ST[k].t} (${cnt(k)})</option>`).join('')}</select>
      <span class="msg2-seg" title="${Tx('Triedenie')}"><button data-cx-sort="mails" class="${S.sort==='mails'?'on':''}">${Tx('📧 podľa mailov')}</button><button data-cx-sort="open" class="${S.sort==='open'?'on':''}">${Tx('🔴 podľa otvorených akcií')}</button></span>
      <label class="bulk-all"><input type="checkbox" data-cx-all ${allSel?'checked':''}> ${allSel?Tx('Zrušiť výber'):Tx('Vybrať všetky (${vis.length})', {'vis.length': vis.length})}</label>
      <span class="bulk-n ${n?'on':''}">${Tx('Vybrané (${n})', {n: n})}</span>
      <span class="bulk-acts"><button class="btn btn-ghost btn-sm" data-cx-act="resolve" ${n?'':'disabled'}>${Tx('✓ Vyriešené')}</button><button class="btn btn-ghost btn-sm" data-cx-act="unwatch" ${n?'':'disabled'}>${Tx('🗑️ Zrušiť sledovanie')}</button></span>${pend}
    </div>`;
  }
  function visibleCases(){ return Array.from(document.querySelectorAll('#center .case-grid .case-card[data-case]')).filter(el => !el.hidden).map(el => el.dataset.case); }
  function cbCase(id){ return `<label class="bsel" title="${Tx('Vybrať prípad')}"><input type="checkbox" data-cx-sel="${esc(id)}" ${S.ids.has(id)?'checked':''}></label>`; }
  function applyList(){
    const grid = document.querySelector('#center .case-grid'); if (!grid) return;
    grid.querySelectorAll('.case-card[data-case]').forEach(card => {
      const c = findCase(card.dataset.case); if (!c) return;
      if (S.state !== 'all' && c.state !== S.state) card.hidden = true;   // AND s filtrom úrovne (cases.js nastavil hidden pred nami)
      if (!card.querySelector('[data-cx-sel]')) { const top = card.querySelector('.c-top'); if (top) top.insertAdjacentHTML('afterbegin', cbCase(c.id)); }
    });
    const key = c => S.sort==='open' ? -((c.actions && c.actions.pending) || 0) * 1000 - ((c.actions && c.actions.open) || 0) : 0;
    if (S.sort==='open') Array.from(grid.children).map(el => ({el, k: key(findCase(el.dataset.case)||{})})).sort((a,b) => a.k - b.k).forEach(x => grid.appendChild(x.el));
    else Array.from(grid.children).map(el => ({el, i: (typeof CASES!=='undefined' ? CASES : []).findIndex(c => c.id===el.dataset.case)})).sort((a,b) => a.i - b.i).forEach(x => grid.appendChild(x.el));
    const b = document.getElementById('casesBar'); if (b) b.outerHTML = listBar(); else grid.insertAdjacentHTML('beforebegin', listBar());
  }
  async function runList(type, ids){
    let ok = 0;
    for (const id of ids) { const r = await post('/api/case_action', {type, id}); if (r && r.ok) ok++; }
    S.ids.clear(); S.pending = null;
    toast(Tx('${1}: ${ok} z ${ids.length} — obnovujem', {1: type==='resolve'?Tx('✓ Vyriešené'):Tx('Sledovanie zrušené'), ok: ok, 'ids.length': ids.length}), 3); setTimeout(() => location.reload(), 600);
  }

  /* ---------- detail prípadu — akcie ---------- */
  const DET_STATUS = { done:Tx('✓ Hotovo'), rejected:Tx('✗ Zamietnuť'), accepted:Tx('↩ Späť (otvorené)') };
  function detBar(n, N){
    const d = S.det, all = N && n === N;
    const pend = d.pending ? `<div class="bulk-confirm"><span>${esc(d.pending.status==='rejected' ? Tx('Zamietnuť ${d.pending.ids.length} akcií?', {'d.pending.ids.length': d.pending.ids.length}) : Tx('Označiť ${d.pending.ids.length} akcií ako hotové?', {'d.pending.ids.length': d.pending.ids.length}))}</span><button class="btn btn-approve btn-sm" data-cxd-yes>${Tx('Áno')}</button><button class="btn btn-ghost btn-sm" data-cxd-no>${Tx('Nie')}</button></div>` : '';
    return `<div class="bulk-bar" id="caseActBar" style="margin:6px 0">
      <label class="bulk-all"><input type="checkbox" data-cxd-all ${all?'checked':''}> ${all?Tx('Zrušiť výber'):Tx('Vybrať všetky (${N})', {N: N})}</label>
      <span class="bulk-n ${n?'on':''}">${Tx('Vybrané (${n})', {n: n})}</span>
      <span class="bulk-acts"><button class="btn btn-ghost btn-sm" data-cxd-st="done" ${n?'':'disabled'}>${Tx('✓ Hotovo')}</button><button class="btn btn-ghost btn-sm" data-cxd-st="rejected" ${n?'':'disabled'}>${Tx('✗ Zamietnuť')}</button>
        <select class="tri-sel" data-cxd-kind ${n?'':'disabled'} title="${Tx('Zmeniť druh vybraných akcií')}"><option value="">${Tx('Zmeniť na…')}</option>${Object.keys(typeof ACTION_KIND!=='undefined'?ACTION_KIND:{}).map(k => `<option value="${k}">${ACTION_KIND[k]}</option>`).join('')}</select>
        <button class="btn btn-ghost btn-sm" data-cxd-undo ${d.last?'':'disabled'} title="${Tx('Vrátiť poslednú hromadnú zmenu: akcie späť medzi otvorené (prijaté)')}">${Tx('↶ Späť${1}', {1: d.last?` (${d.last.length})`:''})}</button></span>${pend}
    </div>`;
  }
  function applyDetail(){
    const card = document.querySelector('#center .case-card[data-case-full]'); if (!card) return;
    const rows = Array.from(card.querySelectorAll('[data-act-status="done"]')).map(b => b.parentElement).filter(Boolean);
    if (!rows.length) { const b = document.getElementById('caseActBar'); if (b) b.remove(); return; }
    const ids = rows.map(r => String((r.querySelector('[data-aid]')||{}).dataset.aid || ''));
    S.det.ids = new Set(Array.from(S.det.ids).filter(id => ids.includes(id)));
    rows.forEach((r, i) => { if (!r.querySelector('[data-cxd-sel]')) r.insertAdjacentHTML('afterbegin', `<label class="bsel"><input type="checkbox" data-cxd-sel="${ids[i]}" ${S.det.ids.has(ids[i])?'checked':''}></label>`); else r.querySelector('[data-cxd-sel]').checked = S.det.ids.has(ids[i]); });
    const html = detBar(S.det.ids.size, ids.length);
    const b = document.getElementById('caseActBar');
    if (b) b.outerHTML = html; else rows[0].insertAdjacentHTML('beforebegin', html);
  }
  async function runDetail(status, ids, kind){
    const body = { type:'action_status_bulk', ids: ids.map(Number), status }; if (kind) body.kind = kind;
    const r = await post('/api/case_action', body);
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('zlyhalo')), 5); return; }
    const f = (r.failed||[]).length;
    S.det.last = status==='accepted' ? null : (r.applied || []);
    S.det.ids.clear(); S.det.pending = null;
    toast(Tx('${1}: ${r.affected} akcií', {1: DET_STATUS[status] || ('✎ ' + (ACTION_KIND[kind]||kind)), 'r.affected': r.affected}) + (f ? Tx(' · ${f} preskočené', {f: f}) : ''), 4);
    if (typeof refreshCaseDetail === 'function') refreshCaseDetail();   // prekreslí kartu → Cases.mountDetail → applyDetail
  }

  /* ---------- obal Cases (ui/cases.js) ---------- */
  function wrap(){
    if (!window.Cases || window.Cases._bulk) return;
    const C = window.Cases, m = C.mount, md = C.mountDetail, af = C.applyFilter;
    C.mount = async function(){ await m.apply(this, arguments); applyList(); };
    C.mountDetail = async function(){ await md.apply(this, arguments); applyDetail(); };
    C.applyFilter = function(){ af.apply(this, arguments); applyList(); };
    C._bulk = true;
  }
  wrap();

  document.addEventListener('click', e => {
    const s = e.target.closest('[data-cx-sel]'); if (s) { e.stopPropagation(); const id = s.dataset.cxSel; if (S.ids.has(id)) S.ids.delete(id); else S.ids.add(id); applyList(); return; }
    const sd = e.target.closest('[data-cxd-sel]'); if (sd) { e.stopPropagation(); const id = sd.dataset.cxdSel; if (S.det.ids.has(id)) S.det.ids.delete(id); else S.det.ids.add(id); applyDetail(); return; }
    if (e.target.closest('.case-card .bsel')) { e.stopPropagation(); return; }
    const srt = e.target.closest('[data-cx-sort]'); if (srt) { S.sort = srt.dataset.cxSort; applyList(); return; }
    const all = e.target.closest('[data-cx-all]'); if (all) { e.stopPropagation(); if (all.checked) visibleCases().forEach(id => S.ids.add(id)); else S.ids.clear(); applyList(); return; }
    const act = e.target.closest('[data-cx-act]'); if (act) { const ids = Array.from(S.ids); if (!ids.length) return; S.pending = {type: act.dataset.cxAct, ids}; applyList(); return; }
    if (e.target.closest('[data-cx-yes]')) { const p = S.pending; if (p) runList(p.type, p.ids); return; }
    if (e.target.closest('[data-cx-no]')) { S.pending = null; applyList(); return; }
    const dall = e.target.closest('[data-cxd-all]'); if (dall) { e.stopPropagation(); if (dall.checked) document.querySelectorAll('[data-cxd-sel]').forEach(i => S.det.ids.add(i.dataset.cxdSel)); else S.det.ids.clear(); applyDetail(); return; }
    const dst = e.target.closest('[data-cxd-st]'); if (dst) { const ids = Array.from(S.det.ids); if (!ids.length) return; S.det.pending = {status: dst.dataset.cxdSt, ids}; applyDetail(); return; }
    if (e.target.closest('[data-cxd-yes]')) { const p = S.det.pending; if (p) runDetail(p.status, p.ids); return; }
    if (e.target.closest('[data-cxd-no]')) { S.det.pending = null; applyDetail(); return; }
    if (e.target.closest('[data-cxd-undo]')) { if (S.det.last && S.det.last.length) runDetail('accepted', S.det.last); return; }
  }, true);
  document.addEventListener('change', e => {
    const st = e.target.closest && e.target.closest('[data-cx-state]'); if (st) { S.state = st.value; if (window.Cases && Cases.applyFilter) Cases.applyFilter(); else applyList(); return; }
    const k = e.target.closest && e.target.closest('[data-cxd-kind]'); if (k && k.value) { e.stopPropagation(); const ids = Array.from(S.det.ids); if (ids.length) runDetail('modified', ids, k.value); k.value = ''; }
  }, true);

  window.CasesX = { applyList, applyDetail, state: S, wrap };
})();
