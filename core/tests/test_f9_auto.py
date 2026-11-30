"""T9 — F9 príznak „auto" (plans/plan-chat-office-v4.md, 5. 10. 2026): zoznam auto prípadov, chat správa od auto osoby →
Telegram so „🤖 Auto:" prefixom + pending, kontrola limitu 40/deň a prednosti človeka (P3), log_reply ruší pending,
fallback 60 min (P9), vypnutie zruší pending, akcie orchestrátora (check read, set/log write len admin), routa /api/case/auto.
Dočasná DB, žiadna sieť, žiadny claude."""
import json
import time
import unittest

from tests import helpers
from src.store import db
from src.modules import messages, notify, roles, notify_matrix, case_auto, audit
from src.ai import orchestrator_v6 as v6
from src.api import routes_cases

U, H = 1, 3
CID = "helka@gmail.com"


class FakeHandler:
    def __init__(self, user, path):
        self.user, self.path, self.sent, self.headers = user, path, None, {}

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


class T9Auto(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t9")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka", CID, "x"))
        for uid in (U, H):
            self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, "msg"))
        roles.assign(self.conn, U, ["obchodnik", "admin"])
        notify_matrix.ensure_defaults(self.conn, U, "obchodnik")
        db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": "1", "notify.claude_buttons": "1"}, U)
        self.conn.commit()
        self.sent_tg = []
        self._orig = notify.send_telegram
        notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.sent_tg.append((user_id, text, kw.get("reply_markup"))) or True)

    def tearDown(self):
        notify.send_telegram = self._orig
        self.conn.close()

    def _thread(self):
        tid = messages.create_thread(self.conn, H, [U], "Test")
        self.conn.commit()
        return tid

    def test_t9_1_flag_signal_and_pending(self):
        self.assertFalse(case_auto.is_auto(self.conn, CID))
        tid = self._thread()
        messages.send(self.conn, H, tid, "ahoj bez auto"); self.conn.commit()
        self.assertTrue(self.sent_tg and not self.sent_tg[-1][1].startswith("🤖"))
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        self.assertEqual(case_auto.list_auto(self.conn), [CID])
        messages.send(self.conn, H, tid, "ahoj s auto"); self.conn.commit()
        self.assertTrue(self.sent_tg[-1][1].startswith("🤖 Auto: " + CID))
        self.assertTrue((db.get_setting(self.conn, case_auto.PENDING_PREFIX + CID, U) or "").strip())
        kb = case_auto.keyboard(CID)
        self.assertIn("⏸ Vypni auto helka", kb["keyboard"][0][0]["text"])

    def test_t9_2_check_limit_and_human(self):
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        c = case_auto.check(self.conn, CID)
        self.assertTrue(c["allowed"]); self.assertEqual(c["count_today"], 0); self.assertEqual(c["limit"], 40)
        for i in range(40):
            audit.log(self.conn, U, case_auto.ACTOR, "msg_send", CID, None, ok=True, detail=f"{i}")
        self.conn.commit()
        c = case_auto.check(self.conn, CID)
        self.assertFalse(c["allowed"]); self.assertIn("limit", c["reason"]); self.assertEqual(c["count_today"], 40)
        db.set_settings(self.conn, {case_auto.LIMIT_KEY: "50"}, U); self.conn.commit()
        self.assertTrue(case_auto.check(self.conn, CID)["allowed"])
        # P3: admin odpovedal ručne v hlavnom vlákne → nie
        tid = self._thread()
        messages.send(self.conn, H, tid, "otázka"); messages.send(self.conn, U, tid, "ručná odpoveď admina"); self.conn.commit()
        c = case_auto.check(self.conn, CID)
        self.assertTrue(c["human_replied"]); self.assertFalse(c["allowed"])
        messages.send(self.conn, H, tid, "ďalšia otázka"); self.conn.commit()
        self.assertTrue(case_auto.check(self.conn, CID)["allowed"])

    def test_t9_3_log_reply_fallback_and_off(self):
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        # fallback: pending staršie než 60 min bez odpovede → upozornenie (pred akoukoľvek auto odpoveďou)
        db.set_settings(self.conn, {case_auto.PENDING_PREFIX + CID: str(int(time.time()) - 4000)}, U); self.conn.commit()
        sent = []
        self.assertEqual(case_auto.tick(U, send_fn=lambda t: sent.append(t)), 1)
        self.assertTrue(sent and "neodišla do 60 min" in sent[0])
        c2 = db.get_conn(); self.assertFalse((db.get_setting(c2, case_auto.PENDING_PREFIX + CID, U) or "").strip()); c2.close()
        # auto odpoveď (e-mail) → audit + zrušenie pending; ďalší tick už nič neposiela
        case_auto.mark_pending(self.conn, CID); self.conn.commit()
        n = case_auto.log_reply(self.conn, U, CID, "email", "<mid@x>", "odpoveď"); self.conn.commit()
        self.assertEqual(n, 1)
        self.assertFalse((db.get_setting(self.conn, case_auto.PENDING_PREFIX + CID, U) or "").strip())
        db.set_settings(self.conn, {case_auto.PENDING_PREFIX + CID: str(int(time.time()) - 4000)}, U); self.conn.commit()
        self.assertEqual(case_auto.tick(U, send_fn=lambda t: sent.append(t)), 0)   # odpoveď po pending čase existuje → len zruší
        # vypnutie zruší príznak aj pending
        case_auto.mark_pending(self.conn, CID); case_auto.set_auto(self.conn, U, CID, False, actor="test"); self.conn.commit()
        self.assertFalse(case_auto.is_auto(self.conn, CID))
        self.assertFalse((db.get_setting(self.conn, case_auto.PENDING_PREFIX + CID, U) or "").strip())

    def test_t9_4_actions_and_route(self):
        r = v6.run_action(self.conn, U, "case_auto_check", {"case_id": CID}, actor="claude")
        self.assertTrue(r["ok"]); self.assertFalse(r["result"]["allowed"])
        r = v6.run_action(self.conn, H, "case_auto_set", {"case_id": CID, "on": True}, actor="claude")
        self.assertFalse(r.get("ok"))   # len admin
        r = v6.run_action(self.conn, U, "case_auto_set", {"case_id": CID, "on": True}, actor="claude")
        self.assertTrue(r["ok"]); self.assertEqual(r["kind"], "write")
        # routa: user → 403, admin → zapne
        db.add_case = getattr(db, "add_case", None)
        self.conn.execute("INSERT OR IGNORE INTO cases(id, user_id, kind, level, created_at) VALUES (?,?,?,?,?)", (CID, U, "email", 1, int(time.time()))) if self._has_cases() else None
        self.conn.commit()
        if db.get_case(self.conn, CID, U) is not None:
            h = FakeHandler({"id": H, "role": "user"}, "/api/case/auto")
            self.assertTrue(routes_cases.handle_post(h, "/api/case/auto", {"case_id": CID, "on": True}))
            self.assertIn(h.sent[0], (403, 404))
            h = FakeHandler({"id": U, "role": "admin"}, "/api/case/auto")
            self.assertTrue(routes_cases.handle_post(h, "/api/case/auto", {"case_id": CID, "on": True}))
            self.assertEqual(h.sent[0], 200); self.assertTrue(h.sent[1]["auto"])

    def _has_cases(self):
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(cases)")]
        return {"id", "user_id", "kind", "level", "created_at"} <= set(cols)


if __name__ == "__main__":
    unittest.main()
