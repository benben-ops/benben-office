"""Jazyková vrstva, krok 0 (22. 11. 2026): texty služby, ktoré ukazuje prihlasovacia obrazovka a Portál – chyby prihlásenia, názvy a popisy
dlaždíc (časti jadra, moduly z manifestov), stav na dlaždici Hardvér a systém. Nad SKUTOČNÝM slovníkom src/i18n/en:
v slovenčine je výstup rovnaký ako pred prevodom, v angličtine nechýba žiadny preklad."""
import unittest
from unittest import mock

from tests import helpers
from src import i18n, mods
from src.api import guards
from src.modules import auth, portal, stroj_ukony
from src.store import db


class TPrihlasenieAPortal(unittest.TestCase):
    """Skutočný slovník: texty služby, ktoré ukazuje prihlasovacia obrazovka a Portál, majú preklad; slovenčina je bez zmeny."""
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("i18n_portal")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.addCleanup(i18n.nastav_jazyk, None)
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        self.conn.execute("UPDATE modules SET enabled=1")
        self.conn.execute("INSERT OR REPLACE INTO user_modules(user_id, module_key, granted, granted_at) SELECT 1, key, 1, '' FROM modules")
        self.conn.commit()

    def dlazdice(self):
        with mock.patch.dict(db.LOCAL_DEFAULTS, {"portal.dlazdice": [], "stroj.priecinok": ""}):
            return portal.dlazdice(self.conn, 1)

    def test_01_portal_po_slovensky_ako_doteraz(self):
        d = {t["id"]: t for t in self.dlazdice()}
        self.assertEqual((d["triage"]["nazov"], d["triage"]["popis"]), ("Pošta", "doručená pošta · triedenie · odpovede"))
        self.assertEqual((d["stroj"]["nazov"], d["centrala"]["nazov"], d["settings"]["nazov"]), ("Hardvér a systém", "Centrála", "Nastavenia"))
        for key, man in mods.all_manifests().items():
            if man.get("nav"):
                self.assertEqual(d["mod:" + key]["nazov"], man["nav"].get("label") or man.get("name"))
                self.assertEqual(d["mod:" + key]["popis"], portal._kratko(man.get("description") or ""))
        self.assertEqual((portal.JADRO[0][2], portal.STROJ["nazov"]), ("Pošta", "Hardvér a systém"))     # konštanty ostávajú slovenské (kľúč)

    def test_02_portal_po_anglicky_bez_chybajucich_prekladov(self):
        with i18n.v_jazyku("en"):
            d = self.dlazdice()
            texty = [t[k] for t in d for k in ("nazov", "popis")] + [t["stav"]["text"] for t in d if t.get("stav")]
            self.assertEqual({t["id"]: t["nazov"] for t in d}["triage"], "Mail")
            with self.assertRaises(ValueError) as e:
                portal.nastav_uvod(self.conn, 1, "neexistuje")
            texty.append(str(e.exception))
            texty += [stroj_ukony._veci(n) for n in (1, 3, 7)] + [i18n.Tx(v) for v in stroj_ukony._ss().STAV_TEXT.values()]
        self.assertGreater(len(texty), 25)
        self.assertEqual([t for t in texty if "[" in t or helpers.re.search("[áäčďéíĺľňóôŕšťúýž]", t)], [])
        self.assertEqual(portal.nastav_uvod(self.conn, 1, "triage")["uvod"], "triage")
        self.assertEqual(self.conn.execute("SELECT detail FROM audit_log WHERE action='portal_uvod' ORDER BY id DESC").fetchone()[0],
                         "úvodná stránka po prihlásení")                                      # audit v jazyku inštalácie

    def test_03_chyby_prihlasenia(self):
        sk = [auth.register("x", "bez-zavinaca", "heslo"), auth.register("x", "a@example.test", "kratke"), auth.login("nikto@example.test", "x"),
              auth.invite_lookup(self.conn, "x"), auth.invite_lookup(self.conn, "y" * 30), auth.reset_lookup(self.conn, "x"), auth.reset_lookup(self.conn, "y" * 30)]
        self.assertEqual([r["error"] for r in sk], ["neplatný e-mail", "heslo musí mať aspoň 8 znakov", "nesprávny e-mail alebo heslo", "neplatná pozvánka",
                                                    "pozvánka neexistuje alebo už bola použitá", "neplatný odkaz", "odkaz neexistuje alebo už bol použitý"])
        with i18n.v_jazyku("en"):
            en = [auth.register("x", "bez-zavinaca", "heslo")["error"], auth.login("nikto@example.test", "x")["error"], auth.reset_lookup(self.conn, "y" * 30)["error"],
                  i18n.Tx(guards.GENERIC_LOGIN_ERROR), i18n.Tx(guards.THROTTLE_ERROR), i18n.Tx("Ak e-mail existuje, poslali sme naň odkaz na nastavenie nového hesla.")]
        self.assertEqual([t for t in en if "[" in t or helpers.re.search("[áäčďéíĺľňóôŕšťúýž]", t)], [])
        self.assertEqual(en[0], "invalid email")


if __name__ == "__main__":
    unittest.main()
