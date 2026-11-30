"""Komunikácia v2 – krok 12a (16. 11. 2026, plans/plan-komunikacia-v2-krok12a-2026-11-16.md S4): šablóny oprávnení osoby.
Náhľad nič nezapíše; použitie zapíše presne rozdiely z náhľadu; nástroj nad stropom správcu sa nezapne; neznáma šablóna / osoba = chyba;
audit; osoba správcu sa šablónou zmeniť nedá; režim AUTO a bežný používateľ šablónu použiť nesmú; šablóna sa nikdy nepoužije sama.
Dočasná DB tests/_tmp/sablony.db, audit do tests/_tmp/actions.log; žiadna sieť, žiadny motor AI. PII: len example.test a vymyslené čísla."""
import unittest

from tests import helpers
from src.modules import komunikacia as km, komunikacia_migracia as mig, prilohy_typy, sablony_opravneni as sab
from src.ai import orchestrator as orch, orchestrator_v6 as v6

U, H, T = 1, 3, 5
TABULKY = ("osoby", "osoba_opravnenia", "osoba_prilohy", "settings", "audit_log", "osoba_kanaly")


class TSablonyOpravneni(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("sablony")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@example.test', name='Správca' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Účtovníčka Testová", "uct@example.test", "x"))
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (T, "Bežný", "bezny@example.test", "x"))
        c.execute("UPDATE modules SET enabled=1")
        c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (H, "msg"))
        c.commit()
        mig.run(c, U); c.commit()
        self.spravca = km.osoba_by_ucet(c, U)["id"]
        self.ucet = km.osoba_by_ucet(c, H)["id"]
        profil = c.execute("SELECT id FROM charaktery ORDER BY id LIMIT 1").fetchone()[0]
        self.bez = km.zaloz_osobu(c, U, "Nová Osoba", "tg", "7000022", profil, "test")["id"]
        c.commit()

    def tearDown(self):
        self.conn.close()

    def _stav(self):
        return {t: [tuple(r) for r in self.conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3")] for t in TABULKY}

    def _act(self, args, actor="chat", uid=U):
        r = v6.run_action(self.conn, uid, "osoba_sablona_pouzi", args, actor=actor)
        if not r.get("ok"):
            return r
        return helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor)

    def _audit(self, action):
        return [dict(r) for r in self.conn.execute("SELECT actor, target, detail FROM audit_log WHERE action=? ORDER BY id", (action,))]

    def test_01_zoznam_a_tvar_sablon(self):
        z = {s["id"]: s for s in sab.zoznam()}
        self.assertEqual(sorted(z), ["ucastnik_skolenia", "uctovnik", "zakaznik", "ziak"])
        for s in z.values():   # šablóna nenesie Auto, model, profil, kanály, meno ani limit za deň
            self.assertEqual(sorted(s), ["id", "nastroje", "nazov", "opravnenia", "polia", "popis", "prilohy", "stupen"])
            self.assertFalse(set(s["polia"]) - {"limit_hod", "oneskorenie_s", "kontext_n", "ciel"})
            self.assertEqual(sorted(s["opravnenia"]), sorted(km.OPRAVNENIA_BOOL))
        self.assertEqual(z["ziak"]["polia"]["ciel"], "zadaný v šablóne")                       # text cieľa sa v zozname nevypisuje
        zk = z["zakaznik"]                                                                     # najprísnejšia: nič navyše
        self.assertEqual((zk["stupen"], zk["opravnenia"]["media_prijem"], zk["opravnenia"]["media_odoslanie"], zk["opravnenia"]["memo"]), (1, 0, 0, 0))
        self.assertFalse(any(zk["nastroje"].values()) or any(v for sm in zk["prilohy"].values() for v in sm.values()))
        r = v6.run_action(self.conn, U, "osoba_sablony_list", {}, actor="chat")
        self.assertEqual([s["id"] for s in r["result"]["sablony"]], list(sab.SABLONY))
        self.assertEqual(v6.run_action(self.conn, T, "osoba_sablony_list", {}, actor="chat")["result"], {"error": "len admin"})

    def test_02_nahlad_nic_nezapise(self):
        pred = self._stav()
        for sid in sab.SABLONY:
            for oid in (self.ucet, self.bez):
                n = sab.nahlad(self.conn, oid, sid)
                self.assertTrue(all(r["text"] == f"{r['nazov']}: {r['teraz']} → {r['po']}" for r in n["rozdiely"]))
        r = v6.run_action(self.conn, U, "osoba_sablona_nahlad", {"osoba_id": self.bez, "sablona": "ziak"}, actor="chat")
        self.assertTrue(r["ok"], r); self.assertTrue(r["result"]["rozdiely"])
        v6.run_action(self.conn, U, "osoba_sablona_pouzi", {"osoba_id": self.bez, "sablona": "ziak"}, actor="chat")   # len návrh, bez potvrdenia
        self.conn.commit()
        self.conn.execute("DELETE FROM chat_proposals")
        self.assertEqual(self._stav(), pred)                                                   # ani náhľad, ani nepotvrdený návrh nič nezmenia
        self.assertEqual(v6.run_action(self.conn, T, "osoba_sablona_nahlad", {"osoba_id": self.bez, "sablona": "ziak"}, actor="chat")["result"], {"error": "len admin"})

    def test_03_pouzitie_zapise_presne_rozdiely(self):
        n = sab.nahlad(self.conn, self.bez, "ziak")
        kluce = {(r["cast"], r["kluc"]) for r in n["rozdiely"]}
        self.assertEqual(kluce, {("osoba", "oneskorenie_s"), ("osoba", "kontext_n"), ("osoba", "ciel"), ("opravnenie", "odoslanie"),
                                 ("opravnenie", "memo"), ("opravnenie", "digest")})
        navrh = v6.run_action(self.conn, U, "osoba_sablona_pouzi", {"osoba_id": self.bez, "sablona": "ziak"}, actor="chat")
        for r in n["rozdiely"]:                                                                # návrh vypíše rozdiely
            self.assertIn(r["text"], navrh["proposal"]["label"])
        c = helpers.potvrd_ako_clovek(U, navrh["proposal"]["token"], actor="chat")
        self.assertTrue(c["ok"], c); self.conn.commit()
        self.assertEqual((c["result"]["result"]["zmenene"], c["result"]["result"]["rozdiely"]), (len(n["rozdiely"]), [r["text"] for r in n["rozdiely"]]))
        o = km.osoba_get(self.conn, self.bez)
        self.assertEqual((o["oneskorenie_s"], o["kontext_n"], o["ciel"], o["limit_hod"], o["stupen"]), (0, 30, sab.SABLONY["ziak"]["polia"]["ciel"], None, None))
        self.assertEqual((o["auto"], o["model"], o["limit_den"]), (0, None, None))             # Auto, model a limit za deň šablóna nemení
        op = km.opravnenia(self.conn, o)
        self.assertEqual({k: op[k] for k in km.OPRAVNENIA_BOOL}, sab.SABLONY["ziak"]["opravnenia"])
        self.assertEqual(sab.nahlad(self.conn, self.bez, "ziak")["rozdiely"], [])              # po použití nie je čo meniť
        a = self._audit("osoba_sablona")
        self.assertEqual(len(a), 1)
        self.assertEqual((a[0]["actor"], a[0]["target"]), ("chat", self.bez))
        self.assertIn("šablóna Žiak, zmenených polí 6", a[0]["detail"]); self.assertNotIn("učivo", a[0]["detail"])
        self.assertNotIn("učivo", " ".join(x["detail"] for x in self._audit("osoba_set")))     # text cieľa do histórie nejde
        self.assertEqual(len(self._audit("osoba_opravnenie_set")), 3)
        self.assertIn("osoba_sablona", [z["action"] for z in km.zmeny_osoby(self.conn, U, self.bez)])
        pred = self._stav()                                                                    # druhé použitie: bez zmien a bez auditu
        c = self._act({"osoba_id": self.bez, "sablona": "ziak"}); self.conn.commit()
        self.assertEqual((c["ok"], c["result"]["result"]["zmenene"]), (True, 0))
        self.assertEqual(self._stav(), pred)

    def test_04_zakaznik_vypne_prilohy_a_ucet_bez_uctu_ma_stupen_1(self):
        self.assertTrue(self._act({"osoba_id": self.ucet, "sablona": "uctovnik"})["ok"]); self.conn.commit()
        o = km.osoba_get(self.conn, self.ucet)
        self.assertEqual((o["stupen"], km.opravnenia(self.conn, o)["media_odoslanie"]), (3, 1))
        self.assertTrue(self._act({"osoba_id": self.ucet, "sablona": "zakaznik"})["ok"]); self.conn.commit()
        o = km.osoba_get(self.conn, self.ucet)
        self.assertEqual(o["stupen"], 1)
        pov = prilohy_typy.povolenia(self.conn, self.ucet)
        self.assertFalse(any(v["povolene"] for sm in pov.values() for v in sm.values()))
        self.assertEqual(pov["von"]["obrazok"]["max_mb"], prilohy_typy.MAX_MB_VON)             # najväčšia veľkosť sa nemení
        self.assertFalse(any(km.strop_nastrojov(self.conn, H).values()))
        n = sab.nahlad(self.conn, self.bez, "uctovnik")                                        # osoba bez účtu: stupeň ostáva 1, nástroje sa nenastavujú
        self.assertNotIn(("osoba", "stupen"), {(r["cast"], r["kluc"]) for r in n["rozdiely"]})
        self.assertFalse([r for r in n["rozdiely"] if r["cast"] == "nastroj"])
        self.assertEqual(len(n["poznamky"]), 2)
        self.assertTrue(self._act({"osoba_id": self.bez, "sablona": "uctovnik"})["ok"]); self.conn.commit()
        self.assertEqual(km.stupen_osoby(self.conn, km.osoba_get(self.conn, self.bez)), 1)

    def test_05_nastroj_nad_stropom_sa_nezapne(self):
        km.nastav_strop(self.conn, U, self.ucet, "read", False, "test")                        # správca čítanie príloh zakázal
        km.nastav_strop(self.conn, U, self.ucet, "websearch", True, "test"); self.conn.commit()   # a hľadanie na webe povolil
        n = sab.nahlad(self.conn, self.ucet, "uctovnik")
        nastroje = [r for r in n["rozdiely"] if r["cast"] == "nastroj"]
        self.assertEqual([(r["kluc"], r["po"]) for r in nastroje], [("websearch", "vypnuté")])   # šablóna strop len znižuje
        self.assertTrue(any("Čítať prílohy správy" in p and "nezvyšuje" in p for p in n["poznamky"]))
        self.assertTrue(self._act({"osoba_id": self.ucet, "sablona": "uctovnik"})["ok"]); self.conn.commit()
        strop = km.strop_nastrojov(self.conn, H)
        self.assertEqual((strop["read"], strop["websearch"]), (0, 0))                          # read ostal vypnutý – nad stropom sa nezapol

    def test_06_chyby_spravca_auto_a_bezny_pouzivatel(self):
        with self.assertRaises(ValueError):
            sab.nahlad(self.conn, self.bez, "neexistuje")
        with self.assertRaises(ValueError):
            sab.nahlad(self.conn, "o-nie-je", "ziak")
        with self.assertRaises(ValueError):
            sab.pouzi(self.conn, U, self.spravca, "zakaznik", "test")
        self.assertFalse(v6.run_action(self.conn, U, "osoba_sablona_nahlad", {"osoba_id": self.bez, "sablona": "neexistuje"}, actor="chat")["ok"])
        self.assertFalse(self._act({"osoba_id": self.bez, "sablona": "neexistuje"})["ok"])
        self.assertEqual(self._act({"osoba_id": "o-nie-je", "sablona": "ziak"})["error"], "osoba neexistuje")
        pred = self._stav()
        r = self._act({"osoba_id": self.spravca, "sablona": "zakaznik"})
        self.assertFalse(r["ok"]); self.assertIn("správcu", r["error"])
        self.assertIn("správcu", v6.run_action(self.conn, U, "osoba_sablona_nahlad", {"osoba_id": self.spravca, "sablona": "zakaznik"}, actor="chat")["error"])
        self.assertEqual(self._act({"osoba_id": self.bez, "sablona": "ziak"}, uid=T)["error"], "len admin")
        r = self._act({"osoba_id": self.bez, "sablona": "ziak"}, actor="claude-auto")
        self.assertFalse(r["ok"]); self.assertIn("AUTO", r["error"])
        self.conn.commit()
        self.conn.execute("DELETE FROM chat_proposals")
        self.assertEqual(self._stav(), pred)
        self.assertEqual(self._audit("osoba_sablona"), [])

    def test_07_sablona_sa_nepouzije_sama_pri_zalozeni(self):
        profil = self.conn.execute("SELECT id FROM charaktery ORDER BY id LIMIT 1").fetchone()[0]
        oid = km.zaloz_osobu(self.conn, U, "Ďalšia Osoba", "email", "dalsia@example.test", profil, "test")["id"]; self.conn.commit()
        o = km.osoba_get(self.conn, oid)
        self.assertEqual((o["ciel"], o["kontext_n"], o["oneskorenie_s"]), (None, None, None))
        self.assertEqual(self._audit("osoba_sablona"), [])


if __name__ == "__main__":
    unittest.main()
