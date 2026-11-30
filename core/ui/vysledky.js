/* ui/vysledky.js — modul 📊 Výsledky (20. 11. 2026, plán modulu Výsledky v1, kroky 3 až 5).
   - view `mod:vysledky` (položku menu dodáva /api/modules z manifestu src/mods/vysledky/manifest.py; zapojenie: app_moduly.js viewModule, app.js renderCenter)
   - Navrchu VÝSTUPY (štyri karty: spracované e-maily, navrhnuté odpovede, odoslané odpovede, automaticky vyriešené), pod nimi STAV A MODULY.
   - Prepínač Moje / Systém vidí len správca (služba pohľad Systém inému účtu nevydá); obdobie 7 / 30 / 90 dní.
   - Len počty. Chýbajúci údaj = „bez údajov“, nikdy nula; číslo počítané od neskoršieho dňa má poznámku „od …“.
   - Druhá vrstva (krok 5): tlačidlo „Podrobnosti“ pri module otvorí jeho ukazovatele zvlášť, každý s grafom za 90 dní
     (Vysledky.podrobnosti nad odpoveďou služby za obdobie 90). Rozpad po ľuďoch („Po ľuďoch“) sa ukáže len vtedy, keď ho služba
     vydá (správca, pohľad Systém, zapnutý vypínač inštalácie) – poradie určuje služba (číslo účtu), obrazovka ho nikdy netriedi.
   Vysledky.model(d) skladá z odpovede služby karty a riadky ako obyčajné údaje – používa ho aj mobil (ui/m/m_vysledky.js),
   aby obe obrazovky ukazovali to isté. Grafy kreslí ui/grafy.js.
   Služba: GET /api/vysledky?pohlad=moje|system&obdobie=7|30|90 (src/api/routes_vysledky.py). Bez knižníc a bez globálov z app.js. */
window.Vysledky = (function(){
  const P = { pohlad: 'moje', obdobie: 7, d: null, chyba: '', pod: '', d90: null };   // pod = modul s otvorenými podrobnosťami; d90 = odpoveď za 90 dní pre ne
  const BEZ = Tx('bez údajov');
  const root = () => document.getElementById('vyRoot');
  const cislo = n => n == null ? BEZ : Number(n).toLocaleString(I18N.loc);
  const datum = d => { const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d || ''); return m ? I18N.den(new Date(+m[1], +m[2] - 1, +m[3]), true) : ''; };
  const plus = (...xs) => xs.every(x => x == null) ? null : xs.reduce((a, x) => a + (x || 0), 0);
  const ROZPAD = { zapnuty: Tx('zapnutý – používatelia to na svojej obrazovke vidia'), vypnuty: Tx('vypnutý'),
    nenastaveny: Tx('nie je nastavený (berie sa ako vypnutý)'), neplatny: Tx('má neplatnú hodnotu (berie sa ako vypnutý; platí len true alebo false)') };

  // podrobnosti modulov: [názov, kľúče prvého radu, kľúče druhého radu, názov prvého, názov druhého]
  const CA = [Tx('človek'), Tx('automat')], dvoj = (n, a) => [n, [`posta_${a}_clovek`], [`posta_${a}_automat`], ...CA];
  const POD = {
    posta: [[Tx('Prijaté e-maily (približne)'), ['maily_prijate']], dvoj(Tx('Prečítané'), 'precitane'), dvoj(Tx('Vybavené'), 'vybavene'), dvoj(Tx('Archivované'), 'archivovane'), dvoj(Tx('Zmazané'), 'zmazane'),
      [Tx('Pravidlá pošty'), ['pravidla_posty']], [Tx('Chyby pravidiel pošty'), ['pravidla_posty_chyby']]],
    skupiny: [[Tx('Nové skupiny'), ['skupiny_nove']], [Tx('Automatika skupín – e-maily'), ['skupiny_automatika']]],
    pripady: [[Tx('Vyriešené prípady'), ['pripady_clovek'], ['pripady_automat'], ...CA], [Tx('Automaticky vykonané kroky prípadov'), ['kroky_automat']]],
    ulohy: [[Tx('Nové úlohy'), ['ulohy_rucne'], ['ulohy_ai'], Tx('ručne'), 'AI']],
    spravy: [[Tx('E-mail'), ['spravy_email_dnu'], ['spravy_email_von'], Tx('dnu'), Tx('von')], ['Telegram', ['spravy_tg_dnu'], ['spravy_tg_von'], Tx('dnu'), Tx('von')], [Tx('Hlasové správy'), ['hlasove']], [Tx('Chyby odoslania'), ['tg_chyby']]],
    poistka: [[Tx('Povolené a zamietnuté'), ['poistka_povolene'], ['poistka_zamietnute'], Tx('povolené'), Tx('zamietnuté')], [Tx('Systémové správy'), ['poistka_systemove']]],
    aimotor: [[Tx('Dopyty'), ['ai_dopyty']], [Tx('Chyby'), ['ai_chyby']]],
    rutiny: [[Tx('Behy'), ['rutiny_behy']], [Tx('Behy s chybou'), ['rutiny_chyby']]],
  };
  const NAZVY = { posta: Tx('Pošta'), skupiny: Tx('Skupiny'), pripady: Tx('Prípady'), ulohy: Tx('Úlohy'), spravy: Tx('Správy'), poistka: Tx('Poistka'), aimotor: Tx('AI motor'), rutiny: Tx('Rutiny') };
  /* Podrobnosti jedného modulu z odpovede služby za obdobie 90 → karty v tom istom tvare ako výstupy (jeden ukazovateľ = jedna karta). */
  function podrobnosti(d, kluc){
    const u = (d && d.u) || {}, dni = (d && d.dni) || [], zac = dni[0] || '';
    const s = (kluce, pole) => plus(...kluce.map(k => (u[k] || {})[pole]));
    const rad = kluce => dni.map((_, i) => plus(...kluce.map(k => ((u[k] || {}).rad || [])[i])));
    return { nadpis: NAZVY[kluc] || '', karty: (POD[kluc] || []).filter(x => x[1].concat(x[2] || []).some(k => u[k])).map(([nazov, a, b, na, nb]) => {
      const vs = a.concat(b || []), od = vs.map(k => (u[k] || {}).od).filter(o => o && o > zac).sort().pop();
      return { nadpis: nazov, hlava: [[Tx('dnes'), s(vs, 'dnes')], [Tx('7 dní'), s(vs, 'd7')], [Tx('30 dní'), s(vs, 'd30')], [Tx('90 dní'), s(vs, 'd90')], [Tx('celkom'), s(vs, 'celkom')]],
        graf: { typ: 'stlpce', rad: rad(a), rad2: b ? rad(b) : undefined, nazov: na || nazov.toLowerCase(), nazov2: nb },
        riadky: b ? [Tx('za 90 dní: ${na} ${1} · ${nb} ${2}', {na: na, 1: cislo(s(a, 'd90')), nb: nb, 2: cislo(s(b, 'd90'))})] : [], pozn: od ? Tx('Počíta sa od ${datum(od)}; skôr je bez údajov.', {'datum(od)': datum(od)}) : '' };
    }) };
  }

  function model(d){
    const u = d.u || {}, st = d.stav || {}, okno = 'd' + d.obdobie, system = d.pohlad === 'system', zac = (d.dni || [])[0] || '';
    const h = (k, pole) => (u[k] || {})[pole || okno];
    const s = (kluce, pole) => plus(...kluce.map(k => h(k, pole)));
    const rad = kluce => (d.dni || []).map((_, i) => plus(...kluce.map(k => ((u[k] || {}).rad || [])[i])));
    const od = kluce => { const x = kluce.map(k => (u[k] || {}).od).filter(o => o && o > zac).sort().pop(); return x ? Tx('od ${datum(x)}', {'datum(x)': datum(x)}) : ''; };
    const t = (nazov, kluce) => { const o = od(kluce); return `${nazov} ${cislo(s(kluce))}${o ? ` (${o})` : ''}`; };
    const hlava = kluce => [[Tx('dnes'), s(kluce, 'dnes')], [Tx('${d.obdobie} dní', {'d.obdobie': d.obdobie}), s(kluce)], ...(d.obdobie === 30 ? [] : [[Tx('30 dní'), s(kluce, 'd30')]]), [Tx('celkom'), s(kluce, 'celkom')]];
    const stav = k => cislo(st[k]);
    const MAILY = ['maily_clovek', 'maily_automat'], NAVRHY = ['navrhy_pouzivatel', 'navrhy_auto'], ODOSLANE = ['odoslane_clovek', 'odpovede_automat'];
    const AUTO = ['pripady_automat', 'kroky_automat', 'ulohy_ai', 'odpovede_automat', 'skupiny_automatika', 'pravidla_posty'];
    const mc = h('maily_clovek'), ma = h('maily_automat'), ms = plus(mc, ma);
    const karty = [
      { nadpis: Tx('Spracované e-maily'), hlava: hlava(MAILY), graf: { typ: 'stlpce', rad: rad(['maily_clovek']), rad2: rad(['maily_automat']), nazov: Tx('človek'), nazov2: Tx('automat') },
        pasik: ms ? [{ nazov: Tx('človek'), hodnota: mc }, { nazov: Tx('automat'), hodnota: ma }] : null,
        riadky: [ms ? Tx('z toho vybavil automat ${Math.round((ma || 0) / ms * 100)} %', {'Math.round((ma || 0) / ms * 100)': Math.round((ma || 0) / ms * 100)}) : '', t(Tx('človek'), ['maily_clovek']) + ' · ' + t(Tx('automat'), ['maily_automat']), t(Tx('prijaté e-maily (približne)'), ['maily_prijate'])].filter(Boolean),
        pozn: Tx('E-mail sa počíta v každom dni, keď bol prečítaný, vybavený, archivovaný alebo zmazaný.') },
      { nadpis: Tx('Navrhnuté odpovede'), hlava: hlava(NAVRHY), graf: { typ: 'stlpce', rad: rad(NAVRHY), nazov: Tx('návrhy') },
        riadky: [t(system ? Tx('pre používateľov') : Tx('pre teba'), ['navrhy_pouzivatel']) + ' · ' + t(Tx('osobám v automatickom režime'), ['navrhy_auto']),
          t(Tx('odoslané bez úpravy'), ['navrhy_prijate']) + ' · ' + t(Tx('upravené'), ['navrhy_upravene']) + ' · ' + t(Tx('zahodené'), ['navrhy_zahodene'])] },
      { nadpis: Tx('Odoslané odpovede'), hlava: hlava(ODOSLANE), graf: { typ: 'stlpce', rad: rad(['odoslane_clovek']), rad2: rad(['odpovede_automat']), nazov: Tx('človek'), nazov2: Tx('automat') },
        riadky: [t(Tx('človek'), ['odoslane_clovek']) + ' · ' + t(Tx('automat'), ['odpovede_automat']),
          t(Tx('e-mail'), ['odoslane_k_email']) + ' · ' + t('Telegram', ['odoslane_k_tg']) + ' · ' + t(Tx('Správy'), ['odoslane_k_chat']) + ' · ' + t(Tx('hlasom'), ['odoslane_hlas'])] },
      { nadpis: Tx('Automaticky vyriešené'), siroka: true, hlava: hlava(AUTO), graf: { typ: 'ciara', rad: rad(AUTO), nazov: Tx('spolu za deň') },
        riadky: [t(Tx('prípady'), ['pripady_automat']) + ' · ' + t(Tx('kroky prípadov'), ['kroky_automat']) + ' · ' + t(Tx('úlohy vytvorené AI'), ['ulohy_ai']) + ' · ' + t(Tx('automatické odpovede'), ['odpovede_automat']),
          t(Tx('automatika skupín – e-maily'), ['skupiny_automatika']) + ' · ' + t(Tx('pravidlá pošty'), ['pravidla_posty']) + (system ? ' · ' + t(Tx('rutiny – behy'), ['rutiny_behy']) + Tx(' (${1} s chybou)', {1: cislo(h('rutiny_chyby'))}) : '')],
        pozn: system ? Tx('Graf a súčet sú bez behov rutín.') : '' },
    ];
    const kto = a => `${cislo(h(`posta_${a}_clovek`))} | ${cislo(h(`posta_${a}_automat`))}`;
    const sekcie = [
      [Tx('Pošta'), [Tx('schránky ${1}', {1: stav('schranky')}), t(Tx('prijaté (približne)'), ['maily_prijate']), Tx('prečítané ${1}', {1: kto('precitane')}), Tx('vybavené ${1}', {1: kto('vybavene')}), Tx('archivované ${1}', {1: kto('archivovane')}), Tx('zmazané ${1}', {1: kto('zmazane')}), Tx('(človek | automat)')], null, 'posta'],
      [Tx('Skupiny'), [Tx('skupiny ${1}', {1: stav('skupiny')}), Tx('automatizované: zapnuté ${1} | skúšobné ${2}', {1: stav('skupiny_auto_zapnute'), 2: stav('skupiny_auto_skusobne')}), t(Tx('nové za obdobie'), ['skupiny_nove'])], null, 'skupiny'],
      [Tx('Prípady'), [Tx('spolu ${1}', {1: stav('pripady_spolu')}), Tx('otvorené ${1}', {1: stav('pripady_otvorene')}), Tx('vyriešené ${1}', {1: stav('pripady_vyriesene')}), Tx('sledované ${1}', {1: stav('pripady_sledovane')}), Tx('sledované domény ${1}', {1: stav('sledovane_domeny')}), Tx('sledované adresy ${1}', {1: stav('sledovane_adresy')}), t(Tx('vyriešené človekom za obdobie'), ['pripady_clovek'])], null, 'pripady'],
      [Tx('Úlohy'), [Tx('otvorené ${1}', {1: stav('ulohy_otvorene')}), Tx('dokončené ${1}', {1: stav('ulohy_dokoncene')}), Tx('vytvorené AI ${1} | ručne ${2}', {1: stav('ulohy_ai'), 2: stav('ulohy_rucne')}), t(Tx('nové ručne za obdobie'), ['ulohy_rucne'])], null, 'ulohy'],
    ];
    if ((d.moduly || {}).msg) sekcie.push([Tx('Správy'), [Tx('e-mail dnu ${1} | von ${2}', {1: cislo(h('spravy_email_dnu')), 2: cislo(h('spravy_email_von'))}), Tx('Telegram dnu ${1} | von ${2}', {1: cislo(h('spravy_tg_dnu')), 2: cislo(h('spravy_tg_von'))}), t(Tx('hlasové správy'), ['hlasove']), t(Tx('chyby odoslania'), ['tg_chyby'])], null, 'spravy']);
    const lenSystem = [];
    if (system) {
      const dop = h('ai_dopyty'), ucely = Object.keys(u).filter(k => k.startsWith('ai_ucel_') && h(k)).map(k => `${k.slice(8).replace(/_/g, ' ')} ${cislo(h(k))}`);
      const l = d.ludia || {};
      lenSystem.push(
        [Tx('Poistka'), [t(Tx('povolené'), ['poistka_povolene']), t(Tx('zamietnuté'), ['poistka_zamietnute']), t(Tx('systémové správy'), ['poistka_systemove'])], null, 'poistka'],
        [Tx('AI motor'), [t(Tx('dopyty'), ['ai_dopyty']), dop ? Tx('priemerné trvanie ${1} s', {1: I18N.desatinne((h('ai_trvanie_ms') / dop / 1000).toFixed(1))}) : Tx('priemerné trvanie ${BEZ}', {BEZ: BEZ}), t(Tx('chyby'), ['ai_chyby']), ucely.length ? Tx('podľa účelu: ') + ucely.join(', ') : ''], null, 'aimotor'],
        [Tx('Rutiny'), [Tx('zapnuté ${1}', {1: stav('rutiny_zapnute')}), t(Tx('behy'), ['rutiny_behy']), t(Tx('chyby'), ['rutiny_chyby'])], { text: Tx('Otvoriť Automatizáciu'), href: '/?full=1#mod:automatizacia' }, 'rutiny'],
        [Tx('Ľudia'), [Tx('účty ${1}', {1: stav('pouzivatelia')}), Tx('aktívni používatelia dnes ${cislo(l.dnes)} | 7 dní ${cislo(l.d7)} | 30 dní ${cislo(l.d30)}', {'cislo(l.dnes)': cislo(l.dnes), 'cislo(l.d7)': cislo(l.d7), 'cislo(l.d30)': cislo(l.d30)}), t(Tx('neúspešné prihlásenia'), ['prihlasenia_neuspesne']), Tx('rozpad po ľuďoch: ${ROZPAD[d.rozpad_po_ludoch] || BEZ}', {'ROZPAD[d.rozpad_po_ludoch] || BEZ': ROZPAD[d.rozpad_po_ludoch] || BEZ})]]);
    }
    const su = d.suhrn || {}, varovania = [];
    if (!su.prvy_den) varovania.push(Tx('Denný súhrn ešte nebežal – vidno len dnešné čísla.'));
    else if (su.chybajuce_dni) varovania.push(Tx('Denný súhrn chýba za ${su.chybajuce_dni} dní – súčty za obdobie sú neúplné.', {'su.chybajuce_dni': su.chybajuce_dni}));
    if (!system && d.rozpad_po_ludoch === 'zapnuty') varovania.push(Tx('Správca tejto inštalácie má zapnutý rozpad výsledkov po ľuďoch – vidí aj tvoje počty výstupov (spracované e-maily, navrhnuté a odoslané odpovede, automaticky vyriešené).'));
    const pl = system ? d.po_ludoch : null, hp = (c, kluce) => cislo(plus(...kluce.map(k => ((c.u || {})[k] || {})[okno])));
    const poLudoch = pl && Array.isArray(pl.ludia) ? { veta: Tx('Počty výstupov za ${d.obdobie} dní. Poradie je podľa čísla účtu, nie podľa výsledkov. Každý z týchto používateľov má na svojej obrazovke vetu, že je rozpad zapnutý.', {'d.obdobie': d.obdobie}),
      bezModulu: pl.bez_modulu ? Tx('Účty bez prideleného modulu Výsledky (${cislo(pl.bez_modulu)}) v rozpade nie sú – vetu o zapnutí by nevideli.', {'cislo(pl.bez_modulu)': cislo(pl.bez_modulu)}) : '',
      ludia: pl.ludia.map(c => ({ meno: String(c.meno || ''), riadky: [Tx('spracované e-maily: človek ${1} | automat ${2}', {1: hp(c, ['maily_clovek']), 2: hp(c, ['maily_automat'])}), Tx('navrhnuté odpovede ${hp(c, NAVRHY)}', {'hp(c, NAVRHY)': hp(c, NAVRHY)}),
        Tx('odoslané odpovede: človek ${1} | automat ${2}', {1: hp(c, ['odoslane_clovek']), 2: hp(c, ['odpovede_automat'])}), Tx('automaticky vyriešené ${hp(c, AUTO)}', {'hp(c, AUTO)': hp(c, AUTO)})] })) } : null;
    const k = su.udaje_k ? new Date(su.udaje_k * 1000) : null;
    return { karty, sekcie: sekcie.map(x => ({ nadpis: x[0], riadky: x[1].filter(Boolean), kluc: x[3] || '' })), lenSystem: lenSystem.map(x => ({ nadpis: x[0], riadky: x[1].filter(Boolean), odkaz: x[2] || null, kluc: x[3] || '' })), varovania, poLudoch,
      udajeK: k ? Tx('uzavreté dni k ${den} ${cas}, dnešok priebežne', {den: I18N.den(k), cas: String(k.getHours()).padStart(2, '0') + ':' + String(k.getMinutes()).padStart(2, '0')}) : Tx('len dnešok priebežne'),
      prvyDen: su.prvy_den ? Tx('Počíta sa od ${datum(su.prvy_den)}; staršie obdobie je bez údajov.', {'datum(su.prvy_den)': datum(su.prvy_den)}) : '' };
  }
  function grafSVG(g, dni){
    if (!window.Grafy || !g) return '';
    return g.typ === 'ciara' ? Grafy.ciara(g.rad, { dni, nazov: g.nazov }) : Grafy.stlpce(g.rad, { rad2: g.rad2, dni, nazov: g.nazov, nazov2: g.nazov2 });
  }

  // ── plná obrazovka ──
  const e2 = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const stiahni = (pohlad, obdobie) => fetch(`/api/vysledky?pohlad=${pohlad}&obdobie=${obdobie}`).then(async x => (await x.json().catch(() => null)) || { ok: false, error: 'HTTP ' + x.status }).catch(() => ({ ok: false, error: Tx('sieťová chyba') }));
  async function nacitaj(){
    const pohlad = P.pohlad, obdobie = P.obdobie;
    const r = await stiahni(pohlad, obdobie);
    if (P.pohlad !== pohlad || P.obdobie !== obdobie) return;
    if (r.ok) { P.d = r; P.chyba = ''; } else { P.d = null; P.chyba = r.error || Tx('výsledky sa nepodarilo načítať'); }
    kresli();
    if (P.pod) nacitaj90();
  }
  async function nacitaj90(){                           // podrobnosti kreslia vždy 90 dní; pri období 90 stačí hlavná odpoveď
    const pohlad = P.pohlad;
    if (P.obdobie === 90 || (P.d90 && P.d90.pohlad === pohlad)) return;
    const r = await stiahni(pohlad, 90);
    if (P.pohlad !== pohlad) return;
    P.d90 = { pohlad, d: r.ok ? r : null, chyba: r.ok ? '' : (r.error || Tx('podrobnosti sa nepodarilo načítať')) };
    kresli();
  }
  function podHTML(sekcie){                             // otvorené podrobnosti pod mriežkou, do ktorej modul patrí
    if (!P.pod || !sekcie.some(s => s.kluc === P.pod)) return '';
    const z = P.obdobie === 90 ? { d: P.d } : (P.d90 && P.d90.pohlad === P.pohlad ? P.d90 : null);
    if (!z) return `<div class="vy-pozn">${Tx('Načítavam podrobnosti…')}</div>`;
    if (!z.d) return `<div class="vy-warn">⚠️ ${e2(z.chyba)}</div>`;
    const p = podrobnosti(z.d, P.pod);
    return `<div class="vy-h">${Tx('${e2(p.nadpis)} – podrobnosti <small>každý ukazovateľ zvlášť, graf za 90 dní</small>', {'e2(p.nadpis)': e2(p.nadpis)})}</div>`
      + (p.karty.length ? `<div class="vy-karty">${p.karty.map(k => kartaHTML(k, z.d.dni)).join('')}</div>` : `<div class="vy-pozn">${Tx('Tento modul nemá ukazovatele po dňoch.')}</div>`);
  }
  function kartaHTML(k, dni){
    const legenda = k.graf && k.graf.rad2 ? `<div class="vy-leg"><span><i class="vg-a"></i>${e2(k.graf.nazov)}</span><span><i class="vg-b"></i>${e2(k.graf.nazov2)}</span></div>` : '';
    return `<div class="vy-karta${k.siroka ? ' siroka' : ''}"><div class="vy-nadpis">${e2(k.nadpis)}</div>
      <div class="vy-hlava">${k.hlava.map(([n, v]) => `<span><small>${e2(n)}</small><b class="${v == null ? 'vy-bez' : ''}">${e2(cislo(v))}</b></span>`).join('')}</div>
      <div class="vy-graf">${grafSVG(k.graf, dni)}</div>${legenda}${k.pasik && window.Grafy ? Grafy.pasik(k.pasik) : ''}
      ${k.riadky.map(r => `<div class="vy-r">${e2(r)}</div>`).join('')}${k.pozn ? `<div class="vy-pozn">${e2(k.pozn)}</div>` : ''}</div>`;
  }
  const sekciaHTML = s => `<div class="vy-sek"><b>${e2(s.nadpis)}</b><span>${s.riadky.map(e2).join(' · ')}${s.odkaz ? ` · <a href="${e2(s.odkaz.href)}">${e2(s.odkaz.text)}</a>` : ''}</span>`
    + (s.kluc ? `<button class="vy-viac" data-vy-act="pod" data-val="${e2(s.kluc)}" aria-expanded="${P.pod === s.kluc}">${P.pod === s.kluc ? Tx('Skryť podrobnosti') : Tx('Podrobnosti')}</button>` : '') + '</div>';
  const ludiaHTML = p => `<div class="vy-h">${Tx('Po ľuďoch')}</div><div class="vy-pozn">${e2(p.veta)}${p.bezModulu ? ' ' + e2(p.bezModulu) : ''}</div>
    <div class="vy-sekcie">${p.ludia.map(c => `<div class="vy-sek"><b>${e2(c.meno)}</b>${c.riadky.map(r => `<div>${e2(r)}</div>`).join('')}</div>`).join('')}</div>`;
  function kresli(){
    const r = root(); if (!r) return;
    const d = P.d, chip = (act, val, on, text) => `<button class="chip${on ? ' on' : ''}" data-vy-act="${act}" data-val="${val}">${text}</button>`;
    let h = `<div class="vy-bar">${d && d.smie_system ? `<span class="vy-prep">${chip('pohlad', 'moje', P.pohlad === 'moje', Tx('Moje'))}${chip('pohlad', 'system', P.pohlad === 'system', Tx('Systém'))}</span>` : ''}
      <span class="vy-prep"><small>${Tx('obdobie')}</small>${[7, 30, 90].map(o => chip('obdobie', o, P.obdobie === o, o + Tx(' dní'))).join('')}</span></div>`;
    if (P.chyba) h += `<div class="vy-warn">⚠️ ${e2(P.chyba)}</div>`;
    else if (!d) h += `<div class="muted">${Tx('Načítavam…')}</div>`;
    else {
      const m = model(d);
      h += m.varovania.map(v => `<div class="vy-warn">${e2(v)}</div>`).join('');
      h += `<div class="vy-h">${Tx('Výstupy')} <small>${e2(m.udajeK)}</small></div><div class="vy-karty">${m.karty.map(k => kartaHTML(k, d.dni)).join('')}</div>
        <div class="vy-h">${Tx('Stav a moduly <small>stav je dnešný, ostatné za ${d.obdobie} dní</small>', {'d.obdobie': d.obdobie})}</div><div class="vy-sekcie">${m.sekcie.map(sekciaHTML).join('')}</div>${podHTML(m.sekcie)}`;
      if (m.lenSystem.length) h += `<div class="vy-h">${Tx('Len pohľad Systém')}</div><div class="vy-sekcie">${m.lenSystem.map(sekciaHTML).join('')}</div>${podHTML(m.lenSystem)}`;
      if (m.poLudoch) h += ludiaHTML(m.poLudoch);
      h += `<div class="vy-pozn">${Tx('${e2(m.prvyDen)} Len počty – žiadny obsah správ, adresy ani mená kontaktov.', {'e2(m.prvyDen)': e2(m.prvyDen)})}</div>`;
    }
    r.innerHTML = h;
  }
  function view(m){
    return `<div class="view-head"><div><h1>📊 ${e2((m && m.name) || Tx('Výsledky'))}</h1><div class="sub">${Tx('Čo kancelária spravila.')}</div></div></div><div id="vyRoot" class="vy"></div><div id="vyDennik" class="vy vy-dennik"></div>`;
  }
  const kresliDennik = () => { const k = document.getElementById('vyDennik'); if (k) dennik(k, P.pohlad); };
  function mount(){ if (!root()) return; P.d90 = null; kresli(); nacitaj(); kresliDennik(); }
  if (typeof document !== 'undefined' && document.addEventListener) document.addEventListener('click', e => {
    const b = e.target && e.target.closest && e.target.closest('[data-vy-act]'); if (!b || !root()) return;
    if (b.dataset.vyAct === 'pod') { P.pod = P.pod === b.dataset.val ? '' : (POD[b.dataset.val] ? b.dataset.val : ''); kresli(); if (P.pod) nacitaj90(); return; }
    P.d90 = null;
    if (b.dataset.vyAct === 'pohlad') { P.pohlad = b.dataset.val === 'system' ? 'system' : 'moje'; kresliDennik(); }
    else if (b.dataset.vyAct === 'obdobie') P.obdobie = [7, 30, 90].includes(+b.dataset.val) ? +b.dataset.val : 7;
    P.d = P.d && { ...P.d, _stare: true }; kresli(); nacitaj();
  });
  // ── Denník automatizácií (27. 11. 2026): čo presne ktorá automatizácia kedy urobila – celý systém, po dňoch; dnešok rozbalený.
  //    Jedna kresba pre veľkú obrazovku aj mobil: Vysledky.dennik(kontajner, pohlad). Služba: GET /api/vysledky/dennik (src/modules/vysledky_dennik.py).
  //    Text z dát ide vždy cez textContent. Predmet mailu služba vydá len pri vlastnom maile prihláseného.
  function dennik(kam, pohlad){
    const E = (tag, cls, text) => { const x = document.createElement(tag); if (cls) x.className = cls; if (text != null) x.textContent = text; return x; };
    const api = q => fetch('/api/vysledky/dennik?pohlad=' + pohlad + q).then(async x => (await x.json().catch(() => null)) || { ok: false, error: 'HTTP ' + x.status }).catch(() => ({ ok: false, error: Tx('sieťová chyba') }));
    const F = { kto: 'V', chyby: false };                    // filter kto: V všetko | A automaty | C človek; len chyby
    const STAV = { ok: Tx('v poriadku'), warn: Tx('s výhradou'), error: Tx('chyba'), skipped: Tx('preskočené'), running: Tx('beží') };
    const rozbal = (hlava, telo, otvorene, naOtvorenie) => {
      hlava.setAttribute('role', 'button'); hlava.tabIndex = 0;
      const nastav = o => { hlava.setAttribute('aria-expanded', o); telo.hidden = !o; if (o && naOtvorenie) { const f = naOtvorenie; naOtvorenie = null; f(); } };
      const prepni = () => nastav(telo.hidden);
      hlava.addEventListener('click', prepni); hlava.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); prepni(); } });
      nastav(!!otvorene);
    };
    const polozka = (cas, text, predmet, zle, odkaz) => {
      const r = E('div', 'vd-pol' + (zle ? ' zle' : '')); r.append(E('span', 'vd-cas', cas), E('span', 'vd-txt', text));
      if (predmet) r.append(E('span', 'vd-predmet', predmet));
      if (odkaz) { if (odkaz.startsWith('#')) { const a = E('a', 'vd-odkaz', Tx('otvoriť')); a.href = '/?full=1' + odkaz; r.append(a); } else r.append(E('span', 'vd-odkaz', odkaz)); }
      return r;
    };
    const skupina = (znacka, nadpis, sub, zle, polozky, dalsie) => {
      const g = E('div', 'vd-skup' + (zle ? ' zle' : '')), h = E('div', 'vd-skup-h'), t = E('div', 'vd-skup-t');
      h.append(E('span', 'vd-zn', znacka), E('b', null, nadpis), E('span', 'vd-sub', sub));
      for (const p of polozky) t.append(p);
      if (dalsie) t.append(E('div', 'vd-pozn', Tx('a ďalších ${1}', {1: cislo(dalsie)})));
      g.append(h, t); rozbal(h, t, false);
      return g;
    };
    function obsahDna(telo, d){
      telo.textContent = '';
      if (!d || !d.ok) { telo.append(E('div', 'vy-warn', '⚠️ ' + ((d && d.error) || Tx('deň sa nepodarilo načítať')))); return; }
      let n = 0;
      if (F.kto !== 'C') for (const g of d.behy) {
        const p = g.pocty, zle = p.error > 0; if (F.chyby && !zle) continue;
        const sub = STAVY_PORADIE.filter(k => p[k]).map(k => cislo(p[k]) + '× ' + STAV[k]).join(' · ') + (g.zdroj ? ' · ' + g.zdroj : '');
        telo.append(skupina('🤖', g.nazov, sub, zle, g.polozky.filter(x => !F.chyby || x.stav === 'error').map(x => polozka(x.cas, (STAV[x.stav] || x.stav) + (x.text ? ' – ' + x.text : ''), x.predmet, x.stav === 'error', x.odkaz)), g.dalsie)); n++;
      }
      const ukony = (zoznam, znacka) => { for (const g of zoznam) {
        if (F.chyby && !g.chyby) continue;
        const sub = cislo(g.pocet) + '×' + (g.chyby ? ' · ' + Tx('chyby ${1}', {1: cislo(g.chyby)}) : '') + ' · ' + g.kto;
        telo.append(skupina(znacka, g.popis, sub, g.chyby > 0, g.polozky.filter(x => !F.chyby || !x.ok).map(x => polozka(x.cas, x.ok ? Tx('v poriadku') : Tx('chyba') + (x.dovod ? ' – ' + x.dovod : ''), x.predmet, !x.ok)), g.dalsie)); n++;
      } };
      if (F.kto !== 'C') ukony(d.automaty, '🤖');
      if (F.kto !== 'A') ukony(d.ludia, '👤');
      if (!n) telo.append(E('div', 'vd-pozn', Tx('Pre tento výber tu nič nie je.')));
    }
    const STAVY_PORADIE = ['error', 'warn', 'ok', 'skipped', 'running'];
    const otvorene = new Map();                                   // deň → {telo, d} (na prekreslenie po zmene filtra)
    function riadokDna(x, rozbaleny){
      const g = E('div', 'vd-den'), h = E('div', 'vd-den-h' + (x.chyby ? ' zle' : '')), t = E('div', 'vd-den-t');
      h.append(E('b', null, I18N.den(new Date(x.den + 'T12:00:00'))),
        E('span', 'vd-sub', [Tx('behy automatov ${1}', {1: cislo(x.behy)}), x.chyby ? Tx('s chybou ${1}', {1: cislo(x.chyby)}) : '', Tx('úkony automatov ${1}', {1: cislo(x.ukony_automat)}), Tx('úkony človeka ${1}', {1: cislo(x.ukony_clovek)})].filter(Boolean).join(' · ')));
      g.append(h, t);
      rozbal(h, t, rozbaleny, async () => { t.append(E('div', 'vd-pozn', Tx('Načítavam…'))); const d = await api('&den=' + x.den); otvorene.set(x.den, { telo: t, d }); obsahDna(t, d); });
      return g;
    }
    kam.textContent = '';
    const hlava = E('div', 'vy-h', Tx('Denník automatizácií')), pod = E('small', null, Tx('čo presne ktorá automatizácia kedy urobila – celý systém, po dňoch')); hlava.append(pod);
    const filtre = E('div', 'vy-prep'), zoznam = E('div', 'vd'), pata = E('div', 'vd-pata');
    const chip = (text, on, klik) => { const b = E('button', 'chip' + (on ? ' on' : ''), text); b.type = 'button'; b.addEventListener('click', klik); return b; };
    function kresliFiltre(){
      filtre.textContent = '';
      for (const [k, text] of [['V', Tx('všetko')], ['A', Tx('🤖 automaty')], ['C', Tx('👤 človek')]]) filtre.append(chip(text, F.kto === k, () => { F.kto = k; kresliFiltre(); for (const o of otvorene.values()) obsahDna(o.telo, o.d); }));
      filtre.append(chip(Tx('len chyby'), F.chyby, () => { F.chyby = !F.chyby; kresliFiltre(); for (const o of otvorene.values()) obsahDna(o.telo, o.d); }));
    }
    kresliFiltre();
    kam.append(hlava, filtre, zoznam, pata);
    let najstarsi = null, prvy = true;
    async function dalsie(){
      pata.textContent = ''; pata.append(E('div', 'vd-pozn', Tx('Načítavam…')));
      const r = await api(najstarsi ? '&pred=' + najstarsi : '');
      pata.textContent = '';
      if (!r.ok) { pata.append(E('div', 'vy-warn', '⚠️ ' + (r.error || Tx('denník sa nepodarilo načítať')))); return; }
      if (prvy && Array.isArray(r.bez_zaznamu)) {
        const b = E('div', 'vd-skup'), bh = E('div', 'vd-skup-h'), bt = E('div', 'vd-skup-t');
        bh.append(E('span', 'vd-zn', 'ℹ️'), E('b', null, Tx('Bez záznamu behu: ${1} z ${2} automatizácií', {1: cislo(r.bez_zaznamu.length), 2: cislo(r.automatizacii)})), E('span', 'vd-sub', Tx('bežia, ale denník o nich zatiaľ nevie')));
        for (const a of r.bez_zaznamu) bt.append(E('div', 'vd-pol', a.nazov));
        b.append(bh, bt); rozbal(bh, bt, false); kam.insertBefore(b, zoznam);
      }
      r.dni.forEach((x, i) => zoznam.append(riadokDna(x, prvy && i === 0)));        // dnešok rozbalený, ostatné dni zbalené
      prvy = false; najstarsi = r.dni.length ? r.dni[r.dni.length - 1].den : najstarsi;
      if (r.dalsie) pata.append(chip(Tx('Staršie dni'), false, dalsie));
      pata.append(E('div', 'vy-pozn', Tx('Predmet e-mailu vidno len pri vlastných e-mailoch; riadky iných používateľov sú bez predmetu.')));
    }
    dalsie();
  }
  return { view, mount, model, podrobnosti, grafSVG, cislo, dennik };
})();
