/* ============================================================
   V6 F4 — Settings › „API tokeny" (samostatný modul; app.js má len hook Tokens.mount())
   - vytvoriť token (label + scope read|write) → plaintext sa zobrazí RAZ (server drží len SHA-256)
   - zoznam tokenov (id = prefix hashu, scope, vytvorený, naposledy použitý) + odvolať
   - návod na registráciu MCP servera pre Claude Code (scripts/v6_mcp.py)
   Žiadne externé assety (CSP script-src 'self'). Používa globály z app.js: esc, toast.
   ============================================================ */
(function(){
  const INP = 'box-sizing:border-box;padding:7px 9px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px';
  let DATA = null, LAST = null;   // LAST = naposledy vytvorený token (zobrazený raz, do reloadu sekcie)
  const fmt = ts => ts ? new Date(ts*1000).toLocaleString(I18N.loc) : '—';

  async function load(){
    DATA = await fetch('/api/tokens').then(r=>r.json()).catch(()=>null);
    if(DATA && !DATA.ok) DATA = null;
  }

  function render(){
    const box = document.getElementById('tokensBox'); if(!box) return;
    if(!DATA){ box.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px;color:var(--p-crit);font-size:13px">${Tx('⚠️ API tokeny sa nepodarilo načítať')}</div>`; return; }
    const rows = (DATA.items||[]).map(t=>`
      <tr><td><code style="font-size:12px">${esc(t.id)}</code></td><td>${esc(t.label||'')}</td>
        <td>${(t.scopes||[]).map(s=>`<span class="vchip ${s==='write'?'case':'conf'}">${esc(s)}</span>`).join(' ')}</td>
        <td style="white-space:nowrap;color:var(--ink-3);font-size:12px">${fmt(t.created_at)}</td>
        <td style="white-space:nowrap;color:var(--ink-3);font-size:12px">${fmt(t.last_used)}</td>
        <td><button class="btn btn-ghost btn-sm" data-token-revoke="${esc(t.id)}" title="${Tx('Odvolať token (nezvratné)')}">✕</button></td></tr>`).join('')
      || `<tr><td colspan="6" style="color:var(--ink-3)">${Tx('Žiadne aktívne tokeny.')}</td></tr>`;
    const last = LAST ? `
      <div style="margin:10px 0;padding:10px;border:1px dashed var(--line);border-radius:10px;background:var(--bg-2,transparent)">
        <div style="font-size:12px;color:var(--ink-3);margin-bottom:4px">${Tx('Nový token <b>${esc(LAST.label)}</b> (${1}) — <b>zobrazí sa len teraz</b>, skopíruj si ho:', {'esc(LAST.label)': esc(LAST.label), 1: esc((LAST.scopes||[]).join(','))})}</div>
        <code id="tokenPlain" style="display:block;word-break:break-all;font-size:12px;user-select:all">${esc(LAST.token)}</code>
        <div style="font-size:12px;color:var(--ink-3);margin-top:8px">Claude Code (MCP):</div>
        <code style="display:block;word-break:break-all;font-size:11px;user-select:all">claude mcp add -s user emails-v6 -e V6_API_TOKEN=${esc(LAST.token)} -- python3 /&lt;${Tx('cesta-k-projektu')}&gt;/office-core/scripts/v6_mcp.py</code>
      </div>` : '';
    box.innerHTML = `
    <div class="case-card" style="max-width:680px;margin-bottom:16px">
      <div class="c-title" style="margin-bottom:4px">${Tx('🔑 API tokeny (Claude Code MCP / CLI)')}</div>
      <div class="c-sub" style="margin-bottom:10px">${Tx('Bearer token namiesto cookie. <b>read</b> = čítanie (GET + READ nástroje orchestrátora), <b>write</b> = aj návrhy akcií a ich potvrdenie. Server ukladá len SHA-256 hash; token sa zobrazí raz.')}</div>
      ${last}
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>Id</th><th>${Tx('Popis')}</th><th>Scope</th><th>${Tx('Vytvorený')}</th><th>${Tx('Použitý')}</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end;margin-top:10px">
        <label style="flex:1;min-width:180px;font-size:12px;color:var(--ink-3)">${Tx('Popis')}<input id="tokenLabel" placeholder="${Tx('napr. Claude Code na ${stroj}', {stroj: 'office-pc'})}" style="display:block;width:100%;${INP};margin-top:4px"></label>
        <label style="font-size:12px;color:var(--ink-3)">Scope<select id="tokenScope" style="display:block;${INP};margin-top:4px"><option value="read">read</option><option value="write">read + write</option></select></label>
        <button class="btn btn-primary btn-sm" data-token-create style="margin-bottom:1px">${Tx('＋ Vytvoriť token')}</button></div>
    </div>`;
  }

  async function create(){
    const label = (document.getElementById('tokenLabel')||{}).value || '';
    const scope = (document.getElementById('tokenScope')||{}).value || 'read';
    const r = await fetch('/api/tokens',{method:'POST',headers:{'Content-Type':'application/json'},
      body: JSON.stringify({label, scopes: scope==='write'?['read','write']:['read']})}).then(r=>r.json()).catch(()=>({ok:false,error:Tx('sieť')}));
    if(!r.ok){ toast('⚠️ '+(r.error||Tx('token sa nepodarilo vytvoriť'))); return; }
    LAST = r; toast(Tx('✓ Token vytvorený — skopíruj si ho, už sa nezobrazí')); await load(); render();
  }

  async function revoke(id){
    if(!confirm(Tx('Odvolať token ')+id+Tx('? Klienti s týmto tokenom prestanú fungovať.'))) return;
    const r = await fetch('/api/tokens/revoke',{method:'POST',headers:{'Content-Type':'application/json'},body: JSON.stringify({id})}).then(r=>r.json()).catch(()=>({ok:false}));
    toast(r.ok ? Tx('✓ Token odvolaný') : '⚠️ '+(r.error||Tx('nepodarilo sa')));
    if(LAST && LAST.id===id) LAST = null;
    await load(); render();
  }

  async function mount(){
    const box = document.getElementById('tokensBox');
    if(box) box.innerHTML = `<div class="case-card" style="max-width:680px;margin-bottom:16px;color:var(--ink-3);font-size:13px">${Tx('🔑 API tokeny — načítavam…')}</div>`;
    await load(); render();
  }

  document.addEventListener('click', e => {
    if(e.target.closest('[data-token-create]')) { create(); return; }
    const r = e.target.closest('[data-token-revoke]'); if(r){ revoke(r.dataset.tokenRevoke); return; }
  });

  window.Tokens = { mount, load };
})();
