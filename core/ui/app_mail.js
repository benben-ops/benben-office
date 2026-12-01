/* app_mail.js — časť app.js (krok 12b, 16. 11. 2026: rozdelenie bez zmeny logiky; načíta sa v index.html v poradí app.js, app_moduly.js, app_pohlady.js, app_nastavenia.js, app_pripady.js, app_mail.js, app_asistent.js, app_start.js): Copilot, oznam (toast), okno správy, akcie nad mailom, hromadné akcie */
/* ---------- COPILOT ---------- */
function renderCopilot() {
  const m = MAILS.find(x=>x.id===state.selectedMail);
  const cop = $('#copilot');
  const tri = ['triage','respond','waiting'].includes(state.view);
  const bodyEl = document.querySelector('.body'); if (bodyEl) bodyEl.classList.toggle('nocop', tri && !(m && state.copOpen));   // Triage v2 §D5: AI panel len pri vybranom maile
  if (!tri) {
    if (state.view==='messages' && window.Messages && Messages.renderCase) { Messages.renderCase(); return; }   // Správy v2 (12. 10. 2026): pravý stĺpec = karta prípadu vlákna
    const ht = cop.querySelector('.cop-head .ht'), hs = cop.querySelector('.cop-head .hs');
    if (ht) ht.textContent = '✦ AI Copilot'; if (hs) hs.textContent = Tx('Analyzujem…');
    cop.querySelector('.cop-body').innerHTML = `
      <div class="cop-section">
        <div class="lbl">✦ AI Copilot</div>
        <div class="cop-analysis">${Tx('Vyber mail v Triage a zobrazí sa tu AI analýza, návrh riešenia a draft odpovede v tvojom štýle — vždy s tvojím potvrdením pred odoslaním.')}</div>
      </div>`;
    return;
  }
  if (!m) return;
  const copDraft = m.draft_style ? m.draft : null;   // 17. 11. 2026: m.draft je odteraz id otvoreného návrhu (nie text) – stará vetva s textom draftu ostáva vypnutá ako doteraz
  cop.querySelector('.cop-head .hs').textContent = Tx('Analyzujem: ${m.from} ${m.dom}', {'m.from': m.from, 'm.dom': m.dom});
  cop.querySelector('.cop-body').innerHTML = `
    <div class="cop-section">
      <div class="lbl">${Tx('✦ Analýza')}</div>
      <div class="cop-analysis">${esc(m.ai_analysis)}</div>
    </div>
    <div class="cop-section">
      <div class="lbl">${Tx('💡 Návrh riešenia')}</div>
      <div class="solution">
        ${m.solutions.map((s,i)=>`<div class="s-row" style="margin-bottom:${i<m.solutions.length-1?'8px':'0'}"><span class="s-num">${i+1}</span><span>${esc(s)}</span></div>`).join('')}
      </div>
    </div>
    ${copDraft?`
    <div class="cop-section">
      <div class="lbl">${Tx('✉️ Draft odpovede')}</div>
      <div class="draft">
        <div class="d-head"><span>${Tx('✦ AI draft v tvojom štýle')}</span><span>${Tx('upraviteľné')}</span></div>
        <div class="d-body">${esc(copDraft)}</div>
        <div class="d-style">${esc(m.draft_style)}</div>
      </div>
    </div>`:''}
    <div class="confirm-row">
      ${copDraft
        ? `<button class="btn btn-approve" data-act="send">${Tx('✓ Potvrdiť a odoslať')}</button><button class="btn btn-ghost" data-act="edit">${Tx('Upraviť')}</button>`
        : `<button class="btn btn-approve" data-act="task">${Tx('✓ Potvrdiť — vytvoriť úlohu')}</button><button class="btn btn-ghost" data-act="edit">${Tx('Upraviť')}</button>`}
    </div>
    <div class="hil-note"><span>🔒</span><span>${Tx('<b>Human-in-the-loop:</b> AI nič neodošle ani nevykoná v tvojom mene bez tohto potvrdenia.')}</span></div>
  `;
}

/* ---------- TOAST ---------- */
let toastT;
function toast(msg, sec) { // 2026-10-12: druhý parameter = sekundy (volania ho už dávno posielali, no ignoroval sa — dlhé hlásenia zmizli po 2,6 s)
  const el = $('#toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastT);
  toastT = setTimeout(()=>el.classList.remove('show'), Math.max(1, Number(sec) || 2.6) * 1000);
}
function addSaved(){ /* demo metrika „ušetrené min" odstránená (F5.6) */ }

/* ---------- MAIL MODAL (čítanie celej správy) ---------- */
const PRIO_MODAL = { crit:'var(--p-crit)', high:'var(--p-high)', act:'var(--p-act)', info:'var(--p-info)', noise:'var(--p-noise)' };
let currentMail = null;
async function api(type, payload){
  try { return await fetch('/api/action', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({type, ...payload})}).then(r=>r.json()); }
  catch(e){ return {ok:false, error:Tx('sieťová chyba')}; }
}
async function modAction(key, action){
  if(!currentMail){ toast(Tx('⚠️ Otvor najprv e-mail')); return; }
  toast(Tx('✦ Spúšťam akciu modulu…'));
  let res = null;
  try { res = await fetch('/api/mod/'+encodeURIComponent(key)+'/'+encodeURIComponent(action),
      {method:'POST',headers:{'Content-Type':'application/json'},
       body:JSON.stringify({id:currentMail.id, email_id:currentMail.msg_id})}).then(r=>r.json()); }
  catch(e){ res = {ok:false, error:Tx('sieťová chyba')}; }
  if(res && res.ok){ toast(Tx('✓ Hotovo')); if(state.view==='mod:'+key && typeof loadEkoRecords==='function') loadEkoRecords(); }
  else toast('⚠️ '+((res&&res.error)||Tx('akcia zlyhala')));
}

/* ---------- Mazanie do Koša ---------- */
function _removeMail(id){ const i=MAILS.findIndex(m=>m.id==id); if(i>=0) MAILS.splice(i,1); }
async function cardAction(type, id){
  const r = await api(type, {id});
  if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('akcia zlyhala'))); return; }
  const m = MAILS.find(x=>x.id==id);
  if(type==='mark_read'){ if(m) m.unread=false; toast(Tx('✓ Prečítané', null, 'hlasenie'), 2); }
  else if(type==='mark_unread'){ if(m) m.unread=true; toast(Tx('◐ Neprečítané'), 2); }
  else if(type==='archive'){ _removeMail(id); toast(Tx('⌫ Archivované'), 2); }
  else if(type==='create_task'){ toast(Tx('✓ Úloha vytvorená'), 2); }
  else if(type==='done'||type==='undone'){ if(window.Counts) Counts.afterDone(type, m); }   // F1 (5. 11. 2026): ✔ Hotovo bez reloadu (ui/counts.js)
  if(window.Bulk) Bulk.afterSingle(type, id, m);   // F2 (5. 11. 2026): hlásenie „Späť" 10 s (ui/bulk.js)
  renderRail(); renderCenter();
}
async function loadFolder(folder, title){
  const view = (folder==='archived') ? 'archive' : 'trash';
  const r = await fetch('/api/mails?folder='+encodeURIComponent(folder)).then(x=>x.json()).catch(()=>null);
  if (state.view !== view) return;   // user medzitým prepol pohľad
  const c = $('#center');
  if (!Array.isArray(r)) { c.innerHTML = viewList(title, Tx('⚠️ načítanie zlyhalo'), []); return; }
  const sub = Tx('${r.length} správ${1}', {'r.length': r.length, 1: r.length>=500?Tx(' (zobrazených prvých 500)'):''});
  const toolbar = (folder==='trash' && r.length) ? `<div class="batch-bar" style="margin-top:10px">
      <div class="spark">🔥</div>
      <div class="txt">${Tx('<b>Kôš</b> — správy sú vratné, kým ich natrvalo nevymažeš.')}</div>
      <button class="btn btn-approve" data-empty-trash>${Tx('🔥 Vyprázdniť Kôš (natrvalo)')}</button>
    </div>` : '';
  c.innerHTML = `<div class="view-head"><div><h1>${title}</h1><div class="sub">${sub}</div></div></div>${toolbar}${
    r.length ? r.map(mailCard).join('') : emptyState(Tx('Nič tu nie je'),Tx('Prázdne ✦'))}`;
  if (window.Bulk) Bulk.mountFolder(folder, r);   // F2 (5. 11. 2026): výber + Obnoviť / Natrvalo vymazať, bez tlačidla Archív v Archíve
}
async function emptyTrash(){
  if(!confirm(Tx('NATRVALO vymazať správy v Koši?\nTohto sa už NEDÁ vrátiť späť (vyprázdni sa Kôš na poštovom serveri – IMAP – pre všetky účty).\nChránené správy (hviezdička, prípad, otvorená úloha) ostanú v Koši.'))) return;
  const r = await fetch('/api/empty_trash',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(x=>x.json()).catch(()=>null);
  if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('nespustilo sa'))); return; }
  toast(Tx('🔥 Vyprázdňujem Kôš…')); await _pollRunDone(true, true);   // 25. 11. 2026: povie, koľko chránených ostalo v Koši
}
async function deleteMail(id){
  const r = await api('delete', {id});
  if(r && r.ok){ _removeMail(id); toast(Tx('🗑️ Presunuté do Koša'), 2); if(window.Bulk) Bulk.afterSingle('delete', id); renderRail(); renderCenter(); }   // F2: Späť
  else toast('⚠️ '+((r&&r.error)||Tx('mazanie zlyhalo')));
}
function groupBatchCount(g){
  return MAILS.filter(m => FILTERS[g] && FILTERS[g].fn(m) && (m.confidence||0)>=0.9 && (!state.account||m.acct===state.account)).length;
}
async function batchDelete(group){
  const n = groupBatchCount(group);
  if(!n){ toast(Tx('Žiadne maily s istotou ≥ 90 %')); return; }
  if(!confirm(Tx('Vymazať ${n} mailov skupiny „${BATCH_DELETE_GROUPS[group]||group}" do Koša?\n(istota ≥ 90 %; vratné v Gmaile 30 dní)', {n: n, 'BATCH_DELETE_GROUPS[group]||group': BATCH_DELETE_GROUPS[group]||group}))) return;
  const r = await fetch('/api/batch_delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({group})}).then(r=>r.json()).catch(()=>null);
  if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('nespustilo sa'))); return; }
  toast(Tx('🗑️ Mazanie spustené na pozadí…'), 3);
  for(let i=0;i<80;i++){
    await new Promise(res=>setTimeout(res,1500));
    const s = await fetch('/api/run_status').then(x=>x.json()).catch(()=>null);
    if(s && !s.running){ _hotovo(s, true); return; }
  }
  location.reload();
}
// 25. 11. 2026: po hromadnom behu podľa skupiny / návrhu AI povie, koľko chránených správ ostalo (s.last_protected – src/modules/ochrana.py)
function _hotovo(s, chranene, kos){   // chranene: true = počet zo stavu behu, číslo = počet z odpovede /api/batch; kos: vyprázdnenie Koša
  const n = typeof chranene === 'number' ? chranene : chranene ? ((s && s.last_protected) || 0) : 0;
  const veta = kos ? Tx('✓ Hotovo · V Koši ostali chránené správy: ${n} – majú hviezdičku, prípad alebo otvorenú úlohu; obnov ich alebo ich vymaž jednotlivo.', {n: n})
                   : Tx('✓ Hotovo · chránené správy ostali na mieste: ${n} – majú hviezdičku, prípad alebo otvorenú úlohu', {n: n});
  toast(n ? veta : Tx('✓ Hotovo — obnovujem'), n ? 6 : 3);
  setTimeout(()=>location.reload(), n ? 4500 : 700);
}
async function _pollRunDone(chranene, kos){
  for(let i=0;i<120;i++){
    await new Promise(res=>setTimeout(res,1500));
    const s = await fetch('/api/run_status').then(x=>x.json()).catch(()=>null);
    if(s && !s.running){ _hotovo(s, chranene, kos); return; }
  }
  location.reload();
}
async function bulkAction(action){
  if(action==='ai_proposals'){
    const pids = triageList().filter(m=>m.proposal && ['mark_read','archive','delete'].includes(m.proposal.action)).map(m=>m.id);
    if(!pids.length){ toast(Tx('Žiadne AI návrhy v zobrazení')); return; }
    if(!confirm(Tx('Spracovať ${pids.length} zobrazených správ podľa návrhu AI?\nKaždá dostane svoju navrhnutú akciu (prečítané / archív / kôš). Vratné v Gmaile.', {'pids.length': pids.length}))) return;
    const r = await fetch('/api/proposals_execute',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids:pids})}).then(x=>x.json()).catch(()=>null);
    if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('nespustilo sa'))); return; }
    toast(Tx('⏳ Spracúvam podľa návrhov…')); await _pollRunDone(true); return;
  }
  const ids = triageList().map(m=>m.id);
  if(!ids.length){ toast(Tx('Žiadne zobrazené správy')); return; }
  const naozaj = {archive:n=>Tx('Naozaj archivovať ${n} zobrazených správ?', {n: n}), delete:n=>Tx('Naozaj presunúť do Koša ${n} zobrazených správ?', {n: n})}[action];   // celé vety (jazyková vrstva, 22. 11. 2026)
  if(naozaj && !confirm(naozaj(ids.length))) return;
  const r = await fetch('/api/batch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action, ids})}).then(x=>x.json()).catch(()=>null);
  if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('nespustilo sa')), r && r.len_chranene ? 6 : undefined); return; }
  toast(Tx('⏳ Spustené na pozadí…')); await _pollRunDone(r.chranene_n || 0);
}
/* ── V6 F0: Nedoručené zmeny (pending_writes) + zahodenie starých návrhov ── */
async function loadPendingWrites(){
  const box = document.getElementById('pendingBox'); if(!box) return;
  const r = await fetch('/api/pending_writes').then(x=>x.json()).catch(()=>null);
  if(!r || !r.ok || !r.count){ box.innerHTML=''; return; }
  const OPL = {seen:Tx('prečítané', null, 'ui_posta'), unseen:Tx('neprečítané', null, 'ui_posta'), flag:Tx('hviezdička'), unflag:Tx('bez hviezdičky'), archive:Tx('archív'), trash:Tx('kôš')};
  const rows = r.items.slice(0,8).map(p=>`<div style="font-size:12px">• ${esc(p.subject||p.email_id||'?')} → ${Tx('<b>${OPL[p.op]||esc(p.op)}</b> · pokus ${p.attempts}/10${1}${2}', {'OPL[p.op]||esc(p.op)': OPL[p.op]||esc(p.op), 'p.attempts': p.attempts, 1: p.exhausted?` · <span style="color:var(--p-crit)">${Tx('vyčerpané')}</span>`:'', 2: p.last_error?` · <span style="color:var(--ink-3)">${esc(String(p.last_error).slice(0,80))}</span>`:''})}</div>`).join('');
  box.innerHTML = `<div class="batch-bar" style="margin-top:10px;flex-wrap:wrap">
    <div class="spark">⏳</div>
    <div class="txt">${Tx('<b>Nedoručené zmeny: ${r.count}</b> — IMAP zápis zlyhal, opakuje sa každých 5 min; v zozname vidíš stav SERVERA, nie tvoj klik.${rows}', {'r.count': r.count, rows: rows})}</div>
    <button class="btn btn-ghost btn-sm" data-pending-retry>${Tx('↻ Skúsiť teraz')}</button>
  </div>`;
}
async function retryPending(){
  const r = await fetch('/api/pending_retry',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(x=>x.json()).catch(()=>null);
  if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('nespustilo sa'))); return; }
  toast(Tx('⏳ Opakujem nedoručené zmeny…')); setTimeout(()=>location.reload(), 4000);
}
async function dismissOldProposals(){
  if(!confirm(Tx('Zahodiť všetky návrhy AI staršie ako 30 dní?\nV schránke sa nič nemení — len sa prestanú zobrazovať ako návrhy.'))) return;
  const r = await fetch('/api/proposals_dismiss_old',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({days:30})}).then(x=>x.json()).catch(()=>null);
  if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); return; }
  toast(Tx('🧹 Zahodených návrhov: ${r.dismissed}', {'r.dismissed': r.dismissed})); setTimeout(()=>location.reload(), 900);
}
async function approveRecommended(){
  if(!confirm(Tx('Schváliť odporúčané (${BATCH_COUNT})?\nSpam/Phishing → Kôš, Šum → Archív, ostatné s istotou ≥ 90 % → Prečítané.\n(vratné v Gmaile)', {BATCH_COUNT: BATCH_COUNT}))) return;
  const r = await fetch('/api/batch_approve',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(x=>x.json()).catch(()=>null);
  if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('nespustilo sa'))); return; }
  toast(Tx('⏳ Spracúvam odporúčania…')); await _pollRunDone(true);
}
async function openMail(id){
  const modal = $('#mailModal');
  try {
    const m = await fetch('/api/mail/'+encodeURIComponent(id)).then(r=>r.json());
    if (!m || m.error) { toast(Tx('⚠️ Správa sa nenašla')); return; }
    currentMail = m;
    const color = PRIO_MODAL[m.priority] || PRIO_MODAL.info;
    const vk = { do:'do', wait:'wait' }[m.ai_kind] || 'ai';
    const lm = MAILS.find(x=>x.id==m.id) || {};   // 17. 11. 2026: zodpovedané / vybavené zo zoznamu v pamäti (detail tieto polia nevracia), návrh z detailu
    // 25. 11. 2026: správa v Koši / Archíve – namiesto Prečítané/Neprečítané/Archív (uid po presune neplatí) tlačidlo „Obnoviť do Doručených“
    const vPriecinku = m.folder==='trash' || m.folder==='archived';
    modal.innerHTML = `
      <div class="modal">
        <div class="modal-head">
          <div class="m-strip" style="background:${color}"></div>
          <button class="m-close" title="${Tx('Zavrieť (Esc)')}">×</button>
          <div class="m-top">
            <span class="m-from">${esc(m.from)}</span>
            <span class="m-addr">${esc(m.from_addr)}</span>
            ${m.overenie==='pass' ? `<span class="vchip" title="${Tx('Poštový server schránky potvrdil, že správa prišla z domény odosielateľa (SPF, DKIM alebo DMARC).')}">${Tx('✓ overený odosielateľ')}</span>` : m.overenie==='fail' ? `<span class="vchip" style="color:var(--p-crit)" title="${Tx('Overenie odosielateľa neprešlo – adresa odosielateľa môže byť podvrhnutá.')}">${Tx('⚠ odosielateľ neoverený')}</span>` : m.overenie==='chyba' ? `<span class="vchip" title="${Tx('Poštový server schránky k správe výsledok overenia odosielateľa nepripísal.')}">${Tx('? overenie odosielateľa chýba')}</span>` : ''}
            ${mailStateChips({ replied: lm.replied, handled: lm.handled, draft: m.draft })}
            <span class="vchip ${vk}">✦ ${esc(m.ai_verdict)}</span>
            <span class="vchip conf">${Tx('istota ${Math.round((m.confidence||0)*100)} %', {'Math.round((m.confidence||0)*100)': Math.round((m.confidence||0)*100)})}</span>
          </div>
          <div class="m-subj">${esc(m.subj)}</div>
          <div class="m-date">${esc(m.date)}${m.unread?Tx(' · neprečítané'):''}</div>
        </div>
        ${m.ai_analysis?`<div class="modal-ai"><span class="m-ai-ic">✦</span><span class="m-ai-txt">${esc(m.ai_analysis)}</span></div>`:''}${window.Roles?Roles.chips(m,true):''}
        <div class="modal-body md">${renderMD(m.body, true)}</div>
        ${attachmentsHTML(m)}
        <div class="modal-actions">
          <button class="btn btn-ai" data-act="genreply">${Tx('✉️ Pripraviť odpoveď (AI)')}</button>
          <button class="btn btn-ghost" data-act="mktask">${Tx('＋ Úloha')}</button>
          <button class="btn btn-ghost" data-act="genevent">${Tx('📅 Udalosť (AI)')}</button>
          ${m.case
            ? `<span class="vchip case" style="align-self:center" title="${Tx('Patrí do sledovaného prípadu ${esc(m.case)}', {'esc(m.case)': esc(m.case)})}">${Tx('🗂️ Prípad')}</span>`
            : `<button class="btn btn-ghost" data-act="caseadd" title="${Tx('Pridať medzi sledované prípady (auto: e-mail pri gmail/freemail, inak doména)')}">${Tx('🗂️ Prípad')}</button>`}
          ${vPriecinku
            ? `<button class="btn btn-approve" data-act="restore" title="${Tx('Vrátiť správu z Koša alebo Archívu do Doručených (aj na poštovom serveri)')}">${Tx('↩ Obnoviť do Doručených')}</button>`
            : (m.unread
              ? `<button class="btn btn-ghost" data-act="markread">${Tx('✓ Prečítané')}</button>`
              : `<button class="btn btn-ghost" data-act="markunread">${Tx('◐ Neprečítané (spracovať)')}</button>`)
              + `<button class="btn btn-ghost" data-act="archive">${Tx('⌫ Archív')}</button>`}
          <button class="btn btn-ghost" data-act="forward" title="${Tx('Preposlať tento mail (vrátane príloh) inému príjemcovi')}">${Tx('↪ Preposlať')}</button>
          <button class="btn btn-ai" data-act="mailchat" title="${Tx('Spýtať sa AI nad touto správou (vlastný prompt)')}">${Tx('✦ Spýtať sa AI')}</button>
          ${m.ai_analysis?`<button class="btn btn-ghost" data-act="verdictok" title="${Tx('Verdikt AI je správny – uložiť ako vzorový prípad (model sa z neho učí; podvod z našej identity zapne pravidlo → Kôš)')}">${Tx('✔ Verdikt správny')}</button>
          <button class="btn btn-ghost" data-act="verdictwrong" title="${Tx('Verdikt AI je nesprávny – uložiť ako príklad, čo nerobiť')}">${Tx('✘ Nesprávny')}</button>`:''}
          ${moduleMailButtons()}
        </div>
        <div id="mailChatPanel" class="hidden" style="margin-top:12px;border-top:1px solid var(--line);padding-top:12px">
          <div class="c-title" style="margin-bottom:6px">${Tx('✦ AI chat nad touto správou')}</div>
          <div id="mailChatLog" class="eko-msgs"><div class="task-empty">${Tx('načítavam…')}</div></div>
          <div class="eko-input">
            <input id="mailChatQ" placeholder="${Tx('Zadaj prompt pre túto správu…')}" autocomplete="off"
              onkeydown="if(event.key==='Enter'){event.preventDefault();mailChatSend()}"
              style="flex:1;box-sizing:border-box;padding:9px 12px;border:1px solid var(--line);border-radius:10px;font:inherit;font-size:13px">
            <button class="btn btn-ai" data-act="mailchatsend">${Tx('Poslať')}</button>
          </div>
        </div>
      </div>`;
    modal.classList.remove('hidden');
  } catch(e){ toast(Tx('⚠️ Nepodarilo sa načítať správu')); }
}
// 17. 11. 2026 (mapa tokov pošty §4 bod 10): po akcii z okna správy prekresliť menu (počítadlá) vždy, stred len v pohľadoch so zoznamom
// mailov / návrhov / úloh / kalendára – Správy, prípad, skupiny a moduly si obsah načítavajú samy a nemajú sa kvôli tomu znova otvárať
function refreshAfterMailAction(){
  renderRail();
  if (['triage','respond','waiting','drafts','tasks','calendar','archive','trash'].includes(state.view)) renderCenter();
  if (state.view==='search' && window.Hladanie) Hladanie.obnov();   // 25. 11. 2026: výsledok hľadania po akcii znova zo služby (správa mohla zmeniť priečinok)
}
function closeMail(){ const m=$('#mailModal'); m.classList.add('hidden'); m.innerHTML=''; currentMail=null; }
// 25. 11. 2026: „↩ Obnoviť do Doručených“ z otvorenej správy v Koši / Archíve – tá istá akcia restore ako hromadná lišta (POST /api/batch, beh na pozadí)
async function restoreMail(){
  const id = currentMail && currentMail.id; if(!id || !window.Bulk) return;
  toast(Tx('↩ Obnovujem do Doručených…'), 10);
  const res = await Bulk.runBatch('restore', [{ ids: [String(id)] }]);
  if(res.applied.length){ toast(Tx('↩ Obnovené do Doručených'), 4); closeMail(); refreshAfterMailAction(); }
  else if(res.failed.length) toast('⚠️ ' + (res.failed[0].error || Tx('obnova zlyhala')), 6);   // chybu spustenia (beh prebieha…) už oznámil runBatch
}
async function forwardMail(){
  if(!currentMail){ toast(Tx('⚠️ Otvor najprv e-mail')); return; }
  const to=(prompt(Tx('Preposlať komu? Zadaj e-mailovú adresu príjemcu:'))||'').trim();
  if(!to) return;
  if(!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(to)){ toast(Tx('⚠️ Neplatná e-mailová adresa')); return; }
  const note=(prompt(Tx('Sprievodný text (voliteľné — môžeš nechať prázdne):'))||'').trim();
  toast(Tx('↪ Preposielam…'));
  const r=await api('forward',{id:currentMail.id, to_addr:to, note});
  if(r&&r.ok){ toast(Tx('✓ Preposlané')+(r.attached?Tx(' (${r.attached} príloh)', {'r.attached': r.attached}):'')+(r.warning?' — '+r.warning:''), r.warning?8:4); }
  else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
}
