"""F12 (12. 10. 2026): režim Telegram kanála „lokálne mostom" (plán telegram-business-most/docs/plan-ziak-damius-v1) —
tg_mode local: tg_in archivuje bez udalosti/Auto; tg_record_sent archivuje odpoveď mosta (idempotentne); scope telegram."""
import json
import unittest

from tests import helpers
from src.store import db
from src.modules import notify, roles, notify_matrix, case_auto, case_context, messages_tg, api_tokens
from src.ai import orchestrator_v6 as v6
from src.ai import orchestrator as orch

U = 1
CID = "damius"
CHAT = 424242


class T12TgLocal(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t12")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (U, "msg"))
        roles.assign(self.conn, U, ["obchodnik", "admin"])
        notify_matrix.ensure_defaults(self.conn, U, "obchodnik")
        db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": "1", "notify.claude_buttons": "1"}, U)
        db.upsert_case(self.conn, CID, {"kind": "domain", "title": "Damius – žiak 9. ročníka", "watched": 1}, user_id=U)
        case_context.set_party(self.conn, U, CID, "Damius", addresses=[f"tg:{CHAT}"], role="žiak", actor="test")
        self.conn.commit()
        self.sent_tg = []
        self._orig = notify.send_telegram
        notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.sent_tg.append((user_id, text)) or True)

    def tearDown(self):
        notify.send_telegram = self._orig
        self.conn.close()

    def test_t12_1_mode_set_get(self):
        self.assertEqual(messages_tg.get_tg_mode(self.conn, U, CID), "service")
        messages_tg.set_tg_mode(self.conn, U, CID, "local", actor="test"); self.conn.commit()
        self.assertEqual(messages_tg.get_tg_mode(self.conn, U, CID), "local")
        messages_tg.set_tg_mode(self.conn, U, CID, "service", actor="test"); self.conn.commit()
        self.assertEqual(messages_tg.get_tg_mode(self.conn, U, CID), "service")
        with self.assertRaises(ValueError):
            messages_tg.set_tg_mode(self.conn, U, CID, "auto")

    def test_t12_2_local_in_no_event(self):
        messages_tg.set_tg_mode(self.conn, U, CID, "local", actor="test"); self.conn.commit()
        r = messages_tg.record_in(self.conn, U, CHAT, 11, "Ahoj, čo sú to zlomky?", sender_name="Damius"); self.conn.commit()
        self.assertEqual((r["case_id"], r["mode"], r["auto"]), (CID, "local", False))
        self.assertEqual(self.sent_tg, [])                                        # žiadne upozornenie centrále
        self.assertFalse((db.get_setting(self.conn, case_auto.PENDING_PREFIX + CID, U) or "").strip())
        m = self.conn.execute("SELECT kind, direction, ext_ref FROM msg_messages WHERE id=?", (r["msg_id"],)).fetchone()
        self.assertEqual((m["kind"], m["direction"], m["ext_ref"]), ("telegram", "in", f"tg:{CHAT}:11"))
        # režim service → udalosť ako doteraz
        messages_tg.set_tg_mode(self.conn, U, CID, "service", actor="test"); self.conn.commit()
        r2 = messages_tg.record_in(self.conn, U, CHAT, 12, "a percentá?", sender_name="Damius"); self.conn.commit()
        self.assertEqual(r2["mode"], "service"); self.assertTrue(self.sent_tg)

    def test_t12_3_record_sent_idempotent(self):
        r = messages_tg.record_sent_result(self.conn, U, CHAT, "Zlomok je časť celku…", message_id=501, label="Darko · opus"); self.conn.commit()
        self.assertEqual(r["case_id"], CID); mid = r["msg_id"]
        m = self.conn.execute("SELECT direction, ext_ref, body, meta FROM msg_messages WHERE id=?", (mid,)).fetchone()
        self.assertEqual((m["direction"], m["ext_ref"]), ("out", f"tgout:{CHAT}:501"))
        self.assertIn("[Darko · opus]", m["body"]); self.assertEqual(json.loads(m["meta"])["actor"], "tg-most")
        r2 = messages_tg.record_sent_result(self.conn, U, CHAT, "Zlomok je časť celku…", message_id=501); self.conn.commit()
        self.assertEqual(r2["msg_id"], mid)                                        # duplicita = ten istý záznam
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM msg_messages WHERE ext_ref=?", (f"tgout:{CHAT}:501",)).fetchone()[0], 1)
        self.assertIsNone(messages_tg.record_sent_result(self.conn, U, 999, "x", message_id=1)["case_id"])

    def test_t12_4_actions_and_scope(self):
        for n in ("tg_record_sent", "case_tg_mode_set"):
            self.assertIn(n, orch.ALLOWED_ACTIONS)
        r = v6.run_action(self.conn, U, "case_tg_mode_set", {"case_id": CID, "mode": "local"}, actor="mcp")
        self.assertTrue(r["ok"]); c = helpers.potvrd_ako_clovek(U, r["proposal"]["token"], actor="mcp"); self.assertTrue(c.get("ok"), c)   # A9 (1. 12. 2026): odovzdanie rozhovoru mostu (local) potvrdí len človek
        self.assertEqual(messages_tg.get_tg_mode(self.conn, U, CID), "local")
        r = v6.run_action(self.conn, U, "tg_record_sent", {"chat_id": CHAT, "message_id": 7, "text": "cez akciu", "label": "Darko"}, actor="tg-most")
        self.assertTrue(r["ok"]); c = orch.confirm_action(U, r["proposal"]["token"], actor="tg-most"); self.assertTrue(c.get("ok"), c)
        from src.api import routes_v6b
        self.assertIn("tg_record_sent", routes_v6b.TELEGRAM_ACTIONS); self.assertNotIn("case_tg_mode_set", routes_v6b.TELEGRAM_ACTIONS)
        self.assertEqual(api_tokens.norm_scopes(["telegram"]), ["read", "telegram"])


if __name__ == "__main__":
    unittest.main()
