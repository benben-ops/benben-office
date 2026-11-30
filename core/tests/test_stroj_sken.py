"""Hardvér a systém – zber údajov (src/modules/stroj_sken.py). Testy NEČÍTAJÚ skutočný stroj: sken dostane náhradný koreň súborového
systému (vymyslené súbory /proc, /sys, /etc), náhradný spúšťač príkazov a náhradné funkcie disku, hľadania programov a spojenia.
Skutočný systemctl ani sieť sa nevolajú; program Claude sa nespúšťa nikdy (test to stráži)."""
import os
import shutil
import subprocess
import unittest
from unittest import mock

from tests import helpers
from src.modules import stroj_sken

GB = 1024 ** 3
CPU = "".join("processor\t: %d\nmodel name\t: Skusobny Procesor 3000\nflags\t\t: fpu vme sse2%s\n\n" % (i, "{H}") for i in range(4))
MEM = "MemTotal:       16000000 kB\nMemFree:         1000000 kB\nMemAvailable:    8000000 kB\nSwapTotal:       4000000 kB\nSwapFree:        3000000 kB\n"
OSR = 'NAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\nID_LIKE=debian\nPRETTY_NAME="Ubuntu 24.04 LTS"\n'
SLUZBA, CAS_Z, CAS_C = "jadro-test.service", "zaloha-test.timer", "cistenie-test.timer"
SHOW = "LoadState=loaded\nActiveState=active\nUnitFileState=enabled\nResult=success\nNextElapseUSecRealtime=Fri 2026-01-02 03:15:00 CET\nLastTriggerUSec=Thu 2026-01-01 03:15:00 CET\n"


def strom(koren, subory):
    for cesta, text in subory.items():
        p = os.path.join(koren, cesta.lstrip("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)


def fyzicky(hypervisor=False):
    return {"/proc/sys/kernel/hostname": "stroj-test\n", "/proc/sys/kernel/osrelease": "6.8.0-test\n", "/proc/cpuinfo": CPU.replace("{H}", " hypervisor" if hypervisor else ""),
            "/proc/meminfo": MEM, "/proc/loadavg": "2.00 4.00 8.00 1/100 1234\n", "/proc/uptime": "90000.55 1.0\n", "/proc/version": "Linux version 6.8.0-test (gcc)\n",
            "/proc/mounts": "/dev/a / ext4 rw 0 0\n", "/etc/os-release": OSR, "/etc/timezone": "Europe/Testovo\n",
            "/sys/class/dmi/id/sys_vendor": "Vyrobca\n", "/sys/class/dmi/id/product_name": "Model X\n", "/sys/class/dmi/id/chassis_type": "3\n",
            "/sys/block/sda/size": "2000000\n", "/sys/block/sda/queue/rotational": "1\n", "/sys/block/sda/device/model": "Platna 1\n",
            "/sys/block/nvme0n1/size": "1000000\n", "/sys/block/nvme0n1/queue/rotational": "0\n", "/sys/block/loop0/size": "500\n",
            "/sys/class/thermal/thermal_zone0/temp": "41000\n", "/sys/class/thermal/thermal_zone1/temp": "52500\n", "/var/lib/systemd/linger/tester": "",
            "/var/lib/update-notifier/updates-available": "\n0 updates can be applied immediately.\n", "/var/lib/apt/periodic/update-success-stamp": "",
            "/etc/apt/apt.conf.d/20auto-upgrades": 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n'}


class Prikazy:
    """Náhradný spúšťač: odpoveď podľa začiatku príkazu (meno programu + parametre); zaznamená každé volanie."""

    def __init__(self, odpovede=None, chyba=None):
        self.volania, self.chyba = [], chyba or {}
        self.odpovede = {"systemd-detect-virt": (1, "none\n"), "systemctl --user show-environment": (0, "A=1\n"), "loginctl": (0, "yes\n"),
                         "systemctl --user show": (0, SHOW), "systemctl --user --failed": (0, ""), "git --version": (0, "git version 2.0\n"),
                         "tmux": (0, "tmux 3.0\n"), "unzip": (0, "UnZip 6.00\nriadok 2\n"), "bun": (0, "1.0.0\n"), "systemctl --version": (0, "systemd 255\n+PAM\n"),
                         "git -C": (0, "abc1234\n"), "timedatectl": (0, "yes\n")}
        self.odpovede.update(odpovede or {})

    def __call__(self, argv, limit):
        self.volania.append((list(argv), limit))
        kluc = " ".join([os.path.basename(argv[0])] + list(argv[1:]))
        for zaciatok, e in self.chyba.items():
            if kluc.startswith(zaciatok):
                raise e
        for zaciatok in sorted(self.odpovede, key=len, reverse=True):
            if kluc.startswith(zaciatok):
                return self.odpovede[zaciatok]
        return 1, ""


class TStrojSken(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "stroj_sken")
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.koren, self.inst = os.path.join(self.tmp, "koren"), os.path.join(self.tmp, "inst")
        os.makedirs(self.koren)
        strom(self.inst, {"VERSION": "9.9.9\n", ".git/HEAD": "x", "data/emailtasks.db": "d" * 1000, "data/emailtasks.db-wal": "w" * 24, "data/attachments/a/b.bin": "p" * 300,
                          "data/backups/db/emailtasks-1.db": "z" * 50, "data/backups/db/emailtasks-2.db": "z" * 70, "data/backups/db/poznamka.txt": "x", "logs/a.log": "l" * 40})
        os.utime(os.path.join(self.inst, "data/backups/db/emailtasks-1.db"), (1000, 1000))
        os.utime(os.path.join(self.inst, "data/backups/db/emailtasks-2.db"), (5000, 5000))
        self.disky = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, **k):
        d = os.path.join(self.inst, "data")
        c = {"instalacia": self.inst, "data": d, "databaza": os.path.join(d, "emailtasks.db"), "prilohy": os.path.join(d, "attachments"), "zalohy": os.path.join(d, "backups", "db"),
             "logy": os.path.join(self.inst, "logs"), "domov": os.path.join(self.tmp, "domov"), "port": 8123, "host": "127.0.0.1", "ucet": "tester", "jadra": 4, "architektura": "x86_64",
             "jednotky": {"sluzba": SLUZBA, "casovace": [CAS_Z, CAS_C], "zaloha": CAS_Z}}
        c.update(k)
        return c

    def disk(self, cesta):
        self.disky.append(cesta)
        doma = cesta.startswith(os.path.join(self.tmp, "domov")) or cesta == self.tmp
        return {"zariadenie": 2 if doma else 1, "velkost": 100 * GB, "volne": (10 if doma else 40) * GB, "obsadene": (90 if doma else 60) * GB, "inody": 1000, "inody_volne": 250}

    def sken(self, subory=None, prikazy=None, ktory=None, spoj=True, **cfg):
        strom(self.koren, fyzicky() if subory is None else subory)
        self.p = prikazy or Prikazy()
        programy = {n: "/usr/bin/" + n for n in ("python3", "git", "tmux", "unzip", "bun", "systemctl", "claude")} if ktory is None else ktory
        return stroj_sken.zber(self.cfg(**cfg), koren=self.koren, spustac=self.p, disk=self.disk, ktory=programy.get, spoj=lambda port: spoj, teraz=10000)

    def test_01_fyzicky_stroj_kazda_skupina(self):
        s = self.sken()
        i, h, y = s["identita"], s["hardver"], s["system"]
        self.assertEqual((i["nazov_stroja"], i["ucet"], i["pasmo"], i["vyrobca"], i["model"], i["typ"], i["prostredie"]),
                         ("stroj-test", "tester", "Europe/Testovo", "Vyrobca", "Model X", "stolný počítač", "fyzicky"))
        self.assertEqual((h["procesor"], h["jadra"], h["jadra_dostupne"], h["architektura"], h["pamat_kb"], h["swap_kb"], h["pamat_limit_kb"]),
                         ("Skusobny Procesor 3000", 4, 4, "x86_64", 16000000, 4000000, None))
        self.assertEqual([(d["nazov"], d["velkost"], d["druh"], d["model"]) for d in h["disky"]],
                         [("nvme0n1", 1000000 * 512, "SSD", None), ("sda", 2000000 * 512, "otočný", "Platna 1")])       # loop0 sa neráta
        self.assertEqual(h["teplota_c"], 52.5)
        self.assertEqual((y["distribucia"], y["id"], y["verzia"], y["jadro"], y["beh_s"], y["sluzby_uctu"], y["zotrvanie"], y["restart_caka"]),
                         ("Ubuntu 24.04 LTS", "ubuntu", "24.04", "6.8.0-test", 90000, True, True, False))
        body = s["ulozisko"]["body"]
        self.assertEqual([b["ucely"] for b in body], [["koreň systému", "priečinok inštalácie", "dáta", "zálohy"], ["domovský priečinok"]])   # rovnaký disk len raz
        self.assertEqual((body[0]["percent"], body[0]["volne"], body[0]["inody_volne_pct"], body[1]["percent"]), (60.0, 40 * GB, 25.0, 90.0))
        self.assertEqual(s["ulozisko"]["velkosti"], {"databaza": 1024, "prilohy": 300, "zalohy": 121, "logy": 40})
        p = s["pamat"]
        self.assertEqual((p["dostupna_kb"], p["dostupna_pct"], p["swap_pouzite_pct"], p["zataz"], p["zataz15_na_jadro"]), (8000000, 50.0, 25.0, [2.0, 4.0, 8.0], 2.0))
        self.assertEqual(s["siet"], {"port": 8123, "rozsah": "len tento počítač", "pocuva": True})
        g = s["programy"]
        self.assertEqual((g["git"]["verzia"], g["tmux"]["verzia"], g["unzip"]["verzia"], g["bun"]["verzia"], g["systemd"]["verzia"]), ("git version 2.0", "tmux 3.0", "UnZip 6.00", "1.0.0", "systemd 255"))
        self.assertTrue(g["python3"]["pritomny"] and g["python3"]["sqlite"])
        self.assertEqual(g["claude"], {"pritomny": True, "cesta": "/usr/bin/claude", "verzia": None})
        j = s["jednotky"]
        self.assertEqual((j["sluzba"]["nazov"], j["sluzba"]["existuje"], j["sluzba"]["aktivna"], j["sluzba"]["zapnuta"]), (SLUZBA, True, "active", "enabled"))
        self.assertEqual([(c["nazov"], c["posledny_vysledok"], c["dalsi_beh"]) for c in j["casovace"]], [(CAS_Z, "success", "Fri 2026-01-02 03:15:00 CET"), (CAS_C, "success", "Fri 2026-01-02 03:15:00 CET")])
        self.assertEqual((j["zlyhane"], j["zaloha"]), ([], CAS_Z))
        self.assertEqual(s["zalohy"], {"posledna_ts": 5000, "posledna_velkost": 70, "pocet": 2, "overenie": None})                           # súbor, ktorý nie je záloha, sa neráta
        self.assertEqual(s["verzia"], {"produkt": "9.9.9", "zmena": "abc1234"})
        self.assertEqual((s["nezistene"], s["cas_ts"], s["schema"]), ({}, 10000, 1))
        self.assertEqual(len(s["bez_prav"]), 5)

    def test_02_virtualny_kontajner_wsl(self):
        self.assertEqual(self.sken(prikazy=Prikazy({"systemd-detect-virt": (0, "kvm\n")}))["identita"]["prostredie"], "virtualny")
        s = self.sken(fyzicky(hypervisor=True), Prikazy(chyba={"systemd-detect-virt": FileNotFoundError()}))
        self.assertEqual((s["identita"]["prostredie"], s["identita"]["prostredie_detail"]), ("virtualny", "podľa príznaku procesora"))
        subory = fyzicky(); subory.update({"/.dockerenv": "", "/sys/fs/cgroup/memory.max": str(2 * GB) + "\n", "/sys/fs/cgroup/memory.current": str(GB // 2) + "\n"})
        s = self.sken(subory)
        self.assertEqual(s["identita"]["prostredie"], "kontajner")
        self.assertEqual((s["hardver"]["pamat_kb"], s["hardver"]["pamat_limit_kb"]), (16000000, 2 * 1024 * 1024))            # obe hodnoty: hostiteľ aj limit
        self.assertEqual((s["pamat"]["plati_limit"], s["pamat"]["spolu_kb"], s["pamat"]["dostupna_pct"]), (True, 2 * 1024 * 1024, 75.0))   # platí limit kontajnera
        shutil.rmtree(self.koren); os.makedirs(self.koren)
        subory = fyzicky(); subory["/proc/version"] = "Linux version 5.15 (gcc) microsoft-standard-WSL2\n"
        self.assertEqual(self.sken(subory)["identita"]["prostredie"], "wsl")

    def test_03_chybajuce_subory_a_programy_nie_su_v_poriadku(self):
        chyba = FileNotFoundError()
        s = self.sken({}, Prikazy(chyba={"systemctl": chyba, "loginctl": chyba, "systemd-detect-virt": chyba, "git": chyba}), ktory={}, spoj=None,
                      zalohy=os.path.join(self.tmp, "nie-je"), port=None, jednotky={"sluzba": SLUZBA, "casovace": [], "zaloha": ""})
        nez = s["nezistene"]
        for kluc in ("identita.nazov_stroja", "identita.vyrobca", "identita.typ", "identita.prostredie", "hardver.procesor", "hardver.jadra", "hardver.pamat_kb", "hardver.disky",
                     "hardver.teplota_c", "system.distribucia", "system.jadro", "system.beh_s", "system.zotrvanie", "system.restart_caka", "pamat.dostupna", "pamat.zataz",
                     "siet.port", "jednotky.sluzba", "jednotky.zlyhane", "verzia.zmena"):
            self.assertIn(kluc, nez)
            self.assertTrue(nez[kluc].strip())
        self.assertIsNone(s["identita"]["nazov_stroja"]); self.assertIsNone(s["hardver"]["pamat_kb"]); self.assertIsNone(s["pamat"]["dostupna_pct"])
        self.assertEqual((s["system"]["sluzby_uctu"], s["jednotky"]["sluzba"]["zistene"]), (False, False))                 # systemd účtu nie je → známy stav „nedostupné“
        self.assertEqual({k: v["pritomny"] for k, v in s["programy"].items()}, {"python3": True, "git": False, "tmux": False, "unzip": False, "bun": False, "systemd": False, "claude": False})
        self.assertEqual(s["zalohy"], {"posledna_ts": None, "posledna_velkost": None, "pocet": 0, "overenie": None})                         # priečinok záloh nie je = ešte nikdy nebežala
        self.assertEqual(s["siet"]["pocuva"], None)

    def test_04_casovy_limit_prikazu_a_celeho_skenu(self):
        p = Prikazy(chyba={"systemctl --user show " + SLUZBA: subprocess.TimeoutExpired("systemctl", 5)})
        s = self.sken(prikazy=p)
        self.assertEqual(s["jednotky"]["sluzba"]["zistene"], False)
        self.assertIn("neodpovedal do 5 s", s["nezistene"]["jednotky.sluzba"])
        self.assertTrue(all(limit == stroj_sken.LIMIT_PRIKAZ for _a, limit in p.volania))                                   # každý príkaz dostane limit
        self.assertEqual(s["jednotky"]["casovace"][0]["zistene"], True)                                                    # ostatné príkazy bežia ďalej
        cas = {"t": 0.0}

        def hodiny():
            return cas["t"]

        def pomaly(argv, limit):
            cas["t"] += 16                                                                                                  # každý príkaz „trvá“ 16 s
            return (1, "none\n") if "detect-virt" in argv[0] else (0, "A=1\n")
        strom(self.koren, fyzicky())
        s = stroj_sken.zber(self.cfg(), koren=self.koren, spustac=pomaly, disk=self.disk, ktory={"git": "/usr/bin/git"}.get, spoj=lambda port: True, hodiny=hodiny, teraz=1)
        self.assertEqual(s["prikazov"], 2)                                                                                  # po 30 s sa ďalšie príkazy už nespustia
        self.assertIn("vypršal časový limit celého skenu", s["nezistene"]["jednotky.sluzba"])
        self.assertIn("jednotky.zlyhane", s["nezistene"])

    def test_05_len_pevny_zoznam_prikazov_a_claude_sa_nespusta(self):
        s = self.sken(jednotky={"sluzba": "zla; rm -rf x.service", "casovace": ["../x.timer", CAS_Z], "zaloha": CAS_Z})
        for argv, _limit in self.p.volania:
            self.assertIsInstance(argv, list)
            self.assertIn(os.path.basename(argv[0]), stroj_sken.PRIKAZY)
            self.assertNotIn("claude", " ".join(argv))
            self.assertNotIn("rm -rf", " ".join(argv)); self.assertNotIn("../x.timer", argv)
        self.assertNotIn("claude", stroj_sken.PRIKAZY)
        self.assertEqual((s["jednotky"]["sluzba"]["platny"], s["jednotky"]["casovace"][0]["platny"], s["jednotky"]["casovace"][1]["platny"]), (False, False, True))
        z = stroj_sken._Zber(self.koren, self.p, None)
        pred = len(self.p.volania)
        self.assertEqual(z.prikaz(["/usr/bin/claude", "--version"]), (None, "príkaz nie je v pevnom zozname skenu"))
        self.assertEqual(z.prikaz(["sh", "-c", "id"])[0], None)
        self.assertEqual(len(self.p.volania), pred)                                                                         # spúšťač sa vôbec nezavolal
        self.assertEqual(z.prikaz(["git", "--version"], ok=(0,))[0], "git version 2.0\n")
        self.assertEqual(z.prikaz(["systemd-detect-virt"]), (None, "príkaz systemd-detect-virt skončil chybou (kód 1)"))
        dlhy = stroj_sken._Zber(self.koren, lambda a, l: (0, "x" * 9000), None).prikaz(["git", "--version"])[0]
        self.assertEqual(len(dlhy), stroj_sken.VYSTUP_MAX)                                                                  # výstup orezaný

    def test_06_predvoleny_spustac_bez_shellu_s_limitom(self):
        with mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=0, stdout="ok")) as run:
            self.assertEqual(stroj_sken._spustac(["git", "--version"], 5), (0, "ok"))
        a, k = run.call_args
        self.assertEqual((a[0], k["shell"], k["timeout"], k["stdin"], k["env"]["LC_ALL"]), (["git", "--version"], False, 5, subprocess.DEVNULL, "C"))
        self.assertLessEqual(set(k["env"]), {"PATH", "LC_ALL", "LANG", "HOME", "USER", "LOGNAME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"})   # nič iné z prostredia služby

    def test_07_sietovy_disk_sa_nemeria(self):
        subory = fyzicky()
        subory["/proc/mounts"] = "/dev/a / ext4 rw 0 0\nserver:/x %s nfs4 rw 0 0\n" % os.path.realpath(os.path.join(self.inst, "data"))
        s = self.sken(subory)
        siet = [b for b in s["ulozisko"]["body"] if b.get("sietovy")]
        self.assertEqual([b["ucely"] for b in siet], [["dáta"], ["zálohy"]])
        self.assertFalse([c for c in self.disky if c.startswith(os.path.join(self.inst, "data"))])                          # na sieťový disk sa sken ani nepozrel
        self.assertEqual(stroj_sken._suborovy_system(stroj_sken._Zber(self.koren, None, None), "/kdekolvek"), "ext4")

    def test_08_velkost_priecinka_s_limitom_a_spojenie(self):
        self.assertEqual(stroj_sken.velkost_priecinka(os.path.join(self.inst, "data", "attachments")), 300)
        self.assertIsNone(stroj_sken.velkost_priecinka(os.path.join(self.tmp, "nie-je")))
        cas = iter(range(0, 1000, 10))
        self.assertIsNone(stroj_sken.velkost_priecinka(self.inst, limit=5, hodiny=lambda: next(cas)))                       # nestihlo sa → nezmerané, nie nula
        s = self.sken(host="0.0.0.0", spoj=False)
        self.assertEqual((s["siet"]["pocuva"], s["siet"]["rozsah"]), (False, "všetky adresy"))
        with mock.patch("socket.create_connection", side_effect=ConnectionRefusedError()) as cc:
            self.assertIs(stroj_sken._spoj(8123), False)
        self.assertEqual(cc.call_args[0][0], ("127.0.0.1", 8123))                                                           # skúša sa len vlastný port na tomto počítači
        with mock.patch("socket.create_connection", side_effect=OSError()):
            self.assertIsNone(stroj_sken._spoj(8123))

    def test_09_zlyhane_jednotky_zotrvanie_a_iny_system(self):
        p = Prikazy({"systemctl --user --failed": (0, "ina.service loaded failed failed Ina\n%s loaded failed failed X\nzaloha-test.service loaded failed failed Y\n" % SLUZBA),
                     "loginctl": (0, "no\n")})
        s = self.sken(prikazy=p)
        self.assertEqual((s["jednotky"]["zlyhane"], s["system"]["zotrvanie"]), (["ina.service"], False))                    # sledované jednotky majú vlastné riadky
        subory = fyzicky(); subory["/var/run/reboot-required"] = ""
        s = self.sken(subory, Prikazy(chyba={"loginctl": FileNotFoundError()}))
        self.assertEqual((s["system"]["zotrvanie"], s["system"]["restart_caka"]), (True, True))                             # náhradný zdroj: značka zotrvania v systéme
        i = stroj_sken.iny_system()
        self.assertTrue(i["iny_system"] and i["system"]["distribucia"])

    def test_verzia_jadro_alebo_koren_produktu(self):
        """Súbor verzie: najprv priečinok jadra; o úroveň vyššie LEN keď je tam INSTALL.md aj install/update.sh (znaky koreňa produktu)."""
        self.assertEqual(self.sken()["verzia"], {"produkt": "9.9.9", "zmena": "abc1234"})            # jadro má vlastný súbor aj správu verzií
        strom(self.tmp, {"VERSION": "1.2.3\n", ".git/HEAD": "x"})                                    # o úroveň vyššie je len cudzí priečinok
        s = self.sken()
        self.assertEqual(s["verzia"]["produkt"], "9.9.9")                                             # jadro má prednosť
        self.assertEqual([v[0][2] for v in self.p.volania if v[0][1:2] == ["-C"]], [self.inst])
        os.unlink(os.path.join(self.inst, "VERSION")); shutil.rmtree(os.path.join(self.inst, ".git"))
        for chyba in ({}, {"INSTALL.md": "x"}, {"install/update.sh": "x"}):                           # bez oboch znakov sa vyššie nehľadá
            shutil.rmtree(os.path.join(self.tmp, "install"), ignore_errors=True)
            if os.path.exists(os.path.join(self.tmp, "INSTALL.md")):
                os.unlink(os.path.join(self.tmp, "INSTALL.md"))
            strom(self.tmp, chyba)
            s = self.sken()
            self.assertEqual(s["verzia"], {"produkt": None, "zmena": None}, chyba)
            self.assertEqual(set(s["nezistene"]) & {"verzia.produkt", "verzia.zmena"}, {"verzia.produkt", "verzia.zmena"})
            self.assertFalse(any(v[0][1:2] == ["-C"] for v in self.p.volania))                        # git sa nad cudzím priečinkom nespúšťa
        strom(self.tmp, {"INSTALL.md": "x", "install/update.sh": "x"})                                # koreň produktu: jadro je jeho podpriečinok
        s = self.sken()
        self.assertEqual(s["verzia"], {"produkt": "1.2.3", "zmena": "abc1234"})
        self.assertEqual([v[0][2] for v in self.p.volania if v[0][1:2] == ["-C"]], [self.tmp])
        strom(self.inst, {"VERSION": "\n"})                                                           # prázdny súbor v jadre = pravdivá veta, vyššie sa neberie
        s = self.sken()
        self.assertIsNone(s["verzia"]["produkt"]); self.assertIn("prázdny", s["nezistene"]["verzia.produkt"])


class TestNajdiProgram(unittest.TestCase):
    """Program nainštalovaný do účtu (bun) sa nájde aj s krátkym PATH služby a časovača (nález 21. 11. 2026)."""

    def test_priecinok_uctu(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".bun", "bin"))
            c = os.path.join(d, ".bun", "bin", "bun")
            open(c, "w").close()
            self.assertIsNone(stroj_sken.najdi_program("bun", which=lambda n: None, domov=d))   # nespustiteľný súbor sa neráta
            os.chmod(c, 0o755)
            self.assertEqual(stroj_sken.najdi_program("bun", which=lambda n: None, domov=d), c)
            self.assertEqual(stroj_sken.najdi_program("bun", which=lambda n: "/usr/bin/bun", domov=d), "/usr/bin/bun")   # PATH má prednosť
            self.assertIsNone(stroj_sken.najdi_program("tmux", which=lambda n: None, domov=d))


if __name__ == "__main__":
    unittest.main()
