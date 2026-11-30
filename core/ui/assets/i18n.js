/* Jazyková vrstva obrazovky (krok 0, 22. 11. 2026). Text v programe je slovenský a je zároveň kľúčom; anglický slovník posiela služba.

   Tx(text, hodnoty, kontext)   text v jazyku obrazovky; v slovenčine vráti vstup NEZMENENÝ (s hodnotami len doplní zástupné miesta)
     Tx('Prihlásiť sa')
     Tx('Úvodná stránka po prihlásení: <b>${1}</b>', {1: nazov})   zástupné miesto sa píše ${meno} v OBYČAJNOM reťazci (nie v šablóne) –
                                                                   je to presne ten zápis, pod akým text drží register
     Tx('Prihlásenie', null, 'ui_prihlasenie_portal')              kontext = meno oblasti registra; len pri texte, ktorý má v rôznych
                                                                   oblastiach rôzne anglické znenie (povie to scripts/i18n_kontrola.py)
     Tx('Uložiť kľúč', null, 'kluc_robota')                        kontext, ktorý nie je oblasť (nezačína ui_) = variant: ten istý slovenský
                                                                   text má na tomto mieste iný význam; register ho drží ako „Uložiť kľúč|kluc_robota“
   Txn(pocet, tvar, hodnoty, variant)   tvar podľa počtu: tvar = slovenský tvar, ktorý už vybral kód (vráti sa nezmenený), alebo pole tvarov
                                ['mail', 'maily', 'mailov'] (1 / 2–4 / ostatné); v angličtine rozhodne slovník (1 / ostatné)
   Text v .html: atribút data-i18n na prvku s čistým textom (hodnota = kontext, ak treba), data-i18n-attr="title placeholder" pre atribúty.
   I18N.lang, I18N.loc ('sk-SK' | 'en-GB'), I18N.datum(), I18N.cas(), I18N.cislo(), I18N.percent(), I18N.den(), I18N.desatinne() – formát podľa jazyka.

   Jazyk a slovník: stránka má značku <script src="/assets/i18n.js" data-oblasti="…">. Služba do nej pri odoslaní stránky doplní
   data-lang a data-jazyky a pre iný jazyk než slovenčinu vloží hneď za ňu značku slovníka (/i18n/<jazyk>.<odtlačok>.js) – tá zavolá
   I18N.slovnik(). Bez slovníka (slovenčina, alebo služba, ktorá jazyky ešte nepozná) ostáva všetko po slovensky a prepínač sa neukáže.
   Chýbajúci preklad sa ukáže ako [slovenský text] a zapíše sa do konzoly – nič sa nenahrádza potichu.
   Súbor je v priečinku assets, aby ho vedela poslať aj služba spustená pred zavedením vrstvy (posiela z neho každý súbor). */
(function () {
  'use strict';
  const S = document.currentScript, D = (S && S.dataset) || {};
  const LOC = { sk: 'sk-SK', en: 'en-GB' };
  const I = window.I18N = {
    lang: 'sk', loc: LOC.sk,
    jazyky: (D.jazyky || '').split(',').filter(Boolean),   // prázdne = služba jazyky nepozná → slovenčina, prepínač sa neukáže
    T: null, K: {}, P: {}, chybaju: {},
  };
  const hotove = new WeakMap();

  function dosad(text, h) {
    return h ? String(text).replace(/\$\{([^{}]+)\}/g, (m, k) => (k in h ? h[k] : m)) : text;
  }
  function chyba(text) {
    if (!I.chybaju[text]) { I.chybaju[text] = 1; try { console.warn('i18n [' + I.lang + '] ?? ' + text); } catch (e) { /* nič */ } }
    return '[' + text + ']';
  }
  function preloz(mapa, text, nahrada, kontext) {   // medzery na okrajoch ostávajú (register drží text bez nich, dopĺňa ich kód)
    const jadro = text.trim();
    if (!jadro) return text;
    const zac = text.indexOf(jadro), k = kontext && I.K[kontext], ma = (o, t) => Object.prototype.hasOwnProperty.call(o, t || jadro);
    const v = kontext && kontext.slice(0, 3) !== 'ui_' ? jadro + '|' + kontext : null;   // variant textu: v slovníku pod kľúčom „text|variant“
    const en = v ? (ma(mapa, v) ? mapa[v] : undefined) : (k && ma(k)) ? k[jadro] : ma(mapa) ? mapa[jadro] : undefined;   // znenie oblasti; text bez rôznych znení je v spoločných
    return text.slice(0, zac) + (en === undefined ? chyba(jadro) : (nahrada ? nahrada(en) : en)) + text.slice(zac + jadro.length);
  }

  window.Tx = function (text, hodnoty, kontext) {
    if (!I.T || typeof text !== 'string') return hodnoty ? dosad(text, hodnoty) : text;
    return dosad(preloz(I.T, text, null, kontext), hodnoty);
  };
  window.Txn = function (pocet, tvar, hodnoty, variant) {
    let text = tvar;
    if (Array.isArray(tvar)) text = pocet === 1 ? tvar[0] : (tvar.length < 3 || (pocet >= 2 && pocet <= 4)) ? tvar[1] : tvar[2];
    if (!I.T || typeof text !== 'string') return hodnoty ? dosad(text, hodnoty) : text;
    return dosad(preloz(I.P, text, en => en[pocet === 1 ? 0 : 1], variant), hodnoty);
  };

  /* Text uložený v dátach so slovenskými značkami (napr. stav doručenia v tele správy): pri výpise sa značky nahradia prekladom;
     v dátach ostávajú slovenské a program ich hľadá v slovenskom znení. */
  I.znacky = function (text, zoznam) {
    if (!I.T || typeof text !== 'string') return text;
    zoznam.forEach(z => { if (z && text.indexOf(z) >= 0) text = text.split(z).join(Tx(z)); });
    return text;
  };

  /* Texty napísané priamo v stránke .html (prvok s data-i18n, atribúty z data-i18n-attr). V slovenčine sa stránky nedotkne. */
  I.dom = function (koren) {
    if (!I.T) return;
    (koren || document).querySelectorAll('[data-i18n],[data-i18n-attr]').forEach(el => {
      if (hotove.has(el)) return;
      hotove.set(el, 1);
      const k = el.getAttribute('data-i18n');
      if (k !== null && !el.children.length) el.textContent = Tx(el.textContent, null, k || undefined);
      (el.getAttribute('data-i18n-attr') || '').split(/\s+/).filter(Boolean).forEach(a => {
        if (el.hasAttribute(a)) el.setAttribute(a, Tx(el.getAttribute(a)));
      });
    });
  };
  /* Volá ho súbor slovníka zo služby: d = {t: {sk: en}, k: {oblasť: {sk: en}}, p: {slovenský tvar: [pre 1, ostatné]}}. */
  I.slovnik = function (lang, d) {
    if (!d || !d.t || !LOC[lang]) return;
    I.T = d.t; I.K = d.k || {}; I.P = d.p || {};
    I.lang = lang; I.loc = LOC[lang];
    document.documentElement.lang = lang;
    I.dom(document);
  };

  /* Formát podľa jazyka – namiesto 'sk-SK' napísaného v kóde. */
  I.datum = (d, volby) => new Date(d).toLocaleDateString(I.loc, volby);
  I.cas = (d, volby) => new Date(d).toLocaleTimeString(I.loc, volby || { hour: '2-digit', minute: '2-digit' });
  I.datumCas = (d, volby) => new Date(d).toLocaleString(I.loc, volby);
  I.cislo = (n, volby) => Number(n).toLocaleString(I.loc, volby);
  I.percent = n => n + (I.lang === 'sk' ? ' %' : '%');
  /* Dátum, ktorý kód skladal sám („6. 11.“, s rokom „6. 11. 2026“): v slovenčine presne ten istý tvar, inak „6 Nov“, „6 Nov 2026“. */
  I.den = (d, rok) => {
    d = new Date(d);
    if (I.lang === 'sk') return d.getDate() + '. ' + (d.getMonth() + 1) + '.' + (rok ? ' ' + d.getFullYear() : '');
    return d.toLocaleDateString(I.loc, rok ? { day: 'numeric', month: 'short', year: 'numeric' } : { day: 'numeric', month: 'short' });
  };
  I.desatinne = x => (I.lang === 'sk' ? String(x).replace('.', ',') : String(x));   // číslo s desatinnou čiarkou (sk) alebo bodkou

  /* Voľba jazyka: pamätá sa v zariadení (cookie lang, 1 rok); kUctu = true ju uloží aj k prihlásenému účtu. Potom sa stránka načíta znova. */
  I.zvolene = () => (document.cookie.match(/(?:^|;\s*)lang=([a-z]{2})(?:;|$)/) || [])[1] || '';
  function ulozKUctu(lang) {
    return fetch('/api/i18n/jazyk', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lang }) }).catch(() => null);
  }
  I.prepni = function (lang, kUctu) {
    if (I.jazyky.indexOf(lang) < 0) return;
    document.cookie = 'lang=' + lang + '; Path=/; Max-Age=31536000; SameSite=Lax' + (location.protocol === 'https:' ? '; Secure' : '');
    const znova = () => location.reload();
    if (kUctu) ulozKUctu(lang).then(znova); else znova();
  };
  /* Po prihlásení: jazyk zvolený v tomto zariadení sa uloží k účtu. Bez voľby (alebo so službou bez jazykov) nerobí nič. */
  I.poPrihlaseni = function () {
    const lang = I.zvolene();
    return (lang && I.jazyky.indexOf(lang) >= 0) ? ulozKUctu(lang) : Promise.resolve(null);
  };
  /* Prepínač do prvku el: „SK · EN“. Ukáže sa len vtedy, keď služba oznámila aspoň dva jazyky. */
  I.prepinac = function (el, kUctu) {
    if (!el || I.jazyky.length < 2) return;
    el.textContent = '';
    I.jazyky.forEach((lang, i) => {
      if (i) el.appendChild(document.createTextNode(' · '));
      const a = document.createElement('a');
      a.href = '#'; a.textContent = lang.toUpperCase(); a.lang = lang; a.setAttribute('data-lang', lang);
      if (lang === I.lang) a.className = 'on';
      a.addEventListener('click', e => { e.preventDefault(); if (lang !== I.lang) I.prepni(lang, kUctu); });
      el.appendChild(a);
    });
  };

  document.addEventListener('DOMContentLoaded', () => {
    if (D.lang && D.lang !== 'sk' && !I.T) {   // slovník sa nenačítal → stránka ostáva slovenská (aj jej atribút lang)
      document.documentElement.lang = 'sk';
      try { console.warn('i18n [' + D.lang + '] ?? /i18n/…js'); } catch (e) { /* nič */ }
    }
    I.dom(document);
  });
})();
