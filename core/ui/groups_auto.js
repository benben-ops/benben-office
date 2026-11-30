/* ui/groups_auto.js — F5a + F5c (5. 11. 2026, plán plans/plan-skupiny-automatika-v1-2026-11-05.md §3 b–c, §4, §6):
   - riadok „Celá skupina (N)" na stránke skupiny: všetky akcie lišty nad VŠETKÝMI mailmi skupiny v aktuálnom segmente
     (Všetko / Neprečítané / Prečítané / Otvorené) — server vyberie id sám (POST /api/groups/<id>/process), potvrdenie v stránke,
     beh na pozadí (/api/run_status + /api/bulk/<id>), hlásenie „Späť" 10 s (inverzia cez Bulk.runBatch s undo_of)
   - karta „Automatika skupiny" (zbalená, pilulka Vyp / Náhľad / Zap): režim, rozsah, akcia, druhá akcia po N dňoch, výnimky,
     kľúčové slová, denný limit, „Náhľad: čo by sa stalo dnes" (nič nezapisuje), Uložiť (zapnutie = potvrdenie v stránke s počtom),
     upozornenie pri vypnutej výnimke verdikt do/wait, posledné behy
   - riadok Dnes v Triage: „🤖 N automatikou" + ↶ Späť pre dnešné behy (POST /api/audit/revert)
   - Nastavenia: globálny vypínač (groups.automation.enabled), denný Telegram súhrn (groups.auto_notify), posledných 20 behov
   Hooky: groups.js viewGroup (1 riadok: GroupsAuto.row + card), app.js riadok Dnes (todayBtn) + settings (mountSettings).
   Globály z app.js: esc, toast, MAILS, state, renderRail, renderCenter, _removeMail. Z bulk.js: Bulk. Z groups.js: Groups. */
(function(){
  const A = { by: {}, loading: {}, runs: null, today: [], enabled: true, notify: false, pending: null, running: null, open: {}, preview: {}, undo: null, undoT: null, undoI: null, todayLoading: false };
  const UNDO_SEC = 10;
  const INP = 'box-sizing:border-box;padding:7px 9px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px;width:100%';
  const PROCESS = [['mark_read',Tx('✓ Prečítané')], ['mark_unread',Tx('◐ Neprečítané')], ['archive',Tx('⌫ Archív')], ['delete',Tx('🗑️ Kôš')], ['done',Tx('✔ Hotovo')], ['flag',Tx('★ Hviezdička')], ['unflag',Tx('☆ Zrušiť ★')], ['case',Tx('🗂️ Prípad')], ['policy','✉️ Policy'], ['ai_proposals',Tx('⚡ Podľa návrhu AI')]];
  const AUTO_ACTS = { mark_read:Tx('✓ Prečítané'), archive:Tx('⌫ Archív'), delete:Tx('🗑️ Kôš'), done:Tx('✔ Hotovo'), case:Tx('🗂️ Prípad (sledovať odosielateľov)'), policy:Tx('✉️ Policy odosielateľov'), ai_proposals:Tx('⚡ Podľa návrhu AI (len maily s návrhom)') };
  const ACTS2 = { '':Tx('— žiadna —'), archive:Tx('⌫ Archív'), delete:Tx('🗑️ Kôš'), done:Tx('✔ Hotovo') };
  const VERDICTS = { watch:Tx('Sledovať'), normal:Tx('Normál'), noise:Tx('Šum'), block:Tx('Blok') };
  const ALL_VERDICTS = { case:Tx('Prípad'), watch:Tx('Sledovať'), normal:Tx('Normál'), noise:Tx('Šum'), block:Tx('Blok') };
  const EXC = [['unread_manual',Tx('ručne označené ako neprečítané')], ['open_case_action',Tx('otvorená akcia prípadu')], ['starred',Tx('hviezdička ★')], ['attachment',Tx('príloha')], ['verdict_do_wait',Tx('verdikt AI „treba odpovedať" / „čaká sa"')], ['policy_watch',Tx('odosielateľ s policy Sledovať')]];
  const MODES = { off:Tx('Vypnuté'), preview:Tx('Náhľad (len zaznamenať, nič nevykonať)'), on:Tx('Zapnuté') };
  const PILL = { off:[Tx('Vyp'),'conf'], preview:[Tx('Náhľad'),'wait'], on:[Tx('Zap'),'ai'] };
  const SCOPE_LABEL = { all:Tx('všetky stavy'), unread:Tx('neprečítané', null, 'ui_skupiny_mailov'), read:Tx('prečítané', null, 'ui_skupiny_mailov'), open:Tx('otvorené') };
  const CONFIRM = { mark_read:n=>Tx('Označiť ${n} mailov ako prečítané?', {n: n}), mark_unread:n=>Tx('Označiť ${n} mailov ako neprečítané?', {n: n}), archive:n=>Tx('Archivovať ${n} mailov?', {n: n}),
    delete:n=>Tx('Presunúť ${n} mailov do Koša? (len presun, nič sa nemaže natrvalo)', {n: n}), done:n=>Tx('Označiť ${n} mailov ako ✔ Hotovo?', {n: n}), flag:n=>Tx('Pridať hviezdičku ${n} mailom?', {n: n}),
    unflag:n=>Tx('Zrušiť hviezdičku ${n} mailom?', {n: n}), case:n=>Tx('Pridať odosielateľov ${n} mailov medzi sledované prípady?', {n: n}), policy:(n,v)=>Tx('Nastaviť verdikt „${ALL_VERDICTS[v]||v}" odosielateľom ${n} mailov?', {'ALL_VERDICTS[v]||v': ALL_VERDICTS[v]||v, n: n}),
    ai_proposals:n=>Tx('Spracovať ${n} mailov podľa návrhu AI (prečítané / archív / kôš — len tie, ktoré návrh majú)?', {n: n}) };
  const post = (path, body) => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body||{})})
    .then(async r => { const j = await r.json().catch(()=>({})); j._status = r.status; return j; }).catch(()=>null);
  const getJ = path => fetch(path).then(r=>r.json()).catch(()=>null);
  const mails = () => (typeof MAILS !== 'undefined' ? MAILS : []);
  const GS = () => (window.Groups && Groups.state) || { mstate:'all', cur:null };
  const fmt = ts => { if (!ts) return '—'; try { return new Date(ts*1000).toLocaleString(I18N.loc, {day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}); } catch(e){ return ''; } };
  const rerender = () => { if (typeof renderCenter === 'function') renderCenter(); };
  const countFor = (g, scope) => scope==='unread' ? g.unread : scope==='read' ? Math.max(0, (g.total||0)-(g.unread||0)) : scope==='open' ? g.open : g.total;

  /* ---------- načítanie ---------- */
  async function ensure(gid, force){
    if (!gid || A.loading[gid] || (A.by[gid] && !force)) return;
    A.loading[gid] = true;
    const r = await getJ('/api/groups/' + encodeURIComponent(gid) + '/automation');
    A.loading[gid] = false;
    if (r && r.ok) { A.by[gid] = r; A.enabled = !!r.enabled_global; if (GS().cur === gid) rerender(); }
  }
  async function loadRuns(force){
    if (A.todayLoading || (A.runs && !force)) return;
    A.todayLoading = true;
    const r = await getJ('/api/groups/automation/runs?limit=20');
    A.todayLoading = false;
    if (r && r.ok) { A.runs = r.runs || []; A.today = r.today || []; A.enabled = !!r.enabled; A.notify = !!r.notify; A.labels = r.labels || {}; A.skipLabels = r.skip_labels || {};
      if (state.view === 'triage') rerender(); const b = document.getElementById('groupsAutoBox'); if (b) renderSettings(); }
  }

  /* ---------- F5a: riadok Celá skupina ---------- */
  function row(g, list){
    const scope = GS().mstate || 'all', n = countFor(g, scope);
    const busy = A.running && A.running.gid === g.id;
    const btn = ([a, t]) => `<button class="btn ${g.default_action===a?'btn-approve':'btn-ghost'} btn-sm" data-ga-act="${a}" ${n && !busy ? '' : 'disabled'} title="${Tx('${esc(t)} — všetky maily skupiny v stave „${SCOPE_LABEL[scope]}“ (${n}); server vyberie id sám, vratné cez Späť / Audit${1}', {'esc(t)': esc(t), 'SCOPE_LABEL[scope]': SCOPE_LABEL[scope], n: n, 1: g.default_action===a?Tx(' · predvolená akcia skupiny'):''})}">${t}</button>`;
    const pol = `<select class="tri-sel" data-ga-policy ${n && !busy ? '' : 'disabled'} title="${Tx('Nastaviť verdikt odosielateľom všetkých mailov skupiny v tomto stave')}"><option value="">${Tx('✉️ Policy odosielateľov…')}</option>${Object.entries(ALL_VERDICTS).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select>`;
    const acts = PROCESS.map(x => x[0]==='policy' ? pol : btn(x)).join('');
    const p = A.pending && A.pending.gid === g.id ? A.pending : null;
    const pend = p ? `<div class="bulk-confirm"><span>${Tx('${1} Skupina „${esc(g.name)}", stav ${SCOPE_LABEL[p.scope]}. ${2}', {1: esc((CONFIRM[p.action]||(()=>Tx('Vykonať?')))(p.n, p.verdict)), 'esc(g.name)': esc(g.name), 'SCOPE_LABEL[p.scope]': SCOPE_LABEL[p.scope], 2: ['case','policy','ai_proposals'].includes(p.action)?'':Tx('Vratné cez Späť / Nastavenia › Audit.')})}</span>
        <button class="btn btn-approve btn-sm" data-ga-yes>${Tx('Áno')}</button><button class="btn btn-ghost btn-sm" data-ga-no>${Tx('Nie')}</button></div>` : '';
    const run = busy ? `<span class="bulk-busy">${Tx('⏳ vykonávam… (${esc(A.running.label)})', {'esc(A.running.label)': esc(A.running.label)})}</span>` : '';
    return `<div class="bulk-bar ga-row" id="gaRow" title="${Tx('Akcie nad celou skupinou (nie len nad zobrazenými / vybranými mailmi)')}">
      <span class="bulk-n on">${Tx('Celá skupina — ${SCOPE_LABEL[scope]} (${n})', {'SCOPE_LABEL[scope]': SCOPE_LABEL[scope], n: n})}</span><span class="bulk-acts">${acts}</span>${run}${pend}</div>`;
  }
  function ask(gid, action, verdict){
    const g = window.Groups && Groups.state.items.find(x => x.id === gid); if (!g) return;
    const scope = GS().mstate || 'all', n = countFor(g, scope);
    if (!n) { toast(Tx('V tomto stave skupina nemá žiadne maily')); return; }
    A.pending = { gid, action, scope, n, verdict }; rerender();
  }
  function applyLocal(action, rowids){
    const ids = (rowids||[]).map(String); const ms = mails().filter(m => ids.includes(String(m.id)));
    if (action==='mark_read') ms.forEach(m => m.unread = false); else if (action==='mark_unread') ms.forEach(m => m.unread = true);
    else if (action==='flag') ms.forEach(m => m.starred = true); else if (action==='unflag') ms.forEach(m => m.starred = false);
    else if (action==='done') ms.forEach(m => m.handled = true); else if (action==='undone') ms.forEach(m => m.handled = false);
    else if ((action==='archive' || action==='delete') && typeof _removeMail === 'function') ids.forEach(id => _removeMail(id));
    else if (action==='restore') { setTimeout(() => location.reload(), 600); return; }
    if (typeof renderRail === 'function') renderRail(); rerender();
    if (window.Groups) Groups.load(true);
  }
  async function exec(p){
    A.running = { gid: p.gid, label: (PROCESS.find(x => x[0]===p.action)||[])[1] || p.action }; rerender();
    const r = await post('/api/groups/' + encodeURIComponent(p.gid) + '/process', { action: p.action, scope: p.scope, confirm: true, policy_verdict: p.verdict });
    if (!r || !r.ok) { A.running = null; rerender(); toast('⚠️ ' + ((r && r.error) || Tx('akcia sa nespustila')), 6); return; }
    let applied = r.applied || [], failed = r.failed || [];
    if (r.started && p.action === 'ai_proposals') { if (window.Bulk) await Bulk.waitRun(); A.running = null; toast(Tx('⚡ Spracované podľa návrhov AI — obnovujem'), 3); setTimeout(() => location.reload(), 700); return; }
    if (r.started) {
      if (window.Bulk) await Bulk.waitRun();
      const b = await getJ('/api/bulk/' + r.bulk_id);
      if (b && b.ok) { applied = b.bulk.applied || []; failed = b.bulk.failed || []; if (b.bulk.status === 'error') toast('⚠️ ' + (b.bulk.error || Tx('beh zlyhal')), 6); }
    }
    A.running = null;
    if (['case','policy'].includes(p.action)) { toast(Tx('${1}: ${r.affected} z ${r.n} mailov — obnovujem', {1: p.action==='case'?Tx('🗂️ Sledované prípady'):'✉️ Policy', 'r.affected': r.affected, 'r.n': r.n}), 4); setTimeout(() => location.reload(), 900); return; }
    if (!applied.length) { toast('⚠️ ' + (failed.length ? Tx('nič sa nepodarilo: ') + esc(failed[0].error||'') : Tx('nič sa nevykonalo')), 6); rerender(); return; }
    applyLocal(p.action, applied);
    const txt = `${r.label || p.action}: ${applied.length}` + (failed.length ? Tx(' · ${failed.length} zlyhalo (čaká na opakovanie)', {'failed.length': failed.length}) : '');
    const inv = window.Bulk && Bulk.INVERSE[p.action];
    if (inv && r.audit_id) undoToast(txt, p.action, [{ ids: applied.map(String), undo_of: r.audit_id }]); else toast('✓ ' + txt, 5);
  }

  /* ---------- Späť 10 s (vzor bulk.js) ---------- */
  function undoEl(){ let el = document.getElementById('undoToast'); if (!el) { el = document.createElement('div'); el.id = 'undoToast'; el.className = 'toast undo'; document.body.appendChild(el); } return el; }
  function undoToast(text, action, entries){
    const inv = Bulk.INVERSE[action]; clearTimeout(A.undoT); clearInterval(A.undoI);
    A.undo = { action, inv, entries, left: UNDO_SEC };
    const el = undoEl(); const draw = () => { el.innerHTML = `<span>✓ ${esc(text)}</span><button class="btn btn-sm" data-ga-undo>${Tx('↶ Späť (${A.undo.left} s)', {'A.undo.left': A.undo.left})}</button>`; };
    draw(); el.classList.add('show');
    A.undoI = setInterval(() => { if (!A.undo) return; A.undo.left--; if (A.undo.left <= 0) hideUndo(); else draw(); }, 1000);
    A.undoT = setTimeout(hideUndo, UNDO_SEC * 1000);
  }
  function hideUndo(){ clearTimeout(A.undoT); clearInterval(A.undoI); A.undo = null; const el = document.getElementById('undoToast'); if (el) el.classList.remove('show'); }
  async function doUndo(){
    const u = A.undo; if (!u) return; hideUndo();
    const res = await Bulk.runBatch(u.inv, u.entries);
    if (!res.applied.length) { toast(Tx('⚠️ Späť sa nepodarilo') + (res.failed.length ? ': ' + esc(res.failed[0].error||'') : ''), 6); return; }
    applyLocal(u.inv, res.applied); toast(Tx('↶ Späť: ') + (Bulk.LABEL[u.inv]||u.inv) + ': ' + res.applied.length, 5);
  }

  /* ---------- F5c: karta Automatika skupiny ---------- */
  function card(g){
    const d = A.by[g.id];
    if (!d) { ensure(g.id); return `<div class="case-card ga-card"><div class="c-sub">${Tx('🤖 Automatika skupiny — načítavam…')}</div></div>`; }
    const a = d.automation, open = !!A.open[g.id], [pt, pc] = PILL[a.mode] || PILL.off;
    const head = `<div class="c-title" style="display:flex;align-items:center;gap:8px;margin:0"><button class="btn btn-ghost btn-sm" data-ga-toggle="${esc(g.id)}" title="${Tx('${1} kartu automatiky', {1: open?Tx('Zbaliť'):Tx('Rozbaliť')})}">${Tx('${1} 🤖 Automatika skupiny', {1: open?'▾':'▸'})}</button>
      <span class="vchip ${pc}" title="${Tx('Stav automatiky')}">${pt}</span>${a.mode!=='off' ? `<small style="color:var(--ink-3)">${AUTO_ACTS[a.action]||a.action}${a.action2?' + '+(ACTS2[a.action2]||a.action2)+Tx(' po ')+a.action2_after_days+' d':''} · ${a.scope==='new'?Tx('len nové'):Tx('aj existujúce')}</small>` : `<small style="color:var(--ink-3)">${Tx('pravidlo používateľa — nič sa nevykoná, kým ju nezapneš')}</small>`}
      ${!d.enabled_global ? `<span class="vchip conf" title="${Tx('Nastavenia › Automatika skupín')}">${Tx('⏸ globálne vypnuté')}</span>` : ''}</div>`;
    if (!open) return `<div class="case-card ga-card" id="gaCard">${head}</div>`;
    const pv = A.preview[g.id];
    const chk = (k, label) => `<label style="display:inline-flex;align-items:center;gap:4px;margin-right:12px;font-size:12px"><input type="checkbox" data-ga-f="ex_${k}" ${a.exceptions[k]?'checked':''}> ${label}${k==='policy_watch'?` <small style="color:var(--ink-3)">${Tx('(policy Prípad = brzda vždy)')}</small>`:''}</label>`;
    const sel = (name, opts, cur, title) => `<select data-ga-f="${name}" style="${INP};margin-top:4px" title="${esc(title||'')}">${Object.entries(opts).map(([k,v])=>`<option value="${k}" ${String(cur||'')===k?'selected':''}>${v}</option>`).join('')}</select>`;
    const p = A.pending && A.pending.gid === g.id && A.pending.save ? A.pending : null;
    const pend = p ? `<div class="bulk-confirm" style="margin-top:10px"><span>${esc(p.text)}</span><button class="btn btn-approve btn-sm" data-ga-yes>${Tx('Áno, uložiť')}</button><button class="btn btn-ghost btn-sm" data-ga-no>${Tx('Nie')}</button></div>` : '';
    const warn = !a.exceptions.verdict_do_wait ? `<div class="c-sub" style="color:var(--p-act);margin-top:6px">${Tx('⚠️ Výnimka „verdikt AI treba odpovedať / čaká sa" je vypnutá — automatika spracuje aj maily, ktoré AI označila ako vyžadujúce odpoveď.')}</div>` : '';
    const pvHtml = !pv ? '' : pv.error ? `<div class="c-sub" style="color:var(--p-crit);margin-top:8px">⚠️ ${esc(pv.error)}</div>` : `
      <div class="c-sub" style="margin-top:8px">${Tx('<b>Dnes by:</b> kandidáti ${pv.matched} · spracovalo by <b>${pv.would_apply}</b>${1} (strop behu ${pv.cap}${2}) ${3}${4}', {'pv.matched': pv.matched, 'pv.would_apply': pv.would_apply, 1: pv.would_apply2?Tx(' + druhá akcia ${pv.would_apply2}', {'pv.would_apply2': pv.would_apply2}):'', 'pv.cap': pv.cap, 2: pv.cap_daily<pv.cap?Tx(', denný limit'):'',
        3: Object.keys(pv.skipped||{}).length ? Tx(' · preskočené: ') + Object.entries(pv.skipped).map(([k,v])=>`${(pv.skipped_labels||{})[k]||k} ${v}`).join(', ') : '', 4: pv.enabled_global?'':Tx(' · ⏸ globálne vypnuté')})}</div>
      ${pv.samples && pv.samples.length ? `<div style="margin-top:6px;overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Od')}</th><th>${Tx('Predmet')}</th><th>${Tx('Akcia')}</th></tr></thead><tbody>${pv.samples.map(s=>`<tr><td>${esc(s.from)}</td><td>${esc(s.subject)}</td><td style="color:var(--ink-3)">${AUTO_ACTS[s.action]||ACTS2[s.action]||esc(s.action)}</td></tr>`).join('')}</tbody></table></div>` : ''}`;
    const runs = (d.runs||[]).length ? `<div class="c-sub" style="margin-top:8px">${Tx('Posledné behy: ${1}', {1: d.runs.map(r=>`${fmt(r.ts)} ${r.mode==='on'?Tx('zap'):Tx('náhľad')} ${r.mode==='on'?r.applied+Tx(' spracovaných'):Tx('spracovala by ')+(r.matched - Object.values(r.skipped||{}).reduce((x,y)=>x+y,0))}${r.error?' ⚠️':''}`).join(' · ')})}</div>` : '';
    return `<div class="case-card ga-card" id="gaCard" data-ga-gid="${esc(g.id)}">${head}
      <div class="c-sub" style="margin:8px 0 10px">${Tx('Pravidlo používateľa pre túto skupinu — vykoná sa po každom stiahnutí pošty bez kliku. Nikdy nemaže natrvalo, nikdy neodosiela; každý beh je v Audite a vratný. Policy Prípad a maily ručne označené „neprečítané" sú brzdy vždy. Nová automatika: najprv Náhľad, Zapnuté až po pozretí počtov.')}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <label style="flex:1;min-width:170px;font-size:12px;color:var(--ink-3)">${Tx('Režim${1}', {1: sel('mode', MODES, a.mode, Tx('Náhľad = len zapíše, čo by sa stalo; Zapnuté = vykoná'))})}</label>
        <label style="flex:1;min-width:170px;font-size:12px;color:var(--ink-3)">${Tx('Rozsah${1}', {1: sel('scope', {new:Tx('len nové správy od zapnutia'), all:Tx('aj existujúce (teraz v Doručených)')}, a.scope)})}</label>
        <label style="flex:1;min-width:170px;font-size:12px;color:var(--ink-3)">${Tx('Akcia${1}', {1: sel('action', AUTO_ACTS, a.action)})}</label>
        <label style="flex:1;min-width:150px;font-size:12px;color:var(--ink-3)" data-ga-verdict-wrap ${a.action==='policy'?'':'hidden'}>${Tx('Verdikt policy${1}', {1: sel('policy_verdict', VERDICTS, (a.params||{}).policy_verdict||'noise')})}</label></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
        <label style="flex:1;min-width:170px;font-size:12px;color:var(--ink-3)">${Tx('Druhá akcia po odklade${1}', {1: sel('action2', ACTS2, a.action2||'')})}</label>
        <label style="flex:0 0 150px;font-size:12px;color:var(--ink-3)">${Tx('Odklad (dni bez reakcie)')}<input type="number" min="0" max="365" data-ga-f="action2_after_days" value="${a.action2_after_days||0}" style="${INP};margin-top:4px"></label>
        <label style="flex:0 0 150px;font-size:12px;color:var(--ink-3)">${Tx('Denný limit (strop behu ${d.limits.max_per_run})', {'d.limits.max_per_run': d.limits.max_per_run})}<input type="number" min="1" max="5000" data-ga-f="daily_limit" value="${a.daily_limit||200}" style="${INP};margin-top:4px"></label></div>
      <div style="margin-top:8px;font-size:12px;color:var(--ink-3)">${Tx('Výnimky (preskočiť mail): ${1}', {1: EXC.map(([k,l])=>chk(k,l)).join('')})}</div>
      <label style="display:block;margin-top:6px;font-size:12px;color:var(--ink-3)">${Tx('Kľúčové slová v predmete = výnimka (čiarka)')}<input data-ga-f="keywords" value="${esc((a.exceptions.keywords||[]).join(', '))}" placeholder="${Tx('napr. reklamácia, odstúpenie, error, failed')}" style="${INP};margin-top:4px"></label>
      ${warn}
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px">
        <button class="btn btn-ghost btn-sm" data-ga-preview title="${Tx('Spočíta, čo by automatika urobila teraz s týmito nastaveniami — nič sa nezapíše')}">${Tx('🧪 Náhľad: čo by sa stalo dnes')}</button>
        <span style="flex:1"></span>
        <button class="btn btn-primary btn-sm" data-ga-save>${Tx('✓ Uložiť')}</button></div>
      ${pvHtml}${pend}${runs}</div>`;
  }
  function readForm(){
    const f = document.getElementById('gaCard'); if (!f) return null;
    const v = n => { const el = f.querySelector(`[data-ga-f="${n}"]`); return el ? (el.type==='checkbox' ? (el.checked?1:0) : el.value) : ''; };
    const ex = {}; EXC.forEach(([k]) => ex[k] = v('ex_'+k)); ex.keywords = String(v('keywords')||'').split(',').map(s=>s.trim()).filter(Boolean);
    return { mode: v('mode'), scope: v('scope'), action: v('action'), action2: v('action2') || null, action2_after_days: Number(v('action2_after_days'))||0,
             daily_limit: Number(v('daily_limit'))||200, exceptions: ex, policy_verdict: v('policy_verdict') || undefined };
  }
  function syncLocal(gid){ const d = A.by[gid], f = readForm(); if (d && f) { d.automation = Object.assign(d.automation, f, { params: { policy_verdict: f.policy_verdict }, exceptions: Object.assign({}, d.automation.exceptions, f.exceptions) }); } return f; }
  async function previewForm(gid){
    const f = syncLocal(gid); if (!f) return;
    const r = await post('/api/groups/' + encodeURIComponent(gid) + '/automation/preview', f);
    A.preview[gid] = r && r.ok ? r : { error: (r && r.error) || Tx('náhľad zlyhal') }; rerender();
  }
  async function saveForm(gid){
    const f = syncLocal(gid); if (!f) return;
    const d = A.by[gid], prev = d.automation.mode;
    if (f.mode === 'on' && prev !== 'on' && !(A.pending && A.pending.save)) {
      let pv = A.preview[gid];
      if (!pv || pv.error) { const r = await post('/api/groups/' + encodeURIComponent(gid) + '/automation/preview', f); pv = r && r.ok ? r : null; A.preview[gid] = pv || { error: (r && r.error) || Tx('náhľad zlyhal') }; }
      const n = pv ? pv.would_apply + (pv.would_apply2||0) : '?';
      const sk = pv ? Object.values(pv.skipped||{}).reduce((x,y)=>x+y,0) : 0;
      A.pending = { gid, save: true, fields: f, text: Tx('Zapnúť automatiku „${AUTO_ACTS[f.action]||f.action}"${1}? Pri najbližšom stiahnutí pošty by spracovala ${n} mailov${2}. Každý beh je v Audite a vratný.', {'AUTO_ACTS[f.action]||f.action': AUTO_ACTS[f.action]||f.action, 1: f.scope==='new'?Tx(' pre nové maily'):Tx(' aj pre existujúce maily'), n: n, 2: sk?Tx(' (${sk} preskočených)', {sk: sk}):''}) };
      rerender(); return;
    }
    A.pending = null;
    const r = await post('/api/groups/' + encodeURIComponent(gid) + '/automation', f);
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('uloženie zlyhalo')), 6); rerender(); return; }
    toast(Tx('🤖 Automatika uložená: ${1}${2}', {1: MODES[r.automation.mode].split(' ')[0], 2: r.automation.mode==='on'?Tx(' — beží po každom stiahnutí pošty'):''}), 5);
    A.preview[gid] = null; await ensure(gid, true); rerender();
  }

  /* ---------- riadok Dnes + Nastavenia ---------- */
  function todayBtn(){
    if (!A.runs) loadRuns();
    const n = A.today.reduce((s, r) => s + (r.applied||0), 0);
    const title = A.today.length ? A.today.map(r => `${r.icon} ${r.name}: ${r.applied} × ${(A.labels||{})[r.action]||r.action}`).join('\n') : Tx('Dnes žiadny beh automatiky skupín (Skupiny › karta Automatika skupiny)');
    const undo = A.today.filter(r => r.revertable).slice(0, 3).map(r => `<button data-ga-revert="${r.audit_id}" title="${Tx('Vrátiť beh automatiky skupiny „${esc(r.name)}“ (${r.applied} mailov) — inverzia cez Audit', {'esc(r.name)': esc(r.name), 'r.applied': r.applied})}">${Tx('↶ Späť: ${esc(r.name)} (${r.applied})', {'esc(r.name)': esc(r.name), 'r.applied': r.applied})}</button>`).join('');
    return `<button data-view="groups" class="${n?'warn':''}" title="${esc(title)}">${Tx('🤖 ${n} automatikou skupín', {n: n})}</button>${undo}`;
  }
  async function revert(auditId){
    const r = await post('/api/audit/revert', { id: auditId });
    if (r && r.ok) { toast(Tx('↶ Beh automatiky vrátený — obnovujem'), 3); setTimeout(() => location.reload(), 900); }
    else toast('⚠️ ' + ((r && r.error) || Tx('vrátenie zlyhalo')), 6);
  }
  function renderSettings(){
    const box = document.getElementById('groupsAutoBox'); if (!box) return;
    const runs = (A.runs||[]).slice(0, 20);
    const rows = runs.map(r => `<tr><td style="white-space:nowrap">${fmt(r.ts)}</td><td>${esc(r.name)}</td><td>${r.mode==='on'?Tx('zap'):Tx('náhľad')}</td><td>${(A.labels||{})[r.action]||esc(r.action||'')}</td><td>${r.mode==='on'?r.applied:'—'}</td><td style="color:var(--ink-3)">${Object.entries(r.skipped||{}).map(([k,v])=>`${(A.skipLabels||{})[k]||k} ${v}`).join(', ')}${r.error?' ⚠️ '+esc(r.error):''}</td></tr>`).join('')
      || `<tr><td colspan="6" style="color:var(--ink-3)">${Tx('Zatiaľ žiadny beh — všetky automatiky sú vypnuté, kým ich nezapneš na stránke skupiny.')}</td></tr>`;
    box.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🤖 Automatika skupín')}</div>
      <div class="c-sub" style="margin-bottom:8px">${Tx('Pravidlá per skupina (Skupiny › karta Automatika skupiny) bežia po každom stiahnutí pošty. Predvolene sú všetky vypnuté. Tu je hlavný vypínač: pri vypnutí všetky automatiky stoja, nastavenia ostávajú.')}</div>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0"><input type="checkbox" data-set="groups.automation.enabled" ${A.enabled?'checked':''}><span>${Tx('Automatika skupín zapnutá (hlavný vypínač)')}</span></label>
      <label style="display:flex;align-items:center;gap:10px;padding:7px 0"><input type="checkbox" data-set="groups.auto_notify" ${A.notify?'checked':''}><span>${Tx('Denný súhrn na Telegram <small style="color:var(--ink-3)">(raz denne, len ak sú zapnuté Telegram upozornenia; predvolene vypnuté)</small>')}</span></label>
      <div class="c-sub" style="margin-top:6px">${Tx('Posledných ${runs.length} behov · uloží sa tlačidlom „✓ Uložiť" hore.', {'runs.length': runs.length})}</div>
      <div style="overflow-x:auto;margin-top:6px"><table class="pol-table"><thead><tr><th>${Tx('Kedy')}</th><th>${Tx('Skupina')}</th><th>${Tx('Režim')}</th><th>${Tx('Akcia')}</th><th>${Tx('Spracované')}</th><th>${Tx('Preskočené')}</th></tr></thead><tbody>${rows}</tbody></table></div>
    </div>`;
  }
  function mountSettings(){
    if (document.getElementById('groupsAutoBox')) return;
    const anchor = document.getElementById('flowBox') || document.getElementById('groupsBox') || document.getElementById('auditBox'); if (!anchor) return;
    anchor.insertAdjacentHTML('afterend', `<div id="groupsAutoBox"><div class="case-card" style="max-width:680px;margin-bottom:16px;color:var(--ink-3);font-size:13px">${Tx('🤖 Automatika skupín — načítavam…')}</div></div>`);
    if (A.runs) renderSettings(); else loadRuns(true);
  }

  /* ---------- udalosti (capture) ---------- */
  document.addEventListener('click', e => {
    const act = e.target.closest('[data-ga-act]'); if (act) { e.stopPropagation(); ask(GS().cur, act.dataset.gaAct); return; }
    if (e.target.closest('[data-ga-yes]')) { e.stopPropagation(); const p = A.pending; A.pending = null; if (p && p.save) { saveForm(p.gid); } else if (p) exec(p); return; }
    if (e.target.closest('[data-ga-no]')) { e.stopPropagation(); A.pending = null; rerender(); return; }
    if (e.target.closest('[data-ga-undo]')) { e.stopPropagation(); doUndo(); return; }
    const tg = e.target.closest('[data-ga-toggle]'); if (tg) { e.stopPropagation(); A.open[tg.dataset.gaToggle] = !A.open[tg.dataset.gaToggle]; rerender(); return; }
    if (e.target.closest('[data-ga-preview]')) { e.stopPropagation(); previewForm(GS().cur); return; }
    if (e.target.closest('[data-ga-save]')) { e.stopPropagation(); saveForm(GS().cur); return; }
    const rv = e.target.closest('[data-ga-revert]'); if (rv) { e.stopPropagation(); e.preventDefault(); revert(Number(rv.dataset.gaRevert)); return; }
  }, true);
  document.addEventListener('change', e => {
    const t = e.target;
    if (t && t.matches && t.matches('[data-ga-policy]') && t.value) { e.stopPropagation(); const v = t.value; t.value = ''; ask(GS().cur, 'policy', v); return; }
    if (t && t.matches && t.matches('[data-ga-f]')) { const gid = GS().cur; if (gid) { syncLocal(gid); if (t.dataset.gaF === 'action' || t.dataset.gaF === 'ex_verdict_do_wait') rerender(); } }
  }, true);

  if (!document.getElementById('groupsAutoCss')) {
    const st = document.createElement('style'); st.id = 'groupsAutoCss';
    st.textContent = `.ga-row { border-style:dashed; } .ga-card { margin-bottom:12px; } .ga-card .c-title button { font-weight:700; }`;
    document.head.appendChild(st);
  }

  window.GroupsAuto = { row, card, todayBtn, mountSettings, ensure, loadRuns, readForm, state: A };
  if (typeof state !== 'undefined' && state.view === 'groups' && typeof renderCenter === 'function') renderCenter();   // riadok + karta po načítaní modulu
})();
