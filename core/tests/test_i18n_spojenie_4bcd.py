"""Jazyková vrstva – spojenie behov 4b, 4c, 4d (23. 11. 2026): miesta, kde sa stretli dve oblasti a samostatný beh ich nemohol dokončiť.

  (1) karta osoby v Komunikácii (4d) vypisuje názvy modulov z manifestov (4c): v jazyku požiadavky, v slovenčine nezmenené;
      pokyn pre AI ostáva slovenský;
  (2) mobilná obrazovka Hardvér a systém má tú istú tabuľku názvov skupín ako plná verzia (názov zo služby je identita riadku)."""
import os
import re
import unittest

from tests import helpers
from src import i18n, mods
from src.api import routes_comm
from src.modules import komunikacia

KOREN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TSpojenie4bcd(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("i18n_spojenie_4bcd")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.addCleanup(i18n.nastav_jazyk, None)

    def test_01_karta_osoby_nazvy_modulov_v_jazyku_poziadavky(self):
        mods.sync_registry(self.conn)
        kluc, man = next((k, m) for k, m in sorted(mods.all_manifests().items()) if m.get("name"))
        self.conn.execute("UPDATE modules SET enabled=1 WHERE key=?", (kluc,))
        self.conn.execute("INSERT OR IGNORE INTO users (id, name, email, role) VALUES (2, 'Kolegyňa Skúšobná', 'kolegyna@example.test', 'user')")
        self.conn.execute("INSERT OR REPLACE INTO user_modules (user_id, module_key, granted) VALUES (2, ?, 1)", (kluc,))
        oid = komunikacia.nova_osoba(self.conn, "Kolegyňa Skúšobná", "registrovany", "kontakt", ucet_user_id=2)
        self.conn.commit()
        o = {"id": oid}
        sk = routes_comm.osoba(self.conn, 1, o["id"])["osoba"]
        self.assertIn(kluc, sk["moduly"])
        self.assertEqual(sk["moduly_nazvy"][kluc], man["name"])                      # slovenčina: znenie manifestu ako pred prevodom
        with i18n.v_jazyku("en"):
            en = routes_comm.osoba(self.conn, 1, o["id"])["osoba"]
            ocakavane = i18n.Tx(man["name"])
            pokyn = komunikacia.karta_osoby(self.conn, 1, komunikacia.osoba_get(self.conn, o["id"])).get("text_profilu_pre_ai") or ""
        self.assertEqual(en["moduly_nazvy"][kluc], ocakavane)
        self.assertNotEqual(ocakavane, man["name"])
        self.assertNotIn("[", ocakavane)
        self.assertEqual(sorted(en["moduly_nazvy"]), sorted(sk["moduly_nazvy"]))     # kľúče sa neprekladajú
        self.assertEqual(en["moduly"], sk["moduly"])
        if pokyn:
            self.assertIn(man["name"], pokyn)                                        # pokyn pre AI nesie slovenský názov
            self.assertNotIn(ocakavane, pokyn)

    def test_02_mobil_stroj_ma_tabulku_skupin_plnej_verzie(self):
        def tabulka(cesta):
            with open(os.path.join(KOREN, cesta), encoding="utf-8") as f:
                return sorted(set(re.findall(r"SKUPINA\['([^']+)'\] = Tx\('([^']+)'", f.read())))
        plna, mobil = tabulka("ui/stroj.js"), tabulka("ui/m/m_stroj.js")
        self.assertTrue(plna)
        self.assertEqual(mobil, plna)
        self.assertTrue(all(k == v for k, v in mobil))                               # kľúč = slovenský názov zo služby
        with open(os.path.join(KOREN, "ui/m/m_stroj.js"), encoding="utf-8") as f:
            self.assertIn("SKUPINA[sk] || sk", f.read())


if __name__ == "__main__":
    unittest.main()
