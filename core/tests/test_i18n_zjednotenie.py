"""Testy úprav nástrojov registra prekladov zo zjednotenia po prvom prechode (fáza R2b, 22. 11. 2026).

Tvary podľa počtu len z vetiev jednej reťaze podmienok, krátke spojky ako úlomky vety, pravidlo „neprekladat“ má prednosť pred
starým prekladom, zjednotenie znení bez zmeny stavu (--oprava --ponechaj-stav), značky ZAMERNE-INAK a PONECHANE-SK, väzby prekladov.
V kópii bez priečinka i18n/ (alebo bez knižnice scripts/i18n_lib/) sa testy preskočia.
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
    import i18n_preklad
    import i18n_register
    from i18n_lib import preklad_konzistencia as konz, register as reg
    CHYBA = None
except ImportError as e:      # kópia bez nástroja
    CHYBA = str(e)

NASTAVENIE = {"korene": ["ui", "src"], "vynechaj": [], "pokyny_ai": [], "hole_slova": [["ui/*", "nad|od|pod|do"]],
              "oblasti": [["ui/*", "ui"], ["src/*", "sluzba"]]}
JS = """function kresli(g, n, d, p, chyba){
  const a = (g.total || 0) + sklon(g.total || 0) + ' · neprečítané ' + (g.unread || 0) + ' · otvorené ' + (g.open || 0);
  const b = `${n} ${n === 1 ? 'doklad' : (n < 5 ? 'doklady' : 'dokladov')} v archíve`;
  const c = 'Časť údajov chýba – ' + (chyba.length === 1 ? 'chýba 1 nastavenie' : chyba.length < 5 ? 'chýbajú ' + chyba.length + ' nastavenia' : 'chýba ' + chyba.length + ' nastavení');
  const e = n + sklon(n) + ' čaká';
  const f = 'Posledných ' + n + ' z ' + d.length + ' správ';
  const slovo = p.smer === '<' ? 'pod' : p.smer === '>' ? 'nad' : p.smer === '<=' ? 'do' : 'od';
  const url = '/api/veci' + '?zdroj=' + encodeURIComponent(g.zdroj);
  box.innerHTML = `<p title="Skupina „${n}“ — klik otvorí skupinu">Otvoriť skupinu</p>`;
}
"""
PY = '''def veta(n, s, sk):
    a = "Zostáva 1 krok" if n == 1 else f"Zostávajú {n} kroky" if n < 5 else f"Zostáva {n} krokov"
    b = "Medzi čakajúcimi %s." % ("je 1 oprava" if len(sk) == 1 else "sú opravy (%d)" % len(sk))
    c = "pred chvíľou" if s < 60 else "pred " + trvanie(s)
    d = "Chýba 1 údaj" if n == 1 else "Chýbajú " + str(n) + " údaje"
    return {"veta": a + b + c + d, "vysledok": "zlyhal"}
'''
PRAVIDLA = {"pravidla": [{"subor": "src/*", "ctx": "^kluc:vysledok", "text": "^[a-z_]+$", "druh": "technicka hodnota", "stav": "neprekladat",
                          "poznamka": "kód výsledku"},
                         {"subor": "ui/*", "text": r"^[?&][a-z_]+=\w*$", "druh": "technicka hodnota", "stav": "neprekladat", "poznamka": "parameter adresy"}]}


def spusti(modul, *argv):
    von = io.StringIO()
    with contextlib.redirect_stdout(von):
        kod = modul.main(list(argv))
    return kod, von.getvalue()


@unittest.skipIf(CHYBA, "nástroj registra prekladov v tejto kópii nie je (%s)" % CHYBA)
class Zjednotenie(unittest.TestCase):
    def setUp(self):
        self.koren = tempfile.mkdtemp(prefix="i18n-zj-")
        self.addCleanup(shutil.rmtree, self.koren, True)
        self.zapis("i18n/nastavenie.json", json.dumps(NASTAVENIE, ensure_ascii=False))
        self.zapis("ui/a.js", JS)
        self.zapis("ui/index.html", '<html><head><script src="a.js"></script></head><body></body></html>')
        self.zapis("src/x.py", PY)
        self.assertEqual(spusti(i18n_register, "--koren", self.koren, "--obnov")[0], 0)

    def zapis(self, cesta, obsah):
        plna = os.path.join(self.koren, cesta)
        os.makedirs(os.path.dirname(plna), exist_ok=True)
        with open(plna, "w", encoding="utf-8") as f:
            f.write(obsah)

    def oblast(self, meno):
        return reg.nacitaj(self.koren)[meno]

    def davka(self, riadky, *volby):
        cesta = os.path.join(self.koren, "davka.jsonl")
        with open(cesta, "w", encoding="utf-8") as f:
            f.write("\n".join(json.dumps(r, ensure_ascii=False) for r in riadky) + "\n")
        return spusti(i18n_preklad, "--koren", self.koren, volby[0], cesta, *volby[1:])

    def test_js_tvary_len_z_vetiev_jednej_podmienky(self):
        ui = self.oblast("ui")
        for text in ("· neprečítané", "· otvorené", "chýba 1 nastavenie", "chýbajú", "nastavenia", "chýba", "nastavení"):
            self.assertNotIn("pocet", ui[text], text)                       # úlomky vety nie sú tvary jedného slova
            self.assertTrue(ui[text]["ulomok"], text)
        for text in ("doklad", "doklady", "dokladov"):                      # reťaz so zátvorkou okolo druhej podmienky
            self.assertEqual(ui[text]["pocet"], ["doklad", "doklady", "dokladov"])
        self.assertNotIn("pocet", ui["čaká"])                               # text vedľa volania sklon(…) nie je tvar

    def test_py_tvary_len_z_vetiev_jednej_podmienky(self):
        sl = self.oblast("sluzba")
        self.assertEqual(sl["Zostáva 1 krok"]["pocet"], ["Zostáva 1 krok", "Zostávajú {} kroky", "Zostáva {} krokov"])
        self.assertEqual(sl["Zostávajú {n} kroky"]["pocet"], sl["Zostáva 1 krok"]["pocet"])
        self.assertEqual(sl["je 1 oprava"]["pocet"], ["je 1 oprava", "sú opravy (%d)"])
        for text in ("Chýba 1 údaj", "Chýbajú", "údaje"):                   # vetva zložená z viacerých kúskov = úlomky, nie tvary
            self.assertNotIn("pocet", sl[text], text)

    def test_kratke_spojky_su_ulomky(self):
        ui, sl = self.oblast("ui"), self.oblast("sluzba")
        self.assertTrue(ui["z"]["ulomok"])
        self.assertIn("' z '", ui["z"]["cela_veta"][0])
        self.assertEqual((sl["pred"]["druh"], sl["pred"]["stav"], sl["pred"]["ulomok"]), ("text", "novy", True))
        for text in ("pod", "nad", "do", "od"):                             # slová vymenované v nastavení, aj keď nie sú v zozname slov
            self.assertIn(text, ui)
        self.assertEqual(ui["Skupina „${n}“ — klik otvorí skupinu"]["druh"], "title")     # atribút so slovenskými úvodzovkami je celý

    def test_pravidlo_neprekladat_ma_prednost_pred_starym_prekladom(self):
        self.assertEqual(self.davka([{"id": self.oblast("ui")["?zdroj="]["id"], "en": "?zdroj="}], "--zapis")[0], 0)
        self.zapis("i18n/pravidla.json", json.dumps(PRAVIDLA, ensure_ascii=False))
        self.assertEqual(spusti(i18n_register, "--koren", self.koren, "--obnov")[0], 0)
        z = self.oblast("ui")["?zdroj="]
        self.assertEqual((z["stav"], z["en"], z["druh"]), ("neprekladat", "", "technicka hodnota"))
        self.assertIn("parameter adresy", z["poznamka"])
        self.assertEqual(spusti(i18n_register, "--koren", self.koren, "--kontrola")[0], 0)

    def test_oprava_ponechaj_stav_a_nova_poznamka(self):
        ui = self.oblast("ui")
        self.assertEqual(self.davka([{"id": ui["chýba"]["id"], "en": "is missing", "poznamka": "NEISTE: skupina?"}], "--zapis")[0], 0)
        kod, vypis = self.davka([{"id": ui["chýba"]["id"], "en": "missing", "poznamka_nova": "ULOMOK-PREPIS: pozri x"}], "--oprava", "--ponechaj-stav")
        self.assertEqual(kod, 0, vypis)
        z = self.oblast("ui")["chýba"]
        self.assertEqual((z["en"], z["stav"]), ("missing", "prelozeny"))                    # znenie zmenené, stav ostal – kontrola príde až potom
        self.assertEqual(z["poznamka"], "ULOMOK-PREPIS: pozri x · POVODNE-EN: is missing")   # stará ručná poznámka nahradená, pôvodné znenie zapísané
        self.assertEqual(self.davka([{"id": ui["chýba"]["id"], "en": "missing"}], "--oprava")[0], 0)
        self.assertEqual(self.oblast("ui")["chýba"]["stav"], "skontrolovany")                # bez voľby sa oprava správa ako doteraz

    def test_konzistencia_znacky_a_vazby(self):
        ui, sl = self.oblast("ui"), self.oblast("sluzba")
        riadky = [{"id": ui["chýba"]["id"], "oblast": "ui", "en": "missing"}, {"id": ui["Otvoriť skupinu"]["id"], "oblast": "ui", "en": "Open group"},
                  {"id": ui["čaká"]["id"], "oblast": "ui", "en": "čaká", "poznamka": "PONECHANE-SK: príkaz chatu"}]
        self.assertEqual(self.davka(riadky, "--zapis")[0], 1)                                # text s diakritikou zhodný so slovenským zápis odmietne
        self.assertEqual(self.davka(riadky[:2] + [{"id": ui["čaká"]["id"], "oblast": "ui", "en": "príkaz čaká", "poznamka": "PONECHANE-SK: príkaz chatu"}], "--zapis")[0], 0)
        vazba = {"druh": "obsahuje", "a": {"oblast": "ui", "sk": "chýba"}, "b": {"oblast": "ui", "sk": "Otvoriť skupinu"}, "dovod": "skúška"}
        self.zapis("i18n/pravidla.json", json.dumps({"pravidla": [], "viazane_preklady": [vazba]}, ensure_ascii=False))
        chyby, _ = konz.skontroluj(self.koren)
        self.assertEqual(len(chyby), 1, chyby)                                               # diakritika s PONECHANE-SK chybou nie je; väzba „obsahuje“ neplatí
        self.assertIn("musí byť časťou znenia", chyby[0])
        self.zapis("i18n/pravidla.json", json.dumps({"pravidla": [], "viazane_preklady": [dict(vazba, druh="zhodne", b={"oblast": "ui", "sk": "chýba"})]}))
        self.assertEqual(konz.skontroluj(self.koren)[0], [])

    def test_zamerne_inak_sa_neposudzuje(self):
        self.zapis("src/y.py", 'def g():\n    return {"error": "Otvoriť skupinu"}\n')
        self.assertEqual(spusti(i18n_register, "--koren", self.koren, "--obnov")[0], 0)
        ui, sl = self.oblast("ui"), self.oblast("sluzba")
        self.assertEqual(self.davka([{"id": ui["Otvoriť skupinu"]["id"], "oblast": "ui", "en": "Open group"},
                                     {"id": sl["Otvoriť skupinu"]["id"], "oblast": "sluzba", "en": "Open the group"}], "--zapis")[0], 0)
        self.assertEqual(len([t for t in konz.skontroluj(self.koren)[1] if "rôzne znenia" in t]), 1)
        self.assertEqual(self.davka([{"id": sl["Otvoriť skupinu"]["id"], "oblast": "sluzba", "en": "Open the group",
                                      "poznamka": "ZAMERNE-INAK: hlásenie služby"}], "--oprava", "--ponechaj-stav")[0], 0)
        self.assertEqual([t for t in konz.skontroluj(self.koren)[1] if "rôzne znenia" in t], [])


@unittest.skipIf(CHYBA, "nástroj registra prekladov v tejto kópii nie je (%s)" % CHYBA)
class SkutocnyProjekt(unittest.TestCase):
    def test_ziadny_zaznam_necaka_na_preklad_a_vazby_platia(self):
        stavy = [z["stav"] for obl, zaznamy in reg.nacitaj(BASE).items() if obl != reg.VYRADENE for z in zaznamy.values()]
        self.assertEqual(stavy.count("novy"), 0, "v registri sú nepreložené záznamy – prelož ich cez scripts/i18n_preklad.py")
        self.assertEqual(konz.skontroluj(BASE)[0], [])


if __name__ == "__main__":
    unittest.main()
