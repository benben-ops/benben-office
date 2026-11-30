"""Jazyková vrstva, krok 2c (22. 11. 2026): plná verzia – skupiny mailov, pravidlá a používatelia, Nastavenia a AI motor po prevode.

Bez databázy a bez siete: prevedené súbory sú v zozname, formát sa nepíše v kóde, vety, ktoré sa skladali z úlomkov, sú celé
(slovenčina znak po znaku ako pred prevodom, angličtina s vlastným slovosledom a vlastnými úvodzovkami) a každý text týchto súborov
má preklad v slovníku svojej oblasti. Samostatný súbor testu (nie tests/test_i18n_plna.py), aby sa súbežné behy 2b–2d neprepisovali."""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402

# súbory plnej verzie prevedené v kroku 2c (oblasti ui_skupiny_mailov, ui_pravidla_pouzivatelia, ui_nastavenia_ai_motor)
SUBORY = ["groups.js", "groups_auto.js", "groups_suggest.js", "policy.js", "roles.js", "users.js", "tokens.js", "audit.js", "app_nastavenia.js", "ai_motor.js"]
OBLASTI = ["ui_skupiny_mailov", "ui_pravidla_pouzivatelia", "ui_nastavenia_ai_motor"]

NODE = VRSTVA + r"""
const fs = require('fs'), vm = require('vm'), UI = process.env.UI, out = {};
const SLOVNIK = JSON.parse(process.env.SLOVNIK);
const sk = i18nVrstva(UI), en = i18nVrstva(UI);
en.I18N.slovnik('en', SLOVNIK);
function prostredie(v, navyse) {
  const prvok = () => ({ style: {}, classList: { add() {}, remove() {} }, appendChild() {}, remove() {} });
  const g = Object.assign({ Tx: v.Tx, Txn: v.Txn, I18N: v.I18N, esc: s => String(s == null ? '' : s), toast() {}, renderCenter() {}, renderRail() {}, state: { view: 'groups' }, MAILS: [],
    document: { addEventListener() {}, querySelector: () => null, querySelectorAll: () => [], getElementById: () => null, createElement: prvok, head: prvok(), body: prvok() },
    fetch: () => Promise.resolve({ json: () => Promise.resolve({}) }), setTimeout() {}, Date, String, Math, JSON, Promise, Object, Number, Array, console }, navyse || {});
  g.window = g; return g;
}
// 1. odporúčanie skupiny (ui/groups_suggest.js): veta o druhej akcii je celá, percentá a dátum podľa jazyka
function odporucanie(v) {
  const g = prostredie(v, { Groups: { state: { cur: 'g1', items: [{ id: 'g1' }] } } });
  vm.runInNewContext(fs.readFileSync(UI + '/groups_suggest.js', 'utf8'), g);
  g.GroupsSuggest.state.by.g1 = { ok: true, suggest: { action: 'archive', action2: 'delete', after_days: 30, scope: 'new', confidence: 0.93, sentence: 'x', reasons: [], stats: {}, sample_n: 2, n: 3 } };
  const h = g.GroupsSuggest.card({ id: 'g1' });
  return { nedosadene: /\$\{/.test(h), title: (h.match(/data-gs-once="archive"\s+title="([^"]*)"/) || [])[1], istota: (h.match(/>(istota|confidence) ([^<]*)</) || [])[2], label: g.GroupsSuggest.label({ action: 'archive', action2: 'delete', after_days: 30, scope: 'all' }) };
}
out.odporucanie = { sk: odporucanie(sk), en: odporucanie(en) };
// 2. skupiny (ui/groups.js): popis pravidiel skupiny – predpony predmetu v úvodzovkách jazyka obrazovky
function skupina(v) {
  const g = prostredie(v, { GroupsAuto: null, GroupsSuggest: null, Bulk: null, mailCard: () => '', emptyState: (a, b) => a + ' ' + b, CASES: [], ACCOUNTS: [] });
  vm.runInNewContext(fs.readFileSync(UI + '/groups.js', 'utf8'), g);
  const S = g.Groups.state; S.loaded = true; S.cur = 'g1';
  S.items = [{ id: 'g1', name: 'Faktúry', icon: '🧾', source: 'auto', total: 3, unread: 1, open: 0, rules: { subject_prefixes: ['Faktúra', 'Dobropis', 'a', 'b', 'c'], domains: ['x.example'] } }];
  const h = g.Groups.view();
  return (h.match(/<div class="sub">([^<]*)/) || [])[1];
}
out.skupina = { sk: skupina(sk), en: skupina(en) };
// 3. nové vety tohto kroku priamo
out.vety = [null, null, en.Tx('„${odpoved}“ za ${s} s', { odpoved: 'OK', s: 1.5 }), sk.Tx('„${odpoved}“ za ${s} s', { odpoved: 'OK', s: 1.5 }),
  en.Tx('napr. Claude Code na ${stroj}', { stroj: 'pc' }), en.Tx('cesta-k-projektu')];
process.stdout.write(JSON.stringify(out));
"""


def ui(*cesta):
    with open(os.path.join(BASE, "ui", *cesta), encoding="utf-8") as f:
        return f.read()


def slovnik():
    von = {"t": {}, "k": {}, "p": {}}
    for o in OBLASTI:
        with open(os.path.join(BASE, "src", "i18n", "en", o + ".json"), encoding="utf-8") as f:
            d = json.load(f)
        von["t"].update(d.get("texty") or {})
        von["k"][o] = d.get("kontext") or {}
        von["p"].update(d.get("pocet") or {})
    return von


class PlnaVerzia2c(unittest.TestCase):
    def test_prevedene_subory_su_v_zozname_a_format_nie_je_v_kode(self):
        zoznam = os.path.join(BASE, "i18n", "prevedene.json")
        if os.path.exists(zoznam):                                         # v kópii bez registra (produkt) zoznam prevedených súborov nie je
            with open(zoznam, encoding="utf-8") as f:
                self.assertEqual({"ui/" + s for s in SUBORY} - set(json.load(f)["subory"]), set())
        plna = ui("index.html")
        for s in SUBORY:
            self.assertNotIn("'sk-SK'", ui(s), s)
            self.assertLess(plna.index("/assets/i18n.js"), plna.index('<script src="%s">' % s), s)
        self.assertNotIn("+ ' %'", ui("groups_suggest.js"))

    def test_kazdy_obaleny_text_bez_vyrazu_ma_preklad_v_slovniku_svojej_oblasti(self):
        """Texty v Tx('…') (bez mena oblasti a variantu) musia byť v slovníku – inak by sa v angličtine ukázali v hranatých zátvorkách."""
        s = slovnik()
        vsetky = dict(s["t"])
        for o in OBLASTI:
            vsetky.update(s["k"][o])
        chyba = []
        for subor in SUBORY:
            for m in re.finditer(r"Tx\('((?:[^'\\]|\\.)*)'", ui(subor)):
                text = m.group(1).replace("\\\\", "\\").replace("\\n", "\n").strip()
                if text and text not in vsetky:
                    chyba.append("%s: %s" % (subor, text[:60]))
                # zástupné miesto so zloženou zátvorkou v mene (${(s.stats||{}).x}) vrstva nedosadí – text by sa ukázal aj s výrazom
                if len(re.findall(r"\$\{", text)) != len(re.findall(r"\$\{[^{}]+\}", text)):
                    chyba.append("%s: zástupné miesto so zátvorkou: %s" % (subor, text[:60]))
        self.assertEqual(chyba, [])

    def test_vety_uvodzovky_a_formaty(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node")
        p = subprocess.run(["node", "-e", NODE], capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, UI=os.path.join(BASE, "ui"), SLOVNIK=json.dumps(slovnik(), ensure_ascii=False)))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout)
        # slovenčina znak po znaku ako pred prevodom
        self.assertTrue(o["odporucanie"]["sk"]["title"].endswith("vratné cez Späť / Audit; druhá akcia („🗑️ Kôš po 30 d“) len automatikou"), o["odporucanie"]["sk"])
        self.assertEqual(o["odporucanie"]["sk"]["istota"], "93 %")
        self.assertFalse(o["odporucanie"]["sk"]["nedosadene"] or o["odporucanie"]["en"]["nedosadene"], "v karte odporúčania ostalo nedosadené zástupné miesto")
        self.assertEqual(o["odporucanie"]["sk"]["label"], "⌫ Archív + 🗑️ Kôš po 30 d · aj existujúce")
        self.assertTrue(o["skupina"]["sk"].startswith("domény: x.example · predmet začína: „Faktúra“, „Dobropis“, „a“, „b“ … · automatická skupina"), o["skupina"]["sk"])
        # krok 7 (23. 11. 2026): dôvod „zo skupiny …“ už obrazovka neposiela ako text (posiela kód, text ukladá služba – test_i18n_krok7.test_11)
        self.assertEqual(o["vety"][3], "„OK“ za 1.5 s")
        # angličtina: vlastný slovosled, vlastné úvodzovky, percentá bez medzery
        self.assertTrue(o["odporucanie"]["en"]["title"].endswith("; second action (“🗑️ Trash after 30 d”) by automation only"), o["odporucanie"]["en"])
        self.assertEqual(o["odporucanie"]["en"]["istota"], "93%")
        self.assertNotIn("[", o["odporucanie"]["en"]["label"])
        self.assertTrue(o["skupina"]["en"].startswith("domains: x.example · subject starts with: “Faktúra”, “Dobropis”, “a”, “b” … · automatic group"), o["skupina"]["en"])
        self.assertEqual(o["vety"][2], "“OK” in 1.5 s")
        self.assertEqual(o["vety"][4], "e.g. Claude Code on pc")
        self.assertEqual(o["vety"][5], "path-to-project")


if __name__ == "__main__":
    unittest.main()
