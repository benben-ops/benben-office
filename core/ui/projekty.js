/* ui/projekty.js — modul 🧭 Projekty (19. 11. 2026, plán „modul Projekty v jadre“ v1, kroky 1 a 2; popis jednou vetou).
   - view `mod:projekty` (položku menu dodáva /api/modules z manifestu src/mods/projekty/manifest.py; zapojenie: app_moduly.js viewModule, app.js renderCenter)
   - Zoznam projektov z oboch zdrojov (register zo súboru – len na čítanie; vlastná evidencia inštalácie) s filtrom podľa stavu
     (počty dodáva služba) a hľadaním v názve, popise, kľúči a účele; klik na riadok = detail. Pôvod projektu sa ukazuje len tam, kde sú dva zdroje.
     Pod názvom je popis jednou vetou (ak ho projekt má; inak nič). Kľúč projektu sa v zozname ukáže len pri projektoch s rovnakým názvom (určuje služba).
   - Detail: popis, stav, účel, rutiny (register) alebo schopnosti, odkaz, poznámka (vlastný projekt). Veta o stave centrály, odkaz na podrobný panel.
   - Správca: založiť projekt, upraviť ho, presunúť do archívu a vrátiť späť (len vlastná evidencia; nič sa nemaže). Ostatní len čítajú.
   Služba: GET /api/projekty?stav=, GET /api/projekty/<kľúč>?zdroj=, POST /api/projekty {action} (src/api/routes_projekty.py).
   Bez knižníc a bez globálov z app.js. */
window.Projekty = (function(){
  const P = { stav: 'vsetky', q: '', d: null, chyba: '', open: null, det: null, detChyba: '', form: null, hlaska: '', isty: false };
  const e2 = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const root = () => document.getElementById('prjRoot');
  const TON = { ok: 'ok', pozor: 'pozor', neviem: 'neviem' };
  const ZDROJ = { register: 'register', vlastny: Tx('vlastný') };
  const POLIA = ['kluc', 'nazov', 'popis', 'stav', 'ucel', 'schopnosti', 'odkaz', 'poznamka'];

  function daj(url, telo){
    const opt = telo === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(telo) };
    return fetch(url, opt).then(async r => { const j = await r.json().catch(() => null); return j || { ok: false, error: 'HTTP ' + r.status }; })
      .catch(() => ({ ok: false, error: Tx('sieťová chyba') }));
  }
  async function nacitaj(){
    const stav = P.stav, r = await daj('/api/projekty?stav=' + encodeURIComponent(stav));
    if (P.stav !== stav) return;
    if (r.ok) { P.d = r; P.chyba = ''; } else { P.d = null; P.chyba = r.error || Tx('zoznam projektov sa nepodarilo načítať'); }
    kresli();
  }
  async function nacitajDetail(){
    const o = P.open; P.det = null; P.detChyba = '';
    const r = await daj('/api/projekty/' + encodeURIComponent(o.kluc) + '?zdroj=' + encodeURIComponent(o.zdroj || ''));
    if (P.open !== o) return;
    if (r.ok) P.det = r.projekt; else P.detChyba = r.error || Tx('projekt sa nepodarilo načítať');
    kresli();
  }
  const smie = () => !!(P.d && P.d.smie_zapisovat);

  function panelAdresa(p){ return p.url || (location.protocol + '//' + location.hostname + ':' + p.port + (p.cesta || '/')); }
  function hlavicka(){
    const d = P.d || {}, c = d.centrala, p = d.panel;
    return `<div class="prj-top">${c ? `<div class="prj-centrala"><span class="prj-dot ${TON[c.ton] || 'neviem'}"></span>${Tx('<b>Centrála:</b> ${e2(c.veta)}', {'e2(c.veta)': e2(c.veta)})}</div>` : ''}
      <span class="prj-acts">${p ? `<a class="btn btn-ghost btn-sm" href="${e2(panelAdresa(p))}" target="_blank" rel="noopener" title="${Tx('otvorí sa v novej karte')}">${Tx('Podrobný panel ↗')}</a>` : ''}
      ${smie() ? `<button class="btn btn-primary btn-sm" data-prj-act="novy">${Tx('＋ Nový projekt')}</button>` : ''}</span></div>`;
  }
  function zdrojHTML(d){
    const z = d.zdroj || {}, e = d.evidencia || {};
    const vety = [z.stav === 'ok' ? z.veta : '', e.veta || '', z.spravca || '', z.popisy || ''].filter(Boolean);
    return vety.length ? `<div class="prj-zdroj">${vety.map(e2).join('<br>')}</div>` : '';
  }
  function riadok(p){
    return `<button class="prj-row${p.stav === 'archiv' ? ' arch' : ''}" data-prj-act="otvor" data-kluc="${e2(p.kluc)}" data-zdroj="${e2(p.zdroj)}">
      <span class="prj-tx"><b>${e2(p.nazov)}</b>${p.ukaz_kluc ? `<small class="prj-kluc">${Tx('kľúč: ${e2(p.kluc)}', {'e2(p.kluc)': e2(p.kluc)})}</small>` : ''}${p.popis ? `<small class="prj-popis">${e2(p.popis)}</small>` : ''}</span>
      <span class="prj-meta">${p.n_rutin ? `<span title="${Tx('počet rutín')}">⏱ ${p.n_rutin}</span>` : ''}${P.d.oznacit_zdroj ? `<span title="${Tx('odkiaľ projekt je')}">${e2(ZDROJ[p.zdroj] || p.zdroj)}</span>` : ''}<span class="prj-chip s-${e2(p.stav)}">${e2(p.stav_nazov)}</span></span>
    </button>`;
  }
  function zoznamHTML(){
    if (P.chyba) return `<div class="prj-warn">⚠️ ${e2(P.chyba)}</div>`;
    const d = P.d; if (!d) return `<div class="muted">${Tx('Načítavam…')}</div>`;
    const z = d.zdroj || {}, citatelny = z.stav === 'ok' || z.stav === 'nenastaveny', spolu = ((d.filtre || [])[0] || {}).pocet || 0;
    let h = hlavicka();
    if (!citatelny) h += `<div class="prj-warn">⚠️ ${e2(z.veta)}${z.spravca ? `<br><small>${e2(z.spravca)}</small>` : ''}</div>`;
    if (smie() && (d.rovnake_kluce || []).length) h += `<div class="prj-warn">${Tx('⚠️ Rovnaký kľúč má projekt z registra aj vlastný projekt: ${1}. V zozname sú oba; vlastný projekt sa dá presunúť do archívu.', {1: e2(d.rovnake_kluce.join(', '))})}</div>`;
    if (!spolu) {
      if (!citatelny) return h;
      return h + `<div class="prj-empty">${e2(d.prazdna_veta)}${smie() ? `<br>${Tx('Prvý projekt založíte tu:')} <button class="btn btn-primary btn-sm" data-prj-act="novy">${Tx('＋ Založiť prvý projekt')}</button>` : ''}</div>${zdrojHTML(d)}`;
    }
    const filtre = (d.filtre || []).map(f => `<button class="chip${P.stav === f.kluc ? ' on' : ''}" data-prj-act="stav" data-stav="${e2(f.kluc)}">${e2(f.nazov)} ${f.pocet}</button>`).join('');
    return h + `<div class="prj-bar">${filtre}<input class="prj-q" data-prj-q type="search" placeholder="${Tx('Hľadať v názve, popise a účele…')}" value="${e2(P.q)}"></div>
      <div id="prjList"></div>${zdrojHTML(d)}`;
  }
  function kresliZoznam(){
    const box = document.getElementById('prjList'); if (!box || !P.d) return;
    const q = P.q.toLowerCase(), vsetky = P.d.projekty || [];
    const list = q ? vsetky.filter(p => (p.nazov + ' ' + (p.popis || '') + ' ' + p.kluc + ' ' + (p.ucel || '')).toLowerCase().includes(q)) : vsetky;
    if (!list.length) { box.innerHTML = `<div class="prj-empty">${q ? Tx('Hľadaniu nič nevyhovuje.') : Tx('V tomto stave nie je žiadny projekt.')}</div>`; return; }
    box.innerHTML = list.map(riadok).join('');
  }
  function odkazHTML(u){ return /^https?:\/\/\S+$/.test(u) ? `<a href="${e2(u)}" target="_blank" rel="noopener noreferrer">${e2(u)} ↗</a>` : e2(u); }
  function detailHTML(){
    const spat = `<button class="btn btn-ghost btn-sm" data-prj-act="spat">${Tx('← späť na zoznam')}</button>`;
    if (P.detChyba) return `${spat}<div class="prj-warn">⚠️ ${e2(P.detChyba)}</div>`;
    const p = P.det; if (!p) return `${spat}<div class="muted">${Tx('Načítavam projekt…')}</div>`;
    const vlastny = p.zdroj === 'vlastny', arch = p.stav === 'archiv';
    const rutiny = (p.rutiny || []).map(r => `<tr><td>${e2(r.nazov)}</td><td>${e2(r.cas || '–')}</td></tr>`).join('');
    let telo;
    if (vlastny) {
      const kto = (kedy, kto) => e2(kedy || '–') + (kto ? ' · ' + e2(kto) : '');
      telo = `<div class="prj-h">${Tx('Schopnosti')}</div>${(p.schopnosti || []).length ? `<ul class="prj-ul">${p.schopnosti.map(s => `<li>${e2(s)}</li>`).join('')}</ul>` : `<div class="muted">${Tx('Schopnosti nie sú vyplnené.')}</div>`}
        ${p.odkaz ? `<div class="prj-h">${Tx('Odkaz')}</div><div class="prj-wrap">${odkazHTML(p.odkaz)}</div>` : ''}
        ${p.poznamka ? `<div class="prj-h">${Tx('Poznámka')}</div><div class="prj-ucel">${e2(p.poznamka)}</div>` : ''}
        <div class="prj-zdroj">${Tx('Kľúč projektu: ${e2(p.kluc)} · vlastný projekt tejto inštalácie · založený ${kto(p.zalozene, p.zalozil)} · naposledy zmenený ${kto(p.zmenene, p.zmenil)}', {'e2(p.kluc)': e2(p.kluc), 'kto(p.zalozene, p.zalozil)': kto(p.zalozene, p.zalozil), 'kto(p.zmenene, p.zmenil)': kto(p.zmenene, p.zmenil)})}</div>
        ${smie() ? `<div class="prj-acts">${arch ? `<span class="muted">${Tx('Projekt je v archíve – upraviť sa dá po obnovení.')}</span><button class="btn btn-primary btn-sm" data-prj-act="obnov">${Tx('Obnoviť z archívu')}</button>`
          : `<button class="btn btn-primary btn-sm" data-prj-act="uprav">${Tx('Upraviť')}</button><button class="btn btn-ghost btn-sm" data-prj-act="archivuj">${P.isty ? Tx('Naozaj presunúť do archívu?') : Tx('Archivovať')}</button>`}</div>` : ''}`;
    } else {
      telo = `<div class="prj-h">${Tx('Rutiny')}</div>
        ${rutiny ? `<table class="prj-tab"><tr><th>${Tx('názov')}</th><th>${Tx('kedy')}</th></tr>${rutiny}</table>` : `<div class="muted">${Tx('Projekt nemá žiadnu rutinu.')}</div>`}
        <div class="prj-zdroj">${Tx('Kľúč projektu: ${e2(p.kluc)} · zdroj: register projektov (len na čítanie)${1}', {'e2(p.kluc)': e2(p.kluc), 1: smie() ? Tx(' – projekt z registra sa na tejto obrazovke upraviť nedá.') : ''})}</div>`;
    }
    return `${spat}${P.hlaska ? `<div class="prj-ok">${e2(P.hlaska)}</div>` : ''}<div class="prj-card"><h2>${e2(p.nazov)} <span class="prj-chip s-${e2(p.stav)}">${e2(p.stav_nazov)}</span></h2>
      ${p.popis ? `<div class="prj-popis-d">${e2(p.popis)}</div>` : ''}
      <div class="prj-h">${Tx('Účel')}</div><div class="prj-ucel">${e2(p.ucel || Tx('Účel nie je vyplnený.'))}</div>${telo}</div>`;
  }
  function formHTML(){
    const f = P.form, h = f.h, novy = f.rezim === 'novy';
    const pole = (k, nazov, html, pomoc) => `<label class="prj-fl"><span>${nazov}</span>${html}${pomoc ? `<small>${pomoc}</small>` : ''}</label>`;
    const stavy = ((P.d || {}).stavy || []).map(s => `<option value="${e2(s.kluc)}"${h.stav === s.kluc ? ' selected' : ''}>${e2(s.nazov)}</option>`).join('');
    return `<div class="prj-card"><h2>${novy ? Tx('Nový projekt') : Tx('Úprava projektu ') + e2(h.nazov0 || h.kluc)}</h2>
      ${f.chyba ? `<div class="prj-warn">⚠️ ${e2(f.chyba)}</div>` : ''}
      <div class="prj-form">
        ${novy ? pole('kluc', Tx('Kľúč'), `<input class="prj-in" data-prj-pole="kluc" maxlength="40" autocomplete="off" spellcheck="false" value="${e2(h.kluc)}">`, Tx('krátke označenie: malé písmená bez diakritiky, číslice a pomlčky, napríklad novy-web; po založení sa nemení'))
          : pole('kluc', Tx('Kľúč'), `<input class="prj-in" value="${e2(h.kluc)}" disabled>`, Tx('kľúč sa po založení nemení'))}
        ${pole('nazov', Tx('Názov', null, 'ui_projekty_dokumenty_automatizacia'), `<input class="prj-in" data-prj-pole="nazov" maxlength="120" value="${e2(h.nazov)}">`)}
        ${pole('popis', Tx('Popis jednou vetou'), `<input class="prj-in" data-prj-pole="popis" maxlength="160" value="${e2(h.popis)}">`, Tx('nepovinné, najviac 160 znakov – ukazuje sa v zozname pod názvom; napíšte ho tak, aby mu rozumel každý'))}
        ${pole('stav', Tx('Stav'), `<select class="prj-in" data-prj-pole="stav">${stavy}</select>`, Tx('do archívu sa projekt presúva tlačidlom v jeho detaile'))}
        ${pole('ucel', Tx('Účel'), `<textarea class="prj-in" data-prj-pole="ucel" rows="3" maxlength="2000">${e2(h.ucel)}</textarea>`, Tx('čo projekt robí a pre koho'))}
        ${pole('schopnosti', Tx('Schopnosti'), `<textarea class="prj-in" data-prj-pole="schopnosti" rows="4">${e2(h.schopnosti)}</textarea>`, Tx('jedna na riadok, najviac 20'))}
        ${pole('odkaz', Tx('Odkaz'), `<input class="prj-in" data-prj-pole="odkaz" maxlength="500" placeholder="https://…" value="${e2(h.odkaz)}">`, Tx('nepovinné – adresa, kde projekt žije'))}
        ${pole('poznamka', Tx('Poznámka'), `<textarea class="prj-in" data-prj-pole="poznamka" rows="3" maxlength="2000">${e2(h.poznamka)}</textarea>`)}
      </div>
      <div class="prj-acts"><button class="btn btn-primary btn-sm" data-prj-act="uloz"${f.uklada ? ' disabled' : ''}>${f.uklada ? Tx('Ukladám…') : (novy ? Tx('Založiť projekt') : Tx('Uložiť zmeny'))}</button>
        <button class="btn btn-ghost btn-sm" data-prj-act="zrus">${Tx('Zrušiť')}</button></div></div>`;
  }
  function citajForm(){            // hodnoty z polí späť do stavu (pred každým prekreslením a pred odoslaním)
    const r = root(); if (!P.form || !r) return;
    r.querySelectorAll('[data-prj-pole]').forEach(x => { P.form.h[x.dataset.prjPole] = x.value; });
  }
  function kresli(){
    const r = root(); if (!r) return;
    citajForm();
    r.innerHTML = P.form ? formHTML() : (P.open ? detailHTML() : zoznamHTML());
    if (!P.form && !P.open) kresliZoznam();
  }
  function otvorForm(p){
    const h = { kluc: '', nazov: '', popis: '', stav: 'novy', ucel: '', schopnosti: '', odkaz: '', poznamka: '' };
    if (p) { for (const k of POLIA) h[k] = k === 'schopnosti' ? (p.schopnosti || []).join('\n') : (p[k] || ''); h.nazov0 = p.nazov; }
    P.form = { rezim: p ? 'uprav' : 'novy', h, chyba: '', uklada: false }; P.hlaska = ''; P.isty = false;
    const r = root(); if (r) r.innerHTML = formHTML();
  }
  async function uloz(){
    citajForm();
    const f = P.form, telo = { action: f.rezim === 'novy' ? 'pridaj' : 'uprav' };
    for (const k of POLIA) telo[k] = k === 'kluc' ? f.h.kluc.trim() : f.h[k];
    f.uklada = true; f.chyba = ''; kresli();
    const r = await daj('/api/projekty', telo);
    if (P.form !== f) return;
    f.uklada = false;
    if (!r.ok) { f.chyba = r.error || Tx('projekt sa nepodarilo uložiť'); kresli(); return; }
    P.form = null; P.open = { kluc: r.projekt.kluc, zdroj: 'vlastny' }; P.det = r.projekt; P.detChyba = '';
    P.hlaska = telo.action === 'pridaj' ? Tx('Projekt je založený.') : (r.bez_zmeny ? Tx('Nič sa nezmenilo.') : Tx('Zmeny sú uložené.'));
    const rr = root(); if (rr) rr.innerHTML = detailHTML();
    nacitaj();
  }
  async function archiv(action){
    const o = P.open; P.isty = false;
    const r = await daj('/api/projekty', { action, kluc: o.kluc });
    if (P.open !== o) return;
    if (r.ok) { P.det = r.projekt; P.hlaska = action === 'archivuj' ? Tx('Projekt je v archíve. Nič sa nezmazalo – dá sa obnoviť.') : Tx('Projekt je obnovený z archívu.'); nacitaj(); }
    else { P.hlaska = '⚠️ ' + (r.error || Tx('zmena sa nepodarila')); kresli(); }
  }
  function view(m){
    return `<div class="view-head"><div><h1>🧭 ${e2((m && m.name) || Tx('Projekty'))}</h1>
      <div class="sub">${Tx('Aké projekty táto inštalácia má, v akom sú stave a či beží centrála.')}</div></div></div><div id="prjRoot" class="prj"></div>`;
  }
  function mount(){
    if (!root()) return;
    kresli(); nacitaj();
    if (P.open && !P.det) nacitajDetail();
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-prj-act]'); if (!b) return;
    const a = b.dataset.prjAct;
    if (a === 'otvor') { P.open = { kluc: b.dataset.kluc, zdroj: b.dataset.zdroj || '' }; P.hlaska = ''; P.isty = false; kresli(); nacitajDetail(); }
    else if (a === 'spat') { P.open = null; P.det = null; P.hlaska = ''; kresli(); }
    else if (a === 'stav') { P.stav = b.dataset.stav; nacitaj(); }
    else if (a === 'novy') otvorForm(null);
    else if (a === 'uprav' && P.det) otvorForm(P.det);
    else if (a === 'zrus') { P.form = null; kresli(); }
    else if (a === 'uloz' && P.form && !P.form.uklada) uloz();
    else if (a === 'archivuj') { if (P.isty) archiv('archivuj'); else { P.isty = true; P.hlaska = ''; kresli(); } }
    else if (a === 'obnov') archiv('obnov');
  });
  document.addEventListener('input', e => {
    if (!e.target || !e.target.dataset || !('prjQ' in e.target.dataset)) return;
    P.q = e.target.value.trim(); kresliZoznam();
  });
  return { view, mount };
})();
