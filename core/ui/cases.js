/* ============================================================
   V6 F3 — Prípady: úroveň (1/2), owner rola, sledovatelia, udalosti (samostatný modul; app.js má 1 hook)
   - filter úrovne nad zoznamom prípadov (Všetky / Sledované 1 / Hviezdička 2)
   - na karte: chip úrovne + owner roly, Sledovať/Prestať sledovať, výber owner roly, poznámka,
     feed „Udalosti" (GET /api/case/events — kanál web notifikačnej matice)
   - hviezdička pri akciách prípadu = existujúci IMAP-first flag/unflag (/api/action) → prípad level 2
   Žiadne externé assety (CSP script-src 'self'). Globály z app.js: $, esc, api, toast, CASES, renderCenter.
   ============================================================ */
(function(){
  const LV = { 1:{t:Tx('Sledované · úroveň 1'), c:'#2563EB'}, 2:{t:Tx('★ Hviezdička · úroveň 2'), c:'#F5A623'} };
  const EVL = { new_mail_case:Tx('Nová pošta (prípad)'), new_mail_watch:Tx('Nová pošta (sledovaný)'), reply_due:Tx('Odpoveď po lehote'),
                note:Tx('Poznámka'), state_change:Tx('Zmena stavu') };
  const ACT = { case_star:Tx('hviezdička → prípad'), case_follow:Tx('sledovanie'), case_unfollow:Tx('zrušené sledovanie'), case_level:Tx('úroveň'),
                case_owner_role:Tx('owner rola'), case_note:Tx('poznámka') };
  const INP = 'box-sizing:border-box;padding:5px 8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:12px';
  let FILTER = 'all', ROLES = null;
  const roleName = id => { const r = (ROLES && ROLES.roles || []).find(x=>x.id===id); return r ? r.name : (id||'—'); };
  const findCase = id => (typeof CASES!=='undefined' ? CASES : []).find(c=>c.id===id);
  const lvl = c => Number(c.level)===2 ? 2 : 1;
  const fmt = ts => { try { return new Date(ts*1000).toLocaleString(I18N.loc, {day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}); } catch(e){ return ''; } };

  async function post(path, body){
    return fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})})
      .then(async r=>{ const j = await r.json().catch(()=>({})); j._status = r.status; return j; }).catch(()=>null);
  }

  /* ---------- filter ---------- */
  function toolbar(){
    const all = (typeof CASES!=='undefined' ? CASES : []);
    const n1 = all.filter(c=>lvl(c)===1).length, n2 = all.length - n1;
    const b = (k, t) => `<button class="btn btn-ghost btn-sm ${FILTER===k?'active':''}" data-cv6-filter="${k}" style="${FILTER===k?'border-color:var(--ink-2);font-weight:700':''}">${t}</button>`;
    return `<div class="cv6-bar" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:-6px 0 12px">
      <span style="font-size:12px;color:var(--ink-3)">${Tx('Úroveň:')}</span>
      ${b('all',Tx('Všetky (')+all.length+')')}${b('1',Tx('Sledované 1 (')+n1+')')}${b('2',Tx('★ Hviezdička 2 (')+n2+')')}
      <span style="font-size:12px;color:var(--ink-3);margin-left:auto">${Tx('Hviezdička na maile vytvorí prípad úrovne 2 · udalosti prípadu idú ownerovi + sledovateľom podľa notifikačnej matice')}</span>
    </div>`;
  }
  function applyFilter(){
    document.querySelectorAll('.case-grid .case-card[data-case]').forEach(card=>{   // len zoznam (detail prípadu sa nefiltruje)
      const c = findCase(card.dataset.case); if(!c) return;
      card.hidden = !(FILTER==='all' || String(lvl(c))===FILTER);
    });
    const bar = document.querySelector('.cv6-bar'); if(bar) bar.outerHTML = toolbar();
  }

  /* ---------- riadok na karte ---------- */
  function row(c){
    const L = LV[lvl(c)];
    const roleSel = `<select data-cv6-role="${esc(c.id)}" title="${Tx('Owner rola (notifikačná matica)')}" style="${INP}">
      <option value="">${Tx('owner rola: —')}</option>${(ROLES && ROLES.roles || []).map(r=>`<option value="${esc(r.id)}" ${c.owner_role_id===r.id?'selected':''}>owner: ${esc(r.name)}</option>`).join('')}</select>`;
    const nf = (c.followers||[]).length;
    return `<div class="cv6-row" data-cv6-row="${esc(c.id)}" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:8px">
      <span class="vchip" style="background:${L.c}22;color:${L.c}" title="${Tx('Úroveň prípadu')}">${L.t}</span>
      ${c.owner_role_id?`<span class="vchip" title="${Tx('Owner rola')}">🎭 ${esc(roleName(c.owner_role_id))}</span>`:''}
      <span class="vchip" title="${Tx('Sledovatelia (dostávajú udalosti prípadu)')}">👥 ${nf}</span>
      <button class="btn btn-ghost btn-sm" data-cv6="level" data-id="${esc(c.id)}" data-level="${lvl(c)===2?1:2}" title="${Tx('Prepnúť úroveň')}">${lvl(c)===2?Tx('↓ Úroveň 1'):Tx('★ Úroveň 2')}</button>
      <button class="btn btn-ghost btn-sm" data-cv6="${c.is_follower?'unfollow':'follow'}" data-id="${esc(c.id)}">${c.is_follower?Tx('👁 Prestať sledovať'):Tx('👁 Sledovať')}</button>
      ${roleSel}
      <button class="btn btn-ghost btn-sm" data-cv6="auto" data-id="${esc(c.id)}" data-on="${c.auto?0:1}" title="${Tx('Auto odpovede: Claude odpovedá osobe prípadu sám (chat aj e-mail), admin dostáva súhrn; limit 40/deň (plán v4, 5. 10. 2026)')}">${c.auto?Tx('🤖 Auto: zapnuté'):Tx('🤖 Auto: vypnuté')}</button>
      <button class="btn btn-ghost btn-sm" data-cv6="events" data-id="${esc(c.id)}">${Tx('🕘 Udalosti')}</button>
      <button class="btn btn-ghost btn-sm" data-cv6="note" data-id="${esc(c.id)}" title="${esc(c.notes||Tx('Pridať poznámku (udalosť note pre sledovateľov)'))}">📝 ${c.notes?Tx('Poznámka ✎'):Tx('Poznámka')}</button>
      <div class="cv6-events" data-cv6-events="${esc(c.id)}" hidden style="flex-basis:100%;font-size:12px;border-left:2px solid var(--line);padding-left:8px;margin-top:4px"></div>
    </div>`;
  }
  function stars(card, c){
    (c.actions && c.actions.items || []).forEach(x=>{
      if(!x.email_rowid) return;
      const el = card.querySelector(`[data-aid="${x.id}"]`); const line = el && el.parentElement;
      if(!line || line.querySelector('[data-cv6-star]')) return;
      line.insertAdjacentHTML('afterbegin', `<button data-cv6-star="${x.email_rowid}" data-on="${x.starred?1:0}" title="${x.starred?Tx('Zrušiť hviezdičku'):Tx('Hviezdička (\\Flagged, IMAP-first) — prípad úrovne 2')}" style="background:transparent;border:none;cursor:pointer;font-size:15px;line-height:1;padding:0 2px;color:${x.starred?'#F5A623':'var(--ink-3)'}">${x.starred?'★':'☆'}</button>`);
    });
  }
  function mountCard(card){
    const c = findCase(card.dataset.case); if(!c) return;
    const old = card.querySelector('.cv6-row'); if(old) old.remove();
    const top = card.querySelector('.c-top'); if(top) top.insertAdjacentHTML('afterend', row(c));
    stars(card, c);
  }
  async function mount(){
    const grid = document.querySelector('#center .case-grid'); if(!grid) return;
    if(!ROLES){ ROLES = await fetch('/api/roles').then(r=>r.json()).catch(()=>null); if(ROLES && !ROLES.ok) ROLES = null; }
    if(!document.querySelector('.cv6-bar')) grid.insertAdjacentHTML('beforebegin', toolbar());
    document.querySelectorAll('.case-card[data-case]').forEach(mountCard);
    applyFilter();
  }
  async function mountDetail(){   // detail prípadu (#case/<id>): rovnaký riadok F3 na karte, bez filtra úrovne
    const card = document.querySelector('#center .case-card[data-case-full]'); if(!card) return;
    if(!ROLES){ ROLES = await fetch('/api/roles').then(r=>r.json()).catch(()=>null); if(ROLES && !ROLES.ok) ROLES = null; }
    const cur = document.querySelector('#center .case-card[data-case-full]'); if(cur) mountCard(cur);
  }
  function refreshCard(id, meta){
    const c = findCase(id); if(!c) return;
    ['level','owner_role_id','followers','is_follower','notes','auto'].forEach(k=>{ if(meta && k in meta) c[k] = meta[k]; });
    const card = document.querySelector(`.case-card[data-case="${CSS.escape(id)}"]`); if(card) mountCard(card);
    applyFilter();
  }

  /* ---------- akcie ---------- */
  async function act(op, id, extra){
    const r = await post('/api/case/'+op, Object.assign({case_id:id}, extra||{}));
    if(!(r && r.ok)){ toast('⚠️ '+((r&&r.error)||Tx('zlyhalo'))); return null; }
    toast({follow:Tx('👁 Sledujem prípad'), unfollow:Tx('Sledovanie zrušené'), level:Tx('✓ Úroveň zmenená'), owner_role:Tx('✓ Owner rola uložená'), note:Tx('📝 Poznámka uložená'), auto:(r.auto?Tx('🤖 Auto odpovede zapnuté'):Tx('🤖 Auto odpovede vypnuté'))}[op]||Tx('✓ Uložené'));
    refreshCard(id, r); return r;
  }
  async function showEvents(id){
    const box = document.querySelector(`[data-cv6-events="${CSS.escape(id)}"]`); if(!box) return;
    if(!box.hidden){ box.hidden = true; return; }
    box.hidden = false; box.innerHTML = Tx('Načítavam…');
    const r = await fetch('/api/case/events?case_id='+encodeURIComponent(id)).then(x=>x.json()).catch(()=>null);
    if(!(r && r.ok)){ box.innerHTML = '⚠️ '+((r&&r.error)||Tx('zlyhalo')); return; }
    box.innerHTML = r.items.length ? r.items.map(e=>`<div style="padding:2px 0"><span style="color:var(--ink-3)">${fmt(e.ts)}</span> · <b>${esc(e.event?(EVL[e.event]||e.event):(ACT[e.action]||e.action))}</b>${e.detail?` — ${esc(e.detail)}`:''}</div>`).join('')
      : `<span style="color:var(--ink-3)">${Tx('Zatiaľ žiadne udalosti (posledných 20 z audit logu: notifikácie web/telegram, zmeny úrovne, sledovanie).')}</span>`;
  }
  async function toggleStar(btn){
    const id = btn.dataset.cv6Star, on = btn.dataset.on === '1';
    btn.disabled = true;
    const r = await api(on?'unflag':'flag', {id});
    btn.disabled = false;
    if(r && r.ok){ toast(on?Tx('☆ Hviezdička zrušená'):Tx('★ Hviezdička — prípad úrovne 2')); setTimeout(()=>location.reload(), 400); }
    else toast('⚠️ '+((r&&r.error)||Tx('zlyhalo')));
  }

  document.addEventListener('click', e => {
    const f = e.target.closest('[data-cv6-filter]'); if(f){ FILTER = f.dataset.cv6Filter; applyFilter(); return; }
    const s = e.target.closest('[data-cv6-star]'); if(s){ e.stopPropagation(); e.preventDefault(); toggleStar(s); return; }
    const b = e.target.closest('[data-cv6]'); if(!b) return;
    e.stopPropagation();
    const op = b.dataset.cv6, id = b.dataset.id;
    if(op==='events') return showEvents(id);
    if(op==='level') return act('level', id, {level: Number(b.dataset.level)});
    if(op==='auto'){ const on = b.dataset.on === '1'; if(on && !confirm(Tx('Zapnúť auto odpovede pre ${id}? Claude bude odpovedať sám (chat aj e-mail), vy dostanete súhrn každej výmeny.', {id: id}))) return; return act('auto', id, {on}); }
    if(op==='note'){ const c = findCase(id)||{}; const note = prompt(Tx('Poznámka k prípadu ${id} (prázdna = zmazať):', {id: id}), c.notes||''); if(note===null) return; return act('note', id, {note}); }
    act(op, id);
  }, true);
  document.addEventListener('change', e => {
    const sel = e.target.closest('[data-cv6-role]'); if(!sel) return;
    e.stopPropagation(); act('owner_role', sel.dataset.cv6Role, {role_id: sel.value});
  }, true);

  window.Cases = { mount, mountDetail, refreshCard, applyFilter };
})();
