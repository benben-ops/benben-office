"""Modul MCP, krok 1 (26. 11. 2026): prehľad MCP pripojení z registra a z pohľadu centrály – len čítanie, len správca.
Spustenie: python3 -m unittest tests.test_mcp_prehlad -v"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from src.store import db                      # noqa: E402
from src.modules import mcp_prehlad as mp     # noqa: E402
from src.mods.mcp import manifest             # noqa: E402


class McpPrehlad(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, role TEXT)")
        self.conn.executemany("INSERT INTO users VALUES (?, ?)", [(1, "admin"), (2, "user")])
        self.reg, self.st = os.path.join(self.tmp.name, "register.json"), os.path.join(self.tmp.name, "stav.json")
        self.nast = os.path.join(self.tmp.name, "nastavenie.json")
        # skutočné nastavenie Claude ani bežiace programy sa v testoch nečítajú: cesta je prázdna, zoznam programov nahradený
        p = mock.patch.dict(db.LOCAL_DEFAULTS, {mp.REGISTER_KEY: self.reg, mp.STAV_KEY: self.st, mp.NASTAVENIE_KEY: ""})
        p.start(); self.addCleanup(p.stop); self.addCleanup(self.tmp.cleanup)
        self.programy = None
        q = mock.patch.object(mp, "_procesy", lambda: self.programy)
        q.start(); self.addCleanup(q.stop)
        self.adresy = []
        r = mock.patch.object(mp, "_adresa_odpoveda", lambda a: (self.adresy.append(a), a.endswith("/zije"))[1])
        r.start(); self.addCleanup(r.stop)

    def zapis(self, cesta, data):
        with open(cesta, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def register(self):
        self.zapis(self.reg, {"pripojenia": [
            {"nazov": "pamat", "ucel": "Pamäť", "druh": "program", "pouziva": "centrála", "stav": "aktivne", "tajne": "KLUC-123"},
            {"nazov": "posta", "ucel": "Pošta", "druh": "program", "stav": "aktivne"},
            {"nazov": "obchod", "ucel": "Obchod", "druh": "adresa", "stav": "planovane"},
            {"nazov": "zly nazov s medzerou"}, "nie slovnik"]})

    def pohlad(self, pred_h=0):
        import datetime
        cas = (datetime.datetime.now().astimezone() - datetime.timedelta(hours=pred_h)).isoformat(timespec="seconds")
        self.zapis(self.st, {"cas": cas, "pripojene": [{"nazov": "pamat", "nastrojov": 16}, {"nazov": "navyse", "nastrojov": 3}]})

    def stavy(self, r):
        return {p["nazov"]: p["stav"] for p in r["polozky"]}

    def test_len_spravca(self):
        self.register(); self.pohlad()
        r = mp.prehlad(self.conn, 2)
        self.assertFalse(r["ok"]); self.assertNotIn("polozky", r)
        self.assertFalse(mp.prehlad(self.conn, 0)["ok"])

    def test_stavy_podla_registra_a_pohladu(self):
        self.register(); self.pohlad()
        r = mp.prehlad(self.conn, 1)
        self.assertTrue(r["ok"])
        self.assertEqual(self.stavy(r), {"pamat": "pripojene", "posta": "nepripojene", "obchod": "planovane", "navyse": "mimo_registra"})
        pamat = r["polozky"][0]
        self.assertEqual((pamat["nastrojov"], pamat["ton"], pamat["druh"]), (16, "ok", "program"))
        self.assertEqual(r["pocty"], {"pripojene": 1, "nepripojene": 1, "planovane": 1, "mimo_registra": 1})
        self.assertEqual(r["upozornenia"], [])

    def test_do_vystupu_nejde_nic_mimo_povolenych_poli(self):
        self.register(); self.pohlad()
        self.assertNotIn("KLUC-123", json.dumps(mp.prehlad(self.conn, 1), ensure_ascii=False))

    def test_bez_pohladu_je_stav_neznamy(self):
        self.register()
        r = mp.prehlad(self.conn, 1)
        self.assertEqual(self.stavy(r), {"pamat": "nezname", "posta": "nezname", "obchod": "planovane"})
        self.assertEqual(len(r["upozornenia"]), 1)

    def test_stary_pohlad_upozorni(self):
        self.register(); self.pohlad(pred_h=30)
        r = mp.prehlad(self.conn, 1)
        self.assertEqual(len(r["upozornenia"]), 1)
        self.assertEqual(self.stavy(r)["pamat"], "pripojene")

    def test_zly_subor_nie_je_vynimka(self):
        with open(self.reg, "w", encoding="utf-8") as f:
            f.write("{nie json")
        self.pohlad()
        r = mp.prehlad(self.conn, 1)
        self.assertTrue(r["ok"])
        self.assertEqual(self.stavy(r), {"pamat": "mimo_registra", "navyse": "mimo_registra"})
        self.assertEqual(len(r["upozornenia"]), 1)

    def krok2(self):
        self.zapis(self.reg, {"pripojenia": [
            {"nazov": "pamat", "druh": "program", "stav": "aktivne", "proces": "pamat_server.py"},
            {"nazov": "posta", "druh": "program", "stav": "aktivne", "proces": "posta_server"},
            {"nazov": "obchod", "druh": "adresa", "stav": "planovane", "adresa": "https://obchod.example/zije"},
            {"nazov": "mrtvy", "druh": "adresa", "stav": "aktivne", "adresa": "https://mrtvy.example/mcp"},
            {"nazov": "doplnok:x", "druh": "doplnok", "stav": "aktivne"}]})
        self.zapis(self.nast, {"mcpServers": {"pamat": {"command": "python3", "args": ["--kluc", "TAJNE-1"], "env": {"TOKEN": "TAJNE-2"}},
                                              "mrtvy": {"type": "http", "url": "https://mrtvy.example/mcp?token=TAJNE-3"}},
                               "projects": {"/kde/si": {"mcpServers": {"navyse-v-nastaveni": {"command": "x"}}, "history": ["TAJNE-4"]}}})
        self.programy = ["python3 /kde/pamat_server.py --kluc TAJNE-5", "bash nieco"]
        self.pohlad()
        return mock.patch.dict(db.LOCAL_DEFAULTS, {mp.NASTAVENIE_KEY: self.nast})

    def test_krok2_kontroly(self):
        with self.krok2():
            r = mp.prehlad(self.conn, 1)
        k = {p["nazov"]: {x["nazov"]: x["ok"] for x in p["kontroly"]} for p in r["polozky"]}
        self.assertEqual(k["pamat"], {"v nastavení Claude": True, "program beží": True})
        self.assertEqual(k["posta"], {"v nastavení Claude": False, "program beží": False})
        self.assertEqual(k["obchod"], {"v nastavení Claude": False, "adresa odpovedá": True})
        self.assertEqual(k["mrtvy"], {"v nastavení Claude": True, "adresa odpovedá": False})
        self.assertEqual(k["doplnok:x"], {})                       # doplnok sa v nastavení pripojení nehľadá
        self.assertEqual(sorted(self.adresy), ["https://mrtvy.example/mcp", "https://obchod.example/zije"])
        stavy = self.stavy(r)
        self.assertEqual(stavy["posta"], "nezapisane")              # v registri, v nastavení chýba
        self.assertEqual(stavy["mrtvy"], "nepripojene")             # zapísané, centrála ho nemá
        self.assertEqual(stavy["navyse-v-nastaveni"], "len_zapisane")
        self.assertEqual(stavy["obchod"], "planovane")

    def test_krok2_z_nastavenia_idu_len_nazvy(self):
        with self.krok2():
            vystup = json.dumps(mp.prehlad(self.conn, 1), ensure_ascii=False)
        for tajne in ("TAJNE-1", "TAJNE-2", "TAJNE-3", "TAJNE-4", "TAJNE-5", "token=", "--kluc", "/kde/"):
            self.assertNotIn(tajne, vystup)
        self.assertEqual(mp._zapisane({"mcpServers": {"a": {"url": "https://x"}, "zly nazov": {}, "b": "text"}}), {"a": "adresa", "b": "program"})

    def test_krok2_bez_nastavenia_ako_krok1(self):
        self.register(); self.pohlad()
        r = mp.prehlad(self.conn, 1)
        self.assertEqual(self.stavy(r)["posta"], "nepripojene")
        self.assertTrue(all(p["kontroly"] == [] for p in r["polozky"]))
        self.assertEqual(r["upozornenia"], [])

    def test_manifest_a_akcia(self):
        self.register(); self.pohlad()
        self.assertEqual(manifest.MANIFEST["key"], "mcp")
        self.assertTrue(manifest.handle("prehlad", {}, {"conn": self.conn, "user_id": 1})["ok"])
        self.assertFalse(manifest.handle("ine", {}, {"conn": self.conn, "user_id": 1})["ok"])

    def test_obrazovka_je_zapojena(self):
        citaj = lambda *c: open(os.path.join(BASE, *c), encoding="utf-8").read()
        self.assertIn("window.Mcp", citaj("ui", "mcp.js"))
        self.assertIn("/api/mod/mcp/prehlad", citaj("ui", "mcp.js"))
        self.assertIn('<script src="mcp.js"></script>', citaj("ui", "index.html"))
        self.assertIn('"/mcp.js"', citaj("src", "api", "routes_static.py"))
        self.assertIn("if (key === 'mcp')", citaj("ui", "app_moduly.js"))
        self.assertIn("if (k==='mcp' && window.Mcp) Mcp.mount();", citaj("ui", "app.js"))


if __name__ == "__main__":
    unittest.main()
