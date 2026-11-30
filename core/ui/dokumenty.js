/* ui/dokumenty.js — modul 📎 Dokumenty (18. 11. 2026, plans/plan-modul-dokumenty-implementacia-v1-2026-11-18.md): archív dokladov.
   - view `mod:dokumenty` (položku menu dodáva /api/modules z manifestu src/mods/dokumenty/manifest.py; zapojenie: app_moduly.js viewModule, app.js renderCenter)
   - Zoznam: hľadanie (fulltext), filtre firma / rok / typ / kto vyžiadal / stav; klik na riadok = detail
   - Detail: údaje, súbory (otvoriť / stiahnuť, náhľad textových a CSV súborov), poznámky s históriou; trvalý odkaz /#dok/<id>
   - Zápis (len správca alebo autor dokladu – rozhoduje služba, pole smie_zapisovat): poznámka, úprava údajov, pridanie súboru,
     označenie archivovaný / späť aktívny. Nový doklad smie založiť každý s modulom. Nič sa nemaže.
   Služba: GET /api/dokumenty, /api/dokumenty/facety, /api/dokumenty/<id>, /api/dok/<id>/<n>[?nahlad=1]; POST /api/dokumenty {action};
   PUT /api/dokumenty/upload?id=&filename= (src/api/routes_dokumenty.py). Bez knižníc. Globály z app.js: state, esc, toast, fmtSize, renderRail, renderCenter. */
window.Dokumenty = (function(){
  const D = { q: '', firma: '', rok: '', typ: '', vyziadal: '', stav: 'aktivny', list: null, fac: null, ja: '', chyba: '',
              open: null, det: null, detChyba: '', form: null, nahlad: null, busy: false };
  const POLIA = [['nazov', Tx('Názov *')], ['popis', Tx('Popis')], ['obdobie_od', Tx('Obdobie od')], ['obdobie_do', Tx('Obdobie do')], ['obdobie_text', Tx('Obdobie slovom')],
                 ['vyziadal', Tx('Kto vyžiadal')], ['zdroj', Tx('Zdroj údajov')], ['metoda', Tx('Metóda / postup')], ['mail_ref', Tx('Odkaz na mail')], ['tagy', Tx('Značky')]];
  const STAVY = { aktivny: Tx('aktívne'), archivovany: Tx('archivované'), vsetky: Tx('všetky') };
  const e2 = s => esc(String(s ?? ''));
  const att = s => e2(s).replace(/"/g, '&quot;');   // esc z app.js nerieši úvodzovky → pre atribúty
  const hlas = t => { if (typeof toast === 'function') toast(t, 5); };
  const root = () => document.getElementById('dokRoot');
  const meno = k => (D.fac && D.fac.osoby && D.fac.osoby[k]) || k || '';
  const JSONH = { 'Content-Type': 'application/json' };

  function daj(url){
    return fetch(url).then(async r => { const j = await r.json().catch(() => null); return j || { ok: false, error: 'HTTP ' + r.status }; })
      .catch(() => ({ ok: false, error: Tx('sieťová chyba') }));
  }
  function posli(body){
    return fetch('/api/dokumenty', { method: 'POST', headers: JSONH, body: JSON.stringify(body) })
      .then(async r => { const j = await r.json().catch(() => null); return j || { ok: false, error: 'HTTP ' + r.status }; })
      .catch(() => ({ ok: false, error: Tx('sieťová chyba') }));
  }
  function nahraj(id, file){
    return fetch('/api/dokumenty/upload?id=' + encodeURIComponent(id) + '&filename=' + encodeURIComponent(file.name), { method: 'PUT', body: file })
      .then(async r => { const j = await r.json().catch(() => null); return j || { ok: false, error: 'HTTP ' + r.status }; })
      .catch(() => ({ ok: false, error: Tx('sieťová chyba') }));
  }

  /* ---------- načítanie ---------- */
  async function nacitajFacety(){
    const r = await daj('/api/dokumenty/facety?stav=vsetky');
    if (r.ok) { D.fac = r.facety; D.ja = r.ja || ''; } else D.chyba = r.error || Tx('filtre sa nepodarilo načítať');
  }
  async function nacitajZoznam(){
    const qs = ['q', 'firma', 'rok', 'typ', 'vyziadal', 'stav'].map(k => k + '=' + encodeURIComponent(D[k] || '')).join('&');
    const r = await daj('/api/dokumenty?' + qs);
    if (r.ok) { D.list = r.dokumenty || []; D.chyba = ''; } else { D.list = []; D.chyba = r.error || Tx('zoznam sa nepodarilo načítať'); }
    kresliZoznam();
  }
  async function nacitajDetail(){
    const id = D.open; D.det = null; D.detChyba = ''; D.nahlad = null;
    const r = await daj('/api/dokumenty/' + encodeURIComponent(id));
    if (D.open !== id) return;
    if (r.ok) D.det = r.dokument; else D.detChyba = r.error || Tx('doklad sa nepodarilo načítať');
    kresli();
  }
  function adresa(id){ try { history.replaceState(null, '', id ? '#dok/' + encodeURIComponent(id) : location.pathname + location.search); } catch (e) { /* bez histórie */ } }
  function otvor(id){ D.open = id; D.form = null; adresa(id); kresli(); nacitajDetail(); }
  function zavri(){ D.open = null; D.det = null; D.form = null; D.nahlad = null; adresa(null); kresli(); }

  /* ---------- zoznam ---------- */
  function volby(pole, prazdne, popis){
    const hodnoty = ((D.fac && D.fac[pole]) || []).map(x => `<option value="${att(x.v)}"${String(D[pole]) === String(x.v) ? ' selected' : ''}>${e2(popis(x.v))} (${x.n})</option>`).join('');
    return `<select class="dok-in" data-dok-f="${pole}" title="${att(prazdne)}"><option value="">${e2(prazdne)}</option>${hodnoty}</select>`;
  }
  function riadok(d){
    const obd = d.obdobie_text || [d.obdobie_od, d.obdobie_do].filter(Boolean).join(' – ') || String(d.rok || '');
    return `<button class="dok-row${d.stav === 'archivovany' ? ' arch' : ''}" data-dok-act="otvor" data-id="${att(d.id)}">
      <span class="dok-ic">${e2(d.typ_ikona)}</span>
      <span class="dok-tx"><b>${e2(d.nazov)}</b>
        <small>${e2(d.firma_nazov)} · ${e2(d.typ_nazov)} · ${e2(obd)}${d.vyziadal ? Tx(' · vyžiadal: ') + e2(meno(d.vyziadal)) : ''}</small>
        ${d.posledna_poznamka ? `<small class="dok-pozn">💬 ${e2(String(d.posledna_poznamka).slice(0, 160))}</small>` : ''}</span>
      <span class="dok-meta">${d.stav === 'archivovany' ? `<span class="dok-chip">${Tx('archivovaný')}</span>` : ''}${d.n_suborov ? `<span title="${Tx('počet súborov')}">📎 ${d.n_suborov}</span>` : ''}<span>${e2((d.vytvorene || '').slice(0, 10))}</span></span>
    </button>`;
  }
  function kresliZoznam(){
    const box = document.getElementById('dokList'); if (!box) return;
    if (D.list === null) { box.innerHTML = `<div class="muted">${Tx('Načítavam…')}</div>`; return; }
    if (D.chyba) { box.innerHTML = `<div class="dok-warn">⚠️ ${e2(D.chyba)}</div>`; return; }
    const n = D.list.length, filtrovane = D.q || D.firma || D.rok || D.typ || D.vyziadal;
    if (!n) { box.innerHTML = `<div class="dok-empty">${filtrovane ? Tx('Hľadaniu a filtrom nič nevyhovuje.') : Tx('Archív je zatiaľ prázdny – prvý doklad pridáš tlačidlom „＋ Nový doklad“.')}</div>`; return; }
    box.innerHTML = `<div class="dok-count">${n} ${Txn(n, n === 1 ? 'doklad' : n < 5 ? 'doklady' : 'dokladov')} · ${e2(STAVY[D.stav])}</div>` + D.list.map(riadok).join('');
  }
  function zoznamHTML(){
    const f = D.fac || {};
    return (D.fac && !f.firmy_nastavene ? `<div class="dok-warn">${Tx('⚠️ ${e2(f.firmy_chyba)} Doklady sa dajú prezerať, nový doklad sa bez zoznamu firiem založiť nedá.', {'e2(f.firmy_chyba)': e2(f.firmy_chyba)})}</div>` : '')
      + `<div class="dok-bar">
        <input class="dok-in dok-q" data-dok-q type="search" placeholder="${Tx('Hľadať v názve, popise, značkách, poznámkach…')}" value="${att(D.q)}">
        ${volby('firma', Tx('všetky firmy'), v => (f.firmy || {})[v] || v)}${volby('rok', Tx('všetky roky'), v => v)}
        ${volby('typ', Tx('všetky typy'), v => (f.typy || {})[v] || v)}${volby('vyziadal', Tx('vyžiadal ktokoľvek'), meno)}
        <select class="dok-in" data-dok-f="stav" title="${Tx('stav dokladu')}">${Object.keys(STAVY).map(s => `<option value="${s}"${D.stav === s ? ' selected' : ''}>${STAVY[s]}</option>`).join('')}</select>
      </div><div id="dokList"></div>`;
  }

  /* ---------- detail ---------- */
  function nahladHTML(){
    const n = D.nahlad; if (!n) return '';
    let telo;
    if (n.chyba) telo = `<div class="dok-warn">⚠️ ${e2(n.chyba)}</div>`;
    else if (n.typ === 'tabulka') telo = `<div class="dok-tabwrap"><table class="dok-tab">${(n.riadky || []).map(r => '<tr>' + r.map(c => `<td>${e2(c)}</td>`).join('') + '</tr>').join('')}</table></div>`;
    else if (n.typ === 'text') telo = `<pre class="dok-pre">${e2(n.text)}</pre>`;
    else telo = `<div class="muted">${Tx('Tento typ súboru sa tu nedá zobraziť – otvor ho alebo stiahni.')}</div>`;
    return `<div class="dok-card"><div class="dok-h">${Tx('Náhľad: ${e2(n.nazov)}${1}', {'e2(n.nazov)': e2(n.nazov), 1: n.orezane ? ` <small>${Tx('(zobrazená len časť súboru)')}</small>` : ''})}
      <button class="btn btn-ghost btn-sm" data-dok-act="nahladzavri">${Tx('zavrieť náhľad')}</button></div>${telo}</div>`;
  }
  function detailHTML(){
    const spat = `<button class="btn btn-ghost btn-sm" data-dok-act="spat">${Tx('← späť na zoznam')}</button>`;
    if (D.detChyba) return `${spat}<div class="dok-warn">⚠️ ${e2(D.detChyba)}</div>`;
    const d = D.det; if (!d) return `${spat}<div class="muted">${Tx('Načítavam doklad…')}</div>`;
    const obd = [d.obdobie_text, [d.obdobie_od, d.obdobie_do].filter(Boolean).join(' – ')].filter(Boolean).join(' · ');
    const udaje = [[Tx('Firma'), d.firma_nazov], [Tx('Typ'), d.typ_ikona + ' ' + d.typ_nazov], [Tx('Obdobie'), obd], [Tx('Rok'), d.rok], [Tx('Kto vyžiadal'), meno(d.vyziadal)], [Tx('Založil'), meno(d.vytvoril)],
                   [Tx('Zdroj údajov'), d.zdroj], [Tx('Metóda / postup'), d.metoda], [Tx('Odkaz na mail'), d.mail_ref], [Tx('Značky'), d.tagy], [Tx('Založené'), d.vytvorene],
                   [Tx('Posledná zmena'), d.zmenene ? d.zmenene + (d.autor_zmeny ? ' · ' + meno(d.autor_zmeny) : '') : '']]
      .filter(x => x[1] !== '' && x[1] != null).map(x => `<tr><th>${e2(x[0])}</th><td>${e2(x[1])}</td></tr>`).join('');
    const subory = (d.subory || []).map(s => `<div class="dok-file"><span>${typeof attIcon === 'function' ? attIcon(s.mime) : '📎'}</span>
        <a href="${att(s.url)}" target="_blank" rel="noopener" title="${Tx('otvoriť alebo stiahnuť')}">${e2(s.nazov)}</a><small>${typeof fmtSize === 'function' ? fmtSize(s.velkost) : e2(s.velkost)}</small>
        ${s.nahlad ? `<button class="btn btn-ghost btn-sm" data-dok-act="nahlad" data-n="${att(s.poradie)}" data-nazov="${att(s.nazov)}">${Tx('náhľad')}</button>` : ''}
        <a class="btn btn-ghost btn-sm" href="${att(s.url)}" download="${att(s.nazov)}">${Tx('stiahnuť')}</a></div>`).join('') || `<div class="muted">${Tx('Doklad nemá žiadny súbor.')}</div>`;
    const poznamky = (d.poznamky || []).map(p => `<div class="dok-note"><small>${e2(p.kedy)} · ${e2(meno(p.kto))}</small><div>${e2(p.text)}</div></div>`).join('') || `<div class="muted">${Tx('Zatiaľ bez poznámok.')}</div>`;
    const smie = !!d.smie_zapisovat, arch = d.stav === 'archivovany';
    return `<div class="dok-top">${spat}<span class="dok-sp"></span>${smie ? `<button class="btn btn-ghost btn-sm" data-dok-act="uprav">${Tx('✎ Upraviť údaje')}</button>
        <button class="btn btn-ghost btn-sm" data-dok-act="stav" data-stav="${arch ? 'aktivny' : 'archivovany'}" title="${arch ? Tx('vráti doklad medzi aktívne') : Tx('doklad ostane v archíve, len sa prestane ukazovať medzi aktívnymi – nič sa nemaže')}">${arch ? Tx('↩ Späť medzi aktívne') : Tx('🗄 Označiť ako archivovaný')}</button>`
        : `<span class="muted" title="${Tx('meniť doklad smie správca alebo ten, kto ho založil')}">${Tx('len na čítanie')}</span>`}</div>
      <div class="dok-card"><h2>${e2(d.typ_ikona)} ${e2(d.nazov)} ${arch ? `<span class="dok-chip">${Tx('archivovaný')}</span>` : ''}</h2>
        ${d.popis ? `<div class="dok-popis">${e2(d.popis)}</div>` : ''}<table class="dok-udaje">${udaje}</table>
        <div class="dok-link">${Tx('Trvalý odkaz:')} <a href="#dok/${att(d.id)}">${e2(location.origin + '/#dok/' + d.id)}</a></div></div>
      <div class="dok-card"><div class="dok-h">${Tx('Súbory (${(d.subory || []).length})', {'(d.subory || []).length': (d.subory || []).length})}</div>${subory}
        ${smie ? `<label class="btn btn-ghost btn-sm dok-add">${Tx('＋ Pridať súbor')}<input type="file" multiple hidden data-dok-upload></label> <small class="muted">${Tx('najviac 25 MB na súbor')}</small>` : ''}</div>
      ${nahladHTML()}
      <div class="dok-card"><div class="dok-h">${Tx('Poznámky (${(d.poznamky || []).length})', {'(d.poznamky || []).length': (d.poznamky || []).length})}</div>${poznamky}
        ${smie ? `<div class="dok-newnote"><textarea class="dok-in" id="dokPozn" rows="2" placeholder="${Tx('Nová poznámka…')}"></textarea><button class="btn btn-primary btn-sm" data-dok-act="poznamka">${Tx('Pridať poznámku')}</button></div>` : ''}</div>`;
  }

  /* ---------- formulár (nový doklad / úprava údajov) ---------- */
  function formHTML(){
    const f = D.fac || {}, novy = D.form === 'novy', d = novy ? {} : (D.det || {});
    const vyber = (pole, zoznam, hodnota) => {   // hodnota mimo zoznamu inštalácie ostáva na výber (doklad s firmou mimo zoznamu)
      const kluce = Object.keys(zoznam || {}); if (hodnota && !kluce.includes(hodnota)) kluce.unshift(hodnota);
      return `<select class="dok-in" data-dok-pole="${pole}">${kluce.map(k => `<option value="${att(k)}"${k === hodnota ? ' selected' : ''}>${e2((zoznam || {})[k] || k)}</option>`).join('')}</select>`;
    };
    if (!D.fac) return `<div class="muted">${Tx('Načítavam…')}</div>`;
    if (novy && !f.firmy_nastavene) return `<button class="btn btn-ghost btn-sm" data-dok-act="zrus">${Tx('← späť')}</button><div class="dok-warn">${Tx('⚠️ ${1} Nový doklad sa bez zoznamu firiem založiť nedá.', {1: e2(f.firmy_chyba || Tx('firmy nie sú nastavené'))})}</div>`;
    const osoby = Object.keys(f.osoby || {}).map(k => `<option value="${att(k)}">${e2(f.osoby[k])}</option>`).join('');
    const vstupy = POLIA.map(([k, popis]) => `<label class="dok-fl${k === 'nazov' || k === 'popis' ? ' wide' : ''}"><span>${e2(popis)}</span>${k === 'popis'
      ? `<textarea class="dok-in" rows="2" data-dok-pole="popis">${e2(d.popis || '')}</textarea>`
      : `<input class="dok-in" data-dok-pole="${k}" type="${k === 'obdobie_od' || k === 'obdobie_do' ? 'date' : 'text'}" value="${att(d[k] || '')}"${k === 'vyziadal' ? ' list="dokOsoby"' : ''}>`}</label>`).join('');
    return `<div class="dok-card"><h2>${novy ? Tx('＋ Nový doklad') : Tx('✎ Úprava údajov dokladu')}</h2><div class="dok-form">
        <label class="dok-fl"><span>${Tx('Firma *')}</span>${vyber('firma', f.firmy, d.firma || '')}</label>
        <label class="dok-fl"><span>${Tx('Typ dokladu *')}</span>${vyber('typ', f.typy, d.typ || 'ine')}</label>${vstupy}
        ${novy ? `<label class="dok-fl wide"><span>${Tx('Poznámka (nepovinná)')}</span><textarea class="dok-in" rows="2" data-dok-pole="poznamka"></textarea></label>
        <label class="dok-fl wide"><span>${Tx('Súbory (najviac 25 MB na súbor)')}</span><input class="dok-in" type="file" multiple id="dokSubory"></label>` : ''}
      </div><datalist id="dokOsoby">${osoby}</datalist>
      <div class="dok-top"><button class="btn btn-primary" data-dok-act="uloz"${D.busy ? ' disabled' : ''}>${D.busy ? Tx('Ukladám…') : (novy ? Tx('Založiť doklad') : Tx('Uložiť zmeny'))}</button>
        <button class="btn btn-ghost" data-dok-act="zrus">${Tx('Zrušiť')}</button><small class="muted">${Tx('Rok a priečinok dokladu sa určia z obdobia pri založení.')}</small></div></div>`;
  }
  async function nahrajVsetky(id, files){
    let zle = 0, posledny = null;
    for (const file of files) {
      if (file.size > 25 * 1024 * 1024) { zle++; hlas('⚠️ ' + file.name + Tx(': súbor presahuje 25 MB')); continue; }
      const r = await nahraj(id, file);
      if (r.ok) posledny = r.dokument; else { zle++; hlas('⚠️ ' + file.name + ': ' + (r.error || Tx('nahranie zlyhalo'))); }
    }
    return { zle, posledny };
  }
  async function uloz(){
    if (D.busy) return;
    const body = { action: D.form === 'novy' ? 'pridaj' : 'uprav' };
    document.querySelectorAll('#dokRoot [data-dok-pole]').forEach(el => { body[el.dataset.dokPole] = el.value.trim(); });
    if (!body.nazov) { hlas(Tx('⚠️ Doplň názov dokladu')); return; }
    const vstup = document.getElementById('dokSubory'), files = vstup ? Array.from(vstup.files || []) : [];
    if (D.form === 'uprav') body.id = D.open;
    D.busy = true;
    const r = await posli(body);
    D.busy = false;
    if (!r.ok) { hlas('⚠️ ' + (r.error || Tx('uloženie zlyhalo'))); return; }
    const novy = D.form === 'novy';
    D.det = r.dokument; D.open = r.dokument.id; D.form = null; D.nahlad = null; adresa(D.open); kresli();
    if (files.length) { const v = await nahrajVsetky(D.open, files); if (v.posledny && D.open === v.posledny.id) { D.det = v.posledny; kresli(); } if (!v.zle) hlas(Tx('✓ Doklad založený, súbory nahrané: ') + files.length); }
    else hlas(novy ? Tx('✓ Doklad založený') : Tx('✓ Zmeny uložené'));
    nacitajFacety().then(nacitajZoznam);
  }
  async function zapis(body, hotovo){
    const r = await posli(Object.assign({ id: D.open }, body));
    if (!r.ok) { hlas('⚠️ ' + (r.error || Tx('uloženie zlyhalo'))); return; }
    D.det = r.dokument; kresli(); hlas(hotovo); nacitajFacety().then(nacitajZoznam);
  }
  async function ukazNahlad(n, nazov){
    const id = D.open, r = await daj('/api/dok/' + encodeURIComponent(id) + '/' + encodeURIComponent(n) + '?nahlad=1');
    if (D.open !== id) return;
    D.nahlad = r.ok ? Object.assign({ nazov }, r) : { nazov, chyba: r.error || Tx('náhľad sa nepodarilo načítať') };
    kresli();
  }

  /* ---------- vykreslenie a obsluha ---------- */
  function kresli(){
    const r = root(); if (!r) return;
    r.innerHTML = D.form ? formHTML() : (D.open ? detailHTML() : zoznamHTML());
    if (!D.form && !D.open) kresliZoznam();
  }
  function view(m){
    return `<div class="view-head"><div><h1>📎 ${e2((m && m.name) || Tx('Dokumenty'))}</h1><div class="sub">${Tx('Archív dokladov: údaje, poznámky a súbory na jednom mieste. Nič sa nemaže – doklad sa dá len označiť ako archivovaný.')}</div></div>
      <div class="right"><button class="btn btn-primary" data-dok-act="novy">${Tx('＋ Nový doklad')}</button></div></div><div id="dokRoot" class="dok"></div>`;
  }
  function mount(){
    if (!root()) return;
    if (state.dokId) { D.open = state.dokId; D.det = null; D.form = null; state.dokId = null; }
    if (D.open) adresa(D.open);
    kresli();
    (D.fac ? Promise.resolve() : nacitajFacety()).then(() => { kresli(); nacitajZoznam(); });
    if (D.open && !D.det) nacitajDetail();
  }
  let casovac = null;
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-dok-act]'); if (!b) return;
    const a = b.dataset.dokAct;
    if (a === 'otvor') otvor(b.dataset.id);
    else if (a === 'spat') zavri();
    else if (a === 'novy') { D.form = 'novy'; kresli(); }
    else if (a === 'uprav') { D.form = 'uprav'; kresli(); }
    else if (a === 'zrus') { D.form = null; kresli(); }
    else if (a === 'uloz') uloz();
    else if (a === 'stav') zapis({ action: 'uprav', stav: b.dataset.stav }, b.dataset.stav === 'archivovany' ? Tx('🗄 Doklad je označený ako archivovaný') : Tx('↩ Doklad je späť medzi aktívnymi'));
    else if (a === 'poznamka') { const t = document.getElementById('dokPozn'), text = t ? t.value.trim() : ''; if (!text) { hlas(Tx('⚠️ Napíš text poznámky')); return; } zapis({ action: 'poznamka', text }, Tx('✓ Poznámka pridaná')); }
    else if (a === 'nahlad') ukazNahlad(b.dataset.n, b.dataset.nazov);
    else if (a === 'nahladzavri') { D.nahlad = null; kresli(); }
  });
  document.addEventListener('change', async e => {
    const t = e.target; if (!t || !t.dataset) return;
    if (t.dataset.dokF) { D[t.dataset.dokF] = t.value; nacitajZoznam(); return; }
    if ('dokUpload' in t.dataset && t.files && t.files.length) {
      const files = Array.from(t.files), id = D.open, v = await nahrajVsetky(id, files);
      if (v.posledny && D.open === id) { D.det = v.posledny; kresli(); }
      if (!v.zle) hlas(Tx('✓ Nahrané súbory: ') + files.length);
      nacitajZoznam();
    }
  });
  document.addEventListener('input', e => {
    if (!e.target || !e.target.dataset || !('dokQ' in e.target.dataset)) return;
    D.q = e.target.value.trim(); clearTimeout(casovac); casovac = setTimeout(nacitajZoznam, 250);
  });
  // trvalý odkaz /#dok/<id> vložený pri otvorenej aplikácii (pri štarte ho spracuje app.js → state.dokId)
  window.addEventListener('hashchange', () => {
    const m = /^#dok\/([A-Za-z0-9_-]{1,40})$/.exec(location.hash || ''); if (!m) return;
    if (state.view === 'mod:dokumenty' && D.open === m[1]) return;
    state.view = 'mod:dokumenty'; state.dokId = m[1];
    renderRail(); renderCenter(); if (typeof renderCopilot === 'function') renderCopilot();
  });
  return { view, mount };
})();
