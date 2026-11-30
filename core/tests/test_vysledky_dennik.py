"""Výsledky – Denník automatizácií (27. 11. 2026): riadky dní, obsah dňa po skupinách, oddelenie používateľov a súkromie
(predmet len pri vlastnom maile, text `detail` nikdy), pohľad Systém len správcovi. Dočasná databáza s vymyslenými údajmi."""
import json
import time
import unittest
from datetime import datetime

from tests import helpers
from src.store import db
from src.modules import audit, vysledky as V, vysledky_dennik as D

A, B = 1, 2                       # správca, bežný používateľ
DEN, VCERA = "2026-11-20", "2026-11-19"
TAJNE = "TAJNY-DETAIL@example.test"


def ts(den, hodina=12, minuta=0):
    return int(datetime.strptime(f"{den} {hodina:02d}:{minuta:02d}", "%Y-%m-%d %H:%M").timestamp())


TERAZ = ts(DEN, 18)


class TDennik(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("vysledky_dennik")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin' WHERE id=?", (A,))
        c.execute("INSERT OR IGNORE INTO users(id, email, name, role) VALUES (?, 'b@example.test', 'Bežný', 'user')", (B,))
        helpers.seed_account(c, acc_id="acc-a", user_id=A, email="a@example.test")
        helpers.seed_account(c, acc_id="acc-b", user_id=B, email="b@example.test")
        self.ma = helpers.seed_mail(c, "acc-a", 1, user_id=A, subject="Predmet správcu", ts=ts(DEN, 9))
        self.mb = helpers.seed_mail(c, "acc-b", 2, user_id=B, subject="Predmet bežného", ts=ts(DEN, 9))
        ida = c.execute("SELECT id FROM emails WHERE rowid=?", (self.ma,)).fetchone()[0]
        idb = c.execute("SELECT id FROM emails WHERE rowid=?", (self.mb,)).fetchone()[0]

        def udalost(uid, actor, action, target, den, hod, ok=1):
            c.execute("INSERT INTO audit_log(ts, user_id, actor, action, target, account_id, ok, detail) VALUES (?,?,?,?,?,?,?,?)",
                      (ts(den, hod), uid, actor, action, target, "acc", ok, TAJNE))
        udalost(A, "ui", "archive", ida, DEN, 10)
        udalost(A, "policy", "archive", ida, DEN, 11)
        udalost(A, "policy", "archive", "neexistuje", DEN, 11, ok=0)
        c.execute("UPDATE audit_log SET detail = 'priečinok nenájdený pre ucet@example.test' WHERE ok = 0")
        udalost(B, "ui", "mark_read", idb, DEN, 12)
        udalost(B, "group-auto", "delete", idb, DEN, 13)
        udalost(A, "ui", "delete", ida, VCERA, 10)
        for kluc, nazov in (("auto-a", "Automat A"), ("auto-b", "Automat B"), ("auto-ticho", "Tichý automat")):
            c.execute("INSERT INTO automations(key, nazov, zdroj, zapnuta) VALUES (?, ?, 'mail', 1)", (kluc, nazov))

        def beh(kluc, uid, den, hod, stav, ref=None, vysledok="hotovo", chyba=None, odkaz=None):
            c.execute("INSERT INTO automation_runs(key, user_id, started, status, trigger_ref, vysledok, chyba, odkaz, ms) VALUES (?,?,?,?,?,?,?,?,5)",
                      (kluc, uid, datetime.fromtimestamp(ts(den, hod)).astimezone().isoformat(timespec="seconds"), stav, ref, vysledok, chyba, odkaz))
        beh("auto-a", A, DEN, 8, "ok", ref=f"mail:{self.ma}", odkaz="/cesta/k/suboru")
        beh("auto-a", A, DEN, 9, "error", chyba="spadlo to")
        beh("auto-b", B, DEN, 9, "ok", ref=f"mail:{self.mb}", odkaz="#case/5")
        beh("auto-a", A, VCERA, 9, "ok")
        c.commit()

    def tearDown(self):
        self.conn.close()

    def test_riadky_dni_system(self):
        r = D.dni(self.conn, A, V.SYSTEM, pocet=3, teraz=TERAZ)
        self.assertEqual([x["den"] for x in r["dni"]], [DEN, VCERA, "2026-11-18"])
        self.assertEqual(r["dni"][0], {"den": DEN, "behy": 3, "chyby": 1, "ukony_automat": 3, "ukony_clovek": 2})
        self.assertEqual(r["dni"][1], {"den": VCERA, "behy": 1, "chyby": 0, "ukony_automat": 0, "ukony_clovek": 1})
        bez = {x["nazov"] for x in r["bez_zaznamu"]}                                       # register má aj vlastné záznamy inštalácie
        self.assertIn("Tichý automat", bez)
        self.assertFalse({"Automat A", "Automat B"} & bez)
        self.assertEqual(r["automatizacii"], self.conn.execute("SELECT COUNT(*) FROM automations").fetchone()[0])
        self.assertFalse(r["dalsie"])
        self.assertTrue(D.dni(self.conn, A, V.SYSTEM, pocet=1, teraz=TERAZ)["dalsie"])       # včerajšok ešte čaká
        self.assertEqual(D.dni(self.conn, A, V.SYSTEM, pocet=1, pred=DEN)["dni"][0]["den"], VCERA)   # rolovanie do minulosti

    def test_den_system_skupiny_a_sukromie(self):
        d = D.den(self.conn, A, V.SYSTEM, DEN)
        self.assertEqual({k: d["sucty"][k] for k in ("behy", "chyby", "ukony_automat", "ukony_clovek")},
                         {"behy": 3, "chyby": 1, "ukony_automat": 3, "ukony_clovek": 2})        # sedí s riadkom dňa
        a = next(g for g in d["behy"] if g["kluc"] == "auto-a")
        self.assertEqual(d["behy"][0]["kluc"], "auto-a")                                      # skupina s chybou je prvá
        self.assertEqual((a["nazov"], a["pocty"]["ok"], a["pocty"]["error"]), ("Automat A", 1, 1))
        self.assertEqual([p["text"] for p in a["polozky"]], ["spadlo to", "hotovo"])           # najnovší prvý; pri chybe text chyby
        self.assertEqual(a["polozky"][1]["predmet"], "Predmet správcu")                        # vlastný mail → predmet
        self.assertEqual(a["polozky"][1]["odkaz"], "/cesta/k/suboru")                          # správca v pohľade Systém vidí aj cestu
        b = next(g for g in d["behy"] if g["kluc"] == "auto-b")
        self.assertIsNone(b["polozky"][0]["predmet"])                                          # cudzí mail → bez predmetu
        arch = next(g for g in d["automaty"] if (g["kto"], g["akcia"]) == ("policy", "archive"))
        self.assertEqual((arch["pocet"], arch["chyby"], arch["popis"]), (2, 1, "archivované"))
        self.assertEqual(sorted((p["ok"], p["dovod"]) for p in arch["polozky"]), [(False, "priečinok nenájdený pre …@…"), (True, None)])   # príčina len pri chybe, bez adresy
        cudzi = next(g for g in d["automaty"] if g["kto"] == "group-auto")
        self.assertIsNone(cudzi["polozky"][0]["predmet"])
        self.assertEqual({(g["kto"], g["akcia"]) for g in d["ludia"]}, {("ui", "archive"), ("ui", "mark_read")})
        von = json.dumps(d, ensure_ascii=False)
        self.assertNotIn("Predmet bežného", von)
        self.assertNotIn(TAJNE, von)                                                           # text detail nejde von nikdy

    def test_pohlad_moje_len_vlastne(self):
        d = D.den(self.conn, B, V.MOJE, DEN)
        self.assertEqual([g["kluc"] for g in d["behy"]], ["auto-b"])
        self.assertEqual(d["behy"][0]["polozky"][0]["predmet"], "Predmet bežného")
        self.assertEqual(d["behy"][0]["polozky"][0]["odkaz"], "#case/5")
        self.assertEqual(d["sucty"]["ukony_clovek"], 1)
        self.assertNotIn("Predmet správcu", json.dumps(d, ensure_ascii=False))
        r = D.dni(self.conn, B, V.MOJE, pocet=2, teraz=TERAZ)
        self.assertEqual(r["dni"][0]["behy"], 1)
        self.assertNotIn("bez_zaznamu", r)
        da = D.den(self.conn, A, V.MOJE, DEN)                                                  # cesta k súboru len v pohľade Systém
        self.assertIsNone(next(g for g in da["behy"] if g["kluc"] == "auto-a")["polozky"][1]["odkaz"])

    def test_system_len_spravca_a_zly_vstup(self):
        with self.assertRaises(V.BezOpravnenia):
            D.dni(self.conn, B, V.SYSTEM)
        with self.assertRaises(V.BezOpravnenia):
            D.den(self.conn, B, V.SYSTEM, DEN)
        for zle in (lambda: D.den(self.conn, A, V.MOJE, "20-11-2026"), lambda: D.dni(self.conn, A, "cudzi"), lambda: D.dni(self.conn, 0, V.MOJE)):
            with self.assertRaises(ValueError):
                zle()

    def test_strop_poloziek(self):
        for i in range(D.MAX_POLOZIEK + 7):
            self.conn.execute("INSERT INTO audit_log(ts, user_id, actor, action, target, account_id, ok, detail) VALUES (?,?,?,?,?,?,1,'')",
                              (ts(DEN, 14) + i, A, "ui", "mark_read", "x", "acc"))
        self.conn.commit()
        g = next(g for g in D.den(self.conn, A, V.MOJE, DEN)["ludia"] if g["akcia"] == "mark_read")
        self.assertEqual((g["pocet"], len(g["polozky"]), g["dalsie"]), (D.MAX_POLOZIEK + 7, D.MAX_POLOZIEK, 7))


if __name__ == "__main__":
    unittest.main()
