"""Hardvér a systém – tlačidlo „Analyzuj aktualizácie“ (src/modules/stroj_akt_pravidla.py, stroj_aktualizacie.py, src/api/routes_stroj.py,
ui/stroj.js, ui/m/m_stroj.js). V testoch sa NESPÚŠŤA žiadny príkaz systému ani AI motor a neodíde žiadna správa: príkazy nahrádza záchyt
s pevnými vzorovými výstupmi, AI motor záchyt, odoslanie záchyt; skutočné spustenie príkazu, motora alebo spojenie von = zlyhanie testu.
Všetko sa zapisuje do tests/_tmp.
A1 triedenie: bezpečnostné, jadro → reštart, programy kancelárie, ostatné      A2 odstránené / zadržané → „pozor“; nič nečaká → „nič netreba“
A3 verdikt určujú pravidlá, aj keď AI napíše iný                                A4 AI zlyhá / nevolá sa → správa z pravidiel + veta prečo
A5 do AI idú len názvy, verzie a triedenie                                      A6 beh nasucho zlyhá → pravdivá veta, verdikt sa neprikrášli
A7 systém bez apt; nečitateľný zoznam                                           A8 história má strop
A9 rozhranie: nesprávca 403, limit raz za minútu, záznam len s počtami          A10 Telegram: poistka, OFFICE_AI_NOTIFY=0, limit
A11 príkazy: pevný zoznam, len simulácia, bez shellu                            A12 obrazovky v node (plná aj mobil)     A13 čistota súborov"""
import json
import os
import re
import shutil
import stat
import subprocess
import unittest
import urllib.request
from unittest import mock

from tests import helpers
from tests.test_stroj_api import _H
from tests.test_stroj_stav import T0, sken
from src.ai import engine
from src.api import routes_stroj
from src.modules import comm_firewall, notify, stroj_akt_pravidla as P, stroj_aktualizacie as A, stroj_stav, stroj_upozornenia, vysledky_ai
from src.store import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def citaj(*cesta):
    with open(os.path.join(*cesta), encoding="utf-8") as f:
        return f.read()

ZOZNAM = """Listing...
curl/noble-updates 8.5.0-2ubuntu10.7 amd64 [upgradable from: 8.5.0-2ubuntu10.6]
libc6/noble-updates,noble-security 2.39-0ubuntu8.6 amd64 [upgradable from: 2.39-0ubuntu8.5]
libssl3t64/noble-updates,noble-security 3.0.13-0ubuntu3.7 amd64 [upgradable from: 3.0.13-0ubuntu3.6]
linux-image-generic/noble-updates,noble-security 6.8.0-111.111 amd64 [upgradable from: 6.8.0-110.110]
nginx/noble-updates 1.24.0-2ubuntu7.6 amd64 [upgradable from: 1.24.0-2ubuntu7.5]
python3-apt/noble-updates 2.7.7ubuntu5.1 amd64 [upgradable from: 2.7.7ubuntu5]
python3.12/noble-updates,noble-security 3.12.3-1ubuntu0.9 amd64 [upgradable from: 3.12.3-1ubuntu0.8]
"""
HLAVA = """NOTE: This is only a simulation!
      apt-get needs root privileges for real execution.
      Keep also in mind that locking is deactivated,
      so don't depend on the relevance to the real current situation!
Reading package lists...
Building dependency tree...
Reading state information...
Calculating upgrade...
"""
INST = {"curl": "Inst curl [8.5.0-2ubuntu10.6] (8.5.0-2ubuntu10.7 Ubuntu:24.04/noble-updates [amd64])",
        "libc6": "Inst libc6 [2.39-0ubuntu8.5] (2.39-0ubuntu8.6 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])",
        "libssl3t64": "Inst libssl3t64 [3.0.13-0ubuntu3.6] (3.0.13-0ubuntu3.7 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])",
        "linux-image-generic": "Inst linux-image-generic [6.8.0-110.110] (6.8.0-111.111 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])",
        "linux-image-6.8.0-111-generic": "Inst linux-image-6.8.0-111-generic (6.8.0-111.111 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])",
        "nginx": "Inst nginx [1.24.0-2ubuntu7.5] (1.24.0-2ubuntu7.6 Ubuntu:24.04/noble-updates [amd64])",
        "python3-apt": "Inst python3-apt [2.7.7ubuntu5] (2.7.7ubuntu5.1 Ubuntu:24.04/noble-updates [amd64])",
        "python3.12": "Inst python3.12 [3.12.3-1ubuntu0.8] (3.12.3-1ubuntu0.9 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])"}


def zoznam(*mena):
    return "Listing...\n" + "".join(r + "\n" for r in ZOZNAM.splitlines()[1:] if r.split("/")[0] in mena)


def nasucho(inst=(), zadrzane=(), odlozene=(), odstranene=()):
    """Vzorový výstup behu nasucho v znení správcu balíkov (anglicky, LC_ALL=C)."""
    t = HLAVA
    if zadrzane:
        t += "The following packages have been kept back:\n  %s\n" % " ".join(zadrzane)
    if odlozene:
        t += "The following upgrades have been deferred due to phasing:\n  %s\n" % " ".join(odlozene)
    if odstranene:
        t += "The following packages will be REMOVED:\n  %s\n" % " ".join(odstranene)
    stare = [m for m in inst if "[" in INST[m].split("(")[0]]
    if stare:
        t += "The following packages will be upgraded:\n  %s\n" % " ".join(stare)
    t += "%d upgraded, %d newly installed, %d to remove and %d not upgraded.\n" % (len(stare), len(inst) - len(stare), len(odstranene), len(zadrzane) + len(odlozene))
    t += "".join("Remv %s [1.0-1]\n" % m for m in odstranene) + "".join(INST[m] + "\n" for m in inst)
    return t + "".join("Conf %s (1.0 Ubuntu:24.04/noble-updates [amd64])\n" % m for m in inst)


VSETKY = ("curl", "libc6", "libssl3t64", "linux-image-generic", "linux-image-6.8.0-111-generic", "nginx", "python3-apt", "python3.12")


class _Zaklad(unittest.TestCase):
    MENO = "stroj_aktualizacie"

    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, self.MENO)
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        self.dir = os.path.join(self.tmp, "skeny-stroja")
        os.makedirs(self.dir)
        self.vystupy = {"zoznam": (0, ZOZNAM), "nasucho": (0, nasucho(VSETKY))}
        self.prikazy, self.zadania = [], []
        self.telegram = mock.Mock(return_value=True)
        self.motor = mock.Mock(side_effect=AssertionError("test zavolal AI motor"))
        self.zaplaty = [mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"}), mock.patch.object(A, "_spusti", self.spustac), mock.patch.object(A, "_ma_apt", lambda: True),
                        mock.patch.object(A, "_mtime", lambda c: T0 - 7200 if c == A.stroj_sken_dopln.SUBOR_KONTROLA else None),
                        mock.patch.object(subprocess, "run", side_effect=AssertionError("test spustil skutočný príkaz")),
                        mock.patch.object(engine, "run_claude", self.motor), mock.patch.object(notify, "send_telegram", self.telegram),
                        mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("test sa pokúsil o spojenie von"))]
        for z in self.zaplaty:
            z.start()

    def tearDown(self):
        for z in reversed(self.zaplaty):
            z.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def spustac(self, argv, limit):
        self.prikazy.append((tuple(argv), limit))
        v = self.vystupy[{"apt": "zoznam", "apt-get": "nasucho"}[argv[0]]]
        if isinstance(v, BaseException):
            raise v
        return v

    def ai(self, text="Čaká niekoľko opráv."):
        def motor(zadanie):
            self.zadania.append(zadanie)
            return text
        return motor

    def analyza(self, motor=None, teraz=T0):
        return A.analyzuj(self.dir, motor=motor, teraz=teraz)

    def skupiny(self, a):
        return {s["kluc"]: [b["meno"] for b in s["baliky"]] for s in a["skupiny"]}


class TPravidla(_Zaklad):
    # ── A1 ──
    def test_01_triedenie_a_verdikt_restart(self):
        a = self.analyza()
        self.assertEqual(self.skupiny(a), {
            "bezpecnostne": ["libc6", "libssl3t64", "linux-image-6.8.0-111-generic", "linux-image-generic", "python3.12"],
            "restart": ["libc6", "linux-image-6.8.0-111-generic", "linux-image-generic"], "kancelaria": ["libssl3t64", "nginx", "python3.12"],
            "pozor": [], "ostatne": ["curl", "python3-apt"]})                           # modul jazyka (python3-apt) kancelária nepoužíva
        self.assertEqual([s["pocet"] for s in a["skupiny"]], [5, 3, 3, 0, 2]); self.assertEqual(a["cakaju"], 8)
        self.assertEqual((a["verdikt"]["kluc"], a["verdikt"]["text"]), ("restart", "Naplánuj si reštart"))
        self.assertIn("treba reštart počítača", " ".join(a["verdikt"]["dovody"])); self.assertIn("bezpečnostné opravy (5)", " ".join(a["verdikt"]["dovody"]))
        self.assertIn("reštart počítača", a["vypadok"]); self.assertIn("odhad", a["vypadok"])
        self.assertEqual([p["prikaz"] for p in a["prikazy"]], ["sudo apt update && sudo apt upgrade", "sudo reboot"])
        self.assertIn("Po aktualizácii reštartuj počítač", " ".join(a["postup"]))
        k = {b["meno"]: b for s in a["skupiny"] if s["kluc"] == "kancelaria" for b in s["baliky"]}
        self.assertIn("brána webu sa reštartuje sama", k["nginx"]["pozn"]); self.assertIn("po aktualizácii ju reštartuj", k["python3.12"]["pozn"])
        self.assertEqual((k["nginx"]["z"], k["nginx"]["na"]), ("1.24.0-2ubuntu7.5", "1.24.0-2ubuntu7.6"))
        r = {b["meno"]: b for s in a["skupiny"] if s["kluc"] == "restart" for b in s["baliky"]}
        self.assertEqual((r["linux-image-6.8.0-111-generic"]["z"], r["linux-image-6.8.0-111-generic"]["pozn"]), ("", "nový balík, ktorý aktualizácia doinštaluje"))
        self.assertTrue(a["nasucho"]["ok"]); self.assertEqual(a["nasucho"]["veta"], "")
        self.assertIn("Podľa zoznamu balíkov z ", a["zoznamy"]["veta"]); self.assertIn("pred 2 h", a["zoznamy"]["veta"]); self.assertIn("spusti sudo apt update", a["zoznamy"]["veta"])
        self.assertEqual(a["ai"], {"ok": False, "text": "", "dovod": "AI motor sa pri tomto behu nevolal"})

    def test_02_bezpecne_a_programy_kancelarie(self):
        self.vystupy = {"zoznam": (0, zoznam("curl", "python3-apt")), "nasucho": (0, nasucho(("curl", "python3-apt")))}
        a = self.analyza()
        self.assertEqual((a["verdikt"]["kluc"], a["verdikt"]["text"], a["cakaju"]), ("bezpecne", "Bezpečné spustiť kedykoľvek", 2))
        self.assertIn("žiadny", a["vypadok"]); self.assertEqual([p["prikaz"] for p in a["prikazy"]], ["sudo apt update && sudo apt upgrade"])
        self.vystupy = {"zoznam": (0, zoznam("curl", "nginx")), "nasucho": (0, nasucho(("curl", "nginx")))}
        a = self.analyza(teraz=T0 + 100)
        self.assertEqual(a["verdikt"]["kluc"], "bezpecne")                                   # brána webu sa reštartuje sama – bez reštartu počítača
        self.assertIn("do 1 minúty (odhad)", a["vypadok"]); self.assertIn("brána webu sa reštartuje sama", a["vypadok"])
        self.assertIn("Po aktualizácii: brána webu sa reštartuje sama", " ".join(a["postup"]))

    # ── A2 ──
    def test_03_odstranene_a_zadrzane_davaju_pozor(self):
        self.vystupy = {"zoznam": (0, zoznam("curl", "libc6", "nginx", "python3-apt")),
                        "nasucho": (0, nasucho(("curl", "libc6"), zadrzane=("nginx",), odlozene=("python3-apt",), odstranene=("stary-balik",)))}
        a = self.analyza()
        self.assertEqual((a["verdikt"]["kluc"], a["verdikt"]["text"]), ("pozor", "Pozor, najprv si prečítaj"))    # „pozor“ má prednosť pred reštartom
        s = self.skupiny(a)
        self.assertEqual(s["pozor"], ["stary-balik", "nginx"]); self.assertEqual(s["kancelaria"], [])     # zadržaný balík sa neinštaluje → nie je medzi programami
        self.assertEqual(s["restart"], ["libc6"]); self.assertEqual(s["ostatne"], ["curl", "python3-apt"])
        p = {b["meno"]: b["pozn"] for x in a["skupiny"] for b in x["baliky"]}
        self.assertIn("ODSTRÁNILA", p["stary-balik"]); self.assertIn("zadržal", p["nginx"]); self.assertIn("postupné zavádzanie", p["python3-apt"])
        d = " ".join(a["verdikt"]["dovody"])
        self.assertIn("odstránila 1 balík", d); self.assertIn("zadržal 1 balík", d)
        self.assertTrue(a["postup"][0].startswith("Zatiaľ neaktualizuj.")); self.assertIn("nedá sa odhadnúť", a["vypadok"])
        self.vystupy["nasucho"] = (0, nasucho(("curl",), odlozene=("python3-apt",)))        # len odložené postupným zavádzaním → nie „pozor“
        self.vystupy["zoznam"] = (0, zoznam("curl", "python3-apt"))
        self.assertEqual(self.analyza(teraz=T0 + 100)["verdikt"]["kluc"], "bezpecne")

    def test_04_nic_necaka(self):
        self.vystupy = {"zoznam": (0, "Listing...\n"), "nasucho": (0, nasucho())}
        a = self.analyza(self.motor)                                                       # motor sa pri prázdnom zozname nevolá
        self.assertEqual((a["verdikt"]["kluc"], a["verdikt"]["text"], a["cakaju"], a["vypadok"]), ("nic", "Nič netreba", 0, "žiadny"))
        self.assertEqual([s["pocet"] for s in a["skupiny"]], [0, 0, 0, 0, 0])
        self.assertEqual(a["ai"]["dovod"], "nič nečaká – nie je čo zhrnúť"); self.motor.assert_not_called()
        self.assertEqual([p["prikaz"] for p in a["prikazy"]], ["sudo apt update"])

    def test_05_citanie_vystupov_je_prisne(self):
        z = P.citaj_zoznam("Listing...\nWARNING: zvláštny riadok\nNeplatny_Balik/x 1 amd64 [upgradable from: 0]\nlibc6:i386/noble-security 2.39-1 i386 [upgradable from: 2.39-0]\n")
        self.assertEqual(z, {"libc6": {"z": "2.39-0", "na": "2.39-1", "bezp": True}})
        self.assertIsNone(P.citaj_nasucho("Inst curl [1] (2 x [amd64])\n"))                 # bez súhrnného riadku = neznáme znenie
        self.assertIsNone(P.citaj_nasucho(""))
        n = P.citaj_nasucho(nasucho(("curl",), zadrzane=("nginx", "git")))
        self.assertEqual((sorted(n["inst"]), n["zadrzane"], n["odstranene"], n["odlozene"]), (["curl"], ["nginx", "git"], [], []))
        self.assertEqual(P.kancelaria("python3-apt"), None); self.assertIsNotNone(P.kancelaria("libsqlite3-0")); self.assertIsNotNone(P.kancelaria("systemd-sysv"))
        self.assertEqual(set(P.VERDIKTY), {"nic", "bezpecne", "restart", "pozor"})


class TMotorAHistoria(_Zaklad):
    MENO = "stroj_aktualizacie_ai"

    # ── A3 ──
    def test_01_verdikt_urcuju_pravidla_nie_ai(self):
        self.vystupy["nasucho"] = (0, nasucho(("curl",), zadrzane=("nginx",)))
        a = self.analyza(self.ai("VERDIKT: Bezpečné spustiť kedykoľvek. Nič netreba, pokojne aktualizuj."))
        self.assertEqual((a["verdikt"]["kluc"], a["verdikt"]["text"]), ("pozor", "Pozor, najprv si prečítaj"))
        self.assertEqual(a["ai"], {"ok": True, "text": "VERDIKT: Bezpečné spustiť kedykoľvek. Nič netreba, pokojne aktualizuj.", "dovod": ""})
        t = A.sprava(a)
        self.assertIn("Verdikt: ⚠️ Pozor, najprv si prečítaj", t); self.assertIn("Zhrnutie AI: VERDIKT: Bezpečné", t)
        self.assertLess(t.index("Verdikt: ⚠️"), t.index("Zhrnutie AI"))
        dlhy = self.analyza(self.ai("slovo " * 900), teraz=T0 + 100)                        # dlhé zhrnutie sa skráti
        self.assertEqual(len(dlhy["ai"]["text"]), A.AI_ZNAKOV_MAX + 1); self.assertLessEqual(len(A.sprava(dlhy)), A.SPRAVA_MAX)

    # ── A4 ──
    def test_02_ai_zlyha_ostava_sprava_z_pravidiel(self):
        def padne(zadanie):
            raise RuntimeError("motor nejde")
        a = self.analyza(padne)
        self.assertEqual(a["verdikt"]["kluc"], "restart"); self.assertTrue(a["ok"])
        self.assertEqual((a["ai"]["ok"], a["ai"]["text"]), (False, "")); self.assertIn("AI motor nie je dostupný alebo zlyhal (RuntimeError)", a["ai"]["dovod"])
        self.assertNotIn("motor nejde", json.dumps(a, ensure_ascii=False))                 # text chyby motora sa neukladá
        self.assertIn("Zhrnutie AI chýba: AI motor nie je dostupný alebo zlyhal (RuntimeError)", A.sprava(a))

        def chyba_program(zadanie):                                                         # 20. 11. 2026: motor na stroji nie je → veta, nie názov chyby
            raise FileNotFoundError("claude")
        a = self.analyza(chyba_program)
        self.assertTrue(a["ok"]); self.assertEqual(a["ai"]["ok"], False)
        self.assertIn("AI motor nie je na tomto počítači nainštalovaný", a["ai"]["dovod"]); self.assertNotIn("FileNotFoundError", json.dumps(a, ensure_ascii=False))

        def neodpovie(zadanie):
            raise subprocess.TimeoutExpired("motor", 1)
        self.assertEqual(self.analyza(neodpovie, teraz=T0 + 100)["ai"]["dovod"], "AI motor neodpovedal v časovom limite")
        self.assertEqual(self.analyza(self.ai("  \n "), teraz=T0 + 200)["ai"]["dovod"], "AI motor vrátil prázdnu odpoveď")

    # ── A5 ──
    def test_03_do_ai_idu_len_nazvy_verzie_a_triedenie(self):
        self.vystupy["nasucho"] = (0, nasucho(("curl", "libc6", "python3.12"), zadrzane=("nginx",)))
        a = self.analyza(self.ai())
        self.assertEqual(len(self.zadania), 1)
        zadanie = self.zadania[0]
        self.assertEqual(zadanie, A.zadanie_ai(a)); self.assertTrue(zadanie.startswith(A.ZADANIE))
        udaje = zadanie[len(A.ZADANIE):].splitlines()
        self.assertEqual(udaje[:2], ["VERDIKT PRAVIDIEL: Pozor, najprv si prečítaj", "ČAKÁ BALÍKOV: %d" % a["cakaju"]])
        nazvy = {s["nazov"] for s in a["skupiny"]}
        for r in udaje[2:]:                                                               # každý ďalší riadok je skupina alebo „balík verzia -> verzia“
            m = re.match(r"^SKUPINA: (.+) \(\d+\)$", r)
            self.assertTrue((m and m.group(1) in nazvy) or re.match(r"^[a-z0-9][a-z0-9+.\-]* [A-Za-z0-9.+:~\-]+ -> [A-Za-z0-9.+:~\-]+$", r), r)
        self.assertIn("libc6 2.39-0ubuntu8.5 -> 2.39-0ubuntu8.6", udaje); self.assertIn("nginx 1.24.0-2ubuntu7.5 -> 1.24.0-2ubuntu7.6", udaje)
        for cudzie in (self.dir, self.tmp, "skeny-stroja", "Ubuntu:24.04", "noble", "amd64", "simulation", "sudo", "Podľa zoznamu", "odhad", os.path.basename(ROOT)):
            self.assertNotIn(cudzie, zadanie, cudzie)                                      # nič z kancelárie ani surový výstup príkazov
        vela = P.roztried({"balik-%03d" % i: {"z": "1", "na": "2", "bezp": False} for i in range(400)}, None)   # strop počtu balíkov v zadaní
        self.assertLessEqual(len(A.zadanie_ai(vela).splitlines()), A.AI_BALIKOV_MAX + 12); self.assertIn("… a ďalších 250", A.zadanie_ai(vela))

    def test_04_volanie_motora_sluzby_bez_nastrojov(self):
        self.motor.side_effect, self.motor.return_value = None, "Zhrnutie."
        with mock.patch.object(db, "load_settings", return_value={"ai": {"model": "m"}}):
            self.assertEqual(self.analyza(A.motor_sluzby(7))["ai"]["text"], "Zhrnutie.")
        self.assertEqual(self.motor.call_count, 1)
        self.assertEqual(self.motor.call_args.kwargs, {"ucel": "aktualizacie", "user_id": 7})   # predvolené = 0 nástrojov, žiadne čítanie súborov
        self.assertEqual(len(self.motor.call_args.args), 2); self.assertTrue(self.motor.call_args.args[0].startswith(A.ZADANIE))
        self.assertIn("aktualizacie", vysledky_ai.UCELY)

    # ── A6 ──
    def test_05_beh_nasucho_zlyha(self):
        for v, dovod in (((100, ""), "príkaz apt-get skončil chybou (kód 100)"), (subprocess.TimeoutExpired("apt-get", 1), "príkaz apt-get neodpovedal do %d s" % A.LIMIT_PRIKAZ),
                         (PermissionError(), "príkaz apt-get sa nedal spustiť (PermissionError)"), ((0, "nečakaný text\n"), "výstup behu nasucho má iné znenie, než analýza pozná")):
            self.vystupy = {"zoznam": (0, zoznam("curl", "nginx")), "nasucho": v}
            a = self.analyza(teraz=T0 + len(dovod))
            self.assertEqual(a["nasucho"], {"ok": False, "veta": "Beh nasucho sa nedal spustiť (%s) – analýza je len zo zoznamu čakajúcich balíkov; "
                                            "čo by sa odstránilo alebo zadržalo, sa preto nedá povedať." % dovod})
            self.assertEqual(a["verdikt"]["kluc"], "pozor")                               # „bezpečné“ sa bez behu nasucho nedá potvrdiť
            self.assertIn("Beh nasucho sa nedal spustiť", " ".join(a["verdikt"]["dovody"]))
            self.assertEqual(self.skupiny(a)["kancelaria"], ["nginx"]); self.assertIn("Beh nasucho sa nedal spustiť", A.sprava(a))
            self.assertEqual(a["vypadok"], "nedá sa odhadnúť – beh nasucho sa nedal spustiť"); self.assertTrue(a["postup"][0].startswith("Najprv si beh nasucho pozri sám"))
            self.assertEqual([p["prikaz"] for p in a["prikazy"]], ["apt-get -s --with-new-pkgs upgrade", "sudo apt update && sudo apt upgrade"])
            self.assertNotIn("Odstránené a zadržané", " ".join(a["postup"]))
        self.vystupy = {"zoznam": (0, zoznam("curl", "libc6")), "nasucho": (100, "")}
        self.assertEqual(self.analyza(teraz=T0 + 900)["verdikt"]["kluc"], "restart")

    # ── A7 ──
    def test_06_system_bez_apt_a_necitatelny_zoznam(self):
        with mock.patch.object(A, "_ma_apt", lambda: False):
            self.assertEqual(self.analyza(), {"ok": False, "error": A.NEDOSTUPNA})
            self.assertEqual(A.stav(self.dir), {"dostupna": False, "veta": A.NEDOSTUPNA, "posledna": None, "historia": [], "uchovava": A.ANALYZ_MAX})
        self.assertEqual(self.prikazy, [])
        for v, dovod in (((1, ""), "príkaz apt skončil chybou (kód 1)"), ((0, "čosi iné\n"), "zoznam čakajúcich balíkov má iné znenie, než analýza pozná"), (FileNotFoundError(), "program apt nie je nainštalovaný")):
            self.vystupy["zoznam"] = v
            self.assertEqual(self.analyza(), {"ok": False, "error": "Zoznam čakajúcich balíkov sa nedal prečítať (%s). Nič sa nezmenilo." % dovod})
        self.assertFalse(os.path.exists(os.path.join(self.dir, A.PODPRIECINOK)))           # nepodarená analýza sa neukladá
        self.assertIn("nie je kam uložiť", A.analyzuj("")["error"])

    # ── A8 ──
    def test_07_historia_ma_strop_a_stav_pre_obrazovku(self):
        self.assertEqual((A.stav(self.dir)["dostupna"], A.stav(self.dir)["posledna"]), (True, None))
        with mock.patch.object(A, "ANALYZ_MAX", 4):
            for i in range(7):
                self.analyza(teraz=T0 + i * 60)
            d = os.path.join(self.dir, A.PODPRIECINOK)
            mena = sorted(os.listdir(d))
            self.assertEqual(len(mena), 4); self.assertTrue(all(A.SUBOR_RE.match(m) for m in mena))
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, mena[0])).st_mode), 0o600); self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
            s = A.stav(self.dir)
        self.assertEqual((s["posledna"]["cas_ts"], len(s["historia"]), s["historia"][0]["verdikt"], s["historia"][0]["cakaju"]), (T0 + 360, 3, "restart", 8))
        with open(os.path.join(d, "cudzi-subor.txt"), "w", encoding="utf-8") as f:           # cudzí súbor v priečinku strop nemaže ani nečíta
            f.write("x")
        self.analyza(teraz=T0 + 900)
        self.assertIn("cudzi-subor.txt", os.listdir(d))
        log = citaj(self.dir, "sken.log").splitlines()[-1]
        self.assertIn("analyza aktualizacii verdikt=restart caka=8 bezpecnostne=5 restart=3 kancelaria=3 pozor=0 ostatne=2 nasucho=ano ai=nie", log)
        self.assertNotIn("libc6", log)

    # ── A11 ──
    def test_08_prikazy_pevny_zoznam_len_simulacia(self):
        self.analyza()
        self.assertEqual(self.prikazy, [(("apt", "list", "--upgradable"), A.LIMIT_PRIKAZ), (("apt-get", "-s", "--with-new-pkgs", "upgrade"), A.LIMIT_PRIKAZ)])
        self.assertEqual(set(A.PRIKAZY), {"zoznam", "nasucho"}); self.assertEqual(A.PRIKAZY["nasucho"][:2], ("apt-get", "-s"))
        self.assertEqual(A.PROSTREDIE["LC_ALL"], "C")
        for z in self.zaplaty[1:5]:                                                        # skutočný spúšťač: bez shellu, bez vstupu, vlastné prostredie
            z.stop()
        try:
            with mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=0, stdout="Listing...\n")) as run:
                self.assertEqual(A._spusti(["apt", "list", "--upgradable"], 5), (0, "Listing...\n"))
            k = run.call_args.kwargs
            self.assertEqual((run.call_args.args[0], k["shell"], k["stdin"], k["timeout"], k["env"]), (["apt", "list", "--upgradable"], False, subprocess.DEVNULL, 5, A.PROSTREDIE))
        finally:
            for z in self.zaplaty[1:5]:
                z.start()
        zdroj = citaj(ROOT, "src", "modules", "stroj_aktualizacie.py")
        for zakazane in ('"update"', '"install"', '"remove"', '"dist-upgrade"', '"full-upgrade"', '"autoremove"', '"dpkg"', '"sudo"'):
            self.assertNotIn(zakazane, zdroj, zakazane)                                    # žiadny príkaz, ktorý by niečo menil


class TRozhranie(_Zaklad):
    MENO = "stroj_aktualizacie_api"

    def setUp(self):
        super().setUp()
        helpers.redirect_audit_log()
        helpers.tmp_db(self.MENO)
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        self.conn.commit()
        self.cas = {"t": float(T0)}
        routes_stroj._stav.update(posledny=0.0, analyza=0.0, analyza_tg=0.0)
        self.motor.side_effect, self.motor.return_value = None, "Čaká niekoľko opráv, po nich treba reštart."
        self.navyse = [mock.patch.dict(db.LOCAL_DEFAULTS, {"stroj.priecinok": self.dir}), mock.patch.object(routes_stroj, "_cas", lambda: self.cas["t"]),
                       mock.patch.object(routes_stroj, "_spusti_sken", side_effect=AssertionError("analýza nesmie spustiť sken"))]
        for z in self.navyse:
            z.start()

    def tearDown(self):
        for z in reversed(self.navyse):
            z.stop()
        self.conn.close()
        super().tearDown()

    def zaznam(self, akcia):
        return [dict(r) for r in self.conn.execute("SELECT actor, ok, detail FROM audit_log WHERE action=? ORDER BY id", (akcia,))]

    # ── A9 ──
    def test_01_pristup_limit_a_zaznam(self):
        for h in (_H("user"), _H("admin", via="token")):
            self.assertEqual(h.post(action="analyza"), (403, {"ok": False, "error": "forbidden"}))
            self.assertEqual(h.post(action="analyza_tg")[0], 403)
        self.assertEqual((self.prikazy, self.motor.call_count), ([], 0))
        self.assertEqual(_H().post(action="cosi")[0], 400)
        stroj_stav.uloz(dict(sken(), cas_ts=T0), stroj_stav.nastavenia(db.LOCAL_DEFAULTS), "tlacidlo")
        kod, d = _H().post(action="analyza")
        self.assertEqual((kod, d["ok"], d["analyza_vysledok"]), (200, True, {"ok": True, "veta": "Analýza prebehla. Na počítači sa nič nezmenilo."}))
        p = d["aktualizacie"]["posledna"]
        self.assertEqual((p["verdikt"]["kluc"], p["cakaju"], p["ai"]["ok"], p["ai"]["text"], p["cas_ts"]), ("restart", 8, True, "Čaká niekoľko opráv, po nich treba reštart.", T0))
        self.assertEqual(self.motor.call_args.kwargs, {"ucel": "aktualizacie", "user_id": 1}); self.assertEqual(len(self.prikazy), 2)
        z = self.zaznam("stroj_analyza")
        self.assertEqual((len(z), z[0]["ok"]), (1, 1))
        self.assertEqual(z[0]["detail"], "verdikt: Naplánuj si reštart; caka=8 bezpecnostne=5 restart=3 kancelaria=3 pozor=0 ostatne=2 nasucho=ano; zhrnutie AI: áno")
        for meno in VSETKY:
            self.assertNotIn(meno, z[0]["detail"])                                         # v zázname sú len počty
        # limit: najviac raz za minútu (aj po reštarte služby – čas nesie posledná analýza)
        self.cas["t"] = T0 + 20
        self.assertEqual(_H().post(action="analyza"), (429, {"ok": False, "error": "Analýza sa dá spustiť najviac raz za minútu – skús to o 40 s."}))
        routes_stroj._stav["analyza"] = 0.0
        self.assertEqual(_H().post(action="analyza")[0], 429)
        self.assertEqual(len(self.prikazy), 2)
        self.cas["t"] = T0 + 61
        self.assertEqual(_H().post(action="analyza")[0], 200); self.assertEqual(len(self.prikazy), 4)
        # obrazovka: GET nesie poslednú analýzu a značku pri úkone; nič nespúšťa
        d = _H().get()[1]
        self.assertEqual((d["aktualizacie"]["dostupna"], d["aktualizacie"]["posledna"]["cas_ts"], len(d["aktualizacie"]["historia"])), (True, T0 + 61, 1))
        self.assertEqual(len(self.prikazy), 4)
        # nepodarená analýza: veta, záznam s ok=0, nič sa neuloží
        self.cas["t"] = T0 + 200
        self.vystupy["zoznam"] = (1, "")
        kod, d = _H().post(action="analyza")
        self.assertEqual((kod, d["analyza_vysledok"]["ok"]), (200, False)); self.assertIn("Zoznam čakajúcich balíkov sa nedal prečítať", d["analyza_vysledok"]["veta"])
        self.assertEqual((self.zaznam("stroj_analyza")[-1]["ok"], self.zaznam("stroj_analyza")[-1]["detail"]), (0, "analýza sa nepodarila"))
        self.assertEqual(d["aktualizacie"]["posledna"]["cas_ts"], T0 + 61)
        with mock.patch.dict(db.LOCAL_DEFAULTS, {"stroj.priecinok": ""}):
            self.assertEqual(_H().post(action="analyza")[0], 409)

    def test_02_znacka_pri_ukone_aktualizuj_system(self):
        s = sken()
        s["system"]["aktualizacie"] = {"cakaju": 5, "bezpecnostne": 2, "stav_ts": T0 - 3600, "kontrola_ts": T0 - 3600, "automaticke": True, "restart_ts": None, "restart_kvoli": []}
        stroj_stav.uloz(dict(s, cas_ts=T0), stroj_stav.nastavenia(db.LOCAL_DEFAULTS), "tlacidlo")
        u = [x for x in _H().get()[1]["ukony"] if x["ukon"] == "Aktualizuj systém"]
        self.assertEqual((len(u), u[0].get("analyza")), (1, True))

    # ── A10 ──
    def test_03_telegram_cez_poistku_a_vypinac(self):
        self.assertEqual(_H().post(action="analyza_tg")[1]["analyza_vysledok"], {"ok": False, "veta": "Zatiaľ nie je žiadna analýza – najprv stlač „Analyzuj aktualizácie“."})
        self.cas["t"] = T0 + 100
        self.assertEqual(_H().post(action="analyza")[0], 200)
        kod, d = _H().post(action="analyza_tg")                                            # prostredie testov: OFFICE_AI_NOTIFY=0 → nič neodíde
        self.assertEqual((kod, d["analyza_vysledok"]), (200, {"ok": False, "veta": "Správa neodišla: odosielanie správ je vypnuté (OFFICE_AI_NOTIFY=0)."}))
        self.telegram.assert_not_called(); self.assertIsNone(d["aktualizacie"]["posledna"]["odoslane"])
        self.assertEqual(self.zaznam("stroj_analyza_tg")[-1]["ok"], 0)
        self.cas["t"] = T0 + 130
        self.assertEqual(_H().post(action="analyza_tg")[0], 429)                           # limit platí aj pre odoslanie
        db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": "424242"}, 1)
        self.conn.commit()
        with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "1"}), mock.patch.object(notify, "_token", return_value=None):   # odoslanie ostáva nahradené záchytom
            self.cas["t"] = T0 + 200
            with mock.patch.object(comm_firewall, "posud_system", return_value={"allowed": False, "reason": "skúška"}) as posudok:
                self.assertEqual(_H().post(action="analyza_tg")[1]["analyza_vysledok"], {"ok": False, "veta": "Správa neodišla: poistka komunikácie správu zamietla (skúška)."})
            self.assertEqual(posudok.call_args.args[1:], ("stroj", "tg", "424242", "stroj_analyza_aktualizacii")); self.telegram.assert_not_called()
            self.cas["t"] = T0 + 300
            kod, d = _H().post(action="analyza_tg")                                        # cez skutočnú poistku: chat správcu
            self.assertEqual(d["analyza_vysledok"]["ok"], True); self.assertIn("odišla správcovi na Telegram", d["analyza_vysledok"]["veta"])
            self.assertEqual(self.telegram.call_count, 1)
            a = self.telegram.call_args
            self.assertEqual((a.args[0], a.args[1], a.kwargs), (A.sprava(dict(d["aktualizacie"]["posledna"], odoslane=None)), 1, {}))
            self.assertTrue(a.args[0].startswith("🔍 Analýza aktualizácií systému\n")); self.assertIn("Verdikt: 🟠 Naplánuj si reštart", a.args[0])
            self.assertIn("Zhrnutie AI: Čaká niekoľko opráv", a.args[0]); self.assertIn("sudo apt update && sudo apt upgrade\nsudo reboot", a.args[0])
            self.assertEqual(d["aktualizacie"]["posledna"]["odoslane"]["cas_ts"], T0 + 300)
            r = self.conn.execute("SELECT actor, ok, detail FROM audit_log WHERE action='comm_system' ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual((r["actor"], r["ok"]), ("stroj", 1)); self.assertIn("akcia=stroj_analyza_aktualizacii kanal=tg", r["detail"]); self.assertIn("chat správcu", r["detail"])
            self.assertEqual(self.zaznam("stroj_analyza_tg")[-1], {"actor": "ui", "ok": 1, "detail": "analýza odoslaná správcovi"})
            self.cas["t"] = T0 + 320
            routes_stroj._stav["analyza_tg"] = 0.0
            self.assertEqual(_H().post(action="analyza_tg")[0], 429); self.assertEqual(self.telegram.call_count, 1)   # čas odoslania nesie súbor analýzy
        self.assertEqual(stroj_upozornenia.AKCIA, "stroj_upozornenie")                    # upozornenia stroja ostávajú pod svojím názvom


from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402 – jazyková vrstva (22. 11. 2026): ui/m/m_stroj.js volá Tx() a I18N

NODE = VRSTVA + r"""
const fs = require('fs'), vm = require('vm');
const U = JSON.parse(fs.readFileSync(0, 'utf8')), UI = process.env.UI, out = { plna: {}, mobil: {} };
const tik = () => new Promise(r => setTimeout(r, 0));
function plna(odpoved) {
  const root = { innerHTML: '' }, h = {}, volania = [];
  const box = { console, setTimeout, document: { getElementById: id => id === 'strojPohlad' ? root : null, addEventListener: (t, f) => { h[t] = f; } }, renderRail() {},
    fetch: async (url, opt) => { volania.push(opt && opt.body ? JSON.parse(opt.body) : url);
      return { status: 200, json: async () => url === '/api/auth/me' ? { ok: true, user: { role: 'admin' } } : opt && opt.method === 'POST' ? odpoved : U.restart }; } };
  box.window = box;
  Object.assign(box, i18nVrstva(UI));   // 22. 11. 2026 (krok 2d): ui/stroj.js volá Tx() a I18N
  vm.runInNewContext(fs.readFileSync(UI + '/stroj.js', 'utf8'), box, 'stroj.js');
  return { root, volania, S: box.Stroj, klik: async akcia => { h.click({ target: { closest: s => s === '[data-str-an]' ? { getAttribute: () => akcia } : null } }); for (let i = 0; i < 5; i++) await tik(); } };
}
class Prvok {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ''; this.t = text == null ? '' : String(text); this.deti = []; this.disabled = false; }
  append(...xs) { for (const x of xs) this.deti.push(typeof x === 'string' ? new Prvok('#text', '', x) : x); }
  set textContent(v) { this.deti = []; this.t = v == null ? '' : String(v); }
  get textContent() { return [this.t, ...this.deti.map(d => d.textContent)].filter(Boolean).join(' '); }
  vsetky(von = []) { von.push(this); for (const d of this.deti) d.vsetky(von); return von; }
}
function mobil(odpoved) {
  const screens = {}, s = { cesty: [], toasty: [] };
  const M = { el: (t, c, x) => new Prvok(t, c, x), btn: (c, x, f) => { const b = new Prvok('button', c, x); b.tap = f; return b; },
    api: async (cesta, telo) => { s.cesty.push(telo === undefined ? cesta : telo); return telo === undefined ? U.restart : odpoved; },
    toast: t => { s.toasty.push(t); }, st: { user: { role: 'admin' }, cur: 'stroj' }, screen: (k, d) => { screens[k] = d; } };
  vm.runInNewContext(fs.readFileSync(UI + '/m/m_stroj.js', 'utf8'), Object.assign({ M, console, Set }, i18nVrstva(UI)), 'm_stroj.js');
  s.kresli = d => { const main = new Prvok('main'); M.stroj.kresli(main, d, ''); s.main = main; return main; };
  s.tlacidlo = text => s.main.vsetky().find(x => x.tag === 'button' && x.t.includes(text));
  return s;
}
(async () => {
  let p = plna(U.po_analyze); await tik(); await tik();
  for (const k of ['restart', 'bez_apt', 'bez_analyzy', 'pozor', 'nenastavene']) out.plna[k] = p.S.html(U[k]);
  p.root.innerHTML = p.S.view(); await p.S.mount(); await tik();
  await p.klik('analyza'); out.plna.volania = p.volania.filter(x => typeof x === 'object'); out.plna.po_kliku = p.root.innerHTML;
  p = plna({ ok: false, error: 'Analýza sa dá spustiť najviac raz za minútu – skús to o 40 s.' }); await tik(); await tik();
  p.root.innerHTML = p.S.view(); await p.S.mount(); await tik(); await p.klik('analyza_tg'); out.plna.chyba = p.root.innerHTML; out.plna.volania_tg = p.volania.filter(x => typeof x === 'object');
  let m = mobil(U.po_analyze);
  for (const k of ['restart', 'bez_apt', 'bez_analyzy', 'pozor', 'nenastavene']) { const main = m.kresli(U[k]); out.mobil[k] = main.textContent; out.mobil[k + '_tlacidla'] = main.vsetky().filter(x => x.tag === 'button').map(x => x.t); }
  m.kresli(U.restart); out.mobil.rozbalitelne = m.main.vsetky().filter(x => x.tag === 'details').length;
  await m.tlacidlo('Analyzuj aktualizácie').tap(); out.mobil.cesty = m.cesty; out.mobil.toasty = m.toasty; out.mobil.po_tuknuti = m.main.textContent;
  m = mobil({ ok: true, analyza_vysledok: { ok: false, veta: 'Správa neodišla: skúška.' }, aktualizacie: U.restart.aktualizacie, nastavene: true });
  m.kresli(U.restart); await m.tlacidlo('Pošli mi na Telegram').tap(); out.mobil.cesty_tg = m.cesty; out.mobil.toasty_tg = m.toasty;
  console.log(JSON.stringify(out));
})().catch(x => { console.error(x); process.exit(1); });
"""


@unittest.skipUnless(shutil.which("node"), "program node nie je nainštalovaný")
class TObrazovky(_Zaklad):
    MENO = "stroj_aktualizacie_ui"

    # ── A12 ──
    def test_01_obrazovky_v_node(self):
        local = {"stroj.priecinok": self.dir}
        s = sken()
        s["system"]["aktualizacie"] = {"cakaju": 8, "bezpecnostne": 5, "stav_ts": T0 - 3600, "kontrola_ts": T0 - 3600, "automaticke": True, "restart_ts": None, "restart_kvoli": []}
        stroj_stav.uloz(dict(s, cas_ts=T0), stroj_stav.nastavenia(local), "tlacidlo")
        U = {"bez_analyzy": stroj_stav.prehlad(local, T0 + 5), "nenastavene": stroj_stav.prehlad({}, T0 + 5)}
        with mock.patch.object(A, "_ma_apt", lambda: False):
            U["bez_apt"] = stroj_stav.prehlad(local, T0 + 5)
        self.analyza(self.ai("Čakajú opravy <b>jadra</b> & knižníc."), teraz=T0)
        A.posli(self.dir, T0 + 30, odosli=lambda t: (True, ""))
        U["restart"] = stroj_stav.prehlad(local, T0 + 40)
        self.vystupy["nasucho"] = (100, "")
        self.vystupy["zoznam"] = (0, zoznam("curl", "nginx"))
        self.analyza(teraz=T0 + 100)
        U["pozor"] = stroj_stav.prehlad(local, T0 + 110)
        U["po_analyze"] = dict(U["pozor"], analyza_vysledok={"ok": True, "veta": "Analýza prebehla. Na počítači sa nič nezmenilo."})
        skript = os.path.join(self.tmp, "obrazovky.js")
        with open(skript, "w", encoding="utf-8") as f:
            f.write(NODE)
        for z in self.zaplaty:                                                             # node je skutočný podproces; záchyty príkazov systému už netreba
            z.stop()
        try:
            r = subprocess.run(["node", skript], input=json.dumps(U), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        finally:
            for z in self.zaplaty:
                z.start()
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        o = json.loads(r.stdout)
        p, m = o["plna"], o["mobil"]
        # plná verzia
        h = p["restart"]
        self.assertIn("Analýza aktualizácií systému", h); self.assertIn('data-str-an="analyza">🔍 Analyzuj aktualizácie</button>', h)
        self.assertIn('data-str-an="analyza">🔍 Najprv analyzuj aktualizácie</button>', h)        # pri úkone „Aktualizuj systém“
        self.assertLess(h.index("Aktualizuj systém"), h.index("Najprv analyzuj aktualizácie")); self.assertLess(h.index("Čo treba spraviť"), h.index("Analýza aktualizácií systému</div>"))
        self.assertIn("🟠 Verdikt: Naplánuj si reštart", h); self.assertIn("str-zhr-pozor", h); self.assertIn("Verdikt určujú pevné pravidlá, nie AI.", h)
        self.assertIn("<summary><b>Bezpečnostné opravy: 5</b></summary>", h); self.assertIn("<summary><b>Jadro systému a základné knižnice: 3</b></summary>", h)
        self.assertIn("Odstránené a zadržané balíky: 0", h); self.assertEqual(h.count("<details"), 4)
        self.assertIn("<code>libc6</code> 2.39-0ubuntu8.5 → 2.39-0ubuntu8.6", h); self.assertIn("Odhad výpadku", h)
        self.assertIn('data-str-kopia="sudo apt update &amp;&amp; sudo apt upgrade"', h); self.assertIn('data-str-kopia="sudo reboot"', h)
        self.assertIn("Čakajú opravy &lt;b&gt;jadra&lt;/b&gt; &amp; knižníc.", h); self.assertNotIn("<b>jadra", h)        # text AI je vždy len text
        self.assertIn("Podľa zoznamu balíkov z ", h); self.assertIn('data-str-an="analyza_tg">📨 Pošli mi na Telegram</button>', h); self.assertIn("Naposledy odoslaná ", h)
        self.assertNotIn("data-str-an=\"aktualizuj", h); self.assertNotIn("Spustiť aktualizáciu", h)                    # tlačidlo, ktoré aktualizáciu spustí, neexistuje
        h = p["pozor"]
        self.assertIn("⚠️ Verdikt: Pozor, najprv si prečítaj", h); self.assertIn("str-zhr-zle", h); self.assertIn("⚠️ Beh nasucho sa nedal spustiť (príkaz apt-get skončil chybou (kód 100))", h)
        self.assertIn("Zhrnutie AI chýba: AI motor sa pri tomto behu nevolal.", h); self.assertIn("Predošlé analýzy (uchováva sa posledných 30)", h); self.assertIn("🟠 Naplánuj si reštart · čakalo 8", h)
        self.assertIn(A.NEDOSTUPNA, p["bez_apt"]); self.assertNotIn("data-str-an", p["bez_apt"]); self.assertIn("str-sivy", p["bez_apt"])
        self.assertIn("Zatiaľ žiadna analýza.", p["bez_analyzy"]); self.assertIn('data-str-an="analyza"', p["bez_analyzy"]); self.assertNotIn("analyza_tg", p["bez_analyzy"])
        self.assertNotIn("Analýza aktualizácií systému", p["nenastavene"])
        self.assertEqual((p["volania"], p["volania_tg"]), ([{"action": "analyza"}], [{"action": "analyza_tg"}]))
        self.assertIn('<div class="str-sprava">Analýza prebehla. Na počítači sa nič nezmenilo.</div>', p["po_kliku"]); self.assertIn("⚠️ Verdikt: Pozor", p["po_kliku"])
        self.assertIn('<div class="str-sprava">⚠️ Analýza sa dá spustiť najviac raz za minútu – skús to o 40 s.</div>', p["chyba"])
        # mobil
        t = m["restart"]
        for cast in ("Analýza aktualizácií systému", "🟠 Verdikt: Naplánuj si reštart", "Bezpečnostné opravy: 5", "libc6 2.39-0ubuntu8.5 → 2.39-0ubuntu8.6", "Odhad výpadku", "Odporúčaný postup",
                     "sudo apt update && sudo apt upgrade", "Zhrnutie AI", "Čakajú opravy <b>jadra</b> & knižníc.", "Podľa zoznamu balíkov z ", "Naposledy odoslaná ", "Odstránené a zadržané balíky: 0"):
            self.assertIn(cast, t, cast)
        self.assertEqual([x for x in m["restart_tlacidla"] if "Kopírovať" not in x], ["🔍 Najprv analyzuj aktualizácie", "🔍 Analyzuj aktualizácie", "📨 Pošli mi na Telegram", "🔄 Skenovať teraz"])
        self.assertEqual(m["rozbalitelne"], 4)
        self.assertIn("⚠️ Verdikt: Pozor, najprv si prečítaj", m["pozor"]); self.assertIn("Zhrnutie AI chýba: AI motor sa pri tomto behu nevolal.", m["pozor"]); self.assertIn("Predošlé analýzy", m["pozor"])
        self.assertIn(A.NEDOSTUPNA, m["bez_apt"]); self.assertEqual([x for x in m["bez_apt_tlacidla"] if "nalyz" in x or "Telegram" in x], [])
        self.assertIn("Zatiaľ žiadna analýza.", m["bez_analyzy"]); self.assertNotIn("📨 Pošli mi na Telegram", m["bez_analyzy_tlacidla"])
        self.assertNotIn("Analýza aktualizácií systému", m["nenastavene"])
        self.assertEqual((m["cesty"], m["toasty"]), ([{"action": "analyza"}], ["Analýza prebehla. Na počítači sa nič nezmenilo."])); self.assertIn("⚠️ Verdikt: Pozor", m["po_tuknuti"])
        self.assertEqual((m["cesty_tg"], m["toasty_tg"]), ([{"action": "analyza_tg"}], ["⚠️ Správa neodišla: skúška."]))

    # ── A13 ──
    def test_02_cistota_suborov(self):
        cesty = ("src/modules/stroj_akt_pravidla.py", "src/modules/stroj_aktualizacie.py", "src/api/routes_stroj.py", "tests/test_stroj_aktualizacie.py", "ui/stroj.js", "ui/m/m_stroj.js")
        for rel in cesty:
            text = citaj(ROOT, rel)
            self.assertIsNone(re.search(r"(?<!\d)\d{9,13}(?!\d)", text), rel)
            self.assertNotIn("/" + "home/", text, rel); self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", text), rel)
            self.assertIsNone(re.search(r"(?<!\d)(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+", text), rel)
            self.assertLessEqual(len(text.splitlines()), 800, rel)
            if rel.startswith("src/"):
                self.assertIsNone(re.search(r"shell\s*=\s*True|os\.system|popen", text, re.I), rel)
        css = citaj(ROOT, "ui", "m", "m.css")
        nove = css[css.index("analýza aktualizácií (20. 11. 2026)"):]
        self.assertNotIn("var(", nove); self.assertIn(".m-str-an-sk", nove)                 # mobil: nové štýly bez premenných
        self.assertLessEqual(len(citaj(ROOT, "src", "modules", "stroj_stav.py").splitlines()), 800)


if __name__ == "__main__":
    unittest.main()
