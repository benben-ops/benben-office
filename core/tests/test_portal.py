"""Portál (18. 11. 2026): dlaždice prihláseného – časti jadra, pridelené moduly s položkou menu, vonkajšie aplikácie zo zoznamu inštalácie."""
import contextlib
import io
import json
import unittest
from unittest import mock

from tests import helpers
from src import mods
from src.store import db
from src.modules import portal, spravca
from src.api import routes_portal

U = 1


class TPortal(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("portal")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("DELETE FROM user_modules WHERE user_id=?", (U,))
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def prideleny(self, key):
        self.conn.execute("UPDATE modules SET enabled=1 WHERE key=?", (key,))
        self.conn.execute("INSERT OR REPLACE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (U, key))
        self.conn.commit()

    def daj(self, zoznam=None):
        with mock.patch.dict(db.LOCAL_DEFAULTS, {"portal.dlazdice": zoznam or []}), contextlib.redirect_stdout(io.StringIO()) as out:
            d = portal.prehlad(self.conn, U)
        return d, out.getvalue()

    def test_01_casti_jadra_a_moduly(self):
        d, _ = self.daj()
        ids = [t["id"] for t in d["dlazdice"]]
        self.assertEqual(ids, ["triage", "tasks", "calendar", "cases", "settings"])       # bez prideleného modulu: len časti jadra, Správy nie
        self.assertEqual((d["ok"], d["nazov"]), (True, spravca.NAZOV))
        self.assertEqual({t["id"]: t.get("m") for t in d["dlazdice"]}["triage"], "posta")
        self.prideleny("msg")
        s_menu = [k for k, man in mods.all_manifests().items() if man.get("nav")]
        self.assertTrue(s_menu)
        self.prideleny(s_menu[0])
        ids = [t["id"] for t in self.daj()[0]["dlazdice"]]
        self.assertIn("messages", ids); self.assertIn("mod:" + s_menu[0], ids)
        self.assertEqual(ids[-1], "settings")                                           # Nastavenia ostávajú posledné
        self.assertNotIn("mod:msg", ids)
        self.conn.execute("UPDATE modules SET enabled=0 WHERE key=?", (s_menu[0],)); self.conn.commit()
        self.assertNotIn("mod:" + s_menu[0], [t["id"] for t in self.daj()[0]["dlazdice"]])   # vypnutý modul sa neukáže

    def test_02_vonkajsie_aplikacie(self):
        zoznam = [{"nazov": "Wiki", "ikona": "📚", "url": "https://wiki.example.com/"},
                  {"nazov": "Monitor", "port": 3000, "cesta": "/stav"},
                  {"nazov": "Len s modulom", "url": "/x", "modul": "nepridelene"},
                  {"nazov": "Zlá adresa", "url": "javascript:alert(1)"},
                  {"nazov": "Cudzia", "url": "//zly.example.com/"},
                  {"nazov": "Bez adresy"},
                  {"nazov": "Zlý port", "port": "abc"},
                  {"ikona": "x", "url": "/bez-nazvu"},
                  "nie je slovník"]
        d, log = self.daj(zoznam)
        vonk = [t for t in d["dlazdice"] if t["typ"] == "odkaz"]
        self.assertEqual([(t["nazov"], t.get("url"), t.get("port"), t.get("cesta")) for t in vonk],
                         [("Wiki", "https://wiki.example.com/", None, None), ("Monitor", None, 3000, "/stav")])
        self.assertEqual(vonk[1]["ikona"], "🧩")
        self.assertEqual(log.count("preskočené"), 6)                                     # každá neplatná položka je v logu služby
        self.prideleny("core")
        zoznam[2]["modul"] = "core"
        self.assertIn("Len s modulom", [t["nazov"] for t in self.daj(zoznam)[0]["dlazdice"]])

    def test_03_cesta_sluzby_a_uvod(self):
        poslane = []

        class H:
            def _auth_user(self):
                return {"id": U}

            def _send(self, body, ctype, code=200):
                poslane.append((json.loads(body), code))

        self.assertFalse(routes_portal.handle_get(H(), "/api/ine")); self.assertFalse(routes_portal.handle_post(H(), "/api/ine", {}))
        self.assertTrue(routes_portal.handle_get(H(), "/api/portal"))
        self.assertEqual((poslane[-1][1], poslane[-1][0]["uvod"], poslane[-1][0]["ok"]), (200, "", True))      # bez výberu = Portál
        self.assertTrue(routes_portal.handle_post(H(), "/api/portal", {"uvod": "tasks"}))
        self.assertEqual((poslane[-1][1], poslane[-1][0]["uvod"]), (200, "tasks"))
        self.assertEqual(portal.prehlad(self.conn, U)["uvod"], "tasks")
        self.assertEqual(portal.prehlad(self.conn, U + 1)["uvod"], "")                                          # výber je pre každého používateľa zvlášť
        for zle in ("messages", "mod:neexistuje", "https://zly.example.com/"):                                  # nepridelené / neznáme / vonkajšia adresa
            routes_portal.handle_post(H(), "/api/portal", {"uvod": zle})
            self.assertEqual(poslane[-1][1], 400)
        self.assertEqual(portal.prehlad(self.conn, U)["uvod"], "tasks")
        self.prideleny("msg"); routes_portal.handle_post(H(), "/api/portal", {"uvod": "messages"})
        self.conn.execute("DELETE FROM user_modules WHERE user_id=? AND module_key='msg'", (U,)); self.conn.commit()
        self.assertEqual(portal.prehlad(self.conn, U)["uvod"], "")                                              # odobratý modul → späť Portál
        routes_portal.handle_post(H(), "/api/portal", {"uvod": ""})
        self.assertEqual(poslane[-1][0]["uvod"], "")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='portal_uvod'").fetchone()[0], 3)
