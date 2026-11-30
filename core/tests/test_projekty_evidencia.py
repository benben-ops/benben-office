"""Modul Projekty, krok 2 – vlastná evidencia a mobil (19. 11. 2026): založenie tabuľky (prázdna databáza, existujúca databáza,
staršia tabuľka, opakovaný štart), založenie, úprava, archív a obnova, kontrola vstupov, zhoda kľúča s registrom aj s evidenciou,
spojený zoznam a filtre, oprávnenia, audit, obrazovky (plná aj mobilná) vykreslené v programe node. Všetky údaje sú vymyslené."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests import helpers
from tests.test_projekty import H, polozka
from tests.projekty_obrazovky_node import SKRIPT
from src import mods
from src.store import db
from src.modules import centrala_instalacia as ci, projekty as pj, projekty_zapis as pz
from src.api import routes_projekty as rp, routes_static

U, B, U2 = 1, 2, 3                              # správca, bežný používateľ, druhý správca
REGISTER = {"projekty": [polozka("reg-a", "Registrový A", "aktivny", "projekt z registra", [{"nazov": "ranná kontrola", "cas": "07:00"}]),
                         polozka("Reg-Velky", "Registrový s veľkými písmenami", "udrziavany"),
                         polozka("reg-c", "Registrový C", "archiv")]}
STLPCE = ["kluc"] + [s for s, _ in pj.STLPCE]


class TEvidencia(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("projekty_evidencia")
        self.conn = helpers.init_db_isolated()
        self.tmp = tempfile.mkdtemp(prefix="prj-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        c = self.conn
        c.execute("UPDATE users SET role='admin', email='spravca@example.test' WHERE id=?", (U,))
        c.execute("INSERT INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (B, "Bežný", "bezny@example.test", "x"))
        c.execute("INSERT INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','admin')", (U2, "Druhý správca", "druhy@example.test", "x"))
        c.execute("DELETE FROM user_modules")
        c.execute("UPDATE modules SET enabled=1 WHERE key='projekty'")
        for uid in (U, B):
            c.execute("INSERT INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,'projekty',1,'')", (uid,))
        c.commit()
        self.subor = os.path.join(self.tmp, "register.json")
        db.LOCAL_DEFAULTS.pop(pj.PANEL_KEY, None)
        for p in (mock.patch.dict(db.LOCAL_DEFAULTS, {pj.REGISTER_KEY: ""}), mock.patch.dict(db.APP_DEFAULTS, {ci.KEY: ""})):   # bez registra, bez centrály
            p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        self.conn.close()

    # ── pomôcky ──
    def s_registrom(self, obsah=REGISTER, surovo=False):
        with open(self.subor, "w", encoding="utf-8") as f:
            f.write(obsah if surovo else json.dumps(obsah, ensure_ascii=False))
        db.LOCAL_DEFAULTS[pj.REGISTER_KEY] = self.subor

    def get(self, uid, path):
        h = H(uid, path)
        self.assertTrue(rp.handle_get(h, path.split("?", 1)[0]))
        return h

    def post(self, uid, **telo):
        h = H(uid, "/api/projekty")
        self.assertTrue(rp.handle_post(h, "/api/projekty", telo))
        return h

    def pridaj(self, kluc, nazov="Ukážkový projekt", uid=U, **dalsie):
        h = self.post(uid, action="pridaj", kluc=kluc, nazov=nazov, **dalsie)
        self.assertEqual((h.code, h.js.get("ok")), (200, True), h.js)
        return h.js["projekt"]

    def riadky(self):
        c = db.get_conn()                         # nové spojenie = vidno len to, čo je naozaj zapísané
        try:
            return [dict(r) for r in c.execute("SELECT * FROM projekty ORDER BY kluc")]
        finally:
            c.close()

    def audit(self, akcia=None):
        c = db.get_conn()
        try:
            return [tuple(r) for r in c.execute("SELECT user_id, actor, action, target, ok, detail FROM audit_log WHERE action LIKE ? ORDER BY id",
                                                (akcia or "prj_%",))]
        finally:
            c.close()

    def odmietnute(self, kod, cast, **telo):
        pred, pred_audit = self.riadky(), self.audit()
        h = self.post(telo.pop("uid", U), **telo)
        self.assertEqual((h.code, h.js["ok"]), (kod, False), (telo, h.js))
        self.assertIn(cast, h.js["error"], telo)
        self.assertEqual((self.riadky(), self.audit()), (pred, pred_audit), telo)     # odmietnutý zápis nič nezmenil a nič nezapísal do auditu
        return h.js["error"]

    # ── založenie tabuľky ──
    def test_01_tabulka_prazdna_databaza_a_opakovany_start(self):
        c = self.conn
        self.assertEqual([r[1] for r in c.execute("PRAGMA table_info(projekty)")], STLPCE)
        self.assertEqual([r[5] for r in c.execute("PRAGMA table_info(projekty)")][0], 1)                      # kľúč je primárny
        self.assertEqual(self.riadky(), [])
        self.pridaj("prvy", "Prvý", ucel="aby niečo bolo")
        schema = [tuple(r) for r in c.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name")]
        pred = self.riadky()
        for _ in range(3):                                                           # opakovaný štart služby nad tou istou databázou
            c.close()
            self.conn = c = helpers.init_db_isolated()
            zmeny = c.total_changes
            pj.ensure(c); mods.get("projekty").init_schema(c)
            self.assertEqual(c.total_changes, zmeny)                                 # tabuľka je → nič sa nezapisuje
            self.assertEqual([tuple(r) for r in c.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name")], schema)
            self.assertEqual(self.riadky(), pred)
        self.assertEqual(self.get(B, "/api/projekty").js["projekty"][0]["kluc"], "prvy")

    def test_02_tabulka_existujuca_databaza_a_starsia_tabulka(self):
        c = self.conn
        ostatne = "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'projekty%' AND name NOT LIKE 'sqlite_autoindex_projekty%' ORDER BY name"
        pocty = lambda: {r[0]: c.execute(f'SELECT COUNT(*) FROM "{r[0]}"').fetchone()[0]                     # noqa: E731
                         for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'projekty' AND name NOT LIKE '%_fts%'")}
        c.close()
        self.conn = c = helpers.init_db_isolated()                                   # ustálený stav po štarte (štart sám prideľuje správcom modul Správy)
        # databáza z čias pred krokom 2: tabuľka nie je, ostatné údaje áno
        c.execute("DROP TABLE projekty"); c.commit()
        schema, riadkov, moduly = [tuple(r) for r in c.execute(ostatne)], pocty(), [tuple(r) for r in c.execute("SELECT * FROM user_modules ORDER BY 1, 2")]
        c.close()
        self.conn = c = helpers.init_db_isolated()
        self.assertEqual([r[1] for r in c.execute("PRAGMA table_info(projekty)")], STLPCE)
        self.assertEqual([tuple(r) for r in c.execute(ostatne)], schema)             # žiadna iná tabuľka ani index sa nezmenili
        self.assertEqual(pocty(), riadkov)                                           # a nepribudol ani neubudol žiadny riadok
        self.assertEqual([tuple(r) for r in c.execute("SELECT * FROM user_modules ORDER BY 1, 2")], moduly)   # pridelenia modulov ostali
        # bez štartu služby: prvé čítanie aj prvý zápis si tabuľku založia samy
        c.execute("DROP TABLE projekty"); c.commit()
        self.assertEqual(self.get(B, "/api/projekty").js["projekty"], [])
        c.execute("DROP TABLE projekty"); c.commit()
        self.assertEqual(self.pridaj("po-zmazani")["kluc"], "po-zmazani")
        # staršia podoba tabuľky (menej stĺpcov) s údajmi: stĺpce sa doplnia, riadok ostane
        c.execute("DROP TABLE projekty")
        c.execute("CREATE TABLE projekty (kluc TEXT PRIMARY KEY, nazov TEXT NOT NULL DEFAULT '', ucel TEXT NOT NULL DEFAULT '')")
        c.execute("INSERT INTO projekty (kluc, nazov, ucel) VALUES ('stary', 'Starý záznam', 'bol tu skôr')"); c.commit()
        for _ in range(2):
            pj.ensure(c); c.commit()
            self.assertEqual(sorted(r[1] for r in c.execute("PRAGMA table_info(projekty)")), sorted(STLPCE))
            r = self.riadky()
            self.assertEqual((len(r), r[0]["kluc"], r[0]["nazov"], r[0]["ucel"], r[0]["stav"], r[0]["schopnosti"]), (1, "stary", "Starý záznam", "bol tu skôr", "novy", ""))
        p = self.get(U, "/api/projekty/stary").js["projekt"]
        self.assertEqual((p["nazov"], p["stav"], p["zdroj"], p["schopnosti"]), ("Starý záznam", "novy", "vlastny", []))
        self.assertEqual(self.post(U, action="uprav", kluc="stary", ucel="upravený").js["projekt"]["ucel"], "upravený")

    # ── založenie, úprava, archív ──
    def test_03_zalozenie(self):
        p = self.pridaj("novy-web", "  Nový web  ", stav="aktivny", ucel="  Stránka pre zákazníkov.\r\nDruhý riadok.\t ", schopnosti=" ukázať ponuku \n\n prijať dopyt ",
                        odkaz=" https://web.example.com/a?b=1 ", poznamka="prvá poznámka")
        self.assertEqual((p["kluc"], p["nazov"], p["stav"], p["stav_nazov"], p["ucel"], p["schopnosti"], p["odkaz"], p["poznamka"], p["zdroj"], p["rutiny"]),
                         ("novy-web", "Nový web", "aktivny", "aktívny", "Stránka pre zákazníkov.\nDruhý riadok.", ["ukázať ponuku", "prijať dopyt"],
                          "https://web.example.com/a?b=1", "prvá poznámka", "vlastny", []))
        self.assertEqual((p["zalozil"], p["zmenil"]), ("spravca@example.test", "spravca@example.test"))
        self.assertRegex(p["zalozene"], r"^\d{1,2}\. \d{1,2}\. \d{4} \d\d:\d\d$"); self.assertEqual(p["zalozene"], p["zmenene"])
        r = self.riadky()
        self.assertEqual((len(r), r[0]["kluc"], r[0]["schopnosti"], r[0]["stav_pred"]), (1, "novy-web", "ukázať ponuku\nprijať dopyt", ""))
        m = self.pridaj("iba-nazov", "Iba názov", schopnosti=["jedna", "dve"])        # nepovinné polia prázdne; schopnosti aj ako zoznam
        self.assertEqual((m["stav"], m["ucel"], m["schopnosti"], m["odkaz"], m["poznamka"]), ("novy", "", ["jedna", "dve"], "", ""))
        d = self.get(B, "/api/projekty").js
        self.assertEqual([(x["kluc"], x["zdroj"], x["n_rutin"]) for x in d["projekty"]], [("novy-web", "vlastny", 0), ("iba-nazov", "vlastny", 0)])
        self.assertEqual(set(d["projekty"][0]), {"kluc", "nazov", "popis", "stav", "stav_nazov", "ucel", "zdroj", "n_rutin", "ukaz_kluc"})
        self.assertEqual((d["evidencia"], d["oznacit_zdroj"]), ({"pocet": 2, "veta": "Vlastné projekty tejto inštalácie: 2."}, False))
        self.conn.close()
        self.conn = helpers.init_db_isolated()                                       # po reštarte služby je projekt stále tam
        self.assertEqual(self.get(B, "/api/projekty/novy-web").js["projekt"]["nazov"], "Nový web")
        modul, ctx = mods.get("projekty"), {"conn": self.conn, "user_id": U, "settings": {}}                 # to isté cez spoločnú cestu modulov
        self.assertEqual(modul.handle("pridaj", {"kluc": "cez-modul", "nazov": "Cez modul"}, ctx)["projekt"]["kluc"], "cez-modul")
        self.assertEqual(modul.handle("detail", {"kluc": "cez-modul", "zdroj": "vlastny"}, ctx)["projekt"]["nazov"], "Cez modul")
        self.assertEqual(modul.handle("zmaz", {"kluc": "cez-modul"}, ctx)["ok"], False)

    def test_04_uprava(self):
        self.conn.execute("INSERT INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,'projekty',1,'')", (U2,)); self.conn.commit()
        self.pridaj("upr", "Pôvodný názov", ucel="pôvodný účel", poznamka="ostane")
        cas = "2026-01-02 03:04:05"
        self.conn.execute("UPDATE projekty SET zalozene=?, zmenene=? WHERE kluc='upr'", (cas, cas)); self.conn.commit()
        h = self.post(U2, action="uprav", kluc="upr", nazov="Nový názov", stav="udrziavany", schopnosti="a\nb")
        p = h.js["projekt"]
        self.assertEqual((h.code, h.js["bez_zmeny"]), (200, False))
        self.assertEqual((p["nazov"], p["stav"], p["ucel"], p["poznamka"], p["schopnosti"]), ("Nový názov", "udrziavany", "pôvodný účel", "ostane", ["a", "b"]))   # neposlané polia ostali
        self.assertEqual((p["zalozil"], p["zalozene"], p["zmenil"]), ("spravca@example.test", "2. 1. 2026 03:04", "druhy@example.test"))
        self.assertNotEqual(p["zmenene"], p["zalozene"])
        self.assertEqual(self.audit("prj_uprav"), [(U2, "ui", "prj_uprav", "upr", 1, "nazov schopnosti stav")])
        h = self.post(U, action="uprav", kluc="upr", nazov="Nový názov", ucel="pôvodný účel")                 # rovnaké hodnoty = nič sa nezapíše
        self.assertEqual((h.code, h.js["bez_zmeny"], h.js["projekt"]["zmenil"]), (200, True, "druhy@example.test"))
        self.assertEqual(len(self.audit("prj_uprav")), 1)
        self.assertEqual(self.post(U, action="uprav", kluc="upr", ucel="").js["projekt"]["ucel"], "")       # pole sa dá vyprázdniť
        self.odmietnute(400, "nič na uloženie", action="uprav", kluc="upr")
        self.odmietnute(400, "chýba názov", action="uprav", kluc="upr", nazov="   ")
        self.odmietnute(400, "projekt neexistuje", action="uprav", kluc="nie-je", nazov="x")
        self.odmietnute(400, "projekt neexistuje", action="uprav", nazov="x")
        self.odmietnute(400, "projekt neexistuje", action="uprav", kluc=["upr"], nazov="x")
        self.odmietnute(400, "tlačidlom Archivovať", action="uprav", kluc="upr", stav="archiv")              # do archívu len vlastnou akciou
        self.assertEqual([r["kluc"] for r in self.riadky()], ["upr"])                                         # kľúč sa úpravou nemení

    def test_05_archiv_a_obnova_nic_sa_nemaze(self):
        self.pridaj("arch", "Do archívu", stav="rutinovy", ucel="účel ostáva")
        h = self.post(U, action="archivuj", kluc="arch")
        self.assertEqual((h.code, h.js["projekt"]["stav"], h.js["projekt"]["stav_nazov"], h.js["projekt"]["ucel"]), (200, "archiv", "archív", "účel ostáva"))
        self.assertEqual((self.riadky()[0]["stav"], self.riadky()[0]["stav_pred"]), ("archiv", "rutinovy"))
        d = self.get(B, "/api/projekty").js
        self.assertEqual([(x["kluc"], x["stav"]) for x in d["projekty"]], [("arch", "archiv")])              # archivovaný projekt ostáva v zozname (filter Archív)
        self.assertEqual({f["kluc"]: f["pocet"] for f in d["filtre"]}["archiv"], 1)
        self.odmietnute(400, "už je v archíve", action="archivuj", kluc="arch")
        self.odmietnute(400, "najprv ho obnovte", action="uprav", kluc="arch", nazov="Zmena v archíve")
        h = self.post(U, action="obnov", kluc="arch")
        self.assertEqual((h.code, h.js["projekt"]["stav"]), (200, "rutinovy"))                                # vráti sa do stavu pred archívom
        self.odmietnute(400, "nie je v archíve", action="obnov", kluc="arch")
        self.conn.execute("UPDATE projekty SET stav='archiv', stav_pred='nezmysel' WHERE kluc='arch'"); self.conn.commit()
        self.assertEqual(self.post(U, action="obnov", kluc="arch").js["projekt"]["stav"], "novy")            # neznámy pôvodný stav → nový
        for akcia in ("zmaz", "delete", "odstran", ""):
            self.odmietnute(400, "neznáma akcia", action=akcia, kluc="arch")
        self.assertEqual(len(self.riadky()), 1)
        for subor in ("projekty.py", "projekty_zapis.py"):                                                    # v module nie je žiadny príkaz mazania
            with open(os.path.join(db.BASE_DIR, "src", "modules", subor), encoding="utf-8") as f:
                kod = f.read().upper()
            for prikaz in ("DELETE FROM", "DROP TABLE", "OS.REMOVE", "UNLINK"):
                self.assertNotIn(prikaz, kod, subor)

    # ── kontrola vstupov ──
    def test_06_validacia(self):
        for kluc in ("", " ", "Velke", "s medzerou", "diakritika-š", "pod_ciarkou", "bodka.x", "-zaciatok", "koniec-", "dve--pomlcky", "a/b", "../x", "a" * 41,
                     "x\n", None, 5, ["x"], {"a": 1}):
            self.assertIn("malé písmená", self.odmietnute(400, "kľúč:", action="pridaj", kluc=kluc, nazov="Názov"), kluc)
        self.pridaj("a"); self.pridaj("a" * 40); self.pridaj("x1-y2-z3")
        self.odmietnute(400, "chýba názov", action="pridaj", kluc="bez-nazvu")
        self.odmietnute(400, "chýba názov", action="pridaj", kluc="bez-nazvu", nazov=" \n ")
        self.odmietnute(400, "názov: musí byť na jednom riadku", action="pridaj", kluc="k", nazov="prvý\ndruhý")
        self.odmietnute(400, "názov: musí byť na jednom riadku", action="pridaj", kluc="k", nazov="prvý\rdruhý")
        self.odmietnute(400, "odkaz: musí byť na jednom riadku", action="pridaj", kluc="k", nazov="N", odkaz="https://a.example.com/\nx")
        self.odmietnute(400, "názov: najviac 120 znakov (teraz 121)", action="pridaj", kluc="k", nazov="n" * 121)
        self.odmietnute(400, "účel: najviac 2000 znakov", action="pridaj", kluc="k", nazov="N", ucel="u" * 2001)
        self.odmietnute(400, "poznámka: najviac 2000 znakov", action="pridaj", kluc="k", nazov="N", poznamka="p" * 2001)
        self.odmietnute(400, "odkaz: najviac 500 znakov", action="pridaj", kluc="k", nazov="N", odkaz="https://a.example.com/" + "x" * 500)
        self.odmietnute(400, "schopnosti: najviac 20 riadkov (teraz 21)", action="pridaj", kluc="k", nazov="N", schopnosti="\n".join(f"s{i}" for i in range(21)))
        self.odmietnute(400, "schopnosti: jeden riadok najviac 200 znakov", action="pridaj", kluc="k", nazov="N", schopnosti="s" * 201)
        self.odmietnute(400, "schopnosti: každá schopnosť musí byť na jednom riadku", action="pridaj", kluc="k", nazov="N", schopnosti=["a\nb"])
        for pole in ("nazov", "ucel", "schopnosti", "odkaz", "poznamka"):
            for znak in ("\x00", "\x07", "\x1b", "\x7f", "\x85", "\u2028", "\u2029", "\u202e", "\u2066", "\ud800"):
                telo = {"nazov": "N", "odkaz": "", pole: ("https://a.example.com/" if pole == "odkaz" else "text") + znak + "x"}
                self.odmietnute(400, "obsahuje riadiaci znak", action="pridaj", kluc="k", **telo)
            for zly in (5, 1.5, True, {"a": 1}, [1, 2]):
                self.odmietnute(400, "očakávam text", action="pridaj", kluc="k", **{"nazov": "N", pole: zly})
        self.odmietnute(400, "názov: obsahuje riadiaci znak", action="pridaj", kluc="k", nazov="s\ttabulátorom")   # v jednoriadkovom poli tabulátor neprejde
        for stav in ("archiv", "ine", "vsetky", "hocico", 5, ["novy"]):
            self.odmietnute(400, "stav:", action="pridaj", kluc="k", nazov="N", stav=stav)
        for odkaz in ("web.example.com", "ftp://a.example.com/", "javascript:alert(1)", "//a.example.com/", "/cesta", "https://", "https://a.example.com/ s medzerou", "data:text/html,x"):
            self.odmietnute(400, "odkaz: celá adresa", action="pridaj", kluc="k", nazov="N", odkaz=odkaz)
        self.assertEqual([r["kluc"] for r in self.riadky()], ["a", "a" * 40, "x1-y2-z3"])                     # nič z odmietnutého sa nezapísalo
        p = self.pridaj("hranice", "n" * 120, ucel="u" * 2000, poznamka="riadok 1\n\tspäť\nriadok 3", schopnosti="\n".join("s" * 200 for _ in range(20)),
                        odkaz="http://a.example.com/" + "x" * 479)
        self.assertEqual((len(p["nazov"]), len(p["ucel"]), len(p["schopnosti"]), len(p["odkaz"]), p["poznamka"]), (120, 2000, 20, 500, "riadok 1\n späť\nriadok 3"))
        zly = self.post(U, action="pridaj", kluc="k", nazov='<img src=x onerror="alert(1)">', ucel="<script>x</script>").js["projekt"]   # značky sa uložia ako text; neškodné ich robí obrazovka
        self.assertEqual(zly["nazov"], '<img src=x onerror="alert(1)">')
        for telo in ("text", ["zoznam"], None, 5):                                                            # telo, ktoré nie je slovník
            h = H(U, "/api/projekty")
            self.assertTrue(rp.handle_post(h, "/api/projekty", telo)); self.assertEqual(h.code, 400)
        self.assertFalse(rp.handle_post(H(U, "/api/projekty/a"), "/api/projekty/a", {})); self.assertFalse(rp.handle_post(H(U, "/api/ine"), "/api/ine", {}))

    # ── zhoda kľúča ──
    def test_07_kolizia_kluca_a_register_len_na_citanie(self):
        self.s_registrom()
        self.assertIn("zvoľte iný kľúč", self.odmietnute(400, "už má projekt z registra projektov", action="pridaj", kluc="reg-a", nazov="Zhoda"))
        self.odmietnute(400, "už má projekt z registra projektov", action="pridaj", kluc="reg-velky", nazov="Zhoda bez ohľadu na veľkosť písmen")
        self.odmietnute(400, "už má projekt z registra projektov", action="pridaj", kluc="reg-c", nazov="Zhoda s archivovaným")
        self.pridaj("moj", "Môj projekt")
        self.odmietnute(400, "už má iný projekt", action="pridaj", kluc="moj", nazov="Druhý s tým istým kľúčom")
        self.post(U, action="archivuj", kluc="moj")
        self.odmietnute(400, "aj archivovaný projekt si kľúč drží", action="pridaj", kluc="moj", nazov="Kľúč po archivovanom")
        # projekt z registra sa na obrazovke upraviť nedá a služba to povie
        for akcia in ("uprav", "archivuj", "obnov"):
            self.odmietnute(400, "z registra projektov – ten je tu len na čítanie", action=akcia, kluc="reg-a", nazov="Pokus")
        self.assertEqual([r["kluc"] for r in self.riadky()], ["moj"])
        # register sa nedá prečítať → nedá sa overiť, či je kľúč voľný → projekt sa nezaloží (a nič sa nestratí)
        for zly in ('{"projekty": [', json.dumps({"projekty": "text"})):
            self.s_registrom(zly, surovo=True)
            self.assertIn("po oprave súboru", self.odmietnute(400, "nedá overiť, či kľúč už nie je obsadený", action="pridaj", kluc="iny", nazov="Iný"))
            self.assertEqual(self.post(U, action="uprav", kluc="moj", poznamka="úprava ide aj tak").code, 400)   # je v archíve
            self.assertEqual(self.post(U, action="obnov", kluc="moj").code, 200)                                # existujúci projekt sa dá spravovať ďalej
            self.assertEqual(self.post(U, action="archivuj", kluc="moj").code, 200)
            d = self.get(B, "/api/projekty").js
            self.assertEqual(([x["kluc"] for x in d["projekty"]], d["zdroj"]["stav"]), (["moj"], "zly_tvar"))   # vlastné projekty vidno aj pri pokazenom registri
        os.remove(self.subor)
        self.odmietnute(400, "nedá overiť", action="pridaj", kluc="iny", nazov="Iný")
        self.s_registrom()
        self.assertEqual(self.pridaj("iny", "Iný")["kluc"], "iny")
        # register neskôr dostane kľúč, ktorý už má vlastný projekt: v zozname sú oba, každý sa dá otvoriť, správca to vidí
        self.s_registrom({"projekty": REGISTER["projekty"] + [polozka("iny", "Iný z registra", "aktivny", "registrový účel")]})
        with open(self.subor, "rb") as f:
            odtlacok = hashlib.sha256(f.read()).hexdigest(), os.stat(self.subor).st_mtime_ns
        d = self.get(U, "/api/projekty").js
        self.assertEqual(sorted((x["kluc"], x["zdroj"]) for x in d["projekty"] if x["kluc"] == "iny"), [("iny", "register"), ("iny", "vlastny")])
        self.assertEqual(d["rovnake_kluce"], ["iny"])
        self.assertEqual(self.get(B, "/api/projekty/iny?zdroj=register").js["projekt"]["nazov"], "Iný z registra")
        self.assertEqual(self.get(B, "/api/projekty/iny?zdroj=vlastny").js["projekt"]["nazov"], "Iný")
        self.assertEqual(self.get(B, "/api/projekty/iny").js["projekt"]["zdroj"], "register")
        self.assertEqual(self.get(B, "/api/projekty/iny?zdroj=hocico").code, 404)
        self.assertEqual(self.post(U, action="archivuj", kluc="iny").js["projekt"]["zdroj"], "vlastny")      # vlastný sa dá archivovať aj pri zhode
        self.odmietnute(400, "len na čítanie", action="uprav", kluc="reg-a", nazov="Pokus o prepis registra")
        with open(self.subor, "rb") as f:                                                                     # súbor registra modul nikdy nezapisuje
            self.assertEqual((hashlib.sha256(f.read()).hexdigest(), os.stat(self.subor).st_mtime_ns), odtlacok)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["register.json"])

    # ── spojený zoznam ──
    def test_08_spojeny_zoznam_filtre_a_detail(self):
        self.s_registrom()
        self.pridaj("vl-aktivny", "Aktívny vlastný", stav="aktivny", ucel="o zelenom drakovi")
        self.pridaj("vl-novy", "Vlastný nový")
        self.pridaj("vl-arch", "Vlastný archivovaný", stav="udrziavany"); self.post(U, action="archivuj", kluc="vl-arch")
        d = self.get(B, "/api/projekty").js
        self.assertEqual([(x["kluc"], x["zdroj"], x["stav"]) for x in d["projekty"]],                         # podľa stavu, potom názvu, oba zdroje spolu
                         [("vl-aktivny", "vlastny", "aktivny"), ("reg-a", "register", "aktivny"), ("Reg-Velky", "register", "udrziavany"),
                          ("vl-novy", "vlastny", "novy"), ("reg-c", "register", "archiv"), ("vl-arch", "vlastny", "archiv")])
        self.assertEqual([(f["kluc"], f["pocet"]) for f in d["filtre"]],
                         [("vsetky", 6), ("aktivny", 2), ("udrziavany", 1), ("rutinovy", 0), ("novy", 1), ("archiv", 2)])
        self.assertEqual((d["oznacit_zdroj"], d["evidencia"]["pocet"], d["zdroj"]["pocet"], d["rovnake_kluce"], d["smie_zapisovat"]), (True, 3, 3, [], False))
        self.assertEqual([s["kluc"] for s in d["stavy"]], ["aktivny", "udrziavany", "rutinovy", "novy"])       # archív sa pri úprave nevyberá
        self.assertEqual([x["kluc"] for x in self.get(B, "/api/projekty?stav=aktivny").js["projekty"]], ["vl-aktivny", "reg-a"])
        self.assertEqual([x["kluc"] for x in self.get(B, "/api/projekty?stav=archiv").js["projekty"]], ["reg-c", "vl-arch"])
        self.assertEqual(self.get(B, "/api/projekty?stav=rutinovy").js["projekty"], [])
        self.assertEqual(self.get(B, "/api/projekty?stav=hocico").code, 400)
        r = self.get(B, "/api/projekty/reg-a").js["projekt"]
        self.assertEqual((r["zdroj"], r["rutiny"], set(r)), ("register", [{"nazov": "ranná kontrola", "cas": "07:00"}], {"kluc", "nazov", "popis", "stav", "stav_nazov", "ucel", "rutiny", "zdroj"}))
        v = self.get(B, "/api/projekty/vl-aktivny").js["projekt"]
        self.assertEqual((v["zdroj"], v["ucel"], v["rutiny"]), ("vlastny", "o zelenom drakovi", []))
        self.assertEqual(self.get(B, "/api/projekty/vl-aktivny?zdroj=register").code, 404)
        self.assertEqual(self.get(B, "/api/projekty/reg-a?zdroj=vlastny").code, 404)
        modul, ctx = mods.get("projekty"), {"conn": self.conn, "user_id": B, "settings": {}}
        self.assertEqual(len(modul.handle("zoznam", {}, ctx)["projekty"]), 6)
        self.assertEqual(modul.handle("detail", {"kluc": "vl-novy"}, ctx)["projekt"]["nazov"], "Vlastný nový")
        db.LOCAL_DEFAULTS[pj.REGISTER_KEY] = ""                                                               # inštalácia bez registra: len vlastné, pôvod sa neoznačuje
        d = self.get(B, "/api/projekty").js
        self.assertEqual(([x["kluc"] for x in d["projekty"]], d["oznacit_zdroj"], d["zdroj"]), (["vl-aktivny", "vl-novy", "vl-arch"], False, {"stav": "nenastaveny", "veta": ""}))

    # ── oprávnenia ──
    def test_09_opravnenia(self):
        self.s_registrom()
        self.pridaj("moj", "Môj projekt", poznamka="vidia ju všetci s modulom")
        for telo in ({"action": "pridaj", "kluc": "cudzi", "nazov": "Cudzí"}, {"action": "uprav", "kluc": "moj", "nazov": "Prepísaný"}, {"action": "archivuj", "kluc": "moj"},
                     {"action": "obnov", "kluc": "moj"}, {"action": "uprav", "kluc": "reg-a", "nazov": "x"}, {"action": "zmaz", "kluc": "moj"}, {}):
            self.assertEqual(self.odmietnute(403, "len správca", uid=B, **telo), "projekty smie zakladať a upravovať len správca")   # nesprávca s modulom
        ctx = {"conn": self.conn, "user_id": B, "settings": {}}
        self.assertEqual(mods.get("projekty").handle("archivuj", {"kluc": "moj"}, ctx), {"ok": False, "error": "projekty smie zakladať a upravovať len správca"})
        self.conn.rollback()
        self.assertEqual(self.riadky()[0]["stav"], "novy")
        # čítať smie každý s modulom; mená tých, čo zapisovali, vidí len správca
        b, s = self.get(B, "/api/projekty/moj").js["projekt"], self.get(U, "/api/projekty/moj").js["projekt"]
        self.assertEqual((b["poznamka"], "zalozil" in b, "zmenil" in b, b["zalozene"]), ("vidia ju všetci s modulom", False, False, s["zalozene"]))
        self.assertEqual((s["zalozil"], s["zmenil"]), ("spravca@example.test", "spravca@example.test"))
        self.assertNotIn("spravca@example.test", json.dumps([self.get(B, "/api/projekty").js, b], ensure_ascii=False))
        self.assertEqual((self.get(B, "/api/projekty").js["smie_zapisovat"], self.get(U, "/api/projekty").js["smie_zapisovat"]), (False, True))
        # bez pridelenia modulu nič – ani správca (U2 modul nemá), ani zápis
        for telo in ({"action": "pridaj", "kluc": "bez-modulu", "nazov": "X"}, {"action": "archivuj", "kluc": "moj"}):
            self.assertEqual(self.odmietnute(403, "nie je pridelený", uid=U2, **telo), "modul Projekty nie je pridelený")
        self.assertEqual(self.get(U2, "/api/projekty").code, 403); self.assertEqual(self.get(U2, "/api/projekty/moj").code, 403)
        pridelenia = [tuple(r) for r in self.conn.execute("SELECT user_id, module_key, granted FROM user_modules ORDER BY 1, 2")]
        self.assertEqual(pridelenia, [(U, "projekty", 1), (B, "projekty", 1)])                                # kód modul nikomu nepridelil
        self.conn.execute("UPDATE modules SET enabled=0 WHERE key='projekty'"); self.conn.commit()            # vypnutý modul: nikto
        self.odmietnute(403, "nie je pridelený", action="pridaj", kluc="vypnuty", nazov="X")
        self.assertEqual(self.get(U, "/api/projekty").code, 403)
        self.conn.execute("UPDATE modules SET enabled=1 WHERE key='projekty'")
        self.conn.execute("UPDATE users SET role='user' WHERE id=?", (U,)); self.conn.commit()               # kto prestal byť správcom, už nezapisuje
        self.odmietnute(403, "len správca", action="archivuj", kluc="moj")
        for uid in (0, 999, None):                                                                            # neznámy používateľ
            with self.assertRaises(pz.BezOpravnenia):
                pz.akcia(self.conn, uid, "pridaj", {"kluc": "nikto", "nazov": "X"})

    # ── audit ──
    def test_10_audit(self):
        self.pridaj("aud", "Auditovaný", stav="aktivny")
        self.post(U, action="uprav", kluc="aud", ucel="nový účel", poznamka="tajná poznámka nesmie do záznamu")
        self.post(U2, action="uprav", kluc="aud", ucel="nový účel")                                           # U2 nemá modul → 403, bez záznamu
        self.post(U, action="archivuj", kluc="aud")
        self.post(U, action="obnov", kluc="aud")
        self.assertEqual(self.audit(), [(U, "ui", "prj_pridaj", "aud", 1, "stav aktivny"), (U, "ui", "prj_uprav", "aud", 1, "poznamka ucel"),
                                        (U, "ui", "prj_archivuj", "aud", 1, "zo stavu aktivny"), (U, "ui", "prj_obnov", "aud", 1, "do stavu aktivny")])
        self.assertNotIn("tajná", json.dumps(self.audit(), ensure_ascii=False))                               # do záznamu idú názvy polí, nie ich obsah
        with open(helpers.audit.ACTIONS_LOG, encoding="utf-8") as f:
            log = f.read()
        self.assertIn("action=prj_archivuj target=aud", log); self.assertNotIn("tajná", log)
        # chyba uprostred zápisu: ani riadok projektu, ani riadok auditu neostane
        with mock.patch.object(pz.audit, "log", side_effect=ValueError("zlyhanie záznamu")):
            self.odmietnute(400, "zlyhanie záznamu", action="pridaj", kluc="polovica", nazov="Polovičný")
        self.assertEqual([r["kluc"] for r in self.riadky()], ["aud"])

    # ── zapojenie a obrazovky ──
    def ui(self, *cesta):
        with open(os.path.join(routes_static.UI_DIR, *cesta), encoding="utf-8") as f:
            return f.read()

    def test_11_zapojenie_mobilu(self):
        self.assertEqual(routes_static.STATIC["/m/m_projekty.js"][0], "m/m_projekty.js")
        html = self.ui("m", "index.html")
        poradie = [html.index(f'<script src="/m/{f}"></script>') for f in ("m.js", "m_centrala.js", "m_projekty.js", "m_viac.js", "m_start.js")]
        self.assertEqual(poradie, sorted(poradie))
        kod = self.ui("m", "m_projekty.js")
        for zakazane in ("innerHTML", "insertAdjacentHTML", "alert(", "confirm(", "prompt(", ".style.", "method", "POST"):   # pravidlá mobilnej stránky; obrazovka len číta
            self.assertNotIn(zakazane, kod)
        self.assertLessEqual(kod.count("\n"), 250)
        self.assertIn("M.screen('projekty'", kod); self.assertIn("/?full=1#mod:projekty", kod)
        self.assertNotIn("m-btn", kod)                                               # žiadne tlačidlo, ktoré by sa v stĺpci detailu roztiahlo na výšku – len odkazy m-link
        viac = self.ui("m", "m_viac.js")
        self.assertIn("M.projekty.dostupne()", viac); self.assertIn("M.go('projekty')", viac)
        from src.modules import portal
        self.assertEqual(portal.MOBIL_MODULY, {"projekty": "projekty", "vysledky": "vysledky"})   # 20. 11. 2026: pribudol modul Výsledky
        self.assertEqual({t.get("id"): t.get("m") for t in portal.dlazdice(self.conn, B)}["mod:projekty"], "projekty")
        self.assertIn("'/m?o=' + encodeURIComponent(t.m)", self.ui("portal_page.js"))                         # Portál na úzkom displeji vedie do mobilnej obrazovky
        self.assertIn("screens[o]", self.ui("m", "m.js"))
        for subor in (("projekty.js",), ("m", "m_projekty.js")):
            for technicke in ("local-defaults", "projekty.register", "projekty.panel", "projekty.popisy"):                       # názvy nastavení obrazovka sama nepíše (správcovi ich dá služba)
                self.assertNotIn(technicke, self.ui(*subor), subor)

    def test_12_obrazovky_v_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        for f in (("projekty.js",), ("m", "m_projekty.js"), ("m", "m_viac.js")):
            r = subprocess.run([node, "--check", os.path.join(routes_static.UI_DIR, *f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        prazdne = {"spravca": self.get(U, "/api/projekty").js, "bezny": self.get(B, "/api/projekty").js}     # inštalácia bez registra a bez projektov
        self.s_registrom()
        zly = '<b onclick="x()">Zlý</b> & "úvodzovky"'
        self.pridaj("vlastny-a", zly, stav="aktivny", ucel="účel <script>alert(1)</script>", schopnosti="vie <i>toto</i>\nvie tamto", odkaz="https://web.example.com/x?a=1&b=2",
                    poznamka="poznámka <u>x</u>")
        self.pridaj("vlastny-arch", "V archíve"); self.post(U, action="archivuj", kluc="vlastny-arch")
        udaje = {"prazdne": prazdne, "zoznam": {"spravca": self.get(U, "/api/projekty").js, "bezny": self.get(B, "/api/projekty").js},
                 "detail": {k: {"spravca": self.get(U, f"/api/projekty/{k}?zdroj={z}").js, "bezny": self.get(B, f"/api/projekty/{k}?zdroj={z}").js}
                            for k, z in (("vlastny-a", "vlastny"), ("vlastny-arch", "vlastny"), ("reg-a", "register"))}}
        r = subprocess.run([node, "-e", SKRIPT], input=json.dumps(udaje, ensure_ascii=False),
                           capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=routes_static.UI_DIR))
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        o = json.loads(r.stdout)
        p, m = o["plna"], o["mobil"]
        # plná verzia: prázdna inštalácia – správcovi ponuka založiť, nesprávcovi len veta; žiadny sľub „v ďalšej verzii“
        self.assertIn("Projekty tu zatiaľ nie sú.", p["prazdne_spravca"]); self.assertIn("Založiť prvý projekt", p["prazdne_spravca"]); self.assertIn("Nový projekt", p["prazdne_spravca"])
        self.assertIn("Projekty tu zatiaľ nie sú.", p["prazdne_bezny"])
        for cast in ("Založiť", "Nový projekt", "data-prj-act=\"novy\"", "nastaveniach inštalácie"):
            self.assertNotIn(cast, p["prazdne_bezny"], cast)
        self.assertIn("Táto inštalácia centrálu nemá.", p["prazdne_bezny"])
        # zoznam: oba zdroje s označením pôvodu, text projektu je neškodný
        for kto in ("zoznam_spravca", "zoznam_bezny"):
            self.assertIn("Registrový A", p[kto]); self.assertIn("&lt;b onclick=&quot;x()&quot;&gt;Zlý&lt;/b&gt;", p[kto]); self.assertNotIn("<b onclick", p[kto])
            self.assertIn(">register<", p[kto]); self.assertIn(">vlastný<", p[kto])
        self.assertIn("Nový projekt", p["zoznam_spravca"]); self.assertNotIn("Nový projekt", p["zoznam_bezny"])
        # detail: vlastný projekt upraviteľný len správcom; projekt z registra nikým a obrazovka to povie
        ds, dbz = p["detail_vlastny-a_spravca"], p["detail_vlastny-a_bezny"]
        for cast in ("Upraviť", "Archivovať", "vie &lt;i&gt;toto&lt;/i&gt;", 'href="https://web.example.com/x?a=1&amp;b=2"', "rel=\"noopener noreferrer\"", "spravca@example.test"):
            self.assertIn(cast, ds, cast)
        for cast in ("Upraviť", "Archivovať", "data-prj-act=\"uprav\"", "spravca@example.test", "<script>", "<u>"):
            self.assertNotIn(cast, dbz, cast)
        self.assertIn("Obnoviť z archívu", p["detail_vlastny-arch_spravca"]); self.assertNotIn("data-prj-act=\"uprav\"", p["detail_vlastny-arch_spravca"])
        self.assertIn("projekt z registra sa na tejto obrazovke upraviť nedá", p["detail_reg-a_spravca"]); self.assertIn("len na čítanie", p["detail_reg-a_bezny"])
        for kto in ("spravca", "bezny"):
            self.assertNotIn("data-prj-act=\"uprav\"", p["detail_reg-a_" + kto]); self.assertNotIn("data-prj-act=\"archivuj\"", p["detail_reg-a_" + kto])
        # formulár: nový (kľúč sa píše) a úprava (kľúč je zamknutý, hodnoty predvyplnené a neškodné); odoslanie pošle to, čo je v poliach
        self.assertIn('data-prj-pole="kluc"', p["form_novy"]); self.assertIn("Založiť projekt", p["form_novy"])
        self.assertNotIn('data-prj-pole="kluc"', p["form_uprav"]); self.assertIn("disabled", p["form_uprav"]); self.assertIn("vie &lt;i&gt;toto&lt;/i&gt;\nvie tamto", p["form_uprav"])
        self.assertEqual(o["odoslane"], {"action": "pridaj", "kluc": "z-formulara", "nazov": "Z formulára", "popis": "Popis z formulára", "stav": "novy", "ucel": "", "schopnosti": "", "odkaz": "", "poznamka": ""})
        self.assertIn("kľúč „z-formulara“ je obsadený", p["form_chyba"]); self.assertIn('value="Z formulára"', p["form_chyba"])   # po chybe ostane vyplnené
        # mobil: len čítanie – zoznam, filter, detail, veta o centrále; správcovi odkaz do plnej verzie, žiadne úpravy
        for kto in ("spravca", "bezny"):
            z = m["zoznam_" + kto]
            for cast in ("Centrála: Táto inštalácia centrálu nemá.", "Registrový A", zly, "Všetky (5)", "Archív (2)", "register", "vlastný"):
                self.assertIn(cast, z, (kto, cast))
            self.assertIn("Projekty tu zatiaľ nie sú.", m["prazdne_" + kto])
            d = m["detail_vlastny-a_" + kto]
            for cast in (zly, "účel <script>alert(1)</script>", "• vie <i>toto</i>", "https://web.example.com/x?a=1&b=2", "poznámka <u>x</u>", "vlastný projekt tejto inštalácie"):
                self.assertIn(cast, d, (kto, cast))                                  # text ide na stránku ako text (nie ako značky) – preto ostáva doslovný
            self.assertNotIn("spravca@example.test", d)
            self.assertIn("ranná kontrola", m["detail_reg-a_" + kto]); self.assertIn("07:00", m["detail_reg-a_" + kto]); self.assertIn("z registra projektov (len na čítanie)", m["detail_reg-a_" + kto])
        self.assertIn("v plnej verzii", m["zoznam_spravca"]); self.assertNotIn("v plnej verzii", m["zoznam_bezny"])
        self.assertIn("Založiť projekt", m["prazdne_spravca"]); self.assertNotIn("Založiť", m["prazdne_bezny"])
        self.assertIn("Upraviť alebo archivovať", m["detail_vlastny-a_spravca"]); self.assertNotIn("Upraviť", m["detail_vlastny-a_bezny"]); self.assertNotIn("Upraviť", m["detail_reg-a_spravca"])
        self.assertEqual(o["mobil_znacky"], [])                                      # žiadny prvok mobilnej obrazovky nie je tlačidlo m-btn; text nikdy nejde cez innerHTML
        self.assertEqual(o["mobil_filter"], "/api/projekty?stav=archiv")             # zmena filtra načíta zoznam s vybraným stavom


if __name__ == "__main__":
    unittest.main()
