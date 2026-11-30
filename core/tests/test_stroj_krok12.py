"""Hardvér a systém – krok 12 plánu v2: odhad zaplnenia disku, čo zaberá najviac, týždenné overenie zálohy a súhrn pravidelných úloh
(src/modules/stroj_miesto.py, src/modules/stroj_zaloha.py, scripts/zaloha_overenie.py, src/api/routes_stroj.py, obrazovky).
Všetko nad dočasnými súbormi v tests/_tmp: vlastná malá databáza, jej kópia ako „záloha“ a umelo poškodená kópia. Skutočný stroj,
databáza služby, jej zálohy ani priečinok skenov inštalácie sa nečítajú a nič sa do nich nezapisuje. Žiadna správa neodíde.
K1 odhad sedí s ručným výpočtom z dvoch skenov, prahy, okno 30 dní     K2 menej než 7 skenov = „zatiaľ málo údajov“ (sivo)
K3 najväčšie priečinky: limit 5 s, len názvy priečinkov                 K4 overenie zálohy: v poriadku, zálohu nemení (odtlačok)
K5 poškodená záloha → červená + úkon + upozornenie                      K6 overenie staršie než 8 dní → oranžová; neoverené = sivé
K7 skript: návratové kódy, evidencia Automatizácia                      K8 súhrn pravidelných úloh sedí so známymi počtami
K9 obrazovky v node (plná aj mobil)                                     K10 čistota nových súborov a zapojenie"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from tests import helpers
from tests.stroj_obrazovky_node import SKRIPT
from tests.test_stroj_api import _H
from tests.test_stroj_sken import CAS_C, CAS_Z, SLUZBA, Prikazy, fyzicky, strom
from tests.test_stroj_stav import PRAHY, T0, riadok, sken
from src.api import routes_stroj
from src.modules import automatizacia, stroj_miesto as M, stroj_sken, stroj_stav, stroj_ukony, stroj_upozornenia, stroj_zaloha as Z

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GB, DEN = 1024 ** 3, 86400
PRAHY12 = dict(PRAHY)


def citaj(*cesta):
    with open(os.path.join(*cesta), encoding="utf-8") as f:
        return f.read()


def odtlacok(cesta):
    with open(cesta, "rb") as f:
        st = os.stat(cesta)
        return hashlib.sha256(f.read()).hexdigest(), st.st_size, st.st_mtime_ns


def ma_riadok(vyh, nazov):
    return any(r["nazov"].startswith(nazov) for r in vyh["riadky"])


class TStrojKrok12(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "stroj_krok12")
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        self.dir = os.path.join(self.tmp, "skeny-stroja")
        self.zalohy = os.path.join(self.tmp, "inst", "data", "backups", "db")
        self.local = {"stroj.priecinok": self.dir}
        self.nast = stroj_stav.nastavenia(self.local)
        self.zaplata = mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"})
        self.zaplata.start()

    def tearDown(self):
        self.zaplata.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ── pomôcky ──
    def den(self, pred_dni, volne_gb, velkost_gb=100, cesta="/"):
        """Zapíše denný súbor skenu spred `pred_dni` dní s daným voľným miestom (skutočným zápisom skenu)."""
        s = sken()
        ts = T0 - pred_dni * DEN
        s.update(cas_ts=ts, cas=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)))
        s["zalohy"]["posledna_ts"] = ts - 3600
        s["ulozisko"]["body"][0].update(volne=int(volne_gb * GB), obsadene=int((velkost_gb - volne_gb) * GB), velkost=velkost_gb * GB, cesta=cesta)
        stroj_stav.uloz(s, dict(self.nast, historia_dni=365), "casovac")

    def dnes(self, volne_gb, prahy=None, teraz=T0):
        """Dnešný sken s daným voľným miestom → vyhodnotenie (trend sa počíta z denných súborov v priečinku skenov)."""
        s = sken()
        s["ulozisko"]["body"][0].update(volne=int(volne_gb * GB), obsadene=int((100 - volne_gb) * GB))
        M.trend(self.dir, s["ulozisko"]["body"], teraz)
        return s, stroj_stav.vyhodnot(s, prahy or PRAHY12, teraz)

    def databaza(self, cesta, riadkov=400):
        """Vlastná malá databáza (režim WAL ako databáza služby) s tabuľkou a indexom."""
        os.makedirs(os.path.dirname(cesta), exist_ok=True)
        c = sqlite3.connect(cesta)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE polozky(id INTEGER PRIMARY KEY, nazov TEXT, obsah TEXT)")
        c.execute("CREATE INDEX polozky_nazov ON polozky(nazov)")
        c.executemany("INSERT INTO polozky(nazov, obsah) VALUES (?, ?)", [("polozka-%04d" % i, "x" * 300) for i in range(riadkov)])
        c.commit()
        return c

    def zaloha(self, meno, pred_s=7200):
        """Kópia skúšobnej databázy ako „záloha“ (rovnakým spôsobom ako denná záloha: backup API)."""
        os.makedirs(self.zalohy, exist_ok=True)
        zdroj = self.databaza(os.path.join(self.tmp, "zdroj-%s" % meno))
        ciel = os.path.join(self.zalohy, meno)
        d = sqlite3.connect(ciel)
        zdroj.backup(d)
        d.close(); zdroj.close()
        os.utime(ciel, (T0 - pred_s, T0 - pred_s))
        return ciel

    def poskodena(self, meno, pred_s=600):
        """Umelo poškodená kópia zálohy: stred súboru prepísaný nulami (hlavička ostáva, takže súbor vyzerá ako databáza)."""
        dobra = self.zaloha("pomocna.db")
        zla = os.path.join(self.zalohy, meno)
        shutil.copyfile(dobra, zla)
        os.unlink(dobra)
        with open(zla, "r+b") as f:
            f.seek(4096 * 2)
            f.write(b"\0" * 4096 * 6)
        os.utime(zla, (T0 - pred_s, T0 - pred_s))
        return zla

    def po_overeni(self, teraz=T0 + 3600, o=None):
        """Sken, ktorý nesie posledný výsledok overenia zálohy z priečinka skenov → (sken, vyhodnotenie)."""
        s = sken()
        s["zalohy"]["overenie"] = Z.citaj(self.dir) if o is None else o
        s["instalacia"] = {"priecinok": "/srv/moja inštalácia", "koren_produktu": None, "centrala": False}
        return s, stroj_stav.vyhodnot(s, PRAHY12, teraz)

    def skript(self):
        spec = importlib.util.spec_from_file_location("zaloha_overenie_skript", os.path.join(ROOT, "scripts", "zaloha_overenie.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def beh(self, argv, base=None, zapis_beh=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kod = self.skript().main(argv, base=base or os.path.join(self.tmp, "inst"), env={}, zapis_beh=zapis_beh)
        return kod, out.getvalue()

    # ── K1 ──
    def test_k1_odhad_sedi_s_rucnym_vypoctom_z_dvoch_skenov(self):
        for pred, volne in ((10, 50), (8, 49), (7, 47.5), (5, 46), (3, 44), (2, 42.5), (1, 41)):     # 7 denných súborov, najstarší spred 10 dní
            self.den(pred, volne)
        s, v = self.dnes(40)
        t = s["ulozisko"]["body"][0]["trend"]
        self.assertEqual((t["skenov"], t["od_ts"], t["volne_od"]), (8, T0 - 10 * DEN, 50 * GB))
        # ručný výpočet z dvoch skenov: pred 10 dňami voľných 50 GB, dnes 40 GB → ubúda 1 GB denne → 40 GB vydrží 40 dní
        rucne = (40 * GB) / ((50 * GB - 40 * GB) / 10.0)
        self.assertEqual(rucne, 40.0)
        self.assertEqual(M.odhad_dni(40 * GB, 50 * GB, T0 - 10 * DEN, T0), (rucne, 10.0, 10 * GB))
        r = riadok(v, "Zaplnenie disku")
        self.assertEqual((r["nazov"], r["hodnota"], r["stav"], r["skupina"]), ("Zaplnenie disku: koreň systému, priečinok inštalácie", "asi o 40 dní", "pozor", "Úložisko"))
        self.assertIn("Pri dnešnom tempe sa disk zaplní asi o 40 dní", r["veta"]); self.assertIn("za posledných 10 dní ubudlo 10,0 GB", r["veta"]); self.assertIn("z 8 denných skenov", r["veta"])
        self.assertEqual(v["stav"], "pozor")                                                           # oranžový riadok ide do celkového stavu
        u = v["ukony"]
        self.assertEqual([(x["ukon"], x["stav"]) for x in u], [("Uvoľni miesto na disku (koreň systému, priečinok inštalácie)", "pozor")])
        self.assertIn("du -xh --max-depth=1 /", u[0]["prikaz"])
        # prahy z plánu: menej než 60 dní oranžová, menej než 14 dní červená; presne na hranici ešte nie
        for volne_dnes, cakane, text in ((48.6, "ok", "asi o 347 dní"), (42.9, "ok", "asi o 60 dní"), (42.8, "pozor", "asi o 59 dní"), (29.2, "pozor", "asi o 14 dní"), (29.1, "zle", "asi o 14 dní"), (10, "zle", "asi o 2 dni")):
            r = riadok(self.dnes(volne_dnes)[1], "Zaplnenie disku")
            self.assertEqual((r["stav"], r["hodnota"]), (cakane, text), volne_dnes)
            self.assertAlmostEqual(M.odhad_dni(volne_dnes * GB, 50 * GB, T0 - 10 * DEN, T0)[0], volne_dnes / ((50 - volne_dnes) / 10.0), places=6)
        self.assertEqual(PRAHY12["disk_zaplnenie_dni"], [60, 14])
        self.assertEqual(stroj_stav.PRAHY["disk_zaplnenie_dni"][1:], ((60, 14), "<", "dní"))
        # prah je prepísateľný nastavením inštalácie stroj.prahy
        vlastne = stroj_stav.nastavenia(dict(self.local, **{"stroj.prahy": {"disk_zaplnenie_dni": [30, 5]}}))
        self.assertEqual((vlastne["chyby"], vlastne["prahy"]["disk_zaplnenie_dni"]), ([], [30, 5]))
        self.assertEqual(riadok(self.dnes(40, prahy=vlastne["prahy"])[1], "Zaplnenie disku")["stav"], "ok")
        self.assertTrue(stroj_stav.nastavenia(dict(self.local, **{"stroj.prahy": {"disk_zaplnenie_dni": [5, 30]}}))["chyby"])   # obrátené poradie = viditeľná chyba
        # zaplnený disk aj blížiace sa zaplnenie = jeden úkon, nie dva
        s, _ = self.dnes(4)
        s["ulozisko"]["body"][0].update(percent=96.0)
        self.assertEqual(len([x for x in stroj_stav.vyhodnot(s, PRAHY12, T0)["ukony"] if x["ukon"].startswith("Uvoľni miesto")]), 1)
        # miesta neubúda (alebo pribúda) → nezapĺňa sa; veľmi pomalé tempo sa nepíše ako desaťtisíce dní
        r = riadok(self.dnes(55)[1], "Zaplnenie disku")
        self.assertEqual((r["hodnota"], r["stav"]), ("disk sa nezapĺňa", "ok")); self.assertIn("neubudlo", r["veta"])
        self.assertEqual(riadok(self.dnes(49.99999)[1], "Zaplnenie disku")["hodnota"], "o viac než 10 rokov")
        # okno 30 dní: starší denný súbor sa do trendu neráta; iná veľkosť disku (vymenený disk) tiež nie
        self.den(40, 90)
        self.den(20, 70, velkost_gb=200)
        t = self.dnes(40)[0]["ulozisko"]["body"][0]["trend"]
        self.assertEqual((t["skenov"], t["od_ts"], t["volne_od"]), (8, T0 - 10 * DEN, 50 * GB))
        self.den(25, 65)                                                                               # v okne a ten istý disk → najstaršie meranie
        t = self.dnes(40)[0]["ulozisko"]["body"][0]["trend"]
        self.assertEqual((t["skenov"], t["od_ts"], t["volne_od"]), (9, T0 - 25 * DEN, 65 * GB))
        self.assertEqual(riadok(self.dnes(40)[1], "Zaplnenie disku")["hodnota"], "asi o 40 dní")       # (65 − 40) / 25 = 1 GB denne

    # ── K2 ──
    def test_k2_menej_nez_7_skenov_zatial_malo_udajov(self):
        s, v = self.dnes(40)                                                                           # žiadny denný súbor: len dnešné meranie
        r = riadok(v, "Zaplnenie disku")
        self.assertEqual((r["hodnota"], r["stav"]), ("zatiaľ málo údajov", "neviem"))
        self.assertIn("aspoň 7 denných skenov za posledných 30 dní – zatiaľ ich je 1", r["veta"])
        self.assertEqual(v["stav"], "ok"); self.assertEqual(v["ukony"], [])                            # sivý riadok celkový stav nezlepšuje ani nezhoršuje
        for pred, volne in ((5, 99), (4, 80), (3, 60), (2, 50), (1, 41)):                              # 5 súborov + dnešný = 6 meraní, hoci tempo by bolo červené
            self.den(pred, volne)
        s, v = self.dnes(2)
        r = riadok(v, "Zaplnenie disku")
        self.assertEqual((s["ulozisko"]["body"][0]["trend"]["skenov"], r["hodnota"], r["stav"]), (6, "zatiaľ málo údajov", "neviem"))
        self.assertNotEqual(r["stav"], "ok"); self.assertIn("zatiaľ ich je 6", r["veta"])
        self.den(6, 100)                                                                               # siedme meranie → odhad sa už počíta
        self.assertEqual(riadok(self.dnes(2)[1], "Zaplnenie disku")["stav"], "zle")
        # starší sken bez údaja o trende riadok nemá; nečitateľný denný súbor odhad nezhodí
        self.assertFalse(ma_riadok(stroj_stav.vyhodnot(sken(), PRAHY12, T0), "Zaplnenie disku"))
        with open(os.path.join(self.dir, "skeny", "sken-%s.json" % time.strftime("%Y-%m-%d", time.localtime(T0 - 3 * DEN))), "w", encoding="utf-8") as f:
            f.write("{nie je to json")
        self.assertEqual(self.dnes(2)[0]["ulozisko"]["body"][0]["trend"]["skenov"], 6)
        # bez priečinka skenov (sken ešte nie je nastavený) = len dnešné meranie
        s = sken(); M.trend("", s["ulozisko"]["body"], T0)
        self.assertEqual(s["ulozisko"]["body"][0]["trend"], {"skenov": 1, "od_ts": None, "volne_od": None})

    # ── K3 ──
    def test_k3_najvacsie_priecinky_limit_5_s(self):
        inst = os.path.join(self.tmp, "inst")
        strom(inst, {"data/velky.bin": "d" * 9000, "data/hlbsie/tajny-nazov-suboru.txt": "t" * 500, "src/a.py": "s" * 3000, "ui/b.js": "u" * 2000, "logs/c.log": "l" * 1000,
                     "tests/t.py": "t" * 700, "docs/d.md": "m" * 400, "config/k.json": "k" * 10, "subor-v-koreni.txt": "x" * 99999})
        os.symlink(self.tmp, os.path.join(inst, "odkaz-von"))                                          # odkaz na priečinok sa nenasleduje ani neráta
        p = M.priecinky(inst)
        self.assertEqual([(x["nazov"], x["velkost"]) for x in p["polozky"]], [("data", 9500), ("src", 3000), ("ui", 2000), ("logs", 1000), ("tests", 700)])   # päť najväčších, od najväčšieho
        self.assertEqual((p["spolu"], p["nezmerane"]), (7, 0))
        self.assertEqual((M.LIMIT_PRIECINKY, M.PRIECINKOV_MAX), (5, 5))
        # limit 5 s spolu: hodiny, ktoré s každým pohľadom poskočia o sekundu → stihne sa len časť, zvyšok je „nezmerané“
        tik = iter(range(1000))
        p = M.priecinky(inst, 5, lambda: float(next(tik)))
        self.assertGreater(p["nezmerane"], 0); self.assertLess(len(p["polozky"]), 7); self.assertEqual(p["spolu"], 7)
        self.assertEqual(len(p["polozky"]) + p["nezmerane"], 7)
        stoji = M.priecinky(inst, 5, iter([0.0] + [99.0] * 50).__next__)                               # limit vypršal hneď po prvom pohľade
        self.assertEqual((stoji["polozky"], stoji["nezmerane"]), ([], 7))
        self.assertIsNone(M.priecinky(os.path.join(self.tmp, "nie-je")))
        # celý zber: do skenu idú len názvy priečinkov prvej úrovne a veľkosti – žiadny názov súboru ani hlbší priečinok
        koren = os.path.join(self.tmp, "koren")
        strom(koren, fyzicky())
        d = os.path.join(inst, "data")
        cfg = {"instalacia": inst, "data": d, "databaza": os.path.join(d, "emailtasks.db"), "prilohy": os.path.join(d, "attachments"), "zalohy": os.path.join(d, "backups", "db"),
               "logy": os.path.join(inst, "logs"), "domov": os.path.join(self.tmp, "domov"), "port": 8123, "host": "127.0.0.1", "ucet": "tester", "jadra": 4, "architektura": "x86_64",
               "jednotky": {"sluzba": SLUZBA, "casovace": [CAS_Z, CAS_C], "zaloha": CAS_Z}, "priecinok": self.dir}
        disk = lambda cesta: {"zariadenie": 1, "velkost": 100 * GB, "volne": 40 * GB, "obsadene": 60 * GB, "inody": 1000, "inody_volne": 250}   # noqa: E731
        s = stroj_sken.zber(cfg, koren=koren, spustac=Prikazy(), disk=disk, ktory={"python3": "/usr/bin/python3", "git": "/usr/bin/git"}.get, spoj=lambda port: True, teraz=T0)
        u = s["ulozisko"]
        self.assertEqual([x["nazov"] for x in u["priecinky"]["polozky"]], ["data", "src", "ui", "logs", "tests"])
        text = json.dumps(u, ensure_ascii=False)
        for zakazane in ("tajny-nazov-suboru", "velky.bin", "hlbsie", "subor-v-koreni", "odkaz-von"):
            self.assertNotIn(zakazane, text, zakazane)
        self.assertEqual(u["body"][0]["trend"], {"skenov": 1, "od_ts": None, "volne_od": None})
        self.assertIsNone(s["zalohy"]["overenie"])                                                     # overenie zálohy ešte neprebehlo
        self.assertNotIn("ulozisko.priecinky", s["nezistene"]); self.assertNotIn("ulozisko.trend", s["nezistene"])
        v = stroj_stav.vyhodnot(s, PRAHY12, T0)
        r = riadok(v, "Najväčšie priečinky inštalácie")
        self.assertEqual((r["hodnota"], r["stav"], r["skupina"]), ("data 9,3 kB · src 2,9 kB · ui 2,0 kB · logs 1000 B · tests 700 B", "info", "Úložisko"))
        self.assertIn("len názvy priečinkov a veľkosti", r["veta"]); self.assertNotIn("Nezmeraných", r["veta"])
        self.assertEqual(riadok(v, "Zaplnenie disku")["stav"], "neviem"); self.assertEqual(riadok(v, "Overenie zálohy")["stav"], "neviem")
        # nezmerané priečinky obrazovka povie; nič nezmerané = sivé, nie „v poriadku“
        s["ulozisko"]["priecinky"] = {"polozky": [{"nazov": "data", "velkost": 5 * GB}], "spolu": 7, "nezmerane": 6}
        r = riadok(stroj_stav.vyhodnot(s, PRAHY12, T0), "Najväčšie priečinky")
        self.assertEqual(r["hodnota"], "data 5,0 GB"); self.assertIn("Nezmeraných priečinkov: 6 z 7 – nestihli sa do 5 s", r["veta"])
        s["ulozisko"]["priecinky"] = stoji
        r = riadok(stroj_stav.vyhodnot(s, PRAHY12, T0), "Najväčšie priečinky")
        self.assertEqual((r["stav"], r["hodnota"]), ("neviem", "nedá sa zistiť")); self.assertIn("nestihli zmerať", r["veta"])
        # zlyhanie doplnku sken nezhodí
        z = stroj_sken._Zber(koren, Prikazy(), None)
        with mock.patch.object(M, "priecinky", side_effect=RuntimeError("x")), mock.patch.object(M, "trend", side_effect=RuntimeError("y")):
            ul = {"body": []}
            M.zber(z, cfg, ul, T0)
        self.assertIsNone(ul["priecinky"]); self.assertIn("ulozisko.priecinky", z.nez); self.assertIn("ulozisko.trend", z.nez)

    # ── K4 ──
    def test_k4_overenie_zalohy_v_poriadku_a_zalohu_nemeni(self):
        self.zaloha("emailtasks-stara.db", pred_s=3 * DEN)
        cesta = self.zaloha("emailtasks-nova.db", pred_s=7200)
        with open(os.path.join(self.zalohy, "poznamka.txt"), "w", encoding="utf-8") as f:
            f.write("nie je záloha")
        self.assertEqual(Z.posledna(self.zalohy), cesta)                                               # najnovšia podľa času súboru; iný súbor sa neráta
        pred = {m: odtlacok(os.path.join(self.zalohy, m)) for m in sorted(os.listdir(self.zalohy))}
        with open(cesta, "rb") as f:
            hlavicka = f.read(20)
        self.assertEqual(hlavicka[18:20], b"\x02\x02")                                                 # záloha nesie režim WAL – pri bežnom otvorení by vedľa nej vznikli pomocné súbory
        v = Z.over(self.zalohy, self.dir, teraz=T0)
        self.assertEqual((v["ok"], v["zaloha"], v["zaloha_ts"], v["velkost"], v["cas_ts"], v["sprava"]), (True, "emailtasks-nova.db", T0 - 7200, os.path.getsize(cesta), T0, "kontrola celistvosti prešla"))
        po = {m: odtlacok(os.path.join(self.zalohy, m)) for m in sorted(os.listdir(self.zalohy))}
        self.assertEqual(po, pred)                                                                     # odtlačok, veľkosť aj čas každého súboru rovnaký; nič nepribudlo (žiadny -wal, -shm, -journal)
        self.assertEqual(sorted(os.listdir(self.zalohy)), ["emailtasks-nova.db", "emailtasks-stara.db", "poznamka.txt"])
        ulozene = json.loads(citaj(self.dir, Z.SUBOR))
        self.assertEqual((ulozene["ok"], ulozene["zaloha"], ulozene["cas_ts"]), (True, "emailtasks-nova.db", T0))
        self.assertEqual(os.stat(os.path.join(self.dir, Z.SUBOR)).st_mode & 0o777, 0o600)
        self.assertIn("overenie-zalohy zaloha=emailtasks-nova.db vysledok=ok", citaj(self.dir, "sken.log"))
        # súbor sa otvára len na čítanie: zápis cez to isté spojenie zlyhá
        with mock.patch.object(Z.sqlite3, "connect", wraps=sqlite3.connect) as spoj:
            Z.skontroluj(cesta)
        adresa, parametre = spoj.call_args[0][0], spoj.call_args[1]
        self.assertTrue(adresa.startswith("file:") and adresa.endswith("?mode=ro&immutable=1")); self.assertEqual(parametre, {"uri": True})
        c = sqlite3.connect(adresa, uri=True)
        with self.assertRaises(sqlite3.OperationalError):
            c.execute("DELETE FROM polozky")
        c.close()
        self.assertEqual({m: odtlacok(os.path.join(self.zalohy, m)) for m in sorted(os.listdir(self.zalohy))}, pred)
        # riadok obrazovky: „Záloha z … overená … – v poriadku“ + veta, že to nie je skúška obnovy
        s, vyh = self.po_overeni()
        r = riadok(vyh, "Overenie zálohy")
        self.assertEqual((r["hodnota"], r["stav"], r["skupina"]), ("Záloha z %s overená %s – v poriadku" % (stroj_ukony.datum(T0 - 7200), stroj_ukony.datum(T0)), "ok", "Zálohy"))
        self.assertIn("Nie je to skúška obnovy", r["veta"]); self.assertIn("len na čítanie", r["veta"])
        self.assertEqual((vyh["stav"], vyh["ukony"]), ("ok", []))
        # cesta s medzerou a zvláštnymi znakmi sa otvorí správne (a stále len na čítanie)
        divna = os.path.join(self.tmp, "zálohy s medzerou & znakmi #1?")
        os.makedirs(divna); shutil.copyfile(cesta, os.path.join(divna, "kópia zálohy.db"))
        self.assertTrue(Z.over(divna, "", teraz=T0)["ok"]); self.assertEqual(os.listdir(divna), ["kópia zálohy.db"])

    # ── K5 ──
    def test_k5_poskodena_zaloha_cervena(self):
        self.zaloha("emailtasks-dobra.db", pred_s=DEN)
        zla = self.poskodena("emailtasks-zla.db")
        pred = odtlacok(zla)
        v = Z.over(self.zalohy, self.dir, teraz=T0)
        self.assertEqual((v["ok"], v["zaloha"]), (False, "emailtasks-zla.db")); self.assertLessEqual(len(v["sprava"]), Z.SPRAVA_MAX)
        self.assertEqual(odtlacok(zla), pred); self.assertEqual(sorted(os.listdir(self.zalohy)), ["emailtasks-dobra.db", "emailtasks-zla.db"])   # ani poškodenú zálohu skript nemení
        s, vyh = self.po_overeni()
        r = riadok(vyh, "Overenie zálohy")
        self.assertEqual((r["stav"], r["hodnota"]), ("zle", "Záloha z %s overená %s – CHYBA" % (stroj_ukony.datum(T0 - 600), stroj_ukony.datum(T0))))
        self.assertIn("nie je celistvá databáza", r["veta"]); self.assertEqual(vyh["stav"], "zle")
        u = [x for x in vyh["ukony"] if x["stav"] == "zle"]
        self.assertEqual([(x["ukon"], x["prikaz"]) for x in u], [("Spusti novú zálohu databázy a over ju", "systemctl --user start zaloha-test.service")])
        self.assertIn("cd '/srv/moja inštalácia' && python3 scripts/zaloha_overenie.py", u[0]["poznamka"])
        # červená platí, aj keď je výsledok starý (zlá záloha sa časom nezlepší)
        self.assertEqual(riadok(self.po_overeni(teraz=T0 + 30 * DEN)[1], "Overenie zálohy")["stav"], "zle")
        # súbor, ktorý vôbec nie je databáza
        nie = os.path.join(self.zalohy, "emailtasks-text.db")
        with open(nie, "w", encoding="utf-8") as f:
            f.write("toto nie je databáza " * 500)
        os.utime(nie, (T0 - 60, T0 - 60))
        v = Z.over(self.zalohy, self.dir, teraz=T0)
        self.assertEqual((v["ok"], v["zaloha"]), (False, "emailtasks-text.db")); self.assertIn("nedá čítať ako databáza", v["sprava"])
        # červený riadok → jedno upozornenie správcovi po skene z časovača (odoslanie je v teste nahradené záchytom)
        s, vyh = self.po_overeni(teraz=T0)
        stroj_stav.uloz(s, self.nast, "casovac")
        spravy = []
        vysl = stroj_upozornenia.po_skene(dict(self.local, **{stroj_upozornenia.KLUC: "1"}), self.dir, "casovac", odosli=lambda t: spravy.append(t) or True)
        self.assertEqual((vysl["odoslane"], len(spravy)), (1, 1)); self.assertIn("🔴 Hardvér a systém: Overenie zálohy", spravy[0]); self.assertIn("Spusti novú zálohu databázy a over ju", spravy[0])

    # ── K6 ──
    def test_k6_overenie_starsie_nez_8_dni_oranzova(self):
        self.zaloha("emailtasks-a.db")
        Z.over(self.zalohy, self.dir, teraz=T0)
        for po_dnoch, cakane in ((0, "ok"), (7.9, "ok"), (8, "ok"), (8.01, "pozor"), (40, "pozor")):
            r = riadok(self.po_overeni(teraz=T0 + int(po_dnoch * DEN))[1], "Overenie zálohy")
            self.assertEqual(r["stav"], cakane, po_dnoch)
        self.assertEqual(Z.VEK_DNI_POZOR, 8)
        s, vyh = self.po_overeni(teraz=T0 + 9 * DEN)
        r = riadok(vyh, "Overenie zálohy")
        self.assertIn("Overenie je staršie než 8 dní", r["veta"]); self.assertIn("Nie je to skúška obnovy", r["veta"]); self.assertTrue(r["hodnota"].endswith("– v poriadku"))
        u = [x for x in vyh["ukony"] if "overenie zálohy" in x["ukon"]]
        self.assertEqual([(x["stav"], x["prikaz"]) for x in u], [("pozor", "cd '/srv/moja inštalácia' && python3 scripts/zaloha_overenie.py")])
        self.assertIn("nič v nej nemení", u[0]["poznamka"])
        # neoverené = sivé, nikdy zelené; starší sken bez údaja riadok nemá
        os.unlink(os.path.join(self.dir, Z.SUBOR))
        self.assertIsNone(Z.citaj(self.dir)); self.assertIsNone(Z.citaj("")); self.assertIsNone(Z.citaj(None))
        r = riadok(self.po_overeni()[1], "Overenie zálohy")
        self.assertEqual((r["hodnota"], r["stav"]), ("zatiaľ neprebehlo", "neviem")); self.assertIn("týždenný časovač", r["veta"]); self.assertIn("Nie je to skúška obnovy", r["veta"])
        self.assertFalse(ma_riadok(stroj_stav.vyhodnot(sken(), PRAHY12, T0), "Overenie zálohy"))
        # nečitateľný alebo podvrhnutý súbor s výsledkom = neoverené
        for obsah in ("{zle", "[]", json.dumps({"cas_ts": "včera", "ok": True}), json.dumps({"cas_ts": T0, "ok": "áno"}), json.dumps({"cas_ts": True, "ok": True})):
            with open(os.path.join(self.dir, Z.SUBOR), "w", encoding="utf-8") as f:
                f.write(obsah)
            self.assertIsNone(Z.citaj(self.dir), obsah)
        with open(os.path.join(self.dir, Z.SUBOR), "w", encoding="utf-8") as f:
            json.dump({"cas_ts": T0, "ok": True, "zaloha": "x" * 500, "zaloha_ts": "zle", "sprava": "y" * 5000, "navyse": {"a": 1}}, f)
        o = Z.citaj(self.dir)
        self.assertEqual((sorted(o), len(o["zaloha"]), o["zaloha_ts"], len(o["sprava"])), (["cas_ts", "ok", "sprava", "zaloha", "zaloha_ts"], 120, None, Z.SPRAVA_MAX))
        self.assertIn("Záloha z neznámeho dňa overená", riadok(self.po_overeni(o=o)[1], "Overenie zálohy")["hodnota"])

    # ── K7 ──
    def test_k7_skript_navratove_kody_a_evidencia(self):
        inst = os.path.join(self.tmp, "inst")
        os.makedirs(os.path.join(inst, "config"))
        with open(os.path.join(inst, "config", "local-defaults.json"), "w", encoding="utf-8") as f:
            json.dump(self.local, f)
        behy = []
        kod, out = self.beh([], zapis_beh=lambda v: behy.append(v) or "")                               # priečinok záloh ešte nie je
        self.assertEqual(kod, 2); self.assertIn("nie je čo overiť", out); self.assertIsNone(behy[0]["ok"])
        self.assertFalse(os.path.exists(self.zalohy))                                                  # skript priečinok záloh nezakladá
        r = riadok(self.po_overeni()[1], "Overenie zálohy")
        self.assertEqual(r["stav"], "neviem"); self.assertIn("nebolo čo overiť", r["hodnota"])
        cesta = self.zaloha("emailtasks-a.db")
        pred = odtlacok(cesta)
        kod, out = self.beh([], zapis_beh=lambda v: behy.append(v) or "")                               # cesty z nastavení inštalácie: data/backups/db a stroj.priecinok
        self.assertEqual(kod, 0); self.assertIn("Záloha emailtasks-a.db", out); self.assertIn("v poriadku – kontrola celistvosti prešla", out); self.assertIn(os.path.join(self.dir, Z.SUBOR), out)
        self.assertTrue(behy[1]["ok"]); self.assertEqual(odtlacok(cesta), pred)
        self.assertTrue(json.loads(citaj(self.dir, Z.SUBOR))["ok"])
        self.poskodena("emailtasks-b.db")
        ine = os.path.join(self.tmp, "ine-skeny")
        kod, out = self.beh(["--zalohy", self.zalohy, "--dir", ine])                                    # skúšobný beh s vlastnými priečinkami: do evidencie sa nepíše
        self.assertEqual(kod, 1); self.assertIn("CHYBA", out); self.assertNotIn("evidencie", out)
        self.assertFalse(json.loads(citaj(ine, Z.SUBOR))["ok"]); self.assertTrue(json.loads(citaj(self.dir, Z.SUBOR))["ok"])
        kod, out = self.beh(["--ticho"], zapis_beh=lambda v: 1 / 0)                                     # zlyhanie zápisu do evidencie výsledok nezakryje
        self.assertEqual((kod, out), (1, ""))
        kod, out = self.beh([], zapis_beh=lambda v: 1 / 0)
        self.assertEqual(kod, 1); self.assertIn("Do evidencie Automatizácia sa beh nezapísal: ZeroDivisionError", out)
        self.assertEqual(len(behy), 2)                                                                 # iný priečinok inštalácie než tento zdroj → bez náhrady sa do evidencie nepíše nikdy
        with open(os.path.join(inst, "config", "local-defaults.json"), "w", encoding="utf-8") as f:
            json.dump({}, f)
        kod, out = self.beh(["--zalohy", self.zalohy])                                                  # sken nie je nastavený: výsledok sa len vypíše
        self.assertEqual(kod, 1); self.assertIn("Výsledok sa nezapísal do súboru", out)
        # evidencia Automatizácia nad dočasnou databázou: záznam si založí sám, beh zapíše so správnym stavom
        helpers.redirect_audit_log(); helpers.tmp_db("stroj_krok12")
        conn = helpers.init_db_isolated()
        S = self.skript()
        ok = {"ok": True, "zaloha": "emailtasks-a.db", "zaloha_ts": T0, "sprava": "kontrola celistvosti prešla", "trvanie_s": 0.25}
        self.assertEqual(S.evidencia(ok), ""); self.assertEqual(S.evidencia(dict(ok, ok=False, sprava="kontrola celistvosti našla chyby: x")), "")
        self.assertEqual(S.evidencia({"ok": None, "sprava": "v priečinku záloh nie je žiadna záloha – nie je čo overiť", "trvanie_s": 0}), "")
        a = automatizacia.get_automation(conn, S.KLUC)
        self.assertEqual((a["nazov"], a["zdroj"], a["kde"]), ("Týždenné overenie zálohy databázy", "cas", "scripts/zaloha_overenie.py"))
        riadky = conn.execute("SELECT status, vysledok, chyba, actor, ms FROM automation_runs WHERE key=? ORDER BY id", (S.KLUC,)).fetchall()
        self.assertEqual([(x["status"], x["actor"]) for x in riadky], [("ok", "timer"), ("error", "timer"), ("warn", "timer")])
        self.assertIn("v poriadku – kontrola celistvosti prešla", riadky[0]["vysledok"]); self.assertEqual(riadky[0]["ms"], 250)
        self.assertIn("CHYBA – kontrola celistvosti našla chyby", riadky[1]["chyba"]); self.assertIsNone(riadky[1]["vysledok"])
        conn.close()
        with mock.patch.dict(os.environ, {"V6_DB_PATH": os.path.join(self.tmp, "nie-je.db")}):         # databáza služby ešte neexistuje → nezakladá sa
            self.assertEqual(S.evidencia(ok), "databáza služby ešte neexistuje")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nie-je.db")))

    # ── K8 ──
    def test_k8_suhrn_pravidelnych_uloh(self):
        helpers.redirect_audit_log(); helpers.tmp_db("stroj_krok12")
        conn = helpers.init_db_isolated()
        pred = routes_stroj.suhrn_uloh(conn)
        for i in range(3):
            automatizacia.register_upsert(conn, {"key": "skuska-krok12-%d" % i, "nazov": "Skúšobná úloha %d" % i, "zdroj": "cas", "zapnuta": 1})
        for stav in ("ok", "ok", "warn", "error"):
            automatizacia.beh_jednorazovo(conn, "skuska-krok12-0", stav)
        automatizacia.beh_jednorazovo(conn, "skuska-krok12-1", "error")
        davno = (datetime.now().astimezone() - timedelta(hours=30)).isoformat(timespec="seconds")
        automatizacia.beh_jednorazovo(conn, "skuska-krok12-2", "error", started=davno, finished=davno)   # starší než 24 h sa neráta
        conn.commit()
        po = routes_stroj.suhrn_uloh(conn)
        self.assertEqual((po["zapisanych"] - pred["zapisanych"], po["behov"] - pred["behov"], po["chyb"] - pred["chyb"]), (3, 5, 2))
        self.assertEqual(po["veta"], "Pravidelné úlohy: %d %s, za 24 h %d %s, %d s chybou." % (
            po["zapisanych"], "zapísaná" if po["zapisanych"] == 1 else "zapísané" if 2 <= po["zapisanych"] <= 4 else "zapísaných",
            po["behov"], "beh" if po["behov"] == 1 else "behy" if 2 <= po["behov"] <= 4 else "behov", po["chyb"]))
        self.assertEqual(sorted(po), ["behov", "chyb", "veta", "zapisanych"])                          # len počty a veta – žiadny zoznam úloh
        self.assertEqual((routes_stroj._tvar(1, "beh", "behy", "behov"), routes_stroj._tvar(3, "beh", "behy", "behov"), routes_stroj._tvar(31, "beh", "behy", "behov"), routes_stroj._tvar(0, "beh", "behy", "behov")),
                         ("1 beh", "3 behy", "31 behov", "0 behov"))
        conn.close()
        # rozhranie: správca dostane súhrn pri zobrazení; nesprávca nič; nečitateľná evidencia obrazovku nezhodí
        with mock.patch.object(routes_stroj.db, "LOCAL_DEFAULTS", self.local):
            kod, d = _H().get()
            self.assertEqual((kod, d["ulohy"]), (200, po))
            self.assertEqual(_H(role="user").get(), (403, {"ok": False, "error": "forbidden"}))
            with mock.patch.object(automatizacia, "prehlad", side_effect=RuntimeError("x")):
                kod, d = _H().get()
            self.assertEqual((kod, d["ok"], d["ulohy"]), (200, True, None))
        # sken sám databázu nečíta: moduly skenu evidenciu ani databázu nedovážajú
        for rel in ("src/modules/stroj_miesto.py", "src/modules/stroj_zaloha.py", "src/modules/stroj_sken.py", "src/modules/stroj_stav.py"):
            text = citaj(ROOT, rel)
            self.assertNotIn("automatizacia", text.replace("Automatizácia", ""), rel); self.assertNotIn("src.store", text, rel)

    # ── K9 ──
    def test_k9_obrazovky_plna_aj_mobil(self):
        for pred, volne in ((10, 50), (8, 49), (7, 47.5), (5, 46), (3, 44), (2, 42.5), (1, 41)):
            self.den(pred, volne)
        self.zaloha("emailtasks-a.db")
        Z.over(self.zalohy, self.dir, teraz=T0)
        s, _ = self.dnes(40)
        s["zalohy"]["overenie"] = Z.citaj(self.dir)
        s["ulozisko"]["priecinky"] = {"polozky": [{"nazov": "data", "velkost": 5 * GB}, {"nazov": "<b>divny</b>", "velkost": 2 * GB}], "spolu": 2, "nezmerane": 0}
        stroj_stav.uloz(s, self.nast, "casovac")
        plny = stroj_stav.prehlad(self.local, T0 + 600)
        plny["ulohy"] = {"zapisanych": 72, "behov": 31, "chyb": 1, "veta": "Pravidelné úlohy: 72 zapísaných, za 24 h 31 behov, 1 s chybou. <i>x</i>"}
        self.poskodena("emailtasks-b.db")
        Z.over(self.zalohy, self.dir, teraz=T0 + 60)
        s2, _ = self.dnes(40)
        s2["zalohy"]["overenie"] = Z.citaj(self.dir)
        stroj_stav.uloz(s2, self.nast, "casovac")
        zly = stroj_stav.prehlad(self.local, T0 + 600)                                                 # bez súhrnu úloh (evidencia sa nedala prečítať)
        zly["ulohy"] = None
        nenastavene = stroj_stav.prehlad({}, T0)
        vstup = {"nenastavene": nenastavene, "bez_skenu": nenastavene, "plny": plny, "po_skene": zly, "chyba": {"ok": False, "error": "forbidden"}, "odmietnute": {"ok": False, "error": "x"}}
        if not shutil.which("node"):   # 20. 11. 2026: čistý systém program node nemá → test sa preskočí, nie zlyhá (vzor test_f18_flow)
            self.skipTest("chýba program node (kontrola obrazoviek)")
        p = subprocess.run([shutil.which("node"), "-e", SKRIPT], input=json.dumps(vstup), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout.strip().splitlines()[-1])
        h, m = o["html"], o["mobil"]
        for text in ("Pravidelné úlohy: 72 zapísaných, za 24 h 31 behov, 1 s chybou.", "Otvoriť Automatizáciu", "Zaplnenie disku: koreň systému, priečinok inštalácie", "asi o 40 dní",
                     "Pri dnešnom tempe sa disk zaplní asi o 40 dní", "Najväčšie priečinky inštalácie", "data 5,0 GB", "Overenie zálohy", "– v poriadku", "Nie je to skúška obnovy"):
            self.assertIn(text, h["plny"], text); self.assertIn(text, m["plny"], text)
        self.assertEqual(h["plny"].count("⏱"), 1); self.assertEqual(h["plny"].count('data-view="mod:automatizacia"'), 1)
        self.assertIn("&lt;i&gt;x&lt;/i&gt;", h["plny"]); self.assertNotIn("<i>x</i>", h["plny"]); self.assertIn("&lt;b&gt;divny&lt;/b&gt;", h["plny"]); self.assertNotIn("<b>divny</b>", h["plny"])
        self.assertEqual(len(re.findall(r"data-str-act=", h["plny"])), 1)                              # jediná akcia obrazovky ostáva sken; odkaz na Automatizáciu len prepína pohľad
        self.assertEqual(o["mobil"]["odkazy"], [["Otvoriť Automatizáciu plná verzia ›", "/?full=1#mod:automatizacia", "m-str-akcia"]])
        self.assertNotIn("<ul", h["plny"].split("⏱")[1].split("</div>")[0])                            # žiadny zoznam úloh – len veta a odkaz
        # červený stav overenia zálohy: riadok aj úkon na oboch obrazovkách; bez súhrnu úloh sa riadok ani odkaz neukáže
        for text in ("– CHYBA", "nie je celistvá databáza", "Spusti novú zálohu databázy a over ju"):
            self.assertIn(text, o["plna"]["po_skene"], text); self.assertIn(text, m["po_skene"], text)
        self.assertNotIn("⏱", o["plna"]["po_skene"]); self.assertNotIn("Otvoriť Automatizáciu", m["po_skene"])
        for k in ("nenastavene", "chyba", "nic"):                                                      # staršia odpoveď služby bez nových údajov obrazovku nezhodí
            self.assertNotIn("⏱", h[k], k)
        # mobil: nový kód nepoužíva žiadnu novú triedu so štýlom cez premenné – odkaz stojí v obale s pevným odstupom
        mcss = citaj(ROOT, "ui", "m", "m.css")
        self.assertIn(".m-str-akcia{padding:10px 0 0}", mcss); self.assertIn(".m-link{", mcss)
        for subor in ("ui/m/m_stroj.js", "ui/stroj.js"):
            self.assertNotIn("style=", citaj(ROOT, subor), subor); self.assertNotIn("var(--", citaj(ROOT, subor), subor)

    # ── K10 ──
    def test_k10_cistota_a_zapojenie(self):
        for rel in ("src/modules/stroj_miesto.py", "src/modules/stroj_zaloha.py", "scripts/zaloha_overenie.py", "tests/test_stroj_krok12.py"):
            text = citaj(ROOT, rel)
            self.assertIsNone(re.search(r"(?<!\d)\d{9,13}(?!\d)", text), rel)
            self.assertNotIn("/" + "home/", text, rel)
            self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", text), rel)
        for rel, najviac in (("src/modules/stroj_miesto.py", 250), ("src/modules/stroj_zaloha.py", 250), ("scripts/zaloha_overenie.py", 250), ("src/modules/stroj_stav.py", 800),
                             ("src/modules/stroj_sken.py", 800), ("src/modules/stroj_ukony.py", 800), ("src/api/routes_stroj.py", 250), ("ui/stroj.js", 250), ("ui/m/m_stroj.js", 250)):
            self.assertLessEqual(len(citaj(ROOT, rel).splitlines()), najviac, rel)
        # overenie zálohy nikde nezapisuje do priečinka záloh a zálohu otvára len na čítanie
        text = citaj(ROOT, "src", "modules", "stroj_zaloha.py")
        self.assertEqual(text.count("sqlite3.connect("), 1); self.assertIn('"file:%s?mode=ro&immutable=1"', text)
        for zakazane in ("os.remove", "os.unlink", "os.rename", "shutil", ".backup(", "VACUUM", "os.utime"):
            self.assertNotIn(zakazane, text, zakazane)
        self.assertIn("NIE JE TO SKÚŠKA OBNOVY", text); self.assertIn("NIE JE TO SKÚŠKA OBNOVY", citaj(ROOT, "scripts", "zaloha_overenie.py"))
        # pevné hodnoty z plánu sú na jednom mieste a označené
        self.assertEqual((M.MIN_SKENOV, M.OKNO_DNI, M.LIMIT_PRIECINKY, Z.VEK_DNI_POZOR), (7, 30, 5, 8))
        for rel in ("src/modules/stroj_miesto.py", "src/modules/stroj_zaloha.py"):
            self.assertGreaterEqual(citaj(ROOT, rel).count("# HARDCODED"), 4, rel)
        # zapojenie: zber aj vyhodnotenie volajú nové moduly; vzor nastavení ich popisuje
        self.assertIn("stroj_miesto.zber(", citaj(ROOT, "src", "modules", "stroj_sken.py")); self.assertIn("stroj_zaloha.citaj(", citaj(ROOT, "src", "modules", "stroj_sken.py"))
        self.assertIn("stroj_miesto.riadky(", citaj(ROOT, "src", "modules", "stroj_stav.py")); self.assertIn("stroj_zaloha.riadok(", citaj(ROOT, "src", "modules", "stroj_stav.py"))
        self.assertEqual(stroj_stav.sken_cfg("/srv/x", self.nast)["priecinok"], self.dir); self.assertIsNone(stroj_stav.sken_cfg("/srv/x", stroj_stav.nastavenia({}))["priecinok"])
        vzor = citaj(ROOT, "config", "local-defaults.example.json")
        json.loads(vzor)
        self.assertIn("disk_zaplnenie_dni", vzor); self.assertIn("zaloha_overenie.py", vzor)


if __name__ == "__main__":
    unittest.main()
