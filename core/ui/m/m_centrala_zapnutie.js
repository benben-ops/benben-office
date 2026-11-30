/* Mobilné zobrazenie – časť „Zapnutie centrály“ v karte Centrála (len správca; krok 3, 19. 11. 2026).
   Údaje: d.zapnutie z GET /api/centrala (rezim: mimo_balika | balik_chyba | balik, veta, riadky, ukony, poistky, sparovanie, instrukcie_navrh,
   prikaz_zotrvanie – prázdny, keď je zotrvanie zapnuté).
   Úkony: POST /api/centrala {action: priprav | dopln_instrukcie (+nazov, oslovenie, jazyk) | nainstaluj_doplnok | uloz_kluc_robota (+hodnota, nahradit)
   | sparuj (+kod) | len_povolenych | zapni (+okno) | vypni | prihlas_start | prihlas_kod (+kod) | prihlas_zrus}; Zapnúť a Vypnúť na druhé ťuknutie.
   V režimoch mimo_balika a balik_chyba je len stav – žiadne tlačidlá ani polia. Kľúč robota aj párovací kód sa po odoslaní z poľa zmažú.
   Žiadne štýly v kóde – triedy z m.css. */
(() => {
  const { el, btn, api, toast, dvakrat } = M;
  const OKNO_PREDVOLENE = 'centrala';   // HARDCODED: návrh názvu okna centrály v poli (správca ho môže prepísať)
  const NAZOV = { priprav: Tx('Pripraviť'), dopln_instrukcie: Tx('Doplnenie inštrukcií'), nainstaluj_doplnok: Tx('Inštalácia doplnku Telegram'), sparuj: Tx('Spárovanie'), len_povolenych: Tx('Prijímať len povolených'), uloz_kluc_robota: Tx('Uloženie kľúča'), zapni: Tx('Zapnutie centrály'), vypni: Tx('Vypnutie centrály'), prihlas_start: Tx('Prihlásenie centrály'), prihlas_kod: Tx('Prihlásenie centrály'), prihlas_zrus: Tx('Zrušenie prihlásenia') };
  let posledny = null, bezi = false;    // výsledok posledného úkonu; práve prebieha úkon

  /* Čistá logika (test): ktoré ovládače sa majú ukázať. */
  const ovladace = z => { const u = (z && z.rezim === 'balik' && z.ukony) || {}; return { prihlas: !!u.prihlas, kod: !!(z && z.rezim === 'balik' && z.prihlasenie && z.prihlasenie.caka), kluc: !!u.kluc, nahradit: !!u.kluc_existuje, priprav: !!u.priprav, instrukcie: !!u.polia_instrukcii, doplnok: !!u.doplnok, sparuj: !!u.sparuj, len_povolenych: !!u.len_povolenych, zotrvanie: !!(z && z.rezim === 'balik' && z.prikaz_zotrvanie), zapni: z && z.rezim === 'balik' ? !!u.zapni : null, vypni: !!u.vypni }; };

  function pole(typ, popis, hodnota) {
    const i = el('input', 'm-field'); i.type = typ; i.autocomplete = typ === 'password' ? 'new-password' : 'off'; i.autocapitalize = 'off'; i.spellcheck = false;
    i.placeholder = popis; i.setAttribute('aria-label', popis); if (hodnota) i.value = hodnota;
    return i;
  }

  async function ukon(action, extra, obnov) {
    if (bezi) return;
    bezi = true; toast((NAZOV[action] || Tx('Úkon')) + Tx(' – pracujem…'), 10);
    const d = await api('/api/centrala', Object.assign({ action }, extra || {}));
    bezi = false;
    if (d && d.ok && d.ukon) { posledny = d.ukon; toast((NAZOV[action] || Tx('Úkon')) + ': ' + (d.ukon.ok ? Tx('hotovo') : Tx('nepodarilo sa')), 5); obnov(d); return; }
    posledny = { druh: action, ok: false, error: (d && d.error) || Tx('bez spojenia'), vystup: '' };
    toast('⚠️ ' + posledny.error, 6); obnov();
  }

  /* Vloží časť do karty `c`; `obnov(d?)` prekreslí kartu (s novým prehľadom alebo načítaním). */
  function vloz(c, d, obnov) {
    const z = d && d.zapnutie;
    if (!z || !z.rezim) return;
    const o = ovladace(z), box = el('div', 'm-cz'), zh = !!(d.zhrnutie && d.zhrnutie.veta), cisti = (M.nastavenia && M.nastavenia.cisti) || (t => t);
    if (zh && z.rezim !== 'balik' && !(z.poistky || []).length) return;   // stav už hovorí veta navrchu karty (19. 11. 2026) a tu nie je čo ukázať
    box.append(el('div', 'm-lbl', Tx('Zapnutie centrály')));
    if (!zh) { box.append(el('div', 'm-subj', z.veta || '')); if (z.dovod) box.append(el('div', 'm-sub', cisti(z.dovod) + '.')); }
    else if (z.rezim !== 'balik') box.append(el('div', 'm-sub', Tx('Úkony zapnutia tu nie sú – nižšie je len stav poistiek.')));
    for (const [i, r] of (z.riadky || []).entries()) {
      const k = el('div', 'm-kv m-kto'), b = el('b'); k.append(el('span', null, (i + 1) + '. ' + r.nazov)); b.append(el('span', 'm-chip ' + (r.splnene ? 'ok' : 'do'), r.splnene ? Tx('splnené') : Tx('chýba'))); k.append(b);
      const w = el('div', 'm-cz-r'); w.append(k, el('div', 'm-sub', r.text)); box.append(w);
    }
    if (posledny && z.rezim === 'balik') {
      box.append(el('div', 'm-subj', (NAZOV[posledny.druh] || Tx('Úkon')) + ': ' + (posledny.ok ? Tx('hotovo') : Tx('nepodarilo sa'))));
      if (posledny.error) box.append(el('div', 'm-sub', posledny.error));
      if (posledny.vystup) box.append(el('div', 'm-cz-kod', posledny.vystup));
    }
    if (o.kod) {                          // prihlásenie centrály (používa ho aj AI motor služby): odkaz výrobcu → kód
      const a = el('a', 'm-link', Tx('Otvoriť prihlásenie Claude')), kod = pole('text', Tx('kód z prihlasovacej stránky')), t = el('div', 'm-acts flat');
      a.href = z.prihlasenie.url; a.target = '_blank'; a.rel = 'noopener'; a.append(el('small', null, '↗'));
      t.append(btn('m-btn primary wide', Tx('Dokončiť prihlásenie'), () => { const k = kod.value.trim(); if (!k) { toast(Tx('Vlož kód')); return; } ukon('prihlas_kod', { kod: k }, obnov); }), btn('m-btn wide', Tx('Zrušiť'), () => ukon('prihlas_zrus', null, obnov)));
      box.append(el('div', 'm-lbl', Tx('Prihlásenie centrály')), a, kod, t, el('div', 'm-sub', Tx('Kód sa nikam neukladá. Rozrobené prihlásenie samo skončí po 10 minútach.')));
    } else if (o.prihlas) {
      const t = el('div', 'm-acts flat'); t.append(btn('m-btn primary wide', Tx('Prihlásiť centrálu'), () => ukon('prihlas_start', null, obnov)));
      box.append(el('div', 'm-lbl', Tx('Prihlásenie centrály')), t, el('div', 'm-sub', Tx('Prihlasuje sa účtom človeka. ') + (z.motor_na_kluci ? Tx('Centrála sa prihlasuje účtom; AI motor služby beží na kľúči API – kľúč sa centrály netýka.') : Tx('To isté prihlásenie používa centrála aj AI motor služby.'))));
    } else if (z.rezim === 'balik' && z.ukony.prihlas_dovod) box.append(el('div', 'm-sub', Tx('Prihlásiť sa teraz nedá: ') + cisti(z.ukony.prihlas_dovod) + '.'));
    if (o.kluc) {
      const kluc = pole('password', Tx('kľúč robota od @BotFather')), a = el('div', 'm-acts flat');
      let nah = null;
      box.append(el('div', 'm-lbl', Tx('Kľúč robota Telegram')), kluc);
      if (o.nahradit) { const l = el('label', 'm-cz-check'); nah = el('input'); nah.type = 'checkbox'; l.append(nah, Tx('nahradiť uložený kľúč')); box.append(l); }
      a.append(btn('m-btn wide', Tx('Uložiť kľúč', null, 'kluc_robota'), () => { const h = kluc.value.trim(); kluc.value = ''; if (!h) { toast(Tx('Vlož kľúč robota')); return; } ukon('uloz_kluc_robota', { hodnota: h, nahradit: !!(nah && nah.checked) }, obnov); }));
      box.append(a, el('div', 'm-sub', Tx('Kľúč sa uloží do súboru s právami 600. Nikde sa nezobrazí a nezapíše sa do záznamov.')));
    }
    if (o.instrukcie) {                   // tri údaje do inštrukcií centrály; Pripraviť (nové súbory) alebo Doplniť (len nevyplnené miesta)
      const n = z.instrukcie_navrh || {}, a = el('div', 'm-acts flat'), akcia = o.priprav ? 'priprav' : 'dopln_instrukcie';
      const polia = [['nazov', pole('text', Tx('názov inštalácie (napr. názov organizácie)'), n.nazov), 80], ['oslovenie', pole('text', Tx('ako má centrála správcu oslovovať'), n.oslovenie), 60], ['jazyk', pole('text', Tx('jazyk komunikácie (napr. slovenčina)'), n.jazyk), 40]];
      box.append(el('div', 'm-lbl', Tx('Inštrukcie centrály')));
      for (const [, p, najviac] of polia) { p.maxLength = najviac; box.append(p); }
      a.append(btn('m-btn wide', o.priprav ? Tx('Pripraviť súbory centrály') : Tx('Doplniť inštrukcie'), () => {
        const h = {}; for (const [k, p] of polia) h[k] = p.value.trim();
        if (!h.nazov || !h.oslovenie || !h.jazyk) { toast(Tx('Vyplň všetky tri polia')); return; }
        ukon(akcia, h, obnov); }));
      box.append(a, el('div', 'm-sub', o.priprav ? Tx('Všetky tri údaje sú povinné. Pripraviť vytvorí súbory centrály a pri vypnutej centrále hneď nainštaluje aj doplnok Telegram.')
        : Tx('Doplnia sa len nevyplnené miesta; ostatný text inštrukcií ostáva a pôvodný súbor sa odloží ako záloha.')));
    }
    if (o.doplnok) {
      const a = el('div', 'm-acts flat'); a.append(btn('m-btn wide', Tx('Nainštalovať doplnok Telegram'), () => ukon('nainstaluj_doplnok', null, obnov)));
      box.append(el('div', 'm-lbl', Tx('Doplnok Telegram')), a, el('div', 'm-sub', Tx('Nainštaluje sa len pre projekt centrály; trvá to aj niekoľko minút.')));
    } else if (z.rezim === 'balik' && z.ukony.doplnok_dovod) box.append(el('div', 'm-sub', Tx('Doplnok Telegram sa teraz nainštalovať nedá: ') + z.ukony.doplnok_dovod + '.'));
    if (o.sparuj) {                       // robot pošle kód, správca ho vloží sem; kód sa nikam neukladá
      const kod = pole('text', Tx('kód od robota (6 znakov)')), a = el('div', 'm-acts flat'), s = z.sparovanie || {}; kod.maxLength = 6;
      a.append(btn('m-btn primary wide', Tx('Spárovať'), () => { const k = kod.value.trim(); kod.value = ''; if (!k) { toast(Tx('Vlož kód od robota')); return; } ukon('sparuj', { kod: k }, obnov); }));
      box.append(el('div', 'm-lbl', Tx('Spárovanie účtu Telegram')), el('div', 'm-sub', (s.bezi ? '' : Tx('Najprv zapni centrálu – kód vydáva robot, len keď centrála beží. ')) + Tx('Napíš robotovi centrály v Telegrame ľubovoľnú správu. Odpovie po anglicky a pošle kód (6 znakov na konci správy).')), kod, a,
        el('div', 'm-sub', Tx('Kód platí hodinu a nikam sa nezapisuje. Po spárovaní robot prijíma správy len od povolených odosielateľov.')));
      if (z.prikaz_okno) box.append(el('div', 'm-sub', Tx('Ak robot do minúty neodpovie, okno centrály pravdepodobne čaká na jednorazové potvrdenie pri prvom spustení – správca ho uvidí v termináli na počítači inštalácie:')), el('div', 'm-cz-kod', z.prikaz_okno));
    }
    if (o.len_povolenych) {
      const a = el('div', 'm-acts flat'); a.append(btn('m-btn wide', Tx('Prijímať len povolených'), () => ukon('len_povolenych', null, obnov)));
      box.append(el('div', 'm-lbl', Tx('Spárovanie účtu Telegram')), a, el('div', 'm-sub', Tx('Účet je spárovaný, ale robot ešte posiela párovací kód aj neznámym. Týmto prestane.')));
    }
    if (o.zapni !== null) {
      const okno = pole('text', Tx('názov okna centrály'), z.okno || OKNO_PREDVOLENE), a = el('div', 'm-acts flat'); okno.maxLength = 40;
      box.append(el('div', 'm-lbl', Tx('Úkony')));
      if (o.priprav && !o.instrukcie) a.append(btn('m-btn wide', Tx('Pripraviť súbory centrály'), () => ukon('priprav', null, obnov)));
      const zap = dvakrat(btn('m-btn primary wide', Tx('Zapnúť centrálu')), Tx('Zapnúť centrálu'), Tx('Naozaj zapnúť?'), () => ukon('zapni', { okno: okno.value.trim() }, obnov));
      zap.disabled = !o.zapni; a.append(zap);
      if (o.vypni) a.append(dvakrat(btn('m-btn danger wide', Tx('Vypnúť centrálu')), Tx('Vypnúť centrálu'), Tx('Naozaj vypnúť?'), () => ukon('vypni', null, obnov)));
      box.append(okno, a);
      if (!o.zapni && z.ukony.zapni_dovod) box.append(el('div', 'm-sub', Tx('Zapnúť sa nedá: ') + z.ukony.zapni_dovod + '.'));
      if (o.zotrvanie) box.append(el('div', 'm-sub', Tx('Zotrvanie účtu zapína správca systému jedným príkazom (ťuknutím sa označí):')), el('div', 'm-cz-kod', z.prikaz_zotrvanie));
    }
    for (const p of z.poistky || []) {
      const k = el('div', 'm-kv m-kto'), b = el('b'); k.append(el('span', null, p.nazov)); b.append(el('span', 'm-chip ' + (p.stav === 'ok' ? 'ok' : p.stav === 'info' ? 'wait' : 'do'), p.stav === 'ok' ? Tx('v poriadku') : p.stav === 'info' ? Tx('mimo balíka') : Tx('pozor'))); k.append(b);   // info = vecná veta bez varovania
      const w = el('div', 'm-cz-r'); w.append(k, el('div', 'm-sub', p.text)); box.append(w);
    }
    c.append(box);
  }

  M.centralaZapnutie = { vloz, ovladace };
})();
