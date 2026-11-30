/* app_moduly.js — časť app.js (krok 12b, 16. 11. 2026: rozdelenie bez zmeny logiky; načíta sa v index.html v poradí app.js, app_moduly.js, app_pohlady.js, app_nastavenia.js, app_pripady.js, app_mail.js, app_asistent.js, app_start.js): moduly z /api/modules, modul Hlas, modul Ekonomika */
/* ---------- MODULY (data-driven z /api/modules) ---------- */
window.MODULES = window.MODULES || [];
function moduleByKey(key){ return (window.MODULES||[]).find(m=>m.key===key); }
// 19. 11. 2026: zoznam modulov môže zo služby prísť skôr, než prehliadač načíta skripty obrazoviek modulov (sú na stránke až za týmto súborom);
// obrazovka modulu otvorená z dlaždice Portálu vtedy ostala na hláške „súbor sa nenačítal". Po načítaní celej stránky sa preto vykreslí znova.
document.addEventListener('DOMContentLoaded', () => { if (window.MODULES && state.view && state.view.indexOf('mod:')===0) renderCenter(); });
async function loadModules(){
  try { window.MODULES = await fetch('/api/modules').then(r=>r.json()) || []; }
  catch(e){ window.MODULES = []; }
  renderRail();
  if (state.view && state.view.indexOf('mod:')===0) renderCenter();   // 9. 11. 2026: modul otvorený z portálu (#mod:…) sa vykreslí až po načítaní modulov
  // ak je otvorený mail modal, obnov akcie (pridá module buttony)
  const box = $('#mailModal .modal-actions'); if (box && currentMail) box.innerHTML = modalActionsHTML();
}
function moduleMailButtons(){
  return (window.MODULES||[]).flatMap(m => (m.mail_actions||[]).map(a =>
    `<button class="btn btn-ghost" data-mod-action="${esc(m.key)}:${esc(a.action)}" title="${esc(a.title||'')}">${esc(a.label||a.action)}</button>`
  )).join('');
}
function viewModule(key){
  const m = moduleByKey(key);
  if (!m) return emptyState(Tx('Modul nedostupný'),Tx('Nemáš pridelený tento modul alebo nie je povolený.'));
  if (key === 'ekonomika') return viewEkonomika(m);
  if (key === 'hlas') { if (state.modAuto === 'mod:hlas') { state.modAuto = null; setTimeout(() => hlasOtvor(true), 0); } return viewHlas(m); }   // 9. 11. 2026: dlaždica Hlasová asistentka (vstup bez tokenu; z portálu automaticky)
  if (key === 'automatizacia') return window.Automatizacia ? Automatizacia.view(m) : emptyState(Tx('🤖 Automatizácia'), Tx('Súbor automatizacia.js sa nenačítal.'));   // A1 (9. 11. 2026): dlaždica AUTOMATIZÁCIA (ui/automatizacia.js)
  if (key === 'dokumenty') return window.Dokumenty ? Dokumenty.view(m) : emptyState(Tx('📎 Dokumenty'), Tx('Súbor dokumenty.js sa nenačítal.'));   // modul Dokumenty (18. 11. 2026): archív dokladov (ui/dokumenty.js)
  if (key === 'vysledky') return window.Vysledky ? Vysledky.view(m) : emptyState(Tx('📊 Výsledky'), Tx('Súbor vysledky.js sa nenačítal.'));   // modul Výsledky (20. 11. 2026): čo kancelária spravila (ui/vysledky.js)
  if (key === 'mcp') return window.Mcp ? Mcp.view(m) : emptyState(Tx('🔌 MCP'), Tx('Súbor mcp.js sa nenačítal.'));   // modul MCP (26. 11. 2026): MCP pripojenia inštalácie a ich stav (len správca)
  if (key === 'projekty') return window.Projekty ? Projekty.view(m) : emptyState(Tx('🧭 Projekty'), Tx('Súbor projekty.js sa nenačítal.'));   // modul Projekty (19. 11. 2026): zoznam projektov a stav centrály (ui/projekty.js)
  // generický placeholder pre moduly bez vlastného UI
  return `
    <div class="view-head"><div><h1>${esc(m.nav&&m.nav.label||m.name||key)}</h1>
      <div class="sub">${Tx('Modul „${esc(m.name||key)}" · akcie na e-mailoch sú aktívne.', {'esc(m.name||key)': esc(m.name||key)})}</div></div></div>
    ${emptyState(Tx('✦ Modul pripravený'),Tx('Otvor e-mail a použi akciu modulu.'))}`;
}

/* ---------- MODUL HLAS — vstup na hlasovú asistentku bez tokenu (9. 11. 2026) ----------
   krok 4 (26. 11. 2026): služba je za bránou kancelárie (port brány 8451 = predvolené nastavenie modulu bona_port), prihlásenie reláciou */
function viewHlas(m){
  return `
    <div class="view-head"><div><h1>🎙 ${esc(m.name||Tx('Hlasová asistentka'))}</h1>
      <div class="sub">${Tx('Hovor cez prehliadač (Google / OpenAI), zadania idú centrále cez frontu. Otvorí sa v novej karte na tomto stroji (port ${port}) – prihlásenie prebehne automaticky pod tvojím účtom ${adresa}.', {port: 8451, adresa: 'office.local'})}</div></div></div>
    <div class="case-card" style="max-width:640px">
      <div class="c-title" style="margin-bottom:8px">${Tx('Vstup')}</div>
      <div class="c-sub" style="margin-bottom:12px">${Tx('Token hlasovej služby sa už nezadáva – doplní ho ${adresa}. Pri prvom otvorení povoľ mikrofón. Z Tailscale použi adresu tohto stroja v sieti Tailscale, nie ${adresa}.', {adresa: 'office.local'})}</div>
      <button class="btn btn-ai" data-act="hlasotvor">${Tx('🎙 Otvoriť hlasovú asistentku')}</button>
      <button class="btn" data-act="hlasnast" style="margin-left:8px">${Tx('⚙️ Nastavenia asistentky')}</button>
      <div id="hlasInfo" class="c-sub" style="margin-top:10px"></div>
    </div>`;
}
async function hlasOtvor(auto, tab){
  const info = document.getElementById('hlasInfo'); if (info) info.textContent = auto ? Tx('otváram hlasovú asistentku…') : Tx('pripravujem vstup…');
  let res = null;
  try { res = await fetch('/api/mod/hlas/vstup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({host: location.hostname, tab: tab||''})}).then(r=>r.json()); }
  catch(e){ res = {ok:false, error:String(e)}; }
  if (!res || !res.ok) { if (info) info.textContent = '⚠️ ' + ((res&&res.error)||Tx('vstup zlyhal')); toast('⚠️ '+((res&&res.error)||Tx('vstup zlyhal'))); return; }
  if (auto) { try { history.replaceState(null, '', location.pathname + location.search); } catch(e){} location.replace(res.url); return; }   // z dlaždice: rovno na hlasovú stránku (bez novej karty)
  const w = window.open(res.url, '_blank');
  if (info) info.innerHTML = w ? Tx('otvorené v novej karte (') + esc(res.host) + ':' + esc(String(res.port || '')) + ')' : `${Tx('prehliadač zablokoval novú kartu –')} <a href="`+res.url.replace(/"/g,'&quot;')+`" target="_blank" rel="noopener">${Tx('otvor ručne')}</a>`;
}

/* ---------- MODUL EKONOMIKA — dashboard + AI chat (M2) ---------- */
function viewEkonomika(m){
  /* Rozcestník (20. 11. 2026, rozhodnutie správcu): doklady sú v module Dokumenty, denné výsledky a archív firiem vo vonkajšej aplikácii
     ekonomiky. Zoznam výstupov z e-mailov a AI chat sa na obrazovke už neukazujú (záznamy v databáze ostávajú, nič sa nemaže). */
  return `
    <div class="view-head">
      <div><h1>📊 ${esc(m.name||Tx('Ekonomika firmy'))}</h1>
        <div class="sub">${Tx('Vstup do ekonomiky firmy – vyber, kam chceš ísť.')}</div></div>
    </div>
    <div class="portal-grid" id="ekoOdkazy"><div class="task-empty">${Tx('načítavam…')}</div></div>`;
}
async function ekoCall(action, payload){
  try { return await fetch('/api/mod/ekonomika/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload||{})}).then(r=>r.json()); }
  catch(e){ return {ok:false, error:Tx('sieťová chyba')}; }
}
function ekoMetricsTable(metrics){
  if(!metrics || typeof metrics!=='object' || !Object.keys(metrics).length) return '';
  return `<table class="eko-metrics">${Object.entries(metrics).map(([k,v])=>
    `<tr><td>${esc(k)}</td><td>${esc(typeof v==='object'?JSON.stringify(v):v)}</td></tr>`).join('')}</table>`;
}
async function loadEkoRecords(){
  const box = document.getElementById('ekoRecords'); if(!box) return;
  const res = await ekoCall('records');
  const recs = (res && res.records) || [];
  if(!recs.length){ box.innerHTML = emptyState(Tx('Žiadne ekonomické dáta'),Tx('Zatiaľ tu nie sú žiadne spracované ekonomické výstupy.')); return; }
  box.innerHTML = recs.map(r=>{
    const d = r.data||{};
    return `<div class="case-card" style="margin-bottom:12px">
      <div class="c-title" style="font-size:14px">${esc(r.subject||Tx('(bez predmetu)'))}</div>
      <div class="c-sub" style="margin-bottom:6px">${r.period?'📅 '+esc(r.period)+' · ':''}${esc((r.created_at||'').slice(0,10))}${(r.files&&r.files.length)?' · 📎 '+r.files.length:''}</div>
      ${d.summary?`<div style="font-size:13px;margin-bottom:6px">${esc(d.summary)}</div>`:''}
      ${ekoMetricsTable(d.metrics)}
      ${d.notes?`<div style="font-size:12px;color:var(--ink-3);margin-top:6px">${esc(d.notes)}</div>`:''}
    </div>`;
  }).join('');
}
function renderEkoChat(history){
  const box = document.getElementById('ekoChat'); if(!box) return;
  if(!history || !history.length){ box.innerHTML = `<div class="task-empty">${Tx('Zatiaľ žiadna konverzácia. Spýtaj sa na svoje ekonomické dáta.')}</div>`; return; }
  box.innerHTML = history.map(h=>`<div class="eko-msg ${h.role==='user'?'me':'ai'}">${esc(h.text)}</div>`).join('');
  box.scrollTop = box.scrollHeight;
}
async function loadEkoChat(){ const res = await ekoCall('history'); renderEkoChat((res&&res.history)||[]); }
/* Odkazy na vonkajšiu aplikáciu ekonomiky (20. 11. 2026): tie isté dlaždice-odkazy, ktoré má Portál (nastavenie inštalácie portal.dlazdice
   s modulom „ekonomika") – adresa sa skladá rovnako ako na Portáli, nič nie je napísané natvrdo. Bez takej dlaždice sa neukáže nič. */
async function loadEkoOdkazy(){
  const box = document.getElementById('ekoOdkazy'); if(!box) return;
  let p = null;
  try { p = await fetch('/api/portal').then(r=>r.json()); } catch(e){ p = null; }
  const d = (p && p.dlazdice) || [];
  const karta = (vnutro, ikona, nazov, popis) => `<div class="portal-tile">${vnutro}<span class="p-ic">${esc(ikona||'')}</span><span class="p-tx"><b>${esc(nazov||'')}</b><small>${esc(popis||'')}</small></span>`;
  const von = d.filter(t => t.typ === 'odkaz' && t.modul === 'ekonomika').map(t => {
    const adresa = t.url || (location.protocol + '//' + location.hostname + ':' + t.port + (t.cesta || '/'));
    return karta(`<a class="p-main" href="${esc(adresa)}" target="_blank" rel="noopener" title="${Tx('otvorí sa v novej karte')}">`, t.ikona, t.nazov, t.popis) + '<span class="p-go">↗</span></a></div>';
  });
  const dnu = d.filter(t => t.typ === 'pohlad' && t.id === 'mod:dokumenty').map(t =>     // len keď má používateľ modul Dokumenty pridelený
    karta(`<button class="p-main" data-view="${esc(t.id)}" style="border:0;background:none;font:inherit;width:100%">`, t.ikona, t.nazov, t.popis) + '</button></div>');
  box.innerHTML = von.concat(dnu).join('') || emptyState(Tx('Žiadne odkazy'), Tx('Táto inštalácia nemá nastavenú vonkajšiu aplikáciu ekonomiky ani pridelený modul Dokumenty.'));
}
function loadEko(){ loadEkoOdkazy(); }
async function ekoSend(){
  const inp = document.getElementById('ekoQ'); if(!inp) return;
  const q = (inp.value||'').trim(); if(!q){ return; }
  inp.value = ''; inp.disabled = true;
  const box = document.getElementById('ekoChat');
  if(box){ if(box.querySelector('.task-empty')) box.innerHTML=''; box.insertAdjacentHTML('beforeend', `<div class="eko-msg me">${esc(q)}</div><div class="eko-msg ai pending">${Tx('✦ rozmýšľam…')}</div>`); box.scrollTop=box.scrollHeight; }
  const res = await ekoCall('chat', {question:q});
  inp.disabled = false; inp.focus();
  const pend = box && box.querySelector('.eko-msg.ai.pending');
  if(res && res.ok){ if(pend){ pend.classList.remove('pending'); pend.textContent = res.answer||Tx('(prázdna odpoveď)'); } else { loadEkoChat(); } }
  else { if(pend){ pend.classList.remove('pending'); pend.textContent = '⚠️ '+((res&&res.error)||Tx('zlyhalo')); } toast('⚠️ '+((res&&res.error)||Tx('chat zlyhal'))); }
  if(box) box.scrollTop = box.scrollHeight;
}
