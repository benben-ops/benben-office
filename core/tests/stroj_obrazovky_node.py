"""Skúška obrazoviek „Hardvér a systém“ v programe node (19. 11. 2026) – pomocný skript pre tests/test_stroj_api.py.
Nie je to test (názov nezačína test_): obsahuje len text skriptu. Skript načíta ui/stroj.js a ui/m/m_stroj.js s náhradou stránky
(žiadny prehliadač, žiadna sieť), nakŕmi ich odpoveďami služby zo vstupu a vypíše, čo by obrazovky ukázali.
Vstup (stdin, JSON): {nenastavene, bez_skenu, plny, po_skene, chyba, [ukony, netreba]} = odpovede GET/POST /api/stroj; premenná UI = priečinok ui.
Výstup (JSON): {html: {…}, plna: {…}, poradie: {…}, mobil: {…}}."""

from tests.i18n_obrazovka_node import VRSTVA   # jazyková vrstva (22. 11. 2026): ui/m/m_stroj.js volá Tx() a I18N

SKRIPT = VRSTVA + r"""
const fs = require('fs'), vm = require('vm');
const U = JSON.parse(fs.readFileSync(0, 'utf8')), UI = process.env.UI;
const tik = () => new Promise(r => setTimeout(r, 0));
const out = { html: {}, plna: {}, poradie: {}, mobil: {} };

// ── plná verzia: stránka je reťazec v root.innerHTML ──
function plna(rola, odpovedPost, navyse) {
  const root = { innerHTML: '' }, h = {}, volania = [], s = { root, volania, rail: 0, center: 0 };
  const box = Object.assign({ console, setTimeout,
    document: { getElementById: id => id === 'strojPohlad' ? root : null, addEventListener: (t, f) => { h[t] = f; } },
    renderRail: () => { s.rail++; },
    fetch: async (url, opt) => { volania.push([url, opt ? opt.method : 'GET', opt && opt.body ? JSON.parse(opt.body) : null]);
      const j = url === '/api/auth/me' ? { ok: true, user: { role: rola } } : opt && opt.method === 'POST' ? odpovedPost : U.plny;
      return { status: 200, json: async () => j }; } }, navyse || {});
  box.window = box; Object.assign(box, i18nVrstva(UI));   // 22. 11. 2026 (krok 2d): ui/stroj.js volá Tx() a I18N
  vm.runInNewContext(fs.readFileSync(UI + '/stroj.js', 'utf8'), box, 'stroj.js');
  s.S = box.Stroj;
  s.klik = async zhoda => { h.click({ target: { closest: sel => zhoda && sel === '[data-str-act="sken"]' ? {} : null } }); await tik(); await tik(); await tik(); await tik(); };
  s.start = async () => { await tik(); await tik(); root.innerHTML = box.Stroj.view(); await box.Stroj.mount(); await tik(); await tik(); };
  return s;
}

// ── mobil: prvky sú malé objekty; text sa zbiera z nich ──
class Prvok {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ''; this.t = text == null ? '' : String(text); this.deti = []; this.rodic = null; this.disabled = false; }
  append(...xs) { for (const x of xs) { const p = typeof x === 'string' ? new Prvok('#text', '', x) : x; p.rodic = this; this.deti.push(p); } }
  set textContent(v) { this.deti = []; this.t = v == null ? '' : String(v); }
  get textContent() { return [this.t, ...this.deti.map(d => d.textContent)].filter(Boolean).join(' '); }
  vsetky(von = []) { von.push(this); for (const d of this.deti) d.vsetky(von); return von; }
}
function mobil(rola, odpovedPost) {
  const screens = {}, s = { cesty: [], toasty: [] };
  const M = { el: (t, c, x) => new Prvok(t, c, x), btn: (c, x, f) => { const b = new Prvok('button', c, x); b.tap = f; return b; },
    api: async (cesta, telo) => { s.cesty.push([cesta, telo === undefined ? null : telo]); return telo === undefined ? U.plny : odpovedPost; },
    toast: t => { s.toasty.push(t); }, st: { user: { role: rola }, cur: 'stroj' }, screen: (k, d) => { screens[k] = d; } };
  vm.runInNewContext(fs.readFileSync(UI + '/m/m_stroj.js', 'utf8'), Object.assign({ M, console, Set }, i18nVrstva(UI)), 'm_stroj.js');
  s.M = M; s.def = screens.stroj;
  s.kresli = async () => { const main = new Prvok('main'); await screens.stroj.render(main); s.main = main; return main; };
  s.tlacidla = () => s.main.vsetky().filter(x => /(^| )m-btn( |$)/.test(x.className) && !/m-str-kopia|m-str-an-t/.test(x.className));   // bez tlačidiel „Kopírovať“ a tlačidiel analýzy aktualizácií (tests/test_stroj_aktualizacie.py)
  s.kopie = () => s.main.vsetky().filter(x => /m-str-kopia/.test(x.className));
  return s;
}

(async () => {
  // čistá logika: celá obrazovka z odpovede služby
  const cisty = plna('admin', U.po_skene);
  for (const k of ['nenastavene', 'bez_skenu', 'plny', 'chyba']) out.html[k] = cisty.S.html(U[k]);
  out.html.nic = cisty.S.html(null);

  // správca: položka menu, načítanie, „Skenovať teraz“
  let s = plna('admin', U.po_skene); await s.start();
  out.plna.nav_spravca = s.S.navItem(); out.plna.rail = s.rail; out.plna.po_nacitani = s.root.innerHTML;
  await s.klik(false); out.plna.volania_bez_kliku = s.volania.length;
  await s.klik(true); out.plna.po_skene = s.root.innerHTML; out.plna.volania = s.volania;
  s = plna('admin', U.odmietnute); await s.start(); await s.klik(true); out.plna.po_odmietnuti = s.root.innerHTML;

  // nesprávca: žiadna položka menu, len veta, služba sa na údaje stroja nepýta
  s = plna('user', U.po_skene); await s.start();
  out.plna.nav_bezny = s.S.navItem(); out.plna.bezny = s.root.innerHTML; out.plna.volania_bezny = s.volania.map(v => v[0]);

  // poradie načítania: pohľad otvorený z dlaždice Portálu sa po načítaní súboru vykreslí znova
  let n = 0; plna('admin', U.po_skene, { state: { view: 'stroj' }, renderCenter: () => { n++; } }); out.poradie.stroj = n;
  n = 0; plna('admin', U.po_skene, { state: { view: 'triage' }, renderCenter: () => { n++; } }); out.poradie.iny = n;

  // mobil
  let m = mobil('user', U.po_skene); out.mobil.bezny = (await m.kresli()).textContent; out.mobil.cesty_bezny = m.cesty;
  out.mobil.obrazovka = { title: m.def.title, parent: m.def.parent, label: m.def.label || null };
  m = mobil('admin', U.po_skene); out.mobil.plny = (await m.kresli()).textContent;
  out.mobil.odkazy = m.main.vsetky().filter(x => x.href).map(x => [x.textContent, x.href, x.rodic.className]);   // krok 12: odkaz „Otvoriť Automatizáciu“
  out.mobil.tlacidla = m.tlacidla().map(b => [b.textContent, b.className, b.rodic.className, b.rodic.tag]);
  out.mobil.tabulky = m.main.vsetky().filter(x => x.tag === 'table').length;
  await m.tlacidla()[0].tap(); out.mobil.po_skene = m.main.textContent; out.mobil.cesty = m.cesty; out.mobil.toasty = m.toasty;
  m = mobil('admin', U.odmietnute); await m.kresli(); await m.tlacidla()[0].tap(); out.mobil.po_odmietnuti = m.main.textContent;
  for (const k of ['nenastavene', 'bez_skenu']) { const main = new Prvok('main'); m.M.stroj.kresli(main, U[k], ''); out.mobil[k] = main.textContent;
    out.mobil['tlacidla_' + k] = main.vsetky().filter(x => /(^| )m-btn( |$)/.test(x.className) && !/m-str-an-t/.test(x.className)).length; }   // bez tlačidiel analýzy aktualizácií
  // kroky 7 a 8: „Čo treba spraviť“, príkazy, zmeny na stroji – plná aj mobil (vstup U.ukony = prehľad so všetkými úkonmi, U.nic = prázdny zoznam)
  if (U.ukony) {
    out.html.ukony = cisty.S.html(U.ukony); out.html.nic_netreba = cisty.S.html(U.netreba);
    const skopirovane = [], tlac = { textContent: '📋 Kopírovať', getAttribute: () => 'sudo reboot' };
    const sk = plna('admin', U.po_skene, { navigator: { clipboard: { writeText: async t => { skopirovane.push(t); } } } });
    out.plna.kopia_ok = await sk.S.kopiruj(tlac); out.plna.kopia_text = tlac.textContent; out.plna.skopirovane = skopirovane;
    const bez = plna('admin', U.po_skene, {}); const t2 = { textContent: '', getAttribute: () => 'sudo reboot' };
    out.plna.kopia_bez_schranky = await bez.S.kopiruj(t2); out.plna.kopia_bez_text = t2.textContent;
    let mu = mobil('admin', U.po_skene); let main = new Prvok('main'); mu.M.stroj.kresli(main, U.ukony, ''); mu.main = main;
    out.mobil.ukony = main.textContent; out.mobil.kopie = mu.kopie().length; out.mobil.tabulky_ukony = main.vsetky().filter(x => x.tag === 'table').length;
    await mu.kopie()[0].tap(); out.mobil.toast_kopia = mu.toasty;
    main = new Prvok('main'); mu.M.stroj.kresli(main, U.netreba, ''); out.mobil.nic_netreba = main.textContent;
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.stack || String(e)); process.exit(1); });
"""
