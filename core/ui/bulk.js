/* ui/bulk.js — F2 (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1-2026-11-05.md §4 + §6):
   výber položiek (checkbox na karte, „vybrať všetko vo filtri (N)"), lišta „Vybrané (n)" s hromadnými akciami,
   hlásenie „Späť" (10 s, inverzná akcia, audit undo_of), Archív/Kôš (Obnoviť do Doručených, Natrvalo vymazať),
   Navrhnuté odpovede (Zahodiť vybrané / Odoslať vybrané) — potvrdenia v stránke (nie confirm()).
   Použité v Triage, Treba odpovedať, Čaká na mňa, Archív, Kôš, Navrhnuté odpovede.
   app.js má len hooky (1 riadok každý): mailCard/draftCard (Bulk.cb), viewList/viewTriage/viewDrafts (Bulk.bar),
   loadFolder (Bulk.mountFolder), cardAction/deleteMail (Bulk.afterSingle). Server: POST /api/batch (všetky akcie,
   bulk_log + audit), GET /api/bulk/<id>, /api/run_status (beh na pozadí), /api/proposals_execute, /api/case_action watch_mail,
   /api/policy/set, /api/draft_action bulk_dismiss|bulk_send.
   Globály z app.js: MAILS, DRAFTS, state, esc, toast, renderRail, renderCenter, _removeMail, PRIORITY.
   25. 11. 2026: hromadné „Kôš“ – server vynechá chránené správy (hviezdička, prípad, sledovaný odosielateľ, otvorená akcia/úloha),
   hlásenie povie ich počet; keď sú chránené všetky ručne vybrané (nie „Vybrať všetko“), druhé potvrdenie „…aj chránené?“ → aj_chranene.
   Rovnako „Natrvalo vymazať vybrané“ v Koši (purge): chránené ostanú v Koši, druhé potvrdenie purge_chranene. */
(function(){
  const CHUNK = 500;                       // ≥ 500 vybraných → dávky ako bulk_delete (imap_client._bulk_apply)
  const UNDO_SEC = 10;
  const SYNC = ['done', 'undone'];         // DB-only, synchrónne; ostatné IMAP-first na pozadí (/api/run_status)
  const INVERSE = { mark_read:'mark_unread', mark_unread:'mark_read', flag:'unflag', unflag:'flag', archive:'restore', delete:'restore', done:'undone', undone:'done' };
  const LABEL = { mark_read:Tx('✓ prečítané'), mark_unread:Tx('◐ neprečítané'), flag:Tx('★ hviezdička'), unflag:Tx('☆ bez hviezdičky'), archive:Tx('⌫ archivované'),
                  delete:Tx('🗑️ v Koši'), restore:Tx('↩ obnovené do Doručených'), purge:Tx('🔥 natrvalo vymazané'), done:Tx('✔ hotovo'), undone:Tx('↩ vrátené medzi otvorené'),
                  bulk_dismiss:Tx('🗑 zahodené'), bulk_send:Tx('📤 odoslané') };
  const VERDICTS = { case:Tx('Prípad'), watch:Tx('Sledovať'), normal:Tx('Normál'), noise:Tx('Šum'), block:Tx('Blok') };
  const PRIO = { crit:0, high:1, act:2, info:3, noise:4 };
  const SEL = { view:null, ids:new Set(), list:[], pending:null, busy:null, running:false, removed:new Map(), undo:null, undoT:null, undoI:null, viaAll:false };   // viaAll: výber cez „Vybrať všetko“ (25. 11. 2026)
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const post = (path, body) => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body||{})}).then(r=>r.json()).catch(()=>null);
  const getJ = path => fetch(path).then(r=>r.json()).catch(()=>null);
  const mailsOf = ids => ids.map(id => (typeof MAILS!=='undefined' ? MAILS : []).find(m => String(m.id)===String(id))).filter(Boolean);
  const viewKey = () => state.view;
  const isFolder = () => state.view==='archive' || state.view==='trash';
  const isDrafts = () => state.view==='drafts';

  /* ---------- výber ---------- */
  function reset(){ SEL.view = viewKey(); SEL.ids.clear(); SEL.pending = null; SEL.viaAll = false; }
  function selected(){ return Array.from(SEL.ids); }
  function toggle(id){ id = String(id); if (SEL.ids.has(id)) SEL.ids.delete(id); else SEL.ids.add(id); }
  function selectAll(list){ (list||SEL.list).forEach(x => SEL.ids.add(String(x.id!==undefined ? x.id : x))); SEL.viaAll = true; }
  function clear(){ SEL.ids.clear(); SEL.pending = null; SEL.viaAll = false; }
  function chunks(arr){ const out = []; for (let i = 0; i < arr.length; i += CHUNK) out.push(arr.slice(i, i+CHUNK)); return out; }
  function inverse(a){ return INVERSE[a] || null; }
  function withProposal(){ return mailsOf(selected()).filter(m => m.proposal && ['mark_read','archive','delete'].includes(m.proposal.action)); }
  function cb(m){
    const id = String(m.id);
    return `<label class="bsel" title="${Tx('Vybrať pre hromadnú akciu')}"><input type="checkbox" data-sel="${esc(id)}" ${SEL.ids.has(id)?'checked':''}></label>`;
  }

  /* ---------- lišta ---------- */
  function actionsFor(){
    if (isDrafts()) return [['bulk_dismiss',Tx('🗑 Zahodiť vybrané'),'c'], ['bulk_send',Tx('📤 Odoslať vybrané'),'c']];
    if (state.view==='archive') return [['restore',Tx('↩ Obnoviť do Doručených'),'c'], ['delete',Tx('🗑️ Kôš'),'c']];
    if (state.view==='trash') return [['restore',Tx('↩ Obnoviť do Doručených'),'c'], ['purge',Tx('🔥 Natrvalo vymazať vybrané'),'c']];
    return [['mark_read',Tx('✓ Prečítané'),''], ['mark_unread',Tx('◐ Neprečítané'),''], ['archive',Tx('⌫ Archív'),'c'], ['delete',Tx('🗑️ Kôš'),'c'],
            ['done',Tx('✔ Hotovo'),''], ['flag',Tx('★ Hviezdička'),''], ['unflag',Tx('☆ Zrušiť ★'),''], ['case',Tx('🗂️ Prípad (sledovať odosielateľa)'),'c'],
            ['policy','✉️ Policy',''], ['ai_proposals',Tx('⚡ Podľa návrhu AI'),'c']];
  }
  const CONFIRM_TXT = { archive:n=>Tx('Archivovať ${n} správ?', {n: n}), delete:n=>Tx('Presunúť ${n} správ do Koša?', {n: n}), restore:n=>Tx('Obnoviť ${n} správ do Doručených?', {n: n}),
    purge:n=>Tx('NATRVALO vymazať ${n} správ z Koša? Toto sa NEDÁ vrátiť (zmažú sa aj na poštovom serveri).', {n: n}),
    case:n=>Tx('Pridať odosielateľov ${n} správ medzi sledované prípady?', {n: n}), ai_proposals:n=>Tx('Spracovať ${n} správ podľa návrhu AI (prečítané / archív / kôš)?', {n: n}),
    bulk_dismiss:n=>Tx('Zahodiť ${n} navrhnutých odpovedí?', {n: n}), bulk_send:n=>Tx('ODOSLAŤ ${n} odpovedí z tvojej adresy? Odpovede s iným príjemcom než odosielateľ originálu sa hromadne neodošlú (max 20).', {n: n}),
    delete_chranene:n=>Tx('Všetky vybrané správy (${n}) sú chránené – majú hviezdičku, prípad alebo otvorenú úlohu. Presunúť do Koša aj chránené?', {n: n}),   // 25. 11. 2026: druhé potvrdenie
    purge_chranene:n=>Tx('Všetky vybrané správy (${n}) sú chránené – majú hviezdičku, prípad alebo otvorenú úlohu. NATRVALO vymazať aj chránené? Toto sa NEDÁ vrátiť.', {n: n}) };
  const chraneneTxt = (n, action) => action === 'purge'
    ? Tx(' · V Koši ostali chránené správy: ${n} – majú hviezdičku, prípad alebo otvorenú úlohu; obnov ich alebo ich vymaž jednotlivo.', {n: n})
    : Tx(' · chránené ostali na mieste: ${n} – majú hviezdičku, prípad alebo otvorenú úlohu', {n: n});
  function bar(list){
    if (SEL.view !== viewKey()) reset();
    SEL.list = (list||[]).map(x => String(x.id));
    if (!SEL.list.length && !SEL.ids.size) return '';
    const n = SEL.ids.size, N = SEL.list.length, all = N && SEL.list.every(id => SEL.ids.has(id));
    const nProp = withProposal().length;
    const btn = ([a, t, c]) => `<button class="btn btn-ghost btn-sm" data-bulk-act="${a}" ${n?'':'disabled'} ${SEL.running?'disabled':''} title="${Tx('${esc(t)} — ${n} vybraných', {'esc(t)': esc(t), n: n})}">${t}${a==='ai_proposals'?` (${nProp})`:''}</button>`;
    const pol = `<select class="tri-sel" data-bulk-policy ${n?'':'disabled'} title="${Tx('Nastaviť policy odosielateľov vybraných správ')}"><option value="">${Tx('✉️ Policy odosielateľov…')}</option>${Object.entries(VERDICTS).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select>`;
    const acts = actionsFor().map(x => x[0]==='policy' ? pol : btn(x)).join('');
    const pend = SEL.pending ? `<div class="bulk-confirm"><span>${esc(CONFIRM_TXT[SEL.pending.action] ? CONFIRM_TXT[SEL.pending.action](SEL.pending.ids.length) : Tx('Vykonať?'))}</span>
        <button class="btn btn-approve btn-sm" data-bulk-yes>${Tx('Áno')}</button><button class="btn btn-ghost btn-sm" data-bulk-no>${Tx('Nie')}</button></div>` : '';
    const busy = SEL.busy ? `<span class="bulk-busy" title="${Tx('Na pozadí beží iný beh (sťahovanie / synchronizácia / hromadná akcia) — počkaj, kým skončí')}">${Tx('⏳ beh prebieha: ${esc(SEL.busy)}', {'esc(SEL.busy)': esc(SEL.busy)})}</span>` : '';
    const run = SEL.running ? `<span class="bulk-busy">${Tx('⏳ vykonávam… (${SEL.running})', {'SEL.running': SEL.running})}</span>` : '';
    return `<div class="bulk-bar" id="bulkBar">
      <label class="bulk-all" title="${Tx('Vybrať všetko v aktuálnom filtri')}"><input type="checkbox" data-bulk-all ${all?'checked':''}> ${all?Tx('Zrušiť výber'):Tx('Vybrať všetko vo filtri (${N})', {N: N})}</label>
      <span class="bulk-n ${n?'on':''}">${Tx('Vybrané (${n})', {n: n})}</span>
      ${n?`<button class="btn btn-ghost btn-sm" data-bulk-clear title="${Tx('Zrušiť výber')}">✕</button>`:''}
      <span class="bulk-acts">${acts}</span>${busy}${run}${pend}
    </div>`;
  }
  function refresh(){
    const el = document.getElementById('bulkBar');
    const html = bar(mailsOfList());
    if (el) { if (html) el.outerHTML = html; else el.remove(); }
    document.querySelectorAll('[data-sel]').forEach(i => { i.checked = SEL.ids.has(String(i.dataset.sel)); });
  }
  function mailsOfList(){ return SEL.list.map(id => ({id})); }

  /* ---------- Archív / Kôš ---------- */
  function mountFolder(folder, rows){
    const head = document.querySelector('#center .view-head'); if (!head) return;
    const html = bar(rows||[]);
    if (html) head.insertAdjacentHTML('afterend', html);
    // v Archíve nemá zmysel tlačidlo „Archív", v Koši tlačidlo „Kôš" (správa tam už je; uid po presune neplatí)
    document.querySelectorAll('#center ' + (folder==='archived' ? '[data-card-act="archive"]' : '[data-del]')).forEach(b => b.remove());
    document.querySelectorAll('#center ' + (folder==='archived' ? '[data-del]' : '[data-card-act="archive"]')).forEach(b => b.remove());
  }

  /* ---------- vykonanie ---------- */
  async function checkBusy(){ const s = await getJ('/api/run_status'); SEL.busy = (s && s.running) || null; return SEL.busy; }
  async function waitRun(){
    for (let i = 0; i < 900; i++) { await sleep(1000); const s = await getJ('/api/run_status'); if (s && !s.running) return true; }
    return false;
  }
  // groups = [{ids, undo_of?}] → {applied, failed, entries:[{audit_id, applied}]}
  async function runBatch(action, groups){
    const out = { applied:[], failed:[], entries:[], chranene:[] };   // chranene: rowid vynechaných chránených správ (25. 11. 2026, delete)
    for (const g of groups) {
      if (!g.ids.length) continue;
      const body = { action, ids: g.ids }; if (g.undo_of) body.undo_of = g.undo_of; if (g.undo_target) body.undo_target = g.undo_target;
      if (g.aj_chranene) body.aj_chranene = true;
      if (!SYNC.includes(action) && await checkBusy()) { toast(Tx('⏳ Beh prebieha: ') + SEL.busy + Tx(' — skús o chvíľu'), 4); refresh(); break; }
      const r = await post('/api/batch', body);
      if (r && r.len_chranene) { out.chranene.push(...(r.chranene || []).map(String)); continue; }   // celá dávka chránená – nič sa nespustilo
      if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('hromadná akcia sa nespustila')), 5); if (r && r.busy) { SEL.busy = r.error; refresh(); } break; }
      out.chranene.push(...(r.chranene || []).map(String));
      let applied = r.applied || [], failed = r.failed || [];
      if (!r.done) {
        await waitRun();
        const b = await getJ('/api/bulk/' + r.bulk_id);
        if (!b || !b.ok) { toast(Tx('⚠️ stav behu sa nepodarilo načítať'), 4); break; }
        applied = b.bulk.applied || []; failed = b.bulk.failed || [];
        if (b.bulk.status === 'error') toast('⚠️ ' + (b.bulk.error || Tx('beh zlyhal')), 5);
      }
      out.applied.push(...applied); out.failed.push(...failed); out.entries.push({ audit_id: r.audit_id, applied });
    }
    return out;
  }
  function insertSorted(m){
    if (MAILS.some(x => String(x.id)===String(m.id))) return;
    const key = x => [x.unread?0:1, PRIO[x.priority]??5, -(Number(x.ts)||0)];
    const k = key(m);
    let i = MAILS.findIndex(x => { const kk = key(x); return kk[0]>k[0] || (kk[0]===k[0] && (kk[1]>k[1] || (kk[1]===k[1] && kk[2]>k[2]))); });
    if (i < 0) i = MAILS.length;
    MAILS.splice(i, 0, m);
  }
  function applyLocal(action, ids){
    const ms = mailsOf(ids);
    if (action==='mark_read') ms.forEach(m => m.unread = false);
    else if (action==='mark_unread') ms.forEach(m => m.unread = true);
    else if (action==='flag') ms.forEach(m => m.starred = true);
    else if (action==='unflag') ms.forEach(m => m.starred = false);
    else if (action==='done') ms.forEach(m => m.handled = true);
    else if (action==='undone') ms.forEach(m => m.handled = false);
    else if (action==='archive' || action==='delete') ids.forEach(id => _removeMail(id));
    else if (action==='restore') ids.forEach(id => { const m = SEL.removed.get(String(id)); if (m) { insertSorted(m); SEL.removed.delete(String(id)); } });
    renderRail(); renderCenter();   // Archív/Kôš: renderCenter znova načíta priečinok (loadFolder)
  }
  function summary(action, res){
    const n = res.applied.length, f = res.failed.length, c = (res.chranene || []).length;
    return `${LABEL[action]||action}: ${n}` + (f ? Tx(' · ${f} zlyhalo${1}', {f: f, 1: ['restore','purge'].includes(action)?'':Tx(' (čaká na opakovanie — Nedoručené zmeny)')}) : '') + (c ? chraneneTxt(c, action) : '');
  }
  // ajChranene = druhé potvrdenie „Presunúť do Koša aj chránené?“ (25. 11. 2026) – server potom chránené nevynechá
  async function exec(action, ids, ajChranene){
    ids = ids.map(String);
    if (!ids.length) { toast(Tx('Nič nie je vybrané')); return; }
    if (action==='case') return execCase(ids);
    if (action==='ai_proposals') return execProposals(ids);
    if (action==='bulk_dismiss' || action==='bulk_send') return execDrafts(action, ids);
    const viaAll = SEL.viaAll;
    SEL.running = LABEL[action] || action; refresh();
    const res = await runBatch(action, chunks(ids).map(c => ({ ids: c, aj_chranene: !!ajChranene })));
    SEL.running = false; clear();
    if (!res.applied.length && res.chranene.length && !res.failed.length) {
      // všetky vybrané sú chránené: ručný výber → druhé potvrdenie; „Vybrať všetko“ → len hlásenie (nič sa nemaže)
      if (!viaAll && res.chranene.length === ids.length) { res.chranene.forEach(id => SEL.ids.add(id)); SEL.pending = { action: action === 'purge' ? 'purge_chranene' : 'delete_chranene', ids: res.chranene }; refresh(); return; }
      toast('⚠️ ' + (action === 'purge' ? Tx('Nič sa natrvalo nevymazalo') : Tx('Nič sa nepresunulo')) + chraneneTxt(res.chranene.length, action), 7); refresh(); return;
    }
    if (!res.applied.length) { toast('⚠️ ' + (res.failed.length ? Tx('nič sa nepodarilo: ') + esc(res.failed[0].error||'') : Tx('nič sa nevykonalo')), 6); refresh(); return; }
    applyLocal(action, res.applied);
    if (INVERSE[action]) undoToast(summary(action, res), action, res.entries); else toast('✓ ' + summary(action, res), 5);
  }
  async function execCase(ids){
    const seen = new Set(), keys = [];
    mailsOf(ids).forEach(m => { const k = (m.from_addr||'') + '|' + (m.domain||''); if (!seen.has(k) && (m.from_addr||m.domain)) { seen.add(k); keys.push({from_addr:m.from_addr||'', domain:m.domain||''}); } });
    if (!keys.length) { toast(Tx('⚠️ Neznámi odosielatelia')); return; }
    SEL.running = Tx('🗂️ prípady'); refresh();
    let ok = 0;
    for (const k of keys) { const r = await post('/api/case_action', {type:'watch_mail', ...k}); if (r && r.ok) ok++; }
    SEL.running = false; clear();
    toast(Tx('🗂️ Sledované prípady: ${ok} z ${keys.length} odosielateľov — obnovujem', {ok: ok, 'keys.length': keys.length}), 4); setTimeout(() => location.reload(), 900);
  }
  async function execPolicy(verdict){
    const ids = selected(); if (!ids.length || !verdict) return;
    const addrs = Array.from(new Set(mailsOf(ids).map(m => (m.from_addr||'').toLowerCase()).filter(Boolean)));
    SEL.pending = null; SEL.running = '✉️ policy'; refresh();
    let ok = 0;
    for (const a of addrs) { const r = await post('/api/policy/set', {key:'email:'+a, verdict, reason_kod:'bulk'}); if (r && r.ok) ok++; }
    SEL.running = false; clear(); refresh();
    toast(Tx('✉️ Policy „${VERDICTS[verdict]||verdict}" nastavená pre ${ok} z ${addrs.length} odosielateľov (platí od ďalšieho spracovania)', {'VERDICTS[verdict]||verdict': VERDICTS[verdict]||verdict, ok: ok, 'addrs.length': addrs.length}), 5);
  }
  async function execProposals(ids){
    const pids = withProposal().map(m => String(m.id)).filter(id => ids.includes(id));
    if (!pids.length) { toast(Tx('Vybrané správy nemajú návrh AI (prečítané / archív / kôš)')); return; }
    if (await checkBusy()) { toast(Tx('⏳ Beh prebieha: ') + SEL.busy, 4); refresh(); return; }
    const r = await post('/api/proposals_execute', {ids: pids});
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('nespustilo sa'))); return; }
    SEL.running = Tx('⚡ návrhy AI'); refresh(); toast(Tx('⏳ Spracúvam podľa návrhov…'));
    await waitRun(); clear();
    const s = await getJ('/api/run_status'), c = (s && s.last_protected) || 0;   // 25. 11. 2026: chránené sa podľa návrhu nepresúvajú
    toast(c ? '✓ ' + Tx('Hotovo') + chraneneTxt(c) : Tx('✓ Hotovo — obnovujem'), c ? 6 : 3); setTimeout(() => location.reload(), c ? 4500 : 700);
  }
  async function execDrafts(action, ids){
    SEL.running = LABEL[action]; refresh();
    const r = await post('/api/draft_action', {action, ids});
    SEL.running = false; clear();
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('zlyhalo')), 5); refresh(); return; }
    const f = (r.failed||[]).length;
    toast(`${LABEL[action]}: ${r.affected}` + (f ? Tx(' · ${f} neodoslané/zahodené (${1})', {f: f, 1: esc(r.failed[0].error||'')}) : '') + Tx(' — obnovujem'), 6);
    setTimeout(() => location.reload(), 1200);
  }

  /* ---------- Späť (10 s) ---------- */
  function undoEl(){
    let el = document.getElementById('undoToast');
    if (!el) { el = document.createElement('div'); el.id = 'undoToast'; el.className = 'toast undo'; document.body.appendChild(el); }
    return el;
  }
  function undoToast(text, action, entries){
    const inv = INVERSE[action]; if (!inv) { toast('✓ ' + text, 5); return; }
    clearTimeout(SEL.undoT); clearInterval(SEL.undoI);
    SEL.undo = { action, inv, entries, left: UNDO_SEC };
    const el = undoEl();
    const draw = () => { el.innerHTML = `<span>✓ ${esc(text)}</span><button class="btn btn-sm" data-bulk-undo>${Tx('↶ Späť (${SEL.undo.left} s)', {'SEL.undo.left': SEL.undo.left})}</button>`; };
    draw(); el.classList.add('show');
    SEL.undoI = setInterval(() => { if (!SEL.undo) return; SEL.undo.left--; if (SEL.undo.left <= 0) hideUndo(); else draw(); }, 1000);
    SEL.undoT = setTimeout(hideUndo, UNDO_SEC * 1000);
  }
  function hideUndo(){ clearTimeout(SEL.undoT); clearInterval(SEL.undoI); SEL.undo = null; const el = document.getElementById('undoToast'); if (el) el.classList.remove('show'); }
  async function doUndo(){
    const u = SEL.undo; if (!u) return; hideUndo();
    SEL.running = LABEL[u.inv] || u.inv; refresh();
    const res = await runBatch(u.inv, u.entries.map(e => ({ ids: e.applied, undo_of: e.audit_id, undo_target: e.undo_target })));
    SEL.running = false;
    if (!res.applied.length) { toast(Tx('⚠️ Späť sa nepodarilo') + (res.failed.length ? ': ' + esc(res.failed[0].error||'') : ''), 6); refresh(); return; }
    applyLocal(u.inv, res.applied);
    toast(Tx('↶ Späť: ') + summary(u.inv, res), 5);
  }
  // Späť po jednotlivej akcii z karty (cardAction / deleteMail v app.js): audit undo_of sa dohľadá na serveri (undo_target)
  function afterSingle(type, id, m){
    if (!INVERSE[type]) return;
    const txt = { mark_read:Tx('Prečítané'), mark_unread:Tx('Neprečítané'), archive:Tx('Archivované'), delete:Tx('Presunuté do Koša'), done:Tx('Hotovo'), undone:Tx('Vrátené') }[type] || type;
    undoToast(txt, type, [{ applied: [String(id)], undo_target: { action: type, id: String(id) } }]);
  }
  // kópia odstránenej karty pre „Späť" po archíve/koši (app.js _removeMail je globálna funkcia → obal)
  if (typeof window._removeMail === 'function' && !window._removeMail._bulk) {
    const orig = window._removeMail;
    window._removeMail = function(id){ const m = MAILS.find(x => String(x.id)===String(id)); if (m) SEL.removed.set(String(id), m); return orig(id); };
    window._removeMail._bulk = true;
  }

  /* ---------- udalosti (capture — pred app.js handlerom karty) ---------- */
  document.addEventListener('click', e => {
    const s = e.target.closest('[data-sel]');
    if (s) { e.stopPropagation(); toggle(s.dataset.sel); refresh(); return; }
    if (e.target.closest('.bsel')) { e.stopPropagation(); return; }
    const all = e.target.closest('[data-bulk-all]');
    if (all) { e.stopPropagation(); if (all.checked) selectAll(); else clear(); refresh(); return; }
    if (e.target.closest('[data-bulk-clear]')) { e.stopPropagation(); clear(); refresh(); return; }
    const a = e.target.closest('[data-bulk-act]');
    if (a) { e.stopPropagation(); const act = a.dataset.bulkAct, ids = selected(); if (!ids.length) return;
      if (CONFIRM_TXT[act]) { SEL.pending = { action: act, ids }; refresh(); } else exec(act, ids); return; }
    if (e.target.closest('[data-bulk-yes]')) { e.stopPropagation(); const p = SEL.pending; SEL.pending = null; if (p) { if (p.policy) execPolicy(p.policy); else if (p.action==='delete_chranene') exec('delete', p.ids, true); else if (p.action==='purge_chranene') exec('purge', p.ids, true); else exec(p.action, p.ids); } return; }
    if (e.target.closest('[data-bulk-no]')) { e.stopPropagation(); SEL.pending = null; refresh(); return; }
    if (e.target.closest('[data-bulk-undo]')) { e.stopPropagation(); doUndo(); return; }
  }, true);
  document.addEventListener('change', e => {
    const sel = e.target.closest && e.target.closest('[data-bulk-policy]');
    if (sel && sel.value) { e.stopPropagation(); execPolicy(sel.value); }
  }, true);

  /* ---------- štýl (CSP: style-src 'unsafe-inline' povolený) ---------- */
  if (!document.getElementById('bulkCss')) {
    const st = document.createElement('style'); st.id = 'bulkCss';
    st.textContent = `
      .bsel { display:flex; align-items:center; margin-right:4px; cursor:pointer; } .bsel input { width:16px; height:16px; cursor:pointer; accent-color: var(--ai, #7C5CFC); }
      .bulk-bar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin: 0 0 var(--s3, 12px); padding: 8px 12px; border:1px solid var(--line, #e5e5ea); border-radius: 12px; background: var(--surface, #fff); font-size: 13px; }
      .bulk-bar .bulk-all { display:flex; gap:6px; align-items:center; font-weight:600; cursor:pointer; } .bulk-bar .bulk-all input { accent-color: var(--ai, #7C5CFC); }
      .bulk-bar .bulk-n { font-weight:700; color: var(--ink-3, #888); } .bulk-bar .bulk-n.on { color: var(--ai, #7C5CFC); }
      .bulk-bar .bulk-acts { display:flex; gap:6px; flex-wrap:wrap; } .bulk-bar button[disabled] { opacity:.45; cursor:not-allowed; }
      .bulk-bar .bulk-busy { font-weight:600; color: var(--p-act, #F76808); }
      .bulk-bar .bulk-confirm { flex-basis:100%; display:flex; gap:8px; align-items:center; flex-wrap:wrap; padding:8px 10px; border-radius:10px; background: var(--ai-soft, #efeaff); font-weight:600; }
      .toast.undo { bottom: calc(var(--s5, 24px) + 100px); gap: 12px; } .toast.undo button { background:#fff; color:#111; padding:4px 10px; border-radius:999px; font-weight:800; }
      .case-card .bsel, .task .bsel { margin-right:6px; }`;
    document.head.appendChild(st);
  }

  window.Bulk = { cb, bar, refresh, mountFolder, exec, selected, toggle, selectAll, clear, chunks, inverse, withProposal, afterSingle, runBatch, waitRun, checkBusy, post, getJ, LABEL, INVERSE };
  if (typeof renderCenter === 'function' && ['triage','respond','waiting','drafts','archive','trash'].includes(state.view)) renderCenter();   // prvé vykreslenie bolo pred načítaním modulu
})();
