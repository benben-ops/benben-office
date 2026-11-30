/* Hardvér a systém – stav tohto počítača (19. 11. 2026, krok 2 plánu modulu). Len správca; vzor karty Centrála (ui/centrala_pohlad.js):
   časť jadra bez manifestu modulu – nedá sa nikomu prideliť. Rozhranie GET/POST /api/stroj (src/api/routes_stroj.py).
   Len čítanie; jediné tlačidlo „Skenovať teraz“ zapíše nový výsledok skenu, na počítači nič nemení (najviac raz za minútu).
   Zapojenie v ui/app.js (2 riadky): Stroj.navItem() v renderRail, Stroj.view()/mount() v renderCenter (pohľad „stroj“).
   Stav má vždy text aj značku (nie len farbu): 🟢 v poriadku · 🟠 pozor · 🔴 treba zasiahnuť · ⚪ nedá sa zistiť.
   html(d) = čistá logika (test v node): celá obrazovka z odpovede služby. Bez štýlov v kóde (triedy .str-* v styles.css a stroj.css).
   Kroky 7 a 8 plánu v2 (19. 11. 2026): navrchu zoznam „Čo treba spraviť“ (úkon, veta, príkaz s tlačidlom „Kopírovať“ – obrazovka príkaz
   NIKDY nespúšťa, len ho skopíruje do schránky), pri programoch a verzii produktu miesto pre novšiu verziu, karta „Zmeny na stroji“.
   Krok 9 plánu v2 (20. 11. 2026): pod vetou stavu malý riadok o upozorneniach pri červenom stave (zapnuté / vypnuté / nenastavené,
   posledné odoslané kedy a čo) – len čítanie, text skladá služba (src/modules/stroj_upozornenia.py).
   Krok 11 plánu v2 (20. 11. 2026): riadok o dennom overení novších verzií cez internet (zapnuté / vypnuté / nenastavené, kedy naposledy
   a výsledok) a dostupná novšia verzia v zozname „Čo treba spraviť“ (značka ⬆️) – text skladá služba (src/modules/stroj_verzie.py).
   Krok 12 plánu v2 (20. 11. 2026): riadok „Pravidelné úlohy: …“ s odkazom „Otvoriť Automatizáciu“ (len tri počty z evidencie
   Automatizácia, žiadny zoznam); odhad zaplnenia disku, najväčšie priečinky a overenie zálohy sú bežné riadky skenu.
   Krok 13 plánu v2 (20. 11. 2026): karta „Vývoj za 14 a 90 dní“ – malé grafy voľného miesta, dostupnej pamäte a zaťaženia. Služba
   posiela len dátumy a rady čísel (src/modules/stroj_grafy.py), kreslí spoločné ui/grafy.js; pod každým grafom sú aj čísla a pri
   málo údajoch veta namiesto grafu. Platnosť certifikátu webu je bežný riadok skenu (src/modules/stroj_certifikat.py).
   Analýza aktualizácií (20. 11. 2026): karta „Analýza aktualizácií systému“ s tlačidlom „Analyzuj aktualizácie“ (aj pri úkone
   „Aktualizuj systém“) – nič neinštaluje; ukáže verdikt pravidiel, skupiny s počtami a rozbaliteľným zoznamom balíkov, odhad výpadku,
   postup, príkazy na skopírovanie, zhrnutie AI (alebo vetu, prečo chýba) a „Pošli mi na Telegram“. Texty skladá služba
   (src/modules/stroj_aktualizacie.py); obrazovka nič nespúšťa okrem samotnej analýzy v službe. */
(function(){
  const e = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const S = { admin: null, d: null, bezi: false, sprava: '', beziA: '', spravaA: '' };
  const VZNAK = { nic: '✅', bezpecne: '🟢', restart: '🟠', pozor: '⚠️' }, VSTAV = { nic: 'ok', bezpecne: 'ok', restart: 'pozor', pozor: 'zle' };
  const HLAVA = `<div class="view-head"><div><h1>${Tx('🖥 Hardvér a systém')}</h1><div class="sub">${Tx('Stav tohto počítača: stroj, miesto na disku, pamäť, programy, služby a zálohy. Len na čítanie – sken na počítači nič nemení.')}</div></div></div>`;
  const ZNAK = { ok: '🟢', pozor: '🟠', zle: '🔴', neviem: '⚪', info: '', novsia: '⬆️' };
  const TEXT = { ok: Tx('v poriadku'), pozor: Tx('pozor'), zle: Tx('treba zasiahnuť'), neviem: Tx('nedá sa zistiť'), info: Tx('na vedomie') };
  const ZDROJ = { casovac: Tx('denný časovač'), tlacidlo: Tx('tlačidlo „Skenovať teraz“'), instalator: Tx('inštalátor'), rucne: Tx('ručne z príkazového riadka'),
    hlasenia: Tx('ranný súhrn Hlásení'), aktualizacia: Tx('aktualizácia produktu') };
  /* 22. 11. 2026: kľúč = názov skupiny tak, ako ho posiela služba (identita riadkov a poradie kariet – porovnáva sa nepreložený), hodnota = nadpis karty v jazyku obrazovky. */
  const SKUPINA = {};
  SKUPINA['Stroj'] = Tx('Stroj'); SKUPINA['Aktualizácie systému'] = Tx('Aktualizácie systému'); SKUPINA['Úložisko'] = Tx('Úložisko'); SKUPINA['Pamäť a zaťaženie'] = Tx('Pamäť a zaťaženie');
  SKUPINA['Programy'] = Tx('Programy'); SKUPINA['Služby a časovače'] = Tx('Služby a časovače'); SKUPINA['Zálohy'] = Tx('Zálohy');
  SKUPINA['Prihlásenie'] = Tx('Prihlásenie', null, 'ui_stroj_vysledky_hlasenia'); SKUPINA['Verzia produktu'] = Tx('Verzia produktu');
  const SKUPINY = Object.keys(SKUPINA);
  const cislo = x => I18N.desatinne(x);
  const pct = x => cislo(Number(x).toFixed(1));

  function navItem(){ return S.admin ? { id: 'stroj', ic: '🖥', label: Tx('Hardvér a systém'), count: '', title: Tx('Stav tohto počítača (len správca)') } : null; }
  function view(){ return '<div id="strojPohlad">' + HLAVA + `<div class="cen-note">${Tx('Načítavam…')}</div></div>`; }
  function znacka(stav){ return stav === 'info' ? '' : `<span class="str-st str-st-${e(stav)}">${ZNAK[stav] || '⚪'} ${e(TEXT[stav] || stav)}</span>`; }
  function velkost(b){
    if (b == null) return '—';
    const G = 1024 * 1024 * 1024;
    return b >= G ? cislo((b / G).toFixed(1)) + ' GB' : cislo((b / (1024 * 1024)).toFixed(1)) + ' MB';
  }
  function prah(p){
    const slovo = p.smer === '<' ? Tx('pod') : p.smer === '>' ? Tx('nad') : p.smer === '<=' ? Tx('do') : Tx('od'), j = p.jednotka ? ' ' + p.jednotka : '';
    return `<li><b>${e(p.nazov)}</b>: 🟠 ${slovo} ${e(cislo(p.pozor))}${e(j)} · 🔴 ${slovo} ${e(cislo(p.zle))}${e(j)}${p.predvolene ? '' : ` <i>${Tx('(zmenené nastavením inštalácie)')}</i>`}</li>`;
  }
  function tlacidlo(d){
    if (!d.nastavene) return '';
    return `<div class="str-akcia"><button class="btn btn-ai str-btn" data-str-act="sken"${S.bezi ? ' disabled' : ''}>${S.bezi ? Tx('Skenujem…') : Tx('🔄 Skenovať teraz')}</button>`
      + `<span class="cen-note">${Tx('Zapíše nový výsledok skenu. Na počítači nič nemení. Najviac raz za minútu.')}</span></div>`
      + (S.sprava ? `<div class="str-sprava">${e(S.sprava)}</div>` : '');
  }

  function prikaz(p){ return p ? `<div class="str-prikaz"><code>${e(p)}</code><button class="btn btn-ghost btn-sm str-kopia" data-str-kopia="${e(p)}">${Tx('📋 Kopírovať')}</button></div>` : ''; }
  function navyse(r){ return (r.novsia ? `<div class="str-novsia">${e(r.novsia)}</div>` : '') + prikaz(r.prikaz) + (r.poznamka ? `<div class="str-pozn">${e(r.poznamka)}</div>` : ''); }
  /* „Čo treba spraviť“: úkony odvodené zo skenu. Obrazovka nič nespúšťa – príkaz je text na skopírovanie. */
  function ukony(d){
    if (!d.sken || !Array.isArray(d.ukony)) return '';
    let h = `<div class="case-card str-karta"><div class="str-h">${Tx('Čo treba spraviť')}</div>`;
    if (!d.ukony.length) h += `<div class="str-nic">${Tx('🟢 Nič netreba.')}</div><div class="str-veta">${Tx('Podľa posledného skenu nie je nič, čo by si pýtalo zásah.')}</div>`;
    else h += d.ukony.map(u => `<div class="str-uk str-uk-${e(u.stav)}"><div class="str-uk-co">${ZNAK[u.stav] || '🟠'} ${e(u.ukon)}</div><div class="str-veta">${e(u.veta)}</div>`
      + prikaz(u.prikaz) + (u.poznamka ? `<div class="str-pozn">${e(u.poznamka)}</div>` : '')
      + (u.analyza && (d.aktualizacie || {}).dostupna ? `<div class="str-akcia str-an-pri">${tlacidloA(Tx('🔍 Najprv analyzuj aktualizácie'))}<span class="cen-note">${Tx('Nič neinštaluje – výsledok je v karte „Analýza aktualizácií systému“ nižšie.')}</span></div>` : '') + '</div>').join('')
      + `<div class="str-veta">${Tx('Táto obrazovka nič nespúšťa ani neaktualizuje. Príkaz si skopíruj a spusti sám v príkazovom riadku tohto počítača; príkazy so slovom sudo spúšťa správca systému.')}</div>`;
    return h + '</div>';
  }
  /* Analýza aktualizácií: tlačidlo, posledná analýza (verdikt pravidiel, skupiny, postup, príkazy, zhrnutie AI), odoslanie, história. */
  function tlacidloA(text){ return `<button class="btn btn-ai str-btn" data-str-an="analyza"${S.beziA ? ' disabled' : ''}>${S.beziA === 'analyza' ? Tx('Analyzujem… (môže trvať aj minútu)') : e(text)}</button>`; }
  function skupina(s){
    if (!s.pocet) return `<div class="str-an-sk str-sivy">${e(s.nazov)}: 0</div>`;
    return `<details class="str-an-sk"><summary><b>${e(s.nazov)}: ${e(s.pocet)}</b></summary><div class="str-veta">${e(s.veta)}</div><ul class="str-zoznam">`
      + s.baliky.map(b => `<li><code>${e(b.meno)}</code>${b.z || b.na ? ' ' + e(b.z || '—') + ' → ' + e(b.na || '—') : ''}${b.pozn ? ` <span class="str-veta">– ${e(b.pozn)}</span>` : ''}</li>`).join('') + '</ul></details>';
  }
  function analyzaKarta(d){
    const a = d.aktualizacie;
    if (!d.nastavene || !a) return '';
    let h = `<div class="case-card str-karta str-an"><div class="str-h">${Tx('Analýza aktualizácií systému')}</div>`;
    if (!a.dostupna) return h + `<div class="str-veta str-sivy">${e(a.veta)}</div></div>`;
    h += `<div class="str-akcia">${tlacidloA(Tx('🔍 Analyzuj aktualizácie'))}<span class="cen-note">${e(a.veta)}</span></div>` + (S.spravaA ? `<div class="str-sprava">${e(S.spravaA)}</div>` : '');
    const p = a.posledna;
    if (!p) return h + `<div class="str-veta">${Tx('Zatiaľ žiadna analýza.')}</div></div>`;
    const v = p.verdikt || {};
    h += `<div class="str-zhr str-zhr-${VSTAV[v.kluc] || 'neviem'}"><div class="str-zhr-veta">${Tx('${1} Verdikt: ${e(v.text)}', {1: VZNAK[v.kluc] || '⚪', 'e(v.text)': e(v.text)})}</div>`
      + (v.dovody || []).map(x => `<div class="str-veta">${e(x)}</div>`).join('')
      + `<div class="cen-note">${Tx('Analýza z ${1} · trvala ${e(cislo(p.trvanie_s))} s · čaká balíkov: ${e(p.cakaju)}. Verdikt určujú pevné pravidlá, nie AI.', {1: e(String(p.cas || '').slice(0, 16)), 'e(cislo(p.trvanie_s))': e(cislo(p.trvanie_s)), 'e(p.cakaju)': e(p.cakaju)})}</div></div>`;
    h += (p.skupiny || []).map(skupina).join('');
    h += `<div class="str-r"><div class="str-n">${Tx('Odhad výpadku')}</div><div class="str-v">${e(p.vypadok)}</div></div>`
      + `<div class="str-r"><div class="str-n">${Tx('Odporúčaný postup')}</div><div class="str-v"><ol class="str-zoznam">${(p.postup || []).map(x => `<li>${e(x)}</li>`).join('')}</ol>`
      + (p.prikazy || []).map(x => `<div class="str-veta">${e(x.popis)}:</div>` + prikaz(x.prikaz)).join('')
      + ((p.prikazy || []).length ? `<div class="str-veta">${Tx('Príkazy sa len ukazujú – obrazovka ich nespúšťa.')}</div>` : '') + '</div></div>';
    h += `<div class="str-r"><div class="str-n">${Tx('Zhrnutie AI')}</div><div class="str-v">${p.ai && p.ai.ok ? e(p.ai.text) + (p.ai.poznamka ? ` <span class="str-sivy">${e(p.ai.poznamka)}</span>` : '') : `<span class="str-sivy">${Tx('Zhrnutie AI chýba: ${1}. Správa vyššie je z pevných pravidiel a platí aj bez neho.', {1: e((p.ai || {}).dovod || Tx('dôvod nie je známy'))})}</span>`}</div></div>`;
    h += `<div class="str-veta">${e((p.zoznamy || {}).veta || '')}${p.nasucho && !p.nasucho.ok ? ' ⚠️ ' + e(p.nasucho.veta) : ''}${p.restart_caka ? ' ' + e(p.restart_caka) : ''}</div>`;
    h += `<div class="str-akcia str-an-tg"><button class="btn btn-ghost str-btn" data-str-an="analyza_tg"${S.beziA ? ' disabled' : ''}>${S.beziA === 'analyza_tg' ? Tx('Posielam…') : Tx('📨 Pošli mi na Telegram')}</button>`
      + `<span class="cen-note">${p.odoslane ? Tx('Naposledy odoslaná ') + e(String(p.odoslane.cas || '').slice(0, 16)) + '.' : Tx('Pošle túto správu správcovi rovnakou cestou ako upozornenia stroja.')}</span></div>`;
    if ((a.historia || []).length) h += `<details class="str-an-sk"><summary>${Tx('Predošlé analýzy (uchováva sa posledných ${e(a.uchovava)})', {'e(a.uchovava)': e(a.uchovava)})}</summary><ul class="str-zoznam">`
      + a.historia.map(x => `<li>${Tx('${e(x.cas)} – ${1} ${e(x.text)} · čakalo ${e(x.cakaju)}', {'e(x.cas)': e(x.cas), 1: VZNAK[x.verdikt] || '⚪', 'e(x.text)': e(x.text), 'e(x.cakaju)': e(x.cakaju)})}</li>`).join('') + '</ul></details>';
    return h + '</div>';
  }
  function zmeny(d){
    if (!d.sken || !Array.isArray(d.zmeny)) return '';
    return `<div class="case-card str-karta"><div class="str-h">${Tx('Zmeny na stroji')}</div>` + ((d.zmeny || []).length
      ? d.zmeny.map(z => `<div class="str-zm"><span class="str-zm-cas">${e(z.cas)}</span> · <b>${e(z.udalost)}</b><ul>${(z.polozky || []).map(x => `<li>${e(x)}</li>`).join('')}</ul></div>`).join('')
      : `<div class="str-veta">${Tx('Zatiaľ žiadny záznam o zmene.')}</div>`) + `<div class="str-veta">${Tx('Čo sa na počítači zmenilo medzi skenmi (verzie programov, jadro systému, pamäť…). Najnovšie navrchu.')}</div></div>`;
  }

  function upozornenia(d){
    const u = d.upozornenia;
    return u && u.veta ? `<div class="cen-note str-upoz">🔔 ${e(u.veta)}${u.posledne ? ' ' + e(u.posledne) : ''}${u.pokus ? ' ⚠️ ' + e(u.pokus) : ''}</div>` : '';
  }

  function overenie(d){
    const o = d.overenie_verzii;
    return o && o.veta ? `<div class="cen-note str-upoz">🌐 ${e(o.veta)}${o.posledne ? ' ' + e(o.posledne) : ''}</div>` : '';
  }

  function ulohy(d){
    const u = d.ulohy;
    return u && u.veta ? `<div class="cen-note str-upoz">⏱ ${e(u.veta)} <button class="btn btn-ghost btn-sm" data-view="mod:automatizacia">${Tx('Otvoriť Automatizáciu')}</button></div>` : '';
  }

  /* Grafy za 14 a 90 dní: kresba z čísel služby (ui/grafy.js); čísla pod grafom nesú údaj aj bez kresby. */
  const den = x => { const m = /^\d{4}-(\d{2})-(\d{2})$/.exec(x || ''); return m ? I18N.den(new Date(+m[0].slice(0, 4), +m[1] - 1, +m[2])) : ''; };
  function cisla(rad, dni, j){
    const k = rad.map((v, i) => v == null ? -1 : i).filter(i => i >= 0), h = k.map(i => rad[i]), f = v => cislo(v) + (j ? ' ' + j : '');
    return Tx('${den(dni[k[0]])} ${f(h[0])} → ${den(dni[k[k.length - 1]])} ${f(h[h.length - 1])} · najmenej ${f(Math.min(...h))} · najviac ${f(Math.max(...h))}', {'den(dni[k[0]])': den(dni[k[0]]), 'f(h[0])': f(h[0]), 'den(dni[k[k.length - 1]])': den(dni[k[k.length - 1]]), 'f(h[h.length - 1])': f(h[h.length - 1]), 'f(Math.min(...h))': f(Math.min(...h)), 'f(Math.max(...h))': f(Math.max(...h))});
  }
  function grafy(d){
    const g = d.grafy, G = typeof window !== 'undefined' && window.Grafy;
    if (!d.sken || !g || !Array.isArray(g.okna)) return '';
    const jeden = (o, p) => { const rad = (o.rady || {})[p.kluc];
      return `<div class="str-g"><div class="str-g-n">${e(p.nazov)}</div>` + (rad ? (G ? `<div class="vy-graf">${G.ciara(rad, { dni: o.datumy, nazov: e(p.nazov) })}</div>` : '')
        + `<div class="str-veta">${e(cisla(rad, o.datumy, p.jednotka))}</div>` : `<div class="str-veta">${Tx('Zatiaľ málo údajov.')}</div>`) + '</div>'; };
    return `<div class="case-card str-karta str-grafy"><div class="str-h">${Tx('Vývoj za 14 a 90 dní')}</div>` + g.okna.map(o =>
      `<div class="str-g-okno"><div class="str-g-h">${Tx('Posledných ${e(o.dni)} dní <span class="str-veta">· dní so skenom: ${e(o.merani)}</span>', {'e(o.dni)': e(o.dni), 'e(o.merani)': e(o.merani)})}</div>`
      + (o.veta || !o.rady ? `<div class="str-veta">${e(o.veta || Tx('Zatiaľ málo údajov.'))}</div>` : '<div class="str-g-rad">' + (g.popisy || []).map(p => jeden(o, p)).join('') + '</div>') + '</div>').join('')
      + `<div class="str-veta">${Tx('Jeden údaj na deň z denných súborov skenu; deň bez skenu graf vynechá. Mierka grafu začína nulou.')}</div></div>`;
  }

  /* Čistá logika (test): celá obrazovka z odpovede služby GET /api/stroj. */
  function html(d){
    if (!d || !d.ok) return `<div class="cen-note">${Tx('Údaje o počítači sa nepodarilo načítať')}` + (d && d.error ? ' (' + e(d.error) + ')' : '') + '.</div>';
    const c = d.celkovo || { stav: 'neviem', veta: '' };
    let h = `<div class="str-zhr str-zhr-${e(c.stav)}"><div class="str-zhr-veta">${ZNAK[c.stav] || '⚪'} ${e((TEXT[c.stav] || '').replace(/^./, x => x.toUpperCase()))} – ${e(c.veta)}</div>`;
    if (d.sken) h += `<div class="cen-note">${Tx('Posledný sken: ${e(d.sken.cas)} (${1}) · spustil: ${2} · trval ${e(cislo(d.sken.trvanie_s))} s', {'e(d.sken.cas)': e(d.sken.cas), 1: e((d.vek || {}).text || ''), 2: e(ZDROJ[d.sken.zdroj] || d.sken.zdroj || Tx('neznáme')), 'e(cislo(d.sken.trvanie_s))': e(cislo(d.sken.trvanie_s))})}</div>`;
    if (d.poznamka) h += `<div class="cen-note">${e(d.poznamka)}</div>`;
    h += upozornenia(d) + overenie(d) + ulohy(d) + '</div>';
    if ((d.chyby_nastaveni || []).length) h += `<div class="str-chyby">${Tx('<b>Chyba v nastavení modulu</b> (súbor nastavení inštalácie):')}<ul>` + d.chyby_nastaveni.map(x => `<li>${e(x)}</li>`).join('') + '</ul></div>';
    if (d.ako_zapnut) h += `<div class="case-card str-karta"><div class="str-h">${Tx('Ako sken zapnúť')}</div><div class="str-veta">${e(d.ako_zapnut)}</div></div>`;
    h += ukony(d);
    h += analyzaKarta(d);
    h += tlacidlo(d);
    const riadky = (d.sken && d.sken.riadky) || [];
    for (const sk of SKUPINY.concat([...new Set(riadky.map(r => r.skupina))].filter(x => !SKUPINY.includes(x)))) {
      const rs = riadky.filter(r => r.skupina === sk);
      if (!rs.length) continue;
      h += `<div class="case-card str-karta"><div class="str-h">${e(SKUPINA[sk] || sk)}</div>` + rs.map(r =>
        `<div class="str-r"><div class="str-n">${e(r.nazov)}</div><div class="str-v"><span class="str-hod${r.stav === 'neviem' ? ' str-sivy' : ''}">${e(r.hodnota)}</span> ${znacka(r.stav)}<div class="str-veta">${e(r.veta)}</div>${navyse(r)}</div></div>`).join('') + '</div>';
    }
    h += zmeny(d);
    h += grafy(d);
    if (d.sken) {
      h += `<div class="case-card str-karta"><div class="str-h">${Tx('Prahy, ktoré práve platia')}</div><ul class="str-zoznam">` + (d.prahy || []).map(prah).join('') + '</ul>'
        + `<div class="str-veta">${Tx('Prahy sa menia len v súbore nastavení inštalácie (kľúč stroj.prahy), nie z obrazovky.')}</div></div>`;
      h += `<div class="case-card str-karta"><div class="str-h">${Tx('História (posledných ${(d.historia || []).length} dní so skenom, uchováva sa ${e(d.historia_dni)} dní)', {'(d.historia || []).length': (d.historia || []).length, 'e(d.historia_dni)': e(d.historia_dni)})}</div>`
        + ((d.historia || []).length ? d.historia.map(x => `<div class="str-r"><div class="str-n">${e(x.datum)}</div><div class="str-v">${znacka(x.stav)} `
          + `<span class="str-hod">${Tx('disk ${1}${2} · dostupná pamäť ${3}', {1: x.disk_pct == null ? Tx('nezistené') : e(I18N.percent(pct(x.disk_pct))), 2: x.volne == null ? '' : Tx(' (voľné ') + e(velkost(x.volne)) + ')', 3: x.pamat_pct == null ? Tx('nezistené') : e(I18N.percent(pct(x.pamat_pct)))})}</span></div></div>`).join('')
          : `<div class="str-veta">${Tx('Zatiaľ žiadny denný súbor.')}</div>`) + '</div>';
    }
    h += `<div class="case-card str-karta"><div class="str-h">${Tx('Čo sa bez práv správcu systému zistiť nedá')}</div><div class="str-veta">` + e((d.bez_prav || []).join('; ')) + `${Tx('. Tieto veci obrazovka neukazuje – nie preto, že sú v poriadku.')}</div></div>`;
    return h;
  }

  function kresli(){ const root = document.getElementById('strojPohlad'); if (root) root.innerHTML = HLAVA + html(S.d); }
  async function nacitaj(){
    S.d = await fetch('/api/stroj').then(r => r.json()).catch(() => ({ ok: false, error: Tx('bez spojenia') }));
    kresli();
  }
  async function sken(){
    if (S.bezi) return;
    S.bezi = true; S.sprava = ''; kresli();
    const d = await fetch('/api/stroj', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'sken' }) }).then(r => r.json()).catch(() => ({ ok: false, error: Tx('bez spojenia so službou') }));
    S.bezi = false;
    if (d && d.ok) { S.d = d; S.sprava = (d.sken_vysledok || {}).veta || ''; } else S.sprava = '⚠️ ' + ((d && d.error) || Tx('sken sa nepodaril'));
    kresli();
  }
  /* „Analyzuj aktualizácie“ (akcia analyza) a „Pošli mi na Telegram“ (akcia analyza_tg) – služba nič neinštaluje. */
  async function analyza(akcia){
    if (S.beziA) return;
    S.beziA = akcia; S.spravaA = ''; kresli();
    const d = await fetch('/api/stroj', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: akcia }) }).then(r => r.json()).catch(() => ({ ok: false, error: Tx('bez spojenia so službou') }));
    S.beziA = '';
    if (d && d.ok) { S.d = d; const v = d.analyza_vysledok || {}; S.spravaA = (v.ok ? '' : '⚠️ ') + (v.veta || ''); } else S.spravaA = '⚠️ ' + ((d && d.error) || Tx('analýza sa nepodarila'));
    kresli();
  }
  async function whoami(){
    const d = await fetch('/api/auth/me').then(r => r.json()).catch(() => null);
    S.admin = !!(d && d.user && d.user.role === 'admin');
    if (S.admin && typeof renderRail === 'function') { try { renderRail(); } catch (x) { /* menu sa doplní pri najbližšom prekreslení */ } }
  }
  async function mount(){
    if (S.admin === null) await whoami();
    const root = document.getElementById('strojPohlad'); if (!root) return;
    if (!S.admin) { root.innerHTML = HLAVA + `<div class="cen-note">${Tx('Túto časť vidí len správca.')}</div>`; return; }
    S.sprava = '';
    await nacitaj();
  }

  /* Skopíruje príkaz do schránky (nič nespúšťa). Bez prístupu k schránke (stránka mimo https) ostane príkaz označiteľný v riadku. */
  async function kopiruj(b){
    const text = b.getAttribute ? b.getAttribute('data-str-kopia') : '';
    let ok = false;
    try { if (typeof navigator !== 'undefined' && navigator.clipboard && text) { await navigator.clipboard.writeText(text); ok = true; } } catch (x) { ok = false; }
    b.textContent = ok ? Tx('✓ Skopírované') : Tx('Označ príkaz a skopíruj ručne');
    setTimeout(() => { b.textContent = Tx('📋 Kopírovať'); }, 2500);
    return ok;
  }

  if (typeof document !== 'undefined' && typeof fetch === 'function') {
    document.addEventListener('click', ev => {
      const b = ev.target && ev.target.closest && ev.target.closest('[data-str-act="sken"]'); if (b) { sken(); return; }
      const a = ev.target && ev.target.closest && ev.target.closest('[data-str-an]'); if (a) { analyza(a.getAttribute('data-str-an')); return; }
      const k = ev.target && ev.target.closest && ev.target.closest('[data-str-kopia]'); if (k) kopiruj(k);
    });
    whoami();
  }
  const api = { navItem, view, mount, html, sken, analyza, kopiruj, state: S };
  if (typeof window !== 'undefined') window.Stroj = api;
  if (typeof module !== 'undefined') module.exports = api;
  // Poradie načítania: tento súbor je na stránke až za štartom aplikácie. Pohľad otvorený z dlaždice Portálu (#view:stroj) sa preto
  // pri štarte vykreslil bez neho – tu sa vykreslí znova (rovnaký dôvod ako oprava z 19. 11. 2026 v ui/app_moduly.js).
  if (typeof state !== 'undefined' && state && state.view === 'stroj' && typeof renderCenter === 'function') { try { renderCenter(); } catch (x) { /* nič */ } }
})();
