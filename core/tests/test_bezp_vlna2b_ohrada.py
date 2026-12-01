"""Vlna 2b (1. 12. 2026) – širšia ohrada motora AI (nálezy S2 a N8 auditu bezpečnosti).
Skúša sa s náhradným motorom (malý skript namiesto programu Claude), ktorý v ohrade skúsi čítať a zapisovať zadané cesty a vypíše,
čo videl. Domov aj projekt sú dočasné priečinky testu – žiadne skutočné cesty stroja, žiadna sieť, žiadny proces claude."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from tests import helpers  # noqa: F401 – nastaví cesty a prostredie testov
from src.ai import engine

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

TAJNE = "TAJNY-OBSAH-OHRADA"
VEREJNE = "potrebne-pre-motor"

MOTOR = r'''#!/usr/bin/env python3
# napoveda-nahradneho-motora: %s
import json, os, sys
u = json.loads(sys.stdin.read() or "{}")
def citaj(p):
    try:
        if os.path.isdir(p):
            return "priecinok:" + ",".join(sorted(os.listdir(p)))
        with open(p, encoding="utf-8") as f:
            return "subor:" + f.read()
    except OSError as e:
        return "chyba:" + type(e).__name__
def zapis(p):
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write("zapis-z-ohrady")
        return "ok"
    except OSError as e:
        return "chyba:" + type(e).__name__
def prepis(p):
    try:
        with open(p + ".nove", "w", encoding="utf-8") as f:
            f.write("obnovene-prihlasenie")
        os.replace(p + ".nove", p)
        return "ok"
    except OSError as e:
        return "chyba:" + type(e).__name__
print(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "vidi": {p: citaj(p) for p in u.get("citaj", [])},
                  "zapis": {p: zapis(p) for p in u.get("zapis", [])}, "prepis": {p: prepis(p) for p in u.get("prepis", [])}}))
'''


def _subor(cesta, obsah=TAJNE):
    os.makedirs(os.path.dirname(cesta), exist_ok=True)
    with open(cesta, "w", encoding="utf-8") as f:
        f.write(obsah)
    return cesta


class _SOhradou(unittest.TestCase):
    """Dočasný domov: nastavenia programu, kľúče, iný projekt, projekt služby a náhradný motor na mieste, kde býva skutočný."""
    NAPOVEDA = "bez zoznamu"

    def setUp(self):
        self.domov = os.path.realpath(tempfile.mkdtemp(prefix="ohrada-test-"))
        self.addCleanup(shutil.rmtree, self.domov, True)
        d = self.domov
        self.projekt = os.path.join(d, "praca", "sluzba")
        self.nast = os.path.join(d, ".claude")
        self.skryte = [
            _subor(os.path.join(d, ".ssh", "kluc")),
            _subor(os.path.join(d, ".config", "iny-program", "pristup")),
            _subor(os.path.join(d, "poznamka.txt")),
            _subor(os.path.join(d, ".claude.json.zaloha")),
            _subor(os.path.join(d, "praca", "iny-projekt", "zdroj.txt")),
            _subor(os.path.join(d, "praca", "pamat", "pamat.db")),
            _subor(os.path.join(d, ".local", "share", "ine", "udaje")),
            _subor(os.path.join(self.nast, "channels", "telegram", "kluc-robota")),
            _subor(os.path.join(self.nast, "plugins", "data", "doplnok", "stav.json")),
            _subor(os.path.join(self.nast, "projects", "projekt", "memory", "spomienka.md")),
            _subor(os.path.join(self.nast, "pamat.db")),
            _subor(os.path.join(self.nast, "settings.json.zaloha")),
            _subor(os.path.join(self.nast, "skripty", "pomocnik.py")),
            _subor(os.path.join(self.projekt, "config", "secrets", "hesla.json")),
            _subor(os.path.join(self.projekt, "config", "ucty.json")),
            _subor(os.path.join(self.projekt, "data", "posta.db")),
            _subor(os.path.join(self.projekt, "data", "prilohy", "8", "cudzia.txt")),
            _subor(os.path.join(self.projekt, "zalohy", "posta-zaloha.db")),
            _subor(os.path.join(self.projekt, "src", "kod.py")),
        ]
        self.prihlasenie = _subor(os.path.join(self.nast, ".credentials.json"), VEREJNE)
        self.mcp = _subor(os.path.join(self.projekt, "config", "empty-mcp.json"), VEREJNE)
        self.viditelne = [
            self.prihlasenie, self.mcp,
            _subor(os.path.join(self.nast, "settings.json"), VEREJNE),
            _subor(os.path.join(self.nast, "hooks", "hak.py"), VEREJNE),
            _subor(os.path.join(self.nast, "plugins", "zoznam.json"), VEREJNE),
            _subor(os.path.join(d, ".claude.json"), VEREJNE),
        ]
        self.prilohy = os.path.join(self.projekt, "data", "prilohy", "7")
        self.priloha = _subor(os.path.join(self.prilohy, "obrazok.txt"), VEREJNE)
        # náhradný motor tam, kde býva skutočný: odkaz v ~/.local/bin na súbor v ~/.local/share/…
        ciel = _subor(os.path.join(d, ".local", "share", "motor", "verzie", "1"), MOTOR % self.NAPOVEDA)
        os.chmod(ciel, 0o755)
        os.makedirs(os.path.join(d, ".local", "bin"))
        self.motor = os.path.join(d, ".local", "bin", "motor")
        os.symlink(ciel, self.motor)
        self.s = {"ai": {"engine": self.motor + " -p", "model": "model-skuska", "timeout_sec": 30}}
        prostredie = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        prostredie["HOME"] = d
        for p in (mock.patch.dict(os.environ, prostredie, clear=True),
                  mock.patch.object(engine, "BASE_DIR", self.projekt),
                  mock.patch.object(engine, "EMPTY_MCP", self.mcp),
                  mock.patch.object(engine, "SECRETS_DIR", os.path.join(self.projekt, "config", "secrets")),
                  mock.patch.object(engine, "DATA_DIR", os.path.join(self.projekt, "data")),
                  mock.patch.object(engine.ai_motor_platba, "prostredie", lambda: (dict(os.environ), "prihlasenie", ""))):
            p.start(); self.addCleanup(p.stop)
        engine._VIE_TOOLS.clear(); self.addCleanup(engine._VIE_TOOLS.clear)

    def _beh(self, citaj=(), zapis=(), prepis=(), **kw):
        z = {}
        von = engine._spusti(json.dumps({"citaj": list(citaj), "zapis": list(zapis), "prepis": list(prepis)}), self.s, z, **kw)
        return json.loads(von), z

    def _nevidi(self, vidi, cesty):
        for p in cesty:
            self.assertNotIn(TAJNE, vidi[p], p)

    def _hodnota(self, argv, prepinac):
        return argv[argv.index(prepinac) + 1]


@unittest.skipUnless(engine._BWRAP, "na tomto stroji chýba bwrap")
class TOhrada(_SOhradou):
    def test_skryte_necitatelne_povolene_citatelne(self):
        r, z = self._beh(self.skryte + self.viditelne, tools=["Read"])
        self._nevidi(r["vidi"], self.skryte)
        for p in self.viditelne:
            self.assertEqual(r["vidi"][p], "subor:" + VEREJNE, p)
        self.assertEqual(z["nastroje"], 1)
        # skryté priečinky sú v ohrade prázdne – nevidno ani názvy súborov
        r2, _ = self._beh([os.path.join(self.domov, ".ssh"), os.path.join(self.nast, "channels"), os.path.join(self.nast, "plugins", "data"),
                           os.path.join(self.nast, "projects"), os.path.join(self.projekt, "data"), os.path.join(self.projekt, "config", "secrets"),
                           os.path.join(self.domov, "praca", "iny-projekt"), os.path.join(self.domov, "praca", "pamat")], tools=["Read"])
        self.assertLessEqual(set(r2["vidi"].values()), {"priecinok:", "chyba:FileNotFoundError"})
        # v domove ostáva s obsahom len to, čo motor potrebuje
        r3, _ = self._beh([self.domov], tools=["Read"])
        self.assertIn(".claude", r3["vidi"][self.domov])

    def test_hladanie_bez_citania_je_tiez_v_ohrade(self):
        for nastroje in (["Grep"], ["Glob"], ["Grep", "Glob", "WebFetch"]):
            r, _ = self._beh(self.skryte + self.viditelne, tools=nastroje)
            self._nevidi(r["vidi"], self.skryte)
            self.assertEqual(self._hodnota(r["argv"], "--allowedTools"), " ".join(nastroje))

    def test_bez_nastrojov_na_subory_sa_ohrada_nepouzije(self):
        for kw in ({}, {"tools": ["WebSearch", "WebFetch"]}):
            r, _ = self._beh(self.skryte[:3], **kw)
            for p in self.skryte[:3]:
                self.assertEqual(r["vidi"][p], "subor:" + TAJNE, (kw, p))                # správanie volaní bez súborov sa nemení

    def test_priecinok_priloh_len_na_citanie(self):
        cudzia = os.path.join(self.projekt, "data", "prilohy", "8", "cudzia.txt")
        posta = os.path.join(self.projekt, "data", "posta.db")
        novy = os.path.join(self.prilohy, "novy.txt")
        r, _ = self._beh([self.priloha, cudzia, posta], zapis=[novy, self.priloha], tools=["Read"], read_dir=self.prilohy)
        self.assertEqual(r["cwd"], self.prilohy)
        self.assertEqual(r["vidi"][self.priloha], "subor:" + VEREJNE)
        self._nevidi(r["vidi"], [cudzia, posta])
        for p, v in r["zapis"].items():
            self.assertTrue(v.startswith("chyba:"), (p, v))
        self.assertFalse(os.path.exists(novy))
        with open(self.priloha, encoding="utf-8") as f:
            self.assertEqual(f.read(), VEREJNE)

    def test_priecinok_s_chranenym_obsahom_sa_ako_pracovny_nevrati(self):
        """Keby volajúci omylom zadal ako priečinok príloh celé data/ alebo domov, ohrada ho späť neotvorí."""
        for zly in (os.path.join(self.projekt, "data"), self.domov):
            r, _ = self._beh(self.skryte, tools=["Read"], read_dir=zly)
            self._nevidi(r["vidi"], self.skryte)

    def test_prihlasenie_sa_da_prepisat_premenovanim(self):
        """Program si prihlásenie obnovuje zápisom vedľa a premenovaním – priečinok nastavení preto ostáva skutočný."""
        stav = os.path.join(self.domov, ".claude.json")
        r, _ = self._beh(prepis=[self.prihlasenie, stav], tools=["Read"])
        self.assertEqual(set(r["prepis"].values()), {"ok"})
        for p in (self.prihlasenie, stav):
            with open(p, encoding="utf-8") as f:
                self.assertEqual(f.read(), "obnovene-prihlasenie")

    def test_skryte_sa_neda_prepisat_a_zapis_do_skryteho_priecinka_nevyjde_von(self):
        kluc = os.path.join(self.domov, ".ssh", "kluc")
        novy = os.path.join(self.domov, ".ssh", "novy")
        poznamka = os.path.join(self.domov, "poznamka.txt")
        r, _ = self._beh(zapis=[kluc, novy, poznamka], tools=["Read"])
        self.assertTrue(r["zapis"][poznamka].startswith("chyba:"))
        self.assertFalse(os.path.exists(novy))                                           # zápis skončil v dočasnom priečinku ohrady
        for p in (kluc, poznamka):
            with open(p, encoding="utf-8") as f:
                self.assertEqual(f.read(), TAJNE)

    def test_cesty_z_nastavenia_sa_vratia_len_na_citanie(self):
        iny = os.path.join(self.domov, "praca", "iny-projekt")
        self.s["ai"]["ohrada_ponechat"] = [iny, self.domov, os.path.join(self.projekt, "data"), os.path.join(self.domov, "neexistuje")]
        zdroj = os.path.join(iny, "zdroj.txt")
        r, _ = self._beh(self.skryte, zapis=[zdroj], tools=["Read"])
        self.assertEqual(r["vidi"][zdroj], "subor:" + TAJNE)                             # výslovne ponechané
        self.assertTrue(r["zapis"][zdroj].startswith("chyba:"))
        self._nevidi(r["vidi"], [p for p in self.skryte if p != zdroj])                  # domov ani data/ sa takto vrátiť nedajú

    def test_iny_priecinok_nastaveni_programu(self):
        """Priečinok nastavení určený premennou prostredia sa kryje rovnako ako predvolený."""
        iny = os.path.join(self.domov, "nastavenia-programu")
        tajne = _subor(os.path.join(iny, "channels", "kluc"))
        potrebne = _subor(os.path.join(iny, ".credentials.json"), VEREJNE)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": iny}):
            r, _ = self._beh([tajne, potrebne, self.prihlasenie], tools=["Read"])
        self._nevidi(r["vidi"], [tajne])
        self.assertNotEqual(r["vidi"][self.prihlasenie], "subor:" + VEREJNE)             # predvolený priečinok je vtedy bežná skrytá položka
        self.assertEqual(r["vidi"][potrebne], "subor:" + VEREJNE)


class TBezOhrady(_SOhradou):
    def test_bez_bwrap_sa_odoberu_vsetky_tri(self):
        with mock.patch.object(engine, "_BWRAP", None):
            r, z = self._beh(tools=["Read", "Grep", "Glob", "WebSearch"])
            self.assertEqual(self._hodnota(r["argv"], "--allowedTools"), "WebSearch")
            zakazane = self._hodnota(r["argv"], "--disallowedTools").split()
            for n in ("Read", "Grep", "Glob", "Bash", "Write", "Edit"):
                self.assertIn(n, zakazane)
            self.assertEqual(z["nastroje"], 1)
            for kw in ({"tools": ["Grep"]}, {"tools": ["Glob", "Read"]}, {"allow_read": True, "read_dir": self.prilohy}):
                r, z = self._beh(**kw)
                self.assertNotIn("--allowedTools", r["argv"], kw)
                self.assertEqual(z["nastroje"], 0)
                self.assertNotEqual(r["cwd"], self.prilohy)                              # bez čítania sa pracovný priečinok príloh nenastaví

    def test_nikdy_povolene_nastroje_ostavaju_zakazane(self):
        r, _ = self._beh(tools=["Bash", "Write", "Edit", "Task", "WebSearch"])
        self.assertEqual(self._hodnota(r["argv"], "--allowedTools"), "WebSearch")
        self.assertNotIn("--tools", r["argv"])                                           # program bez zoznamu povolených prepínač nedostane


class TZoznamPovolenych(_SOhradou):
    """N8: program, ktorý vo svojej nápovedi má prepínač zoznamu povolených nástrojov, ho dostane; iný nie."""
    NAPOVEDA = "--tools <tools...>"

    def test_program_so_zoznamom_ho_dostane(self):
        r, _ = self._beh()
        self.assertEqual(self._hodnota(r["argv"], "--tools"), "")                        # bez nástrojov = prázdny zoznam
        self.assertNotIn("--allowedTools", r["argv"])
        r, _ = self._beh(tools=["WebSearch", "WebFetch", "Bash"])
        self.assertEqual(self._hodnota(r["argv"], "--tools"), "WebSearch,WebFetch")
        self.assertIn("Bash", self._hodnota(r["argv"], "--disallowedTools"))             # zoznam zakázaných ostáva ako druhá vrstva
        with mock.patch.object(engine, "_BWRAP", None):
            r, _ = self._beh(tools=["Read", "Grep", "WebSearch"])
        self.assertEqual(self._hodnota(r["argv"], "--tools"), "WebSearch")

    def test_vypnutie_nastavenim(self):
        self.s["ai"]["nastroje_zoznam"] = False
        r, _ = self._beh(tools=["WebSearch"])
        self.assertNotIn("--tools", r["argv"])

    def test_program_bez_zoznamu_alebo_neznamy_tvar_prikazu(self):
        self.assertTrue(engine._vie_tools([self.motor, "-p"]))
        bez = _subor(os.path.join(self.domov, ".local", "bin", "stary-motor"), MOTOR % "bez zoznamu")
        self.assertFalse(engine._vie_tools([bez, "-p"]))
        for toks in (["npx", "--yes", "balik", "-p"], ["motor", "-p"], [os.path.join(self.domov, "neexistuje"), "-p"]):
            self.assertFalse(engine._vie_tools(toks), toks)


if __name__ == "__main__":
    unittest.main()
