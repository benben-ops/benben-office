"""K1 modul KOMUNIKÁCIA (12. 11. 2026, plans/plan-modul-komunikacia-v2 §5 K1): karta osoby pre AI (text_profilu_pre_ai bez väzieb na most),
riadok „osoba:" v signáli „🤖 Auto" pre známu/neznámu osobu, pole `osoba` v case_auto_check, 24 profilov v office formáte (povinné sekcie
Kto, Tón, Smie, Nikdy, Eskalácia). Dočasná DB tests/_tmp/k1.db, žiadna sieť, žiadny claude. PII: len adresy zo zadania K0 + example.test."""
import glob
import os
import unittest

from tests import helpers
from src.store import db, db_schema_komunikacia as sk
from src.modules import audit, case_auto, case_context, komunikacia as km, komunikacia_migracia as mig
from src.ai import orchestrator_v6 as v6

U, H = 1, 3
HELKA = "user_090a0@gmail.com"
TG_DAMIUS = 7000001
ZAKAZANE = ("JSON", "/ekonom", "interests", "prepínateľná", "/menu", "/monk", "VÝHRADNE", "P5/P9")
SEKCIE = ("## Kto", "## Tón", "## Smie", "## Nikdy", "## Eskalácia", "## Dĺžka/jazyk")


class TKomunikaciaK1(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("k1")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Aneta Čabrová", HELKA, "x"))
        for uid, mods in ((U, ("ekonomika", "msg")), (H, ("ekonomika", "msg", "v5"))):
            for m in mods:
                c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, m))
        c.execute("INSERT OR IGNORE INTO modules(key, name, description, enabled, config, version, created_at, updated_at) VALUES ('v5','Email-Cal-Tasks V6','',1,'{}','1','','')")
        c.execute("UPDATE modules SET enabled=1")   # v3.1: prístup = user_modules ∩ modules.enabled (ako auth.has_module)
        db.set_settings(c, {"notify.telegram_chat_id": "1", "cases.auto": f"{HELKA},damius", "cases.auto_daily_limit.damius": "150",
                            "cases.model." + HELKA: "opus"}, U)
        db.upsert_case(c, "damius", {"kind": "domain", "title": "Damius"}, U)
        case_context.set_party(c, U, "damius", "Damius", addresses=[f"tg:{TG_DAMIUS}"], role="žiak", actor="test")
        c.commit()
        mig.run(c, U)

    def tearDown(self):
        self.conn.close()

    # ── 24 profilov v office formáte ──
    def test_profily_office_format(self):
        subory = sorted(glob.glob(os.path.join(db.BASE_DIR, sk.CHARAKTERY_DIR, "*.md")))
        self.assertEqual(len(subory), 31)   # 24 + 6 profilov prenesených z mosta (Komunikácia v2 krok 6, 16. 11. 2026) + Obchodný poradca (18. 11. 2026)
        self.assertEqual({os.path.basename(p)[:-3] for p in subory}, {c[0] for c in sk.CHARAKTERY_SEED})
        for p in subory:
            with open(p, encoding="utf-8") as fh:
                t = fh.read()
            self.assertTrue(t.startswith("# Profil: "), p)
            for s in SEKCIE:
                self.assertIn(s, t, f"{p}: chýba {s}")
            for z in ZAKAZANE:
                self.assertNotIn(z, t, f"{p}: väzba na most '{z}'")
            self.assertIn("Nikdy firemné dáta mimo prístupu", t, p)
            self.assertIn("eskalovať Bohuslavovi", t, p)
        for cid in ("spamer", "atacker"):
            self.assertIn("Nikdy neodpovedať", km.charakter_get(self.conn, cid)["text"], cid)
        self.assertTrue(os.path.isdir(os.path.join(db.BASE_DIR, sk.CHARAKTERY_DIR, "_most-original")))
        self.assertEqual(len(glob.glob(os.path.join(db.BASE_DIR, sk.CHARAKTERY_DIR, "_most-original", "*.md"))), 13)   # 7 + 6 originálov z kroku 6

    # ── karta: text_profilu_pre_ai ──
    def test_karta_text_profilu_pre_ai(self):
        c = self.conn
        r = v6.run_action(c, U, "osoba_karta", {"kanal": "email", "hodnota": HELKA}, actor="claude")
        self.assertTrue(r["ok"], r); k = r["result"]
        t = k["text_profilu_pre_ai"]
        self.assertTrue(t.startswith("# Osoba: Aneta Čabrová · registrovaný · profil ekonom"), t[:120])   # v3.1: stav namiesto roly
        self.assertNotIn("rola", t.split("# Profil:")[0]); self.assertIn("Poradie pri odpovedi: pokyny prípadu → tento profil → všeobecné pravidlá", t)
        self.assertIn("# Profil: Ekonóm", t)
        self.assertIn("## Prístup k modulom (pridelené účtu osoby v Nastavenia › Moduly)", t)
        self.assertIn("- povolené: ekonomika (Ekonomika firmy), msg (Správy), v5 (Email-Cal-Tasks V6)", t)
        self.assertIn("- odoslanie: 1 → AI smie odpovedať", t)
        self.assertIn("- media_odoslanie: 0 → bez príloh", t)
        self.assertIn("- dnes 0/40 automatických odpovedí · auto 1 · kanály: email " + HELKA, t)
        for z in ("JSON", "/ekonom", "interests"):
            self.assertNotIn(z, t)
        d = km.karta(c, U, "tg", TG_DAMIUS)
        self.assertIn("# Profil: Darko", d["text_profilu_pre_ai"]); self.assertIn("- povolené: žiadne", d["text_profilu_pre_ai"])
        self.assertIn("## Prístup k modulom (osoba bez účtu = žiadny modul)", d["text_profilu_pre_ai"])
        self.assertIn("dnes 0/150", d["text_profilu_pre_ai"])
        n = km.karta(c, U, "email", "nikto@example.test")
        self.assertEqual(n["stav"], "neznamy"); self.assertNotIn("text_profilu_pre_ai", n)
        oid = km.nova_osoba(c, "Spam", "neregistrovany", "neregistrovany", auto=1, charakter="spamer", zdroj="rucne")
        km.pridaj_kanal(c, oid, "email", "spam@example.test"); c.commit()
        s = km.karta(c, U, "email", "spam@example.test")["text_profilu_pre_ai"]
        self.assertIn("- odoslanie: 0 → NEODPOVEDAŤ", s); self.assertIn("(zakázané profilom spamer)", s)

    # ── signálový riadok ──
    def test_signal_riadok_znama_neznama(self):
        c = self.conn
        line = km.signal_riadok(c, U, HELKA)
        self.assertEqual(line, "osoba: Aneta Čabrová · registrovaný · profil ekonom · prístup: ekonomika, msg, v5 · dnes 0/40 · kanál email")
        audit.log(c, U, case_auto.ACTOR, "msg_send", HELKA, None, ok=True, detail="x"); c.commit()
        self.assertIn("· dnes 1/40 ·", km.signal_riadok(c, U, HELKA))
        self.assertEqual(km.signal_riadok(c, U, "damius"), "osoba: Damius · neregistrovaný · profil ziak-9 · prístup: žiadne · dnes 0/150 · kanál tg")
        self.assertEqual(km.signal_riadok(c, U, "nikto@example.test"), km.NEZNAMA_RIADOK)
        self.assertEqual(km.NEZNAMA_RIADOK, "osoba: neznáma → bez AI odpovede, Pridať osobu")
        oid = km.nova_osoba(c, "Spam", "neregistrovany", "neregistrovany", auto=1, charakter="spamer", zdroj="rucne")
        km.pridaj_kanal(c, oid, "email", "spam@example.test"); c.commit()
        self.assertTrue(km.signal_riadok(c, U, "spam@example.test").endswith("· kanál email · odoslanie 0 → bez AI odpovede"))
        # signal_text: bez conn pôvodný tvar, s conn + riadok osoby za prvým riadkom
        self.assertEqual(case_auto.signal_text(HELKA, "📬 text"), f"🤖 Auto: {HELKA}\n📬 text")
        st = case_auto.signal_text(HELKA, "📬 text", c, U)
        self.assertEqual(st.split("\n"), [f"🤖 Auto: {HELKA}", "osoba: Aneta Čabrová · registrovaný · profil ekonom · prístup: ekonomika, msg, v5 · dnes 1/40 · kanál email", "📬 text"])
        self.assertEqual(case_auto.signal_text("nikto@example.test", "x", c, U).split("\n")[1], km.NEZNAMA_RIADOK)

    # ── case_auto_check má pole osoba ──
    def test_case_auto_check_osoba(self):
        c = self.conn
        r = v6.run_action(c, U, "case_auto_check", {"case_id": HELKA}, actor="claude-auto")
        self.assertTrue(r["ok"], r); k = r["result"]
        self.assertEqual((k["allowed"], k["limit"], k["count_today"]), (True, 40, 0))
        self.assertTrue(k["osoba"].startswith("osoba: Aneta Čabrová · registrovaný · profil ekonom"), k["osoba"])
        k2 = case_auto.check(c, "nikto@example.test", U)
        self.assertEqual((k2["allowed"], k2["osoba"]), (False, km.NEZNAMA_RIADOK))
        # limity sa nemenia: 2 odpovede pri limite 2 → deny, riadok osoby ukazuje 2/2
        km.uprav_osobu(c, f"u{H}", limit_den=2); c.commit()
        for i in range(2):
            audit.log(c, U, case_auto.ACTOR, "msg_send", HELKA, None, ok=True, detail=f"{i}")
        c.commit()
        k3 = case_auto.check(c, HELKA, U)
        self.assertFalse(k3["allowed"]); self.assertIn("· dnes 2/2 ·", k3["osoba"])


if __name__ == "__main__":
    unittest.main()
