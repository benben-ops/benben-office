"""Skúška obrazoviek modulu Projekty v programe node (19. 11. 2026) – pomocný skript pre tests/test_projekty_evidencia.py.
Nie je to test (názov nezačína test_): obsahuje len text skriptu. Skript načíta ui/projekty.js a ui/m/m_projekty.js s náhradou
stránky (žiadny prehliadač, žiadna sieť), nakŕmi ich odpoveďami služby zo vstupu a vypíše, čo by obrazovky ukázali.
Vstup (stdin, JSON): {prazdne: {spravca, bezny}, zoznam: {spravca, bezny}, detail: {<kľúč>: {spravca, bezny}}, [hladaj: [text, …]]};
premenná UI = priečinok ui. Výstup (JSON): {plna: {…html}, odoslane, mobil: {…text}, mobil_znacky, mobil_filter, [hladaj: {text: html zoznamu}]}."""

from tests.i18n_obrazovka_node import VRSTVA   # jazyková vrstva (22. 11. 2026): ui/m/m_projekty.js volá Tx()

SKRIPT = VRSTVA + r"""
const fs = require('fs'), vm = require('vm');
const U = JSON.parse(fs.readFileSync(0, 'utf8')), UI = process.env.UI;
const tik = () => new Promise(r => setTimeout(r, 0));
const out = { plna: {}, mobil: {}, odoslane: null, mobil_znacky: [], mobil_filter: null };
const ZDROJ = { 'vlastny-a': 'vlastny', 'vlastny-arch': 'vlastny', 'reg-a': 'register' };

// ── plná verzia: stránka je reťazec v root.innerHTML, zoznam v prjList.innerHTML ──
function plna(kto, zoznam) {
  const root = { innerHTML: '', polia: [], querySelectorAll() { return this.polia; } }, list = { innerHTML: '' }, h = {}, volania = [];
  const s = { odpoved: null, volania, root, list, h };
  const box = { console, setTimeout, encodeURIComponent, location: { protocol: 'https:', hostname: 'stroj.example.test' },
    document: { getElementById: id => id === 'prjRoot' ? root : (id === 'prjList' && root.innerHTML.includes('id="prjList"') ? list : null), addEventListener: (t, f) => { h[t] = f; } },
    fetch: async (url, opt) => { volania.push([url, opt || null]); const j = s.odpoved(url, opt); return { status: 200, json: async () => j }; } };
  box.window = box; Object.assign(box, i18nVrstva(UI));   // 22. 11. 2026 (krok 2d): ui/projekty.js volá Tx()
  vm.runInNewContext(fs.readFileSync(UI + '/projekty.js', 'utf8'), box, 'projekty.js');
  s.odpoved = (url, opt) => opt && opt.method ? { ok: false, error: 'kľúč „z-formulara“ je obsadený' }
    : url.startsWith('/api/projekty?') ? zoznam : U.detail[decodeURIComponent(url.split('/')[3].split('?')[0])][kto];
  s.klik = async (act, data) => { h.click({ target: { closest: () => ({ dataset: Object.assign({ prjAct: act }, data || {}) }) } }); await tik(); await tik(); await tik(); };
  s.html = () => root.innerHTML + (root.innerHTML.includes('id="prjList"') ? list.innerHTML : '');
  s.start = async () => { root.innerHTML = box.Projekty.view({ name: 'Projekty' }); box.Projekty.mount(); await tik(); await tik(); await tik(); };
  return s;
}

// ── mobil: prvky sú malé objekty; text sa zbiera z nich (obrazovka nesmie písať značky) ──
class Prvok {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ''; this.t = text == null ? '' : String(text); this.deti = []; this.attrs = {}; this.posluchaci = {}; this.isConnected = true;
    this.classList = { add: c => { this.className += ' ' + c; } }; }
  append(...xs) { for (const x of xs) this.deti.push(typeof x === 'string' ? new Prvok('#text', '', x) : x); }
  set textContent(v) { this.deti = []; this.t = v == null ? '' : String(v); }
  get textContent() { return [this.t, ...this.deti.map(d => d.textContent)].filter(Boolean).join(' '); }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(t, f) { this.posluchaci[t] = f; }
  remove() { this.isConnected = false; }
  vsetky(von = []) { von.push(this); for (const d of this.deti) d.vsetky(von); return von; }
}
function mobil(kto, zoznam) {
  const screens = {}, s = { cesty: [], telo: null, hotovo: null, go: [] };
  const M = { el: (t, c, x) => new Prvok(t, c, x), btn: (c, x, f) => { const b = new Prvok('button', c, x); b.tap = f; return b; },
    api: async cesta => { s.cesty.push(cesta); return cesta.startsWith('/api/projekty?') ? zoznam : U.detail[decodeURIComponent(cesta.split('/')[3].split('?')[0])][kto]; },
    st: { user: { role: kto === 'spravca' ? 'admin' : 'user' }, cur: 'projekty' }, screen: (k, d) => { screens[k] = d; }, go: k => { s.go.push(k); },
    detail: build => { const body = new Prvok('div'), foot = new Prvok('footer'); s.telo = body; s.hotovo = build(body, foot, () => {}); } };
  vm.runInNewContext(fs.readFileSync(UI + '/m/m_projekty.js', 'utf8'), Object.assign({ M, console, encodeURIComponent, document: { createComment: () => new Prvok('#c') } }, i18nVrstva(UI)), 'm_projekty.js');
  s.kresli = async () => { const main = new Prvok('main'); await screens.projekty.render(main); s.main = main; return main; };
  s.znacky = p => p.vsetky().filter(x => /(^| )m-btn( |$)/.test(x.className)).map(x => x.className);
  return s;
}

(async () => {
  for (const kto of ['spravca', 'bezny']) {
    let s = plna(kto, U.prazdne[kto]); await s.start(); out.plna['prazdne_' + kto] = s.html();
    s = plna(kto, U.zoznam[kto]); await s.start(); out.plna['zoznam_' + kto] = s.html();
    for (const k of Object.keys(U.detail)) {
      await s.klik('otvor', { kluc: k, zdroj: ZDROJ[k] }); out.plna['detail_' + k + '_' + kto] = s.html();
      if (kto === 'spravca' && k === 'vlastny-a') { await s.klik('uprav'); out.plna.form_uprav = s.html(); await s.klik('zrus'); }
      await s.klik('spat');
    }
    let m = mobil(kto, U.prazdne[kto]); out.mobil['prazdne_' + kto] = (await m.kresli()).textContent; out.mobil_znacky.push(...m.znacky(m.main));
    m = mobil(kto, U.zoznam[kto]); const main = await m.kresli(); out.mobil['zoznam_' + kto] = main.textContent; out.mobil_znacky.push(...m.znacky(main));
    const riadky = main.vsetky().filter(x => x.className === 'm-row-btn');
    for (const k of Object.keys(U.detail)) {
      const nazov = U.detail[k][kto].projekt.nazov;
      riadky.find(r => r.textContent.includes(nazov)).tap(); await m.hotovo;
      out.mobil['detail_' + k + '_' + kto] = m.telo.textContent; out.mobil_znacky.push(...m.znacky(m.telo));
    }
    if (kto === 'bezny') {
      const f = main.vsetky().find(x => x.tag === 'select'); f.value = 'archiv'; f.posluchaci.change();
      if (m.go.join() !== 'projekty') throw new Error('filter neprekreslil obrazovku');
      await m.kresli(); out.mobil_filter = m.cesty[m.cesty.length - 1];
    }
  }
  const s = plna('spravca', U.zoznam.spravca); await s.start();
  await s.klik('novy'); out.plna.form_novy = s.html();
  s.root.polia = Object.entries({ kluc: ' z-formulara ', nazov: 'Z formulára', popis: 'Popis z formulára', stav: 'novy', ucel: '', schopnosti: '', odkaz: '', poznamka: '' }).map(([k, v]) => ({ dataset: { prjPole: k }, value: v }));
  await s.klik('uloz');
  out.odoslane = JSON.parse(s.volania.filter(v => v[1] && v[1].method).pop()[1].body); out.plna.form_chyba = s.html();
  if (U.hladaj) {                                  // hľadanie na obrazovke: čo ostane v zozname po napísaní textu
    const h = plna('bezny', U.zoznam.bezny); await h.start(); out.hladaj = {};
    for (const q of U.hladaj) { h.h.input({ target: { dataset: { prjQ: '' }, value: q } }); out.hladaj[q] = h.list.innerHTML; }
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.stack || String(e)); process.exit(1); });
"""
