"""F1 komunikačný firewall (11. 11. 2026, plans/plan-komunikacny-firewall-v1-2026-11-11.md): všetko zakázané okrem skupín
AUTO / INTERNE / SYSTEM / JEDNORAZOVO; ľudský používateľ z UI vždy povolený. Dočasná DB (tests/_tmp/fw.db), žiadna sieť, žiadny claude.
Adresy: len z plánu (INTERNE defaulty) + testovacie (example.test, helka@gmail.com ako v test_f9_auto)."""
import datetime
import json
import unittest

from tests import helpers
from src.store import db
from src.modules import audit, case_auto, case_context, comm_firewall as fw, messages, roles, notify_matrix
from src.ai import orchestrator as orch, orchestrator_v6 as v6

U, H = 1, 3
CID = "helka@gmail.com"          # prípad s príznakom auto (freemail → prípad = adresa)
CHAT = 7000001                    # Telegram kontakt prípadu (case_parties tg:<id>)
CUDZI = "cudzi@example.test"
ACC_MAIL = "me@example.test"      # e-mail vlastného účtu → INTERNE
INT = "user_75991@example-trade.example"     # z comm.groups INTERNE.clenovia (plán v1)
CC_REQ = "user_c5fea@gmail.com"    # AUTO.cc_povinne


class TCommFirewall(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("fw")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka", CID, "x"))
        for uid in (U, H):
            self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, "msg"))
        roles.assign(self.conn, U, ["obchodnik", "admin"])
        notify_matrix.ensure_defaults(self.conn, U, "obchodnik")
        helpers.seed_account(self.conn, acc_id="acc-fw", user_id=U, email=ACC_MAIL)
        db.set_settings(self.conn, {"notify.telegram_chat_id": "1"}, U)   # admin chat
        case_context.set_party(self.conn, U, CID, "Helka", addresses=[CID, f"tg:{CHAT}"], role="účtovníčka", actor="test")
        case_context.set_party(self.conn, U, CUDZI, "Cudzí", addresses=[CUDZI, "tg:123456"], role="x", actor="test")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def _audit(self, action, target=None):
        q = "SELECT actor, detail FROM audit_log WHERE user_id=? AND action=?" + (" AND target=?" if target else "")
        return self.conn.execute(q, (U, action) + ((target,) if target else ())).fetchall()

    # ── skupiny ──
    def test_auto_allowed_and_cc_add(self):
        self.assertFalse(fw.check(self.conn, "claude-auto", "email", CID)["allowed"])   # bez príznaku auto = deny
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        r = fw.check(self.conn, "claude-auto", "email", CID)
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "AUTO"); self.assertEqual(r["cc_add"], [CC_REQ]); self.assertEqual(r["case_id"], CID)
        r2 = fw.check(self.conn, "claude-auto", "email", CID, cc=CC_REQ)
        self.assertTrue(r2["allowed"]); self.assertEqual(r2["cc_add"], [])
        r3 = fw.check(self.conn, "claude", "email", CID, cc=CUDZI)          # cudzia kópia = deny
        self.assertFalse(r3["allowed"]); self.assertIn("kópia", r3["reason"])
        rows = self._audit(fw.ALLOW, CID)
        self.assertEqual(len(rows), 2); self.assertIn("skupina=AUTO", rows[0]["detail"]); self.assertIn("cc_add=" + CC_REQ, rows[0]["detail"])
        self.assertEqual(len(self._audit(fw.DENY, CID)), 2)

    def test_cudzi_deny(self):
        r = fw.check(self.conn, "claude", "email", CUDZI)
        self.assertFalse(r["allowed"]); self.assertIsNone(r["group"]); self.assertIn(CUDZI, r["reason"]); self.assertIn("comm_ticket_set", r["reason"])
        self.assertEqual(fw.error_text(r)[:10], "firewall: ")
        d = self._audit(fw.DENY, CUDZI)
        self.assertEqual(len(d), 1); self.assertEqual(d[0]["actor"], "claude"); self.assertIn("stage=vykonanie", d[0]["detail"])
        self.assertFalse(fw.check(self.conn, "mcp", "email", CUDZI)["allowed"])   # mcp = Claude, nie človek

    def test_limit_40_deny(self):
        case_auto.set_auto(self.conn, U, CID, True, actor="test")
        for i in range(40):
            audit.log(self.conn, U, case_auto.ACTOR, "msg_send", CID, None, ok=True, detail=f"{i}")
        self.conn.commit()
        r = fw.check(self.conn, "claude-auto", "email", CID)
        self.assertFalse(r["allowed"]); self.assertEqual(r["group"], "AUTO"); self.assertIn("limit", r["reason"])

    def test_interne_allowed(self):
        r = fw.check(self.conn, "claude", "email", INT, cc=CC_REQ)
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "INTERNE")
        self.assertEqual(fw.check(self.conn, "claude", "email", ACC_MAIL)["group"], "INTERNE")   # vlastný účet
        r2 = fw.check(self.conn, "claude", "email", INT, cc=CUDZI)
        self.assertFalse(r2["allowed"]); self.assertIn(CUDZI, r2["reason"])

    def test_system_only_reviews(self):
        r = fw.check(self.conn, "reviews", "email", "user_660bd@example-trade.example", cc=ACC_MAIL, action="reviews")
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "SYSTEM")
        db.set_settings(self.conn, {"reviews.to_addr": "obchod@example.test"}, U)   # nastavená adresa recenzií = SYSTEM
        self.assertEqual(fw.check(self.conn, "reviews", "email", "obchod@example.test", action="reviews")["group"], "SYSTEM")
        self.assertFalse(fw.check(self.conn, "reviews", "email", "obchod@example.test", action="send_reply")["allowed"])   # iná akcia = nie
        self.assertFalse(fw.check(self.conn, "reviews", "email", CUDZI, action="reviews")["allowed"])

    def test_ticket_allowed_expired_limit(self):
        t = fw.ticket_set(self.conn, U, CUDZI, "nový dodávateľ", "claude")
        self.assertEqual(t["adresa"], CUDZI); self.assertEqual(len(fw.tickets(self.conn)), 1)
        r = fw.check(self.conn, "claude", "email", CUDZI, cc=INT)
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "JEDNORAZOVO")
        self.assertEqual(len(self._audit("comm_ticket_set", CUDZI)), 1)
        for _ in range(4):   # 1 už zapísané vyššie → 5 = limit
            fw.check(self.conn, "claude", "email", CUDZI)
        r = fw.check(self.conn, "claude", "email", CUDZI)
        self.assertFalse(r["allowed"]); self.assertIn("limit", r["reason"])
        past = (datetime.datetime.now() - datetime.timedelta(hours=1)).isoformat()
        db.set_settings(self.conn, {fw.TICKETS_KEY: json.dumps([{"adresa": CUDZI, "platnost_do": past, "dovod": "x", "vytvoril": "t"}])}, U)
        self.assertEqual(fw.tickets(self.conn), [])
        r = fw.check(self.conn, "claude", "email", CUDZI)
        self.assertFalse(r["allowed"]); self.assertIn("žiadnej povolenej skupine", r["reason"])

    def test_admin_ui_allowed(self):
        for actor in ("chat", "ui", "telegram"):
            r = fw.check(self.conn, actor, "email", CUDZI)
            self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "ADMIN")
        self.assertEqual(len(self._audit(fw.ALLOW, CUDZI)), 3)

    def test_tg_chat_auto_vs_cudzi(self):
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        r = fw.check(self.conn, "claude-auto", "tg", CHAT, case_id=CID)
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "AUTO"); self.assertEqual(r["cc_add"], [])
        r2 = fw.check(self.conn, "claude", "tg", 123456)          # kontakt prípadu bez auto
        self.assertFalse(r2["allowed"]); self.assertIn("123456", r2["reason"])
        self.assertFalse(fw.check(self.conn, "claude", "tg", 999)["allowed"])
        self.assertEqual(fw.check(self.conn, "system", "tg", "1", action="notify_admin")["group"], "SYSTEM")   # admin chat
        db.set_settings(self.conn, {"notify.telegram_chat_id": "555"}, H)
        self.assertEqual(fw.check(self.conn, "system", "tg", 555)["group"], "INTERNE")                        # chat používateľa služby
        self.assertTrue(fw.check(self.conn, "system", "tg", 555, action="notify_admin")["allowed"])          # notify inému používateľovi

    def test_config_invalid_deny(self):
        db.set_settings(self.conn, {fw.GROUPS_KEY: "{nie json"}, U)
        r = fw.check(self.conn, "claude", "email", INT)
        self.assertFalse(r["allowed"]); self.assertIn("neplatná konfigurácia comm.groups", r["reason"])
        db.set_settings(self.conn, {fw.GROUPS_KEY: "", fw.FIREWALL_KEY: '{"default": "allow", "log": true}'}, U)
        self.assertEqual(fw.check(self.conn, "claude", "email", CUDZI)["group"], "DEFAULT")

    # ── zapojenie do orchestrátorov ──
    def test_orchestrator_send_reply(self):
        rid = helpers.seed_mail(self.conn, "acc-fw", 11, user_id=U, from_addr=CID, subject="Faktúry", body="x")
        r = v6.run_action(self.conn, U, "send_reply", {"rowid": rid, "body": "Dobrý deň"}, actor="claude-auto")
        self.assertFalse(r["ok"]); self.assertTrue(r["error"].startswith("firewall: "), r)
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        r = v6.run_action(self.conn, U, "send_reply", {"rowid": rid, "body": "Dobrý deň"}, actor="claude-auto")
        self.assertTrue(r["ok"], r)
        args = json.loads(self.conn.execute("SELECT args FROM chat_proposals WHERE token=?", (r["proposal"]["token"],)).fetchone()["args"])
        self.assertEqual(args.get("cc"), CC_REQ)   # povinná kópia doplnená do návrhu
        self.assertTrue(self._audit(fw.ALLOW, CID)[-1]["detail"].startswith("stage=navrh skupina=AUTO"))
        r = v6.run_action(self.conn, U, "send_reply", {"rowid": rid, "body": "x", "to_addr": CUDZI}, actor="claude")
        self.assertFalse(r["ok"]); self.assertIn("firewall", r["error"])
        self.assertTrue(v6.run_action(self.conn, U, "send_reply", {"rowid": rid, "body": "x", "to_addr": CUDZI}, actor="chat")["ok"])   # človek z UI
        r = v6.run_action(self.conn, U, "forward", {"rowid": rid, "to_addr": CUDZI, "note": "fyi"}, actor="claude")
        self.assertFalse(r["ok"]); self.assertIn("firewall", r["error"])
        self.assertTrue(v6.run_action(self.conn, U, "forward", {"rowid": rid, "to_addr": INT, "cc": CC_REQ}, actor="claude")["ok"])

    def test_orchestrator_tg_send_and_msg_send(self):
        r = v6.run_action(self.conn, U, "tg_send", {"case_id": CID, "text": "ahoj"}, actor="claude-auto")
        self.assertFalse(r["ok"]); self.assertIn("firewall", r["error"])
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        self.assertTrue(v6.run_action(self.conn, U, "tg_send", {"case_id": CID, "text": "ahoj"}, actor="claude-auto")["ok"])
        r = v6.run_action(self.conn, U, "tg_send", {"case_id": CUDZI, "text": "ahoj"}, actor="claude")
        self.assertFalse(r["ok"]); self.assertIn("firewall", r["error"])
        tid = messages.create_thread(self.conn, H, [U], "Test"); self.conn.commit()   # vlákno Helka ↔ admin → prípad CID
        self.assertEqual(self.conn.execute("SELECT case_id FROM msg_threads WHERE id=?", (tid,)).fetchone()["case_id"], CID)
        self.assertTrue(v6.run_action(self.conn, U, "msg_send", {"thread_id": tid, "body": "ok"}, actor="claude-auto")["ok"])
        case_auto.set_auto(self.conn, U, CID, False, actor="test"); self.conn.commit()
        r = v6.run_action(self.conn, U, "msg_send", {"thread_id": tid, "body": "ok"}, actor="claude")
        self.assertFalse(r["ok"]); self.assertIn("firewall", r["error"])

    def test_ticket_action_and_confirm(self):
        r = v6.run_action(self.conn, U, "comm_ticket_set", {"adresa": CUDZI, "dovod": "ponuka"}, actor="claude")
        self.assertTrue(r["ok"], r); self.assertEqual(r["kind"], "write")
        self.conn.commit()
        c = orch.confirm_action(U, r["proposal"]["token"], actor="claude")   # O6 (30. 11. 2026): lístok navrhnutý AI si AI sama nepotvrdí
        self.assertFalse(c["ok"]); self.assertIn("overeným pôvodom", c["error"])
        self.assertFalse(fw.check(self.conn, "claude", "email", CUDZI)["allowed"])
        c = helpers.potvrd_ako_clovek(U, r["proposal"]["token"])             # správca v aplikácii
        self.assertTrue(c["ok"], c); self.assertEqual(c["result"]["result"]["adresa"], CUDZI)
        self.assertEqual(fw.check(self.conn, "claude", "email", CUDZI)["group"], "JEDNORAZOVO")
        self.assertFalse(v6.run_action(self.conn, H, "comm_ticket_set", {"adresa": CUDZI}, actor="chat")["ok"])   # len admin


if __name__ == "__main__":
    unittest.main()
