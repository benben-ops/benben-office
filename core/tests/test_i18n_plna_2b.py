"""Jazyková vrstva, krok 2b (22. 11. 2026): plná verzia – úlohy a prípady, Správy, Komunikácia po prevode.

Bez databázy a bez siete: prevedené súbory sú v zozname, formát sa nepíše v kóde, vety skladané z úlomkov sú celé (slovenčina znak po znaku
ako pred prevodom), tvary podľa počtu idú cez Txn a značky Telegramu uložené v dátach (stav doručenia, prepis hlasu, obsah prílohy) sa
prekladajú až pri výpise – v dátach ostávajú slovenské a výraz, ktorým ich obrazovka hľadá, sa nemení.
Samostatný súbor (nie doplnok tests/test_i18n_plna.py), aby sa súbežné behy 2b–2d nestretli v jednom súbore."""
import json
import os
import shutil
import subprocess
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402

# súbory plnej verzie prevedené v kroku 2b (oblasti ui_ulohy_pripady, ui_spravy_komunikacia, ui_komunikacia_osoby)
SUBORY = ["app_pripady.js", "cases.js", "bulk_cases.js", "bulk_tasks.js", "messages.js", "komunikacia.js", "komunikacia_kanaly.js",
          "komunikacia_osoba.js", "komunikacia_prilohy.js", "komunikacia_skupiny.js"]

NODE = VRSTVA + r"""
const fs = require('fs'), UI = process.env.UI, out = {};
const SLOVNIK = { t: { '⏳ čaká na doručenie mostom': '⏳ waiting for delivery by the bridge', '⚠️ nedoručené –': '⚠️ undelivered –', '🚫 zrušené': '🚫 cancelled',
  '🎤 [hlasová správa – prepis]': '🎤 [voice message – transcript]', '📎 [príloha: ${typ} – obsah]': '📎 [attachment: ${typ} – content]',
  'Poznámka k prípadu ${id} (prázdna = zmazať):': 'Note on case ${id} (empty = delete):',
  'Odobrať kanál ${hodnota}? Osoba cezeň prestane byť rozpoznaná.': 'Remove channel ${hodnota}? The person will no longer be recognised through it.' },
  k: {}, p: { 'kanál': ['channel', 'channels'], 'kanály': ['channel', 'channels'] } };
const sk = i18nVrstva(UI), en = i18nVrstva(UI);
en.I18N.slovnik('en', SLOVNIK);
// funkcie výpisu značiek a rozdelenie záznamu Telegramu presne tak, ako sú napísané v ui/messages.js
const zdroj = fs.readFileSync(UI + '/messages.js', 'utf8');
const riadok = meno => { const r = zdroj.split('\n').find(x => x.trim().startsWith('const ' + meno + ' = ')); if (!r) throw new Error('chýba ' + meno); return r; };
const casti = zdroj.slice(zdroj.indexOf('  function tgParts(raw){'), zdroj.indexOf('  function hintHtml(){'));
function funkcie(v) { return new Function('Tx', riadok('tgSys') + '\n' + riadok('tgTelo') + '\n' + casti + '\nreturn { tgSys, tgTelo, tgParts };')(v.Tx); }
const zaznam = '📱 Telegram (odoslaná) · 21. 11. 10:00\nKomu: Jana (Telegram 7000031)\n\nTechnik príde v utorok.\n\n⚠️ nedoručené – kontakt 24 hodín nenapísal';
for (const [meno, v] of [['sk', sk], ['en', en]]) {
  const f = funkcie(v), p = f.tgParts(zaznam);
  out[meno] = { telo: p.body, stav: f.tgSys(p.sys), caka: f.tgSys('⏳ čaká na doručenie mostom · dôvod'), zrusene: f.tgSys('🚫 zrušené'), stare: f.tgSys('✖ nedoručené'),
    hlas: f.tgTelo('🎤 [hlasová správa – prepis]\nProsím o termín.'), priloha: f.tgTelo('Zmluva\n📎 [príloha: dokument – obsah]\nText zmluvy.'), bez: f.tgTelo('Obyčajná správa – nedoručené'),
    kanaly: [v.Txn(1, 'kanál'), v.Txn(3, 'kanály')], veta: v.Tx('Poznámka k prípadu ${id} (prázdna = zmazať):', { id: 'firma.example' }),
    kanal: v.Tx('Odobrať kanál ${hodnota}? Osoba cezeň prestane byť rozpoznaná.', { hodnota: 'a@example.test' }) };
}
process.stdout.write(JSON.stringify(out));
"""


def ui(*cesta):
    with open(os.path.join(BASE, "ui", *cesta), encoding="utf-8") as f:
        return f.read()


class PlnaVerzia2b(unittest.TestCase):
    def test_prevedene_subory_su_v_zozname_a_format_nie_je_v_kode(self):
        zoznam = os.path.join(BASE, "i18n", "prevedene.json")
        if os.path.exists(zoznam):                                         # v kópii bez registra (produkt) zoznam prevedených súborov nie je
            with open(zoznam, encoding="utf-8") as f:
                self.assertEqual({"ui/" + s for s in SUBORY} - set(json.load(f)["subory"]), set())
        plna = ui("index.html")
        for s in SUBORY:
            self.assertNotIn("'sk-SK'", ui(s), s)
            self.assertLess(plna.index("/assets/i18n.js"), plna.index('<script src="%s">' % s), s)

    def test_vyraz_znaciek_v_datach_sa_nemeni_a_atribut_sa_neobaluje(self):
        spravy = ui("messages.js")
        self.assertIn(r"/\n\n(⏳|⚠️ nedoručené|🚫 zrušené|✖ nedoručené)/", spravy)        # rozdelenie záznamu na text a stavový riadok hľadá slovenské značky
        self.assertIn("esc2(tgSys(sys))", spravy)
        for s in ("komunikacia_osoba.js", "komunikacia_skupiny.js"):                       # atribút skladaný v podmienke: obalený je len text
            self.assertIn("""`placeholder="${Tx('bez limitu')}"`""", ui(s), s)
            self.assertNotIn("""Tx('placeholder=""", ui(s), s)

    def test_znacky_telegramu_vety_a_tvary_v_node(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node")
        p = subprocess.run(["node", "-e", NODE], capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(BASE, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout)
        self.assertEqual(o["sk"], {"telo": "Technik príde v utorok.", "stav": "⚠️ nedoručené – kontakt 24 hodín nenapísal", "caka": "⏳ čaká na doručenie mostom · dôvod",
                                   "zrusene": "🚫 zrušené", "stare": "✖ nedoručené", "hlas": "🎤 [hlasová správa – prepis]\nProsím o termín.",
                                   "priloha": "Zmluva\n📎 [príloha: dokument – obsah]\nText zmluvy.", "bez": "Obyčajná správa – nedoručené", "kanaly": ["kanál", "kanály"],
                                   "veta": "Poznámka k prípadu firma.example (prázdna = zmazať):", "kanal": "Odobrať kanál a@example.test? Osoba cezeň prestane byť rozpoznaná."})
        en = o["en"]
        self.assertEqual(en["telo"], "Technik príde v utorok.")                             # text správy sa neprekladá
        self.assertEqual(en["stav"], "⚠️ undelivered – kontakt 24 hodín nenapísal")          # značka preložená, dôvod je text služby
        self.assertEqual(en["caka"], "⏳ waiting for delivery by the bridge · dôvod")
        self.assertEqual(en["zrusene"], "🚫 cancelled")
        self.assertEqual(en["stare"], "✖ nedoručené")                                       # stará značka bez záznamu v registri ostáva
        self.assertEqual(en["hlas"], "🎤 [voice message – transcript]\nProsím o termín.")
        self.assertEqual(en["priloha"], "Zmluva\n📎 [attachment: dokument – content]\nText zmluvy.")
        self.assertEqual(en["bez"], "Obyčajná správa – nedoručené")
        self.assertEqual(en["kanaly"], ["channel", "channels"])
        self.assertEqual(en["veta"], "Note on case firma.example (empty = delete):")
        self.assertEqual(en["kanal"], "Remove channel a@example.test? The person will no longer be recognised through it.")


if __name__ == "__main__":
    unittest.main()
