/* app_pohlady.js — časť app.js (krok 12b, 16. 11. 2026: rozdelenie bez zmeny logiky; načíta sa v index.html v poradí app.js, app_moduly.js, app_pohlady.js, app_nastavenia.js, app_pripady.js, app_mail.js, app_asistent.js, app_start.js): pohľady Triage, Navrhnuté odpovede, zoznam, Úlohy, Kalendár */
function viewTriage() {
  const list = triageList();
  const win = (typeof SETTINGS!=='undefined'?SETTINGS.window_days:90);
  const q = state.search;
  const sub = q
    ? Tx('Hľadanie „${esc(q)}" — <b>${list.length}</b> z ${MAILS.length} mailov', {'esc(q)': esc(q), 'list.length': list.length, 'MAILS.length': MAILS.length})
    : (window.Counts ? Counts.triageSub(list, win) : (state.filter!=='all' ? Tx('${n} z ${m} mailov v okne ${win} dní · neprečítané hore', {n: list.length, m: MAILS.length, win: win}) : Tx('${n} mailov v okne ${win} dní · neprečítané hore', {n: list.length, win: win})));   // F1 (5. 11. 2026): okno sťahovania + bez verdiktu
  // Triage v2 (12. 10. 2026, plán plan-spravy-ui-v2 §D): riadok „Dnes", filtre v jednom riadku (stav · Kategórie · Návrhy AI · zoradenie · zoskupenie · Hromadne),
  // AI banner ako 1 riadok vpravo hore, zoskupenie podľa prípadu / dňa, AI panel vpravo len pri vybranom maile (tlačidlo ✦)
  const acc = m => !state.account || m.acct===state.account;
  const cnt = k => MAILS.filter(m => FILTERS[k].fn(m) && acc(m)).length;
  const nDecide = cnt('decide'), nWait = cnt('wait'), nOver = ((typeof TASKS!=='undefined' && TASKS.today)||[]).filter(t=>t.overdue).length, nNewC = CASES.filter(c=>c.new_since>0).length;
  const today = `<div class="today-line"><span>${Tx('Dnes:')}</span>
      <button data-filter="decide" class="${state.filter==='decide'?'on':''}" title="${Tx('neprečítané maily s návrhom AI')}">${Tx('⚡ ${nDecide} na rozhodnutie', {nDecide: nDecide})}</button>
      <button data-filter="wait" class="${state.filter==='wait'?'on':''}" title="${Tx('čaká sa na odpoveď druhej strany')}">${Tx('⏳ ${nWait} čaká na odpoveď', {nWait: nWait})}</button>${window.Flow?Flow.todayBtn():''}${window.GroupsAuto?GroupsAuto.todayBtn():''}
      <button data-view="tasks" class="${nOver?'warn':''}" title="${Tx('otvoriť Úlohy')}">${Tx('📅 ${nOver} úloh po termíne', {nOver: nOver})}</button>
      <button data-view="cases" title="${Tx('otvoriť Prípady')}">${Tx('🗂️ ${nNewC} prípadov s novými správami', {nNewC: nNewC})}</button></div>`;
  const CAT = ['all','crit','high','do','wait','noise','spam','cases'], PROP = ['prop_read','prop_arch','prop_del','prop_pick'];
  const chipT = Object.fromEntries(CHIPS.map(c=>[c.k,c.t]));
  const opt = (k, on) => `<option value="${k}"${on?' selected':''}>${chipT[k]||FILTERS[k].label} (${cnt(k)})</option>`;
  const propSel = PROP.includes(state.filter) ? state.filter : '';
  const nProp = list.filter(m=>m.proposal && ['mark_read','archive','delete'].includes(m.proposal.action)).length;
  const seg = (attr, cur, items, title) => `<span class="msg2-seg" title="${title||''}">${items.map(([k,t])=>`<button data-${attr}="${k}" class="${cur===k?'on':''}">${t}</button>`).join('')}</span>`;
  const bulk = list.length ? `<details class="tri-menu"><summary class="btn btn-ghost btn-sm">${Tx('☰ Hromadne (${list.length})', {'list.length': list.length})}</summary><div class="tri-menu-body">
        <div class="sub" style="font-size:11px">${Tx('Vykoná sa nad zobrazenými mailmi (${list.length}) — aktuálny filter.', {'list.length': list.length})}</div>
        <button class="btn btn-ghost btn-sm" data-bulk="mark_read">${Tx('✓ Prečítané')}</button>
        <button class="btn btn-ghost btn-sm" data-bulk="archive">${Tx('⌫ Archív')}</button>
        <button class="btn btn-ghost btn-sm" data-bulk="delete">${Tx('🗑️ Kôš')}</button>
        <button class="btn btn-approve btn-sm" data-bulk="ai_proposals">${Tx('⚡ Spracovať podľa návrhu AI (${nProp})', {nProp: nProp})}</button>
        ${BATCH_DELETE_GROUPS[state.filter] && groupBatchCount(state.filter) ? `<button class="btn btn-approve btn-sm" data-act="batchdel" data-group="${state.filter}" title="${Tx('istota ≥ 90 %, vratné v Gmaile 30 dní')}">${Tx('🗑️ Vymazať odporúčané „${BATCH_DELETE_GROUPS[state.filter]}" (${groupBatchCount(state.filter)})', {'BATCH_DELETE_GROUPS[state.filter]': BATCH_DELETE_GROUPS[state.filter], 'groupBatchCount(state.filter)': groupBatchCount(state.filter)})}</button>` : ''}
        <button class="btn btn-ghost btn-sm" data-dismiss-old title="${Tx('Návrhy staršie ako 30 dní označí ako zahodené (nič sa v schránke nemení)')}">${Tx('🧹 Zahodiť staré návrhy (&gt; 30 dní)')}</button>
      </div></details>` : '';
  const filters = `<div class="tri-filters">
      ${seg('mailstate', state.mailState||'unread', [['unread',Tx('Neprečítané')],['read',Tx('Prečítané')],['all',Tx('Všetko')]], Tx('Stav správ'))}
      <select id="triCat" class="tri-sel" title="${Tx('Kategória')}">${CAT.map(k=>opt(k, state.filter===k)).join('')}</select>
      <select id="triProp" class="tri-sel" title="${Tx('Filter podľa návrhu AI')}"><option value=""${propSel?'':' selected'}>${Tx('⚡ Návrhy AI…')}</option>${PROP.map(k=>opt(k, propSel===k)).join('')}</select>
      ${seg('sort', state.sort, [['priority',Tx('⚡ priorita')],['time',Tx('🕓 najnovšie')]], Tx('Zoradenie'))}
      ${seg('group', state.group||'flat', [['flat',Tx('plochý')],['case',Tx('podľa prípadu')],['day',Tx('podľa dňa')],...(window.Groups?[['smart',Tx('podľa skupiny')]]:[])], Tx('Zoskupenie'))}
      <span style="flex:1"></span>${bulk}</div>`;
  const m0 = MAILS.find(x=>x.id===state.selectedMail);
  const dayOf = ts => { ts = Number(ts)||0; if (ts && ts < 1e12) ts *= 1000; if (!ts) return Tx('bez dátumu'); const d = new Date(ts), k = d.toDateString();
    if (k === new Date().toDateString()) return Tx('Dnes'); const y = new Date(); y.setDate(y.getDate()-1); if (k === y.toDateString()) return Tx('Včera');
    return d.toLocaleDateString(I18N.loc, {weekday:'short', day:'numeric', month:'numeric', year: d.getFullYear()!==new Date().getFullYear()?'numeric':undefined}); };
  let body;
  if (!list.length) body = emptyState(q?Tx('Nič nenájdené'):Tx('Žiadne maily v tomto filtri'), q?Tx('pre „${esc(q)}"', {'esc(q)': esc(q)}):Tx('skús iný filter ✦'));
  else if ((state.group||'flat') === 'flat') body = list.map(mailCard).join('');
  else {
    const key = state.group==='smart' && window.Groups ? (m => Groups.keyOf(m)) : state.group==='case' ? (m => m.case ? '🗂️ '+caseTitle(m.case) : Tx('Bez prípadu')) : (m => dayOf(m.ts));   // F3: podľa skupiny
    const groups = [], idx = {};
    for (const m of list){ const k = key(m); if (!(k in idx)) { idx[k] = groups.length; groups.push({k, items:[], ts:0}); } const g = groups[idx[k]]; g.items.push(m); g.ts = Math.max(g.ts, Number(m.ts)||0); }
    if (state.group==='day') groups.sort((a,b)=>b.ts-a.ts);
    body = groups.map(g => { const u = g.items.filter(m=>m.unread).length; return `<details class="tri-group" open><summary>${esc(g.k)}<span class="n">${g.items.length}</span>${u?`<span class="n u">${Tx('${u} nepreč.', {u: u})}</span>`:''}</summary>${g.items.map(mailCard).join('')}</details>`; }).join('');
  }
  return `
    <div class="view-head">
      <div><h1>Triage</h1><div class="sub">${sub}</div></div>
      <div class="right">
        ${q?'':`<span class="ai-line" title="${Tx('istota ≥ 90 %: Spam/Phishing → Kôš, Šum → Archív, ostatné → Prečítané (vratné)')}"><span>${Tx('✦ AI odporúča <b>${BATCH_COUNT}</b>', {BATCH_COUNT: BATCH_COUNT})}</span><button class="btn btn-approve btn-sm" id="batch">${Tx('✓ Schváliť')}</button></span>`}
        <button class="btn btn-ai btn-sm" id="ask">${Tx('✦ Ranný súhrn')}</button>
        <button class="btn btn-ghost btn-sm" data-copilot title="${m0?(state.copOpen?Tx('Skryť AI panel'):Tx('Zobraziť AI panel k vybranému mailu')):Tx('AI panel sa otvorí po výbere mailu')}">${state.copOpen&&m0?'◨':'◧'} AI</button>
      </div>
    </div>
    ${today}
    ${window.NavrhyKarta?NavrhyKarta.card():''}
    ${filters}${window.Bulk?Bulk.bar(list):''}
    <div id="pendingBox"></div>
    ${body}
  `;
}

/* ── v7 D2: Navrhnuté odpovede — AI pripravené odpovede, odoslanie 1 klikom ── */
function draftCard(d) {
  const src = { assistant:Tx('🤖 Asistent'), mailchat:Tx('💬 Chat správy'), button:Tx('📧 Pripraviť odpoveď'), autoproc:'⚙️ Auto', preskumat:Tx('🔎 Preskúmať') }[d.source] || esc(d.source);
  const warn = d.recipient_changed ? `<span class="vchip do" title="${Tx('Príjemca sa líši od odosielateľa pôvodnej správy aj od tvojich adries — skontroluj!')}">${Tx('⚠️ iný príjemca')}</span>` : '';
  return `
  <div class="card" data-draft="${esc(d.id)}">
    <div class="pstrip" style="background:var(--ai)"></div>
    <div class="left">${window.Bulk?Bulk.cb(d):''}<div class="pin" style="background:var(--ai)">✉️</div></div>
    <div class="mid">
      <div class="from">${Tx('Komu: ${esc(d.to_addr)} <span class="vchip conf">odpoveď na: ${esc(d.orig_from)}</span>', {'esc(d.to_addr)': esc(d.to_addr), 'esc(d.orig_from)': esc(d.orig_from)})}</div>
      <div class="subj">${esc(d.subject)}</div>
      <div class="snip">${esc(d.snip)}</div>
      <div>${d.attach_count?`<span class="vchip case">${Tx('📎 ${d.attach_count} príloh', {'d.attach_count': d.attach_count})}</span>`:''}<span class="vchip ai" title="${esc(d.reason)}">${src}</span>${warn}</div>
    </div>
    <div class="right"><div class="time">${esc(d.time||'')}</div></div>
  </div>`;
}
function viewDrafts() {
  const list = (typeof DRAFTS!=='undefined' ? DRAFTS : []);
  return `
    <div class="view-head"><div><h1>${Tx('Navrhnuté odpovede')}</h1>
      <div class="sub">${Tx('<b>${list.length}</b> pripravených odpovedí — skontroluj obsah a prílohy, odošli 1 klikom. Nič sa neodosiela automaticky.', {'list.length': list.length})}</div></div></div>${window.Bulk?Bulk.bar(list):''}
    ${list.length ? list.map(draftCard).join('') : emptyState(Tx('Žiadne navrhnuté odpovede'),Tx('Priprav ich cez AI Asistenta, chat nad správou alebo tlačidlo „Pripraviť odpoveď (AI)" ✦'))}
  `;
}
async function openDraft(id){
  const modal = $('#mailModal');
  const r = await fetch('/api/draft/'+encodeURIComponent(id)).then(x=>x.json()).catch(()=>null);
  if(!r || !r.ok){ toast('⚠️ '+((r&&r.error)||Tx('draft sa nenašiel'))); return; }
  const d = r.draft;
  DraftAtt.start(d);   // 18. 11. 2026: prílohy návrhu sa dajú pridať aj odobrať
  modal.innerHTML = `
    <div class="modal">
      <div class="modal-head">
        <div class="m-strip" style="background:var(--ai)"></div>
        <div class="m-top"><span class="vchip ai">${Tx('✉️ Navrhnutá odpoveď')}</span>
          ${d.recipient_changed?`<span class="vchip do">${Tx('⚠️ iný príjemca než odosielateľ originálu')}</span>`:''}
          <span class="vchip conf">${esc(d.reason||d.source)}</span></div>
        <div class="m-subj">${Tx('Odpoveď na: ${esc(d.orig_from)} — ${1}', {'esc(d.orig_from)': esc(d.orig_from), 1: esc(d.orig_subject||'')})}</div>
        <button class="m-close" data-dclose>×</button>
      </div>
      <div style="padding:16px 20px;display:flex;flex-direction:column;gap:10px">
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Komu')}
          <input id="dTo" value="${esc(d.to_addr)}" style="width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid var(--line);border-radius:8px;font:inherit"></label>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Predmet')}
          <input id="dSubj" value="${esc(d.subject)}" style="width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid var(--line);border-radius:8px;font:inherit"></label>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Text odpovede')}
          <textarea id="dBody" rows="10" style="width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid var(--line);border-radius:8px;font:inherit">${esc(d.body)}</textarea></label>
        <div id="dAtts"></div>
      </div>
      <div class="modal-actions">
        <button class="btn btn-approve" data-draft-act="send" data-did="${esc(d.id)}">${Tx('📤 Odoslať')}</button>
        <button class="btn btn-ghost" data-draft-act="save" data-did="${esc(d.id)}">${Tx('💾 Uložiť úpravy')}</button>
        <button class="btn btn-ghost" data-draft-act="dismiss" data-did="${esc(d.id)}">${Tx('🗑 Zahodiť')}</button>
      </div>
    </div>`;
  modal.classList.remove('hidden');
  DraftAtt.render();
}
// Prílohy navrhnutej odpovede (18. 11. 2026, Bohuslav TG): zoznam s odobratím, prílohy pôvodného mailu, súbor z počítača.
// Zmeny sa uložia tlačidlom Uložiť úpravy alebo pri Odoslať (pole attach v /api/draft_action); nahraný súbor sa k návrhu pridá hneď.
const DraftAtt = {
  id: null, items: [], orig: [],
  start(d){ this.id = d.id; this.items = (d.attachments||[]).slice(); this.orig = d.orig_attachments||[]; },
  ids(id){ return this.id === id ? this.items.map(a => a.att_id) : undefined; },
  render(){
    const box = $('#dAtts'); if(!box) return;
    const mam = new Set(this.items.map(a => a.att_id));
    const volne = this.orig.filter(a => !mam.has(a.att_id));
    box.innerHTML = `<div class="datt-head">${Tx('Prílohy (${this.items.length})', {'this.items.length': this.items.length})}</div>
      <div class="datt-list">${this.items.map(a => `<span class="datt-item"><a class="att-file" href="/api/attachment/${esc(String(a.att_id))}" target="_blank"><span class="att-ic">📎</span><span class="att-name">${esc(a.filename)}</span></a><button type="button" class="datt-x" data-datt-del="${esc(String(a.att_id))}" title="${Tx('Odobrať prílohu')}" aria-label="${Tx('Odobrať prílohu ${esc(a.filename)}', {'esc(a.filename)': esc(a.filename)})}">×</button></span>`).join('') || `<span class="datt-none">${Tx('Zatiaľ bez príloh.')}</span>`}</div>
      <div class="datt-add"><label class="btn btn-ghost datt-file">${Tx('📎 Pridať súbor z počítača')}<input type="file" id="dFile" multiple hidden></label>
        ${volne.map(a => `<button type="button" class="btn btn-ghost" data-datt-add="${esc(String(a.att_id))}" title="${Tx('Príloha pôvodného mailu')}">＋ ${esc(a.filename)}</button>`).join('')}</div>`;
    box.querySelectorAll('[data-datt-del]').forEach(b => b.onclick = () => { this.items = this.items.filter(a => String(a.att_id) !== b.dataset.dattDel); this.render(); });
    box.querySelectorAll('[data-datt-add]').forEach(b => b.onclick = () => { const a = this.orig.find(x => String(x.att_id) === b.dataset.dattAdd); if(a){ this.items.push(a); this.render(); } });
    const f = $('#dFile'); if(f) f.onchange = () => this.upload([...f.files]);
  },
  async upload(files){
    for(const file of files){
      toast(Tx('📎 Nahrávam ') + file.name + '…');
      const r = await fetch('/api/draft/upload?id=' + encodeURIComponent(this.id) + '&filename=' + encodeURIComponent(file.name), { method:'PUT', body:file }).then(x => x.json()).catch(() => null);
      if(r && r.ok){ this.items.push({ att_id:r.att_id, filename:r.filename, mime_type:r.mime_type }); toast(Tx('✓ Príloha pridaná: ') + r.filename); }
      else toast('⚠️ ' + ((r && r.error) || Tx('súbor sa nepodarilo nahrať')), 8);
    }
    this.render();
    const d = (typeof DRAFTS !== 'undefined' ? DRAFTS : []).find(x => x.id === this.id); if(d) d.attach_count = this.items.length;
  }
};
window.DraftAtt = DraftAtt;
async function draftAction(act, id){
  const upd = { id, action:'update', to_addr: $('#dTo')?.value, subject: $('#dSubj')?.value, body: $('#dBody')?.value, attach: DraftAtt.ids(id) };
  if(act==='save'){
    const r = await fetch('/api/draft_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(upd)}).then(x=>x.json()).catch(()=>null);
    // 17. 11. 2026 (mapa tokov pošty §4 bod 11): uložené úpravy hneď v zozname Navrhnutých (karta + počítadlo), nie až po obnovení stránky
    if(r&&r.ok){ const d=(typeof DRAFTS!=='undefined'?DRAFTS:[]).find(x=>x.id===id);
      if(d){ d.to_addr=(upd.to_addr||d.to_addr).trim(); d.subject=upd.subject||d.subject; d.snip=(upd.body||'').slice(0,200)||d.snip; d.recipient_changed=!!r.recipient_changed; if(upd.attach) d.attach_count=upd.attach.length; }
      refreshAfterMailAction(); }
    toast(r&&r.ok?Tx('💾 Uložené'):'⚠️ '+((r&&r.error)||Tx('chyba'))); return;
  }
  if(act==='dismiss'){
    const r = await fetch('/api/draft_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,action:'dismiss'})}).then(x=>x.json()).catch(()=>null);
    if(r&&r.ok){ toast(Tx('🗑 Zahodené')); setTimeout(()=>location.reload(),500); } else toast('⚠️ '+((r&&r.error)||Tx('chyba')));
    return;
  }
  if(act==='send'){
    // 1 klik = potvrdenie. Pred odoslaním sa uložia prípadné úpravy z polí.
    const u = await fetch('/api/draft_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(upd)}).then(x=>x.json()).catch(()=>null);
    if(!u || !u.ok){ toast('⚠️ '+((u&&u.error)||Tx('úpravy sa nepodarilo uložiť'))); return; }
    toast(Tx('📤 Odosielam…'));
    const r = await fetch('/api/draft_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,action:'send'})}).then(x=>x.json()).catch(()=>null);
    if(r&&r.ok){ toast(Tx('✓ Odoslané na ${r.to}${1}', {'r.to': r.to, 1: r.attached?Tx(' (${r.attached} príloh)', {'r.attached': r.attached}):''})); setTimeout(()=>location.reload(),900); }
    else toast('⚠️ '+((r&&r.error)||Tx('odoslanie zlyhalo')));
  }
}

function viewList(title, sub, list) {
  return `
    <div class="view-head"><div><h1>${title}</h1><div class="sub">${sub}</div></div></div>${window.Bulk?Bulk.bar(list):''}
    ${list.length? list.map(mailCard).join('') : emptyState(Tx('Nič tu nečaká'),Tx('Všetko vybavené ✦'))}
  `;
}

function fmtDue(d) {
  // 'YYYY-MM-DD' (príp. s časom) → 'D.M.'
  const s = (d || '').slice(0, 10);
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  return m ? `${+m[3]}.${+m[2]}.` : s;
}
function viewTasks() {
  const col = (title, arr) => `
    <div class="task-col">
      <h3>${title} <span class="n">${arr.length}</span></h3>
      ${arr.length ? arr.map(taskCard).join('') : '<div class="task-empty">—</div>'}
    </div>`;
  return `
    <div class="view-head">
      <div><h1>${Tx('Úlohy')}</h1><div class="sub">${Tx('Vlastný modul · AI vytvára úlohy z mailov, navrhuje termín · ✓ označ hotové, klikni názov pre úpravu')}</div></div>
      <div class="right"><button class="btn btn-primary btn-sm" data-act="newtask">${Tx('＋ Nová úloha')}</button></div>
    </div>
    <div id="taskForm"></div>
    <div class="task-cols">
      ${col(Tx('Dnes'), TASKS.today)}
      ${col(Tx('Tento týždeň'), TASKS.week)}
      ${col(Tx('Neskôr'), TASKS.later)}
    </div>`;
}
function taskCard(t) {
  const tags = (t.tags||[]).map(x=>`<span class="tag ${x.c}">${x.t}</span>`).join('');
  let who = '';
  if (t.shared) { const u=USERS[t.shared]; who = `<span class="who-mini"><span class="who-pill" style="background:${u.color}">${u.init}</span>${t.owner==='me'?Tx('pre ')+u.name:Tx('od ')+USERS[t.owner].name}</span>`; }
  const dueChip = t.due ? `<span class="tag due${t.overdue?' overdue':''}">📅 ${esc(fmtDue(t.due))}</span>` : '';
  return `
    <div class="task" data-task="${esc(t.id)}">
      <div class="t-top"><div class="check" data-task-done="${esc(t.id)}" title="${Tx('Označiť ako hotové')}"></div><div class="t-title" data-task-edit="${esc(t.id)}" title="${Tx('Upraviť úlohu')}">${esc(t.title)}</div></div>
      <div class="t-meta">${dueChip}${tags}${who}</div>
    </div>`;
}
function findTask(id){ for(const k of ['today','week','later']){ const t=(TASKS[k]||[]).find(x=>x.id==id); if(t) return t; } return null; }
async function taskAction(payload){
  try { return await fetch('/api/task_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}).then(r=>r.json()); }
  catch(e){ return {ok:false, error:Tx('sieťová chyba')}; }
}
async function taskDone(id){
  const res = await taskAction({type:'done', id});
  if(res && res.ok){ toast(Tx('✓ Hotové'),2); addSaved(2); setTimeout(()=>location.reload(),300); }
  else toast('⚠️ '+((res&&res.error)||Tx('zlyhalo')));
}
function taskFormShow(t){
  const box = document.getElementById('taskForm'); if(!box) return;
  const inp = 'box-sizing:border-box;padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px';
  const id = t ? esc(t.id) : '';
  box.innerHTML = `
    <div class="case-card" style="max-width:560px;margin-bottom:16px" data-taskform-id="${id}">
      <div style="font-weight:700;margin-bottom:8px">${t?Tx('✏️ Upraviť úlohu'):Tx('＋ Nová úloha')}</div>
      <div style="display:grid;gap:8px">
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Názov úlohy')}<input id="tfTitle" value="${t?esc(t.title):''}" style="width:100%;${inp}"></label>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Termín (nepovinný)')}<input id="tfDue" type="date" value="${t&&t.due?esc(t.due.slice(0,10)):''}" style="width:100%;${inp}"></label>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Poznámka')}<input id="tfNotes" value="${t?esc(t.notes||''):''}" style="width:100%;${inp}"></label>
        <div style="display:flex;gap:8px">
          <button class="btn btn-approve" data-act="tasksave">${Tx('✓ Uložiť')}</button>
          <button class="btn btn-ghost" data-act="taskcancel">${Tx('Zrušiť')}</button>
        </div>
      </div>
    </div>`;
  const ti = document.getElementById('tfTitle'); if(ti) ti.focus();
}
async function taskSave(){
  const box = document.getElementById('taskForm'); if(!box) return;
  const card = box.querySelector('[data-taskform-id]');
  const id = card ? card.dataset.taskformId : '';
  const title = (document.getElementById('tfTitle')||{}).value || '';
  const due = (document.getElementById('tfDue')||{}).value || '';
  const notes = (document.getElementById('tfNotes')||{}).value || '';
  if(!title.trim()){ toast(Tx('⚠️ Zadaj názov úlohy')); return; }
  const payload = id ? {type:'update', id, title, due, notes} : {type:'create', title, due, notes};
  const res = await taskAction(payload);
  if(res && res.ok){ toast(id?Tx('✓ Úloha upravená'):Tx('✓ Úloha vytvorená'),2); setTimeout(()=>location.reload(),400); }
  else toast('⚠️ '+((res&&res.error)||Tx('zlyhalo')));
}

let calRef = null;  // {y, m} (m = 0-based) — aktuálne zobrazený mesiac
function calRefInit(){ if(!calRef){ const d=new Date(); calRef={y:d.getFullYear(), m:d.getMonth()}; } return calRef; }
const MONTH_NAMES = [Tx('Január'),Tx('Február'),Tx('Marec'),Tx('Apríl'),Tx('Máj'),Tx('Jún'),Tx('Júl'),'August','September',Tx('Október'),'November','December'];
function _localDay(d){ const p=n=>String(n).padStart(2,'0'); return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())}`; }
/* Dni udalosti v okne od – po (RRRR-MM-DD, vrátane), 24. 11. 2026: viacdňová udalosť je v každom dni, cez ktorý trvá (aj cez hranicu
   týždňa a mesiaca); koniec presne o polnoci patrí ešte predošlému dňu, bez konca = len deň začiatku. */
function calDniUdalosti(ev, od, po){
  const st=String(ev.start||'').slice(0,10), en=String(ev.end||''), den=s=>new Date(+s.slice(0,4), +s.slice(5,7)-1, +s.slice(8,10)), out=[];
  if(!/^\d{4}-\d{2}-\d{2}$/.test(st)) return out;
  let k=st;
  if(/^\d{4}-\d{2}-\d{2}/.test(en) && en.slice(0,10)>st){ k=en.slice(0,10); if(/^(T00:00(:00)?)?$/.test(en.slice(10))){ const x=den(k); x.setDate(x.getDate()-1); k=_localDay(x); } }
  for(let d=den(st<od?od:st); _localDay(d)<=k && _localDay(d)<=po; d.setDate(d.getDate()+1)) out.push(_localDay(d));
  return out;
}

function viewCalendar() {
  const evs = (typeof EVENTS!=='undefined'?EVENTS:[]);
  const ref = calRefInit();
  const byDay = {};
  const startDow = (new Date(ref.y, ref.m, 1).getDay()+6)%7;   // Po=0
  const daysInMonth = new Date(ref.y, ref.m+1, 0).getDate();
  const od = _localDay(new Date(ref.y, ref.m, 1)), po = _localDay(new Date(ref.y, ref.m, daysInMonth));
  evs.forEach(ev=>{ const d0=(ev.start||'').slice(0,10); calDniUdalosti(ev, od, po).forEach(d=>{ (byDay[d]=byDay[d]||[]).push({ev, prvy: d===d0}); }); });
  const todayStr = _localDay(new Date());
  const dow = [Tx('Po'),Tx('Ut'),Tx('St'),Tx('Št'),Tx('Pi'),Tx('So'),Tx('Ne')];
  let cells = dow.map(d=>`<div class="cal-dow">${d}</div>`).join('');
  for(let i=0;i<startDow;i++) cells += `<div class="cal-cell cal-empty"></div>`;
  for(let day=1; day<=daysInMonth; day++){
    const ds = `${ref.y}-${String(ref.m+1).padStart(2,'0')}-${String(day).padStart(2,'0')}`;
    const list = byDay[ds]||[];
    const evHtml = list.map(({ev, prvy})=>`<div class="cal-ev" data-ev-edit="${esc(ev.id)}" title="${esc(ev.summary)}">${prvy ? esc(((ev.start||'').slice(11,16)+' ').trimStart()) : ''}${esc(ev.summary)}</div>`).join('');   // čas začiatku len v prvom dni
    cells += `<div class="cal-cell${ds===todayStr?' cal-today':''}"><div class="cal-num">${day}</div>${evHtml}</div>`;
  }
  return `
    <div class="view-head">
      <div><h1>${Tx('Kalendár')}</h1><div class="sub">${Tx('Vlastné udalosti · klikni udalosť pre úpravu · nezávislé od Google')}</div></div>
      <div class="right">
        <button class="btn btn-ghost btn-sm" data-act="calsync" title="${Tx('Read-only feed pre Google Calendar (Pridať z URL)')}">🔗 Google sync</button>
        <a class="btn btn-ghost btn-sm" href="/calendar.ics" download>⬇ Export .ics</a>
      </div>
    </div>
    <div class="cal-bar">
      <button class="btn btn-ghost btn-sm" data-act="calprev">◀</button>
      <button class="btn btn-ghost btn-sm" data-act="caltoday">${Tx('Dnes')}</button>
      <button class="btn btn-ghost btn-sm" data-act="calnext">▶</button>
      <span class="cal-title">${MONTH_NAMES[ref.m]} ${ref.y}</span>
    </div>
    <div class="cal-grid">${cells}</div>
    <div id="eventForm"></div>
    ${evs.length ? `<div class="cal-list">${evs.map(ev=>`
      <div class="card" data-ev-edit="${esc(ev.id)}" style="cursor:pointer">
        <div class="left"><div class="pin" style="background:var(--brand-2)">📅</div></div>
        <div class="mid">
          <div class="subj">${esc(ev.summary)}</div>
          <div class="snip">${esc(ev.when)}${ev.location?' · '+esc(ev.location):''}</div>
          ${ev.notes?`<div class="verdict"><span class="vchip ai">✦ ${esc(ev.notes)}</span></div>`:''}
        </div>
        <div class="right2"><span class="time">${esc((ev.start||'').slice(0,10))}</span></div>
      </div>`).join('')}</div>` : emptyState(Tx('Žiadne udalosti'),Tx('AI ich navrhne z tvojich mailov — v správe klikni 📅 Udalosť'))}
  `;
}
function findEvent(id){ return (typeof EVENTS!=='undefined'?EVENTS:[]).find(e=>e.id==id)||null; }
async function eventAction(payload){
  try { return await fetch('/api/event_action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}).then(r=>r.json()); }
  catch(e){ return {ok:false, error:Tx('sieťová chyba')}; }
}
function eventFormShow(ev){
  if(!ev) return;
  const box = document.getElementById('eventForm'); if(!box) return;
  const inp = 'box-sizing:border-box;padding:8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px';
  const date = (ev.start||'').slice(0,10), time = (ev.start||'').slice(11,16);
  box.innerHTML = `
    <div class="case-card" style="max-width:560px;margin:12px 0 16px" data-evform-id="${esc(ev.id)}">
      <div style="font-weight:700;margin-bottom:8px">${Tx('✏️ Upraviť udalosť')}</div>
      <div style="display:grid;gap:8px">
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Názov', null, 'ui_posta')}<input id="efSummary" value="${esc(ev.summary)}" style="width:100%;${inp}"></label>
        <div style="display:flex;gap:8px">
          <label style="flex:1;font-size:12px;color:var(--ink-3)">${Tx('Dátum')}<input id="efDate" type="date" value="${esc(date)}" style="width:100%;${inp}"></label>
          <label style="width:120px;font-size:12px;color:var(--ink-3)">${Tx('Čas')}<input id="efTime" type="time" value="${esc(time)}" style="width:100%;${inp}"></label>
        </div>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Miesto')}<input id="efLoc" value="${esc(ev.location||'')}" style="width:100%;${inp}"></label>
        <label style="font-size:12px;color:var(--ink-3)">${Tx('Poznámka')}<input id="efNotes" value="${esc(ev.notes||'')}" style="width:100%;${inp}"></label>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn btn-approve" data-act="evsave">${Tx('✓ Uložiť')}</button>
          <button class="btn btn-ghost" data-act="evdelete">${Tx('🗑️ Zmazať')}</button>
          <button class="btn btn-ghost" data-act="evcancel">${Tx('Zrušiť')}</button>
        </div>
      </div>
    </div>`;
  box.scrollIntoView({behavior:'smooth', block:'nearest'});
}
async function eventSave(){
  const box = document.getElementById('eventForm'); const card = box && box.querySelector('[data-evform-id]'); if(!card) return;
  const id = card.dataset.evformId;
  const summary = (document.getElementById('efSummary')||{}).value || '';
  const date = (document.getElementById('efDate')||{}).value || '';
  const time = (document.getElementById('efTime')||{}).value || '';
  const location = (document.getElementById('efLoc')||{}).value || '';
  const notes = (document.getElementById('efNotes')||{}).value || '';
  if(!summary.trim() || !date){ toast(Tx('⚠️ Vyplň názov a dátum')); return; }
  const ev = findEvent(id);
  let durMin = 60;
  if(ev && ev.start && ev.end){ const dm = Math.round((new Date(ev.end)-new Date(ev.start))/60000); if(dm>0) durMin=dm; }
  const start = `${date}T${time||'09:00'}:00`;
  const e = new Date(new Date(start).getTime()+durMin*60000);
  const p = n=>String(n).padStart(2,'0');
  const endIso = `${e.getFullYear()}-${p(e.getMonth()+1)}-${p(e.getDate())}T${p(e.getHours())}:${p(e.getMinutes())}:00`;
  const res = await eventAction({type:'update', id, summary, start, end:endIso, location, notes});
  if(res && res.ok){ toast(Tx('✓ Udalosť upravená'),2); setTimeout(()=>location.reload(),400); }
  else toast('⚠️ '+((res&&res.error)||Tx('zlyhalo')));
}
async function eventDelete(){
  const box = document.getElementById('eventForm'); const card = box && box.querySelector('[data-evform-id]'); if(!card) return;
  const id = card.dataset.evformId;
  if(!confirm(Tx('Zmazať túto udalosť? (nevratné)'))) return;
  const res = await eventAction({type:'delete', id});
  if(res && res.ok){ toast(Tx('🗑️ Udalosť zmazaná'),2); setTimeout(()=>location.reload(),400); }
  else toast('⚠️ '+((res&&res.error)||Tx('zlyhalo')));
}
async function calSync(){
  const res = await fetch('/api/cal_token',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.json()).catch(()=>null);
  if(!res || !res.ok){ toast('⚠️ '+((res&&res.error)||Tx('zlyhalo'))); return; }
  const url = location.origin + res.url;
  const box = document.getElementById('eventForm');
  if(box) box.innerHTML = `
    <div class="case-card" style="max-width:720px;margin:12px 0 16px">
      <div style="font-weight:700;margin-bottom:6px">${Tx('🔗 Google Calendar sync (read-only, jednosmerne)')}</div>
      <div style="font-size:12px;color:var(--ink-3);margin-bottom:8px">${Tx('V Google Calendar → „Iné kalendáre" → „Pridať z URL" vlož túto adresu. Google ju číta ~6–24 h. Pozor: kto pozná URL, vidí tvoje udalosti — nezdieľaj ju.')}</div>
      <input readonly value="${esc(url)}" style="width:100%;box-sizing:border-box;padding:9px 12px;border:1px solid var(--line);border-radius:10px;font:inherit;font-size:12px">
      <div style="font-size:11px;color:var(--ink-3);margin-top:6px">${Tx('Nový token zneplatní predchádzajúcu URL.')}</div>
    </div>`;
}
