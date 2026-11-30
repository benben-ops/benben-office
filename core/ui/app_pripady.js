/* app_pripady.js — časť app.js (krok 12b, 16. 11. 2026: rozdelenie bez zmeny logiky; načíta sa v index.html v poradí app.js, app_moduly.js, app_pohlady.js, app_nastavenia.js, app_pripady.js, app_mail.js, app_asistent.js, app_start.js): Prípady, detail prípadu, zdieľané, prázdny stav */
const CASE_STATE = {
  action_pending: {t:Tx('Akcia'), c:'#E5484D'},
  task_active:    {t:Tx('Úloha aktívna'), c:'#F76808'},
  awaiting_reply: {t:Tx('Čaká odpoveď'), c:'#2563EB'},
  resolved:       {t:Tx('Vyriešené'), c:'#30A46C'},
  info:           {t:'Info', c:'#9A93A8'},
};
function caseBadge(s){ const x=CASE_STATE[s]||CASE_STATE.info; return `<span class="vchip" style="background:${x.c}22;color:${x.c}">${x.t}</span>`; }
const ACTION_KIND = {reply:Tx('✉️ odpovedať'), task:Tx('☑️ úloha'), event:Tx('📅 udalosť'), read:Tx('👁 prečítať'), none:'ℹ️ info'};
function caseActionsBlock(c){
  const a = c.actions; if(!a || !a.items || !a.items.length) return '';
  const open = a.items.filter(x=>x.open); const closed = a.items.length - open.length;
  if(!open.length) return `<div class="c-sub" style="margin-top:8px">${Tx('✅ Žiadne otvorené akcie (${closed} vybavených)', {closed: closed})}</div>`;
  return `<div class="c-ai" style="margin-top:8px;border-left-color:var(--p-crit)">
    <div style="font-weight:700;margin-bottom:4px">${Tx('Vyžadované akcie · ${a.pending} akčných / ${open.length} otvorených', {'a.pending': a.pending, 'open.length': open.length})}</div>
    ${open.map(x=>`<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding:3px 0;font-size:12px">
      <span class="vchip" title="#${x.id} · ${esc(x.status)}">${ACTION_KIND[x.kind]||esc(x.kind)}</span>
      <span style="flex:1;min-width:140px" title="${esc(x.note||'')}">${esc(x.subject||x.note||Tx('odporúčanie prípadu'))}${x.from?` <span style="color:var(--ink-3)">· ${esc(x.from)}</span>`:''}</span>
      <button class="btn btn-ghost btn-sm" data-act-status="done" data-aid="${x.id}">${Tx('✓ Hotovo')}</button>
      <button class="btn btn-ghost btn-sm" data-act-status="rejected" data-aid="${x.id}">${Tx('✗ Zamietnuť')}</button>
      <select data-act-change="${x.id}" style="font-size:12px"><option value="">${Tx('Zmeniť na…')}</option>${Object.keys(ACTION_KIND).filter(k=>k!==x.kind).map(k=>`<option value="${k}">${ACTION_KIND[k]}</option>`).join('')}</select>
    </div>`).join('')}
    ${closed?`<div class="c-sub" style="margin-top:4px">${Tx('${closed} vybavených / zamietnutých', {closed: closed})}</div>`:''}
  </div>`;
}
async function caseActionStatus(aid, status, kind){
  const body = {type:'action_status', action_id:Number(aid), status}; if(kind) body.kind = kind;
  const res = await fetch('/api/case_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json()).catch(()=>null);
  if(!res || !res.ok){ toast('⚠️ '+((res&&res.error)||Tx('zlyhalo'))); return; }
  toast({done:Tx('✓ Akcia hotová'),rejected:Tx('✗ Akcia zamietnutá'),modified:Tx('✎ Akcia zmenená')}[status]||Tx('✓ Uložené'));
  if(state.view==='case'){ refreshCaseDetail(); return; }   // detail prípadu: bez reloadu, len nové dáta + prekreslenie
  setTimeout(()=>location.reload(), 350);
}

// 25. 11. 2026: posledné správy prípadu – predmet a „Otvoriť“ otvoria detail tej správy (aj v Koši), „Otvoriť všetky“ = hľadanie
// vo všetkých priečinkoch (@doména alebo adresa, ui/hladanie.js); bez timeline_mails (stará služba) ostáva pôvodný výpis predmetov
function caseTimeline(c){
  const tm = c.timeline_mails;
  if(!Array.isArray(tm)) return c.timeline.map(t=>`<div class="tl-item"><span class="tl-dot"></span>${esc(t)}</div>`).join('');
  const rows = tm.map(t=>`<div class="tl-item"><span class="tl-dot"></span><a href="#" data-hl-mail="${esc(t.id)}" style="flex:1;color:inherit;text-decoration:none" title="${Tx('Otvoriť túto správu')}">${esc(t.subj||Tx('(bez predmetu)'))}</a><button class="btn btn-ghost btn-sm" data-hl-mail="${esc(t.id)}" style="padding:0 8px" title="${Tx('Otvoriť túto správu')}">${Tx('Otvoriť')}</button></div>`).join('');
  const all = c.search_q ? `<button class="btn btn-ghost btn-sm" data-hl-all="${esc(c.search_q)}" style="margin-top:6px" title="${Tx('Pošta s hľadaním „${q}“ vo všetkých priečinkoch (Doručené, Odoslaná, Správy, Archív, Kôš…)', {q: esc(c.search_q)})}">${Tx('🔎 Otvoriť všetky')}</button>` : '';
  return rows + all;
}

// Plán detail prípadu v1 (12. 10. 2026): jedna karta prípadu — zdieľaná zoznamom (dlaždica) aj detailom (full)
function caseCardHtml(c, opts){
  const full = !!(opts && opts.full);
  return `
        <div class="case-card" data-case="${esc(c.id)}"${full?' data-case-full="1"':''}>
          <div class="c-top">
            <div class="c-ico" style="background:${c.color}">${c.ico}</div>
            <div style="flex:1">
              <div class="c-title" data-case-open="${esc(c.id)}" style="cursor:pointer" title="${Tx('Otvoriť detail prípadu')}">${esc(c.title)} ${c.watched?`<span title="${Tx('Sledované')}">👁</span>`:''}</div>
              <div class="c-sub">${esc(c.sub)}</div>
            </div>
            <div style="display:flex;flex-direction:column;gap:4px;align-items:flex-end">
              ${c.analyzing?`<span class="vchip" style="background:#7C5CFC22;color:#7C5CFC">${Tx('⏳ Analyzujem…')}</span>`:caseBadge(c.state)}
              ${(c.new_since>0)?`<span class="vchip" style="background:#2563EB22;color:#2563EB" title="${Tx('nových správ od poslednej AI analýzy')}">${Tx('🔵 ${c.new_since} nových', {'c.new_since': c.new_since})}</span>`:''}
            </div>
          </div>
          <div class="c-ai md">✦ ${renderMD(c.ai_summary || c.ai, true)}</div>
          ${c.ai_recommendation?`<div class="c-ai md" style="border-left-color:var(--p-act);background:#FFF8E7">🎯 ${renderMD(c.ai_recommendation, true)}</div>`:''}
          ${caseActionsBlock(c)}
          <div class="c-stats">
            <div>${Tx('<b>${c.mails}</b> mailov', {'c.mails': c.mails})}</div><div>${Tx('<b>${c.tasks}</b> úloh', {'c.tasks': c.tasks})}</div><div>${Tx('<b>${c.days}</b> dní', {'c.days': c.days})}</div>
          </div>
          <div class="timeline">
            ${caseTimeline(c)}
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:12px">
            <button class="btn btn-ai btn-sm" data-case-act="analyze" data-id="${esc(c.id)}" title="${Tx('Súhrn služby z e-mailov, Správ a Telegramu prípadu + návrh akcií (bez odoslania)')}">${Tx('✦ AI súhrn')}</button>
            <button class="btn btn-sm" data-case-act="preskumat" data-id="${esc(c.id)}" title="${Tx('Odovzdať prípad asistentovi (centrále): prečíta kontext, pripraví odpoveď/zmenu, zapíše po tvojom ok; odpoveď príde do Telegramu a do Správ')}">${Tx('🔎 Preskúmať')}</button>
            ${c.state==='resolved'
              ? `<button class="btn btn-ghost btn-sm" data-case-act="reopen" data-id="${esc(c.id)}">${Tx('↩ Otvoriť')}</button>`
              : `<button class="btn btn-ghost btn-sm" data-case-act="resolve" data-id="${esc(c.id)}">${Tx('✓ Vyriešené')}</button>`}
            <button class="btn btn-ghost btn-sm" data-case-act="unwatch" data-id="${esc(c.id)}">${Tx('🗑️ Zrušiť sledovanie')}</button>
          </div>
        </div>`;
}

function viewCases() {
  // 25. 11. 2026: „＋ Založiť prípad“ – adresa alebo doména aj bez prijatej správy (POST /api/case_action {type:'create'}, src/modules/cases_create.py)
  const nove = `<div class="right"><button class="btn btn-primary btn-sm" id="caseNewBtn" data-act="casenew">${Tx('＋ Založiť prípad')}</button></div>`;
  if (!CASES.length) return `
    <div class="view-head"><div><h1>${Tx('Prípady')}</h1><div class="sub">${Tx('Sledované prípady · pridávaš ich z e-mailu cez 🗂️')}</div></div>${nove}</div>
    <div id="caseForm"></div>
    ${emptyState(Tx('Žiadne sledované prípady'),Tx('V Triage klikni 🗂️ pri e-maile → jeho doména sa pridá medzi prípady'))}`;
  return `
    <div class="view-head"><div><h1>${Tx('Prípady')}</h1><div class="sub">${Tx('${CASES.length} sledovaných · AI analyzuje celý kontext · sledovanie zrušíš tu (prípad zmizne)', {'CASES.length': CASES.length})}</div></div>${nove}</div>
    <div id="caseForm"></div>
    <div class="case-grid">
      ${CASES.map(c=>caseCardHtml(c)).join('')}
    </div>`;
}

async function caseAddFromMail(from_addr, domain){
  if(!from_addr && !domain){ toast(Tx('⚠️ Neznámy odosielateľ')); return; }
  toast(Tx('🗂️ Pridávam medzi prípady…'));
  const res = await fetch('/api/case_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:'watch_mail', from_addr, domain})}).then(r=>r.json()).catch(()=>null);
  if(res && res.ok){ toast('🗂️ '+(res.id||'')+Tx(' = sledovaný prípad')+(res.kind==='email'?Tx(' (odosielateľ)'):Tx(' (doména)')), 3); setTimeout(()=>location.reload(), 500); }
  else toast('⚠️ '+((res&&res.error)||Tx('zlyhalo')));
}

// Formulár „＋ Založiť prípad“ (vzor: formulár úlohy taskFormShow v app_pohlady.js); obsluha klikov data-act casenew | casecreate | casecancel v app_start.js
function caseFormShow(){
  const box = document.getElementById('caseForm'); if(!box) return;
  const inp = 'box-sizing:border-box;padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px';
  box.innerHTML = `
    <div class="case-card" style="max-width:560px;margin-bottom:16px" data-caseform="1">
      <div style="font-weight:700;margin-bottom:8px">${Tx('＋ Založiť prípad')}</div>
      <div style="display:grid;gap:8px">
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Adresa alebo doména')}<input id="cfValue" autocomplete="off" placeholder="${Tx('meno@firma.sk alebo firma.sk')}" style="width:100%;${inp}"></label>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Názov (nepovinný, napr. meno osoby)')}<input id="cfTitle" autocomplete="off" maxlength="120" style="width:100%;${inp}"></label>
        <div class="c-sub">${Tx('Adresa = prípad jedného odosielateľa, doména = celá firma. Správy, ktoré už prišli, sa k prípadu pridajú hneď.')}</div>
        <div style="display:flex;gap:8px">
          <button class="btn btn-approve" id="cfCreate" data-act="casecreate">${Tx('Založiť')}</button>
          <button class="btn btn-ghost" id="cfCancel" data-act="casecancel">${Tx('Zrušiť')}</button>
        </div>
      </div>
    </div>`;
  for (const id of ['cfValue','cfTitle']) { const el = document.getElementById(id); if (el) el.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); caseCreate(); } }; }
  const v = document.getElementById('cfValue'); if(v) v.focus();
}
function caseFormHide(){ const b = document.getElementById('caseForm'); if(b) b.innerHTML = ''; }
let caseCreateBusy = false;
async function caseCreate(){
  const value = ((document.getElementById('cfValue')||{}).value || '').trim();
  const title = ((document.getElementById('cfTitle')||{}).value || '').trim();
  if(!value){ toast(Tx('⚠️ Zadaj adresu alebo doménu')); const v=document.getElementById('cfValue'); if(v) v.focus(); return; }
  if(caseCreateBusy) return; caseCreateBusy = true;
  const res = await fetch('/api/case_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:'create', value, title})}).then(r=>r.json()).catch(()=>null);
  caseCreateBusy = false;
  if(!res || !res.ok){ toast('⚠️ '+((res&&res.error)||Tx('zlyhalo')), 5); return; }
  toast('🗂️ '+(res.sprava||Tx('✓ Hotovo')), 4);
  if(!(await reloadCases())){ setTimeout(()=>location.reload(), 500); return; }
  caseFormHide(); renderRail(); renderCenter();
  const card = document.querySelector('[data-case="'+String(res.id).replace(/["\\]/g,'')+'"]'); if(card && card.scrollIntoView) card.scrollIntoView({block:'center'});
}

async function caseAction(type, id){
  const inDetail = state.view==='case';   // detail prípadu: prekreslí sa len karta (vlákno Správ a rozpísaný text ostanú)
  const rerender = () => inDetail ? caseDetailCard() : renderCenter();
  if(type==='analyze'){ const c=CASES.find(x=>x.id===id); if(c){c.analyzing=true; rerender();} toast(Tx('✦ Analyzujem prípad… (~20 s)')); }
  const res = await fetch('/api/case_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type,id})}).then(r=>r.json()).catch(()=>null);
  if(!res || !res.ok){ toast('⚠️ '+((res&&res.error)||Tx('zlyhalo'))); const c=CASES.find(x=>x.id===id); if(c){c.analyzing=false; rerender();} return; }
  if(type==='preskumat'){ toast(res.sprava || Tx('🔎 Odovzdané asistentovi — odpoveď príde do Telegramu a do Správ (do minúty začne)'), 5); return; }   // F11: bez reloadu
  if(type==='analyze') toast(res.cached?Tx('✓ Žiadne nové — zobrazený posledný rozbor (0 tokenov)'):Tx('✦ Súhrn hotový (${res.analyzed} ${1})', {'res.analyzed': res.analyzed, 1: res.incremental?Tx('nových'):Tx('správ')}));
  else toast({watch:Tx('👁 Sledujem prípad'),unwatch:Tx('Sledovanie zrušené'),resolve:Tx('✓ Vyriešené'),reopen:Tx('↩ Znova otvorené'),block:Tx('🚫 Prípad skrytý')}[type]||Tx('✓ Hotovo'));
  if(inDetail){
    if(type==='unwatch' || type==='block'){ await reloadCases(); closeCaseDetail(); return; }   // prípad zmizol zo zoznamu → späť na Prípady
    await refreshCaseDetail();
    if((type==='resolve' || type==='reopen') && window.Messages && Messages.mountThread) Messages.mountThread(id);   // stav prípadu v hlavičke vlákna
    return;
  }
  setTimeout(()=>location.reload(), type==='analyze'?500:350);
}

/* ---------- DETAIL PRÍPADU (plán v1, 12. 10. 2026) — #case/<id> ---------- */
const CTX_TITLES = {instructions:Tx('Inštrukcie (ako prípad spracúvať)'), tone:Tx('Tón a komunikácia'), goals:Tx('Ciele užívateľa'),
  strategy:Tx('Stratégia'), tactics:Tx('Taktika'), facts:Tx('Fakty a otvorené otázky'), notes:Tx('Poznámky (denník)')};
function caseHash(id){ return '#case/'+encodeURIComponent(id).replace(/%40/g,'@'); }
function caseIdFromHash(){
  if(!/^#case\//.test(location.hash||'')) return null;
  try { return decodeURIComponent(location.hash.slice(6)).trim().toLowerCase() || null; } catch(e){ return null; }
}
function openCaseDetail(id){
  if(!id) return;
  state.caseFrom = state.view!=='case' ? state.view : (state.caseFrom||'cases');
  state.view = 'case'; state.caseId = String(id).trim().toLowerCase();
  try { localStorage.setItem('v6.view', 'cases'); } catch (e) {}   // reload bez hashu → zoznam Prípadov
  if(location.hash !== caseHash(state.caseId)){ try { history.pushState(null, '', caseHash(state.caseId)); } catch(e){} }
  closeRail(); renderRail(); renderCenter(); renderCopilot();
  const c = $('#center'); if(c && c.scrollTo) c.scrollTo(0,0); window.scrollTo(0,0);
}
function closeCaseDetail(view){
  state.view = view || 'cases'; state.caseId = null;
  try { localStorage.setItem('v6.view', state.view); } catch (e) {}
  renderRail(); renderCenter(); renderCopilot();
}
function viewCaseDetail(){
  const id = state.caseId; const c = CASES.find(x=>x.id===id);
  const head = `<div class="view-head"><div><h1>🗂️ ${esc(c?c.title:id)}</h1><div class="sub">${Tx('Detail prípadu · ${esc(id)}${1}', {'esc(id)': esc(id), 1: c&&c.sub?' · '+esc(c.sub):''})}</div></div>
    <div class="right"><button class="btn btn-ghost btn-sm" data-case-back>${Tx('← Prípady')}</button><button class="btn btn-ghost btn-sm" data-case-msgs>${Tx('💬 Správy')}</button></div></div>`;
  if(!c) return head + emptyState(Tx('Prípad nenájdený'), Tx('Prípad ${id} nie je medzi sledovanými (zrušené sledovanie alebo patrí inému používateľovi).', {id: esc(id)}));
  const panel = 'margin-top:14px';
  return head + `<div class="case-detail" data-case-detail="${esc(id)}">
    <div id="caseDetailCard">${caseCardHtml(c, {full:true})}</div>
    <div class="case-card" style="${panel}"><div class="c-title" style="margin-bottom:8px">${Tx('📋 Kontext prípadu')}</div><div id="caseCtx" class="c-sub">${Tx('Načítavam…')}</div></div>
    <div class="case-card" style="${panel}"><div class="c-title" style="margin-bottom:8px">${Tx('💬 Hlavné vlákno prípadu')}</div><div id="caseMsg"><div class="c-sub">${Tx('Načítavam…')}</div></div></div>
  </div>`;
}
function mountCaseDetail(){
  const id = state.caseId; if(!CASES.find(x=>x.id===id)) return;
  // pri štarte s #case/<id> sa cases.js a messages.js ešte nenačítali (sú za app.js) → dokončiť po načítaní stránky
  if(document.readyState==='loading'){ document.addEventListener('DOMContentLoaded', ()=>{ if(state.view==='case' && state.caseId===id) mountCaseDetail(); }, {once:true}); return; }
  if(window.Cases && Cases.mountDetail) Cases.mountDetail();
  loadCaseContext(id);
  if(window.Messages && Messages.mountThread) Messages.mountThread(id);
  else { const b=$('#caseMsg'); if(b) b.innerHTML=`<div class="c-sub">${Tx('Modul Správy nie je dostupný.')}</div>`; }
}
function caseDetailCard(){   // prekreslí len kartu prípadu v detaile (+ riadok F3 z cases.js)
  const box = $('#caseDetailCard'); const c = CASES.find(x=>x.id===state.caseId);
  if(!box || !c) return;
  box.innerHTML = caseCardHtml(c, {full:true});
  if(window.Cases && Cases.mountDetail) Cases.mountDetail();
}
async function reloadCases(){   // čerstvé CASES z /data.js (rovnaký zdroj ako pri načítaní stránky; samostatné /api/cases neexistuje)
  const txt = await fetch('/data.js', {cache:'no-store'}).then(r=>r.ok?r.text():null).catch(()=>null);
  const line = txt && txt.split('\n').find(l=>l.startsWith('const CASES = '));
  if(!line) return false;
  try { const arr = JSON.parse(line.slice('const CASES = '.length).replace(/;\s*$/,'')); CASES.splice(0, CASES.length, ...arr); return true; }
  catch(e){ return false; }
}
async function refreshCaseDetail(){
  const id = state.caseId; if(!id) return;
  const ok = await reloadCases();
  if(!ok){ toast(Tx('⚠️ Nepodarilo sa načítať prípad — obnovujem stránku')); setTimeout(()=>location.reload(), 600); return; }
  if(state.view!=='case' || state.caseId!==id) return;
  renderRail();
  if(!CASES.find(x=>x.id===id)){ renderCenter(); return; }
  caseDetailCard(); loadCaseContext(id);
}
async function loadCaseContext(id){
  const box = $('#caseCtx'); if(!box) return;
  const r = await fetch('/api/chat/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'case_context', args:{case_id:id}})}).then(x=>x.json()).catch(()=>null);
  if(state.caseId!==id || !$('#caseCtx')) return;
  if(!r || !r.ok || !r.result){ box.innerHTML = Tx('⚠️ Kontext sa nepodarilo načítať')+(r&&r.error?': '+esc(r.error):''); return; }
  const res = r.result, secs = res.sections || {};
  const lay = l => l===id ? '' : ` <span class="vchip" title="${Tx('zdedené z vrstvy ${esc(l)}', {'esc(l)': esc(l)})}">${Tx('z ${esc(l)}', {'esc(l)': esc(l)})}</span>`;
  const sh = Object.keys(CTX_TITLES).map(k => {
    const items = (secs[k]||[]).filter(x => x.layer!=='*' && (x.content||'').trim());
    if(!items.length) return '';
    return `<div style="margin:8px 0"><div style="font-weight:700;color:var(--ink);font-size:13px">${CTX_TITLES[k]}</div>
      ${items.map(x=>`<div class="c-ai md" style="margin:4px 0">${lay(x.layer)}${renderMD(x.content, true)}</div>`).join('')}</div>`;
  }).join('');
  const addr = a => { a = String(a||''); return /^tg:/i.test(a) ? `📱 Telegram ${esc(a.slice(3))}` : (a.indexOf('@')>0 ? `✉️ ${esc(a)}` : esc(a)); };
  const parties = (res.parties||[]).filter(p=>p.case_id!=='*');
  const ph = parties.length ? `<div style="margin:8px 0"><div style="font-weight:700;color:var(--ink);font-size:13px">${Tx('Účastníci')}</div>
    ${parties.map(p=>`<div style="padding:4px 0;font-size:13px;color:var(--ink-2)"><b>${esc(p.name)}</b>${p.role?` · ${esc(p.role)}`:''}${p.case_id!==id?lay(p.case_id):''}
      ${(p.addresses||[]).length?`<div style="display:flex;gap:4px 12px;flex-wrap:wrap;font-size:12px">${p.addresses.map(a=>`<span>${addr(a)}</span>`).join('')}</div>`:''}
      ${p.style?`<div class="c-sub">${Tx('Štýl: ${esc(p.style)}', {'esc(p.style)': esc(p.style)})}</div>`:''}</div>`).join('')}</div>` : '';
  const links = (res.links||[]);
  const lh = links.length ? `<div style="margin:8px 0"><div style="font-weight:700;color:var(--ink);font-size:13px">${Tx('Súvisiace prípady')}</div>
    ${links.map(l=>{ const o = l.case_id===id ? l.related_case_id : l.case_id; return `<div style="font-size:12px">${esc(l.relation)} · <a href="${caseHash(o)}" data-case-open="${esc(o)}">${esc(o)}</a></div>`; }).join('')}</div>` : '';
  const mh = res.model ? `<div style="margin:8px 0;font-size:12px">${Tx('Model odpovedí: <b>${esc(res.model)}</b>', {'esc(res.model)': esc(res.model)})}</div>` : '';
  box.className = ''; box.style.fontSize = '13px';
  box.innerHTML = (sh+ph+lh+mh) || `<div class="c-sub">${Tx('Prípad zatiaľ nemá zapísaný kontext (inštrukcie, fakty, účastníkov).')}</div>`;
}

function viewShared() {
  const shared = [...TASKS.today,...TASKS.week,...TASKS.later].filter(t=>t.shared);
  return `
    <div class="view-head"><div><h1>${Tx('Zdieľané')}</h1><div class="sub">${Tx('Úlohy zdieľané medzi používateľmi · AI navrhuje komu prideliť podľa agendy')}</div></div></div>
    <div class="task-cols" style="grid-template-columns:1fr">
      <div class="task-col"><h3>${Tx('Zdieľané úlohy')} <span class="n">${shared.length}</span></h3>${shared.map(taskCard).join('')}</div>
    </div>`;
}

function emptyState(big, sub){ return `<div class="empty"><div class="big">✦</div><div style="font-weight:700;color:var(--ink)">${big}</div><div>${sub}</div></div>`; }
