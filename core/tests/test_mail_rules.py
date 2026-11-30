"""A2 AUTOMATIZÁCIA (9. 11. 2026) — pravidlá pošty: engine mail_rules (zhoda, kandidáti, dedup, fail-open, odloženie), seed 5 pravidiel,
handlery recenzie.navrh / webshop.gsc / webshop.ads / webshop.objednavka, vstavaný reviews.google, hook run._run_mail_rules (ms).
10. 11. 2026 P1: seed 7 pravidiel (+ shoptetpay-platba, shoptetpay-vypis) a ich zhoda; handlery platba/vypis = tests/test_webshop_platby.py.
Dočasná DB (helpers.tmp_db → V6_DB_PATH), žiadna sieť: SMTP (reviews._send), Telegram (notify.send_telegram) a IMAP
(actions.fetch_full_with_heal) sú monkeypatchnuté; signály idú do dočasnej DB; register projektov a projekt webshopu sú dočasné kópie."""
import json
import os
import shutil
import tempfile
import time
import types
import unittest

from tests import helpers
from src.store import db
from src import mods
from src.modules import mail_rules as MR, automatizacia as A, reviews, notify, actions
from src.mods.webshop import manifest as webshop
from src.mods.recenzie import manifest as recenzie
from src.mods.automatizacia import manifest as auto_man

WEBSHOP_SKRIPTY = "/opt/office/example-webshop/skripty"

HEUREKA_BODY = """Vážený obchodný partner,
zasielame Vám výsledky dotazníku pre obchod BATTERY PREDAJ od zákazníka, ktorý odpovedal následne:
Odporúčali by ste obchod svojim známym?
ÁNO, odporúčam
Ako ste spokojný s dĺžkou dodacej lehoty?hodnotenie 5.0 z 5.
Ako hodnotíte kvalitu komunikácie obchodu?
hodnotenie 4.0 z 5.
Aké hlavné výhody podľa vás obchod ponúka?
Rýchle dodanie a dobrá cena
Aká je vaša celková spokojnosť s obchodom?
hodnotenie 5.0 z 5.
ID objednávky: 2026900104
Príspevok nájdete na adrese https://obchody.heureka.sk/x/recenzie/?id=1
Odesílá Heureka Group a.s.
"""
HEUREKA_SUHRN = """Zasielame vám výsledky hodnotení vášho obchodu od užívateľov.
Odporúčam
    Objednávka vytvorená - Order ID
    19.6.2026 17:35 - 2026900066
Hodnotenie sa nezobrazí vo výpise recenzií, nakoľko užívateľ nevyplnil textové hodnotenie.
"""


class TMailRules(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("ta2_mail_rules")
        self.conn = helpers.init_db_isolated()            # init_db → seed_default_rules (7 pravidiel; 10. 11. 2026 +2 Shoptet Pay)
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        helpers.seed_account(self.conn, acc_id="example-org-gmail", user_id=1, email="me@example.test")
        helpers.seed_account(self.conn, acc_id="iny-ucet", user_id=1, email="iny@example.test")
        self.conn.commit()
        # dočasné prostredie webshop handlerov: register projektov + projekt s kópiou skriptov + ads_dir
        self.tmp = tempfile.mkdtemp(prefix="ta2-")
        reg = {"projekty": [{"slug": "example-webshop", "rutiny": [{"nazov": "gsc-mail"}, {"nazov": "ads-mail"}]},
                            {"slug": "example-site", "rutiny": [{"nazov": "gsc-mail"}]}]}   # 9. 11. 2026 20:40: GSC web → projekt
        self.reg_path = os.path.join(self.tmp, "projekty.json")
        with open(self.reg_path, "w", encoding="utf-8") as f:
            json.dump(reg, f)
        self.projekt = os.path.join(self.tmp, "webshop")
        os.makedirs(os.path.join(self.projekt, "skripty")); os.makedirs(os.path.join(self.projekt, "data"))
        for fn in ("objednavky_maily.py", "obchod.py"):
            shutil.copy(os.path.join(WEBSHOP_SKRIPTY, fn), os.path.join(self.projekt, "skripty", fn))
        obchody = {"predvoleny": "example-shop", "obchody": {"example-shop": {
            "id": "example-shop", "nazov": "Example-shop.example", "domena": "example-shop.example", "url": "https://www.example-shop.example/", "platforma": "shoptet",
            "data_dir": "data", "aktivne_zdroje": ["objednavky_maily"],
            "objednavky": {"maily": {"odosielatel": "obchod@example-shop.example", "predmet_regex": r"\[Example-shop\.sk\]\s*Objedn[áa]vka\s*(\d{6,})",
                                     "suma_regex": r"CENA\s+CELKOM:\s*([\d\s\xa0]+(?:[,.]\d{1,2})?)\s*€", "suma_v_predmete": False}}}}}
        with open(os.path.join(self.projekt, "data", "obchody.json"), "w", encoding="utf-8") as f:
            json.dump(obchody, f, ensure_ascii=False)
        self.ads_dir = os.path.join(self.tmp, "ads-maily")
        cfg = {"projekt_dir": self.projekt, "register": self.reg_path, "ads_dir": self.ads_dir}
        self.conn.execute("INSERT OR REPLACE INTO modules(key, name, enabled, config, version, created_at, updated_at) VALUES ('webshop','Webshop',1,?, '1','','')",
                          (json.dumps(cfg),))
        db.set_settings(self.conn, {"reviews.ai": "0"}, 1)
        self.conn.commit()
        # žiadna sieť
        self._acc, self._send, self._tg, self._fetch = actions._accounts, reviews._send, notify.send_telegram, actions.fetch_full_with_heal
        self.sent, self.tg, self.fetched = [], [], []
        actions._accounts = lambda: {"example-org-gmail": {"id": "example-org-gmail", "email": "me@example.test"}, "iny-ucet": {"id": "iny-ucet", "email": "iny@example.test"}}
        reviews._send = lambda rowid, uid, body, subject, to_addr, cc: (self.sent.append({"rowid": rowid, "subject": subject, "to": to_addr, "cc": cc}) or {"ok": True, "message_id": "<x>"})
        notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.tg.append(text) or True)
        actions.fetch_full_with_heal = lambda conn, uid, r, settings=None: (self.fetched.append(r["id"]) or self._imap_res)
        self._imap_res = None
        # moduly objednavky_maily/obchod z predošlého testu (iný tmp) → vyhodiť z cache importu
        import sys
        for mname in ("objednavky_maily", "obchod"):
            sys.modules.pop(mname, None)
        sys.path[:] = [p for p in sys.path if not p.startswith(tempfile.gettempdir()) or p == self.projekt]
        mods.discover()
        self._fake_prev = mods._MODS.pop("fake", None)

    def tearDown(self):
        actions._accounts, reviews._send, notify.send_telegram, actions.fetch_full_with_heal = self._acc, self._send, self._tg, self._fetch
        mods._MODS.pop("fake", None)
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ── pomocné ──────────────────────────────────────────────────────────────
    def _mail(self, uid, from_addr, subject, body="", acc="example-org-gmail", ts=None, date="Mon, 09 Nov 2026 10:00:00 +0100", ai_kind=None):
        rowid = helpers.seed_mail(self.conn, acc, uid, user_id=1, from_addr=from_addr, subject=subject, body=body, ts=ts or int(time.time()))
        self.conn.execute("UPDATE emails SET date=?, ai_kind=? WHERE rowid=?", (date, ai_kind, rowid)); self.conn.commit()
        return rowid

    def _fake_module(self, fn):
        mods._MODS["fake"] = types.SimpleNamespace(MANIFEST={"key": "fake"}, handle=fn)

    def _rule(self, nazov, handler, podmienky, rezim="navrh", poradie=99):
        rid = MR.add_rule(self.conn, 1, nazov, handler, podmienky, rezim=rezim, poradie=poradie)
        A.register_upsert(self.conn, {"key": A.slug(nazov), "nazov": nazov, "zdroj": "mail", "rezim": rezim, "zapnuta": 1})
        self.conn.commit()
        return rid

    def _runs(self, key):
        return self.conn.execute("SELECT * FROM automation_runs WHERE key=? ORDER BY id", (key,)).fetchall()

    def _ctx(self, run_id=None):
        return {"user_id": 1, "conn": self.conn, "settings": {}, "run_id": run_id, "krok": lambda *a, **k: None}

    # ── seed ─────────────────────────────────────────────────────────────────
    def test_seed_idempotent_7_rules(self):
        # 10. 11. 2026 P1: +2 pravidlá Shoptet Pay (6 platba, 7 výpis) – spolu 7
        rules = MR.list_rules(self.conn, 1, only_enabled=False)
        self.assertEqual([r["nazov"] for r in rules], ["recenzia-google", "recenzia-heureka-shoptet", "objednavka-webshop", "gsc-mail", "ads-mail", "shoptetpay-platba", "shoptetpay-vypis"])
        self.assertEqual([r["rezim"] for r in rules], ["auto", "navrh", "auto", "navrh", "navrh", "auto", "auto"])
        self.assertEqual([r["handler"] for r in rules], ["reviews.google", "recenzie.navrh", "webshop.objednavka", "webshop.gsc", "webshop.ads", "webshop.platba", "webshop.vypis"])
        self.assertEqual([r["poradie"] for r in rules], [10, 20, 30, 40, 50, 60, 70])
        self.assertEqual(MR.seed_default_rules(self.conn), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mail_rules").fetchone()[0], 7)
        for r in rules:
            reg = A.get_automation(self.conn, MR.rule_key(r))
            self.assertIsNotNone(reg, r["nazov"]); self.assertEqual(reg["zdroj"], "mail"); self.assertEqual(reg["rezim"], r["rezim"])
        self.assertEqual(A.get_automation(self.conn, A.KEY_RECENZIE)["rezim"], "auto")   # adaptérový kľúč zosúladený (info → auto)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM automations").fetchone()[0], A.SEED_COUNT + MR.POCET_NOVYCH_V_REGISTRI)   # recenzia-google už bol v seede A0
        self.assertEqual(MR.POCET_NOVYCH_V_REGISTRI, 6)
        for n in ("shoptetpay-platba", "shoptetpay-vypis"):
            reg = A.get_automation(self.conn, n)
            self.assertEqual(reg["vlastnik"], "example-webshop"); self.assertTrue(reg["spustac"]); self.assertTrue(reg["vystup"])
            self.assertEqual(len(json.loads(reg["kroky"]) if isinstance(reg["kroky"], str) else reg["kroky"]), 3 if n.endswith("platba") else 4)

    def test_shoptetpay_rules_match(self):
        """10. 11. 2026 P1: pravidlá 6/7 sedia len na svoje predmety od info@shoptetpay.com (nie údržba, nie navzájom); okno 7 dní."""
        rules = {r["nazov"]: r for r in MR.list_rules(self.conn, 1)}
        r6, r7 = rules["shoptetpay-platba"], rules["shoptetpay-vypis"]
        self.assertEqual((r6["podmienky"]["max_age_days"], r7["podmienky"]["max_age_days"]), (7, 7))
        base = {"id": "<x>", "user_id": 1, "from_addr": "info@shoptetpay.com", "domain": "shoptetpay.com", "account_id": "example-org-gmail", "attachments_fetched": 0}
        platba = dict(base, subject="Úspešná platba za objednávku č. 2026000147 v obchode example-shop.example")
        platba_bp = dict(base, subject="Úspešná platba za objednávku č. 2026900107 v obchode example-store.example")
        vypis = dict(base, subject="Výpis kartových transakcií v EUR zo dňa 6.11.2026")
        udrzba = dict(base, subject="Plánovaná údržba Shoptet Pay")
        cudzi = dict(platba, from_addr="notification@shoptet.sk")
        c = self.conn
        self.assertTrue(MR.match(c, r6["podmienky"], platba)); self.assertTrue(MR.match(c, r6["podmienky"], platba_bp))
        self.assertFalse(MR.match(c, r6["podmienky"], vypis)); self.assertFalse(MR.match(c, r6["podmienky"], udrzba)); self.assertFalse(MR.match(c, r6["podmienky"], cudzi))
        self.assertTrue(MR.match(c, r7["podmienky"], vypis))
        self.assertFalse(MR.match(c, r7["podmienky"], platba)); self.assertFalse(MR.match(c, r7["podmienky"], udrzba)); self.assertFalse(MR.match(c, r7["podmienky"], dict(vypis, from_addr="x@shoptet.sk")))
        now = int(time.time())
        rp = self._mail(80, "info@shoptetpay.com", platba["subject"], ts=now - 3600)
        self._mail(81, "info@shoptetpay.com", platba["subject"], ts=now - 9 * 86400)      # mimo okna 7 dní
        rv = self._mail(82, "info@shoptetpay.com", vypis["subject"], ts=now - 3600)
        self._mail(83, "info@shoptetpay.com", udrzba["subject"], ts=now - 3600)
        self.assertEqual([m["rowid"] for m in MR.candidates(c, r6, now=now)], [rp])
        self.assertEqual([m["rowid"] for m in MR.candidates(c, r7, now=now)], [rv])
        A.beh_jednorazovo(c, "shoptetpay-platba", "ok", trigger_ref=f"mail:{rp}"); c.commit()
        self.assertEqual(MR.candidates(c, r6, now=now), [])                                # dedup behu

    # ── zhoda podmienok ──────────────────────────────────────────────────────
    def test_match_conditions(self):
        m = {"id": "<m1>", "user_id": 1, "from_addr": "SC-noreply@google.com", "domain": "google.com", "subject": "Nové príčiny brániace indexovaniu",
             "ai_kind": "do", "account_id": "example-org-gmail", "attachments_fetched": 0}
        c = self.conn
        self.assertTrue(MR.match(c, {"from_like": "sc-noreply@google.com"}, m))          # presná zhoda bez ohľadu na veľkosť písmen
        self.assertTrue(MR.match(c, {"from_like": "%@google.com"}, m))                    # LIKE %
        self.assertTrue(MR.match(c, {"from_like": ["x@y.sk", "sc-noreply@google.com"]}, m))
        self.assertFalse(MR.match(c, {"from_like": "ads-account-noreply@google.com"}, m))
        self.assertTrue(MR.match(c, {"domain": "google.com"}, m)); self.assertTrue(MR.match(c, {"domain": ["heureka.sk", "google.com"]}, m))
        self.assertTrue(MR.match(c, {"domain": "heureka.sk"}, dict(m, domain="obchody.heureka.sk")))   # subdoména
        self.assertFalse(MR.match(c, {"domain": "heureka.sk"}, m))
        self.assertTrue(MR.match(c, {"subject_re": r"index"}, m)); self.assertFalse(MR.match(c, {"subject_re": r"^xyz$"}, m))
        self.assertFalse(MR.match(c, {"subject_re": r"(unclosed"}, m))                     # zlý regex = bez zhody, bez výnimky
        self.assertTrue(MR.match(c, {"ai_kind": ["do", "wait"]}, m)); self.assertFalse(MR.match(c, {"ai_kind": "info"}, m))
        self.assertTrue(MR.match(c, {"account_id": "example-org-gmail"}, m)); self.assertFalse(MR.match(c, {"account_id": ["b.sablon"]}, m))
        self.assertTrue(MR.match(c, {"has_attachment_ext": "csv"}, m))                     # prílohy ešte nestiahnuté → neznáme = zhoda
        m2 = dict(m, attachments_fetched=1)
        self.assertFalse(MR.match(c, {"has_attachment_ext": "csv"}, m2))                   # stiahnuté, bez CSV
        c.execute("INSERT INTO attachments(email_id, user_id, filename, mime_type, is_inline, file_path, created_at) VALUES ('<m1>',1,'report.CSV','text/csv',0,'x','')")
        self.assertTrue(MR.match(c, {"has_attachment_ext": ["pdf", "csv"]}, m2))
        self.assertTrue(MR.match(c, {}, m))                                                 # žiadne podmienky = zhoda
        self.assertTrue(MR.match(c, {"from_like": "sc-noreply@google.com", "subject_re": "index", "ai_kind": "do", "account_id": "example-org-gmail"}, m))

    def test_candidates_window_and_dedup(self):
        now = int(time.time())
        r_new = self._mail(1, "sc-noreply@google.com", "Nové príčiny brániace indexovaniu A na webe example-shop.example", ts=now - 3600)   # 20:03: pravidlo vyžaduje doménu webshopu v predmete
        self._mail(2, "sc-noreply@google.com", "Nové príčiny brániace indexovaniu B na webe example-shop.example", ts=now - 10 * 86400)   # mimo okna 3 dni
        r_tr = self._mail(3, "sc-noreply@google.com", "Nové príčiny C", ts=now - 100); self.conn.execute("UPDATE emails SET folder='trash' WHERE rowid=?", (r_tr,))
        self._mail(4, "iny@example.test", "Nové príčiny D", ts=now - 100)
        self.conn.commit()
        rule = next(r for r in MR.list_rules(self.conn, 1) if r["nazov"] == "gsc-mail")
        self.assertEqual([m["rowid"] for m in MR.candidates(self.conn, rule, now=now)], [r_new])
        A.beh_jednorazovo(self.conn, "gsc-mail", "ok", trigger_ref=f"mail:{r_new}"); self.conn.commit()
        self.assertEqual(MR.candidates(self.conn, rule, now=now), [])                                      # dedup
        self.assertEqual(len(MR.candidates(self.conn, dict(rule, podmienky=dict(rule["podmienky"], max_age_days=30)), now=now, dedup=False)), 2)

    # ── engine: dedup, fail-open, odloženie, neznámy handler ─────────────────
    def test_dedup_two_runs_one_beh(self):
        calls = []
        self._fake_module(lambda action, payload, ctx: (calls.append(payload["rowid"]) or ctx["krok"]("krok1", "ok", ms=3) or {"ok": True, "vysledok": "hotovo"}))
        self._rule("fake-ok", "fake.ok", {"from_like": "x@fake.test"})
        rid = self._mail(10, "x@fake.test", "Test")
        res1 = MR.run_user(1); res2 = MR.run_user(1)
        self.assertEqual([r["status"] for r in res1 if r["key"] == "fake-ok"], ["ok"])
        self.assertEqual([r for r in res2 if r["key"] == "fake-ok"], [])
        self.assertEqual(calls, [rid])
        runs = self._runs("fake-ok"); self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["trigger_ref"], f"mail:{rid}"); self.assertEqual(runs[0]["actor"], MR.ACTOR); self.assertIsNotNone(runs[0]["ms"])
        self.assertEqual(json.loads(runs[0]["kroky"])[0]["nazov"], "krok1")
        aud = helpers.audit_rows(self.conn, action=MR.AUDIT_ACTION); self.assertEqual(len(aud), 1); self.assertEqual(aud[0]["actor"], "automation")
        self.assertEqual(runs[0]["audit_ids"], str(aud[0]["id"]))
        self.assertIsNotNone(next(r for r in MR.list_rules(self.conn, 1) if r["nazov"] == "fake-ok")["posledny_beh"])

    def test_fail_open_handler_exception_and_unknown_handler(self):
        def boom(action, payload, ctx):
            if action == "boom":
                raise RuntimeError("padol handler")
            return {"ok": True, "vysledok": "druhé pravidlo ok"}
        self._fake_module(boom)
        self._rule("fake-boom", "fake.boom", {"from_like": "x@fake.test"}, poradie=1)
        self._rule("fake-nema-modul", "neexistuje.akcia", {"from_like": "x@fake.test"}, poradie=2)
        self._rule("fake-druhe", "fake.ok", {"from_like": "x@fake.test"}, poradie=3)
        rid = self._mail(11, "x@fake.test", "Test")
        res = {r["key"]: r for r in MR.run_user(1)}
        self.assertEqual(res["fake-boom"]["status"], "error"); self.assertIn("padol handler", res["fake-boom"]["chyba"])
        self.assertEqual(res["fake-nema-modul"]["status"], "error"); self.assertIn("neexistuje", res["fake-nema-modul"]["chyba"])
        self.assertEqual(res["fake-druhe"]["status"], "ok")
        self.assertEqual(self._runs("fake-boom")[0]["status"], "error"); self.assertEqual(self._runs("fake-druhe")[0]["status"], "ok")
        aud = [a for a in helpers.audit_rows(self.conn, action=MR.AUDIT_ACTION) if a["target"] == str(rid)]
        self.assertEqual(sorted(a["ok"] for a in aud), [0, 0, 1])
        self.assertEqual([r for r in MR.run_user(1) if r["key"].startswith("fake-")], [])   # chybný beh ostáva (dedup), neopakuje sa

    def test_odlozit_no_run_row(self):
        state = {"n": 0}
        def later(action, payload, ctx):
            state["n"] += 1
            return {"ok": True, "odlozit": True} if state["n"] == 1 else {"ok": True, "status": "warn", "vysledok": "druhýkrát"}
        self._fake_module(later)
        self._rule("fake-odloz", "fake.x", {"from_like": "x@fake.test"})
        self._mail(12, "x@fake.test", "Test")
        r1 = [r for r in MR.run_user(1) if r["key"] == "fake-odloz"]
        self.assertTrue(r1[0]["odlozene"]); self.assertEqual(self._runs("fake-odloz"), [])
        r2 = [r for r in MR.run_user(1) if r["key"] == "fake-odloz"]
        self.assertEqual(r2[0]["status"], "warn"); self.assertEqual(len(self._runs("fake-odloz")), 1)

    def test_register_toggle_off_and_kill_switch(self):
        self._fake_module(lambda a, p, c: {"ok": True})
        self._rule("fake-off", "fake.x", {"from_like": "x@fake.test"})
        self._mail(13, "x@fake.test", "Test")
        A.prepnut(self.conn, "fake-off", False); self.conn.commit()
        self.assertEqual([r for r in MR.run_user(1) if r["key"] == "fake-off"], [])
        A.prepnut(self.conn, "fake-off", True); db.set_settings(self.conn, {"mail_rules.enabled": "0"}, 1)
        self.assertEqual(MR.run_user(1), [])
        db.set_settings(self.conn, {"mail_rules.enabled": "1"}, 1)
        self.assertEqual([r["status"] for r in MR.run_user(1) if r["key"] == "fake-off"], ["ok"])

    # ── R1a: vstavaný reviews.google (reviews.py nezmenené) ───────────────────
    def test_reviews_google_builtin_records_sent_only(self):
        subj = "Používateľ Tibor napísal recenziu na firmu Example Company"
        rid = self._mail(20, reviews.SENDER, subj, body="x")
        self.assertEqual([r for r in MR.run_user(1) if r["key"] == "recenzia-google" and not r["odlozene"]], [])   # neodoslané → odložené
        self.assertEqual(self._runs("recenzia-google"), [])
        db.set_settings(self.conn, {f"reviews.sent.{rid}": str(int(time.time()))}, 1)
        res = [r for r in MR.run_user(1) if r["key"] == "recenzia-google"]
        self.assertEqual(res[0]["status"], "ok")
        runs = self._runs("recenzia-google"); self.assertEqual(len(runs), 1); self.assertEqual(runs[0]["trigger_ref"], f"reviews:{rid}")
        self.assertEqual(A.adapter_reviews(self.conn), 0)      # adaptér má rovnaký trigger_ref → žiadny duplicitný beh
        self.assertEqual(len(self._runs("recenzia-google")), 1)
        self.assertEqual(self.sent, [])                          # engine nič neodosiela

    # ── R1b: recenzie.navrh ───────────────────────────────────────────────────
    def test_recenzie_parse(self):
        p = recenzie.parse_heureka("Výsledky dotazníka z Heureky - BATTERY PREDAJ", HEUREKA_BODY)
        self.assertEqual((p["stars"], p["order_id"], p["kind"]), (5, "2026900104", "dotaznik"))
        self.assertIn("Rýchle dodanie", p["text"]); self.assertTrue(p["text"].endswith(".")); self.assertIn("heureka.sk", p["url"])
        p2 = recenzie.parse_heureka("Súhrn výsledkov hodnotení z Heureky - BATTERY PREDAJ", HEUREKA_SUHRN)
        self.assertIsNone(p2["stars"]); self.assertIsNone(p2["text"])
        self.assertEqual(recenzie.parse_generic("Nová recenzia 4 z 5", "")["stars"], 4)
        self.assertEqual(recenzie.zdroj({"domain": "obchody.heureka.sk"}), "heureka"); self.assertEqual(recenzie.zdroj({"from_addr": "a@shoptet.sk"}), "shoptet")

    def test_recenzie_navrh_creates_draft_no_send(self):
        rid = self._mail(21, "info@heureka.sk", "Výsledky dotazníka z Heureky - BATTERY PREDAJ", body=HEUREKA_BODY)
        rid_s = self._mail(22, "info@heureka.sk", "Súhrn výsledkov hodnotení z Heureky - BATTERY PREDAJ", body=HEUREKA_SUHRN)
        res = {r["rowid"]: r for r in MR.run_user(1) if r["key"] == "recenzia-heureka-shoptet"}
        self.assertEqual(res[rid]["status"], "ok"); self.assertIn("návrh odpovede uložený", res[rid]["vysledok"])
        self.assertEqual(res[rid_s]["status"], "skipped")
        self.assertEqual(self.sent, [])                                                    # režim návrh NEODOSIELA
        drafts = self.conn.execute("SELECT * FROM reply_drafts WHERE user_id=1").fetchall()
        self.assertEqual(len(drafts), 1)
        d = drafts[0]
        self.assertEqual(d["to_addr"], "user_660bd@example-trade.example"); self.assertEqual(d["status"], "draft"); self.assertEqual(d["source"], "automation")
        self.assertTrue(d["subject"].startswith("Recenzia Heureka:")); self.assertIn("(5★)", d["subject"])
        self.assertIn("NAVRHOVANÁ ODPOVEĎ", d["body"]); self.assertIn("Rýchle dodanie", d["body"]); self.assertIn(reviews.SIGN, d["body"])
        self.assertIn("Objednávka: 2026900104", d["body"]); self.assertIn("kópia pre kontrolu: user_c5fea@gmail.com", d["body"])
        self.assertNotIn("Google", d["subject"]); self.assertIn("Heureka", d["body"])
        self.assertEqual(len(self.tg), 1); self.assertIn("Návrh odpovede na recenziu (Heureka", self.tg[0]); self.assertIn("Navrhnuté odpovede", self.tg[0])
        run = self._runs("recenzia-heureka-shoptet")[0]
        self.assertEqual([k["nazov"] for k in json.loads(run["kroky"])], ["rozpoznať", "návrh", "uložiť návrh"])
        self.assertNotIn("Rýchle dodanie", run["vysledok"] or "")                           # text recenzie nejde do behu

    def test_recenzie_auto_mode_path_uses_send(self):
        self.conn.execute("UPDATE mail_rules SET rezim='auto' WHERE nazov='recenzia-heureka-shoptet'"); self.conn.commit()
        self._mail(23, "info@heureka.sk", "Výsledky dotazníka z Heureky - BATTERY PREDAJ", body=HEUREKA_BODY)
        res = [r for r in MR.run_user(1) if r["key"] == "recenzia-heureka-shoptet"]
        self.assertEqual(res[0]["status"], "ok"); self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["to"], "user_660bd@example-trade.example"); self.assertEqual(self.sent[0]["cc"], "user_c5fea@gmail.com")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM reply_drafts").fetchone()[0], 0)

    # ── R3: webshop.gsc ───────────────────────────────────────────────────────
    def test_webshop_gsc_signal(self):
        rid = self._mail(30, "sc-noreply@google.com", "Nové príčiny brániace indexovaniu stránok na webe https://www.example-shop.example/")
        rid_i = self._mail(31, "sc-noreply@google.com", "Začnite s webom https://example-partner.example/ používať službu Search Console")
        rid_v = self._mail(32, "sc-noreply@google.com", "Výkon vášho vlastníctva https://www.example-shop.example/ vo Vyhľadávaní za október", acc="iny-ucet")
        res = {r["rowid"]: r for r in MR.run_user(1) if r["key"] == "gsc-mail"}
        self.assertEqual(res[rid]["status"], "ok"); self.assertEqual(res[rid_i]["status"], "skipped"); self.assertEqual(res[rid_v]["status"], "ok")   # rid_i = typ info → skipped
        sig = db.get_setting(self.conn, "signal.example-webshop.gsc-mail", 1)
        self.assertTrue(sig and sig.startswith("2026-") and "T" in sig and len(sig) == 19)   # ISO ako signal.py (timespec seconds)
        payload = json.loads(db.get_setting(self.conn, "signal.payload.example-webshop.gsc-mail", 1))
        self.assertEqual(len(payload), 2)
        typy = {p["rowid"]: (p["typ"], p["web"]) for p in payload}
        self.assertEqual(typy[rid], ("indexacia", "www.example-shop.example")); self.assertEqual(typy[rid_v], ("vykon", "www.example-shop.example"))
        self.assertTrue(all("@" not in (p["predmet"] or "") for p in payload))
        # 9. 11. 2026 20:40: web → projekt podľa mapy (TG): example-school.example → example-site, neznámy web → skipped bez signálu
        rid_n = self._mail(33, "sc-noreply@google.com", "Nové príčiny brániace indexovaniu stránok na webe example-school.example")
        rid_x = self._mail(34, "sc-noreply@google.com", "Nové príčiny brániace indexovaniu stránok na webe https://cudzi-web.sk/")
        res2 = {r["rowid"]: r for r in MR.run_user(1) if r["key"] == "gsc-mail"}
        self.assertEqual(res2[rid_n]["status"], "ok"); self.assertIn("example-site", res2[rid_n]["vysledok"])
        self.assertTrue(db.get_setting(self.conn, "signal.example-site.gsc-mail", 1))
        self.assertEqual(res2[rid_x]["status"], "skipped"); self.assertIn("bez projektu", res2[rid_x]["vysledok"])
        self.assertEqual(len(json.loads(db.get_setting(self.conn, "signal.payload.example-webshop.gsc-mail", 1))), 2)   # cudzí web nič nepridal webshopu
        cfg = {"web_projekty": {"example-shop.example": "example-webshop", "example-school.example": "example-site"}}
        self.assertEqual(webshop.web_projekt(cfg, "www.example-shop.example"), "example-webshop"); self.assertEqual(webshop.web_projekt(cfg, "m.example-school.example"), "example-site"); self.assertIsNone(webshop.web_projekt(cfg, "x.sk"))
        self.assertEqual(webshop.gsc_typ("Na webe https://x.sk/ boli zistené nové problémy (Štruktúrované dáta)"), "problemy")
        self.assertEqual(webshop.gsc_typ("Počet problémov, v prípade ktorých boli niektoré opravy neúspešné: Indexovanie"), "opravy")
        self.assertEqual(webshop.gsc_typ("Overujú sa vaše opravy problémov (Indexovanie stránok)"), "overenie")
        self.assertEqual(webshop.gsc_typ("Gratulujeme k dosiahnutiu 100 kliknutí"), "milnik")
        # neznáma rutina v registri → chyba (žiadny tichý zápis)
        with self.assertRaises(ValueError):
            webshop.zapis_signal(self.conn, webshop._config(self.conn), "neexistuje", {"rowid": 1})

    # ── R4: webshop.ads ───────────────────────────────────────────────────────
    def test_webshop_ads_csv_saved_and_signal(self):
        koren = helpers.prilohy_do_docasneho(self)   # 20. 11. 2026: stiahnuté prílohy testu nejdú do data/attachments inštalácie
        self._imap_res = {"body": "x", "snippet": "x", "attachments": [
            {"filename": "Výkonnosť kampane.csv", "mime_type": "text/csv", "size_bytes": 10, "content_id": None, "is_inline": 0, "payload": b"Campaign,Clicks\nA,1\n"},
            {"filename": "logo.png", "mime_type": "image/png", "size_bytes": 3, "content_id": "c1", "is_inline": 1, "payload": b"png"}]}
        rid = self._mail(40, "ads-account-noreply@google.com", "Váš prehľad zo služby Google Ads je pripravený: Výkonnosť kampane-example-shop1")
        res = [r for r in MR.run_user(1) if r["key"] == "ads-mail"]
        self.assertEqual(res[0]["status"], "ok"); self.assertEqual(self.fetched, ["<test-example-org-gmail-40@example.test>"])
        files = [os.path.join(dp, f) for dp, _, fs in os.walk(self.ads_dir) for f in fs]
        self.assertEqual(len(files), 1); self.assertTrue(os.path.basename(files[0]).startswith(f"{rid}-")); self.assertTrue(files[0].endswith(".csv"))
        self.assertIn("/2026-11/", files[0])
        with open(files[0], "rb") as f:
            self.assertEqual(f.read(), b"Campaign,Clicks\nA,1\n")
        self.assertEqual(self.conn.execute("SELECT attachments_fetched, attachment_count FROM emails WHERE rowid=?", (rid,)).fetchone()[:], (1, 2))
        self.assertEqual(sum(len(fs) for _, _, fs in os.walk(os.path.join(koren, "data", "attachments"))), 2)
        self.assertIsNotNone(db.get_setting(self.conn, "signal.example-webshop.ads-mail", 1))
        payload = json.loads(db.get_setting(self.conn, "signal.payload.example-webshop.ads-mail", 1))
        self.assertEqual(payload[0]["subory"], files)
        # prehľad bez CSV (len odkaz) → warn, bez signálu
        db.set_settings(self.conn, {"signal.example-webshop.ads-mail": ""}, 1)
        self._imap_res = {"body": "x", "snippet": "x", "attachments": []}
        rid2 = self._mail(41, "ads-account-noreply@google.com", "Váš prehľad zo služby Google Ads je pripravený: Konverzie-example-shop1")
        res = [r for r in MR.run_user(1) if r["key"] == "ads-mail"]
        self.assertEqual(res[0]["status"], "warn"); self.assertIn("bez CSV", res[0]["vysledok"])
        self.assertEqual(db.get_setting(self.conn, "signal.example-webshop.ads-mail", 1), None)   # "" = bez signálu
        # už stiahnuté prílohy bez CSV → pravidlo nesedí (has_attachment_ext), žiadny beh; iný predmet → nesedí subject_re
        rid3 = self._mail(42, "ads-account-noreply@google.com", "Váš prehľad zo služby Google Ads je pripravený: X"); self.conn.execute("UPDATE emails SET attachments_fetched=1 WHERE rowid=?", (rid3,))
        self._mail(43, "ads-account-noreply@google.com", "Dokončili ste overenie inzerenta"); self.conn.commit()
        self.assertEqual([r for r in MR.run_user(1) if r["key"] == "ads-mail"], [])
        self.assertEqual(len(self._runs("ads-mail")), 2)

    # ── R2: webshop.objednavka (REUSE objednavky_maily.spracuj_riadok) ───────
    def test_webshop_objednavka_merges_json(self):
        rid = self._mail(50, "obchod@example-shop.example", "[Example-shop.example] Objednávka 2026123456", body="Ďakujeme.\nCENA CELKOM: 1 234,50 €\n", date="Mon, 09 Nov 2026 08:00:00 +0100")
        res = [r for r in MR.run_user(1) if r["key"] == "objednavka-webshop"]
        self.assertEqual(res[0]["status"], "ok", res[0]); self.assertIn("2026123456", res[0]["vysledok"])
        out = os.path.join(self.projekt, "data", "objednavky", "predbezne-z-mailov.json")
        self.assertTrue(os.path.isfile(out))
        with open(out, encoding="utf-8") as f:
            j = json.load(f)
        self.assertEqual(j["objednavky"], [{"cislo": "2026123456", "den": "2026-11-09", "suma": 1234.5, "ucet": "example-org-gmail"}])
        self.assertIn("obchod@example-shop.example", j["zdroj"]); self.assertEqual(self.fetched, [])
        # druhý mail → zlúčenie (2 objednávky), zoradené podľa dňa; suma chýba a IMAP nič → warn
        self._imap_res = None
        self._mail(51, "obchod@example-shop.example", "[Example-shop.example] Objednávka 2026123400", body="bez sumy", date="Sun, 08 Nov 2026 08:00:00 +0100")
        res = [r for r in MR.run_user(1) if r["key"] == "objednavka-webshop"]
        self.assertEqual(res[0]["status"], "warn")
        with open(out, encoding="utf-8") as f:
            j = json.load(f)
        self.assertEqual([o["cislo"] for o in j["objednavky"]], ["2026123400", "2026123456"]); self.assertIsNone(j["objednavky"][0]["suma"])
        self.assertEqual(self.fetched, ["<test-example-org-gmail-51@example.test>"])
        # predmet bez čísla → skipped
        self._mail(52, "obchod@example-shop.example", "Objednávka – informácia", body="x")
        res = [r for r in MR.run_user(1) if r["key"] == "objednavka-webshop"]
        self.assertEqual(res[0]["status"], "skipped")

    # ── hook, trvanie, dry-run, manifest ─────────────────────────────────────
    def test_run_all_writes_ms_and_hook(self):
        from src.pipeline import run
        self._mail(60, "sc-noreply@google.com", "Nové príčiny brániace indexovaniu stránok na webe https://www.example-shop.example/")
        out = MR.run_all()
        self.assertEqual([r["status"] for r in out[1] if r["key"] == "gsc-mail"], ["ok"])
        ms = db.get_setting(self.conn, "mail_rules.last_ms", 1); self.assertTrue(ms is not None and ms.isdigit())
        self.assertTrue((db.get_setting(self.conn, "mail_rules.last_run", 1) or "").startswith("2026-"))
        run._run_mail_rules(1)                                                      # hook: bez výnimky, nič nové (dedup)
        self.assertEqual(len(self._runs("gsc-mail")), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM automation_runs WHERE status='running'").fetchone()[0], 0)

    def test_dry_run_and_manifest_pravidla_test(self):
        now = int(time.time())
        r1 = self._mail(70, "sc-noreply@google.com", "Nové príčiny brániace indexovaniu stránok na webe https://www.example-shop.example/", ts=now - 5 * 86400)
        self._mail(71, "sc-noreply@google.com", "Výkon vášho vlastníctva https://www.example-shop.example/ vo Vyhľadávaní za október", ts=now - 20 * 86400)
        A.beh_jednorazovo(self.conn, "gsc-mail", "ok", trigger_ref=f"mail:{r1}"); self.conn.commit()
        d = {x["nazov"]: x for x in MR.dry_run(self.conn, 1, dni=30)}
        self.assertEqual(len(d), 7); self.assertEqual((d["gsc-mail"]["zhoda"], d["gsc-mail"]["uz_spracovane"]), (2, 1)); self.assertEqual(d["ads-mail"]["zhoda"], 0)   # 10. 11. 2026: 7 pravidiel
        res = auto_man.handle("pravidla_test", {"dni": "7"}, self._ctx())
        self.assertTrue(res["ok"]); self.assertEqual(res["dni"], 7); self.assertEqual({x["nazov"]: x["zhoda"] for x in res["pravidla"]}["gsc-mail"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM automation_runs WHERE key='gsc-mail'").fetchone()[0], 1)   # dry-run nič nezapísal
        prav = auto_man.handle("pravidla", {}, self._ctx())["pravidla"]
        self.assertEqual(len(prav), 7); self.assertIsInstance(prav[0]["podmienky"], dict)


class TRegisterPocet(unittest.TestCase):
    def test_pocet_novych_v_registri(self):
        """A2: konštanta POCET_NOVYCH_V_REGISTRI = počet pravidiel, ktorých kľúč nie je v inventárnom seede (test_automatizacia s ňou počíta)."""
        import sqlite3
        from src.modules import automatizacia as A
        from src.store import db_schema_automatizacia as schema
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row; schema.ensure(c); A.seed(c)
        keys = {r[0] for r in c.execute("SELECT key FROM automations")}
        nove = {A.slug(s["nazov"]) for s in MR.DEFAULT_RULES} - keys
        self.assertEqual(len(nove), MR.POCET_NOVYCH_V_REGISTRI, sorted(nove))


if __name__ == "__main__":
    unittest.main()
