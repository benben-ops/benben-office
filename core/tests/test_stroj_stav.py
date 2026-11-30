"""Hardvér a systém – prahy, vyhodnotenie, verdikt, zápis súborov, čistenie histórie, čítanie pre obrazovku a spúšťač z príkazového riadka
(src/modules/stroj_stav.py, scripts/stroj_sken.py). Vstupom sú vymyslené skeny – skutočný stroj sa nečíta, nič sa nespúšťa."""
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import time
import unittest

from tests import helpers
from src.modules import stroj_sken, stroj_stav

GB = 1024 ** 3
T0 = 1800000 * 1000          # vymyslený čas skenu (sekundy)
PRAHY = {k: list(v[1]) for k, v in stroj_stav.PRAHY.items()}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def citaj(cesta):
    with open(cesta, encoding="utf-8") as f:
        return f.read()


def zapis(cesta, text):
    with open(cesta, "w", encoding="utf-8") as f:
        f.write(text)


def jednotka(nazov, **k):
    j = {"nazov": nazov, "platny": True, "zistene": True, "existuje": True, "aktivna": "active", "zapnuta": "enabled", "vysledok": "success", "dalsi_beh": None, "posledny_beh": None}
    if nazov.endswith(".timer"):
        j["posledny_vysledok"] = "success"
    j.update(k)
    return j


def sken():
    """Vymyslený sken, v ktorom je všetko v poriadku."""
    return {"schema": 1, "cas_ts": T0, "cas": "2027-01-15 08:00:00", "trvanie_s": 0.5, "prikazov": 12, "nezistene": {}, "bez_prav": list(stroj_sken.BEZ_PRAV),
            "identita": {"nazov_stroja": "stroj-test", "ucet": "tester", "pasmo": "Europe/Testovo", "vyrobca": "Vyrobca", "model": "Model X", "typ": "stolný počítač", "prostredie": "fyzicky", "prostredie_detail": ""},
            "hardver": {"procesor": "Skusobny Procesor", "jadra": 4, "jadra_dostupne": 4, "architektura": "x86_64", "pamat_kb": 16 * 1024 * 1024, "swap_kb": 0, "pamat_limit_kb": None,
                        "disky": [{"nazov": "sda", "velkost": 500 * GB, "druh": "SSD", "model": "Disk 1"}], "teplota_c": 40.0},
            "system": {"distribucia": "Ubuntu 24.04 LTS", "id": "ubuntu", "verzia": "24.04", "jadro": "6.8.0-test", "beh_s": 3 * 86400, "sluzby_uctu": True, "zotrvanie": True, "restart_caka": False},
            "ulozisko": {"body": [{"ucely": ["koreň systému", "priečinok inštalácie"], "cesta": "/", "velkost": 100 * GB, "obsadene": 50 * GB, "volne": 50 * GB, "percent": 50.0, "inody_volne_pct": 80.0}],
                         "velkosti": {"databaza": 10 * 1024 * 1024, "prilohy": 0, "zalohy": 5 * 1024 * 1024, "logy": 1000}},
            "pamat": {"spolu_kb": 16 * 1024 * 1024, "dostupna_kb": 8 * 1024 * 1024, "dostupna_pct": 50.0, "swap_pouzite_pct": None, "zataz": [0.5, 0.5, 0.5], "zataz15_na_jadro": 0.12},
            "siet": {"port": 8123, "rozsah": "len tento počítač", "pocuva": True},
            "programy": {**{n: {"pritomny": True, "cesta": "/usr/bin/" + n, "verzia": n + " 1.0"} for n in ("git", "tmux", "unzip", "bun", "systemd")},
                         "python3": {"pritomny": True, "cesta": "/usr/bin/python3", "verzia": "3.12.1", "sqlite": "3.45.0"}, "claude": {"pritomny": True, "cesta": "/usr/bin/claude", "verzia": None}},
            "jednotky": {"sluzba": jednotka("jadro-test.service"), "casovace": [jednotka("zaloha-test.timer"), jednotka("cistenie-test.timer")], "zaloha": "zaloha-test.timer", "zlyhane": []},
            "zalohy": {"posledna_ts": T0 - 3600, "posledna_velkost": 5 * 1024 * 1024, "pocet": 7},
            "verzia": {"produkt": "9.9.9", "zmena": "abc1234"}}


def riadok(vyh, nazov):
    return next(r for r in vyh["riadky"] if r["nazov"].startswith(nazov))


def stav_po(zmena, nazov):
    s = sken()
    zmena(s)
    return riadok(stroj_stav.vyhodnot(s, PRAHY), nazov)["stav"]


class TStrojStav(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "stroj_stav")
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        self.dir = os.path.join(self.tmp, "skeny-stroja")
        self.nast = stroj_stav.nastavenia({"stroj.priecinok": self.dir})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ── prahy ──
    def test_01_prahy_na_hraniciach(self):
        def disk(pct=50.0, volne=50.0, inody=80.0):
            def z(s):
                s["ulozisko"]["body"][0].update(percent=pct, volne=int(volne * GB), inody_volne_pct=inody)
            return z
        for pct, cakane in ((84.9, "ok"), (85, "pozor"), (94.9, "pozor"), (95, "zle")):
            self.assertEqual(stav_po(disk(pct=pct), "Disk:"), cakane, pct)
        for volne, cakane in ((5, "ok"), (4.99, "pozor"), (1, "pozor"), (0.99, "zle")):
            self.assertEqual(stav_po(disk(volne=volne), "Disk:"), cakane, volne)
        self.assertEqual(stav_po(disk(pct=50, volne=0.5), "Disk:"), "zle")                         # horší z dvoch údajov vyhráva
        for inody, cakane in ((10, "ok"), (9.9, "pozor"), (3, "pozor"), (2.9, "zle")):
            self.assertEqual(stav_po(disk(inody=inody), "Miesta na súbory"), cakane, inody)
        for pct, cakane in ((15, "ok"), (14.9, "pozor"), (5, "pozor"), (4.9, "zle")):
            self.assertEqual(stav_po(lambda s: s["pamat"].update(dostupna_pct=pct), "Dostupná pamäť"), cakane, pct)
        for z, cakane in ((1.5, "ok"), (1.51, "pozor"), (3, "pozor"), (3.01, "zle")):
            self.assertEqual(stav_po(lambda s: s["pamat"].update(zataz15_na_jadro=z), "Zaťaženie"), cakane, z)
        for hodin, cakane in ((26, "ok"), (26.1, "pozor"), (50, "pozor"), (50.1, "zle")):
            self.assertEqual(stav_po(lambda s: s["zalohy"].update(posledna_ts=T0 - int(hodin * 3600)), "Posledná záloha"), cakane, hodin)
        self.assertEqual(stav_po(lambda s: s["zalohy"].update(posledna_ts=None, pocet=0), "Posledná záloha"), "pozor")   # ešte nikdy nebežala
        self.assertEqual((stroj_stav.stupen(85, [85, 95], ">="), stroj_stav.stupen(3, [1.5, 3], ">"), stroj_stav.stupen(5, [5, 1], "<")), ("pozor", "pozor", "ok"))

    def test_02_jednotky_programy_a_celkovy_stav(self):
        v = stroj_stav.vyhodnot(sken(), PRAHY)
        self.assertEqual(v["stav"], "ok")
        self.assertEqual(v["veta"], "Všetko, čo sa dá skontrolovať, je v poriadku.")
        self.assertEqual(sorted({r["skupina"] for r in v["riadky"]}), sorted(["Stroj", "Úložisko", "Pamäť a zaťaženie", "Programy", "Služby a časovače", "Zálohy", "Verzia produktu"]))
        self.assertTrue(all(r["veta"].strip() and r["hodnota"] != "" for r in v["riadky"]))               # pri každom stave veta, čo znamená
        self.assertEqual(stav_po(lambda s: s["jednotky"]["sluzba"].update(aktivna="inactive"), "Služba jadra"), "zle")
        self.assertEqual(stav_po(lambda s: s["jednotky"]["sluzba"].update(aktivna="failed"), "Služba jadra"), "zle")
        self.assertEqual(stav_po(lambda s: s["jednotky"]["sluzba"].update(existuje=False), "Služba jadra"), "neviem")   # zlý názov v nastavení nie je „nebeží“
        self.assertEqual(stav_po(lambda s: s["jednotky"]["casovace"][1].update(zapnuta="disabled"), "Časovač cistenie"), "pozor")
        self.assertEqual(stav_po(lambda s: s["jednotky"]["casovace"][0].update(aktivna="inactive"), "Časovač zálohy"), "pozor")
        self.assertEqual(stav_po(lambda s: s["jednotky"]["casovace"][0].update(posledny_vysledok="exit-code"), "Časovač zaloha"), "pozor")
        self.assertEqual(stav_po(lambda s: s["system"].update(zotrvanie=False), "Zotrvanie"), "pozor")
        self.assertEqual(stav_po(lambda s: s["system"].update(sluzby_uctu=False), "Služby účtu"), "pozor")
        self.assertEqual(stav_po(lambda s: s["jednotky"].update(zlyhane=["ina.service"]), "Ostatné zlyhané"), "pozor")
        self.assertEqual(stav_po(lambda s: s["siet"].update(pocuva=False), "Port služby"), "pozor")
        for program, cakane in (("tmux", "pozor"), ("unzip", "pozor"), ("bun", "pozor"), ("git", "zle"), ("python3", "zle")):
            self.assertEqual(stav_po(lambda s: s["programy"].update({program: {"pritomny": False}}), program), cakane, program)
        self.assertEqual(stav_po(lambda s: s["programy"].update(claude={"pritomny": False}), "Claude"), "info")
        s = sken(); s["jednotky"]["sluzba"]["aktivna"] = "failed"; s["system"]["zotrvanie"] = False
        v = stroj_stav.vyhodnot(s, PRAHY)
        self.assertEqual(v["stav"], "zle")
        self.assertIn("Treba zasiahnuť: Služba jadra jadro-test.service", v["veta"]); self.assertIn("Zotrvanie účtu po reštarte", v["veta"])
        s = sken(); s["ulozisko"]["body"][0].update(sietovy=True)
        self.assertEqual(riadok(stroj_stav.vyhodnot(s, PRAHY), "Disk:")["hodnota"], "sieťový disk – nesleduje sa")

    def test_03_neda_sa_zistit_nikdy_nie_je_zelene(self):
        s = sken()
        s["identita"] = {k: None for k in s["identita"]}; s["hardver"] = {k: None for k in s["hardver"]}; s["system"] = {k: None for k in s["system"]}
        s["ulozisko"] = {"body": [{"ucely": ["koreň systému"], "cesta": "/", "chyba": True}], "velkosti": {k: None for k in ("databaza", "prilohy", "zalohy", "logy")}}
        s["pamat"] = {"dostupna_pct": None, "dostupna_kb": None, "swap_pouzite_pct": None, "zataz": None, "zataz15_na_jadro": None}
        s["siet"] = {"port": None, "pocuva": None, "rozsah": None}
        s["jednotky"] = {"sluzba": {"nazov": "jadro-test.service", "platny": True, "zistene": False}, "casovace": [], "zaloha": "", "zlyhane": None}
        s["zalohy"] = {"posledna_ts": None, "pocet": None}; s["verzia"] = {"produkt": None, "zmena": None}
        s["programy"] = {}
        s["nezistene"] = {"pamat.dostupna": "dostupná pamäť sa nedala prečítať"}
        v = stroj_stav.vyhodnot(s, PRAHY)
        for r in v["riadky"]:
            if r["skupina"] != "Programy":
                self.assertIn(r["stav"], ("neviem",), r)                                                    # ani jeden nezistený údaj nie je zelený
                self.assertTrue(r["veta"].strip())
        self.assertEqual(riadok(v, "Dostupná pamäť")["veta"], "Dostupná pamäť sa nedala prečítať.")
        self.assertEqual(riadok(v, "Dostupná pamäť")["hodnota"], "nedá sa zistiť")
        s["programy"] = sken()["programy"]
        v = stroj_stav.vyhodnot(s, PRAHY)
        self.assertEqual(v["stav"], "ok")                                                                   # sivé celkový stav nezhoršujú…
        self.assertRegex(v["veta"], r"Údajov, ktoré sa nedajú zistiť: \d+\.")                                # …ale veta ich pravdivo spomenie
        iba = {"riadky": [{"nazov": "x", "stav": "neviem"}]}
        self.assertIn("nedá vyhodnotiť", stroj_stav.veta_stavu("neviem", iba["riadky"]))

    def test_04_nastavenia_prahov_a_jednotiek(self):
        n = stroj_stav.nastavenia({})
        self.assertEqual((n["priecinok"], n["historia_dni"], n["chyby"], n["prahy"]), ("", 90, [], PRAHY))
        self.assertEqual(n["jednotky"]["zaloha"], stroj_stav.JEDNOTKY["zaloha"])
        self.assertEqual((n["prahy"]["disk_pct"], n["prahy"]["disk_volne_gb"], n["prahy"]["inody_volne_pct"], n["prahy"]["pamat_dostupna_pct"], n["prahy"]["zataz15_na_jadro"],
                          n["prahy"]["zaloha_h"], n["prahy"]["sken_h"]), ([85, 95], [5, 1], [10, 3], [15, 5], [1.5, 3], [26, 50], [26, 72]))      # prahy z plánu
        n = stroj_stav.nastavenia({"stroj.priecinok": self.dir, "stroj.historia_dni": 30, "stroj.prahy": {"disk_pct": [70, 90], "_popis": "x"},
                                   "stroj.jednotky": {"sluzba": "moja.service", "casovace": ["a.timer"], "zaloha": "a.timer"}})
        self.assertEqual((n["priecinok"], n["historia_dni"], n["prahy"]["disk_pct"], n["prahy"]["zaloha_h"], n["chyby"]), (self.dir, 30, [70, 90], [26, 50], []))
        self.assertEqual(n["jednotky"], {"sluzba": "moja.service", "casovace": ["a.timer"], "zaloha": "a.timer"})
        s = sken(); s["ulozisko"]["body"][0]["percent"] = 75.0
        self.assertEqual(riadok(stroj_stav.vyhodnot(s, n["prahy"]), "Disk:")["stav"], "pozor")                # vlastný prah platí
        zle = stroj_stav.nastavenia({"stroj.priecinok": "relativna/cesta", "stroj.historia_dni": "veľa",
                                     "stroj.prahy": {"disk_pct": [95, 85], "disk_volne_gb": [1, 5], "pamat_dostupna_pct": [150, 5], "zaloha_h": "26", "sken_h": [1], "neznamy": [1, 2], "zataz15_na_jadro": [True, 3]},
                                     "stroj.jednotky": {"sluzba": "zla sluzba.service", "casovace": ["ok.timer", "x;y.timer"], "zaloha": "ok.timer"}})
        self.assertEqual((zle["priecinok"], zle["historia_dni"], zle["prahy"]), ("", 90, PRAHY))               # neplatné hodnoty sa nepoužijú…
        self.assertEqual(len(zle["chyby"]), 11)                                                              # …a každá je viditeľná chyba
        self.assertTrue(any("neznámy prah" in c for c in zle["chyby"]) and any("celá cesta" in c for c in zle["chyby"]))
        self.assertEqual(stroj_stav.nastavenia({"stroj.prahy": [1], "stroj.jednotky": "x"})["chyby"].__len__(), 2)
        self.assertEqual(stroj_stav.nastavenia({"stroj.jednotky": {"sluzba": "a.service", "casovace": "b.timer"}})["jednotky"]["casovace"], [])
        zdroj = citaj(os.path.join(ROOT, "src", "modules", "stroj_stav.py")) + citaj(os.path.join(ROOT, "src", "modules", "stroj_sken.py"))
        self.assertNotIn("import db", zdroj); self.assertNotIn("sqlite3.connect", zdroj)                     # prahy sa čítajú len zo súboru nastavení, nie z databázy

    # ── súbory ──
    def prava(self, cesta):
        return stat.S_IMODE(os.stat(cesta).st_mode)

    def test_05_zapis_prava_a_druhy_beh_v_ten_isty_den(self):
        r = stroj_stav.uloz(sken(), self.nast, "casovac")
        self.assertEqual((r["ok"], r["stav"], r["profil"], r["zmazane"]), (True, "ok", "vytvoreny", 0))
        den = "sken-%s.json" % time.strftime("%Y-%m-%d", time.localtime(T0))
        self.assertEqual(sorted(os.listdir(self.dir)), ["PROFIL.md", "posledny.json", "profil-zmeny.jsonl", "profil.json", "sken.log", "skeny"])
        self.assertEqual(os.listdir(os.path.join(self.dir, "skeny")), [den])
        self.assertEqual((self.prava(self.dir), self.prava(os.path.join(self.dir, "skeny"))), (0o700, 0o700))
        for m in ("PROFIL.md", "posledny.json", "profil-zmeny.jsonl", "profil.json", "sken.log", os.path.join("skeny", den)):
            self.assertEqual(self.prava(os.path.join(self.dir, m)), 0o600, m)
        p = json.loads(citaj(os.path.join(self.dir, "posledny.json")))
        self.assertEqual((p["zdroj"], p["vyhodnotenie"]["stav"], p["prahy"], p["verdikt"]["kod"]), ("casovac", "ok", PRAHY, "podporovane"))
        md = citaj(os.path.join(self.dir, "PROFIL.md"))
        for text in ("# Profil stroja", "Podporované", "stroj-test", "Skusobny Procesor", "Ubuntu 24.04 LTS", "claude: verzia nezistená bez spustenia", "Bez práv správcu systému"):
            self.assertIn(text, md)
        s = sken(); s["cas_ts"] += 3600; s["cas"] = "2027-01-15 09:00:00"; s["pamat"]["dostupna_pct"] = 3.0; s["hardver"]["teplota_c"] = 70.0; s["system"]["beh_s"] += 3600
        r = stroj_stav.uloz(s, self.nast, "tlacidlo")
        self.assertEqual((r["stav"], r["profil"]), ("zle", "bez-zmeny"))                                     # miesto, pamäť, teplota a doba behu do profilu nepatria
        self.assertEqual(len(os.listdir(os.path.join(self.dir, "skeny"))), 1)                                # druhý beh dňa súbor nepridá, prepíše ho
        self.assertEqual(json.loads(citaj(os.path.join(self.dir, "skeny", den)))["zdroj"], "tlacidlo")
        log = citaj(os.path.join(self.dir, "sken.log")).splitlines()
        self.assertEqual(len(log), 2)
        self.assertRegex(log[1], r"^2027-01-15 09:00:00 zdroj=tlacidlo stav=zle trvanie=0\.5s prikazov=12 nezistene=0 profil=bez-zmeny zmazane=0$")
        self.assertNotIn("stroj-test", "".join(log))                                                         # log nenesie údaje stroja
        self.assertFalse([m for m in os.listdir(self.dir) if ".tmp" in m])                                   # dočasné súbory po zápise neostávajú
        self.assertEqual(stroj_stav.uloz(sken(), stroj_stav.nastavenia({})), {"ok": False, "error": "sken nie je nastavený (chýba stroj.priecinok)"})

    def test_06_profil_a_zaznam_zmien(self):
        stroj_stav.uloz(sken(), self.nast)
        s = sken(); s["system"]["jadro"] = "6.9.0-test"; s["hardver"]["pamat_kb"] = 32 * 1024 * 1024
        self.assertEqual(stroj_stav.uloz(s, self.nast)["profil"], "zmeneny")
        zmeny = [json.loads(x) for x in citaj(os.path.join(self.dir, "profil-zmeny.jsonl")).splitlines()]
        self.assertEqual([z["udalost"] for z in zmeny], ["profil vytvorený", "profil zmenený"])
        self.assertEqual(zmeny[1]["zmeny"], [{"co": "hardver.pamat_kb", "z": 16 * 1024 * 1024, "na": 32 * 1024 * 1024}, {"co": "system.jadro", "z": "6.8.0-test", "na": "6.9.0-test"}])
        self.assertEqual(json.loads(citaj(os.path.join(self.dir, "profil.json")))["profil"]["system"]["jadro"], "6.9.0-test")
        self.assertIn("6.9.0-test", citaj(os.path.join(self.dir, "PROFIL.md")))
        with open(os.path.join(self.dir, "profil-zmeny.jsonl"), "w", encoding="utf-8") as f:
            f.write("".join('{"cas": "%d"}\n' % i for i in range(205)))
        s["system"]["jadro"] = "7.0.0-test"
        stroj_stav.uloz(s, self.nast)
        riadky = citaj(os.path.join(self.dir, "profil-zmeny.jsonl")).splitlines()
        self.assertEqual((len(riadky), json.loads(riadky[0])["cas"], json.loads(riadky[-1])["udalost"]), (200, "6", "profil zmenený"))   # najviac 200 riadkov, najstaršie vypadnú
        os.unlink(os.path.join(self.dir, "PROFIL.md"))
        self.assertEqual(stroj_stav.uloz(s, self.nast)["profil"], "bez-zmeny")
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "PROFIL.md")))                                 # chýbajúci čitateľný profil sa doplní

    def test_07_cistenie_historie_90_dni_a_rotacia_logu(self):
        skeny = os.path.join(self.dir, "skeny")
        os.makedirs(skeny)

        def den(pred):
            return "sken-%s.json" % time.strftime("%Y-%m-%d", time.localtime(T0 - pred * 86400))
        for pred in (1, 89, 90, 91, 200):
            zapis(os.path.join(skeny, den(pred)), "{}")
        for cudzi in ("poznamka.txt", "sken-zly-datum.json", "sken-2020-01-01.json.bak"):
            zapis(os.path.join(skeny, cudzi), "x")
        with open(os.path.join(self.dir, "sken.log"), "w") as f:
            f.write("x" * (stroj_stav.LOG_MAX + 10))
        zapis(os.path.join(self.dir, "sken.log.1"), "stary")
        r = stroj_stav.uloz(sken(), self.nast)
        self.assertEqual(r["zmazane"], 2)                                                                    # 91 a 200 dní
        self.assertEqual(sorted(os.listdir(skeny)), sorted([den(0), den(1), den(89), den(90), "poznamka.txt", "sken-zly-datum.json", "sken-2020-01-01.json.bak"]))
        self.assertEqual(citaj(os.path.join(self.dir, "sken.log.2")), "stary")                         # rotácia: log → .1 → .2
        self.assertEqual(os.path.getsize(os.path.join(self.dir, "sken.log.1")), stroj_stav.LOG_MAX + 10)
        self.assertEqual(len(citaj(os.path.join(self.dir, "sken.log")).splitlines()), 1)
        self.assertEqual(stroj_stav.vycisti(self.dir, 30, T0), 2)                                            # kratšia história z nastavenia: 89 a 90 dní
        self.assertEqual(stroj_stav.vycisti(os.path.join(self.tmp, "nie-je"), 90, T0), 0)

    # ── čítanie pre obrazovku ──
    def test_08_prehlad_nenastaveny_bez_skenu_a_vek(self):
        d = stroj_stav.prehlad({})
        self.assertEqual((d["ok"], d["nastavene"], d["sken"], d["celkovo"]["stav"]), (True, False, None, "neviem"))
        self.assertIn("nie je nastavený", d["celkovo"]["veta"]); self.assertIn("stroj.priecinok", d["ako_zapnut"])
        self.assertFalse(os.path.exists(self.dir))                                                           # čítanie nič nezakladá
        local = {"stroj.priecinok": self.dir}
        d = stroj_stav.prehlad(local)
        self.assertEqual((d["nastavene"], d["sken"], d["celkovo"]["stav"]), (True, None, "neviem"))
        self.assertIn("ešte ani raz neprebehol", d["celkovo"]["veta"]); self.assertIn("Skenovať teraz", d["ako_zapnut"])
        stroj_stav.uloz(sken(), self.nast, "casovac")
        d = stroj_stav.prehlad(local, T0 + 600)
        self.assertEqual((d["celkovo"]["stav"], d["vek"]["stav"], d["sken"]["zdroj"], d["profil"]["identita"]["nazov_stroja"]), ("ok", "ok", "casovac", "stroj-test"))
        self.assertEqual(len(d["prahy"]), 13); self.assertTrue(all(p["predvolene"] for p in d["prahy"]))
        self.assertEqual([(h["stav"], h["disk_pct"], h["pamat_pct"]) for h in d["historia"]], [("ok", 50.0, 50.0)])
        for hodin, cakane in ((26, "ok"), (26.1, "pozor"), (72, "pozor"), (72.1, "zle")):
            self.assertEqual(stroj_stav.prehlad(local, T0 + int(hodin * 3600))["celkovo"]["stav"], cakane, hodin)   # starý sken nie je zelený
        self.assertIn("Sken je veľmi starý", stroj_stav.prehlad(local, T0 + 80 * 3600)["celkovo"]["veta"])
        d = stroj_stav.prehlad(dict(local, **{"stroj.prahy": {"disk_pct": [95, 85]}}), T0 + 600)
        self.assertEqual((d["celkovo"]["stav"], len(d["chyby_nastaveni"])), ("pozor", 1))                    # chyba nastavenia je viditeľná, stav nie je zelený
        d = stroj_stav.prehlad(dict(local, **{"stroj.prahy": {"disk_pct": [40, 90]}}), T0 + 600)
        self.assertFalse([p for p in d["prahy"] if p["kluc"] == "disk_pct"][0]["predvolene"])
        zapis(os.path.join(self.dir, "posledny.json"), "{poškodené")
        self.assertIn("nedá prečítať", stroj_stav.prehlad(local)["celkovo"]["veta"])
        for i in range(1, 20):
            s = sken(); s["cas_ts"] = T0 - i * 86400
            stroj_stav.uloz(s, self.nast)
        self.assertEqual(len(stroj_stav.prehlad(local, T0)["historia"]), 14)                                 # história 14 dní

    def test_09_zamok_proti_subehu(self):
        os.makedirs(self.dir)
        fd = os.open(os.path.join(self.dir, "sken.zamok"), os.O_WRONLY | os.O_CREAT, 0o600)
        volania = []
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            r = stroj_stav.vykonaj(self.nast, {}, "tlacidlo", lambda cfg: volania.append(1) or sken())
        finally:
            os.close(fd)
        self.assertEqual((r, volania), ({"ok": False, "error": "iný sken práve beží"}, []))
        r = stroj_stav.vykonaj(self.nast, {"x": 1}, "tlacidlo", lambda cfg: volania.append(cfg) or sken())
        self.assertEqual((r["ok"], volania), (True, [{"x": 1}]))
        self.assertEqual(stroj_stav.vykonaj(stroj_stav.nastavenia({}), {}, "rucne", lambda cfg: sken())["ok"], False)

    def test_10_verdikt_a_prisposobenia(self):
        v = stroj_stav.verdikt(sken())
        self.assertEqual((v["kod"], v["chyba_povinne"], v["prisposobenia"]), ("podporovane", False, []))

        def po(zmena):
            s = sken(); zmena(s)
            return stroj_stav.verdikt(s)
        self.assertEqual(po(lambda s: s["system"].update(id="debian", verzia="12"))["kod"], "neskusane")
        v = po(lambda s: s["system"].update(sluzby_uctu=False))
        self.assertEqual(v["kod"], "neskusane"); self.assertIn("nezapnú samy", " ".join(v["prisposobenia"]))
        self.assertEqual(po(lambda s: s["identita"].update(prostredie="wsl"))["kod"], "neskusane")
        self.assertEqual(po(lambda s: s["identita"].update(prostredie="virtualny"))["kod"], "podporovane")
        self.assertIn("limity kontajnera", " ".join(po(lambda s: s["identita"].update(prostredie="kontajner"))["prisposobenia"]))
        self.assertEqual(po(lambda s: s["programy"].update(git={"pritomny": False}))["chyba_povinne"], True)
        self.assertEqual(po(lambda s: s["programy"]["python3"].update(verzia="3.8.10"))["chyba_povinne"], True)
        p = " | ".join(po(lambda s: (s["programy"].update(tmux={"pritomny": False}, claude={"pritomny": False}), s["system"].update(zotrvanie=False),
                                     s["hardver"].update(pamat_kb=3 * 1024 * 1024), s["ulozisko"]["body"][0].update(volne=5 * GB)))["prisposobenia"])
        for text in ("Chýba tmux", "Chýba program Claude", "Zotrvanie účtu je vypnuté", "odporúčané 4 GB", "menšie než 10 GB"):
            self.assertIn(text, p)
        self.assertIn("menšia než 2 GB", " ".join(po(lambda s: s["hardver"].update(pamat_limit_kb=1024 * 1024))["prisposobenia"]))
        self.assertEqual(stroj_stav.verdikt(stroj_sken.iny_system())["kod"], "nepodporovane")

    # ── spúšťač z príkazového riadka ──
    def skript(self):
        spec = importlib.util.spec_from_file_location("stroj_sken_skript", os.path.join(ROOT, "scripts", "stroj_sken.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def beh(self, argv, zber=None, base=None, system="Linux"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kod = self.skript().main(argv, zber=zber or (lambda cfg: sken()), base=base or self.tmp, env={}, system=system)
        return kod, out.getvalue()

    def test_11_skript_rezim_sken_a_profil(self):
        kod, out = self.beh([])
        self.assertEqual(kod, 2); self.assertIn("Sken nie je nastavený", out)                                # prázdne nastavenie = žiadna náhradná cesta
        prijate = []
        kod, out = self.beh(["--dir", self.dir, "--zdroj", "casovac"], zber=lambda cfg: prijate.append(cfg) or sken())
        self.assertEqual(kod, 0); self.assertIn("stav: v poriadku", out)
        self.assertEqual((prijate[0]["instalacia"], prijate[0]["port"], prijate[0]["jednotky"]), (self.tmp, None, stroj_stav.nastavenia({})["jednotky"]))   # beží aj bez nastavení služby
        self.assertEqual(json.loads(citaj(os.path.join(self.dir, "posledny.json")))["zdroj"], "casovac")
        base = os.path.join(self.tmp, "inst"); os.makedirs(os.path.join(base, "config"))
        ciel = os.path.join(self.tmp, "z-nastaveni")
        zapis(os.path.join(base, "config", "local-defaults.json"), json.dumps({"_popis": "x", "stroj.priecinok": ciel, "stroj.jednotky": {"sluzba": "moja.service", "casovace": [], "zaloha": ""}}))
        zapis(os.path.join(base, "config", "settings.json"), json.dumps({"db_path": "data/x.db", "server": {"host": "127.0.0.1", "port": 8123}}))
        kod, out = self.beh(["--ticho"], zber=lambda cfg: prijate.append(cfg) or sken(), base=base)
        self.assertEqual((kod, out), (0, ""))
        self.assertTrue(os.path.isfile(os.path.join(ciel, "posledny.json")))
        self.assertEqual((prijate[1]["port"], prijate[1]["jednotky"]["sluzba"], prijate[1]["databaza"]), (8123, "moja.service", os.path.join(base, "data", "x.db")))
        kod, out = self.beh(["--profil", "--dir", self.dir])
        self.assertEqual(kod, 0)
        for text in ("Ubuntu 24.04 LTS", "VERDIKT: Podporované", "Skusobny Procesor", "git 1.0"):
            self.assertIn(text, out)

        def iny(zmena):
            def z(cfg):
                s = sken(); zmena(s)
                return s
            return z
        self.assertEqual(self.beh(["--profil", "--dir", self.dir], zber=iny(lambda s: s["system"].update(id="fedora")))[0], 4)
        kod, out = self.beh(["--profil", "--dir", self.dir], zber=iny(lambda s: s["programy"].update(git={"pritomny": False})))
        self.assertEqual(kod, 1); self.assertIn("CHÝBA", out)
        kod, out = self.beh(["--profil", "--dir", os.path.join(self.tmp, "iny")], system="Windows")
        self.assertEqual(kod, 3); self.assertIn("Nepodporované", out)
        self.assertEqual(json.loads(citaj(os.path.join(self.tmp, "iny", "profil.json")))["profil"]["verdikt"], "nepodporovane")

        def padne(cfg):
            raise RuntimeError("porucha")
        kod, out = self.beh(["--dir", self.dir], zber=padne)
        self.assertEqual(kod, 2); self.assertIn("Sken sa nepodaril", out)

    def test_12_cistota_novych_suborov(self):
        """Do produktu nesmie ísť číslo s 9–13 ciframi, cesta domovského priečinka ani spustenie programu Claude."""
        for rel in ("src/modules/stroj_sken.py", "src/modules/stroj_stav.py", "src/api/routes_stroj.py", "scripts/stroj_sken.py", "ui/stroj.js", "ui/m/m_stroj.js",
                    "tests/test_stroj_sken.py", "tests/test_stroj_stav.py", "tests/test_stroj_api.py", "tests/stroj_obrazovky_node.py"):
            text = citaj(os.path.join(ROOT, rel))
            self.assertIsNone(re.search(r"(?<!\d)\d{9,13}(?!\d)", text), rel)
            self.assertNotIn("/" + "home/", text, rel)
        for rel in ("src/modules/stroj_sken.py", "src/modules/stroj_stav.py", "src/api/routes_stroj.py", "scripts/stroj_sken.py"):
            text = citaj(os.path.join(ROOT, rel))
            self.assertIsNone(re.search(r"shell\s*=\s*True|os\.system|popen", text, re.I), rel)
            self.assertIsNone(re.search(r"\[[^\]]*[\"']claude[\"'][^\]]*--", text), rel)


if __name__ == "__main__":
    unittest.main()
