"""K0 modul KOMUNIKÁCIA (12. 11. 2026, plans/plan-modul-komunikacia-v2 §5 K0): schéma + seed 24 profilov (idempotentné), migrácia
users/cases.auto/case_parties/accounts → osoby (Lidka = 1 osoba s 2 e-mailmi, Damius = ziak s tg, neregistrovaný z tg účastníka,
Prokop → monk), opakovaná migrácia bez duplikátov, firewall AUTO/INTERNE cez osoby, prepínač prípadu ↔ osoby.auto, osoba_karta,
spamer bez odoslania. Dočasná DB tests/_tmp/k0.db, žiadna sieť, žiadny claude. PII: len adresy zo zadania K0 + example.test; chat_id fiktívne."""
import json
import unittest

from tests import helpers
from src.store import db, db_schema_komunikacia as sk
from src.modules import audit, case_auto, case_context, comm_firewall as fw, komunikacia as km, komunikacia_migracia as mig
from src.ai import orchestrator_v6 as v6

U, H, L = 1, 3, 4
HELKA, LIDKA1, LIDKA2 = "user_090a0@gmail.com", "user_660bd@example-trade.example", "user_670c0@example-trade.example"
TG_DAMIUS, TG_LIDKA, TG_NEZNAMY, TG_PROKOP = 7000001, 7000002, 123456, 555
ACC_MAIL = "me@example.test"


class TKomunikaciaK0(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("k0")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Aneta Čabrová", HELKA, "x"))
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (L, "Lidka Novotová", LIDKA2, "x"))
        for uid, mods in ((U, ("ekonomika", "msg", "webshop", "nakupy")), (H, ("ekonomika", "msg", "v5")), (L, ("ekonomika", "msg", "v5"))):
            for m in mods:
                c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, m))
        c.execute("INSERT OR IGNORE INTO modules(key, name, description, enabled, config, version, created_at, updated_at) VALUES ('v5','Email-Cal-Tasks V6','',1,'{}','1','','')")
        c.execute("UPDATE modules SET enabled=1")   # v3.1: prístup = user_modules ∩ modules.enabled (ako auth.has_module)
        helpers.seed_account(c, acc_id="acc-k0", user_id=U, email=ACC_MAIL)
        db.set_settings(c, {"notify.telegram_chat_id": "1", "cases.auto": f"{HELKA},damius,{LIDKA1}",
                            "cases.auto_daily_limit.damius": "150", "cases.model.damius": "opus", "cases.model." + HELKA: "opus"}, U)
        db.upsert_case(c, "damius", {"kind": "domain", "title": "Damius"}, U)
        case_context.set_party(c, U, "damius", "Damius", addresses=[f"tg:{TG_DAMIUS}"], role="žiak", actor="test")
        case_context.set_party(c, U, LIDKA2, "Lidka Novotová", addresses=[LIDKA2, f"tg:{TG_LIDKA}"], role="predajňa", actor="test")
        case_context.set_party(c, U, "neznamy@example.test", "Neznámy", addresses=["neznamy@example.test", f"tg:{TG_NEZNAMY}"], actor="test")
        case_context.set_party(c, U, "prokop@example.test", "Prokop Test", addresses=[f"tg:{TG_PROKOP}"], actor="test")
        c.commit()

    def tearDown(self):
        self.conn.close()

    # ── schéma + seed ──
    def test_schema_seed_idempotent(self):
        c = self.conn
        tabs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"osoby", "osoba_kanaly", "osoba_opravnenia", "rola_pristup", "charaktery"} <= tabs)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM charaktery").fetchone()[0], 31)   # 24 + 6 z mosta (krok 6)
        r = sk.ensure(c)
        self.assertEqual((r["charaktery"], r["chybaju_subory"]), (0, []))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM charaktery").fetchone()[0], 31)   # 24 + 6 z mosta (krok 6)
        self.assertEqual({r[0] for r in c.execute("SELECT id FROM charaktery WHERE odoslanie_zakazane=1")}, {"spamer", "atacker"})
        self.assertEqual(c.execute("SELECT COUNT(*) FROM charaktery WHERE pre_stav='neregistrovany'").fetchone()[0], 17)
        for cid in ("monk", "ziak-9", "asistent", "menu", "pravnik", "ekonom", "kouc", "spamer", "iny-kontakt"):
            self.assertTrue(km.charakter_get(c, cid)["text"].strip(), cid)
        self.assertEqual(sk.ROLA_CHARAKTER, {"ziak": "ziak-9", "admin": "asistent", "interny": "asistent", "zakaznik": "asistent", "partner": "asistent",
                                            "kontakt": "asistent", "uctovnik": "ekonom", "neregistrovany": "iny-kontakt"})
        self.assertEqual(r["rola_pristup"], 0)

    def test_stary_zapis_roly_zastaveny(self):
        """23. 11. 2026: štart služby ani migrácia do rola_pristup nič nezapíšu; nová osoba má osoby.rola prázdne; tabuľka aj stĺpec ostávajú."""
        c = self.conn
        sk.ensure(c); sk.ensure(c); c.commit()                                                # dvojitý štart služby
        self.assertEqual(c.execute("SELECT COUNT(*) FROM rola_pristup").fetchone()[0], 0)
        self.assertIn("rola", {x[1] for x in c.execute("PRAGMA table_info(osoby)")})          # stĺpec v schéme ostáva
        for stav, rola, ucet in (("neregistrovany", "neregistrovany", None), ("registrovany", "admin", H), ("registrovany", "hocico", None)):
            oid = km.nova_osoba(c, "Nová", stav, rola, ucet_user_id=ucet)                     # parameter rola sa ignoruje (ani sa nekontroluje)
            self.assertEqual(km.osoba_get(c, oid)["rola"], "")
        with self.assertRaises(ValueError):
            km.uprav_osobu(c, oid, rola="admin")                                              # rola už nie je meniteľné pole
        self.assertEqual(km.osoba_get(c, oid)["rola"], "")
        self.assertFalse(hasattr(km, "pristup") or hasattr(km, "is_interne") or hasattr(sk, "seed_rola_pristup") or hasattr(mig, "_rola_pristup"))
        c.execute("DELETE FROM osoba_opravnenia"); c.execute("DELETE FROM osoba_kanaly"); c.execute("DELETE FROM osoby"); c.commit()
        r = self._mig()                                                                       # migrácia prázdnej DB (prvý štart)
        self.assertEqual(r["osoby_nove"], 6); self.assertNotIn("rola_pristup_nove", r)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM rola_pristup").fetchone()[0], 0)
        self.assertEqual({x[0] for x in c.execute("SELECT rola FROM osoby")}, {""})

    # ── migrácia ──
    def _mig(self):
        return mig.run(self.conn, U)

    def test_migracia_vzorove_data(self):
        c, r = self.conn, self._mig()
        self.assertEqual(r["osoby_spolu"], 6, r)   # Bono, Helka, Lidka (users) + Damius (cases.auto) + Neznámy + Prokop (tg účastníci)
        self.assertEqual(r["osoby_nove"], 6); self.assertEqual(r.get("konflikty"), None); self.assertEqual(r.get("chyby"), None)
        bono = km.osoba_by_ucet(c, U)
        self.assertEqual((bono["stav"], bono["rola"], bono["auto"]), ("registrovany", "", 0))
        self.assertEqual({(k["kanal"], k["hodnota"], k["zdroj"]) for k in km.kanaly(c, bono["id"])},
                         {("email", "ja@firma.test", "ucet"), ("email", ACC_MAIL, "ucet"), ("tg", "1", "ucet")})
        self.assertEqual(r["admin_tg"], 1)
        helka = km.osoba_by_kanal(c, "email", HELKA)
        self.assertEqual((helka["id"], helka["stav"], helka["rola"], helka["auto"], helka["model"], helka["limit_den"]), (f"u{H}", "registrovany", "", 1, "opus", None))
        self.assertEqual(r["roly_spresnene"], 0)                                              # rola sa už nezapisuje ani nespresňuje
        lidka = km.osoba_by_kanal(c, "email", LIDKA1)
        self.assertEqual(lidka["id"], f"u{L}"); self.assertEqual(lidka["rola"], ""); self.assertEqual(lidka["auto"], 1)
        self.assertEqual(km.osoba_by_kanal(c, "email", LIDKA2)["id"], lidka["id"])          # JEDNA osoba, 2 e-maily
        self.assertEqual(km.osoba_by_kanal(c, "tg", TG_LIDKA)["id"], lidka["id"])
        self.assertEqual(len(km.kanaly(c, lidka["id"])), 3)
        damius = km.osoba_by_kanal(c, "tg", TG_DAMIUS)
        self.assertEqual((damius["meno"], damius["stav"], damius["rola"], damius["auto"], damius["charakter"], damius["limit_den"], damius["model"], damius["ucet_user_id"]),
                         ("Damius", "registrovany", "", 1, "ziak-9", 150, "opus", None))
        nez = km.osoba_by_kanal(c, "tg", TG_NEZNAMY)
        self.assertEqual((nez["meno"], nez["stav"], nez["rola"], nez["auto"], nez["charakter"]), ("Neznámy", "neregistrovany", "", 0, "iny-kontakt"))
        self.assertEqual((bono["charakter"], helka["charakter"], lidka["charakter"]), ("asistent", "ekonom", "asistent"))   # v3.1: profil zapísaný na osobe
        self.assertEqual(km.opravnenia(c, nez)["odoslanie"], 0)
        self.assertIsNone(km.osoba_by_kanal(c, "email", "neznamy@example.test"))   # e-mail neznámeho účastníka sa nemigruje (len tg)
        prokop = km.osoba_by_kanal(c, "tg", TG_PROKOP)
        self.assertEqual((prokop["stav"], prokop["charakter"]), ("neregistrovany", "monk"))
        self.assertEqual(r["auto_osoby"], 3)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM osoba_opravnenia").fetchone()[0], 6)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM rola_pristup").fetchone()[0], 0)    # stará matica sa už nenapĺňa
        self.assertEqual(c.execute("SELECT COUNT(*) FROM audit_log WHERE action=?", (mig.ACTION,)).fetchone()[0], 1)
        self.assertEqual(case_auto.list_auto(c, U), [HELKA, "damius", LIDKA1])   # kompatibilná vrstva ostáva

    def test_migracia_opakovana_bez_duplikatov(self):
        r1 = self._mig(); r2 = self._mig()
        self.assertEqual((r2["osoby_nove"], r2.get("kanaly_nove", 0), r2.get("auto_zapnute", 0), r2.get("roly_spresnene", 0)), (0, 0, 0, 0))
        self.assertEqual((r1["osoby_spolu"], r1["kanaly_spolu"]), (r2["osoby_spolu"], r2["kanaly_spolu"]))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM osoba_kanaly").fetchone()[0], 10)   # Bono 3, Helka 1, Lidka 3, Damius 1, Neznámy 1, Prokop 1
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM osoby").fetchone()[0], 6)
        km.uprav_osobu(self.conn, f"u{H}", poznamka="ručne", auto=0); self.conn.commit()   # ručná zmena admina sa migráciou neprepíše (okrem auto z cases.auto)
        r3 = self._mig()
        self.assertEqual(km.osoba_get(self.conn, f"u{H}")["poznamka"], "ručne"); self.assertEqual(r3["auto_zapnute"], 1)

    def test_migracia_dry_run_rollback(self):
        r = mig.run(self.conn, U, dry_run=True)
        self.assertEqual(r["osoby_spolu"], 6); self.assertTrue(r["dry_run"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM osoby").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action=?", (mig.ACTION,)).fetchone()[0], 0)
        self.assertTrue(all("…" in k or k.startswith("email:") for o in r["prehlad"] for k in o["kanaly"]))   # tg chat_id maskované

    # ── firewall cez osoby ──
    def test_firewall_auto_a_interne_cez_osoby(self):
        c = self.conn
        oid = km.nova_osoba(c, "Zákazník", "registrovany", "zakaznik", auto=1, zdroj="rucne")
        km.pridaj_kanal(c, oid, "email", "zakaznik@example.test", primarny=1)
        km.pridaj_kanal(c, oid, "tg", 999)
        kol = km.nova_osoba(c, "Kolega", "registrovany", "interny", zdroj="rucne")
        km.pridaj_kanal(c, kol, "email", "kolega@example.test")
        c.commit()
        self.assertEqual(case_auto.list_auto(c, U), [HELKA, "damius", LIDKA1])   # zákazník NIE je v cases.auto
        r = fw.check(c, "claude-auto", "email", "zakaznik@example.test")
        self.assertTrue(r["allowed"], r); self.assertEqual(r["group"], "AUTO"); self.assertEqual(r["case_id"], "zakaznik@example.test")
        self.assertEqual(r["cc_add"], ["user_c5fea@gmail.com"])
        r = fw.check(c, "claude-auto", "tg", 999)
        self.assertTrue(r["allowed"], r); self.assertEqual((r["group"], r["case_id"]), ("AUTO", "tg:999"))
        self.assertTrue(case_auto.is_auto(c, "tg:999", U)); self.assertTrue(case_auto.check(c, "zakaznik@example.test", U)["allowed"])
        km.uprav_osobu(c, oid, limit_den=2); c.commit()
        for i in range(2):
            audit.log(c, U, case_auto.ACTOR, "msg_send", "zakaznik@example.test", None, ok=True, detail=f"{i}")
        c.commit()
        self.assertEqual(case_auto.daily_limit(c, U, "zakaznik@example.test"), 2); self.assertTrue(case_auto.has_own_limit(c, "zakaznik@example.test", U))
        r = fw.check(c, "claude-auto", "email", "zakaznik@example.test")
        self.assertFalse(r["allowed"]); self.assertIn("limit 2", r["reason"])
        km.uprav_osobu(c, oid, auto=0); c.commit()
        r = fw.check(c, "claude-auto", "email", "zakaznik@example.test")
        self.assertFalse(r["allowed"]); self.assertIn("žiadnej povolenej skupine", r["reason"])
        r = fw.check(c, "claude", "email", "kolega@example.test")   # v3.1: rola osoby (interny) už do INTERNE nikoho nepridáva
        self.assertFalse(r["allowed"]); self.assertIn("vypnuté odoslanie", r["reason"])   # osoba bez účtu a bez Auto = odoslanie 0
        self.assertTrue(fw.check(c, "claude", "email", ACC_MAIL)["allowed"])   # vlastný účet ostáva INTERNE
        self.assertFalse(fw.check(c, "claude", "email", "nikto@example.test")["allowed"])

    def test_prepinac_pripadu_synchronizuje_osobu(self):
        c = self.conn; self._mig()
        case_auto.set_auto(c, U, HELKA, False, actor="test"); c.commit()
        self.assertEqual(km.osoba_get(c, f"u{H}")["auto"], 0); self.assertFalse(case_auto.is_auto(c, HELKA, U))
        case_auto.set_auto(c, U, HELKA, True, actor="test"); c.commit()
        self.assertEqual(km.osoba_get(c, f"u{H}")["auto"], 1)
        self.assertEqual(case_auto.daily_limit(c, U, "damius"), 150)
        km.uprav_osobu(c, km.osoba_by_kanal(c, "tg", TG_DAMIUS)["id"], limit_den=20); c.commit()
        self.assertEqual(case_auto.daily_limit(c, U, "damius"), 20)   # osoba má prednosť pred cases.auto_daily_limit

    # ── karta osoby ──
    def test_osoba_karta(self):
        c = self.conn; self._mig()
        r = v6.run_action(c, U, "osoba_karta", {"kanal": "email", "hodnota": HELKA}, actor="claude")
        self.assertTrue(r["ok"], r); k = r["result"]
        self.assertEqual((k["stav"], k["rola"], k["auto"], k["charakter"]["id"], k["limit_den"], k["dnes"], k["model"]), ("registrovany", "", 1, "ekonom", 40, 0, "opus"))
        self.assertIn("ekonóm", k["charakter"]["text"].lower()); self.assertEqual(sorted(k["moduly"]), ["ekonomika", "msg", "v5"])   # v3.1: moduly pridelené účtu
        self.assertEqual(k["opravnenia"]["odoslanie"], 1); self.assertEqual(k["pripady"], [HELKA]); self.assertEqual(k["kanaly"][0]["hodnota"], HELKA)
        d = v6.run_action(c, U, "osoba_karta", {"kanal": "tg", "hodnota": str(TG_DAMIUS)}, actor="claude")["result"]
        self.assertEqual((d["rola"], d["charakter"]["id"], d["limit_den"], d["moduly"], d["pripady"]), ("", "ziak-9", 150, [], ["damius"]))
        self.assertEqual(d["stav"], "neregistrovany")   # v3.1: stav odvodený z účtu (Damius účet nemá)
        audit.log(c, U, case_auto.ACTOR, "tg_send", "damius", None, ok=True, detail="x"); c.commit()
        self.assertEqual(km.karta(c, U, "tg", TG_DAMIUS)["dnes"], 1)
        n = v6.run_action(c, U, "osoba_karta", {"kanal": "email", "hodnota": "nikto@example.test"}, actor="claude")
        self.assertTrue(n["ok"]); self.assertEqual(n["result"], {"stav": "neznamy", "kanal": "email", "hodnota": "nikto@example.test"})
        self.assertEqual(km.karta(c, U, "tg", "abc")["stav"], "neznamy")
        self.assertFalse(v6.run_action(c, U, "osoba_karta", {"kanal": "email"}, actor="claude")["ok"])
        nez = km.karta(c, U, "tg", TG_NEZNAMY)
        self.assertEqual((nez["stav"], nez["rola"], nez["charakter"]["id"], nez["moduly"], nez["opravnenia"]["odoslanie"]), ("neregistrovany", "", "iny-kontakt", [], 0))
        self.assertIn("osoba_karta", json.dumps(v6.registry(), ensure_ascii=False))

    def test_spamer_bez_odoslania(self):
        c = self.conn
        oid = km.nova_osoba(c, "Spam", "neregistrovany", "neregistrovany", auto=1, charakter="spamer", zdroj="rucne")
        km.pridaj_kanal(c, oid, "email", "spam@example.test"); c.commit()
        k = km.karta(c, U, "email", "spam@example.test")
        self.assertEqual((k["charakter"]["odoslanie_zakazane"], k["opravnenia"]["odoslanie"], k["opravnenia"]["odoslanie_zakazane_profilom"]), (1, 0, "spamer"))
        c.execute("UPDATE osoba_opravnenia SET odoslanie=1 WHERE osoba_id=?", (oid,)); c.commit()
        self.assertEqual(km.opravnenia(c, km.osoba_get(c, oid))["odoslanie"], 0)   # natvrdo
        x = km.nova_osoba(c, "X", "neregistrovany", "zakaznik")   # v3.1: rola nerozhoduje — osoba bez účtu je neregistrovaná s predvoleným profilom, bez odoslania
        self.assertEqual((km.osoba_get(c, x)["charakter"], km.opravnenia(c, km.osoba_get(c, x))["odoslanie"], km.moduly_osoby(c, km.osoba_get(c, x))), ("iny-kontakt", 0, []))
        with self.assertRaises(ValueError):
            km.nova_osoba(c, "X", "neregistrovany", "neregistrovany", ucet_user_id=H)
        with self.assertRaises(ValueError):
            km.nova_osoba(c, "X", "registrovany", "zakaznik", charakter="neexistuje")
        self.assertEqual(km.pridaj_kanal(c, oid, "email", "SPAM@example.test")[0], "existuje")


if __name__ == "__main__":
    unittest.main()
