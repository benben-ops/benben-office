/* ui/bulk_tasks.js — F2 (5. 11. 2026, plán ux-audit §4 „Úlohy" + §6): záložka „Hotové (N)", checkbox + hromadne
   Hotovo / Znovu otvoriť / Posunúť termín +7 d / Zmazať (potvrdenie v stránke), filter „🤖 AI-auto", odkaz na mail
   (linked_email_id → modal openMail). app.js: 1 hook v renderCenter (TasksX.mount). Server: GET /api/tasks,
   POST /api/task_action {type:'bulk', op, ids}. Globály z app.js: $, esc, toast, openMail, taskCard, fmtDue, TASKS. */
(function(){
  const S = { tab:'open', ai:false, ids:new Set(), data:null, pending:null };
  const post = (path, body) => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body||{})}).then(r=>r.json()).catch(()=>null);
  const OPS = { done:Tx('✓ Hotovo'), reopen:Tx('↩ Znovu otvoriť'), postpone:Tx('📅 +7 dní'), delete:Tx('🗑️ Zmazať') };
  const CONFIRM = { delete: n => Tx('Zmazať ${n} úloh? (nevratné)', {n: n}) };

  function bar(){
    const n = S.ids.size, d = S.data || { counts:{open:0, done:0, ai_auto:0} };
    const visible = visibleIds(), all = visible.length && visible.every(id => S.ids.has(id));
    const ops = S.tab==='done' ? ['reopen','delete'] : ['done','postpone','delete'];
    const pend = S.pending ? `<div class="bulk-confirm"><span>${esc(CONFIRM[S.pending.op](S.pending.ids.length))}</span><button class="btn btn-approve btn-sm" data-tx-yes>${Tx('Áno')}</button><button class="btn btn-ghost btn-sm" data-tx-no>${Tx('Nie')}</button></div>` : '';
    return `<div class="bulk-bar" id="tasksBar">
      <span class="msg2-seg" title="${Tx('Otvorené / hotové úlohy')}"><button data-tx-tab="open" class="${S.tab==='open'?'on':''}">${Tx('Otvorené (${d.counts.open})', {'d.counts.open': d.counts.open})}</button><button data-tx-tab="done" class="${S.tab==='done'?'on':''}">${Tx('Hotové (${d.counts.done})', {'d.counts.done': d.counts.done})}</button></span>
      <button class="btn btn-ghost btn-sm ${S.ai?'on':''}" data-tx-ai title="${Tx('Len Claudove úlohy s predponou 🤖 AI-auto')}" style="${S.ai?'border-color:var(--ink);font-weight:800':''}">🤖 AI-auto (${d.counts.ai_auto})</button>
      <label class="bulk-all"><input type="checkbox" data-tx-all ${all?'checked':''}> ${all?Tx('Zrušiť výber'):Tx('Vybrať všetky (${visible.length})', {'visible.length': visible.length})}</label>
      <span class="bulk-n ${n?'on':''}">${Tx('Vybrané (${n})', {n: n})}</span>
      <span class="bulk-acts">${ops.map(o => `<button class="btn btn-ghost btn-sm" data-tx-op="${o}" ${n?'':'disabled'}>${OPS[o]}</button>`).join('')}</span>${pend}
    </div>`;
  }
  function cb(id){ return `<label class="bsel" title="${Tx('Vybrať úlohu')}"><input type="checkbox" data-tx-sel="${esc(id)}" ${S.ids.has(String(id))?'checked':''}></label>`; }
  function doneCard(t){
    return `<div class="task" data-task="${esc(t.id)}" style="opacity:.75">
      <div class="t-top">${cb(t.id)}<div class="t-title" style="text-decoration:line-through">${esc(t.title)}</div></div>
      <div class="t-meta">${t.due?`<span class="tag due">📅 ${esc(fmtDue(t.due))}</span>`:''}${t.ai_auto?'<span class="tag ai">🤖 AI-auto</span>':''}${t.source==='ai'?`<span class="tag ai">${Tx('AI z mailu')}</span>`:''}
        <span class="tag" title="${Tx('dokončené')}">✓ ${esc((t.updated_at||'').slice(0,10))}</span>${mailLink(t)}
        <button class="btn btn-ghost btn-sm" data-tx-one="reopen" data-id="${esc(t.id)}">${Tx('↩ Znovu otvoriť')}</button></div>
    </div>`;
  }
  function mailLink(t){ return t.email_rowid ? `<button class="btn btn-ghost btn-sm" data-tx-mail="${t.email_rowid}" title="${Tx('Otvoriť pôvodný mail')}">${Tx('✉️ mail')}</button>` : ''; }
  function visibleIds(){
    return Array.from(document.querySelectorAll('#center .task[data-task]')).filter(el => !el.hidden).map(el => String(el.dataset.task));
  }
  function decorate(){
    const byId = {}; ((S.data && S.data.open) || []).forEach(t => byId[t.id] = t);
    document.querySelectorAll('#center .task-cols .task[data-task]').forEach(el => {
      const id = String(el.dataset.task), t = byId[id];
      if (!el.querySelector('[data-tx-sel]')) { const top = el.querySelector('.t-top'); if (top) top.insertAdjacentHTML('afterbegin', cb(id)); }
      if (t && t.email_rowid && !el.querySelector('[data-tx-mail]')) { const meta = el.querySelector('.t-meta'); if (meta) meta.insertAdjacentHTML('beforeend', mailLink(t)); }
      if (t && t.ai_auto && !el.querySelector('.tag.aiauto')) { const meta = el.querySelector('.t-meta'); if (meta) meta.insertAdjacentHTML('afterbegin', '<span class="tag ai aiauto">🤖 AI-auto</span>'); }
      const title = (t && t.title) || (el.querySelector('.t-title')||{}).textContent || '';
      el.hidden = S.ai && !title.startsWith('🤖 AI-auto');
    });
  }
  function render(){
    const cols = document.querySelector('#center .task-cols'); if (!cols) return;
    let b = document.getElementById('tasksBar');
    if (b) b.outerHTML = bar(); else cols.insertAdjacentHTML('beforebegin', bar());
    let doneBox = document.getElementById('tasksDone');
    if (S.tab==='done') {
      const list = (S.data && S.data.done) || [];
      const html = `<div id="tasksDone" class="task-cols" style="grid-template-columns:1fr"><div class="task-col"><h3>${Tx('Hotové')} <span class="n">${list.length}</span></h3>${list.length ? list.filter(t => !S.ai || t.ai_auto).map(doneCard).join('') : `<div class="task-empty">${Tx('žiadne hotové úlohy')}</div>`}</div></div>`;
      if (doneBox) doneBox.outerHTML = html; else cols.insertAdjacentHTML('afterend', html);
      cols.hidden = true;
    } else { if (doneBox) doneBox.remove(); cols.hidden = false; }
    decorate();
    const b2 = document.getElementById('tasksBar'); if (b2) b2.outerHTML = bar();   // počty „vybrať všetky" po filtri
  }
  async function mount(){
    const cols = document.querySelector('#center .task-cols'); if (!cols) return;
    S.ids.clear(); S.pending = null;
    S.data = await fetch('/api/tasks').then(r=>r.json()).catch(()=>null);
    if (!document.querySelector('#center .task-cols')) return;   // user medzitým prepol pohľad
    if (!S.data || !S.data.ok) S.data = null;
    render();
  }
  async function run(op, ids){
    if (!ids.length) return;
    const r = await post('/api/task_action', {type:'bulk', op, ids});
    if (!r || !r.ok) { toast('⚠️ ' + ((r && r.error) || Tx('zlyhalo')), 5); return; }
    S.ids.clear();
    toast(Tx('${OPS[op]}: ${r.affected} úloh — obnovujem', {'OPS[op]': OPS[op], 'r.affected': r.affected}), 3); setTimeout(() => location.reload(), 500);
  }
  document.addEventListener('click', e => {
    const s = e.target.closest('[data-tx-sel]'); if (s) { e.stopPropagation(); const id = String(s.dataset.txSel); if (S.ids.has(id)) S.ids.delete(id); else S.ids.add(id); render(); return; }
    if (e.target.closest('.task .bsel')) { e.stopPropagation(); return; }
    const tab = e.target.closest('[data-tx-tab]'); if (tab) { S.tab = tab.dataset.txTab; S.ids.clear(); render(); return; }
    if (e.target.closest('[data-tx-ai]')) { S.ai = !S.ai; render(); return; }
    const all = e.target.closest('[data-tx-all]'); if (all) { e.stopPropagation(); if (all.checked) visibleIds().forEach(id => S.ids.add(id)); else S.ids.clear(); render(); return; }
    const op = e.target.closest('[data-tx-op]'); if (op) { const o = op.dataset.txOp, ids = Array.from(S.ids); if (!ids.length) return; if (CONFIRM[o]) { S.pending = {op:o, ids}; render(); } else run(o, ids); return; }
    if (e.target.closest('[data-tx-yes]')) { const p = S.pending; S.pending = null; if (p) run(p.op, p.ids); return; }
    if (e.target.closest('[data-tx-no]')) { S.pending = null; render(); return; }
    const one = e.target.closest('[data-tx-one]'); if (one) { e.stopPropagation(); run(one.dataset.txOne, [one.dataset.id]); return; }
    const ml = e.target.closest('[data-tx-mail]'); if (ml) { e.stopPropagation(); if (typeof openMail === 'function') openMail(ml.dataset.txMail); return; }
  }, true);

  window.TasksX = { mount, render, state: S };
  if (typeof state !== 'undefined' && state.view === 'tasks') mount();   // prvé vykreslenie app.js bolo pred načítaním modulu
})();
