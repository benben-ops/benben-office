"""F6 — pravidlo pre Google recenzie (docs/REVIEWS-RULE.md). Tmp DB, žiadna sieť: odoslanie aj Telegram zachytené monkeypatchom, AI vypnuté."""
import unittest

from tests import helpers
from src.store import db
from src.modules import reviews, notify

SUBJ = "Používateľ {n} napísal recenziu na firmu Example Company - Autobatérie Banská Bystrica"
BODY_TEXT = """<https://business.google.com/n/1/reviews/AAA?fid=1>

Výborne, máte novú 5‑hviezdičkovú recenziu

Prečítať recenziu
<https://business.google.com/n/1/reviews/AAA?fid=2>

Tibor Hodosy

(Translated by Google) Fast delivery, good communication.

(Original)
Rýchle doručenie, dobrá komunikácia

Odpovedzte na recenziu
<https://business.google.com/n/1/reviews/AAA?fid=3>

Odpovedaním na recenzie dávate zákazníkom najavo, že si ceníte ich spätnú väzbu.
"""
BODY_NOTEXT = BODY_TEXT.replace("Tibor Hodosy", "Grx Bsk").replace(
    "(Translated by Google) Fast delivery, good communication.\n\n(Original)\nRýchle doručenie, dobrá komunikácia", "Tento používateľ odoslal len hodnotenie.")
BODY_LOW = BODY_NOTEXT.replace("5‑hviezdičkovú", "2‑hviezdičkovú").replace("Grx Bsk", "Jano Zlý").replace("Tento používateľ odoslal len hodnotenie.", "Batéria prišla neskoro.")


class T6Reviews(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("f6_reviews")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, acc_id="acc-r", user_id=1, email="me@example.test")
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")   # M5 (16. 11. 2026): kópia na vlastnú schránku je INTERNE len pri účte typu správca (ako naživo)
        from src.modules import actions
        self._acc = actions._accounts
        actions._accounts = lambda: {"acc-r": {"id": "acc-r", "email": "me@example.test"}}
        db.set_settings(self.conn, {"reviews.enabled": "1", "reviews.mode": "auto", "reviews.to_addr": "obchod@example.test",
                                    "reviews.cc_self": "1", "reviews.ai": "0"}, 1)
        self.conn.commit()
        self.sent, self.tg = [], []
        self._send, self._tg = reviews._send, notify.send_telegram
        reviews._send = lambda rowid, uid, body, subject, to_addr, cc: (self.sent.append({"rowid": rowid, "subject": subject, "body": body, "to": to_addr, "cc": cc}) or {"ok": True, "message_id": "<x>"})
        notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.tg.append(text) or True)

    def tearDown(self):
        from src.modules import actions
        reviews._send, notify.send_telegram, actions._accounts = self._send, self._tg, self._acc
        self.conn.close()

    def _seed(self, uid, name, body, unread=1):
        return helpers.seed_mail(self.conn, "acc-r", uid, user_id=1, from_addr=reviews.SENDER, subject=SUBJ.format(n=name), body=body, unread=unread)

    def test_parse(self):
        p = reviews.parse(SUBJ.format(n="Tibor"), BODY_TEXT)
        self.assertEqual((p["name"], p["stars"], p["text"]), ("Tibor Hodosy", 5, "Rýchle doručenie, dobrá komunikácia."))
        self.assertIn("/reviews/", p["url"])
        p2 = reviews.parse(SUBJ.format(n="Grx"), BODY_NOTEXT)
        self.assertEqual((p2["name"], p2["stars"], p2["text"]), ("Grx Bsk", 5, None))
        p3 = reviews.parse(SUBJ.format(n="Jano"), BODY_LOW)
        self.assertEqual((p3["name"], p3["stars"]), ("Jano Zlý", 2)); self.assertIn("neskoro", p3["text"])
        self.assertFalse(reviews.is_review("someone@google.com", SUBJ.format(n="X")))
        self.assertTrue(reviews.is_review(reviews.SENDER, SUBJ.format(n="X")))

    def test_compose_templates(self):
        r, src = reviews.compose({"name": "Grx", "stars": 5, "text": None}, self.conn)
        self.assertEqual(src, "template"); self.assertIn("päť hviezdičiek", r); self.assertTrue(r.endswith(reviews.SIGN))
        r, _ = reviews.compose({"name": "Tibor", "stars": 5, "text": "Rýchle doručenie."}, self.conn)
        self.assertIn("milé slová", r)
        r, _ = reviews.compose({"name": "Jano", "stars": 2, "text": "Neskoro."}, self.conn)
        self.assertIn("Mrzí nás", r); self.assertIn(reviews.CONTACT, r)

    def test_process_auto_cc_dedup_case_action(self):
        r1 = self._seed(1, "Tibor", BODY_TEXT); r2 = self._seed(2, "Grx", BODY_NOTEXT)
        mid = self.conn.execute("SELECT id FROM emails WHERE rowid=?", (r1,)).fetchone()[0]
        db.add_case_action(self.conn, 1, "google.com", mid, "reply", note="odpovedať"); self.conn.commit()
        res = reviews.process(1)
        self.assertEqual([x["ok"] for x in res], [True, True])
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[0]["to"], "obchod@example.test"); self.assertEqual(self.sent[0]["cc"], "me@example.test")
        self.assertTrue(self.sent[0]["subject"].startswith("Recenzia Google: Tibor Hodosy (5★)"))
        self.assertIn("NAVRHOVANÁ ODPOVEĎ", self.sent[0]["body"]); self.assertIn("Rýchle doručenie", self.sent[0]["body"])
        self.assertIn("kópia pre kontrolu: me@example.test", self.sent[0]["body"])
        st = self.conn.execute("SELECT status, note FROM case_actions WHERE email_id=?", (mid,)).fetchone()
        self.assertEqual(st["status"], "done"); self.assertIn("pravidlo recenzie", st["note"])
        self.assertEqual(len(self.tg), 2); self.assertIn("Tibor", self.tg[0])
        self.assertEqual(reviews.process(1), [])   # dedup
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(len(helpers.audit_rows(self.conn, action="review_reply_sent")), 2)

    def test_propose_mode_and_disabled(self):
        db.set_settings(self.conn, {"reviews.mode": "propose"}, 1); self.conn.commit()
        self._seed(3, "Tomáš", BODY_NOTEXT)
        res = reviews.process(1)
        self.assertEqual(len(self.sent), 0); self.assertEqual(len(self.tg), 1); self.assertIn("režim návrh", self.tg[0]); self.assertTrue(res[0]["ok"])
        db.set_settings(self.conn, {"reviews.enabled": "0", "reviews.mode": "auto"}, 1); self.conn.commit()
        self.assertEqual(reviews.process(1), [])

    def test_send_failure_is_audited(self):
        reviews._send = lambda *a, **k: {"ok": False, "error": "SMTP down"}
        self._seed(4, "Prokop", BODY_NOTEXT)
        res = reviews.process(1)
        self.assertFalse(res[0]["ok"]); self.assertIn("SMTP", res[0]["error"])
        self.assertIsNone(db.get_setting(self.conn, "reviews.sent.%d" % res[0]["rowid"], 1))
        rows = helpers.audit_rows(self.conn, action="review_reply_sent"); self.assertEqual(rows[-1]["ok"], 0)


if __name__ == "__main__":
    unittest.main()
