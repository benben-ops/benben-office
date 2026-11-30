"""Skúška jazykovej vrstvy obrazovky ui/assets/i18n.js v programe node (krok 0, 22. 11. 2026) – pomocný skript pre tests/test_i18n_vrstva.py.
Nie je to test (názov nezačína test_): obsahuje len text skriptu. Prostredie prehliadača je nahradené najmenšou možnou napodobeninou
(document, cookie, prvky stránky – žiadny prehliadač, žiadna sieť). Premenná prostredia UI = priečinok ui. Výstup: OK, inak chyba a kód 1."""

# Jazyková vrstva pre testy, ktoré púšťajú súbor obrazovky v programe node bez stránky (krok 1, 22. 11. 2026): prevedený súbor volá
# Tx(), Txn() a I18N – funkcia i18nVrstva(priečinok ui) ich vráti zo skutočného ui/assets/i18n.js (bez slovníka = slovenčina, texty nezmenené).
# Použitie v skripte testu:  Object.assign(globalThis, i18nVrstva(UI))   alebo   vm.runInNewContext(zdroj, Object.assign({ M }, i18nVrstva(UI)))
VRSTVA = r"""
function i18nVrstva(ui) {
  const g = { WeakMap, console: { warn() {} } }; g.window = g;
  g.document = { currentScript: null, documentElement: {}, addEventListener() {}, querySelectorAll: () => [] };
  require('vm').runInNewContext(require('fs').readFileSync(ui + '/assets/i18n.js', 'utf8'), g, 'i18n.js');
  return { Tx: g.Tx, Txn: g.Txn, I18N: g.I18N };
}
"""


def s_vrstvou(ui):
    """Začiatok skriptu node pre test, ktorý púšťa prevedený súbor obrazovky (krok 2a, 22. 11. 2026): Tx(), Txn() a I18N ako globálne mená.
    Použitie: subprocess.run(["node", "-e", s_vrstvou(os.path.join(ROOT, "ui")) + skript], …)"""
    import json
    return VRSTVA + "Object.assign(globalThis, i18nVrstva(%s));\n" % json.dumps(ui)

SKRIPT = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const zdroj = fs.readFileSync(process.env.UI + '/assets/i18n.js', 'utf8');

function prvok(text, atributy) {
  const a = Object.assign({}, atributy);
  return { textContent: text, children: [], getAttribute: k => (k in a ? a[k] : null), hasAttribute: k => k in a, setAttribute: (k, v) => { a[k] = v; }, atributy: a };
}
function prostredie(dataset, prvky) {
  const vytvorene = [];
  const el = () => { const e = { deti: [], className: '', textContent: '', appendChild(x) { this.deti.push(x); }, setAttribute(k, v) { this[k] = v; }, addEventListener(t, f) { this.klik = f; } }; vytvorene.push(e); return e; };
  const g = { varovania: [], poziadavky: [], znova: 0, WeakMap, Promise, JSON, Number, Date, String, Array, Object };
  g.document = { currentScript: { dataset }, documentElement: { lang: 'sk' }, cookie: '', addEventListener() {}, querySelectorAll: () => prvky || [], createElement: el, createTextNode: t => ({ text: t }) };
  g.console = { warn: x => g.varovania.push(x) };
  g.location = { protocol: 'http:', reload() { g.znova++; } };
  g.fetch = (adresa, volby) => { g.poziadavky.push(adresa + ' ' + volby.body); return Promise.resolve({}); };
  g.window = g; g.vytvorene = vytvorene; g.novyPrvok = el;
  vm.runInNewContext(zdroj, g);
  return g;
}
const SLOVNIK = { t: { 'Uložiť': 'Save', '🚫 zrušené': '🚫 cancelled', 'Zmazať ${n} správ?': 'Delete ${n} emails?', 'Úvod: <b>${1}</b>': 'Home: <b>${1}</b>', 'Meno': 'Name', 'Odhlásiť sa': 'Sign out' },
  k: { ui_a: { 'Prihlásenie': 'Sign in' }, ui_b: { 'Prihlásenie': 'Sign-in' } }, p: { mail: ['email', 'emails'], maily: ['email', 'emails'], mailov: ['email', 'emails'] } };

(async () => {
  // 1. služba, ktorá jazyky nepozná (značka bez data-jazyky): slovenčina, vstup nezmenený, prepínač sa neukáže, žiadna požiadavka
  let g = prostredie({ oblasti: 'ui_a' }, [prvok('Meno', { 'data-i18n': '' })]);
  for (const t of ['Uložiť', '  s medzerami ', 'text mimo slovníka', '', 'Zmazať ${n} správ?']) assert.strictEqual(g.Tx(t), t);
  assert.strictEqual(g.Tx(undefined), undefined);
  assert.strictEqual(g.Tx('Zmazať ${n} správ?', { n: 3 }), 'Zmazať 3 správ?');
  assert.strictEqual(g.Tx('Prihlásenie', null, 'ui_a'), 'Prihlásenie');
  assert.deepStrictEqual([0, 1, 2, 4, 5, 22].map(n => g.Txn(n, ['mail', 'maily', 'mailov'])), ['mailov', 'mail', 'maily', 'maily', 'mailov', 'mailov']);
  assert.deepStrictEqual([0, 1, 3].map(n => g.Txn(n, ['deň', 'dni'])), ['dni', 'deň', 'dni']);
  assert.strictEqual(g.Txn(0, 'maily'), 'maily');                       // tvar, ktorý vybral kód, sa v slovenčine nemení
  assert.strictEqual(g.I18N.lang, 'sk'); assert.strictEqual(g.I18N.loc, 'sk-SK'); assert.strictEqual(g.I18N.percent(85), '85 %');
  g.I18N.dom(); assert.strictEqual(g.document.querySelectorAll()[0].textContent, 'Meno');
  assert.strictEqual(g.I18N.znacky('Ahoj\n🚫 zrušené', ['🚫 zrušené']), 'Ahoj\n🚫 zrušené');
  const kam = g.novyPrvok(); g.I18N.prepinac(kam); assert.strictEqual(kam.deti.length, 0);
  g.I18N.prepni('en'); assert.strictEqual(g.document.cookie, ''); assert.strictEqual(g.znova, 0);
  await g.I18N.poPrihlaseni(); assert.strictEqual(g.poziadavky.length, 0); assert.strictEqual(g.varovania.length, 0);

  // 2. služba jazyky pozná, jazyk slovenčina: stále bez slovníka, prepínač SK · EN
  g = prostredie({ oblasti: 'ui_a', lang: 'sk', jazyky: 'sk,en' });
  assert.strictEqual(g.Tx('Uložiť'), 'Uložiť');
  const p = g.novyPrvok(); g.I18N.prepinac(p);
  const odkazy = p.deti.filter(x => x.textContent);
  assert.deepStrictEqual(odkazy.map(x => x.textContent + (x.className ? '*' : '')), ['SK*', 'EN']);
  odkazy[0].klik({ preventDefault() {} }); assert.strictEqual(g.znova, 0);            // klik na platný jazyk nerobí nič
  odkazy[1].klik({ preventDefault() {} });
  assert.ok(/^lang=en; Path=\/; Max-Age=31536000; SameSite=Lax$/.test(g.document.cookie), g.document.cookie); assert.strictEqual(g.znova, 1);
  g.document.cookie = 'sid=abc; lang=en';
  assert.strictEqual(g.I18N.zvolene(), 'en');
  await g.I18N.poPrihlaseni(); assert.deepStrictEqual(g.poziadavky, ['/api/i18n/jazyk {"lang":"en"}']);

  // 3. angličtina: slovník, chýbajúci preklad viditeľný, texty stránky
  const prvky = [prvok('Meno', { 'data-i18n': '' }), prvok('Prihlásenie', { 'data-i18n': 'ui_a' }), prvok('⎋', { 'data-i18n-attr': 'title', title: 'Odhlásiť sa' })];
  g = prostredie({ oblasti: 'ui_a', lang: 'en', jazyky: 'sk,en' }, prvky);
  g.I18N.slovnik('en', SLOVNIK);
  assert.strictEqual(g.I18N.lang, 'en'); assert.strictEqual(g.I18N.loc, 'en-GB'); assert.strictEqual(g.document.documentElement.lang, 'en');
  assert.strictEqual(g.Tx('Uložiť'), 'Save'); assert.strictEqual(g.Tx(' Uložiť  '), ' Save  ');
  assert.strictEqual(g.Tx('Zmazať ${n} správ?', { n: 3 }), 'Delete 3 emails?');
  assert.strictEqual(g.Tx('Úvod: <b>${1}</b>', { 1: 'Mail' }), 'Home: <b>Mail</b>');
  assert.strictEqual(g.Tx('Prihlásenie', null, 'ui_a'), 'Sign in'); assert.strictEqual(g.Tx('Prihlásenie', null, 'ui_b'), 'Sign-in');
  assert.strictEqual(g.Tx('Uložiť', null, 'ui_b'), 'Save');             // kontext navyše nevadí
  assert.strictEqual(g.Tx('Prihlásenie'), '[Prihlásenie]');             // rôzne znenia v oblastiach: bez mena oblasti nie
  assert.strictEqual(g.Tx('bez prekladu'), '[bez prekladu]'); g.Tx('bez prekladu');
  assert.strictEqual(g.Tx('constructor'), '[constructor]'); assert.strictEqual(g.Txn(2, 'toString'), '[toString]');   // zdedené vlastnosti objektu nie sú preklad
  assert.strictEqual(g.varovania.filter(x => x.includes('bez prekladu')).length, 1);
  assert.deepStrictEqual([0, 1, 2, 5].map(n => g.Txn(n, ['mail', 'maily', 'mailov'])), ['emails', 'email', 'emails', 'emails']);
  assert.strictEqual(g.Txn(1, 'mail'), 'email'); assert.strictEqual(g.Txn(2, 'kusy'), '[kusy]');
  assert.strictEqual(g.I18N.percent(85), '85%');
  assert.strictEqual(g.I18N.znacky('Ahoj\n🚫 zrušené', ['🚫 zrušené', '⚠️ nedoručené –']), 'Ahoj\n🚫 cancelled');   // značka v dátach: preklad len pri výpise
  assert.deepStrictEqual(prvky.map(x => x.textContent), ['Name', 'Sign in', '⎋']); assert.strictEqual(prvky[2].atributy.title, 'Sign out');
  g.I18N.dom(); assert.deepStrictEqual(prvky.map(x => x.textContent), ['Name', 'Sign in', '⎋']);   // druhý prechod už preložené texty neprekladá znova
  assert.ok(/2026/.test(g.I18N.datum(new Date(2026, 10, 22))));
  console.log('OK');
})().catch(e => { console.error(e); process.exit(1); });
"""
