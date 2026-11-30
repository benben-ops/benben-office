/* Mobilné zobrazenie – Hardvér a systém (19. 11. 2026), len správca. Otvára sa z „Viac“ a z dlaždice Portálu (/m?o=stroj).
   Tie isté údaje ako plná verzia (rozhranie GET/POST /api/stroj): veta stavu, karty skupín pod sebou, platné prahy, história.
   Len čítanie + tlačidlo „Skenovať teraz“ (na počítači nič nemení; najviac raz za minútu). Žiadne tabuľky širšie než displej.
   Stav má vždy text aj značku, nie len farbu. Žiadne štýly v kóde – triedy z m.css.
   Kroky 7 a 8 plánu v2: navrchu „Čo treba spraviť“ (úkon, veta, príkaz s tlačidlom „Kopírovať“ – nič sa nespúšťa), pri programoch
   a verzii produktu miesto pre novšiu verziu, časť „Zmeny na stroji“.
   Krok 9 plánu v2 (20. 11. 2026): pod vetou stavu malý riadok o upozorneniach pri červenom stave (text skladá služba).
   Krok 11 plánu v2 (20. 11. 2026): riadok o dennom overení novších verzií cez internet + dostupná novšia verzia medzi úkonmi (⬆️).
   Krok 12 plánu v2 (20. 11. 2026): riadok „Pravidelné úlohy: …“ a odkaz „Otvoriť Automatizáciu“ (plná verzia); bez nových štýlov.
   Krok 13 plánu v2 (20. 11. 2026): „Vývoj“ – malé grafy za 14 a 90 dní pod sebou (kreslí spoločné /grafy.js z čísel služby), pod
   každým čísla, pri málo údajoch veta namiesto grafu; bez nových štýlov (triedy m-card, m-str-r, m-str-n, m-sub a vy-graf).
   Analýza aktualizácií (20. 11. 2026): časť „Analýza aktualizácií systému“ – tlačidlo „Analyzuj aktualizácie“ (aj pri úkone „Aktualizuj
   systém“), verdikt pravidiel, skupiny s počtami a rozbaliteľným zoznamom balíkov, odhad výpadku, postup, príkazy na skopírovanie,
   zhrnutie AI alebo veta, prečo chýba, a „Pošli mi na Telegram“. Nič sa neinštaluje; texty skladá služba. Nové štýly (m-str-an-*)
   majú pevné hodnoty, žiadne premenné. */
(() => {
  const { el, btn, api, toast } = M;
  const spravca = () => ((M.st.user || {}).role || '') === 'admin';
  const ZNAK = { ok: '🟢', pozor: '🟠', zle: '🔴', neviem: '⚪', novsia: '⬆️' };
  const TEXT = { ok: Tx('v poriadku'), pozor: Tx('pozor'), zle: Tx('treba zasiahnuť'), neviem: Tx('nedá sa zistiť') };
  const CHIP = { ok: 'ok', pozor: 'do', zle: 'zle', neviem: 'wait' };
  const ZDROJ = { casovac: Tx('denný časovač'), tlacidlo: Tx('tlačidlo'), instalator: Tx('inštalátor'), rucne: Tx('ručne'), hlasenia: Tx('ranný súhrn Hlásení'), aktualizacia: Tx('aktualizácia produktu') };
  /* 23. 11. 2026 (spojenie 4b–4d): kľúč = názov skupiny tak, ako ho posiela služba (identita riadkov – neprekladá sa), hodnota = nadpis v jazyku obrazovky; rovnaká tabuľka ako ui/stroj.js. */
  const SKUPINA = {};
  SKUPINA['Stroj'] = Tx('Stroj'); SKUPINA['Aktualizácie systému'] = Tx('Aktualizácie systému'); SKUPINA['Úložisko'] = Tx('Úložisko'); SKUPINA['Pamäť a zaťaženie'] = Tx('Pamäť a zaťaženie');
  SKUPINA['Programy'] = Tx('Programy'); SKUPINA['Služby a časovače'] = Tx('Služby a časovače'); SKUPINA['Zálohy'] = Tx('Zálohy');
  SKUPINA['Prihlásenie'] = Tx('Prihlásenie', null, 'ui_stroj_vysledky_hlasenia'); SKUPINA['Verzia produktu'] = Tx('Verzia produktu');
  const cislo = x => I18N.desatinne(x);
  const pct = x => cislo(Number(x).toFixed(1));
  const stitok = stav => el('span', 'm-chip ' + (CHIP[stav] || 'wait'), (ZNAK[stav] || '⚪') + ' ' + (TEXT[stav] || stav));

  const VZNAK = { nic: '✅', bezpecne: '🟢', restart: '🟠', pozor: '⚠️' }, VSTAV = { nic: 'ok', bezpecne: 'ok', restart: 'pozor', pozor: 'zle' };
  /* „Analyzuj aktualizácie“ (analyza) a „Pošli mi na Telegram“ (analyza_tg): služba nič neinštaluje; po odpovedi sa obrazovka prekreslí. */
  async function akciaA(main, d, akcia, b, text) {
    b.disabled = true; b.textContent = text;
    const r = await api('/api/stroj', { action: akcia }), v = (r && r.analyza_vysledok) || {};
    const t = r && r.ok ? (v.ok ? '' : '⚠️ ') + (v.veta || Tx('Hotovo')) : '⚠️ ' + ((r && r.error) || Tx('analýza sa nepodarila'));
    toast(t, r && r.ok && v.ok ? 3 : 6); kresli(main, r && r.ok ? r : d, '', t);
  }
  function analyza(main, d, sprava) {
    const a = d.aktualizacie;
    if (!d.nastavene || !a) return;
    const k = el('div', 'm-card'); main.append(el('div', 'm-lbl', Tx('Analýza aktualizácií systému')), k);
    if (!a.dostupna) { k.append(el('div', 'm-sub', a.veta)); return; }
    const obal = el('div', 'm-acts flat');
    const b = btn('m-btn primary m-str-an-t', Tx('🔍 Analyzuj aktualizácie'), () => akciaA(main, d, 'analyza', b, Tx('Analyzujem… (aj minútu)')));
    obal.append(b); k.append(obal, el('div', 'm-sub m-str-an-p', sprava || a.veta));
    const p = a.posledna;
    if (!p) { k.append(el('div', 'm-sub', Tx('Zatiaľ žiadna analýza.'))); return; }
    const v = p.verdikt || {};
    k.append(el('div', 'm-str-veta m-str-an-v ' + (VSTAV[v.kluc] || ''), (VZNAK[v.kluc] || '⚪') + Tx(' Verdikt: ') + v.text));
    for (const x of v.dovody || []) k.append(el('div', 'm-sub', x));
    k.append(el('div', 'm-sub', Tx('Analýza z ') + String(p.cas || '').slice(0, 16) + Tx(' · čaká balíkov: ') + p.cakaju + Tx('. Verdikt určujú pevné pravidlá, nie AI.')));
    for (const s of p.skupiny || []) {
      if (!s.pocet) { k.append(el('div', 'm-str-r m-sub', s.nazov + ': 0')); continue; }
      const det = el('details', 'm-str-r m-str-an-sk'); det.append(el('summary', null, s.nazov + ': ' + s.pocet), el('div', 'm-sub', s.veta));
      for (const x of s.baliky) det.append(el('div', 'm-str-an-b', x.meno + (x.z || x.na ? ' ' + (x.z || '—') + ' → ' + (x.na || '—') : '') + (x.pozn ? ' – ' + x.pozn : '')));
      k.append(det);
    }
    const vyp = el('div', 'm-str-r'); vyp.append(el('div', 'm-str-n', Tx('Odhad výpadku')), el('div', null, p.vypadok)); k.append(vyp);
    const po = el('div', 'm-str-r'); po.append(el('div', 'm-str-n', Tx('Odporúčaný postup')));
    (p.postup || []).forEach((x, i) => po.append(el('div', 'm-str-an-b', (i + 1) + '. ' + x)));
    for (const x of p.prikazy || []) { po.append(el('div', 'm-sub', x.popis + ':')); prikaz(po, x.prikaz); }
    if ((p.prikazy || []).length) po.append(el('div', 'm-sub', Tx('Príkazy sa len ukazujú – obrazovka ich nespúšťa.')));
    k.append(po);
    const ai = el('div', 'm-str-r'); ai.append(el('div', 'm-str-n', Tx('Zhrnutie AI')),
      p.ai && p.ai.ok ? el('div', null, p.ai.text) : el('div', 'm-sub', Tx('Zhrnutie AI chýba: ') + ((p.ai || {}).dovod || Tx('dôvod nie je známy')) + Tx('. Správa vyššie je z pevných pravidiel a platí aj bez neho.')));
    if (p.ai && p.ai.ok && p.ai.poznamka) ai.append(el('div', 'm-sub', p.ai.poznamka));   // zhrnutie AI v inom jazyku než obrazovka (neprekladá sa)
    k.append(ai);
    k.append(el('div', 'm-sub m-str-an-p', ((p.zoznamy || {}).veta || '') + (p.nasucho && !p.nasucho.ok ? ' ⚠️ ' + p.nasucho.veta : '') + (p.restart_caka ? ' ' + p.restart_caka : '')));
    const obal2 = el('div', 'm-acts flat');
    const t = btn('m-btn m-str-an-t', Tx('📨 Pošli mi na Telegram'), () => akciaA(main, d, 'analyza_tg', t, Tx('Posielam…')));
    obal2.append(t); k.append(obal2, el('div', 'm-sub m-str-an-p', p.odoslane ? Tx('Naposledy odoslaná ') + String(p.odoslane.cas || '').slice(0, 16) + '.' : Tx('Pošle túto správu správcovi rovnakou cestou ako upozornenia stroja.')));
    if ((a.historia || []).length) {
      const det = el('details', 'm-str-r m-str-an-sk'); det.append(el('summary', null, Tx('Predošlé analýzy (uchováva sa ') + a.uchovava + ')'));
      for (const x of a.historia) det.append(el('div', 'm-str-an-b', x.cas + ' – ' + (VZNAK[x.verdikt] || '⚪') + ' ' + x.text + Tx(' · čakalo ') + x.cakaju));
      k.append(det);
    }
  }

  /* Príkaz ako text + tlačidlo, ktoré ho len skopíruje do schránky (obrazovka nič nespúšťa). */
  function prikaz(rodic, p) {
    if (!p) return;
    const o = el('div', 'm-str-prikaz'); o.append(el('code', 'm-str-kod', p));
    const b = btn('m-btn m-str-kopia', Tx('📋 Kopírovať'), async () => {
      let ok = false;
      try { if (typeof navigator !== 'undefined' && navigator.clipboard) { await navigator.clipboard.writeText(p); ok = true; } } catch (x) { ok = false; }
      toast(ok ? Tx('Príkaz skopírovaný') : Tx('Skopírovať sa nepodarilo – označ príkaz a skopíruj ho ručne'), ok ? 3 : 6);
    });
    o.append(b); rodic.append(o);
  }
  function ukony(main, d) {
    if (!d.sken || !Array.isArray(d.ukony)) return;
    const k = el('div', 'm-card'); main.append(el('div', 'm-lbl', Tx('Čo treba spraviť')), k);
    if (!d.ukony.length) { k.append(el('div', 'm-str-hod', Tx('🟢 Nič netreba.')), el('div', 'm-sub', Tx('Podľa posledného skenu nie je nič, čo by si pýtalo zásah.'))); return; }
    for (const u of d.ukony) {
      const o = el('div', 'm-str-r m-str-uk ' + (u.stav === 'zle' ? 'zle' : u.stav === 'novsia' ? 'novsia' : 'pozor'));
      o.append(el('div', 'm-str-hod', (ZNAK[u.stav] || '🟠') + ' ' + u.ukon), el('div', 'm-sub', u.veta));
      prikaz(o, u.prikaz);
      if (u.poznamka) o.append(el('div', 'm-sub', u.poznamka));
      if (u.analyza && (d.aktualizacie || {}).dostupna) {
        const obal = el('div', 'm-acts flat m-str-an-p');
        const b = btn('m-btn m-str-an-t', Tx('🔍 Najprv analyzuj aktualizácie'), () => akciaA(main, d, 'analyza', b, Tx('Analyzujem… (aj minútu)')));
        obal.append(b); o.append(obal, el('div', 'm-sub', Tx('Nič neinštaluje – výsledok je v časti „Analýza aktualizácií systému“ nižšie.')));
      }
      k.append(o);
    }
    k.append(el('div', 'm-sub', Tx('Obrazovka nič nespúšťa ani neaktualizuje. Príkaz si skopíruj a spusti sám na tomto počítači; príkazy so slovom sudo spúšťa správca systému.')));
  }
  function zmeny(main, d) {
    if (!d.sken || !Array.isArray(d.zmeny)) return;
    const k = el('div', 'm-card'); main.append(el('div', 'm-lbl', Tx('Zmeny na stroji')), k);
    if (!(d.zmeny || []).length) { k.append(el('div', 'm-sub', Tx('Zatiaľ žiadny záznam o zmene.'))); return; }
    for (const z of d.zmeny) {
      const o = el('div', 'm-str-r'); o.append(el('div', 'm-str-n', z.cas + ' · ' + z.udalost));
      for (const x of z.polozky || []) o.append(el('div', 'm-str-zm', x));
      k.append(o);
    }
  }

  const den = x => { const m = /^\d{4}-(\d{2})-(\d{2})$/.exec(x || ''); return m ? (+m[2]) + '. ' + (+m[1]) + '.' : ''; };
  function cisla(rad, dni, j) {
    const k = rad.map((v, i) => v == null ? -1 : i).filter(i => i >= 0), h = k.map(i => rad[i]), f = v => cislo(v) + (j ? ' ' + j : '');
    return den(dni[k[0]]) + ' ' + f(h[0]) + ' → ' + den(dni[k[k.length - 1]]) + ' ' + f(h[h.length - 1]) + Tx(' · najmenej ') + f(Math.min(...h)) + Tx(' · najviac ') + f(Math.max(...h));
  }
  function grafy(main, d) {
    const g = d.grafy, G = typeof window !== 'undefined' && window.Grafy;
    if (!d.sken || !g || !Array.isArray(g.okna)) return;
    for (const o of g.okna) {
      const k = el('div', 'm-card'); main.append(el('div', 'm-lbl', Tx('Vývoj – posledných ') + o.dni + Tx(' dní')), k);
      if (o.veta || !o.rady) { k.append(el('div', 'm-sub', o.veta || Tx('Zatiaľ málo údajov.'))); continue; }
      for (const p of g.popisy || []) {
        const rad = o.rady[p.kluc], r = el('div', 'm-str-r'); r.append(el('div', 'm-str-n', p.nazov));
        if (!rad) r.append(el('div', 'm-sub', Tx('Zatiaľ málo údajov.')));
        else {
          if (G) { const graf = el('div', 'vy-graf'); graf.innerHTML = G.ciara(rad, { dni: o.datumy, nazov: String(p.nazov).replace(/[&<>"']/g, '') }); r.append(graf); }   // kresba len z čísel
          r.append(el('div', 'm-sub', cisla(rad, o.datumy, p.jednotka)));
        }
        k.append(r);
      }
    }
  }

  function kresli(main, d, sprava, spravaA) {
    main.textContent = '';
    if (!d || !d.ok) { main.append(el('div', 'm-card', Tx('Údaje o počítači sa nepodarilo načítať') + (d && d.error ? ' (' + d.error + ')' : '') + '.')); return; }
    const c = d.celkovo || { stav: 'neviem', veta: '' }, hl = el('div', 'm-card');
    hl.append(el('div', 'm-str-veta ' + c.stav, (ZNAK[c.stav] || '⚪') + ' ' + (TEXT[c.stav] || '') + ' – ' + c.veta));
    if (d.sken) hl.append(el('div', 'm-sub', Tx('Posledný sken: ') + d.sken.cas + ' (' + ((d.vek || {}).text || '') + Tx(') · spustil: ') + (ZDROJ[d.sken.zdroj] || d.sken.zdroj || Tx('neznáme'))));
    if (d.poznamka) hl.append(el('div', 'm-sub', d.poznamka));
    const u = d.upozornenia;
    if (u && u.veta) hl.append(el('div', 'm-sub m-str-upoz', '🔔 ' + u.veta + (u.posledne ? ' ' + u.posledne : '') + (u.pokus ? ' ⚠️ ' + u.pokus : '')));
    const ov = d.overenie_verzii;
    if (ov && ov.veta) hl.append(el('div', 'm-sub m-str-upoz', '🌐 ' + ov.veta + (ov.posledne ? ' ' + ov.posledne : '')));
    main.append(hl);
    if (d.ulohy && d.ulohy.veta) {
      hl.append(el('div', 'm-sub m-str-upoz', '⏱ ' + d.ulohy.veta));
      const a = el('a', 'm-link', Tx('Otvoriť Automatizáciu')); a.href = '/?full=1#mod:automatizacia'; a.append(el('small', null, Tx('plná verzia ›')));
      const obal = el('div', 'm-str-akcia'); obal.append(a); main.append(obal);   // obal dáva odstup od karty (trieda s pevnou hodnotou, bez premenných)
    }
    for (const ch of d.chyby_nastaveni || []) main.append(el('div', 'm-card m-str-chyba', Tx('⚠️ Chyba v nastavení modulu: ') + ch));
    if (d.ako_zapnut) main.append(el('div', 'm-lbl', Tx('Ako sken zapnúť')), el('div', 'm-card', d.ako_zapnut));
    ukony(main, d);
    analyza(main, d, spravaA);
    if (d.nastavene) {
      const obal = el('div', 'm-acts m-str-akcia');   // tlačidlo má obal – priamo v stĺpci by sa roztiahlo na výšku
      const b = btn('m-btn primary', Tx('🔄 Skenovať teraz'), async () => {
        b.disabled = true; b.textContent = Tx('Skenujem…');
        const r = await api('/api/stroj', { action: 'sken' });
        if (r && r.ok) { toast((r.sken_vysledok || {}).veta || Tx('Hotovo')); kresli(main, r, (r.sken_vysledok || {}).veta || ''); }
        else { toast('⚠️ ' + ((r && r.error) || Tx('sken sa nepodaril')), 6); kresli(main, d, '⚠️ ' + ((r && r.error) || Tx('sken sa nepodaril'))); }
      });
      obal.append(b); main.append(obal);
      main.append(el('div', 'm-sub', sprava || Tx('Zapíše nový výsledok skenu. Na počítači nič nemení. Najviac raz za minútu.')));
    }
    const riadky = (d.sken && d.sken.riadky) || [];
    for (const sk of [...new Set(riadky.map(r => r.skupina))]) {
      const k = el('div', 'm-card'); main.append(el('div', 'm-lbl', SKUPINA[sk] || sk), k);
      for (const r of riadky.filter(x => x.skupina === sk)) {
        const o = el('div', 'm-str-r'), hod = el('div', 'm-str-hod' + (r.stav === 'neviem' ? ' sivy' : ''), r.hodnota + ' ');
        if (r.stav !== 'info') hod.append(stitok(r.stav));
        o.append(el('div', 'm-str-n', r.nazov), hod, el('div', 'm-sub', r.veta));
        if (r.novsia) o.append(el('div', 'm-sub', r.novsia));
        prikaz(o, r.prikaz);
        if (r.poznamka) o.append(el('div', 'm-sub', r.poznamka));
        k.append(o);
      }
    }
    zmeny(main, d);
    grafy(main, d);
    if (d.sken) {
      const p = el('div', 'm-card'); main.append(el('div', 'm-lbl', Tx('Prahy, ktoré práve platia')), p);
      for (const x of d.prahy || []) {
        const slovo = x.smer === '<' ? Tx('pod') : x.smer === '>' ? Tx('nad') : x.smer === '<=' ? Tx('do') : Tx('od'), j = x.jednotka ? ' ' + x.jednotka : '';
        p.append(el('div', 'm-str-r', x.nazov + ': 🟠 ' + slovo + ' ' + cislo(x.pozor) + j + ' · 🔴 ' + slovo + ' ' + cislo(x.zle) + j + (x.predvolene ? '' : Tx(' (zmenené nastavením inštalácie)'))));
      }
      const h = el('div', 'm-card'); main.append(el('div', 'm-lbl', Tx('História')), h);
      if (!(d.historia || []).length) h.append(el('div', 'm-sub', Tx('Zatiaľ žiadny denný súbor.')));
      for (const x of d.historia || []) {
        const o = el('div', 'm-str-r'); o.append(el('div', 'm-str-n', x.datum + ' '), stitok(x.stav),
          el('div', 'm-sub', 'disk ' + (x.disk_pct == null ? Tx('nezistené') : I18N.percent(pct(x.disk_pct))) + Tx(' · dostupná pamäť ') + (x.pamat_pct == null ? Tx('nezistené') : I18N.percent(pct(x.pamat_pct)))));
        h.append(o);
      }
    }
    main.append(el('div', 'm-lbl', Tx('Bez práv správcu systému sa zistiť nedá')), el('div', 'm-card', (d.bez_prav || []).join('; ') + Tx('. Tieto veci obrazovka neukazuje – nie preto, že sú v poriadku.')));
  }

  async function render(main) {
    if (!spravca()) { main.append(el('div', 'm-card', Tx('Túto časť vidí len správca.'))); return; }
    main.append(el('div', 'm-card', Tx('Načítavam…')));
    const d = await api('/api/stroj');
    if (M.st.cur === 'stroj') kresli(main, d, '');
  }

  M.stroj = { spravca, kresli };
  M.screen('stroj', { title: Tx('Hardvér a systém', null, 'lista'), parent: 'viac', render });   // variant „lista“: v angličtine kratší názov, aby sa zmestil do hornej lišty (šírka 360)
})();
