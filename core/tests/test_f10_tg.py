"""F10 (12. 10. 2026): Telegram ako tretí kanál prípadu — messages_tg (tg_in / tg_send / outbox), model per prípad, scope telegram."""
import json
import unittest

from tests import helpers
from src.store import db
from src.modules import notify, roles, notify_matrix, case_auto, case_context, messages_tg, api_tokens
from src.ai import orchestrator_v6 as v6
from src.ai import orchestrator as orch

U = 1
CID = "user_670c0@example-trade.example"
CHAT = 100000004


class T10Tg(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t10")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (U, "msg"))
        roles.assign(self.conn, U, ["obchodnik", "admin"])
        notify_matrix.ensure_defaults(self.conn, U, "obchodnik")
        db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": "1", "notify.claude_buttons": "1"}, U)
        case_context.set_party(self.conn, U, CID, "Lidka", addresses=[CID, f"tg:{CHAT}"], role="predajňa", actor="test")
        self.conn.commit()
        self.sent_tg = []
        self._orig = notify.send_telegram
        notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.sent_tg.append((user_id, text)) or True)

    def tearDown(self):
        notify.send_telegram = self._orig
        self.conn.close()

    def test_t10_1_lookup_and_record_in(self):
        self.assertEqual(messages_tg.contact_case(self.conn, U, CHAT)["case_id"], CID)
        self.assertIsNone(messages_tg.contact_case(self.conn, U, 123))
        r = messages_tg.record_in(self.conn, U, CHAT, 501, "Dobrý deň, máte YTX12 na sklade?", sender_name="Lidka"); self.conn.commit()
        self.assertEqual(r["case_id"], CID); self.assertFalse(r["auto"]); self.assertFalse(r["duplicate"])
        m = self.conn.execute("SELECT kind, direction, ext_ref, body FROM msg_messages WHERE id=?", (r["msg_id"],)).fetchone()
        self.assertEqual((m["kind"], m["direction"], m["ext_ref"]), ("telegram", "in", f"tg:{CHAT}:501"))
        self.assertIn("📱 Telegram (prijatá)", m["body"]); self.assertIn("YTX12", m["body"])
        self.assertTrue(self.sent_tg and self.sent_tg[-1][1].startswith("📱 Telegram od Lidka"))
        # duplicita podľa ext_ref
        r2 = messages_tg.record_in(self.conn, U, CHAT, 501, "znova"); self.conn.commit()
        self.assertTrue(r2["duplicate"])
        # chat bez prípadu
        self.assertIsNone(messages_tg.record_in(self.conn, U, 999, 1, "x")["case_id"])

    def test_t10_2_auto_signal_and_pending(self):
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        r = messages_tg.record_in(self.conn, U, CHAT, 502, "auto?"); self.conn.commit()
        self.assertTrue(r["auto"]); self.assertTrue(self.sent_tg[-1][1].startswith("🤖 Auto: "))
        self.assertTrue((db.get_setting(self.conn, case_auto.PENDING_PREFIX + CID, U) or "").strip())

    def test_t10_3_send_outbox_ack_and_counts(self):
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        s = messages_tg.send(self.conn, U, CID, "Áno, YTX12 máme skladom.", actor="claude-auto"); self.conn.commit()
        self.assertEqual(s["chat_id"], CHAT)
        pulled = messages_tg.outbox_pull(self.conn, U)["items"]
        self.assertEqual([p["id"] for p in pulled], [s["outbox_id"]]); self.assertEqual(pulled[0]["chat_id"], CHAT)
        self.assertEqual(case_auto.count_today(self.conn, CID), 1)          # tg_send sa počíta do auto limitu
        self.assertFalse(case_auto.human_replied(self.conn, CID))          # odchádzajúca správa od claude-auto nie je ručná
        body = self.conn.execute("SELECT body FROM msg_messages WHERE id=?", (s["msg_id"],)).fetchone()["body"]
        self.assertIn("⏳ čaká na doručenie", body)
        a = messages_tg.outbox_ack(self.conn, U, s["outbox_id"], message_id=777); self.conn.commit()
        self.assertTrue(a["sent"]); self.assertEqual(messages_tg.outbox_pull(self.conn, U)["items"], [])
        body = self.conn.execute("SELECT body, meta FROM msg_messages WHERE id=?", (s["msg_id"],)).fetchone()
        self.assertNotIn("⏳", body["body"]); self.assertEqual(json.loads(body["meta"])["message_id"], 777)
        # ručná odpoveď admina z UI cez Telegram = prednosť človeka
        messages_tg.send(self.conn, U, CID, "Ozvem sa osobne.", actor="ui"); self.conn.commit()
        self.assertTrue(case_auto.human_replied(self.conn, CID))
        # chyba doručenia ostáva vo fronte
        s3 = messages_tg.send(self.conn, U, CID, "tretia", actor="ui"); self.conn.commit()
        messages_tg.outbox_ack(self.conn, U, s3["outbox_id"], error="Bad Request: chat not found"); self.conn.commit()
        self.assertEqual(len(messages_tg.outbox_pull(self.conn, U)["items"]), 2)
        with self.assertRaises(ValueError):
            messages_tg.send(self.conn, U, "nikto@firma.test", "x")

    def test_t10_4_model_and_actions_registry(self):
        self.assertIsNone(messages_tg.get_model(self.conn, U, CID))
        messages_tg.set_model(self.conn, U, CID, "opus", actor="test"); self.conn.commit()
        self.assertEqual(messages_tg.get_model(self.conn, U, CID), "opus")
        with self.assertRaises(ValueError):
            messages_tg.set_model(self.conn, U, CID, "gpt")
        for n in ("tg_case_lookup", "tg_in", "tg_send", "tg_outbox_pull", "tg_outbox_ack", "case_model_set"):
            self.assertIn(n, orch.ALLOWED_ACTIONS)
        r = v6.run_action(self.conn, U, "tg_case_lookup", {"chat_id": CHAT}, actor="mcp")
        self.assertTrue(r["ok"]); self.assertEqual(r["result"]["case_id"], CID)
        r = v6.run_action(self.conn, U, "tg_in", {"chat_id": CHAT, "message_id": 9, "text": "cez akciu"}, actor="mcp")
        self.assertTrue(r["ok"]); self.assertEqual(r["kind"], "write"); self.assertIn("token", r["proposal"])
        c = orch.confirm_action(U, r["proposal"]["token"], actor="mcp")
        self.assertTrue(c.get("ok"), c)
        r = v6.run_action(self.conn, U, "case_auto_log", {"case_id": CID, "channel": "telegram", "ref": "tg:1", "summary": "x"}, actor="claude-auto")
        self.assertTrue(r["ok"])

    def test_t10_5_scope_telegram(self):
        self.assertEqual(api_tokens.norm_scopes(["telegram"]), ["read", "telegram"])
        t = api_tokens.create(self.conn, U, "most", ["telegram"]); self.conn.commit()
        uid, scopes = api_tokens.verify(self.conn, t["token"])
        self.assertEqual((uid, scopes), (U, ["read", "telegram"]))
        from src.api import routes_v6b
        self.assertIn("tg_in", routes_v6b.TELEGRAM_ACTIONS); self.assertNotIn("tg_send", routes_v6b.TELEGRAM_ACTIONS)


if __name__ == "__main__":
    unittest.main()
