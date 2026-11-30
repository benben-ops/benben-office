/* Centrála – krok 3 (19. 11. 2026) — časť „Zapnutie centrály“ na karte Nastavenia › Centrála (len správca).
   Údaje: pole d.zapnutie z GET /api/centrala (src/modules/centrala_zapnutie.py): rezim (mimo_balika | balik_chyba | balik), veta, riadky,
   ukony, poistky, sparovanie, instrukcie_navrh a príkaz zotrvania (prázdny, keď je zotrvanie zapnuté). Úkony: POST /api/centrala
   {action: priprav | dopln_instrukcie (+nazov, oslovenie, jazyk) | nainstaluj_doplnok | uloz_kluc_robota (+hodnota, nahradit) | sparuj (+kod)
   | len_povolenych | zapni (+okno) | vypni | prihlas_start | prihlas_kod (+kod) | prihlas_zrus} → nový prehľad + ukon {ok, vystup, error}.
   Zapnúť a Vypnúť sa potvrdzujú druhým ťuknutím. V režimoch mimo_balika a balik_chyba je len stav – žiadne tlačidlá ani polia.
   Kľúč robota aj párovací kód sa po odoslaní z poľa zmažú a nikde sa nezobrazujú. Bez štýlov v kóde (triedy .cen* a .cz-* v styles.css); karta sa prekresľuje cez window.Centrala.draw. */
(function(){
  const e = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const POTVRD_MS = 6000;            // ako dlho po prvom ťuknutí platí čakanie na potvrdenie
  const OKNO_PREDVOLENE = 'centrala'; // HARDCODED: návrh názvu okna centrály v poli (správca ho môže prepísať)
  const NAZOV = { priprav: Tx('Pripraviť'), dopln_instrukcie: Tx('Doplnenie inštrukcií'), nainstaluj_doplnok: Tx('Inštalácia doplnku Telegram'), sparuj: Tx('Spárovanie'), len_povolenych: Tx('Prijímať len povolených'), uloz_kluc_robota: Tx('Uloženie kľúča'), zapni: Tx('Zapnutie centrály'), vypni: Tx('Vypnutie centrály'), prihlas_start: Tx('Prihlásenie centrály'), prihlas_kod: Tx('Prihlásenie centrály'), prihlas_zrus: Tx('Zrušenie prihlásenia') };
  const POISTKA = { ok: [Tx('v poriadku'), 'ok'], pozor: [Tx('pozor'), 'neviem'], info: [Tx('mimo balíka'), 'info'] };   // info = vecná veta bez varovania (zákazy spravované mimo balíka)
  const cisti = t => window.Centrala && Centrala.cisti ? Centrala.cisti(t) : String(t == null ? '' : t);   // text zo služby bez názvu nastavenia
  let posledny = null, bezi = false;   // výsledok posledného úkonu (ostáva na karte do ďalšieho úkonu); práve prebieha úkon

  const stit = (ok, ano, nie) => `<span class="cen-stit cen-${ok ? 'ok' : 'neviem'}">${ok ? ano : nie}</span>`;

  function poistky(p){
    if (!p || !p.length) return '';
    return `<h4>${Tx('Poistky')}</h4><ul class="cz-zoz">` + p.map(x => { const l = POISTKA[x.stav] || POISTKA.pozor;
      return `<li><span class="cen-stit cen-${l[1]}">${l[0]}</span> <b>${e(x.nazov)}</b><div class="cen-note">${e(x.text)}</div></li>`; }).join('') + '</ul>';
  }

  function vysledok(){
    if (!posledny) return '';
    return `<div class="cz-vysledok${posledny.ok ? '' : ' cz-zle'}"><b>${e(NAZOV[posledny.druh] || Tx('Úkon'))}: ${posledny.ok ? Tx('hotovo') : Tx('nepodarilo sa')}</b>
      ${posledny.error ? '<div>' + e(posledny.error) + '</div>' : ''}${posledny.vystup ? '<pre class="cz-kod">' + e(posledny.vystup) + '</pre>' : ''}</div>`;
  }

  function ukony(z){
    const u = z.ukony || {};
    let h = `<h4>${Tx('Kľúč robota Telegram')}</h4><div class="cz-pole">`
      + `<input type="password" class="cz-inp" id="czKluc" autocomplete="new-password" autocapitalize="off" spellcheck="false" placeholder="${Tx('kľúč od @BotFather')}" aria-label="${Tx('Kľúč robota Telegram')}">`
      + `<button class="btn btn-ghost cz-btn" data-cz="uloz_kluc_robota">${Tx('Uložiť kľúč', null, 'ui_centrala')}</button></div>`;
    if (u.kluc_existuje) h += `<label class="cz-check"><input type="checkbox" id="czNahradit"> ${Tx('nahradiť uložený kľúč')}</label>`;
    h += `<div class="cen-note">${Tx('Kľúč sa uloží do súboru s právami 600 na počítači inštalácie. Nikde sa nezobrazí a nezapíše sa do záznamov. Jeden robot = jedna centrála.')}</div>`;
    if (u.polia_instrukcii) {
      const n = z.instrukcie_navrh || {}, pole = (id, popis, hodnota, najviac) => `<input type="text" class="cz-inp" id="${id}" value="${e(hodnota || '')}" maxlength="${najviac}" autocomplete="off" placeholder="${popis}" aria-label="${popis}">`;
      h += `<h4>${Tx('Inštrukcie centrály')}</h4><div class="cz-pole">` + pole('czNazov', Tx('názov inštalácie (napr. názov organizácie)'), n.nazov, 80)
        + pole('czOslovenie', Tx('ako má centrála správcu oslovovať'), n.oslovenie, 60) + pole('czJazyk', Tx('jazyk komunikácie (napr. slovenčina)'), n.jazyk, 40)
        + `<button class="btn btn-ghost cz-btn" data-cz="${u.priprav ? 'priprav' : 'dopln_instrukcie'}">${u.priprav ? Tx('Pripraviť súbory centrály') : Tx('Doplniť inštrukcie')}</button></div>`
        + `<div class="cen-note">${Tx('Tri údaje sa doplnia do inštrukcií centrály; všetky sú povinné. Jeden riadok: písmená, číslice, medzera a znaky . , - \' &amp; + / ( ).')} `
        + (u.priprav ? Tx('Pripraviť vytvorí súbory centrály (existujúce neprepíše) a pri vypnutej centrále hneď nainštaluje aj doplnok Telegram.') : Tx('Doplnia sa len nevyplnené miesta; ostatný text inštrukcií ostáva a pôvodný súbor sa odloží ako záloha.')) + '</div>';
    }
    else if (u.priprav) h += `<h4>${Tx('Súbory centrály')}</h4><div class="cz-pole"><button class="btn btn-ghost cz-btn" data-cz="priprav">${Tx('Pripraviť súbory centrály')}</button></div>`;
    if (u.doplnok) h += `<h4>${Tx('Doplnok Telegram')}</h4><div class="cz-pole"><button class="btn btn-ghost cz-btn" data-cz="nainstaluj_doplnok">${Tx('Nainštalovať doplnok Telegram')}</button></div><div class="cen-note">${Tx('Nainštaluje sa len pre projekt centrály; trvá to aj niekoľko minút.')}</div>`;
    else if (u.doplnok_dovod) h += `<h4>${Tx('Doplnok Telegram')}</h4><div class="cen-note">${Tx('Doplnok sa teraz nainštalovať nedá: ${e(u.doplnok_dovod)}.', {'e(u.doplnok_dovod)': e(u.doplnok_dovod)})}</div>`;
    h += sparovanie(z);
    h += `<h4>${Tx('Úkony')}</h4><div class="cz-pole">`;
    h += `<input type="text" class="cz-inp cz-inp-kratke" id="czOkno" value="${e(z.okno || OKNO_PREDVOLENE)}" maxlength="40" autocapitalize="off" spellcheck="false" aria-label="${Tx('Názov okna centrály')}">`
      + `<button class="btn btn-primary cz-btn" data-cz="zapni" data-popis="${Tx('Zapnúť centrálu')}"${u.zapni ? '' : ' disabled'}>${Tx('Zapnúť centrálu')}</button>`;
    if (u.vypni) h += `<button class="btn btn-ghost cz-btn cz-vypni" data-cz="vypni" data-popis="${Tx('Vypnúť centrálu')}">${Tx('Vypnúť centrálu')}</button>`;
    h += '</div>';
    if (!u.zapni && u.zapni_dovod) h += `<div class="cen-note">${Tx('Zapnúť sa nedá: ${e(u.zapni_dovod)}.', {'e(u.zapni_dovod)': e(u.zapni_dovod)})}</div>`;
    h += `<div class="cen-note">${Tx('Zapnutie zapíše nastavenie, zapne službu centrály a overí, že okno beží – môže trvať aj niekoľko minút. Zapnúť sa dá aj pred spárovaním účtu Telegram. Vypnutie vráti inštaláciu k stavu „úlohy kancelárie robí služba“. Oboje sa potvrdzuje druhým ťuknutím a zapíše sa do záznamu.')}</div>`;
    return h;
  }

  /* Prihlásenie centrály (používa ho aj AI motor služby – okrem prípadu, keď motor beží na kľúči API: z.motor_na_kluci): odkaz výrobcu → kód.
     Ponúka sa len keď chýba a centrála nebeží. */
  function prihlasenie(z){
    const u = z.ukony || {}, p = z.prihlasenie || {};
    const spolu = z.motor_na_kluci ? Tx('Centrála sa prihlasuje účtom; AI motor služby beží na kľúči API – kľúč sa centrály netýka.') : Tx('To isté prihlásenie používa centrála aj AI motor služby.');
    let h = `<h4>${Tx('Prihlásenie centrály')}</h4>`;
    if (p.caka) return h + `<div class="cen-note"><b>1.</b> ${Tx('Otvor odkaz a prihlás sa svojím účtom Claude: <a href="${e(p.url)}" target="_blank" rel="noopener">otvoriť prihlásenie Claude ↗</a>', {'e(p.url)': e(p.url)})}</div>
      <div class="cen-note"><b>2.</b> ${Tx('Stránka ukáže kód – vlož ho sem:')}</div>
      <div class="cz-pole"><input type="text" class="cz-inp" id="czKod" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="${Tx('kód z prihlasovacej stránky')}" aria-label="${Tx('Kód z prihlasovacej stránky')}">
      <button class="btn btn-primary cz-btn" data-cz="prihlas_kod">${Tx('Dokončiť prihlásenie')}</button><button class="btn btn-ghost cz-btn" data-cz="prihlas_zrus">${Tx('Zrušiť')}</button></div>
      <div class="cen-note">${Tx('Kód sa nikam neukladá. Rozrobené prihlásenie samo skončí po 10 minútach.')}</div>`;
    if (u.prihlas) return h + `<div class="cz-pole"><button class="btn btn-primary cz-btn" data-cz="prihlas_start">${Tx('Prihlásiť centrálu')}</button></div><div class="cen-note">${Tx('Prihlasuje sa účtom človeka.')} ` + e(spolu) + '</div>';
    return h + `<div class="cen-note">${e(u.prihlas_dovod ? Tx('Prihlásiť sa teraz nedá: ') + cisti(u.prihlas_dovod) + '.' : (z.motor_na_kluci ? Tx('Prihlásené. ') + spolu : Tx('Prihlásené – to isté prihlásenie používa centrála aj AI motor.')))}</div>`;
  }

  /* Spárovanie účtu Telegram správcu: robot pošle kód, správca ho vloží sem. Kód sa nikam neukladá. */
  function sparovanie(z){
    const u = z.ukony || {}, s = z.sparovanie || {};
    let h = '';
    if (u.sparuj) h += `<h4>${Tx('Spárovanie účtu Telegram')}</h4>
      <div class="cen-note">${Tx('${1}Zo svojho účtu Telegram napíš robotovi centrály ľubovoľnú správu. Robot odpovie po anglicky a pošle kód (6 znakov na konci správy). Kým nie si spárovaný, tvoja správa sa k centrále nedostane.', {1: s.bezi ? '' : Tx('Najprv zapni centrálu – kód vydáva robot, len keď centrála beží. ')})}</div>
      <div class="cz-pole"><input type="text" class="cz-inp cz-inp-kratke" id="czParKod" maxlength="6" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="${Tx('kód od robota')}" aria-label="${Tx('Párovací kód od robota')}">
      <button class="btn btn-primary cz-btn" data-cz="sparuj">${Tx('Spárovať')}</button></div>
      <div class="cen-note">${Tx('${1}Kód platí hodinu a nikam sa nezapisuje. Po spárovaní robot prijíma správy len od povolených odosielateľov.', {1: s.cakaju ? Tx('Robot už kód vydal (čakajúce párovania: ') + e(s.cakaju) + '). ' : ''})}</div>`;
    if (u.sparuj && z.prikaz_okno) h += `<div class="cen-note">${Tx('Ak robot do minúty neodpovie, okno centrály pravdepodobne čaká na jednorazové potvrdenie pri prvom spustení. Správca ho uvidí v termináli na počítači inštalácie (potvrdenie klávesom Enter, odpojenie Ctrl+b, potom d):')}</div><pre class="cz-kod">${e(z.prikaz_okno)}</pre>`;
    if (u.len_povolenych) h += `<h4>${Tx('Spárovanie účtu Telegram')}</h4><div class="cz-pole"><button class="btn btn-ghost cz-btn" data-cz="len_povolenych">${Tx('Prijímať len povolených')}</button></div><div class="cen-note">${Tx('Účet je spárovaný, ale robot ešte posiela párovací kód aj neznámym. Týmto prestane.')}</div>`;
    return h;
  }

  function rucne(z){
    if (!z.prikaz_zotrvanie) return '';   // zotrvanie je zapnuté → žiadny návod
    return `<h4>${Tx('Zotrvanie účtu (ručne, správca systému)')}</h4>
      <div class="cen-note">${Tx('Vyžaduje správcovské práva, preto ho služba nespúšťa. Jeden príkaz, raz:')}</div>
      <div class="cz-pole"><pre class="cz-kod cz-kod-riadok" id="czZotrvanie">${e(z.prikaz_zotrvanie)}</pre><button class="btn btn-ghost cz-btn" data-cz="kopiruj">${Tx('Skopírovať')}</button></div>`;
  }

  /* Vráti HTML časti; volá ju ui/centrala.js pri každom kreslení karty. Bez údaju (staršia služba) = nič. */
  function html(d){
    const z = d && d.zapnutie;
    if (!z || !z.rezim) return z && z.chyba ? `<section class="cen-sek"><h3>${Tx('Zapnutie centrály')}</h3><div class="cen-nenast">${Tx('Stav sa nepodarilo zistiť (${e(z.chyba)}).', {'e(z.chyba)': e(z.chyba)})}</div></section>` : '';
    const zh = !!(d.zhrnutie && d.zhrnutie.veta);   // stav už hovorí veta navrchu karty (19. 11. 2026) – tu sa neopakuje
    if (zh && z.rezim !== 'balik' && !(z.poistky || []).length) return '';
    let h = `<section class="cen-sek cz"><h3>${Tx('Zapnutie centrály')}</h3>` + (zh ? (z.rezim === 'balik' ? '' : `<div class="cen-note">${Tx('Úkony zapnutia tu nie sú – nižšie je len stav poistiek.')}</div>`)
      : `<div class="cz-veta">${e(z.veta)}</div>${z.dovod ? '<div class="cen-note">' + e(cisti(z.dovod)) + '.</div>' : ''}`);
    if (z.rezim === 'balik') {
      h += '<ol class="cz-zoz cz-riadky">' + z.riadky.map(r => `<li>${stit(r.splnene, Tx('splnené'), Tx('chýba'))} <b>${e(r.nazov)}</b> <span class="cen-note">· ${e(r.kto)}</span><div class="cen-note">${e(r.text)}</div></li>`).join('') + '</ol>'
        + vysledok() + prihlasenie(z) + ukony(z) + rucne(z);
    }
    return h + poistky(z.poistky) + '</section>';
  }

  const oznam = t => { if (typeof toast === 'function') toast(t); };
  async function ukon(b){
    const a = b.dataset.cz, body = { action: a };
    if (bezi) return;
    if (a === 'uloz_kluc_robota') {
      const pole = document.getElementById('czKluc'), nah = document.getElementById('czNahradit');
      body.hodnota = pole ? pole.value.trim() : ''; body.nahradit = !!(nah && nah.checked);
      if (pole) pole.value = '';                      // kľúč v poli neostáva
      if (!body.hodnota) { oznam(Tx('Vlož kľúč robota')); return; }
    }
    if (a === 'priprav' || a === 'dopln_instrukcie') for (const [k, id] of [['nazov', 'czNazov'], ['oslovenie', 'czOslovenie'], ['jazyk', 'czJazyk']]) {
      const pole = document.getElementById(id); if (!pole) continue;      // polia nie sú (inštrukcie už existujú) → služba hodnoty nepotrebuje
      body[k] = pole.value.trim();
      if (!body[k]) { oznam(Tx('Vyplň všetky tri polia inštrukcií centrály')); pole.focus(); return; }
    }
    if (a === 'sparuj') {
      const pole = document.getElementById('czParKod'); body.kod = pole ? pole.value.trim() : '';
      if (pole) pole.value = '';                      // kód v poli neostáva
      if (!body.kod) { oznam(Tx('Vlož kód od robota')); return; }
    }
    if (a === 'prihlas_kod') {
      const pole = document.getElementById('czKod'); body.kod = pole ? pole.value.trim() : '';
      if (!body.kod) { oznam(Tx('Vlož kód')); return; }
    }
    if (a === 'zapni' || a === 'vypni') {
      if (!b.classList.contains('cen-naozaj')) {      // prvé ťuknutie len pripraví potvrdenie
        b.classList.add('cen-naozaj'); b.textContent = a === 'zapni' ? Tx('Naozaj zapnúť?') : Tx('Naozaj vypnúť?');
        setTimeout(() => { if (b.isConnected && !b.disabled) { b.classList.remove('cen-naozaj'); b.textContent = b.dataset.popis; } }, POTVRD_MS);
        return;
      }
      if (a === 'zapni') body.okno = ((document.getElementById('czOkno') || {}).value || '').trim();
    }
    bezi = true; b.disabled = true; oznam((NAZOV[a] || Tx('Úkon')) + Tx(' – pracujem…'));
    const d = await fetch('/api/centrala', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)}).then(r => r.json()).catch(() => null);
    bezi = false; body.hodnota = ''; body.kod = '';
    if (d && d.ok && d.ukon) {
      posledny = d.ukon;
      oznam((NAZOV[a] || Tx('Úkon')) + ': ' + (d.ukon.ok ? Tx('hotovo') : Tx('nepodarilo sa')));
      if (window.Centrala && Centrala.draw) Centrala.draw(d); else if (window.Centrala) Centrala.mount();
      return;
    }
    posledny = { druh: a, ok: false, error: d && d.error ? d.error : Tx('bez spojenia'), vystup: '' };
    oznam(Tx('${ukon} sa nepodaril: ${chyba}', {ukon: NAZOV[a] || Tx('Úkon'), chyba: posledny.error}));
    if (window.Centrala) Centrala.mount();
  }

  document.addEventListener('click', ev => {
    const b = ev.target.closest('[data-cz]'); if (!b) return;
    if (b.dataset.cz === 'kopiruj') {
      const t = (document.getElementById('czZotrvanie') || {}).textContent || '';
      if (navigator.clipboard && t) navigator.clipboard.writeText(t).then(() => oznam(Tx('Príkaz skopírovaný')), () => oznam(Tx('Skopírovanie zlyhalo – označ text ručne')));
      else oznam(Tx('Skopírovanie tu nie je dostupné – označ text ručne'));
      return;
    }
    ukon(b);
  });
  window.CentralaZapnutie = { html };
})();
