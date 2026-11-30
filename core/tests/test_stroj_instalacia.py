"""Hardvér a systém – krok 3 (19. 11. 2026): to, čo o skene zapisuje inštalátor a časovač.
Vzorový súbor nastavení má kľúče skenu bez ciest; riadok denného skenu je v evidencii Automatizácia čitateľný a bez názvu stroja;
spúšťač v režime profilu beží aj pred inštaláciou jadra (priečinok bez nastavení). Skutočný stroj sa nečíta, nič sa nespúšťa."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest

from tests import helpers
from tests.test_stroj_stav import sken
from src.modules import automatizacia as A
from src.modules import stroj_stav

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKEN_TIMER = "office-machine-scan.timer"     # názov časovača skenu, ktorý zakladá inštalátor produktu


class TStrojInstalacia(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stroj-inst-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_vzorovy_subor_nastaveni(self):
        with open(os.path.join(ROOT, "config", "local-defaults.example.json"), encoding="utf-8") as f:
            text = f.read()
        d = json.loads(text)
        self.assertEqual(d["stroj.priecinok"], "")                      # prázdne = sken nie je nastavený, žiadna náhradná cesta
        self.assertTrue(d["_stroj.popis"])
        nast = stroj_stav.nastavenia({k: v for k, v in d.items() if not k.startswith("_")})
        self.assertEqual(nast["chyby"], [])
        self.assertEqual(nast["priecinok"], "")
        self.assertIn(SKEN_TIMER, nast["jednotky"]["casovace"])
        self.assertIn(nast["jednotky"]["zaloha"], nast["jednotky"]["casovace"])
        self.assertTrue(nast["jednotky"]["sluzba"].endswith(".service"))
        self.assertNotIn(os.sep, json.dumps([d["stroj.priecinok"], d["stroj.jednotky"]]))   # vzor nenesie žiadnu cestu

    def test_02_riadok_skenu_v_evidencii_automatizacie(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("stroj-inst")
        conn = helpers.init_db_isolated()
        try:
            priecinok = os.path.join(self.tmp, "machine")
            r = stroj_stav.uloz(sken(), stroj_stav.nastavenia({"stroj.priecinok": priecinok}), "casovac")
            self.assertTrue(r["ok"])
            logy = {"sken-stroja": (os.path.join(priecinok, "sken.log"), 86400, "Sken stroja")}   # tvar, aký zapisuje inštalátor
            self.assertEqual(A.adapter_logy(conn, logy=logy), 1)
            self.assertEqual(A.adapter_logy(conn, logy=logy), 0)        # bez nového behu nič nepribudne
            self.assertEqual(A.get_automation(conn, "sken-stroja")["nazov"], "Sken stroja")
            beh = A.posledny_beh(conn, "sken-stroja")
            self.assertEqual(beh["status"], "ok")
            self.assertIn("zdroj=casovac", beh["vysledok"])
            self.assertNotIn("stroj-test", beh["vysledok"])             # riadok logu nenesie názov stroja
        finally:
            conn.close()

    def test_03_profil_pred_instalaciou_jadra(self):
        spec = importlib.util.spec_from_file_location("stroj_sken_skript_inst", os.path.join(ROOT, "scripts", "stroj_sken.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        base, ciel = os.path.join(self.tmp, "core"), os.path.join(self.tmp, "machine")
        os.makedirs(base)                                               # rozbalený produkt: žiadne config/, žiadna databáza
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kod = m.main(["--profil", "--dir", ciel, "--zdroj", "instalator"], zber=lambda cfg: sken(), base=base, env={}, system="Linux")
        self.assertEqual(kod, 0)
        self.assertIn("VERDIKT: Podporované", out.getvalue())
        for subor in ("PROFIL.md", "profil.json", "posledny.json", "sken.log"):
            self.assertTrue(os.path.isfile(os.path.join(ciel, subor)), subor)
        self.assertEqual(os.listdir(base), [])                          # do priečinka jadra sa nezapísalo nič
        with open(os.path.join(ciel, "sken.log"), encoding="utf-8") as f:
            self.assertIn("zdroj=instalator", f.read())


if __name__ == "__main__":
    unittest.main()
