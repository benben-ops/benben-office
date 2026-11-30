/* ============================================================
   Menu Komunikácia v1 (16. 11. 2026, plans/plan-menu-komunikacia-v1-2026-11-16.md) — 💬 Komunikácia (len správca)
   Záložky: Osoby (zoznam + karta osoby) · Profily (len na čítanie) · Poistka (karta firewallu z ui/policy.js) ·
   Štít vstupu (Komunikácia v2 krok 2, 16. 11. 2026: vrstvy ochrany, vždy zakázané, posledné zásahy — GET /api/comm/stit, len na čítanie).
   Čítanie: GET /api/comm/osoby | /api/comm/osoba?id= | /api/comm/profily (src/api/routes_comm.py).
   Zápisy: akcie osoba_set / osoba_opravnenie_set / osoba_kanal_add / osoba_kanal_del cez POST /api/chat/action → /api/chat/confirm
   (src/ai/actions_osoby.py — len správca, audit). Človek v UI nie je oprávneniami osoby obmedzený; obmedzujú AI (firewall).
   Komunikácia v2 krok 3 (16. 11. 2026): karta osoby s účtom má blok „Nástroje AI chatu" — strop určuje správca (akcia osoba_nastroj_set).
   K1 (18. 11. 2026, plans/plan-komunikacia-nadradena-kanalom-v1-2026-11-18.md): keď služba vracia pole nastroje_ai, blok sa volá „Nástroje AI pre túto
   osobu" — strop platí pre osobu vo všetkých cestách (okno aplikácie, automatické odpovede, prieskum na internete); osoba bez účtu má poznámku, že
   nástroje má vypnuté. Bez poľa nastroje_ai (služba pred reštartom) ostáva pôvodný názov a text – vtedy strop platí len pre okno aplikácie.
   Komunikácia v2 krok 4 (16. 11. 2026): tabuľka „Prílohy podľa typu" v karte osoby je v ui/komunikacia_prilohy.js (window.KomPrilohy).
   Komunikácia v2 krok 5 (16. 11. 2026): blok „Čo AI smie pre osobu robiť" v karte (tri stupne, akcia osoba_set {stupen}) + stĺpec „AI smie" v zozname.
   Komunikácia v2 krok 6 (16. 11. 2026): cieľ rozhovoru, oneskorenie, dĺžka kontextu, limit za hodinu a „＋ Nová osoba" sú v ui/komunikacia_osoba.js (window.KomOsoba).
   Komunikácia v2 krok 8 (16. 11. 2026): záložka „📡 Kanály" (boty, Telegram skupiny, členovia, schránky) je v ui/komunikacia_kanaly.js (window.KomKanaly).
   Komunikácia v2 krok 8b (16. 11. 2026): záložka „👥 Skupiny" (vlastné pravidlá skupín, členovia) a riadok „Skupiny osoby" v karte sú v ui/komunikacia_skupiny.js (window.KomSkupiny).
   Komunikácia v2 krok 12a (16. 11. 2026): riadok „Šablóna oprávnení" hore v karte osoby je v ui/komunikacia_osoba.js (KomOsoba.sablona).
   Viac profilov na osobu (18. 11. 2026): riadok „Ďalšie profily" pod „Profil odpovedí" je v ui/komunikacia_osoba.js (KomOsoba.dalsie); zoznam osôb a záložka Profily ich ukazujú.
   Hooky v app.js (2 riadky): Komunikacia.navItem() v renderRail, Komunikacia.view()/mount() v renderCenter.
   Žiadne externé assety (CSP script-src 'self'). Globály z app.js: esc, toast, state, renderRail, renderCenter.
   ============================================================ */
(function(){
  const K = { admin: null, tab: 'osoby', filter: 'vsetci', osoby: [], profily: [], modely: [], sel: null, detail: null, profilyFull: null, stit: null };
  const CARD = 'class="case-card" style="max-width:820px;margin-bottom:16px"';
  const INP = 'box-sizing:border-box;padding:6px 8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px;max-width:100%';
  const HDR = { method: 'POST', headers: { 'Content-Type': 'application/json' } };
  const STAV = { registrovany: Tx('registrovaná osoba'), neregistrovany: Tx('neregistrovaná osoba') };
  const OPR = [   // kľúč, názov, popis, pýtať potvrdenie
    ['prijem', Tx('Príjem správ'), Tx('správy sa ukladajú do prípadu'), false],
    ['odoslanie', Tx('AI smie odpovedať'), Tx('vypnuté = AI tejto osobe nepíše'), true],
    ['media_prijem', Tx('Príjem príloh'), Tx('fotky a dokumenty sa ukladajú'), false],
    ['media_odoslanie', Tx('Posielanie príloh'), Tx('AI smie tejto osobe poslať prílohu (doklad z archívu, prílohu z prijatého mailu, obrázok cez Telegram). Vypnuté = len text a odkazy.'), true],
    ['eskalacia', Tx('Eskalácia správcovi pri neistote'), '', false],
    ['kopia_adminovi', Tx('Kópia každej odpovede správcovi'), '', false],
    ['memo', Tx('Pamäť medzi dňami'), '', false],
    ['digest', Tx('Denný súhrn'), '', false],
  ];
  const NASTR = [   // Komunikácia v2 krok 3: nástroje AI chatu nad správou (kľúč, názov, popis)
    ['read', Tx('Čítať prílohy správy'), Tx('len prílohy tej správy, nad ktorou sa používateľ pýta')],
    ['grep', Tx('Hľadať v prílohách'), ''],
    ['glob', Tx('Vypísať prílohy'), ''],
    ['websearch', Tx('Hľadať na webe'), ''],
    ['webfetch', Tx('Načítať stránku z webu'), ''],
  ];
  const STUP = [   // Komunikácia v2 krok 5: stupeň, názov, skratka do zoznamu a histórie, popis
    [1, Tx('Len rozhovor'), Tx('rozhovor'), Tx('odpovedá podľa profilu a kontextu prípadu; žiadne firemné dáta z modulov, žiadne podklady, žiadne zápisy')],
    [2, Tx('Rozhovor a čítanie'), Tx('čítanie'), Tx('navyše podklady a čísla z modulov pridelených účtu osoby')],
    [3, Tx('Rozhovor, čítanie a zápis'), Tx('zápis'), Tx('navyše na žiadosť osoby založí úlohu, udalosť alebo poznámku k prípadu')],
  ];
  const stupTxt = v => (STUP.find(s => String(s[0]) === String(v)) || [])[2] || (v === '-' ? Tx('predvolené') : v);
  const AKCIA = { osoba_set: Tx('nastavenie'), osoba_opravnenie_set: Tx('oprávnenie'), osoba_kanal_add: Tx('kanál pridaný'), osoba_kanal_del: Tx('kanál odobraný'), osoba_nastroj_set: Tx('nástroj AI'), osoba_priloha_set: Tx('prílohy'), osoba_nova: Tx('nová osoba'), osoba_sablona: Tx('šablóna oprávnení'), hlas_skuska: Tx('skúška hlasu') };
  // texty 16. 11. 2026 (Bohuslav TG): história zmien čitateľne — názvy namiesto technických kľúčov, zapnuté/vypnuté namiesto 1/0
  const POLE = { auto: Tx('Automatické odpovede'), aktivny: Tx('Osoba je aktívna'), charakter: Tx('Profil odpovedí'), model: 'Model', limit_den: Tx('Limit za deň'), meno: Tx('Meno'), poznamka: Tx('Poznámka'), stupen: Tx('Stupeň AI') };
  const KTO = { chat: Tx('správca v aplikácii'), ui: Tx('správca v aplikácii'), claude: Tx('asistent') };
  const PREP = new Set(OPR.map(o => o[0]).concat(['auto', 'aktivny'], NASTR.map(n => n[0])));
  const zmenaTxt = d => String(d || '').replace(/([a-z_]+): (\S+) → (\S+)/g, (m, k, a, b) => {
    const KP = window.KomPrilohy || { nazvy: {}, prep: [] };   // krok 4: názvy zmien príloh podľa typu
    const KO = window.KomOsoba || { nazvy: {}, prazdne: {} };   // krok 6: cieľ rozhovoru, oneskorenie, dĺžka kontextu, limit za hodinu
    const nazov = (OPR.find(o => o[0] === k) || [])[1] || POLE[k] || (NASTR.find(n => n[0] === k) || [])[1] || KP.nazvy[k] || KO.nazvy[k]; if (!nazov) return m;
    const h = v => k === 'stupen' ? stupTxt(v) : (v === '-' && KO.prazdne[k]) ? KO.prazdne[k] : (PREP.has(k) || KP.prep.includes(k)) ? (v === '1' ? Tx('zapnuté') : v === '0' ? Tx('vypnuté') : v) : v;
    return `${nazov}: ${h(a)} → ${h(b.replace(/,$/, ''))}${b.endsWith(',') ? ',' : ''}`;
  });
  const $id = id => document.getElementById(id);
  const get = url => fetch(url).then(async r => { const j = await r.json().catch(() => ({})); j._status = r.status; return j; }).catch(() => null);
  const fmtTs = ts => { try { return new Date(ts * 1000).toLocaleString(I18N.loc, { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }); } catch (e) { return ''; } };
  const pill = (on, a, b) => `<span style="display:inline-block;font-size:12px;font-weight:700;padding:2px 8px;border-radius:999px;${on ? 'background:var(--ai-soft);color:var(--ai)' : 'border:1px solid var(--line);color:var(--ink-3)'}">${on ? a : b}</span>`;

  /* ---------- zápis: návrh akcie → potvrdenie tokenom (rovnaká cesta ako „Povoliť raz" v policy.js) ---------- */
  async function act(name, args, okMsg){
    const r = await fetch('/api/chat/action', Object.assign({ body: JSON.stringify({ name, args }) }, HDR)).then(x => x.json()).catch(() => null);
    if (!(r && r.ok && r.proposal && r.proposal.token)) { toast('⚠️ ' + ((r && r.error) || Tx('zmenu sa nepodarilo pripraviť'))); return false; }
    const c = await fetch('/api/chat/confirm', Object.assign({ body: JSON.stringify({ token: r.proposal.token }) }, HDR)).then(x => x.json()).catch(() => null);
    if (!(c && c.ok)) { toast('⚠️ ' + ((c && c.error) || Tx('zmenu sa nepodarilo uložiť'))); return false; }
    toast(okMsg || Tx('✓ Uložené')); return true;
  }

  /* ---------- menu + rámec ---------- */
  function navItem(){ return K.admin ? { id: 'komunikacia', ic: '💬', label: Tx('Komunikácia'), count: '', title: Tx('Osoby, profily odpovedí a poistka komunikácie (len správca)') } : null; }
  function view(){ return `<div id="komRoot"><div class="view-head"><div><h1>${Tx('💬 Komunikácia')}</h1><div class="sub">${Tx('Načítavam…')}</div></div></div></div>`; }
  function frame(body){
    const tab = (id, label) => `<button class="btn ${K.tab === id ? '' : 'btn-ghost'} btn-sm" data-kom-tab="${id}">${label}</button>`;
    return `<div class="view-head"><div><h1>${Tx('💬 Komunikácia')}</h1><div class="sub">${Tx('Kto smie dostať odpoveď od AI, akým profilom a modelom, s akými oprávneniami. Zmeny tu platia hneď a zapisujú sa do histórie.')}</div></div>
      <div class="right">${tab('osoby', Tx('👤 Osoby'))}${window.KomSkupiny ? tab('skupiny', Tx('👥 Skupiny')) : ''}${tab('profily', Tx('🎭 Profily'))}${tab('poistka', Tx('🛡 Poistka'))}${tab('stit', Tx('🔰 Štít vstupu'))}${window.KomKanaly ? tab('kanaly', Tx('📡 Kanály')) : ''}</div></div>${body}`;
  }
  function render(){
    const root = $id('komRoot'); if (!root) return;
    if (K.admin === false) { root.innerHTML = `<div class="view-head"><div><h1>${Tx('💬 Komunikácia')}</h1><div class="sub">${Tx('Túto časť vidí len správca.')}</div></div></div>`; return; }
    if (K.tab === 'profily') { root.innerHTML = frame(renderProfily()); return; }
    if (K.tab === 'poistka') { root.innerHTML = frame('<div id="commBox"></div>'); if (window.Policy && Policy.loadComm) Policy.loadComm(); return; }
    if (K.tab === 'stit') { root.innerHTML = frame(renderStit()); return; }
    if (K.tab === 'kanaly' && window.KomKanaly) { root.innerHTML = frame(KomKanaly.render()); return; }
    if (K.tab === 'skupiny' && window.KomSkupiny) { root.innerHTML = frame(KomSkupiny.render()); return; }
    root.innerHTML = frame(renderZoznam() + renderKarta());
  }

  /* ---------- Štít vstupu – Antiphishing (Komunikácia v2 krok 2; len na čítanie) ---------- */
  function renderStit(){
    const s = K.stit;
    if (!s) return `<div ${CARD}><div class="c-sub">${Tx('Načítavam štít…')}</div></div>`;
    if (!s.ok) return `<div ${CARD}><div class="c-sub" style="color:var(--p-crit)">${Tx('Stav štítu sa nepodarilo načítať.')}</div></div>`;
    const vrstvy = (s.vrstvy || []).map(v => `<div style="padding:8px 0;border-bottom:1px dashed var(--line)">
        <div>${v.ok ? '✅' : '⚠️'} <b>${esc(v.nazov)}</b> <span style="color:${v.ok ? 'var(--ink-2)' : 'var(--p-crit)'}">· ${esc(v.stav)}</span></div>
        <small style="display:block;color:var(--ink-3)">${esc(v.popis)}${v.polozky ? Tx(' Odobraté: ') + esc(v.polozky.join(', ')) + '.' : ''}${v.nikdy ? Tx(' Nikdy sa nepovolí: ') + esc(v.nikdy.join(', ')) + '.' : ''}</small></div>`).join('');
    const zakazane = (s.zakazane || []).map(z => `<div style="padding:6px 0;border-bottom:1px dashed var(--line)">🚫 <b>${esc(z.nazov)}</b><small style="display:block;color:var(--ink-3)">${esc(z.popis)}</small></div>`).join('');
    const rows = (s.zasahy || []).map(z => `<tr><td style="white-space:nowrap">${fmtTs(z.ts)}</td><td>${esc(z.kanal)}</td><td>${esc(z.pripad)}</td><td>${esc(z.zachytene)}</td><td>${esc(z.vysledok)}</td></tr>`).join('')
      || `<tr><td colspan="5" style="color:var(--ink-3)">${Tx('zatiaľ žiadny zásah')}</td></tr>`;
    return `<div ${CARD}><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><div class="c-title" style="flex:1;min-width:200px">${Tx('🔰 Štít vstupu – Antiphishing')}</div>
        <button class="btn btn-ghost btn-sm" data-kom-stit-reload>${Tx('↻ obnoviť')}</button></div>
      <div class="c-sub" style="margin-bottom:6px">${Tx('Ochrana pred podvrhnutými pokynmi v pošte, Telegrame a chate Správy. Štít nič nemaže ani neblokuje – zaznamená nález a upozornenie pre teba označí značkou ⚠️; zneužitiu bránia vrstvy nižšie.')}</div>${vrstvy}</div>
      <div ${CARD}><div class="c-title" style="margin-bottom:4px">${Tx('🚫 Vždy zakázané')}</div>
      <div class="c-sub" style="margin-bottom:6px">${Tx('Platí pre všetkých okrem správcu a nedá sa prepnúť. Na takúto požiadavku odíde len pevná odpoveď a rozhoduješ ty.')}</div>${zakazane}</div>
      <div ${CARD}><div class="c-title" style="margin-bottom:4px">${Tx('🧾 Posledné zásahy')}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Čas')}</th><th>${Tx('Kanál')}</th><th>${Tx('Prípad / osoba')}</th><th>${Tx('Čo sa zachytilo')}</th><th>${Tx('Čo sa stalo')}</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="c-sub" style="margin-top:8px">${Tx('Text správ sa tu nezobrazuje ani neukladá – len druh nálezu, kanál a prípad.')}</div></div>`;
  }
  async function loadStit(){
    K.stit = null; render();
    K.stit = (await get('/api/comm/stit')) || { ok: false };
    render();
  }

  /* ---------- Osoby: zoznam ---------- */
  function renderZoznam(){
    const all = K.osoby || [];
    const f = { vsetci: () => true, registrovany: o => o.stav === 'registrovany', neregistrovany: o => o.stav === 'neregistrovany' }[K.filter];
    const chip = (id, label, n) => `<button class="btn ${K.filter === id ? '' : 'btn-ghost'} btn-sm" data-kom-filter="${id}">${label} ${n}</button>`;
    const rows = all.filter(f).map(o => `<tr data-kom-osoba="${esc(o.id)}" style="cursor:pointer;${K.sel === o.id ? 'background:var(--surface-2)' : ''}${o.aktivny ? '' : ';opacity:.55'}">
        <td><b style="color:var(--ink)">${esc(o.meno)}</b>${o.spravca ? ` <small style="color:var(--ink-3)">${Tx('· správca')}</small>` : ''}${o.aktivny ? '' : ` <small style="color:var(--p-crit)">${Tx('· neaktívna')}</small>`}
          <small style="display:block;color:var(--ink-3)">${Tx('${esc(STAV[o.stav] || o.stav)} · ${(o.kanaly || []).length} ${1} · moduly ${o.moduly}', {'esc(STAV[o.stav] || o.stav)': esc(STAV[o.stav] || o.stav), '(o.kanaly || []).length': (o.kanaly || []).length, 1: Txn((o.kanaly || []).length, (o.kanaly || []).length === 1 ? 'kanál' : 'kanály'), 'o.moduly': o.moduly})}</small></td>
        <td>${esc(o.profil_nazov || o.profil || '—')}${(o.dalsie_profily || []).length ? `<small style="display:block;color:var(--ink-3)">+ ${esc(o.dalsie_profily.map(p => p.nazov || p.id).join(', '))}</small>` : ''}</td>
        <td>${pill(o.auto, Tx('zapnuté'), Tx('vypnuté'))}${o.auto && !o.odoslanie ? ` <small style="color:var(--p-crit)" title="${Tx('Auto je zapnuté, ale oprávnenie „AI smie odpovedať“ je vypnuté')}">${Tx('⚠︎ bez odoslania')}</small>` : ''}</td>
        <td>${o.stupen == null ? '—' : esc(stupTxt(o.stupen))}</td>
        <td>${esc(o.model || '—')}</td>
        <td style="white-space:nowrap;font-variant-numeric:tabular-nums">${o.auto ? `${o.dnes} / ${o.limit_den}` : '—'}</td>
        <td>${(window.KomPrilohy && KomPrilohy.skratka(o) != null) ? `<small>${esc(KomPrilohy.skratka(o))}</small>` : pill(o.media_odoslanie, Tx('povolené'), Tx('vypnuté'))}</td></tr>`).join('')
      || `<tr><td colspan="7" style="color:var(--ink-3)">${Tx('žiadne osoby')}</td></tr>`;
    return `<div ${CARD}>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">${chip('vsetci', Tx('Všetci'), all.length)}${chip('registrovany', Tx('Registrovaní'), all.filter(o => o.stav === 'registrovany').length)}${chip('neregistrovany', Tx('Neregistrovaní'), all.filter(o => o.stav === 'neregistrovany').length)}
        <button class="btn btn-ghost btn-sm" data-kom-reload style="margin-left:auto">${Tx('↻ obnoviť')}</button></div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Osoba')}</th><th>${Tx('Profil')}</th><th>Auto</th><th>${Tx('AI smie')}</th><th>Model</th><th>${Tx('Dnes / limit')}</th><th>${Tx('Prílohy')}</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="c-sub" style="margin-top:8px">${Tx('Klikni na osobu pre jej kartu. Prístup k modulom sa prideľuje účtu v Nastavenia › Moduly${1}.', {1: window.KomOsoba ? '' : Tx('; novú osobu zatiaľ zakladá asistent na tvoj pokyn')})}</div>
      ${window.KomOsoba ? KomOsoba.nova(K.profily) : ''}
    </div>`;
  }

  /* ---------- Osoby: karta ---------- */
  function renderKarta(){
    const k = K.detail; if (!k || !k.osoba) return '';
    const o = k.osoba, op = o.opravnenia || {}, ch = o.charakter || {};
    const sw = (key, checked, label, sub, extra) => `<label style="display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line);cursor:pointer">
        <span style="min-width:0">${label}${sub ? `<small style="display:block;color:var(--ink-3)">${sub}</small>` : ''}</span>
        <input type="checkbox" ${extra} ${checked ? 'checked' : ''} style="width:18px;height:18px;flex:none"></label>`;
    const profOpts = (K.profily || []).map(p => `<option value="${esc(p.id)}" ${p.id === ch.id ? 'selected' : ''}>${esc(p.nazov)}</option>`).join('') + (ch.id ? '' : `<option value="" selected>${Tx('— bez profilu —')}</option>`);
    const modOpts = [`<option value="">${Tx('model centrály')}</option>`].concat((K.modely || []).map(m => `<option value="${esc(m)}" ${m === o.model ? 'selected' : ''}>${esc(m)}</option>`)).join('');
    const zakaz = op.odoslanie_zakazane_profilom ? `<div class="c-sub" style="color:var(--p-crit);margin-top:6px">${Tx('Profil „${esc(op.odoslanie_zakazane_profilom)}" zakazuje odpovede natvrdo — prepínač „AI smie odpovedať" sa neuplatní.', {'esc(op.odoslanie_zakazane_profilom)': esc(op.odoslanie_zakazane_profilom)})}</div>` : '';
    const kanaly = (o.kanaly || []).map(c => `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;border-bottom:1px dashed var(--line);flex-wrap:wrap">
        <span style="flex:1;min-width:180px">${c.kanal === 'tg' ? '📱 Telegram' : Tx('✉️ e-mail')} <code style="font-size:12px">${esc(c.hodnota)}</code>
          <small style="color:var(--ink-3)"> · ${c.zdroj === 'ucet' ? Tx('zo schránky účtu') : esc(c.zdroj || '')}</small></span>
        ${c.zdroj === 'ucet' ? '' : `<button class="btn btn-ghost btn-sm" data-kom-kanal-del="${esc(c.kanal)}" data-hodnota="${esc(c.hodnota)}">${Tx('Odobrať')}</button>`}</div>`).join('')
      || `<div style="color:var(--ink-3);font-size:13px">${Tx('žiadny kanál')}</div>`;
    const moduly = (o.moduly || []).map(m => `<span style="display:inline-block;font-size:12px;padding:3px 9px;border-radius:6px;border:1px solid var(--line);margin:0 6px 6px 0">${esc((o.moduly_nazvy || {})[m] || m)}</span>`).join('')
      || `<span style="color:var(--ink-3);font-size:13px">${Tx('žiadny modul')}` + (o.stav === 'neregistrovany' ? Tx(' (osoba bez účtu)') : '') + '</span>';
    const pripady = (o.pripady || []).map(c => `<a href="#case/${encodeURIComponent(c)}" style="font-size:13px;margin-right:10px">${esc(c)}</a>`).join('') || `<span style="color:var(--ink-3);font-size:13px">${Tx('žiadny')}</span>`;
    const zmeny = (k.zmeny || []).map(z => `<div style="font-size:12px;color:var(--ink-2);padding:3px 0">${fmtTs(z.ts)} · <b>${esc(KTO[z.actor] || z.actor || '')}</b> · ${esc(AKCIA[z.action] || z.action)} · ${esc(zmenaTxt(z.detail))}</div>`).join('')
      || `<div style="color:var(--ink-3);font-size:13px">${Tx('zatiaľ žiadne zmeny z tejto obrazovky')}</div>`;
    const H = t => `<div style="font-weight:700;margin:16px 0 4px">${t}</div>`;
    const nc = o.nastroje_chatu, ncMa = key => Tx('používateľ má ${1}', {1: (nc.volba || {})[key] ? Tx('zapnuté') : Tx('vypnuté')});
    const na = o.nastroje_ai || null;   // K1: strop nástrojov platí pre osobu vo všetkých cestách (pole vracia len služba po reštarte)
    const naWeb = na ? `<div class="c-sub" id="komNastrojeWeb" style="margin-top:6px">${Tx('Prieskum na internete na žiadosť osoby (e-mailom, cez Telegram aj v Správach): <b>${1}</b>${2}.', {1: na.web ? Tx('povolený', null, 'ui_spravy_komunikacia') : Tx('vypnutý'), 2: na.web ? '' : Tx(' – treba zapnúť „Hľadať na webe" aj „Načítať stránku z webu"; dovtedy ide taká žiadosť správcovi')})}</div>` : '';
    const ncPopis = nc && nc.neobmedzeny ? Tx('Účet správcu nie je obmedzený – nástroje si určuje sám v Nastaveniach.')
      : na ? Tx('Strop nástrojov AI pre túto osobu vo všetkých cestách: okno „Spýtať sa AI" v aplikácii, automatické odpovede e-mailom, cez Telegram a v Správach aj prieskum na internete. V okne aplikácie si ich používateľ zapína sám v Nastaveniach, najviac po tento strop.')
      : Tx('Čo si používateľ smie zapnúť v okne „Spýtať sa AI" nad správou. Zapína si to sám v Nastaveniach, najviac po tento strop.');
    const ncSub = (key, sub) => (sub ? esc(sub) + ' · ' : '') + (na && ['read', 'grep', 'glob'].includes(key) ? Tx('len v okne aplikácie · ') : '') + ncMa(key);
    const nastroje = !nc ? (na ? H(Tx('🧰 Nástroje AI pre túto osobu')) + `<div class="c-sub" id="komNastrojeBezUctu">${Tx('Osoba nemá účet v aplikácii: nástroje AI má vypnuté vo všetkých kanáloch. Prieskum na internete sa pre ňu nerobí – taká žiadosť ide správcovi.')}</div>` : '')
      : H(na ? Tx('🧰 Nástroje AI pre túto osobu') : Tx('🧰 Nástroje AI chatu'))
      + `<div class="c-sub" style="margin-bottom:4px">${ncPopis}</div>`
      + NASTR.map(([key, label, sub]) => sw(key, (nc.strop || {})[key], label, ncSub(key, sub), nc.neobmedzeny ? 'disabled' : `data-kom-nastroj="${key}"`)).join('')
      + naWeb
      + `<div class="c-sub" style="margin-top:6px">${Tx('Príkazový riadok a zápis súborov sa nedá povoliť nikomu.')}</div>`;
    const bezUctu = o.stav !== 'registrovany';
    const stupne = o.stupen == null ? '' : H(Tx('🎚 Čo AI smie pre osobu robiť'))
      + STUP.map(([n, label, , sub]) => { const off = bezUctu && n > 1; return `<label style="display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line);cursor:${off ? 'default' : 'pointer'};${off ? 'opacity:.5' : ''}">
        <span style="min-width:0">${esc(label)}<small style="display:block;color:var(--ink-3)">${esc(sub)}${off ? Tx(' · nedá sa zapnúť: osoba nemá účet v aplikácii') : ''}</small></span>
        <input type="radio" name="komStupen" data-kom-stupen="${n}" ${o.stupen === n ? 'checked' : ''} ${off ? 'disabled' : ''} style="width:18px;height:18px;flex:none"></label>`; }).join('')
      + (o.stupen_predvoleny ? `<div class="c-sub" style="margin-top:6px">${Tx('Teraz platí hodnota predvolená podľa účtu a modulov.')}</div>` : '')
      + `<div class="c-sub" style="margin-top:6px;color:var(--ink-3)">${Tx('Vždy zakázané: inštalácie, spúšťanie príkazov, nové projekty, kód, nastavenia systému, účtovníctvo – pozri Štít vstupu.')}</div>`;
    return `<div ${CARD} id="komKarta">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <div class="c-title" style="flex:1;min-width:200px">👤 ${esc(o.meno)}</div>
        <button class="btn btn-ghost btn-sm" data-kom-close>${Tx('✕ zavrieť')}</button></div>
      <div class="c-sub">${esc(STAV[o.stav] || o.stav)}${o.stav === 'registrovany' ? Tx(' · má účet v aplikácii') : Tx(' · bez účtu (žiadne firemné dáta z modulov)')}</div>
      ${window.KomOsoba && KomOsoba.sablona ? KomOsoba.sablona(o) : ''}
      ${H(Tx('🤖 AI odpovede'))}
      ${sw('auto', o.auto, Tx('Automatické odpovede'), Tx('AI odpovie sama, bez tvojho „ok"; platí pre všetky kanály osoby'), 'data-kom-set="auto"')}
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line);flex-wrap:wrap"><span>${Tx('Profil odpovedí')}<small style="display:block;color:var(--ink-3)">${esc(ch.popis || '')}</small></span>
        <select data-kom-select="charakter" style="${INP}">${profOpts}</select></div>
      ${window.KomOsoba && KomOsoba.dalsie ? KomOsoba.dalsie(o, K.profily) : ''}
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line);flex-wrap:wrap"><span>${Tx('Model<small style="display:block;color:var(--ink-3)">ktorý model píše odpovede tejto osobe</small>')}</span>
        <select data-kom-select="model" style="${INP}">${modOpts}</select></div>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line);flex-wrap:wrap"><span>${Tx('Limit automatických odpovedí za deň<small style="display:block;color:var(--ink-3)">dnes použité ${o.dnes} z ${o.limit_den}${1}; 0 = predvolený limit</small>', {'o.dnes': o.dnes, 'o.limit_den': o.limit_den, 1: o.limit_vlastny == null ? Tx(' (predvolený limit)') : ''})}</span>
        <span style="display:flex;gap:6px"><input id="komLimit" type="number" min="0" max="1000" value="${o.limit_vlastny == null ? 0 : o.limit_vlastny}" style="${INP};width:84px"><button class="btn btn-ghost btn-sm" data-kom-limit>${Tx('Uložiť')}</button></span></div>
      ${sw('aktivny', o.aktivny, Tx('Osoba je aktívna'), Tx('neaktívnej osobe AI nepíše'), 'data-kom-set="aktivny"')}
      ${window.KomOsoba ? KomOsoba.polia(o) : ''}
      ${stupne}
      ${H(Tx('🔐 Oprávnenia'))}
      ${OPR.map(([key, label, sub]) => sw(key, op[key], label, sub, `data-kom-op="${key}"`)).join('')}${zakaz}
      <div class="c-sub" style="margin-top:6px">${Tx('Oprávnenia obmedzujú AI. Správy, ktoré píšeš ručne ty, nimi obmedzené nie sú.')}</div>
      ${window.KomPrilohy ? KomPrilohy.render(o) : ''}
      ${nastroje}
      ${H(Tx('📡 Kanály'))}
      ${kanaly}
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:8px">
        <select id="komKanalTyp" style="${INP}"><option value="email">e-mail</option><option value="tg">Telegram chat_id</option></select>
        <input id="komKanalHodnota" placeholder="${Tx('adresa alebo číslo chatu')}" style="${INP};flex:1;min-width:180px">
        <button class="btn btn-ghost btn-sm" data-kom-kanal-add>${Tx('＋ Pridať kanál')}</button></div>
      ${window.KomSkupiny ? KomSkupiny.osoba(o) : ''}
      ${H(Tx('🧩 Prístup k modulom'))}
      <div>${moduly}</div>
      <div class="c-sub">${Tx('Len na čítanie — mení sa v Nastavenia › Moduly (prideľuje sa účtu).')}</div>
      ${H(Tx('🗂️ Prípady osoby'))}
      <div>${pripady}</div>
      ${H(Tx('🧾 Posledné zmeny'))}
      ${zmeny}
    </div>`;
  }

  /* ---------- Profily (len na čítanie) ---------- */
  function renderProfily(){
    if (!K.profilyFull) return `<div ${CARD}><div class="c-sub">${Tx('Načítavam profily…')}</div></div>`;
    const rows = K.profilyFull.map(p => `<details style="border-top:1px solid var(--line);padding:8px 0">
        <summary style="cursor:pointer"><b>${esc(p.nazov)}</b> <small style="color:var(--ink-3)">${Tx('· ${esc(p.id)} · osoby: ${p.osoby}${1}${2}', {'esc(p.id)': esc(p.id), 'p.osoby': p.osoby, 1: p.osoby_dalsie ? Tx(' · ako ďalší profil: ') + p.osoby_dalsie : '', 2: p.odoslanie_zakazane ? ` · <span style="color:var(--p-crit)">${Tx('bez odpovede', null, 'ui_spravy_komunikacia')}</span>` : ''})}</small>
          <small style="display:block;color:var(--ink-3)">${esc(p.popis || '')}</small></summary>
        <pre style="white-space:pre-wrap;font:inherit;font-size:13px;background:var(--surface-2);padding:10px;border-radius:8px;margin-top:8px;overflow-x:auto">${esc(p.text || p.chyba || Tx('(text profilu chýba)'))}</pre></details>`).join('');
    return `<div ${CARD}><div class="c-title" style="margin-bottom:4px">${Tx('🎭 Profily odpovedí')}</div>
      <div class="c-sub" style="margin-bottom:6px">${Tx('Profil určuje tón a čo AI smie písať. Tu sú len na čítanie; profil osobe priradíš v jej karte.')}</div>${rows}</div>`;
  }

  /* ---------- dáta ---------- */
  async function loadOsoby(){
    const d = await get('/api/comm/osoby');
    if (!d || !d.ok) { if (d && d._status === 403) K.admin = false; else toast(Tx('⚠️ Osoby sa nepodarilo načítať')); render(); return; }
    K.osoby = d.osoby || []; K.profily = d.profily || []; K.modely = d.modely || [];
    render();
  }
  async function loadDetail(id, scroll){
    K.sel = id; K.detail = id ? await get('/api/comm/osoba?id=' + encodeURIComponent(id)) : null;
    if (K.detail && !K.detail.ok) { toast(Tx('⚠️ Kartu osoby sa nepodarilo načítať')); K.detail = null; K.sel = null; }
    render();
    if (scroll) { const el = $id('komKarta'); if (el && el.scrollIntoView) el.scrollIntoView({ block: 'start', behavior: 'smooth' }); }
  }
  async function refresh(){ await loadOsoby(); if (K.sel) await loadDetail(K.sel); }
  async function mount(){
    if (K.admin === null) await whoami();
    render();
    if (K.admin) { await loadOsoby(); if (K.sel) loadDetail(K.sel); if (K.tab === 'stit') loadStit(); if (K.tab === 'kanaly' && window.KomKanaly) KomKanaly.load(); if (K.tab === 'skupiny' && window.KomSkupiny) KomSkupiny.load(); }
  }
  async function whoami(){
    const d = await get('/api/auth/me');
    K.admin = !!(d && d.user && d.user.role === 'admin');
    if (K.admin && typeof renderRail === 'function') { try { renderRail(); } catch (e) {} }   // položka menu sa doplní aj pri najbližšom prekreslení
  }
  function mountSettingsLink(){   // Nastavenia: karta poistky je v menu Komunikácia › Poistka (ui/policy.js volá namiesto loadComm)
    const box = $id('commLinkBox'); if (!box) return;
    box.innerHTML = K.admin ? `<div class="case-card" style="max-width:680px;margin-bottom:16px"><div class="c-title" style="margin-bottom:4px">${Tx('🛡 Komunikácia (firewall)')}</div>
      <div class="c-sub" style="margin-bottom:8px">${Tx('Poistka komunikácie, osoby a ich oprávnenia sú v samostatnom menu.')}</div>
      <button class="btn btn-ghost btn-sm" data-kom-open="poistka">${Tx('Otvoriť Komunikácia › Poistka')}</button> <button class="btn btn-ghost btn-sm" data-kom-open="osoby">${Tx('Osoby')}</button></div>` : '';
  }
  function open(tab){
    K.tab = tab || 'osoby'; state.view = 'komunikacia';
    try { localStorage.setItem('v6.view', state.view); } catch (e) {}
    if (typeof renderRail === 'function') renderRail();
    if (typeof renderCenter === 'function') renderCenter();
  }

  /* ---------- udalosti ---------- */
  document.addEventListener('click', async e => {
    const t = e.target;
    const o = t.closest('[data-kom-open]'); if (o) { open(o.dataset.komOpen); return; }
    if (!t.closest('#komRoot')) return;
    const tab = t.closest('[data-kom-tab]');
    if (tab) { K.tab = tab.dataset.komTab; render(); if (K.tab === 'stit') { loadStit(); return; } if (K.tab === 'kanaly' && window.KomKanaly) { KomKanaly.load(); return; } if (K.tab === 'skupiny' && window.KomSkupiny) { KomSkupiny.load(); return; } if (K.tab === 'profily' && !K.profilyFull) { const d = await get('/api/comm/profily'); K.profilyFull = (d && d.ok && d.profily) || []; render(); } return; }
    const f = t.closest('[data-kom-filter]'); if (f) { K.filter = f.dataset.komFilter; render(); return; }
    if (t.closest('[data-kom-reload]')) { refresh(); return; }
    if (t.closest('[data-kom-stit-reload]')) { loadStit(); return; }
    if (t.closest('[data-kom-close]')) { K.sel = null; K.detail = null; render(); return; }
    if (t.closest('[data-kom-limit]')) {
      const v = parseInt(($id('komLimit') || {}).value || '0', 10);
      if (isNaN(v) || v < 0 || v > 1000) { toast(Tx('⚠️ Limit musí byť 0 až 1000')); return; }
      if (await act('osoba_set', { osoba_id: K.sel, limit_den: v }, Tx('✓ Limit uložený'))) refresh();
      return;
    }
    if (t.closest('[data-kom-kanal-add]')) {
      const kanal = ($id('komKanalTyp') || {}).value || 'email', hodnota = (($id('komKanalHodnota') || {}).value || '').trim();
      if (!hodnota) { toast(Tx('⚠️ Zadaj adresu alebo číslo chatu')); return; }
      if (await act('osoba_kanal_add', { osoba_id: K.sel, kanal, hodnota }, Tx('✓ Kanál pridaný'))) refresh();
      return;
    }
    const kd = t.closest('[data-kom-kanal-del]');
    if (kd) {
      if (!confirm(Tx('Odobrať kanál ${hodnota}? Osoba cezeň prestane byť rozpoznaná.', {hodnota: kd.dataset.hodnota}))) return;
      if (await act('osoba_kanal_del', { osoba_id: K.sel, kanal: kd.dataset.komKanalDel, hodnota: kd.dataset.hodnota }, Tx('✓ Kanál odobraný'))) refresh();
      return;
    }
    const row = t.closest('[data-kom-osoba]'); if (row) { loadDetail(row.dataset.komOsoba, true); return; }
  });
  document.addEventListener('change', async e => {
    const t = e.target; if (!t || !t.dataset || !t.closest || !t.closest('#komKarta') || !K.sel) return;
    const meno = (K.detail && K.detail.osoba && K.detail.osoba.meno) || '';
    if (t.dataset.komSet) {
      const key = t.dataset.komSet, on = !!t.checked;
      const q = key === 'auto' ? (on ? Tx('Zapnúť automatické odpovede pre ${meno}? AI bude odpovedať sama, ty dostaneš súhrn.', {meno: meno}) : Tx('Vypnúť automatické odpovede pre ${meno}?', {meno: meno}))
                               : (on ? Tx('Označiť osobu ${meno} ako aktívnu?', {meno: meno}) : Tx('Označiť osobu ${meno} ako neaktívnu? AI jej prestane písať.', {meno: meno}));
      if (!confirm(q)) { t.checked = !on; return; }
      if (!(await act('osoba_set', { osoba_id: K.sel, [key]: on }))) t.checked = !on;
      refresh(); return;
    }
    if (t.dataset.komOp) {
      const key = t.dataset.komOp, on = !!t.checked, def = OPR.find(x => x[0] === key) || [];
      if (def[3] && !confirm(Tx('${def[1]} — ${1} pre ${meno}?', {'def[1]': def[1], 1: on ? Tx('zapnúť') : Tx('vypnúť'), meno: meno}))) { t.checked = !on; return; }
      if (!(await act('osoba_opravnenie_set', { osoba_id: K.sel, kluc: key, hodnota: on ? '1' : '0' }))) t.checked = !on;
      refresh(); return;
    }
    if (t.dataset.komNastroj) {
      const key = t.dataset.komNastroj, on = !!t.checked, def = NASTR.find(x => x[0] === key) || [];
      const vsade = !!(K.detail && K.detail.osoba && K.detail.osoba.nastroje_ai);   // K1: služba po reštarte – strop platí pre osobu vo všetkých cestách
      const dosah = vsade ? (['websearch', 'webfetch'].includes(key) ? Tx('Platí pre túto osobu vo všetkých kanáloch: v okne aplikácie si nástroj zapne v Nastaveniach; pri oboch nástrojoch webu smie AI na jej žiadosť urobiť prieskum na internete.')
                                                                      : Tx('Používateľ si nástroj bude môcť zapnúť v Nastaveniach (okno „Spýtať sa AI").'))
                          : Tx('Používateľ si nástroj bude môcť zapnúť v Nastaveniach.');
      if (on && !confirm(Tx('${def[1]} — povoliť pre ${meno}? ${dosah}', {'def[1]': def[1], meno: meno, dosah: dosah}))) { t.checked = false; return; }
      if (!(await act('osoba_nastroj_set', { osoba_id: K.sel, nastroj: key, on }))) t.checked = !on;
      refresh(); return;
    }
    if (t.dataset.komStupen) {   // krok 5: zmena stupňa s potvrdením
      const n = parseInt(t.dataset.komStupen, 10), def = STUP.find(s => s[0] === n) || [];
      if (confirm(Tx('Nastaviť pre ${meno} stupeň „${def[1]}"? AI: ${def[3]}.', {meno: meno, 'def[1]': def[1], 'def[3]': def[3]}))) await act('osoba_set', { osoba_id: K.sel, stupen: n }, Tx('✓ Stupeň uložený'));
      refresh(); return;
    }
    if (t.dataset.komSelect) {
      const key = t.dataset.komSelect;
      if (key === 'charakter' && !t.value) return;
      await act('osoba_set', { osoba_id: K.sel, [key]: t.value }, key === 'model' ? Tx('✓ Model uložený') : Tx('✓ Profil uložený'));
      refresh();
    }
  });

  whoami().then(mountSettingsLink);
  window.Komunikacia = { navItem, view, mount, mountSettingsLink, open, act, refresh, render, state: K };
})();
