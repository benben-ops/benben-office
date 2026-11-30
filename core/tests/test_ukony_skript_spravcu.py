"""Hardvér a systém – úkony „Zapni zotrvanie účtu po reštarte“ a „Doinštaluj program“ v inštalácii produktu (22. 11. 2026).

V produkte robí zmeny systému jediný skript pre správcu systému (install/sys01-system.sh v koreni produktu, návod krok C3):
úkon ukáže jeho ostrý beh a v poznámke kontrolu bez zmien. Inštalácia mimo produktu (bez koreňa produktu, bez skriptu alebo
bez súboru odpovedí, ktorý skript číta) si necháva priamy príkaz ako doteraz.
S1 produkt: zotrvanie → --apply --linger, tmux/unzip/git → --apply --programs; kontrola v poznámke; cesta s medzerou v úvodzovkách
S2 produkt: Python a bun skript nerieši – ostávajú ako doteraz; iný systém než s balíkmi apt príkaz na programy neponúka
S3 mimo produktu a neúplný produkt: priame príkazy ako doteraz
S4 koreň produktu tak, ako ho určí sken (INSTALL.md + install/update.sh o úroveň vyššie nad jadrom)
Testy nič nespúšťajú a nečítajú skutočný stroj: vymyslený sken, dočasný priečinok."""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.test_stroj_stav import PRAHY, sken
from src.modules import stroj_sken, stroj_stav, stroj_ukony


class UkonySkriptSpravcu(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="test-ukony-spravca-"); self.addCleanup(shutil.rmtree, self.d, True)

    def produkt(self, meno="produkt", skript=True, odpovede=True, znaky=True):
        """Dočasný koreň produktu: core/ a install/ s vybranými súbormi. → (koreň, priečinok jadra)."""
        koren = os.path.join(self.d, meno)
        os.makedirs(os.path.join(koren, "core")); os.makedirs(os.path.join(koren, "install"))
        subory = (["INSTALL.md", "install/update.sh"] if znaky else []) + (["install/sys01-system.sh"] if skript else []) + (["install/answers.json"] if odpovede else [])
        for f in subory:
            with open(os.path.join(koren, f), "w", encoding="utf-8") as fh:
                fh.write("{}\n")
        return koren, os.path.join(koren, "core")

    def ukony(self, koren, jadro, zmena):
        s = sken()
        s["instalacia"] = {"priecinok": jadro, "koren_produktu": koren, "centrala": False}
        zmena(s)
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("modul nič nespúšťa")), mock.patch("os.system", side_effect=AssertionError("modul nič nespúšťa")):
            return stroj_stav.vyhodnot(s, PRAHY)["ukony"]

    def jeden(self, koren, jadro, zmena):
        u = self.ukony(koren, jadro, zmena)
        self.assertEqual(len(u), 1, u)
        return u[0]

    def test_s1_produkt_vedie_na_skript_spravcu(self):
        koren, jadro = self.produkt()
        skript = os.path.join(koren, "install", "sys01-system.sh")
        u = self.jeden(koren, jadro, lambda x: x["system"].update(zotrvanie=False))
        self.assertEqual((u["ukon"], u["prikaz"]), ("Zapni zotrvanie účtu po reštarte", "sudo bash %s --apply --linger" % skript))
        self.assertIn("bash %s --linger" % skript, u["poznamka"]); self.assertIn("nič nemení", u["poznamka"]); self.assertNotIn("--apply", u["poznamka"])
        self.assertNotIn("loginctl", u["prikaz"] + u["poznamka"])
        for program in stroj_ukony.PROGRAMY_SKRIPTU:
            u = self.jeden(koren, jadro, lambda x, p=program: x["programy"].update({p: {"pritomny": False}}))
            self.assertEqual((u["ukon"], u["prikaz"]), ("Doinštaluj program %s" % program, "sudo bash %s --apply --programs" % skript))
            self.assertIn("bash %s --programs" % skript, u["poznamka"]); self.assertNotIn("--apply", u["poznamka"]); self.assertNotIn("apt install", u["prikaz"] + u["poznamka"])
        self.assertEqual(stroj_ukony.PROGRAMY_SKRIPTU, ("git", "tmux", "unzip"))
        # dva chýbajúce programy: dva úkony (každý svoj riadok), oba s tým istým príkazom skriptu
        u = self.ukony(koren, jadro, lambda x: x["programy"].update(tmux={"pritomny": False}, unzip={"pritomny": False}))
        self.assertEqual([(x["ukon"], x["prikaz"]) for x in u], [("Doinštaluj program tmux", "sudo bash %s --apply --programs" % skript),
                                                                  ("Doinštaluj program unzip", "sudo bash %s --apply --programs" % skript)])
        # cesta s medzerou a znakom príkazového riadku ide do príkazu aj do poznámky v úvodzovkách
        koren, jadro = self.produkt("môj produkt; rm -rf x")
        u = self.jeden(koren, jadro, lambda x: x["system"].update(zotrvanie=False))
        self.assertEqual(u["prikaz"], "sudo bash '%s' --apply --linger" % os.path.join(koren, "install", "sys01-system.sh"))
        self.assertIn("bash '%s' --linger" % os.path.join(koren, "install", "sys01-system.sh"), u["poznamka"])
        # účet, ktorý by sa do priameho príkazu nedostal, skriptu neprekáža – účet si skript určí sám
        u = self.jeden(koren, jadro, lambda x: (x["system"].update(zotrvanie=False), x["identita"].update(ucet="zly ucet; x")))
        self.assertTrue(u["prikaz"].endswith("--apply --linger")); self.assertNotIn("zly ucet", u["prikaz"] + u["poznamka"])

    def test_s2_co_skript_neriesi_ostava(self):
        koren, jadro = self.produkt()
        u = self.jeden(koren, jadro, lambda x: x["programy"].update(bun={"pritomny": False}))
        self.assertEqual((u["prikaz"], u["poznamka"]), (None, stroj_ukony.VETA_BUN))
        u = self.jeden(koren, jadro, lambda x: (x["programy"].update(tmux={"pritomny": False}), x["system"].update(id="fedora")))
        self.assertEqual((u["prikaz"], u["poznamka"]), (None, ""))                                    # skript dopĺňa programy len balíkmi apt
        u = self.jeden(koren, jadro, lambda x: (x["system"].update(zotrvanie=False), x["system"].update(id="fedora")))
        self.assertTrue(u["prikaz"].endswith("sys01-system.sh --apply --linger"))                     # zotrvanie od balíkov nezávisí
        self.assertEqual(self.jeden(koren, jadro, lambda x: x["system"].update(cas_synchronizovany=False))["prikaz"], "sudo timedatectl set-ntp true")
        self.assertEqual(stroj_ukony._ukon({"skupina": "Programy", "nazov": "python3"}, {"system": {"id": "ubuntu"}, "instalacia": {"koren_produktu": koren}})[1], "sudo apt install python3")

    def test_s3_mimo_produktu_priame_prikazy(self):
        def priame(koren, jadro, popis):
            u = self.jeden(koren, jadro, lambda x: x["system"].update(zotrvanie=False))
            self.assertEqual((u["prikaz"], u["poznamka"]), ("sudo loginctl enable-linger tester", ""), popis)
            u = self.jeden(koren, jadro, lambda x: x["programy"].update(unzip={"pritomny": False}))
            self.assertEqual((u["ukon"], u["prikaz"], u["poznamka"]), ("Doinštaluj program unzip", "sudo apt install unzip", ""), popis)
        priame(None, "/srv/zdroj", "inštalácia mimo produktu (sken nenašiel koreň produktu)")
        priame("/srv/neexistuje", "/srv/neexistuje/core", "koreň produktu zo staršieho skenu už neexistuje")
        priame(*self.produkt("bez-skriptu", skript=False), "produkt staršej verzie bez skriptu pre správcu")
        priame(*self.produkt("bez-odpovedi", odpovede=False), "produkt bez súboru odpovedí – skript by odmietol bežať")
        koren, jadro = self.produkt("priecinok-namiesto-suboru", skript=False)
        os.makedirs(os.path.join(koren, "install", "sys01-system.sh"))
        priame(koren, jadro, "na mieste skriptu je priečinok")
        for zly in ({"instalacia": None}, {"instalacia": "text"}, {"instalacia": {"koren_produktu": 5}}, {}):   # starší alebo poškodený sken
            self.assertIsNone(stroj_ukony._skript_spravcu(zly, "--linger"))

    def test_s4_koren_produktu_podla_skenu(self):
        koren, jadro = self.produkt()
        self.assertEqual(stroj_sken._koren_produktu(jadro), koren)
        u = self.jeden(stroj_sken._koren_produktu(jadro), jadro, lambda x: x["system"].update(zotrvanie=False))
        self.assertEqual(u["prikaz"], "sudo bash %s --apply --linger" % os.path.join(koren, "install", "sys01-system.sh"))
        # priečinok so skriptom, ale bez znakov koreňa produktu (INSTALL.md, install/update.sh): sken koreň neurčí → priamy príkaz
        koren, jadro = self.produkt("len-skript", znaky=False)
        self.assertIsNone(stroj_sken._koren_produktu(jadro))
        u = self.jeden(stroj_sken._koren_produktu(jadro), jadro, lambda x: x["system"].update(zotrvanie=False))
        self.assertEqual(u["prikaz"], "sudo loginctl enable-linger tester")


if __name__ == "__main__":
    unittest.main()
