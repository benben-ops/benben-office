"""Modul KOMUNIKÁCIA v3.1 (16. 11. 2026, plans/plan-modul-komunikacia-v3.1-2026-11-16.md): prístup k modulom z účtu osoby (nie z roly),
osoba bez účtu = žiadny modul, Auto — jeden zdroj (osoba, inak cases.auto), dva prípady jednej osoby, spoločné počítadlo osoby,
INTERNE bez odvodenia z roly, odoslanie = 0 → zamietnutie (okrem ticketu), model osoby, migrácia len nad prázdnou tabuľkou osôb.
Dočasná DB tests/_tmp/v31.db, žiadna sieť, žiadny claude. PII: len adresy zo zadania K0 + example.test; chat_id fiktívne."""
import os
import unittest

from tests import helpers
from src.store import db
from src.modules import audit, case_auto, case_context, comm_firewall as fw, komunikacia as km, komunikacia_migracia as mig, messages_tg
from src.api import serialize

U, H, L = 1, 3, 4
HELKA, LIDKA1, LIDKA2 = "user_090a0@gmail.com", "user_660bd@example-trade.example", "user_670c0@example-trade.example"
TG_DAMIUS, TG_LIDKA = 7000001, 7000002
BEZ_OSOBY = "partner@example.test"


class TKomunikaciaV31(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("v31")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Aneta Čabrová", HELKA, "x"))
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (L, "Lidka Novotová", LIDKA2, "x"))
        c.execute("INSERT OR IGNORE INTO modules(key, name, description, enabled, config, version, created_at, updated_at) VALUES ('v5','Email-Cal-Tasks V6','',1,'{}','1','','')")
        c.execute("INSERT OR IGNORE INTO modules(key, name, description, enabled, config, version, created_at, updated_at) VALUES ('webshop','Webshop (pošta)','',1,'{}','1','','')")
        c.execute("UPDATE modules SET enabled=1")
        for uid, mods in ((U, ("ekonomika", "msg", "webshop")), (H, ("ekonomika", "msg", "v5")), (L, ("ekonomika", "msg", "v5"))):
            for m in mods:
                c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, m))
        db.set_settings(c, {"notify.telegram_chat_id": "1", "cases.auto": f"{HELKA},damius,{LIDKA1},{LIDKA2},{BEZ_OSOBY}",
                            "cases.auto_daily_limit.damius": "150", "cases.model.damius": "opus", "cases.model." + HELKA: "opus"}, U)
        db.upsert_case(c, "damius", {"kind": "domain", "title": "Damius"}, U)
        case_context.set_party(c, U, "damius", "Damius", addresses=[f"tg:{TG_DAMIUS}"], role="žiak", actor="test")
        case_context.set_party(c, U, HELKA, "Helka", addresses=[HELKA, LIDKA1], actor="test")   # ako naživo: Lidkin kanál medzi Helkinými účastníkmi
        case_context.set_party(c, U, LIDKA2, "Lidka Novotová", addresses=[LIDKA2, f"tg:{TG_LIDKA}"], role="predajňa", actor="test")
        c.commit()
        mig.run(c, U)
        self.lidka = km.osoba_by_ucet(c, L)["id"]
        self.helka = km.osoba_by_ucet(c, H)["id"]

    def tearDown(self):
        self.conn.close()

    def test_moduly_z_uctu_nie_z_roly(self):
        c = self.conn
        k = km.karta(c, U, "email", LIDKA2)
        self.assertEqual((k["stav"], k["rola"], k["moduly"]), ("registrovany", "", ["ekonomika", "msg", "v5"]))   # rola sa už nezapisuje; stará rola interny by dala webshop bez ekonomiky
        self.assertNotIn("webshop", k["pristup"])
        c.execute("UPDATE user_modules SET granted=0 WHERE user_id=? AND module_key='ekonomika'", (L,)); c.commit()
        self.assertEqual(km.karta(c, U, "email", LIDKA2)["moduly"], ["msg", "v5"])           # zmena v Moduloch sa prejaví hneď
        c.execute("UPDATE modules SET enabled=0 WHERE key='msg'"); c.commit()
        self.assertEqual(km.karta(c, U, "email", LIDKA2)["moduly"], ["v5"])                  # vypnutý modul = bez prístupu (ako auth.has_module)
        c.execute("UPDATE osoby SET rola='admin' WHERE id=?", (self.lidka,)); c.commit()     # stará hodnota v stĺpci (zápis cez uprav_osobu už nie je)
        self.assertEqual(km.karta(c, U, "email", LIDKA2)["moduly"], ["v5"])                  # rola osoby nič nemení
        self.assertIn("· prístup: v5 ·", km.signal_riadok(c, U, LIDKA2))

    def test_osoba_bez_uctu_ziadny_modul(self):
        c = self.conn
        d = km.karta(c, U, "tg", TG_DAMIUS)
        self.assertEqual((d["stav"], d["moduly"], d["pristup"], d["charakter"]["id"], d["opravnenia"]["odoslanie"]), ("neregistrovany", [], {}, "ziak-9", 1))
        oid = km.nova_osoba(c, "Nový kontakt", "neregistrovany", "neregistrovany", zdroj="rucne")
        km.pridaj_kanal(c, oid, "email", "novy@example.test"); c.commit()
        n = km.karta(c, U, "email", "novy@example.test")
        self.assertEqual((n["stav"], n["moduly"], n["charakter"]["id"], n["opravnenia"]["odoslanie"]), ("neregistrovany", [], "iny-kontakt", 0))
        self.assertIn("osoba bez účtu = žiadny modul", n["text_profilu_pre_ai"])

    def test_auto_jeden_zdroj(self):
        c = self.conn
        self.assertEqual(sorted(case_auto.effective_auto_cases(c, U)), sorted([HELKA, "damius", LIDKA1, LIDKA2, BEZ_OSOBY]))
        self.assertTrue(case_auto.is_auto(c, BEZ_OSOBY, U))                                  # prípad bez osoby → cases.auto ako doteraz
        km.uprav_osobu(c, self.helka, auto=0); c.commit()                                    # osoba vypnutá, prípad ostal v cases.auto
        self.assertIn(HELKA, case_auto.list_auto(c, U))
        self.assertFalse(case_auto.is_auto(c, HELKA, U)); self.assertNotIn(HELKA, case_auto.effective_auto_cases(c, U))
        self.assertFalse(case_auto.check(c, HELKA, U)["allowed"])
        self.assertFalse(fw.check(c, "claude-auto", "email", HELKA)["allowed"])
        self.assertIsNotNone(serialize.cases(c, U))                                          # zoznam prípadov číta effective_auto_cases bez chyby
        oid = km.nova_osoba(c, "Zákazník", "neregistrovany", "neregistrovany", auto=1, zdroj="rucne")   # osoba s Auto mimo cases.auto
        km.pridaj_kanal(c, oid, "email", "zakaznik@example.test"); c.commit()
        self.assertIn("zakaznik@example.test", case_auto.effective_auto_cases(c, U))
        self.assertTrue(fw.check(c, "claude-auto", "email", "zakaznik@example.test")["allowed"])

    def test_dva_pripady_jednej_osoby(self):
        c = self.conn
        self.assertEqual((km.osoba_for_case(c, U, LIDKA1)["id"], km.osoba_for_case(c, U, LIDKA2)["id"]), (self.lidka, self.lidka))
        self.assertEqual(km.osoba_for_case(c, U, HELKA)["id"], self.helka)                   # prvý kanál prípadu rozhoduje (nie Lidkin kanál medzi účastníkmi)
        case_auto.set_auto(c, U, LIDKA1, False, actor="test"); c.commit()                    # vypnutie na jednom prípade = vypnutie osoby
        self.assertFalse(case_auto.is_auto(c, LIDKA1, U)); self.assertFalse(case_auto.is_auto(c, LIDKA2, U))
        eff = case_auto.effective_auto_cases(c, U)
        self.assertNotIn(LIDKA1, eff); self.assertNotIn(LIDKA2, eff)                         # UI ukáže oba vypnuté, hoci LIDKA2 je v cases.auto
        self.assertIn(LIDKA2, case_auto.list_auto(c, U))
        r = fw.check(c, "claude-auto", "email", LIDKA2)
        self.assertFalse(r["allowed"], r)                                                    # ani INTERNE — rola interny už nestačí
        case_auto.set_auto(c, U, LIDKA2, True, actor="test"); c.commit()
        self.assertTrue(case_auto.is_auto(c, LIDKA1, U))
        r = fw.check(c, "claude-auto", "email", LIDKA1)
        self.assertTrue(r["allowed"], r); self.assertEqual((r["group"], r["case_id"]), ("AUTO", LIDKA1))
        r = fw.check(c, "claude-auto", "tg", TG_LIDKA)
        self.assertTrue(r["allowed"], r); self.assertEqual((r["group"], r["case_id"]), ("AUTO", LIDKA2))

    def test_spolocne_pocitadlo_osoby(self):
        c = self.conn
        km.uprav_osobu(c, self.lidka, limit_den=3); c.commit()
        audit.log(c, U, case_auto.ACTOR, "msg_send", LIDKA1, None, ok=True, detail="1")
        audit.log(c, U, case_auto.ACTOR, "msg_send", LIDKA2, None, ok=True, detail="2")
        audit.log(c, U, case_auto.ACTOR, "msg_send", HELKA, None, ok=True, detail="helka")
        c.commit()
        self.assertEqual((case_auto.count_today(c, LIDKA1, U), case_auto.count_today(c, LIDKA2, U)), (1, 1))
        self.assertEqual(km.count_today(c, U, self.lidka), 2); self.assertEqual(km.count_today(c, U, self.helka), 1)
        k = case_auto.check(c, LIDKA1, U)
        self.assertEqual((k["allowed"], k["count_today"], k["limit"]), (True, 2, 3)); self.assertIn("· dnes 2/3 ·", k["osoba"])
        audit.log(c, U, case_auto.ACTOR, "tg_send", LIDKA2, None, ok=True, detail="3"); c.commit()
        k = case_auto.check(c, LIDKA1, U)                                                    # limit osoby vyčerpaný aj pre druhý prípad a kanál
        self.assertEqual((k["allowed"], k["count_today"]), (False, 3)); self.assertIn("limit 3", k["reason"])
        self.assertFalse(fw.check(c, "claude-auto", "tg", TG_LIDKA)["allowed"])
        self.assertEqual(case_auto.check(c, BEZ_OSOBY, U)["count_today"], 0)                 # prípad bez osoby počíta po svojom

    def test_interne_bez_roly_osoby(self):
        c = self.conn
        km.uprav_osobu(c, self.lidka, auto=0); c.commit()
        c.execute("UPDATE osoby SET rola='interny' WHERE id=?", (self.lidka,)); c.commit()   # stará hodnota roly (registrovaná, aktívna osoba)…
        r = fw.check(c, "claude", "email", LIDKA2)
        self.assertFalse(r["allowed"], r); self.assertIn("žiadnej povolenej skupine", r["reason"])   # …firewall rolu nečíta
        self.assertFalse(fw.check(c, "claude", "tg", TG_LIDKA)["allowed"])

    def test_odoslanie_vypnute_zamietne(self):
        c = self.conn
        c.execute("UPDATE osoba_opravnenia SET odoslanie=0 WHERE osoba_id=?", (self.helka,)); c.commit()
        r = fw.check(c, "claude-auto", "email", HELKA)
        self.assertFalse(r["allowed"]); self.assertIn("vypnuté odoslanie", r["reason"])
        self.assertTrue(km.signal_riadok(c, U, HELKA).endswith("· odoslanie 0 → bez AI odpovede"))
        self.assertTrue(fw.check(c, "ui", "email", HELKA)["allowed"])                        # človek z UI nie je obmedzený
        fw.ticket_set(c, U, HELKA, "test", "ui")
        r = fw.check(c, "claude", "email", HELKA)
        self.assertTrue(r["allowed"], r); self.assertEqual(r["group"], "JEDNORAZOVO")        # len výslovný ticket

    def test_model_osoba_pred_pripadom(self):
        c = self.conn
        self.assertEqual(messages_tg.get_model(c, U, HELKA), "opus")
        km.uprav_osobu(c, self.helka, model="sonnet"); c.commit()
        self.assertEqual(messages_tg.get_model(c, U, HELKA), "sonnet")                       # osoba má prednosť pred cases.model
        messages_tg.set_model(c, U, HELKA, "haiku", actor="test"); c.commit()
        self.assertEqual((messages_tg.get_model(c, U, HELKA), km.osoba_get(c, self.helka)["model"]), ("haiku", "haiku"))   # zrkadlo
        self.assertIsNone(messages_tg.get_model(c, U, BEZ_OSOBY))
        messages_tg.set_model(c, U, BEZ_OSOBY, "opus", actor="test"); c.commit()
        self.assertEqual(messages_tg.get_model(c, U, BEZ_OSOBY), "opus")                     # prípad bez osoby = nastavenie prípadu

    def test_migracia_len_nad_prazdnou_tabulkou(self):
        with open(os.path.join(db.BASE_DIR, "src", "api", "app.py"), encoding="utf-8") as fh:
            src = fh.read()
        i = src.index("SELECT COUNT(*) FROM osoby"); j = src.index("komunikacia_migracia.run_standalone()")
        self.assertLess(i, j); self.assertIn("if _n_osob == 0:", src[i:j])                   # štart služby migráciu volá len pri 0 osobách
        c = self.conn
        km.uprav_osobu(c, self.helka, auto=0); c.commit()
        self.assertFalse(case_auto.is_auto(c, HELKA, U))                                     # bez opakovanej migrácie sa Auto samo nezapne


if __name__ == "__main__":
    unittest.main()
