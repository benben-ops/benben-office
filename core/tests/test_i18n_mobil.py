"""Jazyková vrstva, krok 1 (22. 11. 2026): mobilné zobrazenie po prevode a doplnky vrstvy, ktoré prevod potreboval.

Bez databázy a bez siete: variant textu (ten istý slovenský text s dvoma význammi – Tx(text, null, 'variant'), Txn(…, 'variant')),
formáty podľa jazyka (I18N.den, I18N.desatinne, I18N.percent), zapojenie vrstvy do stránok, selektor odkazu Portál nezávislý od jazyka
a úprava textu služby v jeho vlastnom jazyku (ui/m/m_nastavenia.js, funkcia cisti). Obrazovka beží v programe node bez prehliadača."""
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

NODE = VRSTVA + r"""
const fs = require('fs'), UI = process.env.UI, out = {};
const SLOVNIK = { t: { 'Uložiť kľúč': 'Save key', 'Uložiť kľúč|kluc_robota': 'Save token', 'Návrhy': 'Drafts' }, k: {},
  p: { 'Naozaj ${n} mail?|precitane': ['Mark ${n} email as read?', 'Mark ${n} emails as read?'], 'Naozaj ${n} mailov?|precitane': ['Mark ${n} email as read?', 'Mark ${n} emails as read?'], 'mail': ['email', 'emails'] } };
const D = new Date(2026, 10, 6, 14, 5);
function skus(v) {
  return { kluc: v.Tx('Uložiť kľúč'), robot: v.Tx('Uložiť kľúč', null, 'kluc_robota'), chyba: v.Tx('Návrhy', null, 'navrhy_ai'), okraje: v.Tx(' Uložiť kľúč ', null, 'kluc_robota'),
    jeden: v.Txn(1, 'Naozaj ${n} mail?', { n: 1 }, 'precitane'), viac: v.Txn(7, 'Naozaj ${n} mailov?', { n: 7 }, 'precitane'), bez_variantu: v.Txn(2, 'mail'),
    den: v.I18N.den(D), den_rok: v.I18N.den(D, true), desatinne: v.I18N.desatinne(91.5), cele: v.I18N.desatinne(8), percent: v.I18N.percent(85) };
}
const sk = i18nVrstva(UI), en = i18nVrstva(UI);
en.I18N.slovnik('en', SLOVNIK);
out.sk = skus(sk); out.en = skus(en);
// úprava textu služby v mobilných Nastaveniach: náhrada v jazyku textu, nie v jazyku obrazovky
const TEXTY = ['okno sa nedá overiť (nastavenie centrala.tmux_session je prázdne)', 'nastavenie auto.zapis má hodnotu centrala, ale centrála nebeží – služba sa správa ako pri hodnote sluzba',
  'setting auto.zapis has the value centrala, but it is off – the service behaves as with the value sluzba', 'sign-in is turned off (setting ai.motor_ui)'];
out.cisti = {};
for (const [jazyk, v] of [['sk', sk], ['en', en]]) {
  const M = { el() {}, btn() {}, api() {}, toast() {}, dvakrat() {}, st: {}, screen() {} };
  new Function('M', 'Tx', 'Txn', 'I18N', fs.readFileSync(UI + '/m/m_nastavenia.js', 'utf8'))(M, v.Tx, v.Txn, v.I18N);
  out.cisti[jazyk] = TEXTY.map(M.nastavenia.cisti);
}
process.stdout.write(JSON.stringify(out));
"""


def ui(*cesta):
    with open(os.path.join(BASE, "ui", *cesta), encoding="utf-8") as f:
        return f.read()


class Mobil(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node nie je nainštalovaný")
    def test_variant_formaty_a_text_sluzby_v_node(self):
        p = subprocess.run([shutil.which("node"), "-e", NODE], capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(BASE, "ui"), TZ="Europe/Bratislava"))
        self.assertEqual(p.returncode, 0, p.stderr[-1500:])
        o = json.loads(p.stdout)
        self.assertEqual(o["sk"], {"kluc": "Uložiť kľúč", "robot": "Uložiť kľúč", "chyba": "Návrhy", "okraje": " Uložiť kľúč ", "jeden": "Naozaj 1 mail?", "viac": "Naozaj 7 mailov?",
                                   "bez_variantu": "mail", "den": "6. 11.", "den_rok": "6. 11. 2026", "desatinne": "91,5", "cele": "8", "percent": "85 %"})
        self.assertEqual(o["en"], {"kluc": "Save key", "robot": "Save token", "chyba": "[Návrhy]", "okraje": " Save token ", "jeden": "Mark 1 email as read?", "viac": "Mark 7 emails as read?",
                                   "bez_variantu": "emails", "den": "6 Nov", "den_rok": "6 Nov 2026", "desatinne": "91.5", "cele": "8", "percent": "85%"})
        ocakavane = ["okno sa nedá overiť", "nastavenie inštalácie má hodnotu „centrála“, ale centrála nebeží – služba sa správa ako pri hodnote „služba“",
                     "installation setting has the value “Controller”, but it is off – the service behaves as with the value “service”", "sign-in is turned off"]
        self.assertEqual(o["cisti"]["sk"], ocakavane)
        self.assertEqual(o["cisti"]["en"], ocakavane)                     # jazyk obrazovky výsledok nemení

    def test_register_drzi_variant_ako_samostatny_text(self):
        sys.path.insert(0, os.path.join(BASE, "scripts"))
        try:
            from i18n_lib.js_texty import z_js
        except ImportError:
            self.skipTest("kópia bez nástrojov registra")
        src = ("a = Tx('Návrhy'); b = Tx('Návrhy', null, 'navrhy_ai'); c = Tx('Návrhy', null, 'ui_mobil_posta');\n"
               "d = Txn(n, n === 1 ? 'Naozaj ${n} mail?' : 'Naozaj ${n} mailov?', {n: n}, 'precitane');\n")
        k = z_js(src, "ui/vzorka.js")
        self.assertEqual([x.sk for x in k], ["Návrhy", "Návrhy|navrhy_ai", "Návrhy", "Naozaj ${n} mail?|precitane", "Naozaj ${n} mailov?|precitane"])
        self.assertEqual(k[3].pocet, ["Naozaj ${n} mail?|precitane", "Naozaj ${n} mailov?|precitane"])
        self.assertTrue(all(x.obal for x in k))

    def test_stranky_nacitaju_vrstvu_pred_subormi_obrazovky(self):
        m, plna = ui("m", "index.html"), ui("index.html")
        znacka = re.search(r'<script src="/assets/i18n\.js" data-oblasti="([^"]*)"></script>', m)
        self.assertTrue(znacka and "ui_mobil_*" in znacka.group(1).split(","))
        self.assertLess(m.index("/assets/i18n.js"), m.index('<script src="/m/m.js">'))
        self.assertIn("<title data-i18n>", m)
        self.assertRegex(plna, r'<script src="/assets/i18n\.js" data-oblasti="[a-z0-9_,*]+"></script>')
        self.assertLess(plna.index("/assets/i18n.js"), plna.index('<script src="app.js">'))

    def test_prevedene_subory_mobilu_a_prepinac(self):
        mobil = {"ui/m/" + f for f in os.listdir(os.path.join(BASE, "ui", "m")) if f.endswith((".js", ".html")) and ".bak" not in f}
        zoznam = os.path.join(BASE, "i18n", "prevedene.json")
        if os.path.exists(zoznam):                                         # v kópii bez registra (produkt) zoznam prevedených súborov nie je
            with open(zoznam, encoding="utf-8") as f:
                self.assertEqual(mobil - set(json.load(f)["subory"]), set())
        self.assertIn("I18N.prepinac(k, true)", ui("m", "m_nastavenia.js"))
        self.assertIn("M.nastavenia.jazyk(main)", ui("m", "m_viac.js"))
        self.assertIn("data-set-lang", ui("app_nastavenia.js"))
        for f in sorted(mobil):                                           # formát sa nepíše v kóde
            if f.endswith(".js"):
                self.assertNotIn("'sk-SK'", ui(*f.split("/")[1:]), f)

    def test_odkaz_portal_nezavisi_od_jazyka(self):
        css, js = ui("m", "m.css"), ui("m", "m.js")
        self.assertEqual(len(re.findall(r':is\(a\[title="Portál"\],a\[data-portal\]\)', css)), 3)
        self.assertEqual(len(re.findall(r'a\[title="Portál"\]', css)), 3)          # titulok sám už žiadne pravidlo nevyberá
        self.assertIn("""querySelector('body>a[title="Portál"],body>a[data-portal]')""", js)
        self.assertIn("a.setAttribute('data-portal', '')", js)


if __name__ == "__main__":
    unittest.main()
