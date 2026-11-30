"""Jazyková vrstva, krok 2d (22. 11. 2026): plná verzia – Centrála, Hardvér a systém, Hlásenia, Projekty, Dokumenty, Automatizácia po prevode.

Bez databázy a bez siete (súbory obrazovky bežia v programe node s náhradou stránky):
 - Centrála: riadok „dobrý výsledok“ určuje príznak služby vysledok_ok, nie zobrazený text; staršia služba (bez príznaku) sa číta ako doteraz;
   tlačidlo Zrušiť / Uzavrieť sa rozlišuje atribútom data-druh, nie preloženým popisom; text služby sa čistí v jazyku textu;
 - Hardvér a systém: poradie kariet určuje nepreložený názov skupiny zo služby, nadpis karty je v jazyku obrazovky;
 - Hlásenia: kartu Moduly v Nastaveniach nájde podľa preloženého aj nepreloženého nadpisu;
 - prevedené súbory sú v zozname a formát sa nepíše v kóde."""
import json
import os
import shutil
import subprocess
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402

SUBORY = ["centrala.js", "centrala_pohlad.js", "centrala_zapnutie.js", "stroj.js", "reports.js", "projekty.js", "dokumenty.js", "automatizacia.js"]

NODE = VRSTVA + r"""
const fs = require('fs'), vm = require('vm'), UI = process.env.UI, out = {};
const src = f => fs.readFileSync(UI + '/' + f, 'utf8');
const SLOVNIK = { t: { 'odoslané': 'sent', 'Zrušiť': 'Cancel', 'Uzavrieť': 'Close', 'Naozaj uzavrieť?': 'Close it?', 'Naozaj zrušiť?': 'Cancel it?', 'Stroj': 'Machine', 'Zálohy': 'Backups', 'Úložisko': 'Storage',
  '🧩 Moduly': '🧩 Modules', '${co} · pred ${vek}': '${co} · ${vek} ago', '${co} · pred vek neznámy': '${co} · age unknown' }, k: { ui_stroj_vysledky_hlasenia: { 'Prihlásenie': 'Sign-in' } }, p: {} };
const sk = i18nVrstva(UI), en = i18nVrstva(UI);
en.I18N.slovnik('en', SLOVNIK);
const plnyTx = en.Tx;   // texty mimo skúšobného slovníka ostávajú slovenské (skúška sleduje len vybrané), ostatné prekladá skutočná vrstva
en.Tx = (t, h, k) => (typeof t === 'string' && (k || Object.prototype.hasOwnProperty.call(SLOVNIK.t, t.trim())) ? plnyTx(t, h, k) : sk.Tx(t, h, k));

// 1. Centrála: farba riadku podľa príznaku služby; staršia služba = porovnanie so slovenským textom; tlačidlo podľa data-druh
function centrala(v) {
  const box = { innerHTML: '' }, g = Object.assign({ console, setTimeout() {}, fetch: () => Promise.resolve({ ok: false }) }, { Tx: v.Tx, Txn: (n, t, h) => v.Tx(t, h), I18N: v.I18N });
  g.window = g; g.document = { getElementById: id => (id === 'centralaBox' ? box : null), addEventListener() {} };
  vm.runInNewContext(src('centrala.js'), g);
  const d = (posledne, ma) => ({ ok: true, cas: 1, popis: [], instalacia: { ma, kto_co: [] }, nastavena: true,
    stav: { znamenia: [{ id: 'a', druh: 'auto', nazov: 'x', ts: 1, vek_min: 1 }], zamietnutia_poistky: [], okno: {}, navrhy: {}, posledna_odpoved: { ts: 1, kanal: 'email', pripad: 'p', vek_min: ma ? 5 : null } },
    auto: { rezim: 'sluzba', rezimy: [], posledne }, zapis: { rezim: 'sluzba', rezimy: [], posledne: [] }, log: [] });
  const riadky = posledne => { g.Centrala.draw(d(posledne, false)); return (box.innerHTML.match(/<tr( class="cen-chyba")?><td>[^<]*<\/td><td>odpoved/g) || []).map(x => (x.includes('cen-chyba') ? 'zle' : 'dobre')); };
  const r = (vysledok, ok) => Object.assign({ ts: 1, typ: 'odpoved', kanal: 'email', osoba: 'o', vysledok, dovod: '-' }, ok === undefined ? {} : { vysledok_ok: ok });
  const von = { priznak: riadky([r('sent', true), r('rejected', false), r('odoslané', false)]), stara: riadky([r('odoslané'), r('nasucho'), r('zamietnuté'), r('sent')]) };
  g.Centrala.draw(d([], false)); von.bez = (box.innerHTML.match(/data-druh="(\w+)" data-popis="([^"]*)"/) || []).slice(1);
  g.Centrala.draw(d([], true)); von.s = (box.innerHTML.match(/data-druh="(\w+)" data-popis="([^"]*)"/) || []).slice(1);
  von.posledna = (box.innerHTML.match(/· p · [^<]*/) || [''])[0];
  von.cisti = [g.Centrala.cisti('chýba nastavenie centrala.okno (nastavenie x.y)'), g.Centrala.cisti('hodnotu centrala nemožno zmeniť'),
    g.Centrala.cisti('missing setting centrala.okno (setting x.y)'), g.Centrala.cisti('value sluzba cannot be changed')];
  return von;
}
out.centrala = { sk: centrala(sk), en: centrala(en) };

// 2. Hardvér a systém: poradie kariet podľa názvu skupiny zo služby (slovenský), nadpis v jazyku obrazovky; neznáma skupina na konci s názvom zo služby
function stroj(v) {
  const g = Object.assign({ console, setTimeout() {} }, { Tx: v.Tx, Txn: v.Txn, I18N: v.I18N }); g.window = g;
  vm.runInNewContext(src('stroj.js'), g);
  const r = (skupina, nazov) => ({ skupina, nazov, hodnota: '1', stav: 'ok', veta: '' });
  const h = g.Stroj.html({ ok: true, celkovo: { stav: 'ok', veta: '' }, sken: { cas: 'x', zdroj: 'rucne', trvanie_s: 1.5, riadky: [r('Vlastná', 'a'), r('Zálohy', 'b'), r('Prihlásenie', 'c'), r('Stroj', 'd'), r('Úložisko', 'e')] }, prahy: [], historia: [{ datum: 'x', stav: 'ok', disk_pct: 91.5, pamat_pct: null }], bez_prav: [] });
  return { nadpisy: (h.match(/<div class="str-h">[^<]*<\/div><div class="str-r">/g) || []).map(x => x.replace(/<[^>]*>/g, '')).slice(0, 5), disk: (h.match(/disk [^·]*/) || [''])[0].trim() };
}
out.stroj = { sk: stroj(sk), en: stroj(en) };

// 3. Hlásenia: karta Moduly v Nastaveniach – nadpis preložený (po prevode Nastavení) aj nepreložený (pred ním)
function moduly(v, nadpis, atribut) {
  const vlozene = [], karta = { insertAdjacentHTML: (kam, h) => vlozene.push(h) };
  const g = Object.assign({ console, fetch: () => new Promise(() => {}), esc: x => x, toast() {} }, { Tx: v.Tx, Txn: v.Txn, I18N: v.I18N });
  g.window = g; g.document = { addEventListener() {}, getElementById: () => null, querySelector: s => (atribut && s === '.case-card[data-karta="moduly"]' ? karta : null), querySelectorAll: s => (s === '.c-title' ? [{ textContent: ' ' + nadpis + ' ', closest: () => karta }] : []) };
  vm.runInNewContext(src('reports.js'), g);
  g.Reports.mountModules();
  return vlozene.length;
}
out.moduly = { sk: moduly(sk, '🧩 Moduly (admin)'), en_prelozeny: moduly(en, '🧩 Modules (admin)'), en_neprelozeny: moduly(en, '🧩 Moduly (admin)'), ina_karta: moduly(en, '🔔 Upozornenia'),
  atribut_iny_nadpis: moduly(en, '🧰 Add-ons', true), atribut_sk: moduly(sk, '🧩 Moduly (admin)', true) };   // spojenie: kartu určuje atribút data-karta, nadpis môže znieť hocijako
process.stdout.write(JSON.stringify(out));
"""


class TPlna2d(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ui = os.path.join(BASE, "ui")

    def citaj(self, *cesta):
        with open(os.path.join(BASE, *cesta), encoding="utf-8") as f:
            return f.read()

    @unittest.skipUnless(os.path.exists(os.path.join(BASE, "i18n", "prevedene.json")), "zoznam prevedených súborov je len v zdroji (v produkte nie je)")
    def test_1_subory_su_prevedene_a_stranka_nacita_vrstvu_pred_nimi(self):
        prevedene = json.loads(self.citaj("i18n", "prevedene.json"))["subory"]
        index = self.citaj("ui", "index.html")
        vrstva = index.index('<script src="/assets/i18n.js"')
        for s in SUBORY:
            self.assertIn("ui/" + s, prevedene, s)
            self.assertLess(vrstva, index.index('<script src="%s"' % s), s)
            zdroj = self.citaj("ui", s)
            self.assertNotIn("'sk-SK'", zdroj, s)                                    # formát dátumu dáva vrstva (I18N.loc)
            self.assertNotIn("getDate()}. ", zdroj, s)                               # dátum skladaný v kóde → I18N.den
        for oblast in ("ui_centrala", "ui_stroj_vysledky_hlasenia", "ui_projekty_dokumenty_automatizacia"):
            self.assertIn(oblast, index[vrstva:index.index(">", vrstva)], oblast)
        centrala = self.citaj("ui", "centrala.js")
        self.assertNotIn("=== 'Uzavrieť'", centrala)                                  # porovnáva sa kód (data-druh), nie zobrazený text
        self.assertIn("x.vysledok === 'odoslané'", centrala)                          # staršia služba bez príznaku: slovenský text ostáva neobalený
        self.assertNotIn("Tx('odoslané')", centrala.replace("Tx('odoslané ')", ""))

    @unittest.skipUnless(shutil.which("node"), "node nie je nainštalovaný")
    def test_2_obrazovky_v_node(self):
        p = subprocess.run(["node", "-e", NODE], capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=self.ui))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout)
        for jazyk in ("sk", "en"):
            c = o["centrala"][jazyk]
            self.assertEqual(c["priznak"], ["dobre", "zle", "zle"], jazyk)            # rozhoduje príznak služby – aj keď text hovorí niečo iné
            self.assertEqual(c["stara"], ["dobre", "dobre", "zle", "zle"], jazyk)     # staršia služba: slovenské znenie ako pred prevodom
            self.assertEqual((c["bez"][0], c["s"][0]), ("uzavri", "zrus"), jazyk)
            self.assertEqual(c["cisti"], ["chýba nastavenie inštalácie", "hodnotu „centrála“ nemožno zmeniť", "missing installation setting", "value “service” cannot be changed"], jazyk)
        self.assertEqual((o["centrala"]["sk"]["bez"][1], o["centrala"]["en"]["bez"][1]), ("Uzavrieť", "Close"))
        self.assertEqual(o["centrala"]["sk"]["posledna"], "· p · pred 5 min"); self.assertEqual(o["centrala"]["en"]["posledna"], "· p · 5 min ago")
        self.assertEqual(o["stroj"]["sk"]["nadpisy"], ["Stroj", "Úložisko", "Zálohy", "Prihlásenie", "Vlastná"])
        self.assertEqual(o["stroj"]["en"]["nadpisy"], ["Machine", "Storage", "Backups", "Sign-in", "Vlastná"])       # poradie rovnaké, nadpisy preložené; neznáma skupina ako zo služby
        self.assertEqual((o["stroj"]["sk"]["disk"], o["stroj"]["en"]["disk"]), ("disk 91,5 %", "disk 91.5%"))
        self.assertEqual(o["moduly"], {"sk": 1, "en_prelozeny": 1, "en_neprelozeny": 1, "ina_karta": 0, "atribut_iny_nadpis": 1, "atribut_sk": 1})
        self.assertIn('data-karta="moduly"', self.citaj("ui", "app_nastavenia.js"))   # obrazovka Nastavení kartu označuje – Hlásenia ju nehľadajú podľa textu


if __name__ == "__main__":
    unittest.main()
