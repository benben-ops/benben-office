/* ============================================================
   V6 F2 — Roly, relevancia, notifikačná matica (samostatný modul; app.js má len hooky)
   - chipy relevancie per rola na karte / v detaile mailu (m.relevance zo serialize)
   - Settings › „Roly pre poštu" (v3.1, 16. 11. 2026: premenované z „Roly" — nesúvisia s prístupom k modulom): zoznam + popisy (admin edituje), priradenie userov (admin)
   - Settings › „Notifikácie": matica rola × udalosť × kanál + min_level, chat_id, AI súhrn
   Žiadne externé assety (CSP script-src 'self'). Používa globály z app.js: $, esc, toast, renderCenter.
   ============================================================ */
(function(){
  const LVL = { crit:Tx('Kritické'), high:Tx('Dôležité'), act:Tx('Akcia'), info:'Info', noise:Tx('Šum') };
  const EV  = { new_mail_case:Tx('Nová pošta v prípade'), new_mail_watch:Tx('Nová pošta — sledovaný'), reply_due:Tx('Odpoveď po lehote'),
                quota_warn:Tx('Kvóta schránky'), cleanup_report:Tx('Report čistenia') };
  const CH  = { telegram:'Telegram', web:'Web', none:Tx('Vypnuté') };
  const INP = 'box-sizing:border-box;padding:7px 9px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px';
  let ROLES = null, RULES = null;
  const nameOf = id => { const r = (ROLES && ROLES.roles || []).find(x=>x.id===id); return r ? r.name : id; };

  /* ---------- chipy relevancie ---------- */
  function chips(m, detail){
    const rel = m && m.relevance; if(!rel) return '';
    const ids = Object.keys(rel); if(!ids.length) return '';
    const order = ['crit','high','act','info','noise'];
    ids.sort((a,b)=>order.indexOf(rel[a].level)-order.indexOf(rel[b].level));
    const html = ids.map(id=>`<span class="vchip rel rel-${esc(rel[id].level)}" title="${esc(nameOf(id))}: ${esc(rel[id].reason||'')}">${esc(nameOf(id))}: ${LVL[rel[id].level]||esc(rel[id].level)}</span>`).join('');
    return detail ? `<div class="modal-ai" style="gap:6px;flex-wrap:wrap"><span class="m-ai-ic" title="${Tx('Relevancia per rola (prečo)')}">◎</span>${html}</div>` : html;
  }

  // Triage v2 (12. 10. 2026): role len ikonou (iniciály roly) s tooltipom „rola: úroveň — prečo"; šum a info sa na karte nezobrazujú
  const RI = { crit:'🔴', high:'🟠', act:'🟡' };
  function chipsIcon(m){
    const rel = m && m.relevance; if(!rel) return '';
    const ids = Object.keys(rel).filter(id => RI[rel[id].level]); if(!ids.length) return '';
    const order = ['crit','high','act'];
    ids.sort((a,b)=>order.indexOf(rel[a].level)-order.indexOf(rel[b].level));
    return `<span class="relmini" title="${ids.map(id=>`${nameOf(id)}: ${LVL[rel[id].level]||rel[id].level}${rel[id].reason?' — '+rel[id].reason:''}`).map(esc).join('\n')}">${ids.map(id=>`<span class="rel-${esc(rel[id].level)}">${RI[rel[id].level]} ${esc(String(nameOf(id)).replace(/[^\p{L}\p{N} ]/gu,'').split(/\s+/).map(w=>w[0]||'').join('').slice(0,2).toUpperCase())}</span>`).join('')}</span>`;
  }

  /* ---------- Settings › Roly pre poštu ---------- */
  function renderRoles(){
    const box = document.getElementById('rolesBox'); if(!box || !ROLES) return;
    const adm = !!ROLES.is_admin, mine = new Set(ROLES.my_roles||[]);
    const rows = (ROLES.roles||[]).map(r=>`
      <tr data-role-row="${esc(r.id)}"><td><code style="font-size:12px">${esc(r.id)}</code>${mine.has(r.id)?` <span class="vchip conf" title="${Tx('mám túto rolu')}">${Tx('moja')}</span>`:''}</td>
        <td>${adm?`<input data-role-name value="${esc(r.name||'')}" style="width:100%;${INP}">`:esc(r.name||'')}</td>
        <td>${adm?`<textarea data-role-desc rows="2" style="width:100%;${INP}">${esc(r.description||'')}</textarea>`:`<span style="color:var(--ink-2)">${esc(r.description||'')}</span>`}</td>
        ${adm?`<td style="white-space:nowrap"><button class="btn btn-ghost btn-sm" data-role-save="${esc(r.id)}" title="${Tx('Uložiť popis')}">💾</button>
          <button class="btn btn-ghost btn-sm" data-role-del="${esc(r.id)}" title="${Tx('Zmazať rolu')}">✕</button></td>`:''}</tr>`).join('')
      || `<tr><td colspan="4" style="color:var(--ink-3)">${Tx('Žiadne roly pre poštu.')}</td></tr>`;
    let assign = '';
    if(adm){
      const A = ROLES.assignments||{};
      assign = `<div class="c-title" style="margin:14px 0 4px;font-size:13px">${Tx('Priradenie rolí pre poštu užívateľom')}</div>` +
        (ROLES.users||[]).map(u=>{
          const has = new Set(A[String(u.id)]||[]);
          return `<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:6px 0;border-bottom:1px solid var(--line)" data-assign-user="${u.id}">
            <span style="min-width:180px">${esc(u.name||('user '+u.id))} <small style="color:var(--ink-3)">${esc(u.email||'')}</small></span>
            ${(ROLES.roles||[]).map(r=>`<label style="display:flex;gap:4px;align-items:center;font-size:12px"><input type="checkbox" data-assign-role="${esc(r.id)}" ${has.has(r.id)?'checked':''}> ${esc(r.name)}</label>`).join('')}
            <button class="btn btn-ghost btn-sm" data-assign-save="${u.id}">${Tx('💾 Uložiť')}</button></div>`;
        }).join('');
    }
    box.innerHTML = `
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🎭 Roly pre poštu')}</div>
      <div class="c-sub" style="margin-bottom:10px">${Tx('Roly pre poštu určujú, ktorá pošta je pre používateľa dôležitá a o čom dostane upozornenie; prístup k modulom sa prideľuje v sekcii Moduly. AI triage určí pre každý mail relevanciu per rola (Kritické › Dôležité › Akcia › Info › Šum); priorita mailu = najvyššia relevancia tvojich rolí. Popis roly je to, podľa čoho AI rozhoduje.')}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>Id</th><th>${Tx('Názov', null, 'ui_pravidla_pouzivatelia')}</th><th>${Tx('Popis (pre AI)')}</th>${adm?'<th></th>':''}</tr></thead><tbody>${rows}</tbody></table></div>
      ${adm?`<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end;margin-top:10px">
        <label style="font-size:12px;color:var(--ink-3)">Id (a-z, 0-9, _)<input id="roleNewId" placeholder="${Tx('napr. uctovnik')}" style="display:block;${INP};margin-top:4px"></label>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Názov', null, 'ui_pravidla_pouzivatelia')}<input id="roleNewName" placeholder="${Tx('Účtovník')}" style="display:block;${INP};margin-top:4px"></label>
        <label style="flex:1;min-width:200px;font-size:12px;color:var(--ink-3)">${Tx('Popis pre AI')}<input id="roleNewDesc" placeholder="${Tx('Účtovník: faktúry, DPH, banka…')}" style="display:block;width:100%;${INP};margin-top:4px"></label>
        <button class="btn btn-primary btn-sm" data-role-add style="margin-bottom:1px">${Tx('＋ Pridať rolu')}</button></div>`:''}
      ${assign}
    </div>`;
  }

  /* ---------- Settings › Notifikácie ---------- */
  function renderRules(){
    const box = document.getElementById('notifyBox'); if(!box || !RULES) return;
    const byRole = {};
    (RULES.rules||[]).forEach(r=>{ (byRole[r.role_id] = byRole[r.role_id]||[]).push(r); });
    const sel = (name, opts, val, attrs) => `<select ${attrs} style="${INP};padding:4px 6px">${Object.keys(opts).map(o=>`<option value="${o}" ${o===val?'selected':''}>${opts[o]}</option>`).join('')}</select>`;
    const rows = Object.keys(byRole).map(rid => byRole[rid].map((r,i)=>`
      <tr data-rule-row data-role="${esc(rid)}" data-event="${esc(r.event)}">
        ${i===0?`<td rowspan="${byRole[rid].length}" style="vertical-align:top;font-weight:600">${esc(nameOf(rid))}</td>`:''}
        <td>${EV[r.event]||esc(r.event)}</td>
        <td>${sel('ch', CH, r.channel, 'data-rule-channel')}</td>
        <td>${sel('lv', LVL, r.min_level, 'data-rule-level')}</td></tr>`).join('')).join('')
      || `<tr><td colspan="4" style="color:var(--ink-3)">${Tx('Nemáš priradené roly pre poštu — maticu nastaví správca priradením roly.')}</td></tr>`;
    box.innerHTML = `
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🔔 Notifikácie (matica rola × udalosť × kanál)')}</div>
      <div class="c-sub" style="margin-bottom:10px">${Tx('Udalosť sa pošle, ak aspoň jedna tvoja rola má kanál iný než Vypnuté a relevancia mailu pre ňu dosiahne min. úroveň. Správa bez AI súhrnu (len odosielateľ, predmet, ID, úroveň, prípad), kým nezapneš súhrn.')}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Rola')}</th><th>${Tx('Udalosť')}</th><th>${Tx('Kanál')}</th><th>${Tx('Min. úroveň')}</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;margin-top:10px">
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Telegram chat_id (tvoj)')}<input id="ntChat" value="${esc(RULES.telegram_chat_id||'')}" placeholder="${Tx('napr. 123456789')}" style="display:block;${INP};margin-top:4px"></label>
        <label style="display:flex;gap:6px;align-items:center;font-size:12px;color:var(--ink-3);padding-bottom:9px"><input type="checkbox" id="ntSummary" ${RULES.include_summary?'checked':''}> ${Tx('pridať AI súhrn do správy')}</label>
        <button class="btn btn-primary btn-sm" data-rules-save style="margin-bottom:1px">${Tx('✓ Uložiť notifikácie')}</button>
      </div>
    </div>`;
  }

  /* ---------- načítanie ---------- */
  async function loadRoles(){ ROLES = await fetch('/api/roles').then(r=>r.json()).catch(()=>null); if(ROLES && !ROLES.ok) ROLES = null; }
  async function loadRules(){ RULES = await fetch('/api/notify_rules').then(r=>r.json()).catch(()=>null); if(RULES && !RULES.ok) RULES = null; }
  async function mount(){
    const rb = document.getElementById('rolesBox'), nb = document.getElementById('notifyBox');
    if(rb) rb.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px;color:var(--ink-3);font-size:13px">${Tx('🎭 Roly pre poštu — načítavam…')}</div>`;
    await loadRoles(); await loadRules();
    if(!ROLES && rb) rb.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px;color:var(--p-crit);font-size:13px">${Tx('⚠️ Roly pre poštu sa nepodarilo načítať')}</div>`;
    renderRoles(); renderRules();
    if(!RULES && nb) nb.innerHTML = '';
  }
  async function post(path, body){
    return fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})})
      .then(async r=>{ const j = await r.json().catch(()=>({})); j._status = r.status; return j; }).catch(()=>null);
  }

  /* ---------- akcie ---------- */
  async function saveRole(id){
    const tr = document.querySelector(`[data-role-row="${CSS.escape(id)}"]`); if(!tr) return;
    const r = await post('/api/roles/save', {id, name: tr.querySelector('[data-role-name]').value, description: tr.querySelector('[data-role-desc]').value});
    if(r && r.ok){ ROLES = r; toast(Tx('✓ Rola uložená')); renderRoles(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }
  async function addRole(){
    const id = ($('#roleNewId')||{}).value||'', name = ($('#roleNewName')||{}).value||'', description = ($('#roleNewDesc')||{}).value||'';
    if(!id.trim() || !description.trim()){ toast(Tx('⚠️ Zadaj id aj popis roly')); return; }
    const r = await post('/api/roles/save', {id, name, description});
    if(r && r.ok){ ROLES = r; toast(Tx('✓ Rola pridaná')); renderRoles(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }
  async function delRole(id){
    if(!confirm(Tx('Zmazať rolu ')+id+Tx('? Zmaže sa aj jej priradenie a notifikačné pravidlá.'))) return;
    const r = await post('/api/roles/delete', {id});
    if(r && r.ok){ ROLES = r; toast(Tx('✕ Rola zmazaná')); renderRoles(); await loadRules(); renderRules(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }
  async function saveAssign(uid){
    const row = document.querySelector(`[data-assign-user="${uid}"]`); if(!row) return;
    const role_ids = [...row.querySelectorAll('[data-assign-role]')].filter(c=>c.checked).map(c=>c.dataset.assignRole);
    const r = await post('/api/roles/assign', {user_id: Number(uid), role_ids});
    if(r && r.ok){ ROLES = r; toast(Tx('✓ Roly pre poštu priradené')); renderRoles(); await loadRules(); renderRules(); } else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }
  async function saveRules(){
    const rules = [...document.querySelectorAll('[data-rule-row]')].map(tr=>({
      role_id: tr.dataset.role, event: tr.dataset.event,
      channel: tr.querySelector('[data-rule-channel]').value, min_level: tr.querySelector('[data-rule-level]').value }));
    const include_summary = !!(($('#ntSummary')||{}).checked);
    const chat = (($('#ntChat')||{}).value||'').trim();
    const r = await post('/api/notify_rules', {rules, include_summary});
    if(!(r && r.ok)){ toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); return; }
    if(chat !== (RULES.telegram_chat_id||'')){
      const s = await post('/api/settings', {updates: {'notify.telegram_chat_id': chat}});
      if(!(s && s.ok)){ toast(Tx('⚠️ chat_id sa nepodarilo uložiť')); }
    }
    RULES = r; RULES.telegram_chat_id = chat; toast(Tx('✓ Notifikácie uložené')); renderRules();
  }

  document.addEventListener('click', e => {
    if(e.target.closest('[data-role-add]')) { addRole(); return; }
    const s = e.target.closest('[data-role-save]'); if(s){ saveRole(s.dataset.roleSave); return; }
    const d = e.target.closest('[data-role-del]'); if(d){ delRole(d.dataset.roleDel); return; }
    const a = e.target.closest('[data-assign-save]'); if(a){ saveAssign(a.dataset.assignSave); return; }
    if(e.target.closest('[data-rules-save]')) { saveRules(); return; }
  });

  // názvy rolí pre chipy na kartách (1 dotaz po štarte; do načítania sa zobrazia id)
  loadRoles().then(()=>{ if(ROLES && typeof renderCenter==='function') renderCenter(); });

  window.Roles = { chips, chipsIcon, mount, saveRules };
})();
