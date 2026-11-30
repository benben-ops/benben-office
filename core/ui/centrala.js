/* Centrála (18. 11. 2026) — Nastavenia › Centrála (len správca): čo je centrála, stav, povolenia, zamietnutia, log, dokumentácia.
   Rozhranie: GET /api/centrala (src/api/routes_centrala.py → src/modules/centrala.py). Nesprávca dostane 403 → sekcia sa nezobrazí.
   Krok 2: jediná zmena z obrazovky = zrušenie čakajúceho znamenia (POST /api/centrala {action:'zrus_znamenie', id, ts}); potvrdenie
   druhým ťuknutím na to isté tlačidlo (bez okna confirm). Krok 3: sekcia „Automatické odpovede“ – prepínač, kto odosiela automatickú odpoveď
   (POST {action:'auto_odosiela', hodnota}), tiež s potvrdením druhým ťuknutím, a posledné odoslania služby.
   Kroky S1/S2: tabuľka „Kto robí čo“ (d.instalacia.kto_co), stav „Táto inštalácia centrálu nemá“ (d.instalacia.ma = false: namiesto okna, povolení
   a dokumentácie centrály sekcia „Čaká na správcu“) a prepínač, kto zapisuje úlohu / udalosť / poznámku (POST {action:'auto_zapis', hodnota}).
   Kroky S3/S4 (19. 11. 2026): sekcia „Preskúmať prípad“ (d.preskumat, POST {action:'auto_preskumat', hodnota}; kým služba pole neposiela, sekcia sa
   nekreslí) a pri čakajúcej položke riadok „čo čaká“ (x.co – zhrnutie zo služby; vždy ako text). Bez centrály sa tlačidlo volá „Uzavrieť“. Bez štýlov v kóde (triedy .cen* v styles.css); globál z app_mail.js: toast. */
(function(){
  const e = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const cas = ts => ts ? new Date(ts * 1000).toLocaleString(I18N.loc, {day:'numeric', month:'numeric', hour:'2-digit', minute:'2-digit'}) : '—';
  const vek = m => m == null ? Tx('vek neznámy') : m < 60 ? m + ' min' : m < 1440 ? Math.floor(m / 60) + ' h ' + (m % 60) + ' min' : Math.floor(m / 1440) + ' d';
  const hod = ts => ts ? new Date(ts * 1000).toLocaleTimeString(I18N.loc, {hour:'2-digit', minute:'2-digit'}) : '—';
  const OKNO = { bezi: [Tx('beží'), 'ok'], nebezi: [Tx('nebeží'), 'zle'], nezname: [Tx('neznáme'), 'neviem'] };
  const POTVRD_MS = 6000;   // ako dlho po prvom ťuknutí platí čakanie na potvrdenie zrušenia
  const DRUH = { auto: Tx('Auto odpoveď'), preskumat: Tx('Preskúmať'), rutina: Tx('Rutina') };
  const REZIM = { centrala: Tx('Odosiela centrála'), sluzba: Tx('Odosiela služba'), nasucho: Tx('Nasucho (len zápis)') };
  const ZAPIS = { centrala: Tx('Zapisuje centrála'), sluzba: Tx('Zapisuje služba') };
  const PRESK = { centrala: Tx('Preskúma centrála'), sluzba: Tx('Návrh pripraví služba') };
  const PREPINAC = { auto_odosiela: [Tx('Automatické odpovede'), REZIM], auto_zapis: [Tx('Zápis na žiadosť osoby'), ZAPIS], auto_preskumat: [Tx('Preskúmať prípad'), PRESK] };
  const ano = v => v ? `<span class="cen-ano">${Tx('áno')}</span>` : `<span class="cen-nie">${Tx('nie')}</span>`;
  /* 19. 11. 2026: text zo služby bez názvu nastavenia – na obrazovke ostane vecná veta (názov nastavenia patrí do záznamu pre vývojára). */
  const cisti = t => String(t == null ? '' : t).replace(/\s*\((?:nastavenie|setting) [^)]*\)/g, '').replace(/nastavenie [a-z_]+\.[a-z_.]+/g, 'nastavenie inštalácie')
    .replace(/hodnot(u|e) (centrala|sluzba|nasucho)(?![a-z_.])/g, (m, k, v) => 'hodnot' + k + ' „' + ({ centrala: 'centrála', sluzba: 'služba' }[v] || v) + '“')
    .replace(/setting [a-z_]+\.[a-z_.]+/g, 'installation setting')   // 22. 11. 2026: text služby ostáva vo svojom jazyku – slovenský kus sa nahrádza slovenským, anglický anglickým (ako ui/m/m_nastavenia.js)
    .replace(/value (centrala|sluzba|nasucho)(?![a-z_.])/g, (m, v) => 'value “' + { centrala: 'Controller', sluzba: 'service', nasucho: 'dry run' }[v] + '”');
  /* 22. 11. 2026: riadok „dobrý výsledok“ určuje príznak služby vysledok_ok; staršia služba ho neposiela → porovnanie so slovenským textom ako doteraz. */
  const dobre = (x, stare) => typeof x.vysledok_ok === 'boolean' ? x.vysledok_ok : stare;
  const posl = po => { const co = cas(po.ts) + ' · ' + e(po.kanal) + ' · ' + e(po.pripad);   // celá veta: anglicky patrí „ago“ za údaj
    return po.vek_min == null ? Tx('${co} · pred vek neznámy', {co: co}) : Tx('${co} · pred ${vek}', {co: co, vek: vek(po.vek_min)}); };
  const nenast = s => `<div class="cen-nenast">${Tx('Nenastavené${1}.', {1: s && s.dovod ? ' — ' + e(cisti(s.dovod)) : s && s.chyba ? Tx(' — chyba čítania: ') + e(s.chyba) : ''})}</div>`;
  const tab = (hlava, riadky) => `<div class="cen-scroll"><table class="cen-tab"><thead><tr>${hlava.map(h => '<th>' + e(h) + '</th>').join('')}</tr></thead><tbody>${riadky.join('')}</tbody></table></div>`;
  const sek = (nadpis, obsah) => `<section class="cen-sek"><h3>${e(nadpis)}</h3>${obsah}</section>`;

  function stav(d){
    const s = d.stav, o = s.okno || {}, lab = OKNO[o.stav] || OKNO.nezname;
    let h = `<dl class="cen-rows"><dt>${Tx('Okno centrály')}</dt><dd><span class="cen-stit cen-${lab[1]}">${lab[0]}</span>${o.okno ? ' · ' + e(o.okno) : ''}${o.dovod ? ' · ' + e(cisti(o.dovod)) : ''}</dd>`;
    const po = s.posledna_odpoved;
    h += `<dt>${Tx('Posledná automatická odpoveď')}</dt><dd>${po && po.chyba ? Tx('chyba čítania: ') + e(po.chyba) : po ? posl(po) : Tx('zatiaľ žiadna')}</dd>`;
    const n = s.navrhy || {};
    h += `<dt>${Tx('Rozpracované návrhy')}</dt><dd>${n.chyba ? Tx('chyba čítania: ') + e(n.chyba) : (n.pocet || 0) + (n.pocet ? Tx(' · návrh platí ') + n.platnost_min + ' min' : '')}</dd></dl>`;
    if (n.zoznam && n.zoznam.length) h += tab([Tx('Vznikol'), Tx('Typ'), Tx('Kanál'), Tx('Vek'), Tx('Stav')], n.zoznam.map(x =>
      `<tr${x.plati ? '' : ' class="cen-chyba"'}><td>${cas(x.ts)}</td><td>${e(x.typ)}</td><td>${e(x.kanal)}</td><td>${vek(x.vek_min)}</td><td>${x.plati ? Tx('čaká na odoslanie') : Tx('vypršal, neodoslaný')}</td></tr>`));
    return h + `<h4>${Tx('Čakajúce znamenia')}</h4>` + znamenia(s, true);
  }

  /* Čakajúce znamenia; na inštalácii bez centrály (ma = false) sú to položky, ktoré čakajú na správcu. */
  function znamenia(s, ma){
    const z = s.znamenia, lim = s.upozornit_min;
    let h = '';
    if (!Array.isArray(z)) h += nenast(z);
    else if (!z.length) h += `<div class="cen-note">${ma ? Tx('Žiadne znamenie nečaká.') : Tx('Nič nečaká – služba všetko vybavila sama.')}</div>`;
    else h += tab([Tx('Druh'), Tx('Prípad / rutina'), Tx('Čaká od'), Tx('Ako dlho'), Tx('Upozornenie'), Tx('Zrušenie')], z.map(x =>
      `<tr${lim && x.vek_min != null && x.vek_min > lim ? ' class="cen-chyba"' : ''}><td>${e(DRUH[x.druh] || x.druh)}</td><td>${e(x.nazov)}${x.co ? '<div class="cen-note">' + e(x.co) + '</div>' : ''}</td><td>${cas(x.ts)}</td><td>${vek(x.vek_min)}</td>
        <td>${x.druh !== 'auto' ? '—' : x.upozornene ? Tx('odoslané ') + hod(x.upozornene) : Tx('neodoslané')}</td>
        <td><button class="btn btn-ghost btn-sm cen-zrus" data-cen="zrus" data-id="${e(x.id)}" data-ts="${e(x.ts)}" data-druh="${ma ? 'zrus' : 'uzavri'}" data-popis="${ma ? Tx('Zrušiť') : Tx('Uzavrieť')}">${ma ? Tx('Zrušiť') : Tx('Uzavrieť')}</button></td></tr>`))
      + `<div class="cen-note">${lim ? Tx('Zvýraznené = čaká dlhšie než ') + lim + Tx(' minút; pri znamení Auto vtedy správcovi odíde jedno upozornenie.')
          : lim === 0 ? Tx('Upozornenie na dlho čakajúce znamenie je v tejto inštalácii vypnuté.')
          : Tx('Prah upozornenia nie je platný — ') + e(s.upozornit_dovod || Tx('dôvod neznámy')) + Tx('; upozornenie sa neposiela.')}
        ${ma ? Tx('Zrušenie znamenia nič neodošle – centrála ho len prestane vidieť.') : Tx('Položku vybavte ručne v aplikácii (prípad nájdete v Správach) a potom ju tu uzavrite – uzavretie nič neodošle. Pod názvom je, čo čaká (zhrnutie zo služby, nie text správy).')} ${Tx('Potvrdzuje sa druhým ťuknutím.')}</div>`;
    return h;
  }

  /* Kto robí ktorú úlohu kancelárie (krok S1) – údaj zo služby, mení sa prepínačmi nižšie. */
  function ktoCo(i){
    if (!i || !i.kto_co) return nenast(i);
    return tab([Tx('Úloha'), Tx('Kto'), Tx('Ako')], i.kto_co.map(x =>
      `<tr><td>${e(x.uloha)}</td><td><span class="cen-stit cen-kto cen-kto-${e(x.kto)}">${e(x.kto_text)}</span></td><td>${e(x.popis)}</td></tr>`));
  }

  /* Polohy prepínača (akcia = auto_odosiela | auto_zapis); nedostupná poloha sa nedá zvoliť a povie prečo. */
  function polohy(a, akcia){
    const nazvy = PREPINAC[akcia][1];
    return '<div class="cen-rezimy">' + a.rezimy.map(r => { const on = r.id === a.rezim, nedo = r.dostupny === false; return `<div class="cen-rezim${on ? ' cen-rezim-on' : ''}${nedo ? ' cen-rezim-off' : ''}">
        <button class="btn btn-ghost btn-sm cen-prepni" data-cen="rezim" data-akcia="${akcia}" data-hodnota="${e(r.id)}" data-popis="${e(nazvy[r.id] || r.id)}"${on || nedo ? ' disabled' : ''}>${e(nazvy[r.id] || r.id)}${on ? ' ✓' : ''}</button>
        <div class="cen-note">${e(nedo ? Tx('Nedá sa zvoliť: ') + cisti(r.dovod || '') : r.popis)}</div></div>`; }).join('') + '</div>';
  }

  function auto(a){
    if (!a || a.chyba && !a.rezimy) return nenast(a);
    let h = a.chyba ? `<div class="cen-nenast">${e(cisti(a.chyba))}.</div>` : '';
    h += polohy(a, 'auto_odosiela');
    h += `<div class="cen-note">${Tx('Platí pre všetky osoby naraz. Prepnutie sa potvrdzuje druhým ťuknutím a zapíše sa do záznamu. Poistka komunikácie, limity osôb a prednosť človeka platia v každej polohe rovnako.')}</div>`;
    h += `<h4>${Tx('Posledné odoslania a zamietnutia služby')}</h4>`;
    const p = a.posledne || [];
    h += p.length ? tab([Tx('Čas'), Tx('Typ'), Tx('Kanál'), Tx('Osoba'), Tx('Výsledok')], p.map(x =>
      `<tr${dobre(x, x.vysledok === 'odoslané' || x.vysledok === 'nasucho') ? '' : ' class="cen-chyba"'}><td>${cas(x.ts)}</td><td>${e(x.typ || '—')}</td><td>${e(x.kanal || '—')}</td><td>${e(x.osoba)}</td><td>${e(x.vysledok)}${x.dovod && x.dovod !== '-' ? ' · ' + e(x.dovod) : ''}</td></tr>`))
      : `<div class="cen-note">${Tx('Služba zatiaľ sama nič neodoslala ani nezamietla.')}</div>`;
    return h + `<div class="cen-note">${Tx('Bez adries a bez textu správ – osoba je uvedená len skrátene.')}</div>`;
  }

  function zapis(a){
    if (!a || a.chyba && !a.rezimy) return nenast(a);
    let h = (a.chyba ? `<div class="cen-nenast">${e(cisti(a.chyba))}.</div>` : '') + polohy(a, 'auto_zapis');
    h += `<div class="cen-note">${Tx('Týka sa len osôb so stupňom zápisu. Osobe vždy odíde pevné potvrdenie; text zápisu je obsah (názov úlohy, poznámka), nikdy pokyn. Prepnutie sa potvrdzuje druhým ťuknutím a zapíše sa do záznamu.')}</div>`;
    h += `<h4>${Tx('Posledné zápisy služby')}</h4>`;
    const p = a.posledne || [];
    h += p.length ? tab([Tx('Čas'), Tx('Druh'), Tx('Kanál'), Tx('Osoba'), Tx('Výsledok')], p.map(x =>
      `<tr${dobre(x, x.vysledok === 'zapísané') ? '' : ' class="cen-chyba"'}><td>${cas(x.ts)}</td><td>${e(x.druh)}</td><td>${e(x.kanal || '—')}</td><td>${e(x.osoba)}</td><td>${e(x.vysledok)}${x.akcia && x.akcia !== '-' ? ' · ' + e(x.akcia) : ''}${x.dovod && x.dovod !== '-' ? ' · ' + e(x.dovod) : ''}</td></tr>`))
      : `<div class="cen-note">${Tx('Služba zatiaľ sama nič nezapísala.')}</div>`;
    return h + `<div class="cen-note">${Tx('Bez adries a bez textu zápisu – osoba je uvedená len skrátene.')}</div>`;
  }

  /* Krok S3: kto vybaví tlačidlo Preskúmať + posledné výsledky služby (bez adries a bez textu správ). */
  function preskumat(a){
    if (!a || a.chyba && !a.rezimy) return nenast(a);
    let h = (a.chyba ? `<div class="cen-nenast">${e(cisti(a.chyba))}.</div>` : '') + polohy(a, 'auto_preskumat');
    h += `<div class="cen-note">${Tx('Služba nič neodosiela: návrh uloží do Navrhnutých odpovedí a odošle ho len správca. AI motor nemá nástroje a správu osoby číta len ako údaj. Prepnutie sa potvrdzuje druhým ťuknutím a zapíše sa do záznamu.')}</div>`;
    h += `<h4>${Tx('Posledné výsledky služby')}</h4>`;
    const p = a.posledne || [];
    return h + (p.length ? tab([Tx('Čas'), Tx('Prípad'), Tx('Výsledok')], p.map(x =>
      `<tr${dobre(x, x.vysledok === 'návrh pripravený') ? '' : ' class="cen-chyba"'}><td>${cas(x.ts)}</td><td>${e(x.osoba)}</td><td>${e(x.vysledok)}${x.dovod ? ' · ' + e(x.dovod) : ''}</td></tr>`))
      : `<div class="cen-note">${Tx('Služba zatiaľ žiadny návrh po stlačení Preskúmať nepripravovala.')}</div>`);
  }
  const preskSek = d => d.preskumat ? sek(Tx('Preskúmať prípad'), preskumat(d.preskumat)) : '';   // staršia služba pole neposiela → sekcia sa nekreslí

  function povolenia(p){
    if (!p || !p.nastavene) return nenast(p);
    const riadky = p.tabulka.slice().sort((a, b) => (b.claude + b.claude_auto + b.bez_aktera) - (a.claude + a.claude_auto + a.bez_aktera)).map(t =>
      `<tr${t.claude || t.claude_auto || t.bez_aktera ? '' : ' class="cen-chyba"'}><td>${e(t.akcia)}</td><td>${ano(t.claude)}</td><td>${ano(t.claude_auto)}</td><td>${ano(t.bez_aktera)}</td></tr>`);
    return `<dl class="cen-rows"><dt>${Tx('Pravidlá v súbore')}</dt><dd>${Tx('povolené ${p.pocty.allow} · zakázané ${p.pocty.deny} · opýtať sa ${p.pocty.ask}', {'p.pocty.allow': p.pocty.allow, 'p.pocty.deny': p.pocty.deny, 'p.pocty.ask': p.pocty.ask})}</dd>
        <dt>${Tx('Podľa nástroja')}</dt><dd>${p.nastroje.map(x => e(x[0]) + ' ' + x[1]).join(' · ') || '—'}</dd>
        <dt>${Tx('Presné pravidlá vstupného skriptu')}</dt><dd>${p.presne_pravidla}${p.pravidla_inej_cesty ? Tx(' · s inou cestou skriptu (neplatia pre túto službu): ') + p.pravidla_inej_cesty : ''}</dd>
        <dt>${Tx('Zápisové akcie služby')}</dt><dd>${Tx('${p.zapisovych_akcii}, z toho bez presného povolenia <b>${1}</b>', {'p.zapisovych_akcii': p.zapisovych_akcii, 1: p.bez_povolenia.filter(a => a !== 'confirm').length})}</dd>
        ${p.mimo_zapisovych.length ? `<dt>${Tx('Pravidlá pre čítacie alebo neznáme akcie')}</dt><dd>` + e(p.mimo_zapisovych.join(', ')) + '</dd>' : ''}</dl>
      <div class="cen-note">${Tx('Akcia bez presného povolenia sa nemusí vykonať – rozhoduje posudzovač programu Claude Code a môže ju zamietnuť. Zvýraznené riadky presné povolenie nemajú.')}</div>
      ${tab([Tx('Akcia'), Tx('claude (po súhlase)'), 'claude-auto', Tx('bez aktéra')], riadky)}`;
  }

  function zamietnutia(d){
    const zc = d.zamietnutia_centraly, zp = d.stav.zamietnutia_poistky;
    let h = '';
    if (!ma(d)) h += '';   // inštalácia bez centrály: zamietnutia programu centrály nie sú, ostáva poistka komunikácie
    else if (!zc || !zc.nastavene) h += `<h4>${Tx('Povolenia centrály (Claude Code)')}</h4>` + nenast(zc);
    else h += `<h4>${Tx('Povolenia centrály (Claude Code)')}</h4>` + (zc.zoznam.length ? tab([Tx('Čas'), Tx('Nástroj'), Tx('Akcia'), Tx('Aktér'), Tx('Dôvod')], zc.zoznam.map(x =>
      `<tr><td>${cas(x.ts)}</td><td>${e(x.nastroj)}</td><td>${e(x.akcia || '—')}</td><td>${e(x.akter || '—')}</td><td>${e(x.dovod)}</td></tr>`)) : `<div class="cen-note">${Tx('Žiadne zamietnutie.')}</div>`);
    h += `<h4>${Tx('Poistka komunikácie služby')}</h4>`;
    if (!Array.isArray(zp)) h += nenast(zp);
    else h += zp.length ? tab([Tx('Čas'), Tx('Akcia'), Tx('Aktér'), Tx('Dôvod')], zp.map(x =>
      `<tr><td>${cas(x.ts)}</td><td>${e(x.akcia || '—')}${x.kanal ? ' · ' + e(x.kanal) : ''}</td><td>${e(x.akter)}</td><td>${e(x.dovod)}</td></tr>`)) : `<div class="cen-note">${Tx('Žiadne zamietnutie.')}</div>`;
    return h + `<div class="cen-note">${Tx('Zobrazuje sa len čas, akcia, aktér a dôvod – bez adries a bez textu príkazu.')}</div>`;
  }

  const log = l => l.length ? tab([Tx('Čas'), Tx('Zdroj'), Tx('Udalosť'), Tx('Aktér'), Tx('Prípad / akcia')], l.map(x =>
    `<tr${x.ok ? '' : ' class="cen-chyba"'}><td>${cas(x.ts)}</td><td>${e(x.zdroj)}</td><td>${e(x.druh)}</td><td>${e(x.akter || '—')}</td><td>${e(x.pripad || x.akcia || '—')}</td></tr>`)) : `<div class="cen-note">${Tx('Žiadne udalosti.')}</div>`;

  const doku = k => !k || !k.nastavene ? nenast(k) : k.zoznam.length ? tab([Tx('Dokument'), Tx('Zmenený')], k.zoznam.map(x => `<tr><td>${e(x.nazov)}</td><td>${cas(x.zmenene)}</td></tr>`)) : `<div class="cen-note">${Tx('Priečinok je prázdny.')}</div>`;

  const zap = d => window.CentralaZapnutie ? window.CentralaZapnutie.html(d) : '';   // krok 3 (19. 11. 2026): časť „Zapnutie centrály“ – ui/centrala_zapnutie.js
  const ma = d => !d.instalacia || d.instalacia.ma !== false;   // údaj o inštalácii chýba (chyba čítania) → karta ako s centrálou
  /* 19. 11. 2026: jeden jasný stav navrchu karty (d.zhrnutie zo služby, kreslí ui/centrala_pohlad.js); bez údaju ostávajú pôvodné riadky. */
  const zhr = d => window.CentralaPohlad && CentralaPohlad.zhrnutie ? CentralaPohlad.zhrnutie(d) : '';
  const stit = (d, inak) => d.zhrnutie && d.zhrnutie.veta ? [d.zhrnutie.stit || '', d.zhrnutie.ton || 'neviem'] : inak;

  /* Krok S1: inštalácia bez centrály – čo robí služba a čo čaká na správcu; časti o okne, povoleniach a dokumentácii centrály tu nie sú. */
  function drawBez(box, d){
    const z = d.stav.znamenia, s = stit(d, [Tx('nemá'), 'neviem']);
    box.innerHTML = `<div class="case-card cen">
      <div class="c-title cen-t cen-t-${e(s[1])}" data-stav="${e(s[0])}">${Tx('🛰 Centrála (správca)')}</div>
      ${zhr(d) || `<div class="cen-nenast cen-bez">${Tx('<b>Táto inštalácia centrálu nemá.</b> Úlohy kancelárie robí služba.')}</div>`}
      <div class="cen-acts"><button class="btn btn-ghost btn-sm" data-cen="refresh">${Tx('Obnoviť')}</button><span class="cen-note">${Tx('Stav k ${cas(d.cas)}', {'cas(d.cas)': cas(d.cas)})}</span></div>
      ${zap(d)}
      ${sek(Tx('Kto robí čo'), ktoCo(d.instalacia))}
      ${sek(Tx('Čaká na správcu') + (Array.isArray(z) ? ' (' + z.length + ')' : ''), znamenia(d.stav, false))}
      ${sek(Tx('Automatické odpovede'), auto(d.auto))}
      ${sek(Tx('Zápis na žiadosť osoby'), zapis(d.zapis))}
      ${preskSek(d)}
      ${sek(Tx('Ako to funguje bez centrály'), d.popis.map(p => '<p>' + e(p) + '</p>').join(''))}
      ${sek(Tx('Posledné zamietnutia'), zamietnutia(d))}
      ${sek(Tx('Záznam'), log(d.log || []))}
    </div>`;
  }

  function draw(box, d){
    if (!ma(d)) return drawBez(box, d);
    const lab = OKNO[(d.stav.okno || {}).stav] || OKNO.nezname;
    const chyba = d.chyba_nastavenia || [], s = stit(d, [d.nastavena ? lab[0] : Tx('nenastavená'), lab[1]]), z = zhr(d);
    box.innerHTML = `<div class="case-card cen">
      <div class="c-title cen-t cen-t-${e(s[1])}" data-stav="${e(s[0])}">${Tx('🛰 Centrála (správca)')}</div>
      ${z}
      <div class="c-sub">${Tx('Z tejto obrazovky sa dá zrušiť čakajúce znamenie a prepnúť, kto odosiela automatické odpovede a kto zapisuje na žiadosť osoby. Povolenia centrály mení len správca skriptom, ktorý sám spustí.')}</div>
      <div class="cen-acts"><button class="btn btn-ghost btn-sm" data-cen="refresh">${Tx('Obnoviť')}</button><span class="cen-note">${Tx('Stav k ${cas(d.cas)}', {'cas(d.cas)': cas(d.cas)})}</span></div>
      ${d.nastavena || z ? '' : `<div class="cen-nenast">${Tx('Centrála nie je v tejto inštalácii nastavená.')}</div>`}
      ${chyba.length ? '<div class="cen-note" title="' + e(chyba.join(', ')) + '">' + Txn(chyba.length, chyba.length === 1 ? 'Časť údajov o centrále sa nezobrazí – v inštalácii chýba 1 nastavenie (príslušná časť nižšie hlási „Nenastavené“).' : chyba.length < 5 ? 'Časť údajov o centrále sa nezobrazí – v inštalácii chýbajú ${n} nastavenia (príslušná časť nižšie hlási „Nenastavené“).' : 'Časť údajov o centrále sa nezobrazí – v inštalácii chýba ${n} nastavení (príslušná časť nižšie hlási „Nenastavené“).', {n: chyba.length}) + '</div>' : ''}
      ${zap(d)}
      ${sek(Tx('Čo je centrála'), d.popis.map(p => '<p>' + e(p) + '</p>').join(''))}
      ${sek(Tx('Kto robí čo'), ktoCo(d.instalacia))}
      ${sek(Tx('Stav'), stav(d))}
      ${sek(Tx('Automatické odpovede'), auto(d.auto))}
      ${sek(Tx('Zápis na žiadosť osoby'), zapis(d.zapis))}
      ${preskSek(d)}
      ${sek(Tx('Povolenia'), povolenia(d.povolenia))}
      ${sek(Tx('Posledné zamietnutia'), zamietnutia(d))}
      ${sek(Tx('Log centrály'), log(d.log || []))}
      ${sek(Tx('Dokumentácia'), doku(d.dokumentacia))}
    </div>`;
  }

  async function load(){
    const box = document.getElementById('centralaBox'); if (!box) return;
    const d = await fetch('/api/centrala').then(r => r.ok ? r.json() : null).catch(() => null);
    if (!d || !d.ok) { box.innerHTML = ''; return; }   // nie správca alebo bez spojenia → sekcia sa nezobrazí
    draw(box, d);
  }
  const oznam = t => { if (typeof toast === 'function') toast(t); };
  async function zrus(b){
    if (!b.classList.contains('cen-naozaj')) {   // prvé ťuknutie len pripraví potvrdenie; bez druhého sa po chvíli vráti späť
      const popis = b.dataset.popis || Tx('Zrušiť');
      b.classList.add('cen-naozaj'); b.textContent = b.dataset.druh === 'uzavri' ? Tx('Naozaj uzavrieť?') : Tx('Naozaj zrušiť?');
      setTimeout(() => { if (b.isConnected && !b.disabled) { b.classList.remove('cen-naozaj'); b.textContent = popis; } }, POTVRD_MS);
      return;
    }
    b.disabled = true;
    const d = await fetch('/api/centrala', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({action:'zrus_znamenie', id: b.dataset.id, ts: Number(b.dataset.ts)})}).then(r => r.json()).catch(() => null);
    const box = document.getElementById('centralaBox');
    if (d && d.ok && box) { draw(box, d); oznam((b.dataset.druh === 'uzavri' ? Tx('Položka uzavretá: ') : Tx('Znamenie zrušené: ')) + ((d.zrusene || {}).nazov || '')); return; }
    oznam((b.dataset.druh === 'uzavri' ? Tx('Položku sa nepodarilo uzavrieť: ') : Tx('Znamenie sa nepodarilo zrušiť: ')) + (d && d.error ? d.error : Tx('bez spojenia')));
    load();
  }
  async function prepni(b){
    if (!b.classList.contains('cen-naozaj')) {   // prvé ťuknutie len pripraví potvrdenie
      b.classList.add('cen-naozaj'); b.textContent = Tx('Naozaj prepnúť?');
      setTimeout(() => { if (b.isConnected && !b.disabled) { b.classList.remove('cen-naozaj'); b.textContent = b.dataset.popis; } }, POTVRD_MS);
      return;
    }
    b.disabled = true;
    const d = await fetch('/api/centrala', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({action: b.dataset.akcia, hodnota: b.dataset.hodnota})}).then(r => r.json()).catch(() => null);
    const box = document.getElementById('centralaBox'), pr = PREPINAC[b.dataset.akcia] || ['', {}];
    if (d && d.ok && box) { draw(box, d); oznam(pr[0] + ': ' + (pr[1][(d.zmenene || {}).nova] || '')); return; }
    oznam(Tx('Prepnutie sa nepodarilo: ') + (d && d.error ? d.error : Tx('bez spojenia')));
    load();
  }
  document.addEventListener('click', ev => {
    const b = ev.target.closest('[data-cen]'); if (!b) return;
    if (b.dataset.cen === 'zrus') return void zrus(b);
    if (b.dataset.cen === 'rezim') return void prepni(b);
    if (b.dataset.cen !== 'refresh') return;
    oznam(Tx('Zisťujem stav centrály…'));
    load();
  });
  window.Centrala = { mount: load, cisti, draw: d => { const box = document.getElementById('centralaBox'); if (box) draw(box, d); } };
})();
