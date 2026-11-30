"""Jazyková vrstva, krok 2a (22. 11. 2026): plná verzia – rám, pošta a hromadné úkony po prevode.

Bez databázy a bez siete: stránka plnej verzie načíta slovníky všetkých svojich oblastí pred súbormi obrazovky, prevedené súbory sú v zozname,
formát sa nepíše v kóde, vety, ktoré sa skladali z úlomkov, sú celé (slovenčina znak po znaku ako pred prevodom, angličtina s vlastným slovosledom),
variant textu „✓ Prečítané“ (tlačidlo × hlásenie) a plávajúce okno Správ, ktoré musí fungovať aj na stránke bez jazykovej vrstvy.
Ďalšie behy plnej verzie (2b–2d) sem dopĺňajú svoje súbory do zoznamu SUBORY a svoje vety do skúšky v programe node."""
import json
import os
import shutil
import subprocess
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402

# súbory plnej verzie prevedené v kroku 2a (oblasti ui_kostra, ui_posta, ui_posta_hromadne)
SUBORY = ["index.html", "app.js", "app_start.js", "counts.js", "app_moduly.js", "m_ponuka.js", "settings_fold.js", "msgwidget.js",
          "app_mail.js", "app_pohlady.js", "app_asistent.js", "bulk.js", "sent.js", "flow.js", "navrhy_karta.js"]
OBLASTI_PLNEJ = ["ui_kostra", "ui_posta", "ui_posta_hromadne", "ui_ulohy_pripady", "ui_spravy_komunikacia", "ui_komunikacia_osoby", "ui_skupiny_mailov",
                 "ui_pravidla_pouzivatelia", "ui_nastavenia_ai_motor", "ui_centrala", "ui_stroj_vysledky_hlasenia", "ui_projekty_dokumenty_automatizacia"]

NODE = VRSTVA + r"""
const fs = require('fs'), vm = require('vm'), UI = process.env.UI, out = {};
const SLOVNIK = { t: { '✓ Prečítané': '✓ Read', '✓ Prečítané|hlasenie': '✓ Marked as read', 'Naozaj archivovať ${n} zobrazených správ?': 'Archive ${n} displayed emails?',
  '${n} z ${m} mailov · neprečítané hore · okno sťahovania ${w} dní': '${n} of ${m} emails · unread first · download window ${w} days',
  '${n} mailov · neprečítané hore · okno sťahovania ${w} dní': '${n} emails · unread first · download window ${w} days',
  '· v Doručených ${MAILS.length}, z toho ${NUM.triage()} nepreč. a ${1} bez AI verdiktu (staršie)': '· in Inbox ${MAILS.length}, of which ${NUM.triage()} unread and ${1} without an AI verdict (older)',
  'Naozaj vykonať: ${label}?\nTáto akcia mení schránku${1}.': 'Carry out: ${label}?\nThis action changes the mailbox${1}.', 'a môže byť nezvratná': 'and may be irreversible',
  '💬 Správy': '💬 Messages', 'Správy': 'Messages', 'Zavrieť': 'Close', 'Späť': 'Back', 'Otvoriť celý modul Správy': 'Open the whole Messages module' }, k: {}, p: {} };
const sk = i18nVrstva(UI), en = i18nVrstva(UI);
en.I18N.slovnik('en', SLOVNIK);
// 1. variant textu a veta s novým riadkom
out.variant = [sk.Tx('✓ Prečítané', null, 'hlasenie'), en.Tx('✓ Prečítané', null, 'hlasenie'), en.Tx('✓ Prečítané')];
out.riadok = en.Tx('Naozaj vykonať: ${label}?\nTáto akcia mení schránku${1}.', { label: 'X', 1: en.Tx(' a môže byť nezvratná') });
// 2. veta počítadla Triage (ui/counts.js) – celé vety namiesto úlomku ' z '
function pocitadla(v, filter) {
  const g = { Tx: v.Tx, Txn: v.Txn, I18N: v.I18N, COUNTS: { window_days: 90, triage_noverdict: 1 }, SETTINGS: {}, MAILS: [{ unread: true }, { unread: false }, { unread: false }],
    TASKS: { today: [], week: [], later: [] }, CASES: [], state: { filter, view: 'x' }, toast() {} };
  g.window = g; vm.runInNewContext(fs.readFileSync(UI + '/counts.js', 'utf8'), g);
  return g.Counts.triageSub([1, 2], 30);
}
out.triage = { sk_vsetko: pocitadla(sk, 'all'), sk_filter: pocitadla(sk, 'do'), en_vsetko: pocitadla(en, 'all'), en_filter: pocitadla(en, 'do') };
// 3. plávajúce okno Správ: na stránke BEZ vrstvy (iný modul) aj s vrstvou bez slovníka okna ostáva slovenské; so slovníkom ui_kostra je preložené
function okno(globaly, oblasti) {
  const prvky = {}, novy = () => ({ set innerHTML(h) { this.h = h; }, get innerHTML() { return this.h; }, appendChild() {}, addEventListener() {}, querySelector: () => novy(), classList: { toggle() {}, add() {}, remove() {} }, style: {} });
  const document = { getElementById: id => prvky[id] || (prvky[id] = novy()), createElement: novy, head: novy(), body: novy(), addEventListener() {}, readyState: 'complete',
    querySelector: s => (s === 'script[data-oblasti]' && oblasti ? { getAttribute: () => oblasti } : null) };
  const g = Object.assign({ document, fetch: () => Promise.resolve({ status: 403, json: () => Promise.resolve({}) }), localStorage: { getItem: () => null, setItem() {} }, location: { hostname: 'x' },
    setInterval() {}, setTimeout() {}, clearInterval() {}, Date, String, Math, JSON, Promise, parseInt, console }, globaly);
  g.window = g;
  const zdroj = fs.readFileSync(UI + '/msgwidget.js', 'utf8').replace(/\n\}\)\(\);\s*$/, '\n  globalThis.__von = { Tx, LOC };\n})();');
  vm.runInNewContext(zdroj, g);
  return [g.__von.Tx('💬 Správy'), g.__von.Tx('✉️ E-mail ${1}', { 1: 'x' }), g.__von.LOC()];
}
out.okno = { bez_vrstvy: okno({}, ''), bez_slovnika: okno({ Tx: en.Tx, I18N: en.I18N }, 'ui_prihlasenie_portal'), so_slovnikom: okno({ Tx: en.Tx, I18N: en.I18N }, 'ui_prihlasenie_portal,ui_kostra'),
  slovensky: okno({ Tx: sk.Tx, I18N: sk.I18N }, 'ui_kostra') };
process.stdout.write(JSON.stringify(out));
"""


def ui(*cesta):
    with open(os.path.join(BASE, "ui", *cesta), encoding="utf-8") as f:
        return f.read()


class PlnaVerzia(unittest.TestCase):
    def test_stranka_nacita_slovniky_vsetkych_oblasti_plnej_verzie(self):
        plna = ui("index.html")
        import re
        znacka = re.search(r'<script src="/assets/i18n\.js" data-oblasti="([^"]*)"></script>', plna)
        self.assertTrue(znacka)
        self.assertEqual(sorted(znacka.group(1).split(",")), sorted(OBLASTI_PLNEJ))
        for subor in ("m_ponuka.js", "app.js", "counts.js", "bulk.js", "navrhy_karta.js"):
            self.assertLess(plna.index("/assets/i18n.js"), plna.index('<script src="%s">' % subor), subor)
        # okno Správ vkladá nginx aj do Portálu – Portál preto načíta aj slovník rámu
        self.assertIn('data-oblasti="ui_prihlasenie_portal,ui_kostra"', ui("portal.html"))

    def test_prevedene_subory_su_v_zozname_a_format_nie_je_v_kode(self):
        zoznam = os.path.join(BASE, "i18n", "prevedene.json")
        if os.path.exists(zoznam):                                         # v kópii bez registra (produkt) zoznam prevedených súborov nie je
            with open(zoznam, encoding="utf-8") as f:
                self.assertEqual({"ui/" + s for s in SUBORY} - set(json.load(f)["subory"]), set())
        for s in SUBORY:
            if s.endswith(".js") and s != "msgwidget.js":                 # okno Správ má 'sk-SK' ako náhradu pre stránku bez vrstvy
                self.assertNotIn("'sk-SK'", ui(s), s)

    def test_vety_varianty_a_okno_sprav(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node")
        p = subprocess.run(["node", "-e", NODE], capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(BASE, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout)
        self.assertEqual(o["variant"], ["✓ Prečítané", "✓ Marked as read", "✓ Read"])
        self.assertEqual(o["riadok"], "Carry out: X?\nThis action changes the mailbox and may be irreversible.")
        self.assertEqual(o["triage"]["sk_vsetko"], "2 mailov · neprečítané hore · okno sťahovania 30 dní · v Doručených 3, z toho 1 nepreč. a 1 bez AI verdiktu (staršie)")
        self.assertEqual(o["triage"]["sk_filter"], "2 z 3 mailov · neprečítané hore · okno sťahovania 30 dní · v Doručených 3, z toho 1 nepreč. a 1 bez AI verdiktu (staršie)")
        self.assertEqual(o["triage"]["en_vsetko"], "2 emails · unread first · download window 30 days · in Inbox 3, of which 1 unread and 1 without an AI verdict (older)")
        self.assertEqual(o["triage"]["en_filter"], "2 of 3 emails · unread first · download window 30 days · in Inbox 3, of which 1 unread and 1 without an AI verdict (older)")
        self.assertEqual(o["okno"]["bez_vrstvy"], ["💬 Správy", "✉️ E-mail x", "sk-SK"])
        self.assertEqual(o["okno"]["bez_slovnika"], ["💬 Správy", "✉️ E-mail x", "sk-SK"])
        self.assertEqual(o["okno"]["so_slovnikom"][0], "💬 Messages")
        self.assertEqual(o["okno"]["so_slovnikom"][2], "en-GB")
        self.assertEqual(o["okno"]["slovensky"], ["💬 Správy", "✉️ E-mail x", "sk-SK"])


if __name__ == "__main__":
    unittest.main()
