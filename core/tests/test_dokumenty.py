"""Modul Dokumenty (18. 11. 2026): archív dokladov v jadre – koreň, čítanie, zápis, práva, cesty služby, zhoda tvaru registra so zdrojom.
Koreň archívu je vždy v dočasnom priečinku (nastavenie archiv.root alebo podstrčený vlastný priečinok); firmy cez mock LOCAL_DEFAULTS."""
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from tests import helpers
from src import mods
from src.store import db
from src.modules import archiv_prilohy, dokumenty as dk, dokumenty_zapis as dz
from src.api import routes_dokumenty as rd

U, B = 1, 2                                    # správca, bežný používateľ
FIRMY = {"prva": "Prvá skúšobná", "druha": "Druhá skúšobná"}
ZDROJ = os.path.join(os.path.dirname(db.BASE_DIR), db.APP_DEFAULTS.get("archiv.projekt") or "-", "app", "archiv.py")
STLPCE = {   # záväzný tvar registra (zhodný s programom, ktorý nad ním pracuje súbežne) – zmena = chyba
    "dokumenty": ["id", "firma", "typ", "nazov", "popis", "obdobie_od", "obdobie_do", "obdobie_text", "rok", "vyziadal", "vytvoril", "zdroj", "metoda",
                  "mail_ref", "tagy", "stav", "priecinok", "vytvorene", "zmenene", "autor_zmeny"],
    "dokumenty_subory": ["dok_id", "poradie", "nazov", "cesta", "mime", "velkost"],
    "dokumenty_poznamky": ["id", "dok_id", "kedy", "kto", "text"],
    "dokumenty_fts": ["id", "nazov", "popis", "tagy", "obdobie_text", "zdroj", "metoda", "vyziadal", "poznamky"],
}


def stlpce(path):
    c = sqlite3.connect(path)
    try:
        return {t: [r[1] for r in c.execute(f"PRAGMA table_info({t})")] for t in STLPCE}
    finally:
        c.close()


class H:
    """Náhrada obsluhy požiadavky: prihlásený používateľ, adresa, telo; odpovede sa zbierajú."""

    def __init__(self, uid, path="/", data=b""):
        self.uid, self.path, self.rfile = uid, path, io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data))}
        self.out = []

    def _auth_user(self):
        return {"id": self.uid}

    def _send(self, body, ctype, code=200, extra_headers=None):
        self.out.append((body, ctype, code, dict(extra_headers or [])))

    @property
    def js(self):
        return json.loads(self.out[-1][0])

    @property
    def code(self):
        return self.out[-1][2]


class TDokumenty(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("dokumenty")
        self.conn = helpers.init_db_isolated()
        self.tmp = tempfile.mkdtemp(prefix="dok-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conn.execute("INSERT INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (B, "Bežný", "bezny@example.test", "x"))
        self.conn.execute("DELETE FROM user_modules")
        self.conn.execute("UPDATE users SET role='admin', email='spravca@example.test', name='Správca' WHERE id=?", (U,))
        db.set_settings(self.conn, {dk.ROOT_KEY: self.tmp}, 1)
        self.conn.commit()
        p = mock.patch.dict(db.LOCAL_DEFAULTS, {dk.FIRMY_KEY: dict(FIRMY)})
        p.start(); self.addCleanup(p.stop)
        db.LOCAL_DEFAULTS.pop(dk.TYPY_KEY, None)
        p2 = mock.patch.object(rd.guards, "check_origin", lambda h, path: True)
        p2.start(); self.addCleanup(p2.stop)
        self.k = dk.koren(self.conn)
        self.ja = dz.kto(dz.pouzivatel(self.conn, U))

    def tearDown(self):
        self.conn.close()

    def prideleny(self, uid):
        self.conn.execute("UPDATE modules SET enabled=1 WHERE key='dokumenty'")
        self.conn.execute("INSERT OR REPLACE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,'dokumenty',1,'')", (uid,))
        self.conn.commit()

    def get(self, uid, path):
        h = H(uid, path)
        self.assertTrue(rd.handle_get(h, path.split("?", 1)[0]))
        return h

    def post(self, uid, payload):
        h = H(uid, rd.PATH)
        self.assertTrue(rd.handle_post(h, rd.PATH, payload))
        return h

    def put(self, uid, dok_id, nazov, data):
        h = H(uid, f"{rd.UPLOAD_PATH}?id={dok_id}&filename={nazov}", data)
        self.assertTrue(rd.handle_put(h, rd.UPLOAD_PATH))
        return h

    def pocet_auditu(self, action):
        return self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action=?", (action,)).fetchone()[0]

    # ── koreň a evidencia modulu ──
    def test_01_modul_v_evidencii_a_koren(self):
        man = mods.manifest("dokumenty")
        self.assertEqual((man["key"], man["name"], man["nav"]), ("dokumenty", "Dokumenty", {"ic": "📎", "label": "Dokumenty"}))
        r = self.conn.execute("SELECT enabled FROM modules WHERE key='dokumenty'").fetchone()
        self.assertEqual(r["enabled"], 0)                                           # nový modul vzniká vypnutý
        from src.api import routes_static
        self.assertEqual(routes_static.STATIC["/dokumenty.js"][0], "dokumenty.js")  # bez záznamu v mape by službu súbor nepodala
        self.assertTrue(os.path.isfile(os.path.join(routes_static.UI_DIR, "dokumenty.js")))
        # nastavený koreň: register aj priečinok súborov sa založili, tvar tabuliek je záväzný
        self.assertEqual(self.k, os.path.realpath(self.tmp))
        self.assertTrue(os.path.isdir(dk.archiv_dir(self.k)))
        self.assertEqual(stlpce(dk.db_path(self.k)), STLPCE)
        self.assertEqual(dk.list_docs(self.k), [])
        # nastavený priečinok neexistuje → chyba, nie tiché založenie inde
        db.set_settings(self.conn, {dk.ROOT_KEY: os.path.join(self.tmp, "nie-je")}, 1)
        with self.assertRaises(ValueError):
            dk.koren(self.conn)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nie-je")))
        # bez nastavenia a bez susedného projektu → vlastný priečinok jadra, založí sa pri prvom použití
        self.conn.execute("DELETE FROM settings WHERE key=?", (dk.ROOT_KEY,))
        vlastny = os.path.join(self.tmp, "vlastny", "dokumenty")
        with mock.patch.dict(db.APP_DEFAULTS, {dk.PROJEKT_KEY: ""}), mock.patch.object(dk, "VLASTNY", vlastny):
            self.assertEqual(dk.koren_info(self.conn), (vlastny, "vlastny"))
            with self.assertRaises(ValueError):                                     # prikladanie z archívu nič nezakladá
                archiv_prilohy.root(self.conn)
            self.assertFalse(os.path.exists(vlastny))
            k = dk.koren(self.conn)
            self.assertEqual(stlpce(dk.db_path(k)), STLPCE)
            self.assertEqual(archiv_prilohy.root(self.conn), k)                     # koreň je určený na jednom mieste
        # susedný projekt s registrom má prednosť pred vlastným priečinkom
        sused = os.path.join(os.path.dirname(db.BASE_DIR), "x-neexistuje-dok-test")
        with mock.patch.dict(db.APP_DEFAULTS, {dk.PROJEKT_KEY: "x-neexistuje-dok-test"}), mock.patch.object(dk, "VLASTNY", vlastny):
            self.assertEqual(dk.koren_info(self.conn)[1], "vlastny")
            with mock.patch.object(os.path, "isfile", lambda p: p == dk.db_path(sused) or False):
                self.assertEqual(dk.koren_info(self.conn), (sused, "projekt"))

    # ── zápis a čítanie ──
    def test_02_pridaj_subor_poznamka_uprav_stav(self):
        self.prideleny(U)
        h = self.post(U, {"action": "pridaj", "firma": "prva", "typ": "analyza", "nazov": "Skúšobná analýza žltého koňa", "popis": "popis dokladu",
                          "obdobie_od": "2026-01-01", "obdobie_do": "2026-03-31", "vyziadal": "import", "tagy": "kvartal", "poznamka": "prvá poznámka"})
        self.assertEqual(h.code, 200)
        d = h.js["dokument"]; did = d["id"]
        self.assertEqual((d["firma"], d["firma_nazov"], d["typ_nazov"], d["rok"], d["stav"], d["vytvoril"], d["odkaz"]),
                         ("prva", FIRMY["prva"], "Analýza", 2026, "aktivny", self.ja, f"/#dok/{did}"))
        self.assertTrue(d["priecinok"].startswith(os.path.join("prva", "2026", "analyza", "")) and d["priecinok"].endswith(f"_{did}_skusobna-analyza-zlteho-kona"))
        self.assertEqual([p["text"] for p in d["poznamky"]], ["prvá poznámka"])
        # súbory: uložené v priečinku dokladu, rovnaký názov dostane číslo, nebezpečné znaky v názve sa nahradia
        obsah = "a;b\n1;2\n".encode()
        self.assertEqual(self.put(U, did, "tabulka.csv", obsah).code, 200)
        h = self.put(U, did, "tabulka.csv", b"druhy")
        h3 = self.put(U, did, "..%2F..%2Fzly%3Anazov.txt", b"text")
        sub = h3.js["dokument"]["subory"]
        self.assertEqual([(s["poradie"], s["nazov"], s["velkost"]) for s in sub], [(1, "tabulka.csv", len(obsah)), (2, "tabulka (2).csv", 5), (3, "zly_nazov.txt", 4)])
        for s in sub:
            self.assertTrue(os.path.isfile(os.path.join(dk.archiv_dir(self.k), d["priecinok"], s["nazov"])))
            self.assertEqual(s["cesta"], os.path.join(d["priecinok"], s["nazov"]))
        self.assertEqual(self.put(U, did, "prazdny.txt", b"").code, 413)
        with mock.patch.object(dz, "UPLOAD_MAX", 3):
            self.assertEqual(self.put(U, did, "velky.txt", b"1234").code, 413)
        self.assertEqual(self.put(U, "neexistuje", "x.txt", b"x").code, 400)
        # stiahnutie a náhľad
        h = self.get(U, f"/api/dok/{did}/1")
        self.assertEqual((h.out[-1][0], h.code), (obsah, 200))
        self.assertTrue(h.out[-1][3]["Content-Disposition"].startswith('attachment; filename="tabulka.csv"'))
        self.assertEqual(h.out[-1][3]["X-Content-Type-Options"], "nosniff")
        n = self.get(U, f"/api/dok/{did}/1?nahlad=1").js
        self.assertEqual((n["typ"], n["riadky"], n["oddelovac"]), ("tabulka", [["a", "b"], ["1", "2"]], ";"))
        self.assertEqual(self.get(U, f"/api/dok/{did}/9").code, 404)
        self.put(U, did, "obrazok.png", b"\x89PNG")
        self.assertTrue(self.get(U, f"/api/dok/{did}/4").out[-1][3]["Content-Disposition"].startswith("inline"))
        # poznámka, úprava, stav
        h = self.post(U, {"action": "poznamka", "id": did, "text": "druhá poznámka o fialovom slonovi"})
        self.assertEqual([p["kto"] for p in h.js["dokument"]["poznamky"]], [self.ja, self.ja])
        self.assertEqual(self.post(U, {"action": "poznamka", "id": did, "text": "  "}).code, 400)
        h = self.post(U, {"action": "uprav", "id": did, "nazov": "Premenovaná analýza", "popis": "", "typ": "podklad", "priecinok": "x", "id_": "y"})
        d2 = h.js["dokument"]
        self.assertEqual((d2["nazov"], d2["popis"], d2["typ"], d2["priecinok"], d2["autor_zmeny"]), ("Premenovaná analýza", "", "podklad", d["priecinok"], self.ja))
        for zle in ({"firma": "neznama"}, {"typ": "neznamy"}, {"stav": "zmazany"}, {"obdobie_od": "1. 1. 2026"}, {"nazov": ""}, {"nazov": 5}, {}):
            self.assertEqual(self.post(U, {"action": "uprav", "id": did, **zle}).code, 400, zle)
        self.assertEqual(self.post(U, {"action": "zmaz", "id": did}).code, 400)                # mazanie neexistuje
        self.assertEqual(self.post(U, {"action": "uprav", "id": did, "stav": "archivovany"}).js["dokument"]["stav"], "archivovany")
        self.assertEqual([x["id"] for x in self.get(U, "/api/dokumenty").js["dokumenty"]], [])
        self.assertEqual([x["id"] for x in self.get(U, "/api/dokumenty?stav=archivovany").js["dokumenty"]], [did])
        self.assertEqual(self.post(U, {"action": "uprav", "id": did, "stav": "aktivny"}).js["dokument"]["stav"], "aktivny")
        self.assertTrue(os.path.isfile(os.path.join(dk.archiv_dir(self.k), d["priecinok"], "tabulka.csv")))   # nič sa nezmazalo
        self.assertEqual([self.pocet_auditu(a) for a in ("dok_pridaj", "dok_subor", "dok_poznamka", "dok_uprav")], [1, 4, 1, 3])
        # tie isté operácie cez spoločnú cestu modulov
        m = mods.get("dokumenty")
        ctx = {"user_id": U, "conn": self.conn, "settings": {}}
        self.assertEqual([x["id"] for x in m.handle("zoznam", {"q": "fialovom"}, ctx)["dokumenty"]], [did])
        self.assertEqual(m.handle("detail", {"id": did}, ctx)["dokument"]["smie_zapisovat"], True)
        self.assertEqual(m.handle("detail", {"id": "../x"}, ctx)["ok"], False)
        self.assertEqual(m.handle("poznamka", {"id": did, "text": ""}, ctx)["ok"], False)
        self.assertIn("firma", m.handle("facety", {}, ctx)["facety"])

    def test_03_hladanie_filtre_facety(self):
        self.prideleny(U)
        ids = {}
        for kluc, meta in {"a": {"firma": "prva", "typ": "analyza", "nazov": "Ročná správa o predaji", "obdobie_do": "2025-12-31", "vyziadal": "import"},
                           "b": {"firma": "druha", "typ": "podklad", "nazov": "Podklad k zásobám", "obdobie_text": "jún 2026", "tagy": "sklad inventúra", "vyziadal": "asistent"},
                           "c": {"firma": "prva", "typ": "podklad", "nazov": "Štvrťročný podklad", "obdobie_do": "2026-09-30", "zdroj": "účtovný program"}}.items():
            ids[kluc] = self.post(U, {"action": "pridaj", **meta}).js["dokument"]["id"]
        self.post(U, {"action": "poznamka", "id": ids["a"], "text": "doplnené čísla za december"})
        self.post(U, {"action": "uprav", "id": ids["c"], "stav": "archivovany"})

        def z(qs):
            return {x["id"] for x in self.get(U, "/api/dokumenty?" + qs).js["dokumenty"]}

        self.assertEqual(z(""), {ids["a"], ids["b"]})                              # predvolene len aktívne
        self.assertEqual(z("stav=vsetky"), set(ids.values()))
        self.assertEqual(z("stav=vsetky&q=podklad"), {ids["b"], ids["c"]})
        self.assertEqual(z("q=rocna+sprava"), {ids["a"]})                           # bez diakritiky, viac slov = všetky naraz
        self.assertEqual(z("q=inventura"), {ids["b"]})                              # značky
        self.assertEqual(z("q=decem"), {ids["a"]})                                  # text poznámky, začiatok slova
        self.assertEqual(z("stav=vsetky&q=uctovny"), {ids["c"]})                    # zdroj
        self.assertEqual(z("q=nenajde-sa-nic"), set())
        self.assertEqual(z("stav=vsetky&firma=prva"), {ids["a"], ids["c"]})
        self.assertEqual(z("stav=vsetky&rok=2026"), {ids["b"], ids["c"]})
        self.assertEqual(z("stav=vsetky&typ=podklad&firma=druha"), {ids["b"]})
        self.assertEqual(z("vyziadal=asistent"), {ids["b"]})
        self.assertEqual(self.get(U, "/api/dokumenty?rok=abc").code, 400)
        zoznam = self.get(U, "/api/dokumenty?stav=vsetky").js["dokumenty"]
        self.assertEqual([x["id"] for x in zoznam], [ids["b"], ids["c"], ids["a"]])  # podľa konca obdobia (bez neho podľa založenia), najnovšie hore
        self.assertEqual({x["id"]: x["posledna_poznamka"] for x in zoznam}[ids["a"]], "doplnené čísla za december")
        r = self.get(U, "/api/dokumenty/facety?stav=vsetky").js
        f = r["facety"]
        self.assertEqual((r["ja"], r["spravca"], f["firmy"], f["firmy_nastavene"]), (self.ja, True, FIRMY, True))
        self.assertEqual({x["v"]: x["n"] for x in f["firma"]}, {"prva": 2, "druha": 1})
        self.assertEqual({x["v"]: x["n"] for x in f["rok"]}, {2026: 2, 2025: 1})
        self.assertEqual({x["v"]: x["n"] for x in f["typ"]}, {"podklad": 2, "analyza": 1})
        self.assertEqual({x["v"]: x["n"] for x in f["vyziadal"]}, {"import": 1, "asistent": 1})
        self.assertEqual({x["v"]: x["n"] for x in self.get(U, "/api/dokumenty/facety").js["facety"]["firma"]}, {"prva": 1, "druha": 1})
        self.assertEqual((f["typy"]["analyza"], f["typy_ikony"]["analyza"]), ("Analýza", "📈"))
        self.assertEqual(f["osoby"][self.ja], self.conn.execute("SELECT name FROM users WHERE id=1").fetchone()[0])
        # typy sa dajú prepísať nastavením inštalácie
        with mock.patch.dict(db.LOCAL_DEFAULTS, {dk.TYPY_KEY: {"zmluva": ["📑", "Zmluva"], "ine": "Ostatné"}}):
            self.assertEqual(dk.typy(), {"zmluva": ("📑", "Zmluva"), "ine": ("📄", "Ostatné")})
            self.assertEqual(self.post(U, {"action": "pridaj", "firma": "prva", "typ": "analyza", "nazov": "x"}).code, 400)
            self.assertEqual(self.post(U, {"action": "uprav", "id": ids["a"], "nazov": "Ročná správa 2"}).code, 200)   # doterajší typ dokladu ostáva platný
            self.assertEqual(dk.get(self.k, ids["a"])["typ_nazov"], "analyza")

    def test_04_firmy_nie_su_nastavene(self):
        self.prideleny(U)
        did = self.post(U, {"action": "pridaj", "firma": "prva", "nazov": "Doklad pred zmenou zoznamu"}).js["dokument"]["id"]
        with mock.patch.dict(db.LOCAL_DEFAULTS, {dk.FIRMY_KEY: None}):
            f = self.get(U, "/api/dokumenty/facety").js["facety"]
            self.assertEqual((f["firmy"], f["firmy_nastavene"], f["firmy_chyba"]), ({}, False, dk.BEZ_FIRIEM))
            self.assertIn("dokumenty.firmy", f["firmy_chyba"])
            h = self.post(U, {"action": "pridaj", "firma": "prva", "nazov": "x"})
            self.assertEqual((h.code, h.js["error"]), (400, dk.BEZ_FIRIEM))
            d = self.get(U, "/api/dokumenty").js["dokumenty"]                       # doklad s firmou mimo zoznamu sa stále zobrazí
            self.assertEqual([(x["id"], x["firma_nazov"]) for x in d], [(did, "prva")])
            self.assertEqual(self.post(U, {"action": "uprav", "id": did, "stav": "archivovany"}).code, 200)   # a dá sa ďalej upravovať
            self.assertEqual(self.post(U, {"action": "uprav", "id": did, "firma": "druha"}).code, 400)
        self.assertEqual(self.post(U, {"action": "pridaj", "nazov": "bez firmy"}).code, 400)

    # ── práva ──
    def test_05_prava(self):
        cesty = ("/api/dokumenty", "/api/dokumenty/facety", "/api/dokumenty/abc", "/api/dok/abc/1")
        for path in cesty:                                                          # bez prideleného modulu všetko 403 (aj správca)
            self.assertEqual(self.get(U, path).code, 403, path)
        self.assertEqual(self.post(U, {"action": "pridaj", "firma": "prva", "nazov": "x"}).code, 403)
        self.assertEqual(self.put(U, "abc", "x.txt", b"x").code, 403)
        self.assertEqual(dk.list_docs(self.k, stav="vsetky"), [])
        self.assertFalse(rd.handle_get(H(U), "/api/ine")); self.assertFalse(rd.handle_post(H(U), "/api/ine", {})); self.assertFalse(rd.handle_put(H(U), "/api/ine"))
        self.assertFalse(rd.handle_get(H(U), "/api/dokumentyx"))
        self.prideleny(U)
        self.assertEqual(self.get(B, "/api/dokumenty").code, 403)                   # pridelenie je pre každého používateľa zvlášť
        self.prideleny(B)
        cudzi = self.post(U, {"action": "pridaj", "firma": "prva", "nazov": "Doklad správcu"}).js["dokument"]["id"]
        self.put(U, cudzi, "a.txt", b"obsah")
        # bežný používateľ: cudzí doklad číta, nemení
        d = self.get(B, f"/api/dokumenty/{cudzi}").js["dokument"]
        self.assertEqual((d["smie_zapisovat"], len(d["subory"])), (False, 1))
        self.assertEqual(self.get(B, f"/api/dok/{cudzi}/1").code, 200)
        for h in (self.post(B, {"action": "poznamka", "id": cudzi, "text": "x"}), self.post(B, {"action": "uprav", "id": cudzi, "stav": "archivovany"}),
                  self.put(B, cudzi, "b.txt", b"x")):
            self.assertEqual(h.code, 403)
        d = dk.get(self.k, cudzi)
        self.assertEqual((d["stav"], d["poznamky"], len(d["subory"])), ("aktivny", [], 1))
        self.assertFalse(mods.get("dokumenty").handle("uprav", {"id": cudzi, "stav": "archivovany"}, {"user_id": B, "conn": self.conn})["ok"])
        # vlastný doklad mení; autora si zmeniť ani podstrčiť nemôže
        h = self.post(B, {"action": "pridaj", "firma": "druha", "nazov": "Doklad bežného", "vytvoril": self.ja})
        moj = h.js["dokument"]
        self.assertEqual((moj["vytvoril"], moj["smie_zapisovat"]), ("bezny@example.test", True))
        self.assertEqual(self.post(B, {"action": "poznamka", "id": moj["id"], "text": "moja"}).code, 200)
        self.assertEqual(self.put(B, moj["id"], "c.txt", b"x").code, 200)
        h = self.post(B, {"action": "uprav", "id": moj["id"], "vytvoril": "niekto@example.test", "nazov": "Doklad bežného 2"})
        self.assertEqual((h.js["dokument"]["vytvoril"], h.js["dokument"]["nazov"]), ("bezny@example.test", "Doklad bežného 2"))
        # správca mení všetko, aj autora
        h = self.post(U, {"action": "uprav", "id": moj["id"], "vytvoril": self.ja})
        self.assertEqual(h.js["dokument"]["vytvoril"], self.ja)
        self.assertEqual(self.get(B, f"/api/dokumenty/{moj['id']}").js["dokument"]["smie_zapisovat"], False)
        self.assertEqual(self.get(U, "/api/dokumenty/neexistuje").code, 404)
        self.assertEqual(self.get(U, "/api/dokumenty/a%2F..%2Fb").code, 404)

    def test_06_subor_mimo_archivu(self):
        self.prideleny(U)
        did = self.post(U, {"action": "pridaj", "firma": "prva", "nazov": "Doklad so súborom"}).js["dokument"]["id"]
        self.put(U, did, "dnu.txt", b"dnu")
        vonku = os.path.join(self.tmp, "tajne.txt")
        with open(vonku, "w") as f:
            f.write("mimo archívu")
        os.symlink(vonku, os.path.join(dk.archiv_dir(self.k), "odkaz.txt"))
        c = sqlite3.connect(dk.db_path(self.k))                                     # podvrhnuté cesty v registri
        c.executemany("INSERT INTO dokumenty_subory (dok_id, poradie, nazov, cesta, mime, velkost) VALUES (?,?,?,?,?,?)",
                      [(did, 2, "tajne.txt", "../tajne.txt", "text/plain", 1), (did, 3, "tajne.txt", vonku, "text/plain", 1),
                       (did, 4, "odkaz.txt", "odkaz.txt", "text/plain", 1), (did, 5, "nie-je.txt", "nie-je.txt", "text/plain", 1)])
        c.commit(); c.close()
        self.assertEqual(self.get(U, f"/api/dok/{did}/1").code, 200)
        for n in (2, 3, 4, 5):
            self.assertIsNone(dk.file_path(self.k, did, n))
            self.assertEqual(self.get(U, f"/api/dok/{did}/{n}").code, 404)
            self.assertEqual(self.get(U, f"/api/dok/{did}/{n}?nahlad=1").code, 404)
        self.assertIsNone(dk.file_path(self.k, did, "x"))
        # priečinok dokladu podvrhnutý mimo archívu → súbor sa nenahrá a nič nevznikne
        c = sqlite3.connect(dk.db_path(self.k)); c.execute("UPDATE dokumenty SET priecinok='../von' WHERE id=?", (did,)); c.commit(); c.close()
        self.assertEqual(self.put(U, did, "x.txt", b"x").code, 400)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "von")))

    def test_07_zlyhany_zapis_nenecha_stopu(self):
        self.prideleny(U)
        did = self.post(U, {"action": "pridaj", "firma": "prva", "nazov": "Doklad"}).js["dokument"]["id"]
        zamok = sqlite3.connect(dk.db_path(self.k), isolation_level=None)           # iný program práve zapisuje
        zamok.execute("BEGIN IMMEDIATE")
        try:
            with mock.patch.object(dk, "TIMEOUT", 0.2):
                with self.assertRaises(sqlite3.OperationalError):
                    dz.add_note(self.k, did, "nezapíše sa", "x")
                with self.assertRaises(sqlite3.OperationalError):
                    dz.add_file(self.k, did, "nezapise.txt", b"x", "x")
                self.assertEqual(len(dk.list_docs(self.k)), 1)                      # čítanie počas cudzieho zápisu funguje
        finally:
            zamok.execute("ROLLBACK"); zamok.close()
        d = dk.get(self.k, did)
        self.assertEqual((d["poznamky"], d["subory"]), ([], []))
        with mock.patch.object(dz, "_fts_refresh", side_effect=RuntimeError("chyba uprostred zápisu")):
            with self.assertRaises(RuntimeError):
                dz.add_note(self.k, did, "polovičný zápis", "x")
        self.assertEqual(dk.get(self.k, did)["poznamky"], [])                       # celá transakcia sa vrátila
        self.assertEqual(dz.add_note(self.k, did, "po uvoľnení", "x")["poznamky"][0]["text"], "po uvoľnení")

    # ── zhoda so zdrojom (program, ktorý pracuje nad tým istým registrom) ──
    @unittest.skipUnless(os.path.isfile(ZDROJ), "zdrojový archív nie je na tomto počítači")
    def test_08_register_ma_rovnaky_tvar_ako_zdroj(self):
        spec = importlib.util.spec_from_file_location("zdroj_archiv_test", ZDROJ)
        src = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(src)                                                # import bez vedľajších účinkov (len konštanty a funkcie)
        k2 = os.path.join(self.tmp, "zdroj"); os.makedirs(k2)
        firma = next(iter(src.FIRMY))
        with mock.patch.object(src, "DB_PATH", dk.db_path(k2)), mock.patch.object(src, "ARCHIV_DIR", dk.archiv_dir(k2)), \
                mock.patch.dict(db.LOCAL_DEFAULTS, {dk.FIRMY_KEY: {firma: "Firma zo zdroja"}}):
            self.assertTrue(src.DB_PATH.startswith(self.tmp))
            src.init_db()
            self.assertEqual(stlpce(dk.db_path(k2)), STLPCE)                        # zdroj a jadro zakladajú rovnaké tabuľky
            self.assertEqual(src.SCHEMA.split(), dk.SCHEMA.split())
            self.assertEqual((src.EDITABLE, src.STAVY, src.TYPY, src.UPLOAD_MAX), (dz.EDITABLE, dk.STAVY, dk.TYPY, dz.UPLOAD_MAX))
            priloha = os.path.join(self.tmp, "zo-zdroja.txt")
            with open(priloha, "w") as f:
                f.write("obsah zo zdroja")
            a = src.add({"firma": firma, "typ": "podklad", "nazov": "Doklad založený zdrojom", "obdobie_do": "2026-05-31", "poznamka": "poznámka zdroja"}, [priloha], "asistent")
            db.set_settings(self.conn, {dk.ROOT_KEY: k2}, 1); self.conn.commit()
            k = dk.koren(self.conn)
            d = dk.get(k, a["id"])                                                  # doklad zo zdroja sa v module prečíta
            for pole in STLPCE["dokumenty"]:
                self.assertEqual(d[pole], a[pole], pole)
            self.assertEqual((d["firma_nazov"], [s["nazov"] for s in d["subory"]], [p["text"] for p in d["poznamky"]]),
                             ("Firma zo zdroja", ["zo-zdroja.txt"], ["poznámka zdroja"]))
            with open(dk.file_path(k, a["id"], 1)["path"]) as f:
                self.assertEqual(f.read(), "obsah zo zdroja")
            self.assertEqual([x["id"] for x in dk.list_docs(k, q="zalozeny zdrojom")], [a["id"]])
            # a naopak: zápisy modulu vidí zdroj
            dz.add_note(k, a["id"], "poznámka z jadra o zelenom drakovi", "jadro")
            b = dz.add(k, {"firma": firma, "typ": "analyza", "nazov": "Doklad založený jadrom", "obdobie_text": "máj 2026"}, "jadro")
            dz.add_file(k, b["id"], "z-jadra.csv", b"x;y\n", "jadro")
            self.assertEqual([p["text"] for p in src.get(a["id"])["poznamky"]], ["poznámka zdroja", "poznámka z jadra o zelenom drakovi"])
            self.assertEqual([x["id"] for x in src.list_docs(q="zelenom drakovi")], [a["id"]])
            zb = src.get(b["id"])
            self.assertEqual((zb["rok"], zb["priecinok"], [s["nazov"] for s in zb["subory"]]), (2026, b["priecinok"], ["z-jadra.csv"]))
            self.assertEqual(src.file_path(b["id"], 1)["path"], dk.file_path(k, b["id"], 1)["path"])
            for q in ("doklad", "jadrom", "poznamka", ""):
                self.assertEqual([x["id"] for x in src.list_docs(q=q, stav="vsetky")], [x["id"] for x in dk.list_docs(k, q=q, stav="vsetky")], q)
            src.update(a["id"], {"stav": "archivovany"}, "asistent")
            self.assertEqual(dk.get(k, a["id"])["stav"], "archivovany")
            self.assertEqual(src.facets("vsetky")["rok"], dk.facets(k, self.conn, "vsetky")["rok"])


if __name__ == "__main__":
    unittest.main()
