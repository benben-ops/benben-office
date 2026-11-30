"""Testy pravidiel úplnosti registra prekladov (fáza R2c, 22. 11. 2026).

Holé slovo ako kúsok skladanej vety a ako vetva podmienky oproti slovenskej vete, popis s dvojbodkou, texty určené v nastavení
(aj s výrazom riadku a značkou § pred textom), úlomky bez písmen (znaky), hodnoty slovníka pri {…}.get(), predvolený text parametra,
zoznam s jedným prvkom, f-reťazec s indexom nie je regulárny výraz, pravidlo s výrazom riadku, obnova mení starý stav „neprekladat“
z pravidla, krátky tvar pojmu zo slovníčka pri značke DLZKA. V kópii bez priečinka i18n/ (alebo bez knižnice scripts/i18n_lib/) sa testy preskočia.
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
try:
    import i18n_register
    from i18n_lib import jazyk, preklad_konzistencia as konz, register as reg
    CHYBA = None
except ImportError as e:      # kópia bez nástroja
    CHYBA = str(e)

NASTAVENIE = {"korene": ["ui", "src"], "vynechaj": [], "pokyny_ai": [], "oblasti": [["ui/*", "ui"], ["src/*", "sluzba"]],
              "hole_slova": [["ui/a.js", "zvuk", r", §'zvuk'\]"], ["ui/a.js", "Ut|St"], ["ui/a.js", r"z \$\{esc\(l\)\}"],
                             ["src/x.py", "podklad", "^PRACA = "], ["src/x.py", "# Profil stroja"]],
              "znaky": [["ui/a.js", "^ %$"], ["ui/a.js", " „$"]]}
JS = """function kresli(r, x, l, b){
  const stav = row('Zapnutá', r.zapnuta ? 'áno' : 'nie');
  const trieda = r.zapnuta ? 'zap' : 'vyp';
  const TYPY = [['zvuk', 'Zvuk', 'nahrávky a hlasové správy', 'zvuk']];
  const dow = ['Po', 'Ut', 'St', 'Št'];
  const lay = ` <span class="vchip">z ${esc(l)}</span>`;
  const pct = Math.round(x * 100) + ' %';
  const sirka = x + '%';
  const veta = '<span class="ok">odpovedal</span> „' + esc(r.answer) + '“ za ' + r.s + ' s';
  const riadky = b ? [`za 90 dní: ${x} kusov`] : [];
  el('div', 'm-sub', 'Na: ' + r.komu); el('div', 'm-sub', 'Predmet: ' + r.predmet);
  const kluc = r.typ === 'zvuk' ? 1 : 0;
}
"""
PY = '''PRACA = {"podklad": "podklad", "zapis": "zápis"}
TYP = "podklad"


def veta(smer, n, b, kluc, e, foreign, ha):
    a = f"skupina má vypnuté {'posielanie' if smer == 'von' else 'prijímanie'} príloh"
    c = "Program %s: %s" % (n, "pribudol" if b else "už nie je nainštalovaný")
    d = {1: "jednu hviezdičku", 2: "dve hviezdičky"}.get(n, "hodnotenie")
    f = {"ok": False, "error": f"cudzia alebo neexistujúca úloha: {foreign[:3]}"}
    g = "nasucho=%s" % ("ano" if b else "nie")
    h = str(ha).lower() in ("ano", "áno")
    p = os.path.join("data", "skeny")
    raise RuntimeError("poistka: " + str(e))


def neviem(skupina, nazov, nahrada="údaj sa nedal prečítať"):
    return ["# Profil stroja", nahrada]
'''
PRAVIDLA = {"pravidla": [{"subor": "src/*", "kontext": "nasucho=%s", "texty": ["ano", "nie"], "druh": "technicka hodnota",
                          "stav": "neprekladat", "poznamka": "hodnota zápisu kľúč=hodnota"}]}


def spusti(*argv):
    von = io.StringIO()
    with contextlib.redirect_stdout(von):
        kod = i18n_register.main(list(argv))
    return kod, von.getvalue()


@unittest.skipIf(CHYBA, "nástroj registra prekladov v tejto kópii nie je (%s)" % CHYBA)
class Uplnost(unittest.TestCase):
    def setUp(self):
        self.koren = tempfile.mkdtemp(prefix="i18n-up-")
        self.addCleanup(shutil.rmtree, self.koren, True)
        self.zapis("i18n/nastavenie.json", json.dumps(NASTAVENIE, ensure_ascii=False))
        self.zapis("i18n/pravidla.json", json.dumps(PRAVIDLA, ensure_ascii=False))
        self.zapis("ui/a.js", JS)
        self.zapis("ui/index.html", '<html><head><script src="a.js"></script></head><body></body></html>')
        self.zapis("src/x.py", PY)
        self.assertEqual(spusti("--koren", self.koren, "--obnov")[0], 0)
        r = reg.nacitaj(self.koren)
        self.ui, self.sl = r["ui"], r["sluzba"]

    def zapis(self, cesta, obsah):
        plna = os.path.join(self.koren, cesta)
        os.makedirs(os.path.dirname(plna), exist_ok=True)
        with open(plna, "w", encoding="utf-8") as f:
            f.write(obsah)

    def riadky(self, z):
        return [m["riadok"] for m in z["miesta"]]

    def test_js_hole_slovo_oproti_slovenskej_vetve(self):
        self.assertIn("nie", self.ui)                       # 'áno' : 'nie' – druhá vetva má diakritiku
        self.assertTrue(self.ui["nie"]["ulomok"])
        self.assertNotIn("zap", self.ui)                    # 'zap' : 'vyp' – žiadna vetva nie je slovenský text s diakritikou
        self.assertNotIn("vyp", self.ui)

    def test_js_urcene_texty_s_vyrazom_riadku(self):
        self.assertEqual(self.riadky(self.ui["zvuk"]), [4])           # len posledný prvok zoznamu, nie kľúč ani porovnanie
        self.assertEqual(len(self.ui["zvuk"]["miesta"]), 1)
        self.assertEqual(self.ui["zvuk"]["druh"], "text")             # určený text nie je „neiste“
        self.assertIn("Ut", self.ui)
        self.assertIn("St", self.ui)
        self.assertIn("z ${esc(l)}", self.ui)                         # vzor sedí so zobrazenou podobou šablóny

    def test_js_znaky_bez_pismen(self):
        self.assertEqual(self.riadky(self.ui["%"]), [7])              # ' %' áno, '%' pri šírke nie
        self.assertTrue(self.ui["%"]["ulomok"])
        self.assertIn("„", self.ui)
        self.assertTrue(self.ui["„"]["cela_veta"])

    def test_js_popis_s_dvojbodkou_a_zoznam_s_jednym_prvkom(self):
        self.assertIn("Na:", self.ui)
        self.assertIn("Predmet:", self.ui)
        z = self.ui["za 90 dní: ${x} kusov"]
        self.assertEqual(z["stav"], "novy")                           # [`…`] je zoznam, nie index → nie je to „rozpoznavanie“

    def test_py_hole_slovo_vo_vete_a_v_podmienke(self):
        self.assertIn("posielanie", self.sl)                          # kúsok f-reťazca
        self.assertTrue(self.sl["posielanie"]["ulomok"])
        self.assertIn("pribudol", self.sl)                            # vetva podmienky oproti slovenskej vete
        self.assertIn("poistka:", self.sl)                            # slovo s dvojbodkou vo výnimke
        self.assertNotIn("skeny", self.sl)                            # časť cesty v os.path.join nie je kúsok vety

    def test_py_urcene_texty(self):
        self.assertEqual(self.riadky(self.sl["podklad"]), [1])        # hodnota tabuľky PRACA; kľúč ani TYP = "podklad" nie
        self.assertEqual(len(self.sl["podklad"]["miesta"]), 1)
        self.assertEqual(self.sl["podklad"]["druh"], "text")
        self.assertIn("# Profil stroja", self.sl)                     # tvar „technickej hodnoty“ určenie neblokuje

    def test_py_slovnik_get_a_predvoleny_text(self):
        for sk in ("jednu hviezdičku", "dve hviezdičky", "údaj sa nedal prečítať"):
            self.assertEqual(self.sl[sk]["stav"], "novy", sk)
        self.assertNotIn("hodnotenie", self.sl)                       # holé slovo ako náhradná hodnota – len po určení v nastavení

    def test_py_fretazec_s_indexom_nie_je_regularny_vyraz(self):
        z = self.sl["cudzia alebo neexistujúca úloha: {foreign[:3]}"]
        self.assertEqual((z["stav"], z["druh"]), ("novy", "chyba rozhrania"))

    def test_pravidlo_s_vyrazom_riadku_a_porovnanie(self):
        self.assertEqual(self.sl["ano"]["stav"], "neprekladat")       # pravidlo podľa riadku kódu (nasucho=%s)
        self.assertEqual(self.sl["áno"]["druh"], "rozpoznavanie")     # porovnávaná hodnota ostáva mimo prekladu

    def test_obnova_zmeni_stary_stav_neprekladat_z_pravidla(self):
        cesta = os.path.join(self.koren, "i18n", "register", "sluzba.json")
        with open(cesta, encoding="utf-8") as f:
            d = json.load(f)
        for z in d["zaznamy"]:
            if z["sk"] == "pribudol":
                z["stav"], z["poznamka"] = "neprekladat", "[pravidlo] staré rozhodnutie"
            if z["sk"] == "posielanie":
                z["stav"], z["poznamka"] = "neprekladat", "ručné rozhodnutie kontroly"
        with open(cesta, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        self.assertEqual(spusti("--koren", self.koren, "--obnov")[0], 0)
        sl = reg.nacitaj(self.koren)["sluzba"]
        self.assertEqual(sl["pribudol"]["stav"], "novy")              # rozhodnutie nástroja sa prepíše novým
        self.assertEqual(sl["posielanie"]["stav"], "neprekladat")     # ručné rozhodnutie ostáva

    def test_kratky_tvar_pojmu_pri_znacke_dlzka(self):
        self.zapis("i18n/slovnicek.md", "| Slovensky | Anglicky |\n|---|---|\n| nie | no |\n")
        cesta = os.path.join(self.koren, "i18n", "register", "ui.json")

        def nastav(poznamka):
            with open(cesta, encoding="utf-8") as f:
                d = json.load(f)
            for z in d["zaznamy"]:
                if z["sk"] == "nie":
                    z.update(en="n", stav="prelozeny", poznamka=poznamka)
            with open(cesta, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            return [c for c in konz.skontroluj(self.koren)[0] if "pojem zo slovníčka" in c]

        self.assertEqual(len(nastav("")), 1)                           # iné znenie pojmu bez značky = chyba
        self.assertEqual(nastav("DLZKA: krátky štítok na mobile"), [])   # krátky tvar pri značke DLZKA je dovolený
        self.assertEqual(nastav("ZAMERNE-INAK: iný význam"), [])

    def test_technicky_tvar(self):
        self.assertFalse(jazyk.technicky("Predmet:"))
        self.assertTrue(jazyk.technicky("osoba:x"))
        self.assertTrue(jazyk.je_urceny(jazyk.urcene(NASTAVENIE, "ui/a.js"), "x, §'zvuk']", "zvuk"))
        self.assertFalse(jazyk.je_urceny(jazyk.urcene(NASTAVENIE, "ui/a.js"), "[§'zvuk', 'Zvuk']", "zvuk"))


if __name__ == "__main__":
    unittest.main()
