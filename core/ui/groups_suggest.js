/* ui/groups_suggest.js — F5b (5. 11. 2026, plán plans/plan-skupiny-automatika-v1-2026-11-05.md §3 a, §6 F5b; §7 Q4 heuristika v1):
   blok „💡 Odporúčanie pre skupinu" na stránke skupiny nad kartou Automatika (hook 1 riadok v groups.js viewGroup):
   veta + navrhovaná akcia + istota + dôvody (rozbaľovacie, každý s číslom) + tlačidlá
     „Použiť raz"               = F5a riadok Celá skupina s navrhovanou akciou (klik na tlačidlo riadku → potvrdenie v stránke, Späť)
     „Nastaviť ako automatiku"  = predvyplní kartu Automatika skupiny v režime Náhľad a spustí náhľad — NEULOŽÍ (uloží až ✓ Uložiť)
     „Zamietnuť"                = skryje na 30 d (kým sa odporúčanie nezmení), POST /api/groups/<id>/suggest {op:dismiss}
   Odporúčanie je len návrh z histórie rozhodnutí (bez AI volania); AI veta v2 = prepínač groups.suggest_ai (zatiaľ nič).
   Server: GET /api/groups/<id>/suggest (cache 24 h, ?force=1), POST …/suggest {op}. Globály: esc, toast, renderCenter; Groups, GroupsAuto. */
(function(){
  const S = { by: {}, loading: {}, open: {} };
  const ACTS = { mark_read:Tx('✓ Prečítané'), archive:Tx('⌫ Archív'), delete:Tx('🗑️ Kôš'), done:Tx('✔ Hotovo'), case:Tx('🗂️ Prípad'), policy:'✉️ Policy', ai_proposals:Tx('⚡ Podľa návrhu AI') };
  const post = (path, body) => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body||{})})
    .then(async r => { const j = await r.json().catch(()=>({})); j._status = r.status; return j; }).catch(()=>null);
  const getJ = path => fetch(path).then(r=>r.json()).catch(()=>null);
  const GS = () => (window.Groups && Groups.state) || { cur:null };
  const rerender = () => { if (typeof renderCenter === 'function') renderCenter(); };
  const fmtD = ts => { if (!ts) return '—'; try { return new Date(ts*1000).toLocaleDateString(I18N.loc); } catch(e){ return ''; } };
  const pct = x => I18N.percent(Math.round((x||0)*100));

  async function ensure(gid, force){
    if (!gid || S.loading[gid] || (S.by[gid] && !force)) return;
    S.loading[gid] = true;
    const r = await getJ('/api/groups/' + encodeURIComponent(gid) + '/suggest' + (force ? '?force=1' : ''));
    S.loading[gid] = false;
    S.by[gid] = r && r.ok ? r : { error: (r && r.error) || Tx('odporúčanie sa nenačítalo') };
    if (GS().cur === gid) rerender();
  }
  function label(s){
    if (!s.action) return Tx('žiadna automatika');
    let t = ACTS[s.action] || s.action;
    if (s.action2) t += ' + ' + (ACTS[s.action2] || s.action2) + Tx(' po ') + s.after_days + ' d';
    return t + (s.scope === 'all' ? Tx(' · aj existujúce') : Tx(' · len nové'));
  }
  function card(g){
    const d = S.by[g.id];
    if (!d) { ensure(g.id); return `<div class="case-card gs-card" id="gsCard"><div class="c-sub">${Tx('💡 Odporúčanie pre skupinu — počítam z histórie…')}</div></div>`; }
    if (d.error) return `<div class="case-card gs-card" id="gsCard"><div class="c-sub">${Tx('💡 Odporúčanie: ⚠️ ${esc(d.error)}', {'esc(d.error)': esc(d.error)})} <button class="btn btn-ghost btn-sm" data-gs-refresh>↻</button></div></div>`;
    const s = d.suggest;
    if (s.dismissed) return `<div class="case-card gs-card" id="gsCard"><div class="c-sub">${Tx('💡 Odporúčanie zamietnuté do ${fmtD(s.until)} (ukáže sa skôr, ak sa zmení)', {'fmtD(s.until)': fmtD(s.until)})} <button class="btn btn-ghost btn-sm" data-gs-refresh title="${Tx('Prepočítať z histórie a zobraziť znova')}">${Tx('↻ Prepočítať')}</button></div></div>`;
    const open = !!S.open[g.id];
    const conf = s.action ? `<span class="vchip ${s.confidence >= 0.9 ? 'ai' : s.confidence >= 0.6 ? 'wait' : 'conf'}" title="${Tx('Istota = podiel dominantnej akcie v histórii × min(1, rozhodnutí / 20)')}">${Tx('istota ${pct(s.confidence)}', {'pct(s.confidence)': pct(s.confidence)})}</span>` : `<span class="vchip conf">${Tx('brzda')}</span>`;
    const reasons = (s.reasons||[]).map(r => `<li>${esc(r)}</li>`).join('');
    return `<div class="case-card gs-card" id="gsCard" data-gs-gid="${esc(g.id)}">
      <div class="c-title" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0">${Tx('💡 Odporúčanie pre skupinu ${conf} <small style="color:var(--ink-3)">z histórie tvojich rozhodnutí za ${dni} d (${s.sample_n||0} rozhodnutí z ${s.n||0} mailov) — len návrh, nič sa nevykoná${1}</small>', {conf: conf, dni: (s.stats||{}).window_days||180, 's.sample_n||0': s.sample_n||0, 's.n||0': s.n||0, 1: d.ai_enabled ? Tx(' · AI veta v2 zapnutá (zatiaľ bez výstupu)') : ''})}</div>
      <div style="margin:8px 0 6px"><b>${esc(s.sentence||'')}</b>${s.action ? ` <span class="vchip conf" title="${Tx('Navrhovaná akcia automatiky')}">${esc(label(s))}</span>` : ''}</div>
      <div class="c-sub"><button class="btn btn-ghost btn-sm" data-gs-toggle="${esc(g.id)}" title="${Tx('${1} dôvody', {1: open?Tx('Skryť'):Tx('Zobraziť')})}">${Tx('${1} Prečo (${(s.reasons||[]).length} dôvodov)', {1: open?'▾':'▸', '(s.reasons||[]).length': (s.reasons||[]).length})}</button>${open ? `<ul style="margin:6px 0 0 18px;font-size:12px;color:var(--ink-3)">${reasons}</ul>` : ''}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px">
        <button class="btn btn-approve btn-sm" data-gs-once="${esc(s.action||'')}" ${s.action ? '' : 'disabled'} title="${Tx('Vykoná navrhovanú akciu „${1}“ raz nad celou skupinou v aktuálnom stave (riadok Celá skupina) — s potvrdením, vratné cez Späť / Audit${2}', {1: esc(ACTS[s.action]||'—'), 2: s.action2 ? Tx('; druhá akcia („${akcia} po ${n} d“) len automatikou', {akcia: esc(ACTS[s.action2]||s.action2), n: s.after_days}) : ''})}">${Tx('▶ Použiť raz')}</button>
        <button class="btn btn-primary btn-sm" data-gs-auto ${s.action ? '' : 'disabled'} title="${Tx('Predvyplní kartu Automatika skupiny podľa odporúčania v režime Náhľad a spustí náhľad — nič sa neuloží, kým neklikneš ✓ Uložiť')}">${Tx('🤖 Nastaviť ako automatiku')}</button>
        <button class="btn btn-ghost btn-sm" data-gs-dismiss title="${Tx('Skryť odporúčanie na 30 dní (ukáže sa skôr, ak sa zmení)')}">${Tx('✕ Zamietnuť')}</button>
        <span style="flex:1"></span>
        <button class="btn btn-ghost btn-sm" data-gs-refresh title="${Tx('Prepočítať z histórie (inak cache 24 h${1})', {1: s.cached ? Tx(', teraz z cache') : ''})}">↻</button></div></div>`;
  }
  function useOnce(action){
    if (!action) return;
    const b = document.querySelector(`#gaRow [data-ga-act="${action}"]`);
    if (!b) { toast(Tx('⚠️ Riadok „Celá skupina" nie je k dispozícii')); return; }
    if (b.disabled) { toast(Tx('V tomto stave skupina nemá žiadne maily — prepni segment (Všetko / Neprečítané…)')); return; }
    b.click();    // GroupsAuto.ask → potvrdenie v stránke → POST /api/groups/<id>/process (bulk_log, Späť 10 s)
    const row = document.getElementById('gaRow'); if (row) row.scrollIntoView({block:'nearest'});
  }
  async function setAutomation(gid){
    const d = S.by[gid]; if (!d || !d.suggest || !d.suggest.action || !window.GroupsAuto) { toast(Tx('⚠️ Karta Automatika nie je k dispozícii')); return; }
    const s = d.suggest, A = GroupsAuto.state;
    if (!A.by[gid]) await GroupsAuto.ensure(gid);
    const cur = A.by[gid]; if (!cur) { toast(Tx('⚠️ Karta Automatika sa nenačítala')); return; }
    if (cur.automation.mode === 'on') { toast(Tx('Automatika tejto skupiny je už zapnutá — uprav ju v karte nižšie'), 5); A.open[gid] = true; rerender(); return; }
    cur.automation = Object.assign({}, cur.automation, { mode:'preview', scope: s.scope, action: s.action, action2: s.action2 || null, action2_after_days: s.after_days || 0,
      exceptions: Object.assign({}, cur.automation.exceptions, s.exceptions || {}) });
    A.open[gid] = true; A.pending = null; rerender();
    toast(Tx('🤖 Karta Automatika predvyplnená v režime Náhľad — nič sa neuložilo, skontroluj náhľad a klikni ✓ Uložiť'), 6);
    setTimeout(() => { const b = document.querySelector('#gaCard [data-ga-preview]'); if (b) b.click(); const c = document.getElementById('gaCard'); if (c) c.scrollIntoView({block:'nearest'}); }, 60);
  }
  async function op(gid, o){
    const r = await post('/api/groups/' + encodeURIComponent(gid) + '/suggest', { op: o });
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('zlyhalo')), 5); return; }
    S.by[gid] = r; if (o === 'dismiss') toast(Tx('✕ Odporúčanie skryté na 30 dní'), 4);
    rerender();
  }

  document.addEventListener('click', e => {
    const gid = GS().cur;
    const tg = e.target.closest('[data-gs-toggle]'); if (tg) { e.stopPropagation(); S.open[tg.dataset.gsToggle] = !S.open[tg.dataset.gsToggle]; rerender(); return; }
    const once = e.target.closest('[data-gs-once]'); if (once) { e.stopPropagation(); useOnce(once.dataset.gsOnce); return; }
    if (e.target.closest('[data-gs-auto]')) { e.stopPropagation(); setAutomation(gid); return; }
    if (e.target.closest('[data-gs-dismiss]')) { e.stopPropagation(); op(gid, 'dismiss'); return; }
    if (e.target.closest('[data-gs-refresh]')) { e.stopPropagation(); if (gid) { S.by[gid] = null; ensure(gid, true); } return; }
  }, true);

  if (!document.getElementById('groupsSuggestCss')) {
    const st = document.createElement('style'); st.id = 'groupsSuggestCss';
    st.textContent = `.gs-card { margin-bottom:12px; border-left:3px solid var(--ai, #7C5CFC); }`;
    document.head.appendChild(st);
  }
  window.GroupsSuggest = { card, ensure, label, state: S };
  if (typeof state !== 'undefined' && state.view === 'groups' && typeof renderCenter === 'function') renderCenter();
})();
