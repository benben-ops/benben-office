"""Hardvér a systém – kroky 7 a 8 plánu v2 (src/modules/stroj_sken_dopln.py, stroj_ukony.py; dlaždica Portálu; obrazovky).
Testy NEČÍTAJÚ skutočný stroj: náhradný koreň súborového systému, náhradný spúšťač príkazov, vymyslené skeny v dočasnom priečinku.
Program Claude sa nespúšťa nikdy; nič sa neposiela.
U1 verzia programu Claude z cieľa odkazu, bez spustenia          U2 aktualizácie systému: sú / nie sú / súbory chýbajú / iný systém / iné znenie
U3 čakajúci reštart a odkedy sa čaká (prenos medzi skenmi)       U4 čas behu, synchronizácia času, teplota
U5 zmeny na stroji čitateľne                                     U6 platnosť prihlásenia: hranice 7 dní / 1 deň / po vypršaní / bez údaja
U7 „Čo treba spraviť“: každý úkon + prázdny zoznam               U8 dlaždica Portálu: správca / nesprávca / bez skenu / starý sken / chybný súbor
U9 obrazovky v node (plná, mobil, Portál)                        U10 čistota nových súborov"""
import datetime
import json
import os
import re
import shutil
import stat
import subprocess
import time
import unittest
from unittest import mock

from tests import helpers
from tests.stroj_obrazovky_node import SKRIPT
from tests.test_stroj_sken import Prikazy, fyzicky, strom
from tests.test_stroj_stav import PRAHY, T0, riadok, sken
from src.modules import ai_motor_stav, portal, stroj_sken, stroj_sken_dopln as dopln, stroj_stav, stroj_ukony
from src.store import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GB = 1024 ** 3
DEN = 86400
AKT = "/var/lib/update-notifier/updates-available"
RESTART = "/var/run/reboot-required"
SU_AJ_BEZP = "\nExpanded Security Maintenance for Applications is not enabled.\n\n15 updates can be applied immediately.\n11 of these updates are standard security updates.\nTo see these additional updates run: apt list --upgradable\n\n66 additional security updates can be applied with ESM Apps.\n"
PORTAL_NODE = r"""
const fs = require('fs'), vm = require('vm');
const U = JSON.parse(fs.readFileSync(0, 'utf8')), prvky = {};
const el = id => (prvky[id] = prvky[id] || { innerHTML: '', textContent: '', hidden: true });
const box = { console, setTimeout, clearTimeout, encodeURIComponent, location: { search: '', protocol: 'https:', hostname: 'x.test', pathname: '/portal', href: '' },
  history: { replaceState() {} }, localStorage: { setItem() {} }, sessionStorage: { setItem() {} },
  document: { getElementById: el, addEventListener() {}, title: '' },
  fetch: async url => ({ status: 200, json: async () => url === '/api/portal' ? U : { user: { name: 'T' } } }) };
box.window = box;
vm.runInNewContext(fs.readFileSync(process.env.UI + '/assets/i18n.js', 'utf8'), box, 'i18n.js');   // jazyková vrstva (22. 11. 2026): stránka ju načíta pred portal_page.js
vm.runInNewContext(fs.readFileSync(process.env.UI + '/portal_page.js', 'utf8'), box, 'portal_page.js');
setTimeout(() => { console.log(JSON.stringify({ grid: el('ppGrid').innerHTML })); }, 50);
"""


def citaj(*cesta):
    with open(os.path.join(*cesta), encoding="utf-8") as f:
        return f.read()


def den_ts(o_dni):
    """Koniec dňa, ktorý je `o_dni` dní po dni skenu T0 (miestny čas)."""
    d = datetime.date.fromtimestamp(T0) + datetime.timedelta(days=o_dni)
    return int(time.mktime((d.year, d.month, d.day, 23, 59, 59, 0, 0, -1)))


def vyh(zmena=None, teraz=T0, prahy=None):
    s = sken()
    if zmena:
        zmena(s)
    return stroj_stav.vyhodnot(s, prahy or PRAHY, teraz)


def akt(**k):
    a = {"cakaju": 0, "bezpecnostne": 0, "stav_ts": T0 - 3600, "kontrola_ts": T0 - 3600, "automaticke": True, "restart_ts": None, "restart_kvoli": []}
    a.update(k)
    return a


class TStrojUkony(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "stroj_ukony")
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.koren, self.inst, self.dir = os.path.join(self.tmp, "koren"), os.path.join(self.tmp, "inst"), os.path.join(self.tmp, "skeny-stroja")
        os.makedirs(self.koren); os.makedirs(self.inst)
        self.local = {"stroj.priecinok": self.dir}
        self.nast = stroj_stav.nastavenia(self.local)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def zber(self, subory=None, bez=(), prikazy=None, ktory=None, casy=None, **cfg):
        shutil.rmtree(self.koren); os.makedirs(self.koren)
        s = fyzicky(); s.update(subory or {})
        for k in bez:
            s.pop(k, None)
        strom(self.koren, s)
        for cesta, ts in dict({AKT: T0 - 3600, "/var/lib/apt/periodic/update-success-stamp": T0 - 3600}, **(casy or {})).items():
            if cesta in s:
                os.utime(os.path.join(self.koren, cesta.lstrip("/")), (ts, ts))
        self.p = prikazy or Prikazy()
        programy = {n: "/usr/bin/" + n for n in ("python3", "git", "tmux", "unzip", "bun", "systemctl", "claude")}
        programy.update(ktory or {})
        c = {"instalacia": self.inst, "ucet": "tester", "jadra": 4, "architektura": "x86_64", "jednotky": {"sluzba": "", "casovace": [], "zaloha": ""}}
        c.update(cfg)
        disk = {"zariadenie": 1, "velkost": 100 * GB, "volne": 40 * GB, "obsadene": 60 * GB, "inody": 1000, "inody_volne": 250}
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("v teste sa nesmie spustiť žiadny skutočný príkaz")):
            return stroj_sken.zber(c, koren=self.koren, spustac=self.p, disk=lambda cesta: dict(disk), ktory=programy.get, spoj=lambda port: True, teraz=T0)

    # ── U1 ──
    def test_u1_verzia_claude_z_odkazu_bez_spustenia(self):
        verzia = os.path.join(self.tmp, "share", "versions", "2.1.300")
        os.makedirs(os.path.dirname(verzia)); os.makedirs(os.path.join(self.tmp, "bin"))
        with open(verzia, "w") as f:
            f.write("toto nie je program – test ho nesmie čítať ani spustiť")
        odkaz = os.path.join(self.tmp, "bin", "claude")
        os.symlink(verzia, odkaz)
        s = self.zber(ktory={"claude": odkaz}, centrala={"ma": True, "plati_do": ""})
        self.assertEqual(s["programy"]["claude"], {"pritomny": True, "cesta": odkaz, "verzia": "2.1.300"})
        self.assertTrue(self.p.volania)
        for argv, _limit in self.p.volania:                                           # záznam volaní: program Claude sa nespustil ani raz
            self.assertNotIn("claude", " ".join(argv)); self.assertIn(os.path.basename(argv[0]), stroj_sken.PRIKAZY)
        self.assertNotIn("claude", stroj_sken.PRIKAZY)
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        r = riadok(v, "Claude")
        self.assertEqual((r["hodnota"], r["stav"], r["prikaz"], r["novsia"]), ("2.1.300", "info", "claude update", stroj_ukony.NEOVERUJE))
        self.assertIn("nespúšťa", r["veta"]); self.assertIn("najprv centrálu vypni", r["poznamka"])   # na počítači s centrálou nie holý príkaz
        self.assertEqual(stroj_stav.profil_zo_skenu(s, stroj_stav.verdikt(s))["programy"]["claude"]["verzia"], "2.1.300")   # zmena verzie sa dostane do zmien na stroji
        bez = self.zber(ktory={"claude": odkaz})                                       # inštalácia bez centrály: príkaz bez upozornenia
        self.assertNotIn("poznamka", riadok(stroj_stav.vyhodnot(bez, PRAHY, T0), "Claude"))
        s = self.zber()                                                                # iný spôsob inštalácie (nie odkaz do priečinka verzií)
        self.assertIsNone(s["programy"]["claude"]["verzia"])
        r = riadok(stroj_stav.vyhodnot(s, PRAHY, T0), "Claude")
        self.assertEqual((r["hodnota"], r["stav"]), ("nainštalovaný (verzia sa bez spustenia nedá zistiť)", "info"))
        stary = sken(); stary["programy"]["claude"] = {"pritomny": True, "cesta": "/usr/bin/claude", "verzia": None}   # starší sken bez údaja o inštalácii
        self.assertIn("Ak na tomto počítači beží centrála", riadok(stroj_stav.vyhodnot(stary, PRAHY), "Claude")["poznamka"])
        for zle in (os.path.join(self.tmp, "share", "ine", "2.1.300"), os.path.join(self.tmp, "share", "versions", "najnovsia"), "", None):
            self.assertIsNone(dopln.verzia_z_odkazu(zle), zle)
        self.assertEqual(riadok(vyh(lambda x: x["programy"].update(claude={"pritomny": False})), "Claude")["hodnota"], "nenájdený")
        bun, git = riadok(v, "bun"), riadok(v, "git")
        self.assertEqual((bun["prikaz"], bun["novsia"], git["novsia"], "prikaz" in git), ("bun upgrade", stroj_ukony.NEOVERUJE, stroj_ukony.SO_SYSTEMOM, False))

    # ── U2 ──
    def test_u2_aktualizacie_systemu(self):
        s = self.zber({AKT: SU_AJ_BEZP}, casy={AKT: T0 - 7200, "/var/lib/apt/periodic/update-success-stamp": T0 - 3600})
        a = s["system"]["aktualizacie"]
        self.assertEqual((a["cakaju"], a["bezpecnostne"], a["stav_ts"], a["kontrola_ts"], a["automaticke"], a["restart_ts"]), (15, 11, T0 - 7200, T0 - 3600, True, None))   # ESM riadok sa neráta
        self.assertFalse([k for k in s["nezistene"] if k.startswith("aktualizacie.")])
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        r = riadok(v, "Čakajúce aktualizácie")
        self.assertEqual((r["skupina"], r["stav"]), ("Aktualizácie systému", "pozor"))
        self.assertRegex(r["hodnota"], r"^čaká 15, z toho bezpečnostných 11 \(stav k \d+\. \d+\. \d{4} \d\d:\d\d\)$")
        self.assertEqual((riadok(v, "Posledná kontrola aktualizácií")["stav"], riadok(v, "Samočinné bezpečnostné")["hodnota"], riadok(v, "Samočinné bezpečnostné")["stav"]), ("ok", "zapnuté", "info"))
        self.assertEqual(v["stav"], "pozor")
        s["system"]["aktualizacie"]["bezpecnostne_od_ts"] = T0 - 14 * DEN                # čakajú 14 dní a viac → červená
        self.assertEqual(riadok(stroj_stav.vyhodnot(s, PRAHY, T0), "Čakajúce aktualizácie")["stav"], "zle")
        s["system"]["aktualizacie"]["bezpecnostne_od_ts"] = T0 - 13 * DEN
        self.assertEqual(riadok(stroj_stav.vyhodnot(s, PRAHY, T0), "Čakajúce aktualizácie")["stav"], "pozor")
        s = self.zber()                                                                   # nie sú
        self.assertEqual((s["system"]["aktualizacie"]["cakaju"], s["system"]["aktualizacie"]["bezpecnostne"]), (0, 0))
        r = riadok(stroj_stav.vyhodnot(s, PRAHY, T0), "Čakajúce aktualizácie")
        self.assertEqual((r["stav"], r["hodnota"][:6]), ("ok", "žiadne"))
        s = self.zber({AKT: "4 updates can be applied immediately.\n"})                   # len bežné
        r = riadok(stroj_stav.vyhodnot(s, PRAHY, T0), "Čakajúce aktualizácie")
        self.assertEqual(r["stav"], "ok"); self.assertTrue(r["hodnota"].startswith("čaká 4, žiadna bezpečnostná"))
        s = self.zber({AKT: "1 update can be applied immediately.\n1 of these updates is a standard security update.\n"})
        self.assertEqual((s["system"]["aktualizacie"]["cakaju"], s["system"]["aktualizacie"]["bezpecnostne"]), (1, 1))
        s = self.zber(bez=(AKT, "/var/lib/apt/periodic/update-success-stamp", "/etc/apt/apt.conf.d/20auto-upgrades"))   # súbory chýbajú
        a = s["system"]["aktualizacie"]
        self.assertEqual((a["cakaju"], a["bezpecnostne"], a["kontrola_ts"], a["automaticke"]), (None, None, None, None))
        for k in ("aktualizacie.cakaju", "aktualizacie.kontrola", "aktualizacie.automaticke"):
            self.assertIn(k, s["nezistene"])
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        for n in ("Čakajúce aktualizácie", "Posledná kontrola aktualizácií", "Samočinné bezpečnostné"):
            self.assertEqual((riadok(v, n)["stav"], riadok(v, n)["hodnota"]), ("neviem", "nedá sa zistiť"), n)   # nikdy „v poriadku“
        self.assertIn("chýba", riadok(v, "Čakajúce aktualizácie")["veta"])
        s = self.zber({AKT: "Aktualizácií čaká: 15\n"})                                   # iné znenie (inak nastavený systém) → nie nesprávne číslo
        self.assertIsNone(s["system"]["aktualizacie"]["cakaju"]); self.assertIn("iné znenie", s["nezistene"]["aktualizacie.cakaju"])
        s = self.zber({"/etc/os-release": 'NAME="Fedora"\nID=fedora\nVERSION_ID="40"\nPRETTY_NAME="Fedora 40"\n', AKT: SU_AJ_BEZP})   # iný systém
        self.assertEqual((s["system"]["aktualizacie"]["cakaju"], s["system"]["restart_caka"]), (None, None))
        self.assertIn("distribúcia", s["nezistene"]["aktualizacie.cakaju"])
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        self.assertEqual(riadok(v, "Čakajúce aktualizácie")["stav"], "neviem")
        self.assertFalse([u for u in v["ukony"] if "apt" in str(u["prikaz"])])            # iný systém: žiadny príkaz apt
        s = self.zber({"/etc/apt/apt.conf.d/20auto-upgrades": 'APT::Periodic::Unattended-Upgrade "0";\n'}, casy={"/var/lib/apt/periodic/update-success-stamp": T0 - 8 * DEN})
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        self.assertEqual((riadok(v, "Samočinné bezpečnostné")["hodnota"], riadok(v, "Posledná kontrola aktualizácií")["stav"]), ("vypnuté", "pozor"))   # systém si aktualizácie dlho nezisťoval
        self.assertIn({"sudo apt update"}, [{u["prikaz"]} for u in v["ukony"]])
        self.assertNotIn("Aktualizácie systému", {r["skupina"] for r in vyh()["riadky"]})   # starší sken bez údaja: riadky sa neukážu (a nie sú zelené)

    # ── U3 ──
    def test_u3_cakajuci_restart_a_prenos_medzi_skenmi(self):
        s = self.zber({RESTART: "*** System restart required ***\n", RESTART + ".pkgs": "linux-image-test\nlibc6\nlibc6\n"}, casy={RESTART: T0 - 2 * DEN})
        a = s["system"]["aktualizacie"]
        self.assertEqual((s["system"]["restart_caka"], a["restart_ts"], a["restart_kvoli"]), (True, T0 - 2 * DEN, ["linux-image-test", "libc6"]))
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        r = riadok(v, "Reštart po aktualizácii")
        self.assertEqual((r["skupina"], r["stav"]), ("Stroj", "pozor"))
        self.assertRegex(r["hodnota"], r"^čaká sa od \d+\. \d+\. \d{4} \(2 dni\)$"); self.assertIn("linux-image-test, libc6", r["veta"])
        u = [x for x in v["ukony"] if x["ukon"] == "Reštartuj počítač"][0]
        self.assertEqual((u["prikaz"], u["stav"]), ("sudo reboot", "pozor")); self.assertIn("celý počítač", u["poznamka"])
        self.assertEqual(riadok(vyh(lambda x: x["system"].update(restart_caka=True)), "Reštart po aktualizácii")["stav"], "pozor")   # starší sken bez času: čaká = oranžová
        self.assertEqual(riadok(vyh(), "Reštart po aktualizácii")["hodnota"], "nečaká sa")
        # prenos: odkedy sa čaká, drží sa medzi skenmi; po vybavení sa vynuluje
        def novy(cas, bezp, restart):
            x = sken(); x["cas_ts"] = cas; x["system"]["restart_caka"] = restart; x["zalohy"]["posledna_ts"] = cas - 3600
            x["system"]["aktualizacie"] = akt(cakaju=bezp, bezpecnostne=bezp, restart_ts=(cas - 60 if restart else None), stav_ts=cas - 3600, kontrola_ts=cas - 3600)
            return x

        def ulozene():
            return json.loads(citaj(self.dir, "posledny.json"))["system"]["aktualizacie"]
        stroj_stav.uloz(novy(T0, 3, True), self.nast)
        self.assertEqual((ulozene()["bezpecnostne_od_ts"], ulozene()["restart_od_ts"]), (T0, T0 - 60))
        r = stroj_stav.uloz(novy(T0 + 15 * DEN, 5, True), self.nast)
        self.assertEqual((ulozene()["bezpecnostne_od_ts"], ulozene()["restart_od_ts"], r["stav"]), (T0, T0 - 60, "zle"))      # čaká sa stále → pôvodný začiatok, po 14 dňoch červená
        p = json.loads(citaj(self.dir, "posledny.json"))["vyhodnotenie"]
        self.assertEqual((riadok(p, "Čakajúce aktualizácie")["stav"], riadok(p, "Reštart po aktualizácii")["stav"]), ("zle", "zle"))
        self.assertEqual([u["ukon"] for u in p["ukony"]], ["Reštartuj počítač", "Aktualizuj systém"])
        stroj_stav.uloz(novy(T0 + 16 * DEN, 0, False), self.nast)
        self.assertEqual((ulozene()["bezpecnostne_od_ts"], ulozene()["restart_od_ts"]), (None, None))
        stroj_stav.uloz(novy(T0 + 17 * DEN, 1, True), self.nast)
        self.assertEqual((ulozene()["bezpecnostne_od_ts"], ulozene()["restart_od_ts"]), (T0 + 17 * DEN, T0 + 17 * DEN - 60))   # nové čakanie = nový začiatok
        x = sken(); x["cas_ts"] = T0 + 18 * DEN                                           # sken bez nových údajov (starší tvar) sa uloží ako doteraz
        self.assertTrue(stroj_stav.uloz(x, self.nast)["ok"])

    # ── U4 ──
    def test_u4_cas_behu_synchronizacia_a_teplota(self):
        s = self.zber()
        self.assertEqual((s["system"]["beh_s"], s["system"]["cas_synchronizovany"]), (90000, True))
        self.assertEqual(self.p.volania[-1][0], ["timedatectl", "show", "-p", "NTPSynchronized", "--value"])               # len čítací príkaz, až na konci skenu
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        self.assertEqual((riadok(v, "Beží bez reštartu")["hodnota"], riadok(v, "Beží bez reštartu")["stav"], riadok(v, "Správnosť času")["stav"]), ("25 h", "info", "ok"))
        s = self.zber(prikazy=Prikazy({"timedatectl": (0, "no\n")}))
        self.assertIs(s["system"]["cas_synchronizovany"], False)
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        self.assertEqual((riadok(v, "Správnosť času")["stav"], riadok(v, "Správnosť času")["hodnota"]), ("pozor", "čas sa nezosúlaďuje"))
        self.assertEqual([u["prikaz"] for u in v["ukony"] if u["prikaz"]], ["sudo timedatectl set-ntp true"])
        for odpoved, chyba in (((0, "možno\n"), None), ((1, ""), None), (None, FileNotFoundError())):                       # nedá sa zistiť ≠ v poriadku
            s = self.zber(prikazy=Prikazy({"timedatectl": odpoved} if odpoved else None, chyba={"timedatectl": chyba} if chyba else None))
            self.assertIsNone(s["system"]["cas_synchronizovany"]); self.assertTrue(s["nezistene"]["system.cas_synchronizovany"])
            self.assertEqual(riadok(stroj_stav.vyhodnot(s, PRAHY, T0), "Správnosť času")["stav"], "neviem")
        self.assertFalse([r for r in vyh()["riadky"] if r["nazov"] == "Správnosť času"])                                    # starší sken: riadok sa neukáže
        dlho = lambda x: x["system"].update(beh_s=61 * DEN, restart_caka=True)                                              # noqa: E731
        self.assertEqual(riadok(vyh(dlho), "Beží bez reštartu")["stav"], "pozor")
        self.assertEqual(riadok(vyh(lambda x: x["system"].update(beh_s=61 * DEN)), "Beží bez reštartu")["stav"], "info")    # bez čakajúceho reštartu je dlhý beh len údaj
        self.assertEqual([u["ukon"] for u in vyh(dlho)["ukony"]], ["Reštartuj počítač"])                                    # úkon raz, nie dvakrát
        for t, cakane in ((84.9, "ok"), (85, "pozor"), (94.9, "pozor"), (95, "zle")):
            self.assertEqual(riadok(vyh(lambda x: x["hardver"].update(teplota_c=t)), "Teplota")["stav"], cakane, t)
        self.assertEqual(riadok(vyh(lambda x: x["hardver"].update(teplota_c=None)), "Teplota")["stav"], "neviem")
        self.assertEqual(riadok(vyh(lambda x: x["hardver"].update(teplota_c=70.0), prahy=dict(PRAHY, teplota_c=[60, 80])), "Teplota")["stav"], "pozor")   # prah sa dá prepísať

    # ── U5 ──
    def test_u5_zmeny_na_stroji(self):
        stroj_stav.uloz(sken(), self.nast)
        s = sken(); s["cas_ts"] = T0 + DEN; s["cas"] = "2027-01-16 08:00:00"
        s["programy"]["python3"]["verzia"] = "3.12.5"; s["programy"]["claude"]["verzia"] = "2.1.300"; s["programy"]["tmux"] = {"pritomny": False}
        s["system"]["jadro"] = "6.9.0-test"; s["hardver"]["pamat_kb"] = 32 * 1024 * 1024; s["system"]["zotrvanie"] = False
        stroj_stav.uloz(s, self.nast)
        d = stroj_stav.prehlad(self.local, T0 + DEN + 60)
        self.assertEqual([(z["cas"], z["udalost"]) for z in d["zmeny"]], [("2027-01-16 08:00:00", "profil zmenený"), ("2027-01-15 08:00:00", "profil vytvorený")])   # najnovšia prvá
        p = d["zmeny"][0]["polozky"]
        for text in ("Python: 3.12.1 → 3.12.5", "Claude: nezistené → 2.1.300", "Jadro systému: 6.8.0-test → 6.9.0-test", "Pamäť: 16,0 GB → 32,0 GB",
                     "Zotrvanie účtu po reštarte: zapnuté → vypnuté", "Program tmux: už nie je nainštalovaný"):
            self.assertIn(text, p)
        self.assertEqual(d["zmeny"][1]["polozky"], ["Prvý záznam profilu stroja."])
        with open(os.path.join(self.dir, "profil-zmeny.jsonl"), "a", encoding="utf-8") as f:
            f.write("".join(json.dumps({"cas": "2027-02-%02d 08:00:00" % i, "udalost": "profil zmenený", "zmeny": [{"co": "system.jadro", "z": "a", "na": "b%d" % i}]}) + "\n" for i in range(1, 13))
                    + "{poškodený riadok\n" + json.dumps({"cas": "2027-03-01 08:00:00", "udalost": "profil zmenený", "zmeny": [{"co": "neznamy.kluc", "z": None, "na": True}] * 20}) + "\n")
        z = stroj_ukony.zmeny(self.dir)
        self.assertEqual((len(z), z[0]["cas"], z[1]["polozky"]), (9, "2027-03-01 08:00:00", ["Jadro systému: a → b12"]))     # posledných 10 riadkov, pokazený sa preskočí
        self.assertEqual((len(z[0]["polozky"]), z[0]["polozky"][0], z[0]["polozky"][-1]), (13, "neznamy.kluc: nezistené → áno", "… a ďalších zmien: 8"))
        self.assertEqual(stroj_ukony.zmeny(os.path.join(self.tmp, "nie-je")), [])
        self.assertEqual(stroj_stav.prehlad({})["zmeny"], [])

    # ── U6 ──
    def test_u6_platnost_prihlasenia(self):
        def po(o_dni, kto="centrala"):
            return riadok(vyh(lambda x: x.update(prihlasenie={kto: {"plati_do_ts": den_ts(o_dni), "zapisane_ts": T0 - DEN}})), "Prihlásenie ")
        for o_dni, cakane in ((8, "ok"), (7, "pozor"), (2, "pozor"), (1, "zle"), (0, "zle"), (-1, "zle"), (-30, "zle")):     # 7 dní vopred oranžová, 1 deň vopred a po vypršaní červená
            self.assertEqual(po(o_dni)["stav"], cakane, o_dni); self.assertEqual(po(o_dni, "motor")["stav"], cakane, o_dni)
        self.assertRegex(po(8)["hodnota"], r"^platí do \d+\. \d+\. \d{4} \(ešte 8 dní\)$"); self.assertRegex(po(1)["hodnota"], r"\(ešte 1 deň\)$"); self.assertRegex(po(3)["hodnota"], r"\(ešte 3 dni\)$")
        self.assertRegex(po(0)["hodnota"], r"\(dnes je posledný deň\)$"); self.assertRegex(po(-1)["hodnota"], r"^vypršalo \d+\. \d+\. \d{4} \(pred 1 dňom\)$"); self.assertRegex(po(-5)["hodnota"], r"\(pred 5 dňami\)$")
        self.assertEqual((po(8)["skupina"], po(8)["nazov"], po(8, "motor")["nazov"]), ("Prihlásenie", "Prihlásenie centrály", "Prihlásenie AI motora"))
        self.assertIn("Údaj zapísala služba", po(8, "motor")["veta"])
        d = datetime.date.fromtimestamp(T0) + datetime.timedelta(days=5)
        zapisane = d.strftime("%Y-%m-%d")
        s = self.zber(centrala={"ma": True, "plati_do": zapisane})                                                          # centrála: dátum z nastavení inštalácie
        self.assertEqual(s["prihlasenie"]["centrala"], {"plati_do": zapisane, "plati_do_ts": den_ts(5)}); self.assertNotIn("motor", s["prihlasenie"])
        v = stroj_stav.vyhodnot(s, PRAHY, T0)
        self.assertEqual(riadok(v, "Prihlásenie centrály")["stav"], "pozor")
        u = [x for x in v["ukony"] if "centrály" in x["ukon"]][0]
        self.assertEqual((u["prikaz"], dopln.KLUC_CENTRALA in u["poznamka"]), (None, True))
        for zle, text in (("", "nie je zapísaný"), ("12. 3. 2027", "nie je platný dátum"), ("2027-02-30", "nie je platný dátum")):                # bez údaja / neplatný dátum
            s = self.zber(centrala={"ma": True, "plati_do": zle})
            self.assertEqual(s["prihlasenie"]["centrala"], {"plati_do": None, "plati_do_ts": None}); self.assertIn(text, s["nezistene"]["prihlasenie.centrala"])
            r = riadok(stroj_stav.vyhodnot(s, PRAHY, T0), "Prihlásenie centrály")
            self.assertEqual((r["stav"], r["hodnota"]), ("neviem", "nedá sa zistiť")); self.assertIn(dopln.KLUC_CENTRALA, r["veta"]); self.assertIn("RRRR-MM-DD", r["veta"])   # + ako ho doplniť
        self.assertEqual(self.zber()["prihlasenie"], {})                                                                    # inštalácia bez centrály a bez priečinka skenov: žiadny riadok
        self.assertNotIn("Prihlásenie", {r["skupina"] for r in vyh()["riadky"]})                                            # starší sken
        # nastavenie inštalácie
        n = stroj_stav.nastavenia({"centrala.tmux_session": "okno", dopln.KLUC_CENTRALA: " %s " % zapisane})
        self.assertEqual((n["centrala"], n["chyby"]), ({"ma": True, "plati_do": zapisane}, []))
        self.assertEqual(len(stroj_stav.nastavenia({"centrala.tmux_session": "okno", dopln.KLUC_CENTRALA: "zajtra"})["chyby"]), 1)           # neplatná hodnota = viditeľná chyba
        self.assertEqual(stroj_stav.nastavenia({dopln.KLUC_CENTRALA: "zajtra"})["chyby"], [])                               # bez centrály sa kľúč nečíta
        self.assertEqual(stroj_stav.nastavenia({})["centrala"], {"ma": False, "plati_do": ""})
        cfg = stroj_stav.sken_cfg(self.inst, stroj_stav.nastavenia(dict(self.local, **{"centrala.tmux_session": "okno", dopln.KLUC_CENTRALA: zapisane})))
        self.assertEqual((cfg["centrala"], cfg["prihlasenie_motor_subor"]), ({"ma": True, "plati_do": zapisane}, os.path.join(self.dir, dopln.SUBOR_MOTOR)))
        self.assertIsNone(stroj_stav.sken_cfg(self.inst, stroj_stav.nastavenia({}))["prihlasenie_motor_subor"])
        self.assertEqual(stroj_stav.nastavenia({"stroj.prahy": {"prihlasenie_dni": [14, 3]}})["prahy"]["prihlasenie_dni"], [14, 3])
        self.assertEqual(len(stroj_stav.nastavenia({"stroj.prahy": {"prihlasenie_dni": [3, 14]}})["chyby"]), 1)
        self.assertEqual((stroj_stav.stupen(7, [7, 1], "<="), stroj_stav.stupen(1, [7, 1], "<="), stroj_stav.stupen(7.5, [7, 1], "<=")), ("pozor", "zle", "ok"))
        # AI motor: dátum zapisuje služba do priečinka skenov (žiadne tajomstvo), sken ho odtiaľ číta
        subor = os.path.join(self.dir, dopln.SUBOR_MOTOR)
        with mock.patch.object(ai_motor_stav, "_priecinok_skenu", lambda: self.dir):
            self.assertFalse(ai_motor_stav.zapamataj_platnost(True, "ucet", den_ts(3)))                                     # priečinok skenov ešte nevznikol → nič sa nezakladá
            self.assertFalse(os.path.exists(self.dir))
            os.makedirs(self.dir)
            s = self.zber(prihlasenie_motor_subor=subor)
            self.assertEqual(s["prihlasenie"]["motor"]["plati_do_ts"], None); self.assertIn("nezapísala", s["nezistene"]["prihlasenie.motor"])
            r = riadok(stroj_stav.vyhodnot(s, PRAHY, T0), "Prihlásenie AI motora")
            self.assertEqual(r["stav"], "neviem"); self.assertIn("Nastavenia › AI motor", r["veta"])
            self.assertTrue(ai_motor_stav.zapamataj_platnost(True, "ucet", den_ts(3) * 1000, teraz=T0))                     # tisíciny sekundy
            self.assertEqual(stat.S_IMODE(os.stat(subor).st_mode), 0o600)
            self.assertEqual(json.loads(citaj(subor)), {"zapisane_ts": T0, "prihlaseny": True, "sposob": "ucet", "plati_do_ts": den_ts(3)})
            s = self.zber(prihlasenie_motor_subor=subor)
            self.assertEqual(s["prihlasenie"]["motor"], {"plati_do_ts": den_ts(3), "zapisane_ts": T0, "prihlaseny": True, "sposob": "ucet"})
            v = stroj_stav.vyhodnot(s, PRAHY, T0)
            self.assertEqual(riadok(v, "Prihlásenie AI motora")["stav"], "pozor"); self.assertIn("Obnov prihlásenie AI motora", [u["ukon"] for u in v["ukony"]])
            ai_motor_stav.zapamataj_platnost(False, "none", None, teraz=T0)
            r = riadok(stroj_stav.vyhodnot(self.zber(prihlasenie_motor_subor=subor), PRAHY, T0), "Prihlásenie AI motora")
            self.assertEqual(r["stav"], "neviem"); self.assertIn("nebol AI motor prihlásený", r["veta"])
            ai_motor_stav.zapamataj_platnost(True, "kluc", None, teraz=T0)
            self.assertIn("dátum konca platnosti neuvádza", riadok(stroj_stav.vyhodnot(self.zber(prihlasenie_motor_subor=subor), PRAHY, T0), "Prihlásenie AI motora")["veta"])
            with open(subor, "w", encoding="utf-8") as f:
                f.write("{pokazené")
            self.assertIsNone(self.zber(prihlasenie_motor_subor=subor)["prihlasenie"]["motor"]["plati_do_ts"])
        with mock.patch.object(ai_motor_stav, "_priecinok_skenu", side_effect=RuntimeError("porucha")):
            self.assertFalse(ai_motor_stav.zapamataj_platnost(True, "ucet", den_ts(3)))                                     # zápis pomocného údaja nikdy nevyhodí výnimku
        iso = datetime.datetime.fromtimestamp(den_ts(3), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual([ai_motor_stav.cas_na_ts(x) for x in (den_ts(3), str(den_ts(3)), den_ts(3) * 1000, iso, None, "", True, "nezmysel", -5)],
                         [den_ts(3)] * 4 + [None] * 5)
        zdroj = citaj(ROOT, "src", "modules", "stroj_sken_dopln.py") + citaj(ROOT, "src", "modules", "ai_motor_stav.py")
        for tajne in ("credentials", ".claude" + ".json", "oauth", "token"):                                                # súbory prihlásenia sa nečítajú
            self.assertNotIn(tajne, zdroj.lower(), tajne)

    # ── U7 ──
    def test_u7_co_treba_spravit(self):
        self.assertEqual(vyh()["ukony"], [])                                                                                # všetko v poriadku → prázdny zoznam

        def jeden(zmena, ukon=None):
            u = vyh(zmena)["ukony"]
            self.assertEqual(len(u), 1, u)
            self.assertTrue(u[0]["veta"].strip() and u[0]["stav"] in ("zle", "pozor"))
            if ukon:
                self.assertEqual(u[0]["ukon"], ukon)
            return u[0]
        u = jeden(lambda x: x["ulozisko"]["body"][0].update(percent=96.0), "Uvoľni miesto na disku (koreň systému, priečinok inštalácie)")
        self.assertEqual((u["stav"], u["prikaz"]), ("zle", "du -xh --max-depth=1 / 2>/dev/null | sort -h | tail -n 15")); self.assertIn("nič nemaže", u["poznamka"])
        self.assertIn("obsadené 96,0 %", u["veta"])
        u = jeden(lambda x: x["ulozisko"]["body"][0].update(percent=96.0, cesta="/data/moje súbory; rm -rf x"))
        self.assertIn("'/data/moje súbory; rm -rf x'", u["prikaz"])                                                         # cesta ide do príkazu v úvodzovkách
        self.assertIsNone(jeden(lambda x: x["ulozisko"]["body"][0].update(inody_volne_pct=2.0))["prikaz"])
        self.assertIsNone(jeden(lambda x: x["pamat"].update(dostupna_pct=3.0))["prikaz"])
        self.assertIsNone(jeden(lambda x: x["pamat"].update(zataz15_na_jadro=5), "Zisti, čo dlhodobo vyťažuje procesor")["prikaz"])
        self.assertEqual(jeden(lambda x: x["programy"].update(tmux={"pritomny": False}), "Doinštaluj program tmux")["prikaz"], "sudo apt install tmux")
        self.assertEqual(jeden(lambda x: x["programy"].update(git={"pritomny": False}))["stav"], "zle")
        self.assertIsNone(jeden(lambda x: x["programy"].update(bun={"pritomny": False}), "Doinštaluj program bun")["prikaz"])
        self.assertIsNone(jeden(lambda x: (x["programy"].update(tmux={"pritomny": False}), x["system"].update(id="fedora")))["prikaz"])   # iný systém: príkaz apt sa neponúka
        self.assertEqual(jeden(lambda x: x["jednotky"]["sluzba"].update(aktivna="failed"), "Pozri, prečo služba jadra nebeží")["prikaz"], "systemctl --user status jadro-test.service")
        self.assertEqual(jeden(lambda x: x["siet"].update(pocuva=False))["prikaz"], "systemctl --user status jadro-test.service")
        self.assertEqual(len(vyh(lambda x: (x["siet"].update(pocuva=False), x["jednotky"]["sluzba"].update(aktivna="failed")))["ukony"]), 1)   # ten istý úkon len raz
        self.assertEqual(jeden(lambda x: x["jednotky"]["casovace"][1].update(zapnuta="disabled"), "Pozri, prečo je časovač cistenie-test.timer vypnutý")["prikaz"], "systemctl --user status cistenie-test.timer")
        u = jeden(lambda x: x["jednotky"]["casovace"][0].update(posledny_vysledok="exit-code"))                             # časovač zálohy má dva riadky, úkon jeden
        self.assertEqual((u["ukon"], u["prikaz"]), ("Pozri, prečo zlyhal posledný beh časovača zaloha-test.timer", "systemctl --user status zaloha-test.service"))
        u = jeden(lambda x: x["jednotky"].update(zlyhane=["ina.service", "druha.service", "divna; rm -rf x"]), "Pozri zlyhané služby účtu")
        self.assertEqual((u["prikaz"], u["poznamka"]), ("systemctl --user status ina.service", "Rovnako pozri aj: druha.service."))   # neplatný názov sa do príkazu nedostane
        self.assertIsNone(jeden(lambda x: x["jednotky"].update(zlyhane=["divna; rm -rf x"]))["prikaz"])
        self.assertEqual(jeden(lambda x: x["zalohy"].update(posledna_ts=T0 - 60 * 3600), "Spusti zálohu databázy ručne a skontroluj časovač zálohy")["prikaz"], "systemctl --user start zaloha-test.service")
        self.assertEqual(jeden(lambda x: x["zalohy"].update(posledna_ts=None, pocet=0))["stav"], "pozor")
        self.assertEqual(jeden(lambda x: x["system"].update(zotrvanie=False), "Zapni zotrvanie účtu po reštarte")["prikaz"], "sudo loginctl enable-linger tester")
        self.assertIsNone(jeden(lambda x: (x["system"].update(zotrvanie=False), x["identita"].update(ucet="zly ucet; x")))["prikaz"])
        self.assertIsNone(jeden(lambda x: x["system"].update(sluzby_uctu=False))["prikaz"])
        self.assertEqual(jeden(lambda x: x["system"].update(restart_caka=True), "Reštartuj počítač")["prikaz"], "sudo reboot")
        self.assertEqual(jeden(lambda x: x["system"].update(cas_synchronizovany=False), "Zapni samočinné zosúlaďovanie času")["prikaz"], "sudo timedatectl set-ntp true")
        self.assertIsNone(jeden(lambda x: x["hardver"].update(teplota_c=96.0), "Skontroluj chladenie a vetranie počítača")["prikaz"])
        u = jeden(lambda x: x["system"].update(aktualizacie=akt(cakaju=15, bezpecnostne=11)), "Aktualizuj systém")
        self.assertEqual((u["prikaz"], u["stav"]), ("sudo apt update && sudo apt upgrade", "pozor"))
        self.assertEqual(jeden(lambda x: x["system"].update(aktualizacie=akt(kontrola_ts=T0 - 9 * DEN)), "Zisti nové aktualizácie systému")["prikaz"], "sudo apt update")
        self.assertIsNone(jeden(lambda x: x.update(prihlasenie={"motor": {"plati_do_ts": den_ts(2)}}), "Obnov prihlásenie AI motora")["prikaz"])
        self.assertEqual(jeden(lambda x: x.update(prihlasenie={"centrala": {"plati_do_ts": den_ts(-2)}}), "Obnov prihlásenie centrály a zapíš nový dátum")["stav"], "zle")
        self.assertEqual(vyh(lambda x: x.update(prihlasenie={"centrala": {"plati_do_ts": None}}))["ukony"], [])             # „nedá sa zistiť“ nie je úkon
        v = vyh(lambda x: (x["system"].update(zotrvanie=False), x["ulozisko"]["body"][0].update(percent=96.0), x["jednotky"]["sluzba"].update(aktivna="failed"), x["hardver"].update(teplota_c=90.0)))
        self.assertEqual([u["stav"] for u in v["ukony"]], ["zle", "zle", "pozor", "pozor"])                                 # najprv červené
        for u in v["ukony"]:
            self.assertEqual(set(u), {"stav", "ukon", "veta", "prikaz", "poznamka"})
        # obrazovka: zoznam z uložených riadkov (aj nad starším skenom), starý sken = úkon navyše; nič sa nespúšťa
        s = sken(); s["system"]["zotrvanie"] = False
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("modul nič nespúšťa")), mock.patch("os.system", side_effect=AssertionError("modul nič nespúšťa")):
            stroj_stav.uloz(s, self.nast)
            d = stroj_stav.prehlad(self.local, T0 + 600)
            self.assertEqual([u["prikaz"] for u in d["ukony"]], ["sudo loginctl enable-linger tester"])
            p = json.loads(citaj(self.dir, "posledny.json")); del p["vyhodnotenie"]["ukony"]                               # sken zapísaný staršou verziou
            with open(os.path.join(self.dir, "posledny.json"), "w", encoding="utf-8") as f:
                json.dump(p, f)
            self.assertEqual([u["prikaz"] for u in stroj_stav.prehlad(self.local, T0 + 600)["ukony"]], ["sudo loginctl enable-linger tester"])
            d = stroj_stav.prehlad(self.local, T0 + 30 * 3600)
            self.assertEqual([(u["ukon"], u["stav"], u["prikaz"]) for u in d["ukony"]][0], ("Spusti nový sken", "pozor", None))
            stroj_stav.uloz(sken(), self.nast)
            self.assertEqual(stroj_stav.prehlad(self.local, T0 + 600)["ukony"], [])
        self.assertIsNone(stroj_stav.prehlad({})["ukony"]); self.assertIsNone(stroj_stav.prehlad({"stroj.priecinok": os.path.join(self.tmp, "prazdny")})["ukony"])   # bez skenu sa netvrdí „nič netreba“
        zdroj = citaj(ROOT, "src", "modules", "stroj_ukony.py")
        for zakazane in ("subprocess", "os.system", "popen", "import socket", "urllib", "http.client"):                    # modul nič nespúšťa a nikam sa nepripája
            self.assertNotIn(zakazane, zdroj, zakazane)

    # ── U8 ──
    def test_u8_dlazdica_portalu(self):
        D = stroj_ukony.dlazdica
        self.assertEqual(D({}), {"stav": "neviem", "text": "sken nie je nastavený"})
        self.assertEqual(D(self.local), {"stav": "neviem", "text": "sken ešte neprebehol"})
        self.assertFalse(os.path.exists(self.dir))                                                                          # čítanie nič nezakladá
        stroj_stav.uloz(sken(), self.nast)
        pred = sorted(os.listdir(self.dir))
        self.assertEqual(D(self.local, T0 + 600), {"stav": "ok", "text": "v poriadku"})
        self.assertEqual(D(self.local, T0 + 26 * 3600)["stav"], "ok")
        stary = D(self.local, T0 + 27 * 3600)                                                                               # starý sken = sivá s pravdivým textom
        self.assertEqual(stary["stav"], "neviem"); self.assertRegex(stary["text"], r"^sken je starý \(pred 27 h\) – stav nie je známy$")
        self.assertEqual(D(dict(self.local, **{"stroj.prahy": {"disk_pct": [95, 85]}}), T0 + 600), {"stav": "pozor", "text": "pozor – chyba v nastavení modulu"})
        s = sken(); s["system"]["zotrvanie"] = False; s["jednotky"]["zlyhane"] = ["ina.service"]
        stroj_stav.uloz(s, self.nast)
        self.assertEqual(D(self.local, T0 + 600), {"stav": "pozor", "text": "pozor – 2 veci"})
        self.assertEqual(D(self.local, T0 + 600)["stav"], stroj_stav.prehlad(self.local, T0 + 600)["celkovo"]["stav"])      # farba sedí s obrazovkou
        s["jednotky"]["sluzba"]["aktivna"] = "failed"
        stroj_stav.uloz(s, self.nast)
        self.assertEqual(D(self.local, T0 + 600), {"stav": "zle", "text": "treba zasiahnuť – 1 vec"})
        self.assertEqual(sorted(os.listdir(self.dir)), pred)                                                                # dlaždica nič nezapisuje
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("dlaždica sken nespúšťa")):
            D(self.local, T0 + 99 * 3600)
        cesta = os.path.join(self.dir, "posledny.json")
        for obsah in ("{poškodené", "[1, 2]", "{}", json.dumps({"cas_ts": "včera", "vyhodnotenie": {"stav": "ok"}}), json.dumps({"cas_ts": T0, "vyhodnotenie": "ok"})):   # chybný súbor
            with open(cesta, "w", encoding="utf-8") as f:
                f.write(obsah)
            self.assertEqual(D(self.local, T0 + 600), {"stav": "neviem", "text": "posledný sken sa nedá prečítať"}, obsah)
        with open(cesta, "w", encoding="utf-8") as f:
            json.dump({"cas_ts": T0, "vyhodnotenie": {"stav": "čudné", "riadky": "x"}}, f)
        self.assertEqual(D(self.local, T0 + 600)["stav"], "neviem")
        with mock.patch.object(stroj_ukony, "SUBOR_MAX", 5):                                                                # priveľký súbor sa nečíta
            self.assertEqual(D(self.local, T0 + 600)["text"], "posledný sken sa nedá prečítať")
        with mock.patch.object(stroj_stav, "nastavenia", side_effect=RuntimeError("porucha")):                              # chyba čítania Portál nezhodí
            self.assertEqual(D(self.local), {"stav": "neviem", "text": "stav sa nedá prečítať"})
        # Portál: stav len správcovi; nesprávca dlaždicu nemá vôbec
        helpers.redirect_audit_log(); helpers.tmp_db("stroj_ukony")
        conn = helpers.init_db_isolated()
        try:
            conn.execute("UPDATE users SET role='admin' WHERE id=1")
            conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'd@x.test', '', 'user')")
            conn.commit()
            stroj_stav.uloz(s, self.nast)
            with mock.patch.dict(db.LOCAL_DEFAULTS, {"stroj.priecinok": self.dir, "portal.dlazdice": []}), mock.patch.object(stroj_ukony.time, "time", lambda: T0 + 600):
                for k in ("stroj.prahy", "stroj.jednotky", "stroj.historia_dni"):
                    db.LOCAL_DEFAULTS.pop(k, None)
                with mock.patch.object(subprocess, "run", side_effect=AssertionError("Portál sken nespúšťa")):
                    spravca = {t["id"]: t for t in portal.dlazdice(conn, 1)}
                self.assertEqual(spravca["stroj"]["stav"], {"stav": "zle", "text": "treba zasiahnuť – 1 vec"})
                self.assertEqual([t["id"] for t in portal.dlazdice(conn, 1) if "stav" in t], ["stroj"])                     # iné dlaždice stav nenesú
                bezny = portal.dlazdice(conn, 2)
                self.assertNotIn("stroj", [t["id"] for t in bezny]); self.assertFalse([t for t in bezny if "stav" in t])
                with mock.patch.object(stroj_stav, "_json", side_effect=OSError("disk")):
                    self.assertEqual({t["id"]: t for t in portal.prehlad(conn, 1)["dlazdice"]}["stroj"]["stav"]["stav"], "neviem")   # Portál sa vykreslí aj pri chybe čítania
        finally:
            conn.close()

    # ── U9 ──
    @unittest.skipUnless(shutil.which("node"), "node nie je nainštalovaný")
    def test_u9_obrazovky_plna_mobil_a_portal(self):
        s = sken()
        s["system"].update(zotrvanie=False, restart_caka=True, cas_synchronizovany=False, aktualizacie=akt(cakaju=15, bezpecnostne=11, restart_ts=T0 - 3 * DEN, restart_kvoli=["<b>balik</b>"]))
        s["ulozisko"]["body"][0].update(percent=96.0); s["programy"]["claude"]["verzia"] = "2.1.300"
        s["prihlasenie"] = {"centrala": {"plati_do": None, "plati_do_ts": None}, "motor": {"plati_do_ts": den_ts(0), "zapisane_ts": T0 - DEN, "prihlaseny": True, "sposob": "ucet"}}   # sken beží o deň neskôr → vypršalo pred 1 dňom
        s["instalacia"] = {"priecinok": "/srv/produkt/core", "koren_produktu": "/srv/produkt", "centrala": True}
        s["nezistene"] = {"prihlasenie.centrala": "dátum konca prihlásenia centrály nie je zapísaný v nastaveniach inštalácie"}
        stroj_stav.uloz(sken(), self.nast, "casovac")
        s2 = dict(s, cas_ts=T0 + DEN, cas="2027-01-16 08:00:00"); s2["programy"]["python3"]["verzia"] = "3.12.5"; s2["zalohy"]["posledna_ts"] = T0 + DEN - 3600
        s2["system"]["aktualizacie"].update(stav_ts=T0 + DEN - 3600, kontrola_ts=T0 + DEN - 3600)
        stroj_stav.uloz(s2, self.nast, "aktualizacia")
        ukony = stroj_stav.prehlad(self.local, T0 + DEN + 600)
        s3 = dict(sken(), cas_ts=T0 + 2 * DEN); s3["zalohy"]["posledna_ts"] = T0 + 2 * DEN - 3600
        stroj_stav.uloz(s3, self.nast, "hlasenia")
        netreba = stroj_stav.prehlad(self.local, T0 + 2 * DEN + 600)
        self.assertEqual(netreba["ukony"], [])
        vstup = {"nenastavene": stroj_stav.prehlad({}), "bez_skenu": stroj_stav.prehlad({"stroj.priecinok": os.path.join(self.tmp, "prazdny")}), "plny": ukony,
                 "po_skene": dict(netreba, sken_vysledok={"ok": True, "veta": "Sken prebehol."}), "chyba": {"ok": False, "error": "forbidden"},
                 "odmietnute": {"ok": False, "error": "Sken sa dá spustiť najviac raz za minútu – skús to o 30 s."}, "ukony": ukony, "netreba": netreba}
        p = subprocess.run([shutil.which("node"), "-e", SKRIPT], input=json.dumps(vstup), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout.strip().splitlines()[-1])
        h = o["html"]["ukony"]
        for text in ("Čo treba spraviť", "🔴 Uvoľni miesto na disku", "🟠 Aktualizuj systém", "<code>sudo apt update &amp;&amp; sudo apt upgrade</code>", 'data-str-kopia="sudo reboot"', "📋 Kopírovať",
                     "🔴 Obnov prihlásenie AI motora", "Reštartuje sa celý počítač", "<code>sudo loginctl enable-linger tester</code>", "<code>sudo timedatectl set-ntp true</code>",
                     "Táto obrazovka nič nespúšťa ani neaktualizuje", "Aktualizácie systému", "čaká 15, z toho bezpečnostných 11", "Prihlásenie", "vypršalo ", "(pred 1 dňom)",
                     "Prihlásenie centrály", "centrala.prihlasenie_plati_do", "2.1.300", "<code>claude update</code>", "najprv centrálu vypni", "<code>bun upgrade</code>",
                     "Novšia verzia sa neoveruje (overenie nie je nastavené)", "Novšia verzia prichádza s aktualizáciou systému", "<code>cd /srv/produkt &amp;&amp; bash install/update.sh</code>",
                     "Zmeny na stroji", "Python: 3.12.1 → 3.12.5", "Claude: nezistené → 2.1.300", "spustil: aktualizácia produktu", "🟠 od 85 °C · 🔴 od 95 °C", "🟠 do 7 dní · 🔴 do 1 dní",
                     "Správnosť času", "čas sa nezosúlaďuje", "&lt;b&gt;balik&lt;/b&gt;"):
            self.assertIn(text, h, text)
        self.assertNotIn("<b>balik</b>", h); self.assertNotIn("<table", h)
        self.assertLess(h.index("Čo treba spraviť"), h.index('data-str-act="sken"')); self.assertLess(h.index("Čo treba spraviť"), h.index("Úložisko"))   # zoznam je navrchu
        self.assertEqual(len(re.findall(r'data-str-kopia="', h)), len(re.findall(r"<code>", h)))                          # každý príkaz má tlačidlo na skopírovanie
        self.assertNotIn("Aktualizovať teraz", h); self.assertEqual(len(re.findall(r"data-str-act=", h)), 1)               # jediná akcia obrazovky je sken
        nic = o["html"]["nic_netreba"]
        self.assertIn("🟢 Nič netreba.", nic); self.assertIn("spustil: ranný súhrn Hlásení", nic); self.assertNotIn("str-uk-", nic)
        for k in ("nenastavene", "bez_skenu"):                                                                              # bez skenu sa netvrdí „nič netreba“ ani zmeny
            self.assertNotIn("Čo treba spraviť", o["html"][k]); self.assertNotIn("Zmeny na stroji", o["html"][k])
        pl = o["plna"]
        self.assertEqual((pl["kopia_ok"], pl["skopirovane"], pl["kopia_text"]), (True, ["sudo reboot"], "✓ Skopírované"))   # kopírovanie = len schránka
        self.assertEqual((pl["kopia_bez_schranky"], pl["kopia_bez_text"]), (False, "Označ príkaz a skopíruj ručne"))
        self.assertEqual(pl["volania"], [["/api/auth/me", "GET", None], ["/api/stroj", "GET", None], ["/api/stroj", "POST", {"action": "sken"}]])   # žiadna nová cesta služby
        m = o["mobil"]
        for text in ("Čo treba spraviť", "🔴 Uvoľni miesto na disku", "🟠 Aktualizuj systém", "sudo apt update && sudo apt upgrade", "sudo reboot", "📋 Kopírovať", "Obrazovka nič nespúšťa",
                     "Aktualizácie systému", "Prihlásenie", "(pred 1 dňom)", "centrala.prihlasenie_plati_do", "claude update", "najprv centrálu vypni", "Zmeny na stroji",
                     "Python: 3.12.1 → 3.12.5", "spustil: aktualizácia produktu", "🟠 do 7 dní · 🔴 do 1 dní", "cd /srv/produkt && bash install/update.sh"):
            self.assertIn(text, m["ukony"], text)
        self.assertGreaterEqual(m["kopie"], 6); self.assertEqual(m["tabulky_ukony"], 0); self.assertIn("Skopírovať sa nepodarilo", m["toast_kopia"][-1])
        self.assertLess(m["ukony"].index("Čo treba spraviť"), m["ukony"].index("Skenovať teraz"))
        self.assertIn("🟢 Nič netreba.", m["nic_netreba"]); self.assertNotIn("Čo treba spraviť", m["nenastavene"]); self.assertNotIn("Čo treba spraviť", m["bez_skenu"])
        # Portál: značka a krátky text na dlaždici; dlaždica bez stavu sa nemení
        portal_vstup = {"ok": True, "nazov": "Skúška", "uvod": "", "dlazdice": [
            {"typ": "pohlad", "id": "stroj", "ikona": "🖥", "nazov": "Hardvér a systém", "popis": "stav", "m": "stroj", "stav": {"stav": "pozor", "text": "pozor – 2 veci <b>"}},
            {"typ": "pohlad", "id": "stroj2", "ikona": "🖥", "nazov": "Druhá", "popis": "x", "stav": {"stav": "čudné", "text": "neznámy stav"}},
            {"typ": "pohlad", "id": "tasks", "ikona": "✓", "nazov": "Úlohy", "popis": "úlohy"}]}
        p = subprocess.run([shutil.which("node"), "-e", PORTAL_NODE], input=json.dumps(portal_vstup), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        grid = json.loads(p.stdout.strip().splitlines()[-1])["grid"]
        self.assertIn('<small class="p-stav p-stav-pozor">🟠 pozor – 2 veci &lt;b&gt;</small>', grid)
        self.assertIn('<small class="p-stav p-stav-neviem">⚪ neznámy stav</small>', grid)
        self.assertEqual(grid.count("p-stav "), 2); self.assertIn("<b>Úlohy</b><small>úlohy</small></span>", grid)

    # ── U10 ──
    def test_u10_cistota_a_zapojenie(self):
        nove = ("src/modules/stroj_sken_dopln.py", "src/modules/stroj_ukony.py", "ui/stroj.css", "tests/test_stroj_ukony.py")
        for rel in nove + ("src/modules/stroj_sken.py", "src/modules/stroj_stav.py", "src/modules/portal.py", "src/modules/ai_motor_stav.py", "ui/stroj.js", "ui/m/m_stroj.js", "ui/portal_page.js"):
            text = citaj(ROOT, rel)
            self.assertIsNone(re.search(r"(?<!\d)\d{9,13}(?!\d)", text), rel)
            self.assertNotIn("/" + "home/", text, rel)
            self.assertLess(len(text.splitlines()), 800, rel)
        for rel in nove:
            for slovo in ("ben" + "ben", "off" + "ice"):
                self.assertNotIn(slovo, os.path.basename(rel).lower(), rel)
        for rel in ("src/modules/stroj_sken_dopln.py", "src/modules/stroj_ukony.py"):
            text = citaj(ROOT, rel)
            self.assertIsNone(re.search(r"shell\s*=\s*True|os\.system|popen|import sqlite3|import db", text, re.I), rel)
            self.assertIsNone(re.search(r"\[[^\]]*[\"']claude[\"'][^\]]*--", text), rel)
        from src.api import routes_static
        self.assertEqual(routes_static.STATIC["/stroj.css"][0], "stroj.css")
        self.assertIn('<link rel="stylesheet" href="stroj.css">', citaj(ROOT, "ui", "index.html")); self.assertIn('<link rel="stylesheet" href="/stroj.css">', citaj(ROOT, "ui", "portal.html"))
        for trieda in (".str-uk-zle", ".str-prikaz code", ".str-novsia", ".str-zm", ".p-stav-ok", ".p-stav-pozor", ".p-stav-zle"):
            self.assertIn(trieda, citaj(ROOT, "ui", "stroj.css"))
        for trieda in (".m-str-uk.zle", ".m-str-prikaz", ".m-str-kod", ".m-str-zm"):
            self.assertIn(trieda, citaj(ROOT, "ui", "m", "m.css"))
        self.assertNotIn("style=", citaj(ROOT, "ui", "stroj.js")); self.assertNotIn(".style", citaj(ROOT, "ui", "m", "m_stroj.js")); self.assertNotIn("style=", citaj(ROOT, "ui", "portal_page.js"))
        skript = citaj(ROOT, "scripts", "stroj_sken.py")
        self.assertIn('"aktualizacia"', skript)                                                                              # zdroj skenu po aktualizácii produktu
        self.assertIn("timedatectl", stroj_sken.PRIKAZY)
        vzor = json.loads(citaj(ROOT, "config", "local-defaults.example.json"))
        self.assertEqual(vzor[dopln.KLUC_CENTRALA], "")                                                                      # vzorové nastavenia: kľúč je, hodnota prázdna


if __name__ == "__main__":
    unittest.main()
