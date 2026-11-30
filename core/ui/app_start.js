/* app_start.js — časť app.js (krok 12b, 16. 11. 2026: rozdelenie bez zmeny logiky; načíta sa v index.html v poradí app.js, app_moduly.js, app_pohlady.js, app_nastavenia.js, app_pripady.js, app_mail.js, app_asistent.js, app_start.js): obsluha udalostí (bind) a štart aplikácie – musí byť posledná časť */
/* ---------- EVENTS ---------- */
function bind() {
  document.addEventListener('click', e => {
    if (e.target.id === 'mailModal' || e.target.closest('.m-close')) { closeMail(); return; }
    if (e.target.closest('#menuBtn')) { toggleRail(); return; }
    if (e.target.id === 'railBackdrop') { closeRail(); return; }

    const caseAdd = e.target.closest('[data-case-add]');
    if (caseAdd) { e.stopPropagation(); caseAddFromMail(caseAdd.dataset.from, caseAdd.dataset.domain); return; }

    const caseOpen = e.target.closest('[data-case-open]');   // detail prípadu: názov dlaždice, súvisiace prípady
    if (caseOpen) { e.preventDefault(); e.stopPropagation(); openCaseDetail(caseOpen.dataset.caseOpen); return; }
    if (e.target.closest('[data-case-back]')) { closeCaseDetail('cases'); return; }
    if (e.target.closest('[data-case-msgs]')) {
      const tid = window.Messages && Messages.caseThread ? Messages.caseThread() : null;
      closeCaseDetail('messages'); if (tid && Messages.openThread) Messages.openThread(tid); return;
    }
    const caseAct = e.target.closest('[data-case-act]');
    if (caseAct) { e.stopPropagation(); caseAction(caseAct.dataset.caseAct, caseAct.dataset.id); return; }
    const actSt = e.target.closest('[data-act-status]');
    if (actSt) { e.stopPropagation(); caseActionStatus(actSt.dataset.aid, actSt.dataset.actStatus); return; }

    const tDone = e.target.closest('[data-task-done]');
    if (tDone) { e.stopPropagation(); taskDone(tDone.dataset.taskDone); return; }
    const tEdit = e.target.closest('[data-task-edit]');
    if (tEdit) { e.stopPropagation(); taskFormShow(findTask(tEdit.dataset.taskEdit)); return; }
    const evEdit = e.target.closest('[data-ev-edit]');
    if (evEdit) { e.stopPropagation(); eventFormShow(findEvent(evEdit.dataset.evEdit)); return; }
    const modAct = e.target.closest('[data-mod-action]');
    if (modAct) { e.stopPropagation(); const i=modAct.dataset.modAction.indexOf(':'); modAction(modAct.dataset.modAction.slice(0,i), modAct.dataset.modAction.slice(i+1)); return; }

    const nav = e.target.closest('[data-view]');
    if (nav) {
      state.view = nav.dataset.view;
      try { localStorage.setItem('v6.view', state.view); } catch (e) {}
      if (state.view !== 'triage' || window.Hladanie) { state.search = ''; const si=$('#searchInput'); if(si) si.value=''; if(window.Hladanie) Hladanie.hladaj(''); }   // 25. 11. 2026: s hľadaním vo všetkých priečinkoch sa pole vyprázdni pri každom prechode v menu
      closeRail();   // na mobile zatvor drawer po výbere
      renderRail(); renderCenter(); renderCopilot(); return;
    }

    const delBtn = e.target.closest('[data-del]');
    if (delBtn) { e.stopPropagation(); deleteMail(delBtn.dataset.del); return; }
    const cardAct = e.target.closest('[data-card-act]');
    if (cardAct) { e.stopPropagation(); const cc = cardAct.closest('[data-mail]'); if (cc) cardAction(cardAct.dataset.cardAct, cc.dataset.mail); return; }
    const dAct = e.target.closest('[data-draft-act]');
    if (dAct) { e.stopPropagation(); draftAction(dAct.dataset.draftAct, dAct.dataset.did); return; }
    if (e.target.closest('[data-dclose]')) { closeMail(); return; }
    const dcard = e.target.closest('[data-draft]');
    if (dcard) { openDraft(dcard.dataset.draft); return; }
    const card = e.target.closest('[data-mail]');
    if (card) {
      state.selectedMail = card.dataset.mail; state.copOpen = true; renderCenter(); renderCopilot(); openMail(card.dataset.mail); return;
    }

    if (e.target.closest('#batch')) { approveRecommended(); return; }
    if (e.target.closest('#ask'))   { showBriefing(); return; }
    if (e.target.closest('#fetchBtn')) { runTask('fetch'); return; }
    if (e.target.closest('#logoutBtn')) {
      fetch('/api/auth/logout', {method:'POST'}).then(()=>location.href='/login.html').catch(()=>location.href='/login.html');
      return;
    }

    const act = e.target.closest('[data-act]');
    if (act) {
      const a = act.dataset.act;
      if (a==='send' || a==='edit') { const id=state.selectedMail; if(id) openMail(id).then(()=>genReply()); else toast(Tx('Vyber najprv správu')); }
      if (a==='task') { api('create_task',{id:state.selectedMail}).then(r=>{ if(r&&r.ok) toast(Tx('✓ Úloha vytvorená')); else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); }); }
      if (a==='genreply') { genReply(); }
      // 17. 11. 2026 (mapa tokov pošty §4 bod 10): akcie z okna správy menia aj zoznam v pamäti a prekreslia menu + zoznam (predtým až po obnovení stránky)
      if (a==='mktask') { const cm=currentMail; api('create_task',{id:cm&&cm.id}).then(r=>{ if(r&&r.ok){ toast(Tx('✓ Úloha vytvorená'),5); addSaved(5); TASKS.later.push({ id:String(r.task_id), title:r.title, due:'', notes:Tx('Z e-mailu od: ')+((cm&&cm.from)||''), overdue:false, tags:[{t:Tx('AI z mailu'), c:'ai'}], owner:'me', shared:null }); refreshAfterMailAction(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); }); }
      if (a==='markread') { const id=currentMail&&currentMail.id; api('mark_read',{id}).then(r=>{ if(r&&r.ok){ const m=MAILS.find(x=>x.id==id); if(m) m.unread=false; toast(Tx('✓ Označené ako prečítané')); closeMail(); refreshAfterMailAction(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); }); }
      if (a==='markunread') { const id=currentMail&&currentMail.id; api('mark_unread',{id}).then(r=>{ if(r&&r.ok){ const m=MAILS.find(x=>x.id==id); if(m) m.unread=true; toast(Tx('◐ Označené neprečítané — spracuje sa pri ďalšom behu')); closeMail(); refreshAfterMailAction(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); }); }
      if (a==='sendreply') { sendReply(); }
      if (a==='genevent') { genEvent(); }
      if (a==='mailchat') { toggleMailChat(); }
      if (a==='verdictok' || a==='verdictwrong') {   // F13 (14. 10. 2026): potvrdenie / vyvrátenie verdiktu → vzorový prípad
        api(a==='verdictok'?'verdict_ok':'verdict_wrong',{id:currentMail&&currentMail.id}).then(r=>{
          if(r&&r.ok){ toast((a==='verdictok'?Tx('✔ Verdikt potvrdený'):Tx('✘ Verdikt označený ako nesprávny'))+Tx(' – vzorov: ')+r.examples+(r.pattern==='impersonation'?Tx(' · pravidlo „podvod z našej identity → Kôš" zapnuté'):''),6); }
          else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
        });
      }
      if (a==='mailchatsend') { mailChatSend(); }
      if (a==='asstsend') { asstSend(); }
      if (a==='asstnew') { asstNewThread(); }
      if (a==='asstdel') { asstDeleteThread(); }
      if (a==='caseadd') { if(currentMail) caseAddFromMail(currentMail.from_addr, currentMail.domain); }
      if (a==='saveevent') { saveEvent(); }
      if (a==='savesettings') { saveSettings(); }
      if (a==='validatecore') { validateCore(); }
      if (a==='batchdel') { batchDelete(act.dataset.group); }
      if (a==='acct-add') { showAcctForm(null); }
      if (a==='acct-edit') { editAccount(act.dataset.id); }
      if (a==='acct-del') { deleteAccount(act.dataset.id); }
      if (a==='acct-test') { testAccountRow(act.dataset.id); }
      if (a==='acct-save') { saveAccount(); }
      if (a==='acct-testform') { testAccountForm(); }
      if (a==='acct-cancel') { const f=document.getElementById('acctForm'); if(f) f.innerHTML=''; }
      if (a==='canceldraft') { const box=$('#mailModal .modal-actions'); if(box) box.innerHTML = modalActionsHTML(); }
      if (a==='newtask') { taskFormShow(null); }
      if (a==='tasksave') { taskSave(); }
      if (a==='taskcancel') { const b=document.getElementById('taskForm'); if(b) b.innerHTML=''; }
      if (a==='casenew') { caseFormShow(); }   // 25. 11. 2026: „＋ Založiť prípad“ (app_pripady.js)
      if (a==='casecreate') { caseCreate(); }
      if (a==='casecancel') { caseFormHide(); }
      if (a==='calprev') { const r=calRefInit(); r.m--; if(r.m<0){r.m=11;r.y--;} renderCenter(); }
      if (a==='calnext') { const r=calRefInit(); r.m++; if(r.m>11){r.m=0;r.y++;} renderCenter(); }
      if (a==='caltoday') { const d=new Date(); calRef={y:d.getFullYear(), m:d.getMonth()}; renderCenter(); }
      if (a==='calsync') { calSync(); }
      if (a==='evsave') { eventSave(); }
      if (a==='evdelete') { eventDelete(); }
      if (a==='evcancel') { const b=document.getElementById('eventForm'); if(b) b.innerHTML=''; }
      if (a==='savecoreprompts') { saveCorePrompts(); }
      if (a==='ekosend') { ekoSend(); }
      if (a==='hlasotvor') { hlasOtvor(); }
      if (a==='hlasnast') { hlasOtvor(false, 'nastavenia'); }
      if (a==='archive') { const id=currentMail&&currentMail.id; api('archive',{id}).then(r=>{ if(r&&r.ok){ _removeMail(id); toast(Tx('⌫ Archivované'),3); addSaved(3); closeMail(); refreshAfterMailAction(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); }); }   // 17. 11. 2026: karta zmizne hneď (ako pri Vymazať)
      if (a==='forward') { forwardMail(); }
      if (a==='restore') { restoreMail(); }   // 25. 11. 2026: z Koša / Archívu do Doručených (app_mail.js)
      if (a==='delete') { const id=currentMail&&currentMail.id; api('delete',{id}).then(r=>{ if(r&&r.ok){ _removeMail(id); toast(Tx('🗑️ Presunuté do Koša'),2); closeMail(); renderRail(); renderCenter(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); }); }
      return;
    }

    const msBtn = e.target.closest('[data-mailstate]');
    if (msBtn) { state.mailState = msBtn.dataset.mailstate; renderCenter(); return; }

    const bulkBtn = e.target.closest('[data-bulk]');
    if (bulkBtn) { bulkAction(bulkBtn.dataset.bulk); return; }

    if (e.target.closest('[data-empty-trash]')) { emptyTrash(); return; }
    if (e.target.closest('[data-pending-retry]')) { retryPending(); return; }
    if (e.target.closest('[data-dismiss-old]')) { dismissOldProposals(); return; }

    const cfBtn = e.target.closest('[data-confirm]');
    if (cfBtn) { asstConfirm(cfBtn); return; }

    const sortBtn = e.target.closest('[data-sort]');
    if (sortBtn) { state.sort = sortBtn.dataset.sort; renderCenter(); return; }

    const chip = e.target.closest('[data-filter]');   // Triage v2: aj riadok „Dnes"
    if (chip && chip.dataset.filter) { state.filter = state.filter===chip.dataset.filter && chip.classList.contains('on') ? 'all' : chip.dataset.filter; renderCenter(); return; }
    const grp = e.target.closest('[data-group]');
    if (grp) { state.group = grp.dataset.group; try { localStorage.setItem('v6.group', state.group); } catch (e2) {} renderCenter(); return; }
    if (e.target.closest('[data-copilot]')) { if (!state.selectedMail) { toast(Tx('Vyber najprv mail — AI panel sa otvorí k nemu')); return; } state.copOpen = !state.copOpen; renderCenter(); renderCopilot(); return; }
    if (e.target.closest('[data-cases-all]')) { state.casesAll = !state.casesAll; renderRail(); return; }

    if (e.target.closest('[data-acct-clear]')) { state.account = null; renderRail(); renderCenter(); return; }
    const acct = e.target.closest('[data-acct]');
    if (acct) { const id = acct.dataset.acct; state.account = (state.account===id ? null : id); renderRail(); renderCenter(); return; }
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') closeMail();
    if (e.key === 'Enter' && e.target && e.target.id === 'ekoQ') { e.preventDefault(); ekoSend(); }
    if (e.key === 'Enter' && e.target && e.target.id === 'asstQ') { e.preventDefault(); asstSend(); }
    if (e.key === 'Enter' && e.target && e.target.id === 'mailChatQ') { e.preventDefault(); mailChatSend(); }
  });
  // delegovaný handler pre prepínač typu účtu (nahrádza inline onchange — kvôli CSP script-src 'self')
  document.addEventListener('change', e => {
    const t = e.target; if (!t) return;
    if (t.id === 'af-kind') { acctPreset(); return; }
    if (t.id === 'triCat') { state.filter = t.value || 'all'; renderCenter(); return; }     // Triage v2: rozbaľovacie Kategórie / Návrhy AI
    if (t.id === 'triProp') { state.filter = t.value || 'all'; renderCenter(); return; }
    if (t.id === 'asstThreads') { asstSwitchThread(t.value); return; }
    if (t.dataset && t.dataset.actChange) { if (t.value) caseActionStatus(t.dataset.actChange, 'modified', t.value); return; }
    if (t.dataset && t.dataset.modEnable) { setModuleEnabled(t.dataset.modEnable, t.checked); return; }
    if (t.dataset && t.dataset.modGrant) { const i=t.dataset.modGrant.lastIndexOf(':'); setGrant(t.dataset.modGrant.slice(0,i), t.dataset.modGrant.slice(i+1), t.checked); return; }
  });
}

/* ---------- INIT ---------- */
renderRail();
renderCenter();
renderCopilot();
bind();
// detail prípadu: späť/vpred v prehliadači a vložený odkaz #case/<id> pri otvorenej aplikácii
function onCaseHash(){
  const id = caseIdFromHash();
  if (id) { if (state.view!=='case' || state.caseId!==id) openCaseDetail(id); }
  else if (state.view==='case') closeCaseDetail(state.caseFrom && state.caseFrom!=='case' ? state.caseFrom : 'cases');
}
window.addEventListener('popstate', onCaseHash);
window.addEventListener('hashchange', onCaseHash);
loadModules();   // data-driven nav + mail akcie z povolených modulov
const searchEl = $('#searchInput');
if (searchEl && state.search) searchEl.value = state.search;   // 25. 11. 2026: príchod s #hladaj/<dopyt>
if (searchEl) searchEl.addEventListener('input', e => {
  state.search = e.target.value.trim();
  if (window.Hladanie) { Hladanie.hladaj(state.search); return; }   // 25. 11. 2026: hľadá vo všetkých priečinkoch, výsledok po sekciách (ui/hladanie.js); nižšie pôvodné správanie bez súboru
  if (state.view === 'sent' && window.Sent) { Sent.search(state.search); return; }   // Odoslaná pošta: hľadanie v odoslaných (nie prepnutie na Triage)
  if (state.view !== 'triage') { state.view = 'triage'; renderRail(); renderCopilot(); }
  renderCenter();
});

// Aktuálny prihlásený užívateľ → iniciálky v avatare + tooltip
fetch('/api/auth/me').then(r=>r.json()).then(d=>{
  if (!d || !d.user) return;
  const av = $('#avatar'); if (!av) return;
  const nm = d.user.name || d.user.email || '';
  av.textContent = (nm.trim().split(/\s+/).map(w=>w[0]).join('').slice(0,2) || '?').toUpperCase();
  av.title = `${nm}${d.user.role==='admin'?Tx(' (správca)'):''} — ${d.user.email||''}`;
}).catch(()=>{});
