/* ui/mcp.js — modul 🔌 MCP (26. 11. 2026, krok 1 – skúška).
   - view `mod:mcp` (položku menu dodáva /api/modules z manifestu src/mods/mcp/manifest.py; zapojenie: app_moduly.js viewModule, app.js renderCenter)
   - Zoznam MCP pripojení: názov, na čo slúži, druh, kto ho používa, stav (pripojené v centrále / nepripojené / plánované / mimo registra).
   - Len na čítanie, len pre správcu. Služba: POST /api/mod/mcp/prehlad (src/modules/mcp_prehlad.py).
   Bez knižníc a bez globálov z app.js. */
window.Mcp = (function(){
  const P = { d: null, chyba: '' };
  const e2 = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const root = () => document.getElementById('mcpRoot');
  const TON = { ok: 'ok', pozor: 'pozor', neviem: 'neviem' };

  async function nacitaj(){
    let r;
    try {
      const o = await fetch('/api/mod/mcp/prehlad', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      r = (await o.json().catch(() => null)) || { ok: false, error: 'HTTP ' + o.status };
    } catch (_) { r = { ok: false, error: Tx('sieťová chyba') }; }
    if (r.ok) { P.d = r; P.chyba = ''; } else { P.d = null; P.chyba = r.error || Tx('prehľad pripojení sa nepodarilo načítať'); }
    kresli();
  }
  function riadok(p){
    return `<div class="prj-row mcp-row">
      <span class="prj-tx"><b><span class="prj-dot ${TON[p.ton] || 'neviem'}"></span>${e2(p.nazov)}</b>${p.ucel ? `<small class="prj-popis">${e2(p.ucel)}</small>` : ''}
        <small class="prj-kluc">${e2(p.druh_nazov)}${p.pouziva ? ' · ' + Tx('používa: ${e2(p.pouziva)}', {'e2(p.pouziva)': e2(p.pouziva)}) : ''}${p.nastrojov != null ? ' · ' + Tx('nástrojov: ${p.nastrojov}', {'p.nastrojov': p.nastrojov}) : ''}</small>
        ${(p.kontroly || []).length ? `<small class="prj-kluc">${p.kontroly.map(k => `${k.ok ? '✓' : '✗'} ${e2(k.nazov)}`).join(' · ')}</small>` : ''}
        ${p.poznamka ? `<small class="prj-kluc">${e2(p.poznamka)}</small>` : ''}</span>
      <span class="prj-meta"><span class="prj-chip mcp-${e2(p.ton)}">${e2(p.stav_nazov)}</span></span>
    </div>`;
  }
  function kresli(){
    const el = root(); if (!el) return;
    if (P.chyba) { el.innerHTML = `<div class="prj-warn">⚠️ ${e2(P.chyba)}</div>`; return; }
    const d = P.d; if (!d) { el.innerHTML = `<div class="muted">${Tx('Načítavam…')}</div>`; return; }
    const pocty = (d.poradie || []).map(f => `<span class="chip">${e2(f.nazov)} ${f.pocet}</span>`).join('');
    const upoz = (d.upozornenia || []).map(u => `<div class="prj-warn">⚠️ ${e2(u)}</div>`).join('');
    const z = d.zdroje || {}, zdroje = [z.register, z.pohlad, z.nastavenie, z.programy].filter(Boolean).map(e2).join('<br>');
    el.innerHTML = `<div class="prj-top"><div class="prj-bar">${pocty}</div>
        <span class="prj-acts"><button class="btn btn-ghost btn-sm" data-mcp-act="obnov">${Tx('Načítať znova')}</button></span></div>
      ${upoz}
      ${(d.polozky || []).length ? d.polozky.map(riadok).join('') : `<div class="prj-empty">${Tx('V registri nie je žiadne MCP pripojenie.')}</div>`}
      ${zdroje ? `<div class="prj-zdroj">${zdroje}</div>` : ''}`;
  }
  function view(m){
    return `<div class="view-head"><div><h1>🔌 ${e2((m && m.name) || Tx('MCP'))}</h1>
      <div class="sub">${Tx('Ktoré MCP pripojenia táto inštalácia má a či ich centrála naozaj má k dispozícii.')}</div></div></div><div id="mcpRoot" class="prj"></div>`;
  }
  function mount(){ if (!root()) return; kresli(); nacitaj(); }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-mcp-act]'); if (!b) return;
    if (b.dataset.mcpAct === 'obnov') { P.d = null; kresli(); nacitaj(); }
  });
  return { view, mount };
})();
