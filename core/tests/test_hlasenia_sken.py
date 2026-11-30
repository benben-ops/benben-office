"""Hlásenia nad skenom (src/modules/hlasenia_sken.py; krok 2 plánu Hlásení) – sekcie Zálohy a Stav počítača čítajú posledný sken modulu
„Hardvér a systém“. Sken je vymyslený súbor v dočasnom priečinku; skutočný stroj sa nečíta, žiadny proces sa nespúšťa (vyžiadanie čerstvého
skenu je nahradené funkciou), nič sa neposiela.
H1 všetko v poriadku: obe sekcie zelené, riadky zo skenu, hlavička 3/3, evidencia Automatizácie ok (nie preskočené).
H2 oranžová: záloha ešte nebežala (pravdivá veta), stará záloha, zlyhaná jednotka účtu, vypnutý časovač, vypnuté zotrvanie účtu.
H3 červená: plný disk, služba jadra nebeží, príliš stará záloha; hlavička počíta alarmy.
H4 nedá sa zistiť nikdy nie je v poriadku: nečitateľný údaj, údaj chýbajúci v skene, sken z iného systému.
H5 starý sken → vyžiada sa čerstvý (náhradný proces) a použije sa; čerstvý sken sa nevyžiada.
H6 vyžiadanie zlyhá (kód, vypršanie limitu, výnimka) → posledný sken + veta o jeho veku, stav nie je zelený; druhá sekcia nečaká znova.
H7 sken nie je nastavený → „zatiaľ sa nekontroluje“ (bez kontroly), žiadne vyžiadanie; sken nastavený, ale žiadny výsledok → oranžová s dôvodom.
H8 inštalácia s vlastnými kontrolami: text správy je len z nich; všeobecná kontrola popri nich zapíše výsledok mimo zoznamu sekcií
   a do evidencie Automatizácie; chyba vlastnej kontroly ani pokazený sken správu nezhodia.
H9 čistota nového súboru (žiadne údaje konkrétnej inštalácie).
H10 kroky 7 a 8 modulu „Hardvér a systém“ (aktualizácie systému, reštart, čas, teplota, prihlásenie, verzia programu) ranný súhrn NEMENIA:
    riadky oboch sekcií, ich stav aj celý text správy sú zhodné so skenom bez týchto údajov."""
import json
import os
import re
import shutil
import time
import types
import unittest

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HDIR = os.path.join(ROOT, "tests", "_tmp", "hlasenia")
os.environ["HLASENIA_DIR"] = HDIR

from src.store import db  # noqa: E402
from src.modules import reports, hlasenia_sken as HS, stroj_stav, automatizacia as A  # noqa: E402
from tests.test_stroj_stav import sken as vzor_skenu, jednotka  # noqa: E402

UID = 1
GB = 1024 ** 3
NOW = time.mktime((2027, 1, 15, 7, 0, 0, 0, 0, -1))
KLUCE = ("stroj.priecinok", "stroj.prahy", "stroj.jednotky", "stroj.historia_dni", reports.SEKCIE_KEY)
_NIC = object()


def sken(pred_s=600, **zmeny):
    s = vzor_skenu()
    s["cas_ts"] = int(NOW - pred_s)
    s["zalohy"]["posledna_ts"] = int(NOW - 4 * 3600)
    s.update(zmeny)
    return s


class THlaseniaSken(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        helpers.tmp_db("thl")
        helpers.init_db_isolated()
        cls.local_orig = {k: db.LOCAL_DEFAULTS.get(k, _NIC) for k in KLUCE}
        cls.orig = (reports.produce_posta, reports._local, HS._spusti_sken, HS._cas)

    @classmethod
    def tearDownClass(cls):
        reports.produce_posta, reports._local, HS._spusti_sken, HS._cas = cls.orig
        for k, v in cls.local_orig.items():
            db.LOCAL_DEFAULTS.pop(k, None) if v is _NIC else db.LOCAL_DEFAULTS.__setitem__(k, v)
        shutil.rmtree(os.path.join(helpers.TMP_DIR, "hl_sken"), ignore_errors=True)

    def setUp(self):
        shutil.rmtree(HDIR, ignore_errors=True)
        os.makedirs(HDIR)
        self.dir = os.path.join(helpers.TMP_DIR, "hl_sken", "skeny-stroja")
        shutil.rmtree(os.path.dirname(self.dir), ignore_errors=True)
        os.makedirs(self.dir)
        for k in KLUCE:
            db.LOCAL_DEFAULTS.pop(k, None)
        db.LOCAL_DEFAULTS["stroj.priecinok"] = self.dir
        self.ziadosti = []
        reports._local = lambda: None                                  # inštalácia bez vlastných kontrol (prepíše len H8)
        reports.produce_posta = lambda conn, uid, now=None: reports.write_status("posta", "ok", "Pošta a prípady", ["P1"], ts=reports.now_iso(now))
        HS._spusti_sken = self._ziadost(2)
        HS._cas = time.time
        HS._stav.update(chyba_ts=0.0, dovod="")
        conn = db.get_conn()
        conn.execute("DELETE FROM settings WHERE key LIKE 'report.%'")
        conn.commit(); conn.close()

    def _ziadost(self, kod, novy=None):
        def f():
            self.ziadosti.append(kod)
            if isinstance(kod, Exception):
                raise kod
            if novy is not None:
                self.uloz(novy)
            return kod
        return f

    def uloz(self, s):
        with open(os.path.join(self.dir, "posledny.json"), "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False) if not isinstance(s, str) else f.write(s)

    def sekcie(self, s=None):
        if s is not None:
            self.uloz(s)
        reports.produce_zalohy(NOW); reports.produce_infra(NOW)
        return reports.read_status("zalohy"), reports.read_status("infra")

    def sprava(self):
        conn = db.get_conn()
        try:
            return reports.build(conn, UID, NOW, weekly=False)[0]
        finally:
            conn.close()

    # H1
    def test_h1_vsetko_v_poriadku(self):
        z, i = self.sekcie(sken())
        self.assertEqual((z["status"], z["title"], i["status"], i["title"]), ("ok", "Zálohy", "ok", "Stav počítača"))
        self.assertEqual(z["lines"], ["Posledná záloha databázy: pred 4 h · 5,0 MB", "Počet uložených záloh: 7", "Časovač zálohy: zapnutý"])
        self.assertEqual(i["lines"], ["Disk: koreň systému, priečinok inštalácie: obsadené 50,0 % · voľné 50,0 GB z 100,0 GB", "Dostupná pamäť: 8,0 GB (50,0 %)",
                                      "Služba jadra jadro-test.service: beží", "Časovač cistenie-test.timer: zapnutý", "Ostatné zlyhané jednotky účtu: žiadne"])
        self.assertEqual((z["meta"]["nad_skenom"], z["meta"]["sken_dovod"], z["meta"]["sken_vek_h"]), (True, "", 0.2))
        self.assertNotIn(reports.META_NEKONTROLUJE, z["meta"]); self.assertEqual(self.ziadosti, [])
        text = self.sprava()
        self.assertIn("🟢 3/3 modulov OK | 🟠 0 upozornení | 🔴 0 alarmov</b>", text); self.assertNotIn("⚪", text); self.assertNotIn("nekontroluje", text)
        self.assertIn("<b>💾 Zálohy</b> 🟢\nPosledná záloha databázy: pred 4 h", text); self.assertIn("<b>🖥 Stav počítača</b> 🟢\nDisk: ", text)
        conn = db.get_conn()
        try:
            ov = {m["modul"]: m for m in reports.overview(conn, UID, NOW)["modules"]}
            A.adapter_reports(conn)
            behy = {k: A.posledny_beh(conn, "hlasenie-" + k) for k in ("zalohy", "infra")}
            popri = A.posledny_beh(conn, "hlasenie-zalohy-nad-skenom")
        finally:
            conn.close()
        for k in ("zalohy", "infra"):                                   # kontrola beží → v evidencii už nie je „preskočené“
            self.assertEqual((behy[k]["status"], ov[k]["unchecked"], ov[k]["status"]), ("ok", False, "ok"))
        self.assertIn("Posledná záloha databázy", behy["zalohy"]["vysledok"]); self.assertIsNone(popri)
        self.assertFalse(os.path.exists(os.path.join(HDIR, HS.PRIECINOK_POPRI)))   # bez vlastných kontrol sa nič „popri“ nezapisuje

    # H2
    def test_h2_oranzova(self):
        z, _ = self.sekcie(sken(zalohy={"posledna_ts": None, "posledna_velkost": None, "pocet": 0}))
        self.assertEqual(z["status"], "warn")
        self.assertEqual(z["lines"][0], "🟠 Posledná záloha databázy: ešte nikdy nebežala – Databáza zatiaľ nemá žiadnu zálohu.")
        self.assertEqual(len(z["lines"]), 2)                            # počet záloh v skene nie je – nie je to chyba, riadok sa nevymýšľa
        z, _ = self.sekcie(sken(zalohy={"posledna_ts": int(NOW - 30 * 3600), "posledna_velkost": 100, "pocet": 3}))
        self.assertEqual(z["status"], "warn"); self.assertTrue(z["lines"][0].startswith("🟠 Posledná záloha databázy: pred 30 h"))
        s = sken()
        s["jednotky"]["zlyhane"] = ["ina-test.service"]
        s["jednotky"]["casovace"][0] = jednotka("zaloha-test.timer", aktivna="inactive")
        s["system"]["zotrvanie"] = False
        s["programy"]["tmux"] = {"pritomny": False}                     # chýbajúci program centrály do ranného súhrnu nepatrí
        z, i = self.sekcie(s)
        self.assertEqual((z["status"], i["status"]), ("warn", "warn"))
        self.assertTrue(any(x.startswith("🟠 Časovač zálohy: vypnutý") for x in z["lines"]))
        self.assertTrue(any(x.startswith("🟠 Ostatné zlyhané jednotky účtu: 1: ina-test.service") for x in i["lines"]))
        self.assertTrue(any(x.startswith("🟠 Zotrvanie účtu po reštarte: vypnuté") for x in i["lines"]))
        self.assertFalse(any("zaloha-test.timer" in x or "tmux" in x for x in i["lines"]))   # časovač zálohy je len v sekcii Zálohy
        self.assertIn("🟢 1/3 modulov OK | 🟠 2 upozornení | 🔴 0 alarmov</b>", self.sprava())

    # H3
    def test_h3_cervena(self):
        s = sken(zalohy={"posledna_ts": int(NOW - 60 * 3600), "posledna_velkost": 100, "pocet": 3})
        s["ulozisko"]["body"][0].update(percent=96.0, volne=4 * GB, obsadene=96 * GB)
        s["jednotky"]["sluzba"] = jednotka("jadro-test.service", aktivna="failed")
        z, i = self.sekcie(s)
        self.assertEqual((z["status"], i["status"]), ("alarm", "alarm"))
        self.assertTrue(z["lines"][0].startswith("🔴 Posledná záloha databázy: pred 2 dní"))
        self.assertTrue(i["lines"][0].startswith("🔴 Disk: ")); self.assertTrue(any(x.startswith("🔴 Služba jadra jadro-test.service: zlyhala") for x in i["lines"]))
        text = self.sprava()
        self.assertIn("🟢 1/3 modulov OK | 🟠 0 upozornení | 🔴 2 alarmov</b>", text); self.assertIn("<b>💾 Zálohy</b> 🔴", text)
        conn = db.get_conn()
        try:
            A.adapter_reports(conn)
            self.assertEqual(A.posledny_beh(conn, "hlasenie-infra")["status"], "error")
        finally:
            conn.close()

    # H4
    def test_h4_neda_sa_zistit_nie_je_ok(self):
        s = sken(zalohy={"posledna_ts": None, "posledna_velkost": None, "pocet": None}, nezistene={"zalohy.posledna": "priečinok záloh sa nedá prečítať"})
        s["pamat"]["dostupna_pct"] = None
        z, i = self.sekcie(s)
        self.assertEqual((z["status"], i["status"]), ("warn", "warn"))
        self.assertEqual(z["lines"][0], "⚪ Posledná záloha databázy: nedá sa zistiť – Priečinok záloh sa nedá prečítať.")
        self.assertTrue(any(x.startswith("⚪ Dostupná pamäť: nedá sa zistiť") for x in i["lines"]))
        s = sken()
        del s["jednotky"]                                               # sken, ktorý údaj vôbec nenesie
        s["ulozisko"]["body"] = []
        z, i = self.sekcie(s)
        self.assertEqual((z["status"], i["status"]), ("warn", "warn"))
        self.assertIn("⚪ Disk: nedá sa zistiť – sken tento údaj neobsahuje.", i["lines"]); self.assertIn("⚪ Služba jadra: nedá sa zistiť – sken tento údaj neobsahuje.", i["lines"])
        self.assertTrue(any(x.startswith("⚪ Časovač zálohy: nedá sa zistiť") for x in z["lines"]))
        self.assertTrue(any(x.startswith("⚪ Ostatné zlyhané jednotky účtu: nedá sa zistiť") for x in i["lines"]))
        z, i = self.sekcie({"schema": 1, "cas_ts": int(NOW - 60), "iny_system": True, "system": {"distribucia": "Iný systém"}})
        self.assertEqual((z["status"], i["status"], i["lines"]), ("warn", "warn", ["⚪ Na tomto systéme sa sken nerobí – stav sa nedá zistiť."]))
        self.assertNotIn("3/3", self.sprava())

    # H5
    def test_h5_stary_sken_vyziada_cerstvy(self):
        novy = sken(pred_s=5)
        novy["ulozisko"]["body"][0].update(percent=61.0)
        HS._spusti_sken = self._ziadost(0, novy)
        z, i = self.sekcie(sken(pred_s=HS.HRANICA_S + 60))
        self.assertEqual(self.ziadosti, [0])                            # jedno vyžiadanie; druhá sekcia už číta čerstvý sken
        self.assertEqual((z["status"], i["status"], z["meta"]["sken_dovod"]), ("ok", "ok", ""))
        self.assertIn("obsadené 61,0 %", i["lines"][0]); self.assertFalse(any("Čerstvý sken" in x for x in z["lines"] + i["lines"]))
        self.ziadosti.clear()
        self.sekcie(sken(pred_s=HS.HRANICA_S - 60))                     # mladší než hranica → nič sa nevyžiada
        self.assertEqual(self.ziadosti, [])

    # H6
    def test_h6_vyziadanie_zlyha_pouzije_stary_s_vekom(self):
        for kod, dovod in ((2, "kód 2, podrobnosti v súbore sken.log"), (None, "neskončil do 45 s"), (OSError("niet programu"), "OSError: niet programu")):
            HS._stav.update(chyba_ts=0.0, dovod="")
            self.ziadosti.clear()
            HS._spusti_sken = self._ziadost(kod)
            z, i = self.sekcie(sken(pred_s=5 * 3600))
            veta = "🟠 Čerstvý sken sa nepodaril (%s) – údaje sú zo skenu pred 5 h." % dovod
            self.assertEqual((z["status"], i["status"]), ("warn", "warn"))          # hodnoty samy sú v poriadku, ale starý sken nie je „dnes“
            self.assertEqual((z["lines"][-1], i["lines"][-1]), (veta, veta))
            self.assertEqual(z["lines"][0], "Posledná záloha databázy: pred 4 h · 5,0 MB")
            self.assertEqual((z["meta"]["sken_vek_h"], z["meta"]["sken_dovod"]), (5.0, dovod))
            self.assertEqual(len(self.ziadosti), 1)                     # druhá sekcia tej istej správy nečaká na ďalší pokus
        HS._cas = lambda: time.time() + HS.ODSTUP_PO_CHYBE_S + 1        # po odstupe sa skúša znova
        self.sekcie()
        self.assertEqual(len(self.ziadosti), 2)
        s = sken(pred_s=5 * 3600)                                       # červený údaj ostáva červený aj pri starom skene
        s["ulozisko"]["body"][0].update(percent=97.0)
        _, i = self.sekcie(s)
        self.assertEqual(i["status"], "alarm"); self.assertIn("Čerstvý sken sa nepodaril", i["lines"][-1])
        self.assertIn("🟢 1/3 modulov OK", self.sprava())               # ranná správa vznikla aj pri zlyhanom skene

    # H7
    def test_h7_sken_nenastaveny_a_bez_vysledku(self):
        db.LOCAL_DEFAULTS.pop("stroj.priecinok")
        z, i = self.sekcie()
        for obj, nazov in ((z, "Zálohy"), (i, "Stav počítača")):
            self.assertEqual((obj["status"], obj["title"], obj["lines"], obj["meta"]), ("warn", nazov, [reports.NEKONTROLUJE], {reports.META_NEKONTROLUJE: True}))
        self.assertEqual(self.ziadosti, [])
        text = self.sprava()
        self.assertIn("🟢 1/1 kontrolovaných v poriadku | 🟠 0 upozornení | 🔴 0 alarmov | ⚪ 2 bez kontroly</b>", text)
        conn = db.get_conn()
        try:
            A.adapter_reports(conn)
            self.assertEqual(A.posledny_beh(conn, "hlasenie-zalohy")["status"], "skipped")
        finally:
            conn.close()
        db.LOCAL_DEFAULTS["stroj.priecinok"] = self.dir                 # nastavený, ale sken ešte neprebehol a vyžiadanie zlyhá
        z, i = self.sekcie()
        self.assertEqual((z["status"], i["status"], len(self.ziadosti)), ("warn", "warn", 1))
        self.assertEqual(z["lines"], ["🟠 Sken tohto počítača sa nepodaril (kód 2, podrobnosti v súbore sken.log) – stav sa nedá zistiť."])
        self.assertNotIn(reports.META_NEKONTROLUJE, z["meta"])
        self.assertIn("🟢 1/3 modulov OK | 🟠 2 upozornení", self.sprava())
        HS._stav.update(chyba_ts=0.0, dovod="")
        self.uloz("{pokazený súbor")                                    # nečitateľný posledný sken = to isté, žiadny pád
        z, _ = self.sekcie()
        self.assertEqual(z["status"], "warn"); self.assertIn("sa nepodaril", z["lines"][0])

    # H8
    def test_h8_popri_vlastnych_kontrolach(self):
        def vlastna(kluc, riadky, stav="ok"):
            return lambda now=None: reports.write_status(kluc, stav, "Vlastná " + kluc, riadky, ts=reports.now_iso(now))

        def zla(now=None):
            raise RuntimeError("vlastná kontrola spadla")
        m = types.SimpleNamespace(produce_zalohy=vlastna("zalohy", ["VZ1", "VZ2"]), produce_infra=vlastna("infra", ["VI1"], "warn"))
        reports._local = lambda: m
        s = sken()
        s["ulozisko"]["body"][0].update(percent=96.0)
        self.uloz(s)
        text = self.sprava()
        self.assertIn("<b>💾 Vlastná zalohy</b> 🟢\nVZ1\nVZ2\n\n<b>🖥 Vlastná infra</b> 🟠\nVI1", text)
        for cudzie in ("Posledná záloha", "Disk:", "nad skenom", "Služba jadra", "obsadené"):
            self.assertNotIn(cudzie, text)                              # zo všeobecnej kontroly v texte správy nie je nič
        self.assertIn("🟢 2/3 modulov OK | 🟠 1 upozornení | 🔴 0 alarmov</b>", text)
        self.assertEqual(sorted(os.listdir(HDIR)), ["infra.json", "nad-skenom", "posta.json", "zalohy.json"])
        popri = HS.list_popri()
        self.assertEqual((popri["zalohy"]["status"], popri["zalohy"]["meta"]["stav_vlastnych_kontrol"], popri["zalohy"]["meta"]["zhoda_stavu"]), ("ok", "ok", True))
        self.assertEqual((popri["infra"]["status"], popri["infra"]["meta"]["stav_vlastnych_kontrol"], popri["infra"]["meta"]["zhoda_stavu"]), ("alarm", "warn", False))
        self.assertEqual(popri["zalohy"]["title"], "Zálohy nad skenom")
        conn = db.get_conn()
        try:
            ov = reports.overview(conn, UID, NOW)
            self.assertEqual([x["modul"] for x in ov["modules"]], ["posta", "zalohy", "infra"])      # obrazovka Hlásenia sa nemení
            self.assertEqual(sorted(reports.list_status()), ["infra", "posta", "zalohy"])
            A.adapter_reports(conn)
            b = A.posledny_beh(conn, "hlasenie-infra-nad-skenom")
            self.assertEqual((b["status"], A.posledny_beh(conn, "hlasenie-zalohy-nad-skenom")["status"], A.posledny_beh(conn, "hlasenie-infra")["status"]), ("error", "ok", "warn"))
            self.assertIn("Stav počítača nad skenom · 🔴 Disk: ", b["vysledok"])
            self.assertEqual(A.get_automation(conn, "hlasenie-infra-nad-skenom")["nazov"], "hlásenie modulu infra nad skenom")
            # chyba vlastnej kontroly: všeobecná kontrola popri nej prebehne, chybu zachytí run_producers ako doteraz
            m.produce_zalohy = zla
            shutil.rmtree(os.path.join(HDIR, HS.PRIECINOK_POPRI))
            vysl = reports.run_producers(conn, UID, NOW)
            self.assertEqual((vysl["infra"], vysl["zalohy"]), ("ok", "chyba: RuntimeError: vlastná kontrola spadla"))
            self.assertEqual(sorted(HS.list_popri()), ["infra", "zalohy"])
            # pokazený sken ani chyba vo všeobecnej kontrole správu nezhodia
            m.produce_zalohy = vlastna("zalohy", ["VZ1"])
            orig = HS.vysledok
            HS.vysledok = lambda kluc, now=None: 1 / 0
            try:
                self.assertEqual(set(reports.run_producers(conn, UID, NOW).values()), {"ok"})
                self.assertIsNone(HS.popri("zalohy", NOW))
            finally:
                HS.vysledok = orig
            db.LOCAL_DEFAULTS.pop("stroj.priecinok")                    # s vlastnými kontrolami a bez skenu: nič sa popri nezapíše, žiadna chyba
            shutil.rmtree(os.path.join(HDIR, HS.PRIECINOK_POPRI))
            self.assertEqual(set(reports.run_producers(conn, UID, NOW).values()), {"ok"})
            self.assertEqual(HS.list_popri(), {})
        finally:
            conn.close()

    # H10
    def test_h10_nove_udaje_skenu_rannu_spravu_nemenia(self):
        z0, i0 = self.sekcie(sken())
        text0 = self.sprava()
        s = sken()
        s["system"].update(restart_caka=True, cas_synchronizovany=False, beh_s=90 * 86400,
                           aktualizacie={"cakaju": 15, "bezpecnostne": 11, "stav_ts": int(NOW - 3600), "kontrola_ts": int(NOW - 30 * 86400), "automaticke": False,
                                         "restart_ts": int(NOW - 20 * 86400), "restart_kvoli": ["balik"], "bezpecnostne_od_ts": int(NOW - 20 * 86400), "restart_od_ts": int(NOW - 20 * 86400)})
        s["hardver"]["teplota_c"] = 97.0
        s["programy"]["claude"]["verzia"] = "2.1.300"
        s["prihlasenie"] = {"motor": {"plati_do_ts": int(NOW - 86400), "zapisane_ts": int(NOW - 5 * 86400), "prihlaseny": True, "sposob": "ucet"},
                            "centrala": {"plati_do": None, "plati_do_ts": None}}
        s["instalacia"] = {"priecinok": "/srv/produkt/core", "koren_produktu": "/srv/produkt", "centrala": True}
        v = stroj_stav.vyhodnot(s, stroj_stav.nastavenia({})["prahy"], NOW)
        self.assertEqual(v["stav"], "zle")                                # na obrazovke sú nové údaje červené…
        self.assertGreaterEqual(len([r for r in v["riadky"] if r["stav"] == "zle"]), 4); self.assertGreaterEqual(len(v["ukony"]), 5)
        z1, i1 = self.sekcie(s)
        self.assertEqual((z1["lines"], z1["status"], i1["lines"], i1["status"]), (z0["lines"], z0["status"], i0["lines"], i0["status"]))   # …ale do ranného súhrnu nejdú
        self.assertEqual(self.sprava(), text0)
        self.assertEqual((z1["status"], i1["status"]), ("ok", "ok")); self.assertEqual(self.ziadosti, [])

    # H9
    def test_h9_cistota(self):
        for cesta in ("src/modules/hlasenia_sken.py", "tests/test_hlasenia_sken.py"):
            with open(os.path.join(ROOT, cesta), encoding="utf-8") as f:
                text = f.read()
            self.assertIsNone(re.search(r"(?<!\d)\d{9,13}(?!\d)", text), cesta)
            for zle in ("/ho" + "me/", "ben" + "ben", "reports" + "_local"):
                self.assertNotIn(zle, text.lower(), cesta)
            self.assertLess(len(text.splitlines()), 800, cesta)


if __name__ == "__main__":
    unittest.main()
