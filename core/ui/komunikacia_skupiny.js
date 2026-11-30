/* ============================================================
   Komunikácia v2 – krok 8b (16. 11. 2026, plans/plan-komunikacia-v2-krok08b-2026-11-16.md) — záložka „👥 Skupiny" (len správca)
   Skupina má vlastné pravidlá podobné karte osoby; platia pre všetkých členov rovnako, bez ohľadu na ich účet a rolu (výnimkou je správca).
   (1) zoznam skupín, (2) karta skupiny: AI odpovede, čo AI smie v skupine, oprávnenia, prílohy podľa typu, súkromné chaty členov,
   členovia (so stavom registrovaný / neregistrovaný), nastavenia bota (len na čítanie – menia sa v TG bot paneli).
   Čítanie: GET /api/comm/skupiny (src/api/routes_comm.py, src/modules/skupiny.py). Zápis: akcie skupina_set / skupina_priloha_set /
   skupina_clen_add / skupina_clen_del cez Komunikacia.act (návrh → potvrdenie tokenom; src/ai/actions_kanaly.py — len správca, audit).
   Vykresľuje ui/komunikacia.js (KomSkupiny.render / load / osoba); bez tohto súboru sa záložka nezobrazí.
   Žiadne externé assety (CSP script-src 'self'). Globály z app.js: esc, toast.
   ============================================================ */
(function(){
  const S = { data: null, sel: null };
  const CARD = 'class="case-card" style="max-width:820px;margin-bottom:16px"';
  const INP = 'box-sizing:border-box;padding:6px 8px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:13px;max-width:100%';
  const RIADOK = 'display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line);flex-wrap:wrap';
  const ZASADA = Tx('Pravidlá skupiny platia pre všetkých členov rovnako, bez ohľadu na ich účet a rolu. Výnimkou je správca.');
  const PREPOJENIE = Tx('Bot skupín dodržiava: povolenie skupiny, limity, prílohy podľa typu. Zatiaľ informatívne: profil, model, stupeň, cieľ, oneskorenie, dĺžka kontextu (určuje bot v TG bot paneli). Bez kontroly ostáva: privítanie nového člena, žiadosti o vstup, pripomienky kvízu a príkazy operátorov.');   // krok 10b (16. 11. 2026)
  const INFO = Tx(' · zatiaľ informatívne');   // pole sa ukladá, bot ho zatiaľ neuplatňuje
  const STAV = { registrovany: Tx('registrovaná osoba'), neregistrovany: Tx('neregistrovaná osoba') };
  const STUP = [   // stupeň, názov, skratka do zoznamu, popis
    [1, Tx('Len rozhovor'), Tx('rozhovor'), Tx('odpovedá podľa profilu skupiny; žiadne firemné dáta, žiadne podklady, žiadne zápisy')],
    [2, Tx('Rozhovor a čítanie'), Tx('čítanie'), Tx('navyše smie čítať len to, čo skupina výslovne dovoľuje')],
    [3, Tx('Rozhovor, čítanie a zápis'), Tx('zápis'), Tx('navyše smie zapisovať len to, čo skupina výslovne dovoľuje')],
  ];
  const OPR = [   // kľúč, názov, popis, pýtať potvrdenie
    ['prijem', Tx('Príjem správ'), Tx('správy zo skupiny sa spracujú'), false],
    ['odoslanie', Tx('AI smie odpovedať'), Tx('vypnuté = AI v skupine nepíše'), true],
    ['media_prijem', Tx('Príjem príloh'), Tx('AI smie dostať prílohy, ktoré členovia pošlú do skupiny'), false],
    ['media_odoslanie', Tx('Posielanie príloh'), Tx('AI smie do skupiny poslať prílohu; ktoré typy, určuje tabuľka nižšie'), true],
  ];
  const TYPY = [['obrazok', Tx('Obrázky')], ['dokument', Tx('Dokumenty')], ['video', 'Video'], ['zvuk', Tx('Zvuk')], ['ostatne', Tx('Ostatné')]];
  const CISLA = [   // kľúč, názov, popis, najmenej, najviac
    ['limit_den', Tx('Limit odpovedí za deň'), Tx('prázdne = bez limitu'), 0, 1000],
    ['limit_hod', Tx('Limit odpovedí za hodinu'), Tx('prázdne = bez limitu'), 0, 100],
    ['oneskorenie_s', Tx('Oneskorenie odpovede (sekundy)'), Tx('o koľko neskôr AI odpovie'), 0, 3600],
    ['kontext_n', Tx('Dĺžka kontextu (počet výmen)'), Tx('koľko posledných výmen rozhovoru AI dostane ako podklad'), 1, 50],
  ];
  const H = t => `<div style="font-weight:700;margin:16px 0 4px">${t}</div>`;
  const kv = (k, v) => `<div style="${RIADOK}"><span>${esc(k)}</span><span style="color:var(--ink-2);text-align:right">${v}</span></div>`;
  const nic = '<span style="color:var(--ink-3)">—</span>';
  const txt = v => (v == null || v === '') ? nic : esc(String(v));
  const sw = (checked, label, sub, extra) => `<label style="${RIADOK};cursor:pointer;flex-wrap:nowrap"><span style="min-width:0">${label}${sub ? `<small style="display:block;color:var(--ink-3)">${sub}</small>` : ''}</span>
      <input type="checkbox" ${extra} ${checked ? 'checked' : ''} style="width:18px;height:18px;flex:none"></label>`;
  const Kom = () => window.Komunikacia;
  const skupina = () => ((S.data && S.data.skupiny) || []).find(s => s.chat_id === S.sel) || null;
  const rerender = () => { const k = Kom(); if (k && k.render) k.render(); };
  const val = id => ((document.getElementById(id) || {}).value || '').trim();

  function tabulka(d){
    const rows = (d.skupiny || []).map(s => { const p = s.pravidla; return `<tr data-sk-skupina="${esc(s.chat_id)}" style="cursor:pointer;${S.sel === s.chat_id ? 'background:var(--surface-2)' : ''}">
        <td><b style="color:var(--ink)">${esc(s.nazov || Tx('(bez názvu)'))}</b><small style="display:block;color:var(--ink-3)">chat ${esc(s.chat_kratke)}</small></td>
        <td>${esc(s.bot)}</td><td>${p.profil ? esc(p.profil.nazov) : nic}</td><td>${esc((STUP.find(x => x[0] === p.stupen) || [])[2] || '')}</td>
        <td style="font-variant-numeric:tabular-nums">${(s.clenovia || []).length}</td>
        <td>${p.povolene ? Tx('áno') : `<span style="color:var(--p-crit)">${Tx('nie')}</span>`}</td></tr>`; }).join('')
      || `<tr><td colspan="6" style="color:var(--ink-3)">${d.skupiny_dovod ? Tx('Skupiny sa nedajú načítať – ') + esc(d.skupiny_dovod) : Tx('žiadna skupina')}</td></tr>`;
    return `<div ${CARD}><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><div class="c-title" style="flex:1;min-width:200px">${Tx('👥 Skupiny')}</div>
        <button class="btn btn-ghost btn-sm" data-sk-reload>${Tx('↻ obnoviť')}</button></div>
      <div class="c-sub" style="margin-bottom:4px">${ZASADA}</div><div class="c-sub" style="margin-bottom:6px;color:var(--p-crit)">${PREPOJENIE}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Skupina')}</th><th>Bot</th><th>${Tx('Profil')}</th><th>${Tx('AI smie')}</th><th>${Tx('Členovia')}</th><th>${Tx('Povolená')}</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="c-sub" style="margin-top:8px">${Tx('Klikni na skupinu pre jej kartu. Zoznam skupín je z nastavení bota; tá istá osoba môže byť členom skupiny a zároveň mať vlastnú kartu v Osobách – v skupine platia pravidlá skupiny.')}</div></div>`;
  }

  function prilohy(p){
    const op = p.opravnenia, siva = on => on ? '' : 'opacity:.45;';
    const rows = TYPY.map(([k, n]) => { const v = p.prilohy.von[k] || {}, d = p.prilohy.dnu[k] || {}; return `<tr><td><b>${n}</b></td>
        <td style="white-space:nowrap;${siva(op.media_odoslanie)}"><input type="checkbox" data-sk-pril="${k}" data-smer="von" ${v.povolene ? 'checked' : ''} style="width:18px;height:18px;vertical-align:middle">
          <span style="margin-left:8px;color:var(--ink-3);font-size:12px">${Tx('najviac')}</span> <input type="number" min="1" max="100" value="${esc(String(v.max_mb == null ? '' : v.max_mb))}" data-sk-pril-mb="${k}" style="${INP};width:64px" title="${Tx('Najväčšia veľkosť jednej prílohy v MB')}"> <span style="color:var(--ink-3);font-size:12px">MB</span></td>
        <td style="${siva(op.media_prijem)}"><input type="checkbox" data-sk-pril="${k}" data-smer="dnu" ${d.povolene ? 'checked' : ''} style="width:18px;height:18px"></td></tr>`; }).join('');
    return H(Tx('📎 Prílohy podľa typu')) + `<div class="c-sub" style="margin-bottom:4px">${Tx('Podrobnosť pod prepínačmi „Posielanie príloh" a „Príjem príloh". Platí pre každého člena skupiny rovnako.')}</div>
      <div style="overflow-x:auto"><table class="pol-table"><thead><tr><th>${Tx('Typ')}</th><th>${Tx('AI smie poslať do skupiny')}</th><th>${Tx('Členovia smú poslať nám')}</th></tr></thead><tbody>${rows}</tbody></table></div>`
      + (op.media_odoslanie ? '' : `<div class="c-sub" style="color:var(--p-crit)">${Tx('„Posielanie príloh" je vypnuté – AI do skupiny nepošle žiadnu prílohu; stĺpec „AI smie poslať" sa uplatní až po zapnutí.')}</div>`)
      + (op.media_prijem ? '' : `<div class="c-sub" style="color:var(--p-crit)">${Tx('„Príjem príloh" je vypnutý – stĺpec „Členovia smú poslať nám" sa uplatní až po zapnutí.')}</div>`);
  }

  function detail(s, d){
    if (!s) return '';
    const p = s.pravidla, op = p.opravnenia, pid = (p.profil || {}).id || '';
    const profOpts = `<option value="" ${pid ? '' : 'selected'}>${Tx('— bez profilu —')}</option>` + (d.profily || []).map(x => `<option value="${esc(x.id)}" ${x.id === pid ? 'selected' : ''}>${esc(x.nazov)}</option>`).join('');
    const modOpts = `<option value="">${Tx('model bota')}</option>` + (d.modely || []).map(m => `<option value="${esc(m)}" ${m === p.model ? 'selected' : ''}>${esc(m)}</option>`).join('');
    const cisla = CISLA.map(([k, n, sub, lo, hi]) => `<div style="${RIADOK}"><span>${esc(n)}<small style="display:block;color:var(--ink-3)">${esc(sub)}${p[k] == null && !k.startsWith('limit') ? Tx(' · zatiaľ nezadané') : ''}${k.startsWith('limit') ? '' : INFO}</small></span>
        <span style="display:flex;gap:6px"><input type="number" min="${lo}" max="${hi}" value="${p[k] == null || (k.startsWith('limit') && !p[k]) ? '' : p[k]}" ${k.startsWith('limit') ? `placeholder="${Tx('bez limitu')}"` : ''} data-sk-cislo-inp="${k}" style="${INP};width:104px"><button class="btn btn-ghost btn-sm" data-sk-cislo="${k}">${Tx('Uložiť')}</button></span></div>`).join('');
    const stupne = STUP.map(([n, label, , sub]) => `<label style="${RIADOK};cursor:pointer;flex-wrap:nowrap"><span style="min-width:0">${esc(label)}<small style="display:block;color:var(--ink-3)">${esc(sub)}</small></span>
        <input type="radio" name="skStupen" data-sk-stupen="${n}" ${p.stupen === n ? 'checked' : ''} style="width:18px;height:18px;flex:none"></label>`).join('');
    const osoby = ((Kom() && Kom().state.osoby) || []).filter(o => !(s.clenovia || []).some(c => c.osoba_id === o.id));
    const clenovia = (s.clenovia || []).map(c => `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;border-bottom:1px dashed var(--line);flex-wrap:wrap">
        <span style="flex:1;min-width:180px"><a href="#" data-sk-osoba="${esc(c.osoba_id)}" title="${Tx('Otvoriť kartu osoby')}">${esc(c.meno)}</a>
          <small style="color:var(--ink-3)"> · ${esc(STAV[c.stav] || Tx('osoba už neexistuje'))}${c.rola ? ' · ' + esc(c.rola) : ''}${c.poznamka ? ' · ' + esc(c.poznamka) : ''}</small></span>
        <button class="btn btn-ghost btn-sm" data-sk-clen-del="${esc(c.osoba_id)}" data-meno="${esc(c.meno)}">${Tx('Odobrať')}</button></div>`).join('')
      || `<div style="color:var(--ink-3);font-size:13px">${Tx('k skupine zatiaľ nie je priradená žiadna osoba')}</div>`;
    const botNast = kv(Tx('Číslo chatu'), `<code style="font-size:12px">${esc(s.chat_id)}</code>`) + kv('Bot', esc(s.bot)) + kv(Tx('Osobnosť'), txt(s.osobnost))
      + kv(Tx('Spúšťač'), s.spustac.length ? esc(s.spustac.join(', ')) : Tx('reaguje na každú správu')) + kv(Tx('Režim povolení'), txt(s.rezim_povoleni))
      + kv(Tx('Povolené nástroje'), s.nastroje === '' ? Tx('žiadne') : txt(s.nastroje)) + kv(Tx('Vlastný kontext skupiny'), s.kontext ? Tx('áno') : Tx('nie')) + kv(Tx('Témy'), s.temy ? Tx('zapnuté') : Tx('vypnuté'))
      + kv(Tx('Kvíz'), s.kviz ? `${s.kviz.zapnuty ? Tx('zapnutý') : Tx('vypnutý')}${s.kviz.verzia ? Tx(' · verzia ') + esc(s.kviz.verzia) : ''}${s.kviz.ziadosti ? Tx(' · žiadosti o vstup: ') + esc(String(s.kviz.ziadosti)) : ''}` : Tx('nie je'))
      + kv(Tx('Integrácie'), s.integracie.length ? s.integracie.map(i => `${esc(i.nazov)} (${i.zapnuta ? Tx('zapnutá') : Tx('vypnutá')})`).join(', ') : Tx('žiadne'));
    return `<div ${CARD} id="skDetail">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><div class="c-title" style="flex:1;min-width:200px">👥 ${esc(s.nazov || Tx('(bez názvu)'))}</div>
        <button class="btn btn-ghost btn-sm" data-sk-close>${Tx('✕ zavrieť')}</button></div>
      <div class="c-sub">${ZASADA}</div><div class="c-sub" style="color:var(--p-crit)">${PREPOJENIE}</div>
      ${H(Tx('🤖 AI odpovede'))}
      ${sw(p.povolene, Tx('Skupina je povolená'), Tx('AI smie v skupine odpovedať'), 'data-sk-prep="povolene"')}
      <div style="${RIADOK}"><span>${Tx('Profil odpovedí')}<small style="display:block;color:var(--ink-3)">${esc(p.profil_chyba || (p.profil || {}).popis || Tx('tón a obsah odpovedí v skupine'))}${INFO}</small></span>
        <select data-sk-select="profil" style="${INP}">${profOpts}</select></div>
      <div style="${RIADOK}"><span>${Tx('Model<small style="display:block;color:var(--ink-3)">ktorý model píše odpovede v skupine${INFO}</small>', {INFO: INFO})}</span>
        <select data-sk-select="model" style="${INP}">${modOpts}</select></div>
      ${cisla}
      <div style="padding:8px 0;border-bottom:1px dashed var(--line)"><span>${Tx('Cieľ rozhovoru<small style="display:block;color:var(--ink-3)">k čomu má AI rozhovor v skupine viesť; členom sa neprezrádza · najviac 600 znakov, prázdne = bez cieľa${INFO}</small>', {INFO: INFO})}</span>
        <textarea id="skCiel" rows="3" maxlength="600" style="${INP};width:100%;margin-top:6px;resize:vertical">${esc(p.ciel || '')}</textarea>
        <div style="text-align:right;margin-top:6px"><button class="btn btn-ghost btn-sm" data-sk-ciel>${Tx('Uložiť cieľ')}</button></div></div>
      ${H(Tx('🎚 Čo AI smie v skupine'))}
      <div class="c-sub" style="margin-bottom:4px">${Tx('Moduly a oprávnenia členov sa v skupine neuplatňujú – platí len to, čo povoľuje skupina. Stupeň${INFO}.', {INFO: INFO})}</div>${stupne}
      <div class="c-sub" style="margin-top:6px;color:var(--ink-3)">${Tx('Vždy zakázané: inštalácie, spúšťanie príkazov, nové projekty, kód, nastavenia systému, účtovníctvo – pozri Štít vstupu.')}</div>
      ${H(Tx('🔐 Oprávnenia'))}
      ${OPR.map(([k, label, sub]) => sw(op[k], label, sub, `data-sk-prep="${k}"`)).join('')}
      ${p.profil && p.profil.odoslanie_zakazane ? `<div class="c-sub" style="color:var(--p-crit);margin-top:6px">${Tx('Zvolený profil zakazuje odpovede natvrdo — prepínač „AI smie odpovedať" sa neuplatní.')}</div>` : ''}
      ${prilohy(p)}
      ${H(Tx('💬 Súkromné chaty členov s botom skupiny'))}
      ${sw(p.sukromne, Tx('Pravidlá skupiny platia aj v súkromnom chate'), Tx('keď člen skupiny napíše botovi skupiny súkromne, platia pravidlá tejto skupiny; vypnuté = platia nastavenia jeho karty v Osobách'), 'data-sk-prep="sukromne"')}
      ${H(Tx('👤 Členovia'))}<div class="c-sub" style="margin-bottom:4px">${Tx('Osoby, ktoré si k skupine priradíš ty – registrované aj neregistrované; pre všetkých platia rovnaké pravidlá skupiny. Zoznam členov sa z Telegramu nenačítava a priradenie členstvo v skupine nemení.')}</div>
      ${clenovia}
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:8px">
        <select id="skClenOsoba" style="${INP}"><option value="">${Tx('— vyber osobu —')}</option>${osoby.map(o => `<option value="${esc(o.id)}">${esc(o.meno)}</option>`).join('')}</select>
        <input id="skClenRola" placeholder="${Tx('rola v skupine (voliteľné)')}" maxlength="80" style="${INP};flex:1;min-width:160px">
        <button class="btn btn-ghost btn-sm" data-sk-clen-add>${Tx('＋ Priradiť osobu')}</button></div>
      ${H(Tx('📝 Poznámka'))}
      <textarea id="skPoznamka" rows="2" maxlength="300" style="${INP};width:100%;resize:vertical">${esc(p.poznamka || '')}</textarea>
      <div style="text-align:right;margin-top:6px"><button class="btn btn-ghost btn-sm" data-sk-poznamka>${Tx('Uložiť poznámku')}</button></div>
      ${H(Tx('🤖 Nastavenia bota'))}<div class="c-sub" style="margin-bottom:4px">${Tx('Len na čítanie – mení sa v TG bot paneli.')}</div>${botNast}
    </div>`;
  }

  function render(){
    const d = S.data;
    if (!d) return `<div ${CARD}><div class="c-sub">${Tx('Načítavam skupiny…')}</div></div>`;
    if (!d.ok) return `<div ${CARD}><div class="c-sub" style="color:var(--p-crit)">${Tx('Skupiny sa nepodarilo načítať.')}</div></div>`;
    return tabulka(d) + detail(skupina(), d);
  }

  function osoba(o){   // karta osoby: riadok „Skupiny osoby"; '' = služba údaj nevracia (pred reštartom)
    if (!o || !Array.isArray(o.skupiny)) return '';
    const zoznam = o.skupiny.map(s => `<a href="#" data-sk-open="${esc(s.chat_id)}" style="font-size:13px;margin-right:10px" title="${Tx('Otvoriť kartu skupiny')}">${esc(s.nazov)}</a>${s.rola ? `<small style="color:var(--ink-3);margin-right:10px">· ${esc(s.rola)}</small>` : ''}`).join('')
      || `<span style="color:var(--ink-3);font-size:13px">${Tx('nie je členom žiadnej skupiny')}</span>`;
    return H(Tx('👥 Skupiny osoby')) + `<div>${zoznam}</div><div class="c-sub">${Tx('V skupine platia pravidlá skupiny, nie nastavenia tejto karty.')}</div>`;
  }

  async function load(){
    if (!S.data) rerender();
    const d = await fetch('/api/comm/skupiny').then(r => r.json()).catch(() => null);
    S.data = d || { ok: false };
    if (S.sel && !skupina()) S.sel = null;
    rerender();
  }
  const uloz = async (name, args, msg) => { const k = Kom(); if (k && k.act) await k.act(name, args, msg); await load(); };

  document.addEventListener('click', async e => {
    const t = e.target; if (!t || !t.closest || !t.closest('#komRoot')) return;
    const k = Kom(); if (!k) return;
    const op = t.closest('[data-sk-open]'); if (op) { e.preventDefault(); S.sel = op.dataset.skOpen; k.open('skupiny'); return; }
    if (k.state.tab !== 'skupiny') return;
    if (t.closest('[data-sk-reload]')) { load(); return; }
    if (t.closest('[data-sk-close]')) { S.sel = null; rerender(); return; }
    const os = t.closest('[data-sk-osoba]'); if (os) { e.preventDefault(); k.state.sel = os.dataset.skOsoba; k.open('osoby'); return; }
    const row = t.closest('[data-sk-skupina]');
    if (row) { S.sel = row.dataset.skSkupina; rerender(); const el = document.getElementById('skDetail'); if (el && el.scrollIntoView) el.scrollIntoView({ block: 'start', behavior: 'smooth' }); return; }
    const s = skupina(); if (!s) return;
    const c = t.closest('[data-sk-cislo]');
    if (c) {
      const def = CISLA.find(x => x[0] === c.dataset.skCislo), raw = ((document.querySelector(`[data-sk-cislo-inp="${c.dataset.skCislo}"]`) || {}).value || '').trim(), v = (raw === '' && c.dataset.skCislo.startsWith('limit')) ? 0 : parseInt(raw, 10);   // prázdne pole limitu = bez limitu (Bohuslav TG)
      if (!def || isNaN(v) || v < def[3] || v > def[4]) { toast(Tx('⚠️ Hodnota musí byť ${def ? def[3] : 0} až ${def ? def[4] : 0}', {'def ? def[3] : 0': def ? def[3] : 0, 'def ? def[4] : 0': def ? def[4] : 0})); return; }
      uloz('skupina_set', { chat_id: s.chat_id, [def[0]]: v }, Tx('✓ Uložené')); return;
    }
    if (t.closest('[data-sk-ciel]')) { const ciel = val('skCiel'); uloz('skupina_set', { chat_id: s.chat_id, ciel }, ciel ? Tx('✓ Cieľ uložený') : Tx('✓ Cieľ zrušený')); return; }
    if (t.closest('[data-sk-poznamka]')) { uloz('skupina_set', { chat_id: s.chat_id, poznamka: val('skPoznamka') }, Tx('✓ Poznámka uložená')); return; }
    if (t.closest('[data-sk-clen-add]')) {
      const oid = val('skClenOsoba'), rola = val('skClenRola');
      if (!oid) { toast(Tx('⚠️ Vyber osobu')); return; }
      uloz('skupina_clen_add', Object.assign({ chat_id: s.chat_id, osoba_id: oid }, rola ? { rola } : {}), Tx('✓ Osoba priradená')); return;
    }
    const del = t.closest('[data-sk-clen-del]');
    if (del) {
      if (!confirm(Tx('Zrušiť priradenie osoby ${del.dataset.meno} k skupine ${s.nazov}? Z Telegram skupiny sa tým neodstráni.', {'del.dataset.meno': del.dataset.meno, 's.nazov': s.nazov}))) return;
      uloz('skupina_clen_del', { chat_id: s.chat_id, osoba_id: del.dataset.skClenDel }, Tx('✓ Priradenie zrušené'));
    }
  });
  document.addEventListener('change', e => {
    const t = e.target; if (!t || !t.dataset || !t.closest || !t.closest('#skDetail')) return;
    const s = skupina(); if (!s) return;
    const p = s.pravidla;
    if (t.dataset.skPrep) {
      const key = t.dataset.skPrep, on = !!t.checked, def = OPR.find(x => x[0] === key);
      const q = key === 'povolene' ? Tx('${1} skupinu ${s.nazov}?', {1: on ? Tx('Povoliť') : Tx('Zakázať'), 's.nazov': s.nazov})
        : key === 'sukromne' ? (on ? Tx('Zapnúť pre skupinu ${s.nazov}, aby jej pravidlá platili aj v súkromných chatoch členov s botom skupiny?', {'s.nazov': s.nazov}) : null)
        : (def && def[3]) ? Tx('${def[1]} — ${1} pre skupinu ${s.nazov}? Platí pre všetkých členov.', {'def[1]': def[1], 1: on ? Tx('zapnúť') : Tx('vypnúť'), 's.nazov': s.nazov}) : null;
      if (q && !confirm(q)) { t.checked = !on; return; }
      uloz('skupina_set', { chat_id: s.chat_id, [key]: on }); return;
    }
    if (t.dataset.skSelect) { uloz('skupina_set', { chat_id: s.chat_id, [t.dataset.skSelect]: t.value }, t.dataset.skSelect === 'model' ? Tx('✓ Model uložený') : Tx('✓ Profil uložený')); return; }
    if (t.dataset.skStupen) {
      const n = parseInt(t.dataset.skStupen, 10), def = STUP.find(x => x[0] === n) || [];
      if (confirm(Tx('Nastaviť pre skupinu ${s.nazov} stupeň „${def[1]}"? AI: ${def[3]}. Platí pre všetkých členov.', {'s.nazov': s.nazov, 'def[1]': def[1], 'def[3]': def[3]}))) uloz('skupina_set', { chat_id: s.chat_id, stupen: n }, Tx('✓ Stupeň uložený')); else rerender();
      return;
    }
    if (t.dataset.skPril) {
      const typ = t.dataset.skPril, smer = t.dataset.smer, on = !!t.checked, def = TYPY.find(x => x[0] === typ) || [];
      if (smer === 'von' && on && !confirm(Tx('${def[1]} — povoliť, aby ich AI smela poslať do skupiny ${s.nazov}?', {'def[1]': def[1], 's.nazov': s.nazov}))) { t.checked = false; return; }
      uloz('skupina_priloha_set', { chat_id: s.chat_id, typ, smer, povolene: on }); return;
    }
    if (t.dataset.skPrilMb) {
      const typ = t.dataset.skPrilMb, mb = parseInt(t.value || '', 10);
      if (isNaN(mb) || mb < 1 || mb > 100) { toast(Tx('⚠️ Najväčšia veľkosť musí byť 1 až 100 MB')); rerender(); return; }
      uloz('skupina_priloha_set', { chat_id: s.chat_id, typ, smer: 'von', povolene: !!(p.prilohy.von[typ] || {}).povolene, max_mb: mb }, Tx('✓ Veľkosť uložená'));
    }
  });

  window.KomSkupiny = { render, load, osoba, state: S };
})();
