"""Jazyková vrstva, krok 9 (24. 11. 2026): dokončenie – drobnosti nájdené pri prechode aplikácie po anglicky.

1. Pätička oznamu robota (tg_oznam.paticka): predvolená veta programu ide v anglickej inštalácii po anglicky s menom správcu bez pádu;
   v slovenskej inštalácii a pri vlastnej vete inštalácie znak po znaku ako doteraz.
   Meno správcu ako autor záznamu správy (spravca.autor) – v anglickej inštalácii bez slovenského „Správca“.
2. PROFIL.md (Hardvér a systém): súbor v inom jazyku, než v akom sa píše teraz (prvý profil z kroku C1 vzniká pred zápisom jazyka
   inštalácie), sa pri ďalšom skene napíše znova v jazyku inštalácie; v slovenčine sa nezmenený profil neprepisuje (ako doteraz).
3. Plávajúce okno Správ (ui/msgwidget.js): uložený záznam Telegramu sa pri výpise prekladá (popisy, značky prepisu a stavu doručenia);
   v slovenčine text bez zmeny."""
import json
import os
import re
import shutil
import subprocess
import unittest
from unittest import mock

from tests import helpers
from tests.test_stroj_stav import sken
from src import i18n
from src.modules import auto_odpoved as ao, spravca, stroj_stav, tg_cesty
from src.store import db

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EN_INST, SK_INST = {i18n.KLUC_NASTAVENIA: "en"}, {i18n.KLUC_NASTAVENIA: "sk"}
DIA = re.compile("[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ]")


class TPaticka(unittest.TestCase):
    def _paticka(self, ulozene, nastavenia):
        with mock.patch.dict(db.APP_DEFAULTS, nastavenia), mock.patch.object(tg_cesty.db, "get_setting", lambda conn, k, u=1: ulozene):
            return tg_cesty.paticka(None)

    def test_01_slovenska_instalacia_bez_zmeny(self):
        self.assertEqual(self._paticka(db.TG_PATICKA, SK_INST), spravca.dopln(db.TG_PATICKA))          # pôvodné správanie
        self.assertIn("{spravcovi}", db.TG_PATICKA)
        self.assertNotIn("{spravcovi}", self._paticka(db.TG_PATICKA, SK_INST))

    def test_02_anglicka_instalacia_predvolena_veta(self):
        en = self._paticka(db.TG_PATICKA, {**EN_INST, "admin.name_nom": ""})
        self.assertFalse(DIA.search(en), en); self.assertNotIn("[", en.replace("ℹ️", "")); self.assertNotIn("{", en)
        self.assertIn("the administrator", en); self.assertNotIn("the the", en)
        s_menom = self._paticka(db.TG_PATICKA, {**EN_INST, "admin.name_nom": "Jana"})
        self.assertIn("to Jana ", s_menom)

    def test_03_vlastna_veta_instalacie_je_udaj(self):
        vlastna = "Toto je vlastná pätička {spravcovi}."
        self.assertEqual(self._paticka(vlastna, EN_INST), spravca.dopln(vlastna))
        self.assertEqual(self._paticka("", EN_INST), "")


class TAutor(unittest.TestCase):
    def test_01_meno_spravcu_ako_autor_zaznamu(self):
        with mock.patch.dict(db.APP_DEFAULTS, SK_INST):
            self.assertEqual(spravca.autor(), spravca.velke(spravca.NOM))                          # slovensky ako doteraz
        with mock.patch.dict(db.APP_DEFAULTS, {**EN_INST, "admin.name_nom": ""}):
            self.assertEqual(spravca.autor(), "The administrator")
        with mock.patch.dict(db.APP_DEFAULTS, {**EN_INST, "admin.name_nom": "Jana"}):
            self.assertEqual(spravca.autor(), "Jana")
        with mock.patch.dict(db.APP_DEFAULTS, {**EN_INST, "admin.name_nom": spravca.PREDVOLENE_NOM}):   # predvolená hodnota programu
            self.assertEqual(spravca.autor(), "The administrator")
            self.assertNotIn("správca", tg_cesty.Txi(db.TG_PATICKA, spravcovi=ao.meno_spravcu("DAT")))
            self.assertNotIn("správca", ao.pevny("system")); self.assertIn("the administrator", ao.pevny("system"))
        with mock.patch.dict(db.APP_DEFAULTS, {**SK_INST, "admin.name_nom": spravca.PREDVOLENE_NOM}):
            self.assertEqual(ao.meno_spravcu("DAT"), spravca.DAT)                                     # slovensky pád ako doteraz


class TProfilMd(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "i18n_krok9")
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        self.dir = os.path.join(self.tmp, "skeny")
        self.local = {"stroj.priecinok": self.dir, "stroj.jednotky": {"sluzba": "jadro-test.service", "casovace": [], "zaloha": ""}}

    def _uloz(self, jazyk):
        with i18n.v_jazyku(jazyk):
            return stroj_stav.uloz(sken(), stroj_stav.nastavenia(self.local), "casovac")

    def _citaj(self, meno):
        try:
            with open(os.path.join(self.dir, meno), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def test_01_slovensky_nezmeneny_profil_sa_neprepisuje(self):
        self._uloz("sk")
        md = self._citaj("PROFIL.md")
        self.assertTrue(md.startswith("# Profil stroja\n"), md[:40])
        with open(os.path.join(self.dir, "PROFIL.md"), "a", encoding="utf-8") as f:
            f.write("ZNACKA\n")                                               # súbor sa neprepíše → značka ostane
        self._uloz("sk")
        self.assertTrue(self._citaj("PROFIL.md").endswith("ZNACKA\n"))

    def test_02_profil_z_c1_sa_napise_znova_v_jazyku_instalacie(self):
        self._uloz("sk")                                                       # krok C1: jazyk inštalácie ešte nie je zapísaný
        udaje = {m: self._citaj(m) for m in ("profil.json", "posledny.json")}
        zmeny = self._citaj("profil-zmeny.jsonl")
        self._uloz("en")                                                       # ďalší sken po zápise jazyka
        md = self._citaj("PROFIL.md")
        self.assertEqual(md.splitlines()[0], self._nadpis("en")); self.assertNotEqual(self._nadpis("en"), "# Profil stroja")
        self.assertFalse(DIA.search(md.split("## ")[0]), md[:200])
        self.assertEqual(self._citaj("profil-zmeny.jsonl"), zmeny)              # profil sa nezmenil → žiadna udalosť
        self.assertEqual(json.loads(self._citaj("profil.json"))["profil"], json.loads(udaje["profil.json"])["profil"])   # údaje slovensky a rovnaké
        with open(os.path.join(self.dir, "PROFIL.md"), "a", encoding="utf-8") as f:
            f.write("ZNACKA\n")
        self._uloz("en")                                                       # už anglický → neprepisuje sa
        self.assertTrue(self._citaj("PROFIL.md").endswith("ZNACKA\n"))

    def _nadpis(self, jazyk):
        with i18n.v_jazyku(jazyk):
            return i18n.Tx("# Profil stroja")


class TOknoSprav(unittest.TestCase):
    """ui/msgwidget.js – funkcia tgTelo vystrihnutá zo zdroja a spustená v node so slovníkom ui_kostra (bez slovníka = slovenčina);
    náhrada Tx drží medzery na okrajoch ako vrstva ui/assets/i18n.js (slovník má text bez nich)."""
    ZAZNAM = ("📱 Telegram (prijatá) · 24. 11. 2026 10:00\nOd: Jana Vzorová\n\n🎤 [hlasová správa – prepis]\nDobrý deň, Od: zajtra.\n\n"
              "⚠️ nedoručené – kontakt robota zablokoval")
    ODOSLANA = "📱 Telegram (odoslaná) · 24. 11. 2026 10:01\nKomu: Jana Vzorová\n\n📎 [príloha: dokument – obsah]\n\n🚫 zrušené"

    def _spusti(self, slovnik):
        with open(os.path.join(BASE, "ui", "msgwidget.js"), encoding="utf-8") as f:
            src = f.read()
        m = re.search(r"\n  const tgTelo = .*?;\n(?=  const esc)", src, re.S)
        self.assertTrue(m, "tgTelo v ui/msgwidget.js nie je")
        skript = ("const SL = %s; const Tx = (t, h) => { const j = t.trim(), z = t.slice(0, t.indexOf(j)), k = t.slice(t.indexOf(j) + j.length); let x = (j in SL) ? z + SL[j] + k : t; if (h) x = x.replace(/\\$\\{([^{}]+)\\}/g, (m, k) => (k in h ? h[k] : m)); return x; };\n"
                  % json.dumps(slovnik, ensure_ascii=False)) + m.group(0) + "\nconsole.log(JSON.stringify([tgTelo(%s), tgTelo(%s)]));" % (
                      json.dumps(self.ZAZNAM, ensure_ascii=False), json.dumps(self.ODOSLANA, ensure_ascii=False))
        node = shutil.which("node")
        if not node:   # nález N3 skúšky 0.18.11: stroj bez programu node (napr. kontajner) test preskočí, nepadne
            self.skipTest("program node nie je nainštalovaný – okno správ (ui/msgwidget.js) sa bez neho nedá spustiť")
        r = subprocess.run([node, "-e", skript], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_01_slovencina_bez_zmeny(self):
        self.assertEqual(self._spusti({}), [self.ZAZNAM, self.ODOSLANA])

    def test_02_anglicky_popisy_a_znacky(self):
        with open(os.path.join(BASE, "src", "i18n", "en", "ui_kostra.json"), encoding="utf-8") as f:
            slovnik = json.load(f)["texty"]
        prijata, odoslana = self._spusti(slovnik)
        for sk in ("Telegram (prijatá)", "\nOd: ", "hlasová správa", "nedoručené"):
            self.assertNotIn(sk, prijata)
        for sk in ("Telegram (odoslaná)", "\nKomu: ", "príloha:", "zrušené"):
            self.assertNotIn(sk, odoslana)
        self.assertIn("Dobrý deň, Od: zajtra.", prijata)                         # text osoby (údaj) sa nemení
        self.assertIn("kontakt robota zablokoval", prijata)                      # dôvod prekladá služba (tg_cesty.telo_na_vypis), nie okno
        self.assertIn("Jana Vzorová", odoslana); self.assertIn("dokument", odoslana)

    def test_03_nahlad_vlakna_v_zozname(self):
        with open(os.path.join(BASE, "ui", "msgwidget.js"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("startsWith('📱') ? tgTelo(t.last_preview)", src)                # zoznam vlákien: náhľad Telegramu cez tú istú funkciu


if __name__ == "__main__":
    unittest.main()
