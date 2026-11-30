/* Mobilné zobrazenie – Nastavenia (len to, čo dáva na telefóne zmysel): kto je prihlásený, úvodná stránka po prihlásení (mení sa
   hviezdičkou na Portáli), heslo (služba nemá cestu na zmenu vlastného hesla – postup cez prihlasovaciu obrazovku) a pre správcu
   karta Centrála na čítanie so zrušením čakajúceho znamenia (druhé ťuknutie) a odkaz na AI motor. Ostatné je v plnej verzii.
   Rozhranie: GET /api/portal, GET /api/centrala, POST /api/centrala {action: 'zrus_znamenie', id, ts} (ako ui/centrala.js).
   Kroky S1/S2 (18. 11. 2026): „Kto robí čo“ (d.instalacia.kto_co) a stav „Táto inštalácia centrálu nemá“ – vtedy namiesto okna centrály
   zoznam „Čaká na správcu“. Prepínače (odosielanie, zápis) ostávajú v plnej verzii.
   Krok S4 (19. 11. 2026): pri čakajúcej položke riadok „čo čaká“ (x.co – zhrnutie zo služby, vždy ako text); bez centrály tlačidlo „Uzavrieť“. */
(() => {
  const { el, btn, api, toast, dvakrat } = M;
  const OKNO = { bezi: [Tx('beží'), 'ok'], nebezi: [Tx('nebeží'), 'do'], nezname: [Tx('neznáme'), 'wait'] };
  const DRUH = { auto: Tx('Auto odpoveď'), preskumat: Tx('Preskúmať'), rutina: Tx('Rutina') };
  const REZIM = { centrala: Tx('odosiela centrála'), sluzba: Tx('odosiela služba'), nasucho: Tx('nasucho (len zápis)') };
  const KTO = { sluzba: 'ok', centrala: 'wait', spravca: 'do' };   // farba štítku „kto to robí“
  const tu = () => M.st.cur === 'nastavenia' || M.st.cur === 'centrala';   // karta Centrála je od 19. 11. 2026 aj vlastná obrazovka (m_centrala.js)
  /* Čistá logika (test): text zo služby bez názvu nastavenia – na obrazovke ostane vecná veta. */
  const cisti = t => String(t == null ? '' : t).replace(/\s*\((?:nastavenie|setting) [^)]*\)/g, '').replace(/nastavenie [a-z_]+\.[a-z_.]+/g, 'nastavenie inštalácie')
    .replace(/hodnot(u|e) (centrala|sluzba|nasucho)(?![a-z_.])/g, (m, k, v) => 'hodnot' + k + ' „' + ({ centrala: 'centrála', sluzba: 'služba' }[v] || v) + '“')
    .replace(/setting [a-z_]+\.[a-z_.]+/g, 'installation setting')   // text služby ostáva vo svojom jazyku: slovenský kus sa nahrádza slovenským, anglický anglickým (nezávisle od jazyka obrazovky)
    .replace(/value (centrala|sluzba|nasucho)(?![a-z_.])/g, (m, v) => 'value “' + { centrala: 'Controller', sluzba: 'service', nasucho: 'dry run' }[v] + '”');
  /* Čistá logika (test): ako dlho niečo čaká – minúty → „5 min“ / „2 h 5 min“ / „3 d“. */
  const vek = m => (m == null ? Tx('vek neznámy') : m < 60 ? m + ' min' : m < 1440 ? Math.floor(m / 60) + ' h ' + (m % 60) + ' min' : Math.floor(m / 1440) + ' d');
  const cas = ts => (ts ? new Date(ts * 1000).toLocaleString(I18N.loc, { day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—');
  const riadok = (popis, hodnota) => { const d = el('div', 'm-kv'); d.append(el('span', null, popis), el('b', null, hodnota)); return d; };
  const odkaz = (text, href, male) => { const a = el('a', 'm-link m-gap', text); a.href = href; a.append(el('small', null, male || '›')); return a; };

  /* Voľba jazyka (SK · EN, 22. 11. 2026): uloží sa v zariadení aj k účtu a stránka sa načíta znova. Ukáže sa, len keď služba jazyky pozná. */
  function jazyk(main) {
    if (typeof I18N === 'undefined' || I18N.jazyky.length < 2) return;
    const k = el('div', 'm-card m-lang'); I18N.prepinac(k, true);
    main.append(el('div', 'm-lbl', Tx('Jazyk · Language')), k);
  }

  function render(main) {
    const u = M.st.user || {}, spravca = (u.role || '') === 'admin';
    main.append(el('div', 'm-lbl', Tx('Prihlásený')));
    const k = el('div', 'm-card'); k.append(riadok(Tx('Meno'), u.name || '—'), riadok(Tx('E-mail'), u.email || '—'), riadok(Tx('Rola'), spravca ? Tx('správca') : Tx('používateľ'))); main.append(k);
    jazyk(main);

    main.append(el('div', 'm-lbl', Tx('Úvodná stránka po prihlásení')));
    const uv = el('div', 'm-card', Tx('Načítavam…')); main.append(uv, odkaz(Tx('🏠 Zmeniť na Portáli'), '/portal', '☆ ›'));
    api('/api/portal').then(p => {
      if (!uv.isConnected) return;
      const t = p && p.ok && p.uvod ? (p.dlazdice || []).find(x => x.id === p.uvod) : null;
      uv.textContent = !p || !p.ok ? Tx('Nepodarilo sa zistiť.') : t ? (t.ikona || '') + ' ' + (t.nazov || p.uvod) + (t.m ? '' : Tx(' – na mobile sa otvorí Portál (táto časť tu nemá obrazovku)')) : Tx('🏠 Portál');
    });

    main.append(el('div', 'm-lbl', Tx('Heslo')));
    main.append(el('div', 'm-card', Tx('Heslo zmeníš na prihlasovacej obrazovke: odhlás sa (Viac → Odhlásiť) a ťukni na „Zabudol som heslo“ – odkaz na nové heslo príde e-mailom.')));

    if (spravca && M.ma('centrala')) {   // 19. 11. 2026: Centrála má vlastnú obrazovku (Viac → Centrála); tu ostáva odkaz
      main.append(el('div', 'm-lbl', Tx('Centrála (správca)')));
      const b = btn('m-link', Tx('🛰 Centrála'), () => M.go('centrala')); b.append(el('small', null, Tx('má vlastnú obrazovku ›'))); main.append(b);
    } else if (spravca) {
      main.append(el('div', 'm-lbl', Tx('Centrála (správca)')));
      const c = el('div', 'm-card m-cen', Tx('Načítavam…')); main.append(c); centrala(c);
      if (M.aiMotor) M.aiMotor.dostupny().then(ano => { if (ano && c.isConnected) c.after(btn('m-link m-gap', Tx('🤖 AI motor'), () => M.aiMotor.open())); });
    }
    main.append(el('div', 'm-lbl', Tx('Ostatné')), odkaz(Tx('⚙ Otvoriť v plnej verzii'), '/?full=1#view:settings', '›'));
    main.append(el('div', 'm-sub m-pad', Tx('Schránky, upozornenia, moduly, pravidlá odosielateľov, používatelia a záznam zmien sa nastavujú v plnej verzii.')));
  }

  /* Karta Centrála – stav na čítanie; jediná zmena je zrušenie čakajúceho znamenia (nič neodošle, centrála ho len prestane vidieť). */
  async function centrala(c, d) {
    d = d || await api('/api/centrala');
    if (!c.isConnected || !tu()) return;
    c.textContent = '';
    if (!d || !d.ok) { c.append(Tx('Stav centrály sa nepodarilo načítať') + (d && d.error ? ' (' + d.error + ')' : '') + '.'); return; }
    const st = d.stav || {}, o = st.okno || {}, lab = OKNO[o.stav] || OKNO.nezname, po = st.posledna_odpoved, n = st.navrhy || {}, a = d.auto || {}, z = st.znamenia;
    const ins = d.instalacia || {}, ma = ins.ma !== false;   // krok S1: inštalácia bez centrály má vlastný stav karty
    const zh = d.zhrnutie && d.zhrnutie.veta ? d.zhrnutie : null;   // 19. 11. 2026: jeden jasný stav navrchu (src/modules/centrala_zhrnutie.py)
    const zapnutie = () => { if (M.centralaZapnutie) M.centralaZapnutie.vloz(c, d, nd => centrala(c, nd)); };   // časť „Zapnutie centrály“ – ui/m/m_centrala_zapnutie.js
    if (zh) { c.append(el('div', 'm-cen-veta ' + (zh.ton || 'neviem'), zh.veta)); if (zh.dalej) c.append(el('div', 'm-cen-dalej', zh.dalej)); if (zh.vysvetlenie) c.append(el('div', 'm-sub', zh.vysvetlenie)); }
    else if (!ma) c.append(el('div', 'm-subj', Tx('Táto inštalácia centrálu nemá.')), el('div', 'm-sub', Tx('Úlohy kancelárie robí služba.')));
    else if (!d.nastavena) c.append(el('div', 'm-sub', Tx('Centrála nie je v tejto inštalácii nastavená.')));
    if (zh) zapnutie();   // hneď pod stavom, nad „Kto robí čo“
    if (ma) { const ok = el('div', 'm-kv'); ok.append(el('span', null, Tx('Okno centrály'))); const b = el('b'); b.append(el('span', 'm-chip ' + lab[1], lab[0])); ok.append(b); c.append(ok); }
    if (ma && o.dovod) c.append(el('div', 'm-sub', cisti(o.dovod)));
    if (Array.isArray(ins.kto_co)) {
      c.append(el('div', 'm-lbl', Tx('Kto robí čo')));
      for (const x of ins.kto_co) {
        const r = el('div', 'm-kv m-kto'), b = el('b'); r.append(el('span', null, x.uloha)); b.append(el('span', 'm-chip ' + (KTO[x.kto] || 'wait'), x.kto_text)); r.append(b);
        c.append(r, el('div', 'm-sub', x.popis));
      }
    } else c.append(el('div', 'm-sub', Tx('Kto robí čo: údaj sa nepodarilo načítať') + (ins.chyba ? ' (' + ins.chyba + ')' : '') + '.'));
    c.append(riadok(Tx('Automatické odpovede'), a.rezim ? (REZIM[a.rezim] || a.rezim) : '—'));
    if (a.chyba && a.rezim) c.append(el('div', 'm-sub', cisti(a.chyba)));
    c.append(riadok(Tx('Posledná automatická odpoveď'), po && po.chyba ? Tx('chyba čítania') : po ? (po.vek_min == null ? Tx('${cas} · pred vek neznámy', {cas: cas(po.ts)}) : Tx('${cas} · pred ${vek}', {cas: cas(po.ts), vek: vek(po.vek_min)})) : Tx('zatiaľ žiadna')));
    if (po && !po.chyba) c.append(el('div', 'm-sub', (po.kanal || '') + ' · ' + (po.pripad || '')));
    c.append(riadok(Tx('Rozpracované návrhy'), n.chyba ? Tx('chyba čítania') : String(n.pocet || 0)));
    c.append(el('div', 'm-lbl', (ma ? Tx('Čakajúce znamenia') : Tx('Čaká na správcu')) + (Array.isArray(z) ? ' · ' + z.length : '')));
    if (!Array.isArray(z)) c.append(el('div', 'm-sub', Tx('Nenastavené') + (z && z.dovod ? ' – ' + cisti(z.dovod) : z && z.chyba ? Tx(' – chyba čítania: ') + z.chyba : '') + '.'));
    else if (!z.length) c.append(el('div', 'm-sub', ma ? Tx('Žiadne znamenie nečaká.') : Tx('Nič nečaká – služba všetko vybavila sama.')));
    else for (const x of z) {
      const dlho = st.upozornit_min && x.vek_min != null && x.vek_min > st.upozornit_min;
      const r = el('div', 'm-zn' + (dlho ? ' late' : '')), t = el('div', 'm-zn-t');
      t.append(el('div', 'm-subj', (DRUH[x.druh] || x.druh || '') + ' · ' + (x.nazov || '')), el('div', 'm-sub', Tx('čaká ') + vek(x.vek_min) + Tx(' · od ') + cas(x.ts)));
      if (x.co) t.append(el('div', 'm-sub', x.co));
      r.append(t, dvakrat(btn('m-btn danger', ma ? Tx('Zrušiť') : Tx('Uzavrieť')), ma ? Tx('Zrušiť') : Tx('Uzavrieť'), Tx('Naozaj?'), () => zrus(c, x)));
      c.append(r);
    }
    if (Array.isArray(z) && z.length) c.append(el('div', 'm-sub', ma ? Tx('Zrušenie znamenia nič neodošle – centrála ho len prestane vidieť.') : Tx('Položku vybav ručne v aplikácii a potom ju tu uzavri – uzavretie nič neodošle.')));
    if (!zh) zapnutie();   // bez stavovej vety (staršia služba) ostáva časť na pôvodnom mieste
    const f = el('div', 'm-acts flat m-gap'); f.append(btn('m-btn', Tx('⟳ Obnoviť stav'), () => { c.textContent = Tx('Načítavam…'); centrala(c); })); c.append(f);
    c.append(el('div', 'm-sub', Tx('Stav k ') + cas(d.cas) + '. ' + (ma ? Tx('Povolenia, zamietnutia, log a prepínače (odosielanie, zápis) sú v plnej verzii.') : Tx('Zamietnutia, záznam a prepínače (odosielanie, zápis) sú v plnej verzii.'))));
  }
  async function zrus(c, x) {
    const d = await api('/api/centrala', { action: 'zrus_znamenie', id: x.id, ts: Number(x.ts) });
    if (d && d.ok) { toast(Tx('Znamenie zrušené: ') + ((d.zrusene || {}).nazov || '')); centrala(c, d); return; }
    toast(Tx('⚠️ Znamenie sa nepodarilo zrušiť: ') + ((d && d.error) || Tx('bez spojenia')), 6); centrala(c);
  }

  M.nastavenia = { vek, cisti, centrala, jazyk };
  M.screen('nastavenia', { title: Tx('Nastavenia'), parent: 'viac', render });
})();
