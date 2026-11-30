"""Krok 4 štandardu pripájania modulov (26. 11. 2026) – vstavaný modul `hlas`, akcia `vstup`: hlasová služba je za bránou kancelárie
a prihlasuje sa reláciou kancelárie. Vstup nečíta žiadny súbor služby, prehliadaču neposiela žiadny kľúč a vedie na port brány
(nastavenie modulu `bona_port`, predvolene 8451); starý uložený `port` (8450 = priamy vstup na službu) sa už nepoužíva.
Bez siete, dočasná databáza (tests/_tmp), skúšobné mená hostiteľa len .test."""
import json
import os
import unittest

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from src.mods.hlas import manifest as hlas   # noqa: E402


class THlasVstupKrok4(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("hlas_vstup_krok4")
        self.conn = helpers.init_db_isolated()

    def tearDown(self):
        self.conn.close()

    def vstup(self, **payload):
        return hlas.handle("vstup", payload, {"conn": self.conn})

    def uloz_config(self, cfg):
        self.conn.execute("UPDATE modules SET config=? WHERE key='hlas'", (json.dumps(cfg),))
        self.conn.commit()

    def test_vstup_bez_kluca_na_port_Osoba_5e208(self):
        r = self.vstup(host="office.test")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["url"], "https://office.test:8451/#z=portal")
        self.assertEqual(r["port"], 8451)
        self.assertNotIn("#t=", r["url"])

    def test_vstup_karta(self):
        self.assertEqual(self.vstup(host="office.test", tab="nastavenia")["url"], "https://office.test:8451/#z=portal&tab=nastavenia")
        self.assertEqual(self.vstup(host="office.test", tab="zla")["url"], "https://office.test:8451/#z=portal")

    def test_stare_nastavenie_modulu_neplati(self):
        # uložené nastavenie modulu z doby pred krokom 4 (priamy port služby + cesta k súboru so starým kľúčom) – súbor sa nečíta
        self.uloz_config({"server_json": "/neexistuje/hlas/config/server.json", "port": 8450, "host_map": {}})
        r = self.vstup(host="office.test")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["url"], "https://office.test:8451/#z=portal")

    def test_bona_port_z_nastavenia_a_host_map(self):
        self.uloz_config({"bona_port": 18451, "host_map": {"stroj.test": "192.0.2.5"}})
        self.assertEqual(self.vstup(host="stroj.test")["url"], "https://192.0.2.5:18451/#z=portal")
        self.assertEqual(hlas.handle("stav", {}, {"conn": self.conn}), {"ok": True, "port": 18451})

    def test_neplatny_host(self):
        for h in ("", "zly host", "a/b", "x" * 200):
            self.assertFalse(self.vstup(host=h)["ok"], h)

    def test_manifest_necita_subory_sluzby(self):
        with open(hlas.__file__, encoding="utf-8") as f:
            kod = f.read()
        self.assertNotIn("open(", kod)
        self.assertNotIn("server_json", hlas.MANIFEST["default_config"])


if __name__ == "__main__":
    unittest.main()
