/* app_asistent.js — časť app.js (krok 12b, 16. 11. 2026: rozdelenie bez zmeny logiky; načíta sa v index.html v poradí app.js, app_moduly.js, app_pohlady.js, app_nastavenia.js, app_pripady.js, app_mail.js, app_asistent.js, app_start.js): AI asistent, AI chat nad správou, úlohy AI, udalosť a odpoveď z okna správy */
/* ---------- AI ASISTENT (orchestrátor — ovláda appku) ---------- */
function viewAssistant(){
  return `
    <div class="view-head"><div><h1>${Tx('🤖 AI Asistent')}</h1>
      <div class="sub">${Tx('Spravuj schránku konverzáciou. Asistent číta sám; každú zmenu (prečítané, archív, mazanie, odpoveď, preposlanie…) najprv navrhne a ty ju potvrdíš.')}</div></div></div>
    <div class="asst-bar" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px">
      <select id="asstThreads" title="${Tx('Konverzácie')}"
        style="flex:1;min-width:160px;max-width:360px;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:inherit;font:inherit;font-size:13px"></select>
      <button class="btn btn-ghost btn-sm" data-act="asstnew" title="${Tx('Nová konverzácia')}">${Tx('➕ Nový')}</button>
      <button class="btn btn-ghost btn-sm" data-act="asstdel" title="${Tx('Zavrieť (zmazať) túto konverzáciu')}">${Tx('🗑 Zavrieť')}</button>
    </div>
    <div id="asstLog" class="eko-msgs" style="min-height:320px;max-height:60vh;overflow:auto">
      <div class="task-empty">${Tx('Napíš požiadavku — napr. „nájdi faktúry od Anthropic a prepošli ich účtovníčke" alebo „čo mi dnes prišlo dôležité?".')}</div>
    </div>
    <div class="eko-input">
      <input id="asstQ" placeholder="${Tx('Zadaj požiadavku pre asistenta…')}" autocomplete="off"
        onkeydown="if(event.key==='Enter'){event.preventDefault();asstSend()}"
        style="flex:1;box-sizing:border-box;padding:9px 12px;border:1px solid var(--line);border-radius:10px;font:inherit;font-size:13px">
      <button class="btn btn-ai" data-act="asstsend">${Tx('Poslať')}</button>
    </div>`;
}
function _asstEmpty(){
  const box=document.getElementById('asstLog');
  if(box) box.innerHTML=`<div class="task-empty">${Tx('Napíš požiadavku — asistent číta schránku sám a akcie navrhuje na potvrdenie.')}</div>`;
}
function _newThreadId(){ return (window.crypto&&crypto.randomUUID)?crypto.randomUUID():('t'+Date.now()+Math.random().toString(16).slice(2,8)); }
async function asstInit(){
  if(!state.asstThread) state.asstThread=_newThreadId();
  await asstLoadThreads();
  await asstLoadHistory();
}
async function asstLoadThreads(){
  const sel=document.getElementById('asstThreads'); if(!sel) return;
  const res=await fetch('/api/chat/threads').then(r=>r.json()).catch(()=>null);
  const threads=(res&&res.threads)||[];
  const opts=threads.map(t=>`<option value="${esc(t.thread_id)}">${esc(t.title)} (${t.count})</option>`);
  if(!threads.some(t=>t.thread_id===state.asstThread)) opts.unshift(`<option value="${esc(state.asstThread)}">${Tx('• Nová konverzácia')}</option>`);
  sel.innerHTML=opts.join('');
  sel.value=state.asstThread;
}
async function asstLoadHistory(){
  const box=document.getElementById('asstLog'); if(!box) return;
  const res=await fetch('/api/chat/history?thread_id='+encodeURIComponent(state.asstThread)).then(r=>r.json()).catch(()=>null);
  const h=(res&&res.history)||[];
  if(!h.length){ _asstEmpty(); return; }
  box.innerHTML=h.map(m=> m.role==='user'
    ? `<div class="eko-msg me">${esc(m.text)}</div>`
    : `<div class="eko-msg ai">${renderMD(m.text, true)}</div>`).join('');
  box.scrollTop=box.scrollHeight;
}
function asstSwitchThread(tid){ if(!tid||tid===state.asstThread) return; state.asstThread=tid; asstLoadHistory(); }
function asstNewThread(){ state.asstThread=_newThreadId(); asstLoadThreads(); _asstEmpty(); const q=document.getElementById('asstQ'); if(q) q.focus(); }
async function asstDeleteThread(){
  if(!state.asstThread) return;
  if(!confirm(Tx('Zavrieť (zmazať) túto konverzáciu? Históriu nebude možné obnoviť.'))) return;
  await fetch('/api/chat/delete_thread',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({thread_id:state.asstThread})}).catch(()=>null);
  toast(Tx('🗑 Konverzácia zavretá')); asstNewThread();
}
/* A2 (1. 12. 2026): pod tlačidlom návrhu sú vypísané SKUTOČNÉ údaje akcie (argumenty, s ktorými sa vykoná) – popis tlačidla skladá služba,
   ale čo presne navrhol model (adresát, text, prílohy), musí človek vidieť pred potvrdením. Názvy údajov sú technické kľúče akcie. */
function asstArgsHTML(args){
  const riadky = Object.keys(args||{}).map(k=>{
    const v = args[k]; let t = (v!==null && typeof v==='object') ? JSON.stringify(v) : String(v);
    if(t.length>300) t = t.slice(0,300)+'…';
    return `<div><b>${esc(k)}:</b> ${esc(t)}</div>`;
  });
  return riadky.length ? `<div class="asst-args" style="font-size:11px;color:var(--ink-3);margin:0 0 4px 8px;white-space:pre-wrap;overflow-wrap:anywhere">${riadky.join('')}</div>` : '';
}
function asstProposalsHTML(actions){
  if(!actions || !actions.length) return '';
  return `<div style="margin-top:10px;display:flex;flex-direction:column;gap:6px">`
    + `<div style="font-size:12px;color:var(--ink-3)">${Tx('Navrhované akcie (vykonajú sa až po potvrdení):')}</div>`
    + actions.map(a=>{
        const rid = a.args && a.args.rowid ? ' (#'+esc(String(a.args.rowid))+')' : '';
        return `<button class="btn ${a.destructive?'btn-approve':'btn-ghost'} btn-sm" data-confirm="${esc(a.token)}" data-destr="${a.destructive?1:0}" data-akcia="${esc(a.name||'')}" data-label="${esc(a.label)}">${a.destructive?'⚠️ ':'✓ '}${esc(a.label)}${rid}</button>${asstArgsHTML(a.args)}`;
      }).join('')
    + `</div>`;
}
async function asstSend(){
  const inp=document.getElementById('asstQ'); if(!inp) return;
  const q=(inp.value||'').trim(); if(!q) return;
  if(!state.asstThread) state.asstThread=_newThreadId();
  inp.value=''; inp.disabled=true;
  const box=document.getElementById('asstLog');
  if(box){ if(box.querySelector('.task-empty')) box.innerHTML=''; box.insertAdjacentHTML('beforeend', `<div class="eko-msg me">${esc(q)}</div><div class="eko-msg ai pending">${Tx('✦ pracujem… 0 s')}</div>`); box.scrollTop=box.scrollHeight; }
  let secs=0; const tmr=setInterval(()=>{secs++; const p=box&&box.querySelector('.eko-msg.ai.pending'); if(p)p.textContent=Tx('✦ pracujem… ${secs} s (môže trvať až ~2 min)', {secs: secs});},1000);
  const res=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({thread_id:state.asstThread, question:q})}).then(r=>r.json()).catch(()=>null);
  clearInterval(tmr); inp.disabled=false; inp.focus();
  const pend=box&&box.querySelector('.eko-msg.ai.pending');
  if(!res||!res.ok){ if(pend){pend.classList.remove('pending'); pend.textContent='⚠️ '+((res&&res.error)||Tx('chat zlyhal'));} toast('⚠️ '+((res&&res.error)||Tx('zlyhalo'))); return; }
  if(pend){ pend.classList.remove('pending'); pend.innerHTML = renderMD(res.reply||Tx('(bez odpovede)'), true) + asstProposalsHTML(res.proposed_actions); }
  if(box) box.scrollTop=box.scrollHeight;
  asstLoadThreads();   // po prvej správe sa vlákno objaví v zozname s titulkom
}
async function asstConfirm(btn){
  const token=btn.dataset.confirm, destr=btn.dataset.destr==='1', label=btn.dataset.label;
  /* krok 4e (23. 11. 2026): popis akcie príde zo služby preložený → akciu s Košom určuje kód akcie; porovnanie so slovenským popisom ostáva
     pre návrh zo staršej služby (tie isté dve akcie, ktorých popis obsahuje slovo „Kôš“). */
  const kos=['batch_approve','empty_trash'].indexOf(btn.dataset.akcia)>=0 || label.indexOf('Kôš')>=0;
  if(destr && !confirm(Tx('Naozaj vykonať: ${label}?\nTáto akcia mení schránku${1}.', {label: label, 1: kos?Tx(' a môže byť nezvratná'):''}))) return;
  btn.disabled=true; const orig=btn.textContent; btn.textContent='⏳ '+label;
  const res=await fetch('/api/chat/confirm',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token})}).then(r=>r.json()).catch(()=>null);
  if(res&&res.ok){ btn.textContent=Tx('✓ Vykonané — ')+label; btn.style.opacity='.6'; toast(Tx('✓ Vykonané')); }
  else { btn.disabled=false; btn.textContent=orig; toast('⚠️ '+((res&&res.error)||Tx('zlyhalo'))); }
}

/* ---------- PER-MESSAGE AI CHAT ---------- */
function toggleMailChat(){
  const p = document.getElementById('mailChatPanel'); if(!p) return;
  p.classList.toggle('hidden');
  if(!p.classList.contains('hidden')){ loadMailChat(); const q=document.getElementById('mailChatQ'); if(q) q.focus(); }
}
async function loadMailChat(){
  if(!currentMail) return;
  const res = await api('mail_chat_history', {id: currentMail.id});
  renderMailChat((res&&res.history)||[]);
}
function renderMailChat(history){
  const box = document.getElementById('mailChatLog'); if(!box) return;
  if(!history || !history.length){ box.innerHTML = `<div class="task-empty">${Tx('Zadaj prompt — AI spracuje túto konkrétnu správu.')}</div>`; return; }
  box.innerHTML = history.map(h=>`<div class="eko-msg ${h.role==='user'?'me':'ai'}">${esc(h.text)}</div>`).join('');
  box.scrollTop = box.scrollHeight;
}
async function mailChatSend(){
  const inp = document.getElementById('mailChatQ'); if(!inp || !currentMail) return;
  const q = (inp.value||'').trim(); if(!q) return;
  inp.value=''; inp.disabled=true;
  const box = document.getElementById('mailChatLog');
  if(box){ if(box.querySelector('.task-empty')) box.innerHTML=''; box.insertAdjacentHTML('beforeend', `<div class="eko-msg me">${esc(q)}</div><div class="eko-msg ai pending">${Tx('✦ pracujem… 0 s (môže trvať až ~2 min)')}</div>`); box.scrollTop=box.scrollHeight; }
  let secs=0;
  const tmr = setInterval(()=>{ secs++; const p=box&&box.querySelector('.eko-msg.ai.pending'); if(p) p.textContent=Tx('✦ pracujem… ${secs} s (môže trvať až ~2 min)', {secs: secs}); }, 1000);
  const res = await api('mail_chat', {id: currentMail.id, question:q});
  clearInterval(tmr);
  inp.disabled=false; inp.focus();
  const pend = box && box.querySelector('.eko-msg.ai.pending');
  if(res && res.ok){ if(pend){ pend.classList.remove('pending'); pend.textContent = res.answer||Tx('(prázdna odpoveď)'); } else { loadMailChat(); } }
  else { if(pend){ pend.classList.remove('pending'); pend.textContent='⚠️ '+((res&&res.error)||Tx('zlyhalo')); } toast('⚠️ '+((res&&res.error)||Tx('chat zlyhal'))); }
  if(box) box.scrollTop = box.scrollHeight;
}

async function runTask(kind){
  const label = kind==='fetch' ? Tx('Sťahujem novú poštu') : Tx('Synchronizujem');
  toast('⏳ '+label+Tx('… (môže chvíľu trvať)'));
  const res = await fetch('/api/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.json()).catch(()=>null);
  if(!res || !res.ok){ toast('⚠️ '+((res&&res.error)||Tx('zlyhalo'))); return; }
  let tries = 0;
  const iv = setInterval(async ()=>{
    tries++;
    const st = await fetch('/api/run_status').then(r=>r.json()).catch(()=>null);
    if(!st || !st.running){
      clearInterval(iv);
      toast(Tx('✓ Hotovo — ')+(kind==='fetch'?Tx('pošta stiahnutá a spracovaná'):Tx('synchronizované a spracované')), 6);
      setTimeout(()=>location.reload(), 1400);
    } else if(tries>120){ clearInterval(iv); }
  }, 5000);
}

async function showBriefing(){
  toast(Tx('✦ Generujem ranný súhrn… (~15 s)'));
  const res = await fetch('/api/briefing').then(r=>r.json()).catch(()=>null);
  if(!res || !res.ok){ toast('⚠️ '+((res&&res.error)||Tx('súhrn zlyhal'))); return; }
  const modal = $('#mailModal');
  modal.innerHTML = `
    <div class="modal" style="max-width:620px">
      <div class="modal-head">
        <div class="m-strip" style="background:var(--ai)"></div>
        <button class="m-close" title="${Tx('Zavrieť (Esc)')}">×</button>
        <div class="m-subj">${Tx('✦ Ranný briefing')}</div>
        <div class="m-date">${new Date().toLocaleDateString(I18N.loc)}</div>
      </div>
      <div class="modal-body md">${renderMD(res.briefing, true)}</div>
    </div>`;
  modal.classList.remove('hidden');
}

function modalActionsHTML(){
  const unread = currentMail && currentMail.unread;
  return `
    <button class="btn btn-ai" data-act="genreply">${Tx('✉️ Pripraviť odpoveď (AI)')}</button>
    <button class="btn btn-ghost" data-act="mktask">${Tx('＋ Úloha')}</button>
    <button class="btn btn-ghost" data-act="genevent">${Tx('📅 Udalosť (AI)')}</button>
    ${currentMail && (currentMail.folder==='trash' || currentMail.folder==='archived')   // 25. 11. 2026: v Koši / Archíve len obnova (ako openMail)
      ? `<button class="btn btn-approve" data-act="restore" title="${Tx('Vrátiť správu z Koša alebo Archívu do Doručených (aj na poštovom serveri)')}">${Tx('↩ Obnoviť do Doručených')}</button>`
      : (unread
        ? `<button class="btn btn-ghost" data-act="markread">${Tx('✓ Prečítané')}</button>`
        : `<button class="btn btn-ghost" data-act="markunread">${Tx('◐ Neprečítané (spracovať)')}</button>`)
        + `<button class="btn btn-ghost" data-act="archive">${Tx('⌫ Archív')}</button>`
        + `<button class="btn btn-ghost" data-act="delete" title="${Tx('Presunúť do Koša (vratné)')}">${Tx('🗑️ Vymazať')}</button>`}
    <button class="btn btn-ai" data-act="mailchat" title="${Tx('Spýtať sa AI nad touto správou (vlastný prompt)')}">${Tx('✦ Spýtať sa AI')}</button>
    ${currentMail&&currentMail.ai_analysis?`<button class="btn btn-ghost" data-act="verdictok" title="${Tx('Verdikt AI je správny – uložiť ako vzorový prípad')}">${Tx('✔ Verdikt správny')}</button>
    <button class="btn btn-ghost" data-act="verdictwrong" title="${Tx('Verdikt AI je nesprávny – uložiť ako príklad, čo nerobiť')}">${Tx('✘ Nesprávny')}</button>`:''}
    ${moduleMailButtons()}`;
}

async function genEvent(){
  if(!currentMail) return;
  const box = $('#mailModal .modal-actions');
  if(box) box.innerHTML = `<span style="color:var(--ink-3);font-size:13px">${Tx('✦ Hľadám udalosť v e-maile…')}</span>`;
  const res = await api('gen_event', {id: currentMail.id});
  if(!res || !res.ok){ toast('⚠️ '+((res&&res.error)||Tx('zlyhalo'))); if(box) box.innerHTML = modalActionsHTML(); return; }
  if(!res.has_event){ toast(Tx('ℹ️ AI nenašla v správe konkrétnu udalosť')); if(box) box.innerHTML = modalActionsHTML(); return; }
  window._ev = {duration_min: res.duration_min||60, location: res.location||''};
  const inp = 'box-sizing:border-box;padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit';
  if(box) box.innerHTML = `
    <div style="width:100%;display:grid;gap:8px">
      <label style="font-size:12px;color:var(--ink-3)">${Tx('Názov', null, 'ui_posta')}<input id="evSummary" value="${esc(res.summary)}" style="width:100%;${inp}"></label>
      <div style="display:flex;gap:8px">
        <label style="flex:1;font-size:12px;color:var(--ink-3)">${Tx('Dátum')}<input id="evDate" type="date" value="${esc(res.date)}" style="width:100%;${inp}"></label>
        <label style="width:120px;font-size:12px;color:var(--ink-3)">${Tx('Čas')}<input id="evTime" type="time" value="${esc(res.time||'')}" style="width:100%;${inp}"></label>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn btn-approve" data-act="saveevent">${Tx('✓ Pridať do kalendára')}</button>
        <button class="btn btn-ghost" data-act="canceldraft">${Tx('Zrušiť')}</button>
      </div>
    </div>`;
}

async function saveEvent(){
  if(!currentMail) return;
  const summary = ($('#evSummary')||{}).value, date = ($('#evDate')||{}).value, time = ($('#evTime')||{}).value;
  if(!summary || !date){ toast(Tx('⚠️ Vyplň názov a dátum')); return; }
  const res = await api('create_event', {id: currentMail.id, summary, date, time, duration_min:(window._ev||{}).duration_min||60, location:(window._ev||{}).location||''});
  if(res && res.ok){
    // 17. 11. 2026: udalosť hneď do zoznamu v pamäti + prekresliť (počítadlo Kalendár, zobrazený mesiac) – predtým až po obnovení stránky
    if(typeof EVENTS!=='undefined'){
      const st = res.start || '', en = new Date(new Date(st).getTime() + ((window._ev||{}).duration_min||60)*60000);
      const p2 = n=>String(n).padStart(2,'0');
      EVENTS.push({ id:String(res.event_id), summary, start:st, end: isNaN(en) ? st : `${en.getFullYear()}-${p2(en.getMonth()+1)}-${p2(en.getDate())}T${p2(en.getHours())}:${p2(en.getMinutes())}:00`,
        location:(window._ev||{}).location||'', notes:Tx('Z e-mailu: ')+(currentMail.subj||''), ical_uid:null, when:Tx('${den} ${datum} o ${cas}', {den: [Tx('nedeľa'),Tx('pondelok'),Tx('utorok'),Tx('streda'),Tx('štvrtok'),Tx('piatok'),Tx('sobota')][new Date(st).getDay()]||'', datum: I18N.lang==='sk' ? (+date.slice(8,10))+'.'+(+date.slice(5,7))+'.' : I18N.den(st), cas: time||'09:00'}), source:'ai' });
      EVENTS.sort((x,y)=>String(x.start).localeCompare(String(y.start)));
    }
    toast(Tx('📅 Pridané do kalendára'), 4); addSaved(4); closeMail(); refreshAfterMailAction();
  }
  else toast('⚠️ '+((res&&res.error)||Tx('zlyhalo')));
}

let _inlineDraftId = null;   // návrh otvorený priamo v detaile mailu (prílohy cez DraftAtt)
async function genReply(){
  if(!currentMail) return;
  const box = $('#mailModal .modal-actions');
  if(box) box.innerHTML = `<span style="color:var(--ink-3);font-size:13px">${Tx('✦ Generujem návrh odpovede… (~20 s)')}</span>`;
  const res = await api('gen_reply', {id: currentMail.id});
  if(!res || !res.ok){ toast('⚠️ '+((res&&res.error)||Tx('AI zlyhalo'))); if(box) box.innerHTML = modalActionsHTML(); return; }
  // 17. 11. 2026 (mapa tokov pošty §4 bod 11): návrh sa uložil do Navrhnutých odpovedí → zoznam DRAFTS, počítadlo a štítok „návrh – neodoslaný“ hneď
  // (opakované generovanie prepíše ten istý návrh – rovnaké draft_id)
  if(res.draft_id && typeof DRAFTS!=='undefined'){
    const i = DRAFTS.findIndex(d=>d.id===res.draft_id); if(i>=0) DRAFTS.splice(i,1);
    DRAFTS.unshift({ id:res.draft_id, email_rowid:currentMail.id, to_addr:res.to, subject:res.subject, snip:(res.draft||'').slice(0,200),
      orig_from:currentMail.from, attach_count:0, source:'button', reason:Tx('tlačidlo Pripraviť odpoveď (AI)'), recipient_changed:false, time:'', ts:Math.floor(Date.now()/1000) });
    const lm = MAILS.find(x=>x.id==currentMail.id); if(lm) lm.draft = res.draft_id;
    refreshAfterMailAction();
  }
  if(box) box.innerHTML = `
    <div style="width:100%">
      <div class="draft" style="margin-bottom:8px">
        <div class="d-head"><span>${Tx('✦ AI draft — uprav podľa seba')}</span><span>${esc(res.to)}</span></div>
        <textarea id="draftText" style="width:100%;box-sizing:border-box;border:none;padding:12px;font:inherit;font-size:13px;line-height:1.6;min-height:170px;resize:vertical;outline:none">${esc(res.draft)}</textarea>
      </div>
      <div id="dAtts" style="margin-bottom:8px"></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn btn-approve" data-act="sendreply">${Tx('✓ Potvrdiť a odoslať')}</button>
        <button class="btn btn-ghost" data-act="canceldraft">${Tx('Zrušiť')}</button>
      </div>
      <div class="hil-note" style="margin-top:8px"><span>🔒</span><span>${Tx('Odošle sa až po tomto potvrdení, z tvojej adresy.')}</span></div>
    </div>`;
  // 18. 11. 2026 (Bohuslav, TG): prílohy aj tu, v návrhu priamo v detaile mailu – rovnaký blok ako v okne Navrhnutá odpoveď (DraftAtt, ui/app_pohlady.js)
  _inlineDraftId = res.draft_id || null;
  if(res.draft_id && typeof DraftAtt !== 'undefined'){
    const r = await fetch('/api/draft/'+encodeURIComponent(res.draft_id)).then(x=>x.json()).catch(()=>null);
    if(r && r.ok && _inlineDraftId === res.draft_id){ DraftAtt.start(r.draft); DraftAtt.render(); }
  }
}

async function sendReply(){
  const ta = $('#draftText'); if(!ta || !currentMail) return;
  const body = ta.value.trim();
  if(!body){ toast(Tx('⚠️ Prázdny text')); return; }
  toast(Tx('✉️ Odosielam…'));
  const id = currentMail.id;
  // 18. 11. 2026: s prílohami sa odosiela uložený návrh (služba ich priloží); bez príloh pôvodná cesta bez zmeny
  const did = _inlineDraftId, att = (did && typeof DraftAtt !== 'undefined') ? (DraftAtt.ids(did) || []) : [];
  let res;
  if(att.length){
    const post = p => fetch('/api/draft_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(p)}).then(x=>x.json()).catch(()=>null);
    const u = await post({id:did, action:'update', body, attach:att});
    if(!u || !u.ok){ toast('⚠️ '+((u&&u.error)||Tx('návrh s prílohami sa nepodarilo uložiť'))); return; }
    res = await post({id:did, action:'send'});
  } else res = await api('send_reply', {id, body});
  if(res && res.ok){
    // 17. 11. 2026 (mapa tokov pošty §4 body 2, 3): služba zapísala odpoveď + vybavené + prečítané a uzavrela návrhy k mailu → to isté v pamäti
    // a prekresliť menu + zoznam (ako pri ✔ Hotovo v ui/counts.js) – mail zmizne z „Treba odpovedať“ bez obnovenia stránky
    const m = MAILS.find(x=>x.id==id);
    if(m){ m.replied = true; m.handled = true; m.unread = false; m.draft = null; }
    if(typeof DRAFTS!=='undefined') for(let i=DRAFTS.length-1;i>=0;i--) if(String(DRAFTS[i].email_rowid)===String(id)) DRAFTS.splice(i,1);
    toast(Tx('✓ Odoslané')+(res.attached?Tx(' (${res.attached} príloh)', {'res.attached': res.attached}):''), 9); addSaved(9); closeMail(); refreshAfterMailAction();
  }
  else toast('⚠️ '+((res&&res.error)||Tx('odoslanie zlyhalo')));
}
