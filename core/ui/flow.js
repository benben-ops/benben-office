/* ui/flow.js — F4 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §4 + §6 F4): flow a lehoty.
   - „Čaká sa na odpoveď": chip ⌛ po lehote na karte (m.overdue_wait zo serialize/flow_wait), riadok Dnes „⌛ N po lehote",
     Nastavenia › lehota wait.days (data-set → existujúci saveSettings /api/settings).
   - Detail prípadu: banner „vyriešené, ale AI odvtedy pridala N akčných akcií" + ↩ Znova otvoriť / ✓ Vyriešené znova (c.flow zo serialize);
     chip na karte v zozname prípadov; pri akcii prípadu druhu `event` tlačidlo „📅 vytvoriť udalosť" → existujúci openMail + genEvent
     (modal správy; po „Pridať do kalendára" akciu uzavrie reconcile — events.linked_email_id).
   app.js má len hooky: mailCard (Flow.chip), viewTriage riadok Dnes (Flow.todayBtn), renderCenter settings (Flow.mountSettings).
   Prípady: obal Cases.mount / Cases.mountDetail (vzor ui/bulk_cases.js). Globály z app.js: $, esc, toast, MAILS, CASES, state,
   openMail, genEvent, caseAction. Z data.js: COUNTS. */
(function(){
  const C = (typeof COUNTS !== 'undefined' && COUNTS) ? COUNTS : {};
  const DAYS = Number(C.wait_days) || 7;
  const isWait = m => m.ai_kind === 'wait' && !m.handled;
  const acc = m => !state.account || m.acct === state.account;
  const findCase = id => (typeof CASES !== 'undefined' ? CASES : []).find(c => c.id === id);
  const fmt = iso => { try { const d = new Date(iso); return isNaN(d) ? String(iso||'') : d.toLocaleString(I18N.loc, {day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'}); } catch(e){ return String(iso||''); } };

  /* ---------- čaká sa na odpoveď ---------- */
  const overdueList = () => (typeof MAILS !== 'undefined' ? MAILS : []).filter(m => isWait(m) && m.overdue_wait && acc(m));
  function chip(m){
    if (!(m && m.overdue_wait && isWait(m))) return '';
    return `<span class="vchip wait" title="${Tx('Čaká sa na odpoveď dlhšie než ${DAYS} dní (lehota wait.days v Nastaveniach). Uzavrie sa ✔ Hotovo alebo automaticky novým mailom od odosielateľa / z vlákna.', {DAYS: DAYS})}">${Tx('⌛ po lehote')}</span>`;
  }
  function todayBtn(){
    const n = overdueList().length;
    return `<button data-view="waiting" class="${n ? 'warn' : ''}" title="${Tx('Čaká sa na odpoveď dlhšie než ${DAYS} dní — otvorí sekciu Čaká sa na odpoveď', {DAYS: DAYS})}">${Tx('⌛ ${n} po lehote', {n: n})}</button>`;
  }
  function mountSettings(){
    if (document.getElementById('flowBox')) return;
    const anchor = document.getElementById('groupsBox') || document.getElementById('auditBox'); if (!anchor) return;
    const inp = 'box-sizing:border-box;padding:9px 12px;border:1px solid var(--line);border-radius:10px;font:inherit;font-size:13px';
    anchor.insertAdjacentHTML('afterend', `<div id="flowBox" class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('⏳ Čaká sa na odpoveď')}</div>
      <div class="c-sub" style="margin-bottom:8px">${Tx('Mail s AI verdiktom „čaká sa" je po lehote, keď od prijatia uplynie viac dní, než je nastavené (chip ⌛ na karte, riadok Dnes v Triage). Nový mail od toho istého odosielateľa alebo z toho istého vlákna ho uzavrie automaticky (✔ Hotovo, zdroj auto_wait, v Audite). Nič sa neposiela na Telegram.')}</div>
      <label style="display:block;font-size:12px;color:var(--ink-3)">${Tx('Lehota „čaká sa" (dni)')}
        <input type="number" min="1" data-set="wait.days" value="${DAYS}" style="width:100%;${inp};margin-top:4px"></label>
      <div class="c-sub" style="margin-top:6px">${Tx('Teraz po lehote: ${overdueList().length} · uloží sa tlačidlom „✓ Uložiť" hore.', {'overdueList().length': overdueList().length})}</div>
    </div>`);
  }

  /* ---------- prípady: Vyriešené vs. akcie, 📅 pri akcii event ---------- */
  const lateN = c => (c && c.flow && c.flow.explicit_resolved) ? Number(c.flow.late_actions || 0) : 0;
  function lateChip(c){
    const n = lateN(c); if (!n) return '';
    return `<span class="vchip" data-flow-late style="background:#E5484D22;color:#E5484D" title="${Tx('Prípad bol označený ako vyriešený ${esc(fmt(c.flow.resolved_at))}, AI analýza odvtedy pridala ${n} akčných akcií — stav Akcia', {'esc(fmt(c.flow.resolved_at))': esc(fmt(c.flow.resolved_at)), n: n})}">${Tx('⚠️ +${n} po vyriešení', {n: n})}</span>`;
  }
  function banner(c){
    const n = lateN(c);
    return `<div data-flow-banner class="c-ai" style="margin-top:8px;border-left-color:var(--p-crit)">
      <div style="font-weight:700;margin-bottom:4px">${Tx('⚠️ Vyriešené, ale AI odvtedy pridala ${n} akčných akcií', {n: n})}</div>
      <div style="font-size:12px;color:var(--ink-2);margin-bottom:6px">${Tx('Prípad bol označený ako vyriešený ${esc(fmt(c.flow.resolved_at))}; neskoršia analýza navrhla nové akcie (odpoveď / úloha / udalosť), preto je stav „Akcia". Buď ho znova otvor, alebo ho označ ako vyriešený znova — to uzavrie všetky otvorené akcie.', {'esc(fmt(c.flow.resolved_at))': esc(fmt(c.flow.resolved_at))})}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button class="btn btn-ghost btn-sm" data-flow-case="reopen" data-id="${esc(c.id)}">${Tx('↩ Znova otvoriť')}</button>
        <button class="btn btn-ghost btn-sm" data-flow-case="resolve" data-id="${esc(c.id)}">${Tx('✓ Vyriešené znova (uzavrie ${n})', {n: n})}</button>
      </div></div>`;
  }
  function eventBtn(x){
    if (!x || x.kind !== 'event' || !x.email_rowid) return '';
    return `<button class="btn btn-ghost btn-sm" data-flow-event="${esc(String(x.email_rowid))}" title="${Tx('Otvorí správu a AI navrhne udalosť do kalendára (existujúci postup gen_event → Pridať do kalendára); po pridaní sa akcia uzavrie automaticky')}">${Tx('📅 vytvoriť udalosť')}</button>`;
  }
  function applyCard(card, c, full){
    if (!card || !c) return;
    const old = card.querySelector('[data-flow-late]'); if (old) old.remove();
    const badge = card.querySelector('.c-top .vchip');
    if (lateN(c) && badge) badge.insertAdjacentHTML('afterend', lateChip(c));
    if (!full) return;
    const ob = card.querySelector('[data-flow-banner]'); if (ob) ob.remove();
    const top = card.querySelector('.c-top');
    if (lateN(c) && top) top.insertAdjacentHTML('afterend', banner(c));
    (c.actions && c.actions.items || []).forEach(x => {
      if (x.kind !== 'event' || !x.email_rowid) return;
      const btn = card.querySelector(`[data-act-status="done"][data-aid="${x.id}"]`);
      if (btn && !btn.parentElement.querySelector('[data-flow-event]')) btn.insertAdjacentHTML('beforebegin', eventBtn(x));
    });
  }
  function applyList(){ document.querySelectorAll('#center .case-grid .case-card[data-case]').forEach(card => applyCard(card, findCase(card.dataset.case), false)); }
  function applyDetail(){ const card = document.querySelector('#center .case-card[data-case-full]'); if (card) applyCard(card, findCase(card.dataset.case), true); }
  function wrap(){
    if (!window.Cases || window.Cases._flow) return;
    const Cs = window.Cases, m = Cs.mount, md = Cs.mountDetail;
    Cs.mount = async function(){ await m.apply(this, arguments); applyList(); };
    Cs.mountDetail = async function(){ await md.apply(this, arguments); applyDetail(); };
    Cs._flow = true;
  }
  wrap();

  document.addEventListener('click', e => {
    const ev = e.target.closest('[data-flow-event]');
    if (ev) { e.stopPropagation(); e.preventDefault(); const id = ev.dataset.flowEvent; if (typeof openMail === 'function') openMail(id).then(() => { if (typeof genEvent === 'function') genEvent(); }); return; }
    const b = e.target.closest('[data-flow-case]');
    if (b) { e.stopPropagation(); e.preventDefault(); if (typeof caseAction === 'function') caseAction(b.dataset.flowCase, b.dataset.id); return; }
  }, true);

  window.Flow = { chip, todayBtn, mountSettings, applyList, applyDetail, eventBtn, overdue: overdueList, days: DAYS };
  if (typeof state !== 'undefined' && state.view === 'triage' && typeof renderCenter === 'function') renderCenter();   // riadok Dnes po načítaní modulu
})();
