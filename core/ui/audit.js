/* ui/audit.js — F2 (5. 11. 2026, plán ux-audit §4 „Nastavenia › Audit" + §6, odpoveď Bohuslava Q5 = áno):
   stránka Audit v Nastaveniach — posledných 50 mutácií (kedy, kto, čo, cieľ, n, ok) s tlačidlom „↶ vrátiť" tam,
   kde existuje inverzia (prečítané↔neprečítané, archív/kôš→obnoviť, hotovo↔vrátené, hviezdička). Už vrátené riadky
   ukazujú odkaz na záznam, ktorý ich vrátil. Server: GET /api/audit/recent, POST /api/audit/revert (owner-scoped, 403 cudzie).
   app.js: 2 hooky (viewSettings #auditBox, renderCenter Audit.mount). Globály: $, esc, toast; Bulk.waitRun (ui/bulk.js). */
(function(){
  const post = (path, body) => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body||{})}).then(r=>r.json()).catch(()=>null);
  const fmt = ts => { try { return new Date(ts*1000).toLocaleString(I18N.loc, {day:'2-digit', month:'2-digit', hour:'2-digit', minute:'2-digit'}); } catch(e){ return ''; } };
  const ACTOR = { ui:Tx('ty (web)'), chat:Tx('AI asistent'), telegram:'Telegram', mcp:'MCP', timer:Tx('časovač'), sync:'sync', case:Tx('prípad'), http:'web' };
  let ITEMS = [], BUSY = false;

  function row(it){
    const tgt = it.subject ? `<span title="${esc(it.target||'')}">${esc(it.subject)}</span>` : `<code style="font-size:11px">${esc(String(it.target||'').slice(0,60))}</code>`;
    const btn = it.revertable ? `<button class="btn btn-ghost btn-sm" data-audit-revert="${it.id}" ${BUSY?'disabled':''} title="${Tx('Vykoná inverznú akciu (${1}) a zapíše undo_of=#${it.id}', {1: esc(it.inverse||''), 'it.id': it.id})}">${Tx('↶ vrátiť')}</button>`
              : (it.reverted_by ? `<span class="vchip conf" title="${Tx('vrátené záznamom #${it.reverted_by}', {'it.reverted_by': it.reverted_by})}">${Tx('↶ vrátené')}</span>` : (it.undo_of ? `<span class="vchip conf" title="${Tx('toto je vrátenie záznamu #${it.undo_of}', {'it.undo_of': it.undo_of})}">${Tx('späť za #${it.undo_of}', {'it.undo_of': it.undo_of})}</span>` : ''));
    return `<tr ${it.ok?'':'style="opacity:.6"'}>
      <td style="white-space:nowrap">${fmt(it.ts)}</td><td>${esc(ACTOR[it.actor]||it.actor||'')}</td>
      <td><b>${esc(it.label)}</b>${it.ok?'':` <span class="vchip do" title="${Tx('akcia zlyhala')}">✗</span>`}</td>
      <td style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${tgt}</td>
      <td style="text-align:right">${it.n}${it.affected!=null && it.affected!==it.n ? ` <small title="${Tx('potvrdené / požadované')}">(${it.affected})</small>` : ''}</td>
      <td>${btn}</td></tr>`;
  }
  function render(){
    const box = document.getElementById('auditBox'); if (!box) return;
    box.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🧾 Audit — posledných ${ITEMS.length} zmien', {'ITEMS.length': ITEMS.length})}</div>
      <div class="c-sub" style="margin-bottom:8px">${Tx('Každá zmena schránky, úloh, prípadov a návrhov (jednotlivá aj hromadná). „↶ vrátiť" vykoná inverznú akciu (IMAP-first: prejaví sa až po potvrdení serverom). Hromadné behy sú jeden riadok (n = počet správ).')}
        <button class="btn btn-ghost btn-sm" data-audit-reload style="margin-left:6px">${Tx('↻ obnoviť')}</button></div>
      ${ITEMS.length ? `<div style="overflow:auto"><table class="pol-table" style="width:100%;font-size:12px;border-collapse:collapse">
        <thead><tr><th style="text-align:left">${Tx('Kedy')}</th><th style="text-align:left">${Tx('Kto')}</th><th style="text-align:left">${Tx('Čo')}</th><th style="text-align:left">${Tx('Cieľ')}</th><th style="text-align:right">n</th><th></th></tr></thead>
        <tbody>${ITEMS.map(row).join('')}</tbody></table></div>` : `<div class="task-empty">${Tx('zatiaľ žiadne záznamy')}</div>`}
    </div>`;
  }
  async function load(){
    const r = await fetch('/api/audit/recent?limit=50').then(x=>x.json()).catch(()=>null);
    ITEMS = (r && r.ok && r.items) || [];
    render();
  }
  async function revert(id){
    if (BUSY) return;
    BUSY = true; render();
    const r = await post('/api/audit/revert', {id: Number(id)});
    if (!r || !r.ok) { BUSY = false; toast('⚠️ ' + ((r && r.error) || Tx('vrátenie zlyhalo')), 5); render(); return; }
    if (r.started) { toast(Tx('⏳ Vraciam na pozadí… (IMAP)'), 3); if (window.Bulk && Bulk.waitRun) await Bulk.waitRun(); }
    BUSY = false;
    toast(Tx('↶ Vrátené (#${id}) — ${r.label||r.action}: ${r.affected!=null ? r.affected : r.n}', {id: id, 'r.label||r.action': r.label||r.action, 'r.affected!=null ? r.affected : r.n': r.affected!=null ? r.affected : r.n}), 4);
    await load();
    if (window.Bulk && typeof renderRail === 'function') { try { renderRail(); } catch(e){} }   // počty v menu (reload stránky nie je nutný)
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-audit-revert]'); if (b) { e.stopPropagation(); revert(b.dataset.auditRevert); return; }
    if (e.target.closest('[data-audit-reload]')) { e.stopPropagation(); load(); }
  }, true);

  window.Audit = { mount: load, load, render };
  if (typeof state !== 'undefined' && state.view === 'settings' && document.getElementById('auditBox')) load();
})();
