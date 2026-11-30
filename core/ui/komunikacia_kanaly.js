/* ============================================================
   Komunikácia v2 – krok 8 (16. 11. 2026, plans/plan-komunikacia-v2-krok08-2026-11-16.md) — záložka „📡 Kanály" (len správca)
   (1) karty botov, (2) odkaz na záložku Skupiny (krok 8b: zoznam skupín, ich pravidlá a členovia sú v ui/komunikacia_skupiny.js),
   (3) riadok Schránky. Len čítanie: GET /api/comm/kanaly (src/api/routes_comm.py, src/modules/kanaly.py).
   Vykresľuje ui/komunikacia.js (KomKanaly.render / load); bez tohto súboru sa záložka nezobrazí.
   Žiadne externé assety (CSP script-src 'self'). Globály z app.js: esc, state, renderRail, renderCenter.
   ============================================================ */
(function(){
  const S = { data: null };
  const CARD = 'class="case-card" style="max-width:820px;margin-bottom:16px"';
  const RIADOK = 'display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line);flex-wrap:wrap';
  const STAV = { bezi: ['✅', Tx('beží')], nebezi: ['⛔', Tx('nebeží')], neznamy: ['❔', Tx('stav neznámy')], nedostupny: ['⚠️', Tx('nedostupný')] };
  const UDAJE = [   // kľúč z odpovede, názov na karte bota
    ['meno_bota', Tx('Meno bota v Telegrame')], ['politika', Tx('Súkromné správy')], ['chaty', Tx('Povolené chaty')], ['skupiny', Tx('Skupiny')],
    ['osoby', Tx('Osoby s kanálom Telegram')], ['posledna_prijata', Tx('Posledná prijatá správa')], ['vo_fronte', Tx('Čaká na odoslanie')],
    ['rezim_povoleni', Tx('Predvolený režim povolení')], ['nastroje', Tx('Predvolené nástroje')], ['operatori', Tx('Operátori')],
    ['spojenie', Tx('Spojenie Telegram Business')], ['neznami', Tx('Neznáme chaty')],   // krok 7: kanál osobného bota beží v tejto službe
  ];
  const kv = (k, v) => `<div style="${RIADOK}"><span>${esc(k)}</span><span style="color:var(--ink-2);text-align:right">${v}</span></div>`;
  const cas = v => { const d = new Date(v); return isNaN(d) ? String(v) : d.toLocaleString(I18N.loc, { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }); };
  const Kom = () => window.Komunikacia;
  const rerender = () => { const k = Kom(); if (k && k.render) k.render(); };

  function bot(b){
    const st = STAV[b.stav] || STAV.neznamy;
    const udaje = UDAJE.filter(([k]) => b.udaje && k in b.udaje).map(([k, n]) => {
      const v = b.udaje[k];
      return kv(n, v == null ? `<span style="color:var(--ink-3)">${Tx('nezistené')}</span>` : (k === 'nastroje' && v === '') ? Tx('žiadne') : esc(k === 'posledna_prijata' ? cas(v) : String(v)));
    }).join('');
    return `<div style="padding:10px 0;border-bottom:1px solid var(--line)">
      <div>${st[0]} <b>${esc(b.nazov)}</b> <span style="color:${b.stav === 'bezi' ? 'var(--ink-2)' : 'var(--p-crit)'}">· ${st[1]}${b.dovod ? ' – ' + esc(b.dovod) : ''}</span></div>
      <small style="display:block;color:var(--ink-3)">${Tx('Kde beží: ${esc(b.kde)} · obsluhuje: ${esc(b.obsluhuje)}${1}', {'esc(b.kde)': esc(b.kde), 'esc(b.obsluhuje)': esc(b.obsluhuje), 1: b.model ? ' · model: ' + esc(b.model) : ''})}</small>${udaje}</div>`;
  }

  const attr = v => esc(v || '').replace(/"/g, '&quot;');   // hodnota atribútu: meno z Telegramu je cudzí text
  function neznami(z){   // krok 7: neznáme chaty osobného bota — text správ sa neukladá; osobu zakladá správca
    if (!z || !z.length) return '';
    return `<div ${CARD}><div class="c-title">${Tx('❔ Neznáme Telegram chaty')}</div>
      <div class="c-sub" style="margin-bottom:6px">${Tx('Písali osobnému botovi, ale nepatria žiadnej osobe. Text ich správ sa neukladá a nikto im neodpovedá.')}</div>
      ${z.map(n => `<div style="${RIADOK}"><span><b>${esc(n.meno || Tx('bez mena'))}</b> <span style="color:var(--ink-3)">${esc(n.chat_kratke)}</span>
          <small style="display:block;color:var(--ink-3)">${Tx('správ: ${n.pocet} · posledná ${esc(cas(n.posledna))}', {'n.pocet': n.pocet, 'esc(cas(n.posledna))': esc(cas(n.posledna))})}</small></span>
        <button class="btn btn-ghost btn-sm" data-kan-osoba="${attr(n.chat_id)}" data-meno="${attr(n.meno)}">${Tx('Založiť osobu')}</button></div>`).join('')}</div>`;
  }

  function render(){
    const d = S.data;
    if (!d) return `<div ${CARD}><div class="c-sub">${Tx('Načítavam kanály…')}</div></div>`;
    if (!d.ok) return `<div ${CARD}><div class="c-sub" style="color:var(--p-crit)">${Tx('Kanály sa nepodarilo načítať.')}</div></div>`;
    const sch = d.schranky || { spolu: 0, ucty: [] };
    return `<div ${CARD}><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><div class="c-title" style="flex:1;min-width:200px">${Tx('📡 Boty')}</div>
        <button class="btn btn-ghost btn-sm" data-kan-reload>${Tx('↻ obnoviť')}</button></div>
      <div class="c-sub" style="margin-bottom:6px">${Tx('Kto obsluhuje Telegram. Nastavenia botov sa tu len čítajú.')}</div>${(d.boty || []).map(bot).join('')}</div>
      <div ${CARD}><div style="${RIADOK};border-bottom:0"><span>👥 ${Tx('<b>Telegram skupiny</b> · spolu ${(d.skupiny || []).length}${1} <small style="display:block;color:var(--ink-3)">Pravidlá skupín a ich členovia sú v samostatnej záložke Skupiny.</small>', {'(d.skupiny || []).length': (d.skupiny || []).length, 1: (d.skupiny_dovod ? Tx(' – nedajú sa načítať: ') + esc(d.skupiny_dovod) : '') + '\n         '})}</span>
        <button class="btn btn-ghost btn-sm" data-kom-open="skupiny">${Tx('Otvoriť Skupiny')}</button></div></div>
      ${neznami(d.neznami)}
      <div ${CARD}><div style="${RIADOK};border-bottom:0"><span>✉️ ${Tx('<b>Schránky</b> · spolu ${sch.spolu}', {'sch.spolu': sch.spolu})}
          <small style="display:block;color:var(--ink-3)">${sch.ucty.map(u => `${esc(u.meno)}: ${u.pocet}`).join(' · ') || Tx('žiadna schránka')}</small></span>
        <button class="btn btn-ghost btn-sm" data-kan-nastavenia>${Tx('Otvoriť Nastavenia')}</button></div></div>`;
  }

  async function load(){
    if (!S.data) rerender();
    const d = await fetch('/api/comm/kanaly').then(r => r.json()).catch(() => null);
    S.data = d || { ok: false };
    rerender();
  }
  document.addEventListener('click', async e => {
    const t = e.target; if (!t || !t.closest || !t.closest('#komRoot')) return;
    const k = Kom(); if (!k || k.state.tab !== 'kanaly') return;
    if (t.closest('[data-kan-reload]')) { load(); return; }
    const no = t.closest('[data-kan-osoba]');
    if (no && window.KomOsoba && KomOsoba.predvypln) {   // krok 7: formulár „Nová osoba" predvyplnený menom a číslom chatu
      KomOsoba.predvypln({ meno: no.dataset.meno, hodnota: no.dataset.kanOsoba });
      k.state.tab = 'osoby'; if (k.render) k.render(); if (k.refresh) k.refresh();
      return;
    }
    if (t.closest('[data-kan-nastavenia]')) {
      state.view = 'settings'; try { localStorage.setItem('v6.view', state.view); } catch (err) {}
      if (typeof renderRail === 'function') renderRail(); if (typeof renderCenter === 'function') renderCenter();
      return;
    }
  });

  window.KomKanaly = { render, load, state: S };
})();
