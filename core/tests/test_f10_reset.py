"""F10 (6. 10. 2026) — „Zabudol som heslo": plans/plan-zabudnute-heslo-v1.md.
Unit testy modulu auth (tmp DB, bez IMAP/SMTP, bez servera): token platný / expirovaný / jednorazový, neexistujúci
e-mail = ok bez tokenu, účet bez hesla (pozvánka) = bez tokenu, nové heslo prihlási a staré sessions zmiznú,
krátke heslo odmietnuté. HTTP endpointy sú tenké obaly (app.py) — overené ručne po nasadení (curl + reálny mail)."""
import unittest
from datetime import datetime, timezone, timedelta

from tests import helpers
from src.store import db
from src.modules import auth

ADMIN = ("f10-admin@test.local", "admin-heslo-1234")
USER = ("f10-user@test.local", "user-heslo-12345")


class T10Reset(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("f10_reset")
        self.conn = helpers.init_db_isolated()
        a = auth.register("F10 Admin", *ADMIN)
        u = auth.register("F10 User", *USER, by_admin_user_id=a["user_id"])
        self.admin_id, self.user_id = a["user_id"], u["user_id"]

    def tearDown(self):
        self.conn.close()

    def test_a_unknown_email_and_no_password_account_give_no_token(self):
        self.assertEqual(auth.create_reset(self.conn, "nikto@test.local"), {"ok": True, "sent": False})
        self.assertEqual(auth.create_reset(self.conn, "bez-zavinaca"), {"ok": True, "sent": False})
        inv = auth.create_invite(self.conn, "Pozvaný", "pozvany@test.local", self.admin_id)
        self.assertTrue(inv["ok"])
        self.assertFalse(auth.create_reset(self.conn, "pozvany@test.local")["sent"], "účet bez hesla (pozvánka) → bez reset tokenu")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM settings WHERE key='reset.token'").fetchone())

    def test_b_happy_path_sets_password_and_kills_old_sessions(self):
        old1 = auth.create_session(self.conn, self.user_id)
        old2 = auth.create_session(self.conn, self.user_id)
        r = auth.create_reset(self.conn, "  F10-User@test.local ")   # normalizácia e-mailu
        self.assertTrue(r["sent"]); self.assertEqual(r["user_id"], self.user_id); self.assertGreaterEqual(len(r["token"]), 40)
        look = auth.reset_lookup(self.conn, r["token"])
        self.assertEqual((look["ok"], look["email"]), (True, USER[0]))
        self.assertEqual(auth.reset_set_password(self.conn, r["token"], "kratke")["error"], "heslo musí mať aspoň 8 znakov")
        res = auth.reset_set_password(self.conn, r["token"], "nove-heslo-9876")
        self.assertTrue(res["ok"]); self.assertEqual(res["user"]["email"], USER[0])
        self.assertIsNone(auth.get_session_user(self.conn, old1), "staré sessions zrušené")
        self.assertIsNone(auth.get_session_user(self.conn, old2))
        self.assertEqual(auth.get_session_user(self.conn, res["token"])["id"], self.user_id, "nová session platí")
        self.assertFalse(auth.login(USER[0], USER[1])["ok"], "staré heslo neplatí")
        self.assertTrue(auth.login(USER[0], "nove-heslo-9876")["ok"], "nové heslo platí")
        self.assertFalse(auth.reset_lookup(self.conn, r["token"])["ok"], "token je jednorazový")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM settings WHERE user_id=? AND key LIKE 'reset.%'", (self.user_id,)).fetchone())

    def test_c_expired_and_bad_tokens(self):
        self.assertFalse(auth.reset_lookup(self.conn, "")["ok"])
        self.assertFalse(auth.reset_lookup(self.conn, "x" * 50)["ok"])
        r = auth.create_reset(self.conn, USER[0])
        past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.set_settings(self.conn, {"reset.expires": past}, self.user_id); self.conn.commit()
        self.assertIn("vypršala", auth.reset_lookup(self.conn, r["token"])["error"])
        self.assertFalse(auth.reset_set_password(self.conn, r["token"], "nove-heslo-9876")["ok"])
        self.assertTrue(auth.login(USER[0], USER[1])["ok"], "po neúspešnom resete pôvodné heslo platí")
        r2 = auth.create_reset(self.conn, USER[0])   # nová žiadosť prepíše starý token
        self.assertNotEqual(r2["token"], r["token"])
        self.assertTrue(auth.reset_lookup(self.conn, r2["token"])["ok"])
        self.assertFalse(auth.reset_lookup(self.conn, r["token"])["ok"], "starý token po novej žiadosti neplatí")


if __name__ == "__main__":
    unittest.main()
