"""T8 — F8 Správy (chat-office): schéma + modul msg, vlákno admin ↔ user (väzba na prípad), odoslanie, neprečítané,
udalosť new_msg_watch/new_msg_case pre admina (Telegram zachytený monkeypatchom), akcia „odpovedať", prílohy (whitelist,
limit, obsah), peer_to_peer, routy cez FakeHandler. Dočasná DB, žiadna sieť, žiadny claude."""
import json
import os
import unittest

from tests import helpers
from src.store import db
from src.modules import messages, notify, policy, roles, notify_matrix
from src.api import routes_msg

U, H = 1, 3   # admin, používateľ (Helka)


class FakeHandler:
    def __init__(self, user, path):
        self.user, self.path, self.sent, self.headers = user, path, None, {}

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


def _get(user, path):
    h = FakeHandler(user, path); assert routes_msg.handle_get(h, path.split("?")[0]); return h.sent


def _post(user, path, payload):
    h = FakeHandler(user, path); assert routes_msg.handle_post(h, path, payload); return h.sent


class T8Messages(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t8")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka", "helka@gmail.com", "x"))
        self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (H, "msg"))
        self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (U, "msg"))
        roles.assign(self.conn, U, ["obchodnik", "admin"])
        notify_matrix.ensure_defaults(self.conn, U, "obchodnik")
        self.conn.commit()
        self.sent_tg = []
        self._orig = notify.send_telegram
        notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.sent_tg.append((user_id, text)) or True)
        db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": "1"}, U); self.conn.commit()

    def tearDown(self):
        notify.send_telegram = self._orig
        self.conn.close()

    def test_t8_1_schema_and_module(self):
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'msg_%'")}
        self.assertTrue({"msg_threads", "msg_members", "msg_messages", "msg_attachments"} <= names)
        self.assertTrue(messages.has_module(self.conn, U))
        self.assertTrue(messages.peer_allowed(self.conn, U, H))

    def test_t8_2_thread_case_link_and_send(self):
        tid = messages.create_thread(self.conn, H, [U], "Ahoj")
        t = messages.thread_row(self.conn, tid)
        self.assertEqual((t["case_owner_user_id"], t["case_id"], t["case_kind"]), (U, "helka@gmail.com", "email"))   # freemail → prípad podľa adresy
        m = messages.send(self.conn, H, tid, "Prvá správa")
        self.conn.commit()
        self.assertEqual(messages.unread_total(self.conn, U), 1)
        self.assertEqual(messages.unread_total(self.conn, H), 0)
        self.assertTrue(self.sent_tg and "Prvá správa" in self.sent_tg[-1][1])          # udalosť → Telegram adminovi
        ev = self.conn.execute("SELECT action FROM audit_log WHERE actor='case' AND target=? ORDER BY id DESC LIMIT 1", ("helka@gmail.com",)).fetchone()
        self.assertEqual(ev["action"], "event:new_msg_case")
        # sledovaná osoba → new_msg_watch + akcia reply
        policy.set_policy(self.conn, U, "email:helka@gmail.com", "watch", source="user") if hasattr(policy, "set_policy") else \
            self.conn.execute("INSERT OR REPLACE INTO sender_policy(user_id, scope, key, verdict, source, force, reason, hits, updated_at) VALUES (1,'me','email:helka@gmail.com','watch','user',0,'',0,0)")
        messages.send(self.conn, H, tid, "Druhá"); self.conn.commit()
        ev = self.conn.execute("SELECT action FROM audit_log WHERE actor='case' AND target=? ORDER BY id DESC LIMIT 1", ("helka@gmail.com",)).fetchone()
        self.assertEqual(ev["action"], "event:new_msg_watch")
        act = self.conn.execute("SELECT kind, status, note FROM case_actions WHERE user_id=? AND case_id=? AND email_id IS NULL", (U, "helka@gmail.com")).fetchone()
        self.assertEqual((act["kind"], act["status"]), ("reply", "pending"))
        # admin odpovie → prečítané, žiadna nová udalosť pre admina
        n = len(self.sent_tg); messages.send(self.conn, U, tid, "Odpoveď", kind="claude", actor="claude"); self.conn.commit()
        self.assertEqual(len(self.sent_tg), n)
        self.assertEqual(messages.unread_total(self.conn, H), 1)
        messages.mark_read(self.conn, H, tid, m["id"] + 2); self.conn.commit()
        self.assertEqual(messages.unread_total(self.conn, H), 0)
        th = messages.threads_for_case(self.conn, U, "helka@gmail.com")
        self.assertEqual(len(th), 1); self.assertEqual(len(th[0]["messages"]), 3)

    def test_t8_3_attachments(self):
        koren = helpers.prilohy_do_docasneho(self)   # 20. 11. 2026: príloha testu nejde do data/attachments inštalácie
        tid = messages.create_thread(self.conn, H, [U])
        with self.assertRaises(ValueError): messages.validate_file("virus.exe", b"MZ....", 10 * 1024 * 1024)
        with self.assertRaises(ValueError): messages.validate_file("faktura.pdf", b"not a pdf", 10 * 1024 * 1024)
        with self.assertRaises(ValueError): messages.validate_file("big.pdf", b"%PDF" + b"x" * 20, 10)
        a = messages.save_attachment(self.conn, H, tid, "zostava.pdf", b"%PDF-1.4 test")
        self.assertEqual(a["mime_type"], "application/pdf")
        self.assertTrue(os.path.isfile(os.path.join(koren, "data", "attachments", str(H), f"msg-{tid}", "1_zostava.pdf")))
        m = messages.send(self.conn, H, tid, "s prílohou", attachment_ids=[a["id"]]); self.conn.commit()
        t = messages.get_thread(self.conn, U, tid)
        self.assertEqual(t["messages"][-1]["attachments"][0]["filename"], "zostava.pdf")
        self.assertIsNotNone(messages.get_attachment(self.conn, U, a["id"]))
        # cudzí používateľ nevidí
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (9,'Cudzi','c@x.test','x','','user')")
        self.assertIsNone(messages.get_attachment(self.conn, 9, a["id"]))
        self.assertIsNone(messages.get_thread(self.conn, 9, tid))

    def test_t8_4_routes_and_peer(self):
        r = _post({"id": H}, "/api/msg/thread", {"members": [U], "subject": "Test"})
        self.assertEqual(r[0], 200); tid = r[1]["thread_id"]
        r = _post({"id": H}, "/api/msg/send", {"thread_id": tid, "body": "Ahoj cez API"})
        self.assertEqual(r[0], 200)
        r = _get({"id": U}, "/api/msg/threads")
        self.assertEqual(r[1]["unread"], 1); self.assertEqual(r[1]["items"][0]["case_id"], "helka@gmail.com")
        r = _get({"id": U}, f"/api/msg/thread?id={tid}")
        self.assertEqual(r[1]["messages"][0]["body"], "Ahoj cez API")
        r = _post({"id": U}, "/api/msg/read", {"thread_id": tid, "last_id": 999}); self.assertEqual(r[1]["unread"], 0)
        # bez modulu → 403
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (9,'Cudzi','c@x.test','x','','user')"); self.conn.commit()
        r = _get({"id": 9}, "/api/msg/threads"); self.assertEqual(r[0], 403)
        # peer_to_peer vypnuté → user ↔ user zakázané
        self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (9,'msg',1,'')")
        db.set_settings(self.conn, {"msg.peer_to_peer": "0"}, U); self.conn.commit()
        with self.assertRaises(ValueError): messages.create_thread(self.conn, H, [9])
        db.set_settings(self.conn, {"msg.peer_to_peer": "1"}, U); self.conn.commit()
        self.assertTrue(messages.create_thread(self.conn, H, [9]))

    def test_t8_6_widget_alias(self):
        """E4 (5. 10. 2026): /msgw/api/<x> = /api/msg/<x> (same-origin alias pre plávajúce okno); statické widget súbory v STATIC."""
        from src.api import routes_static
        self.assertEqual(routes_msg.alias("/msgw/api/thread"), "/api/msg/thread")
        self.assertEqual(routes_msg.alias("/api/msg/thread"), "/api/msg/thread")
        self.assertEqual(routes_msg.alias("/msgw/widget.js"), "/msgw/widget.js")
        r = _post({"id": H}, "/msgw/api/thread", {"members": [U], "subject": "Widget"})
        self.assertEqual(r[0], 200); tid = r[1]["thread_id"]
        r = _post({"id": H}, "/msgw/api/send", {"thread_id": tid, "body": "Cez widget"}); self.assertEqual(r[0], 200)
        r = _get({"id": U}, "/msgw/api/unread"); self.assertEqual(r[1]["unread"], 1)
        r = _get({"id": U}, f"/msgw/api/thread?id={tid}"); self.assertEqual(r[1]["messages"][0]["body"], "Cez widget")
        h = FakeHandler({"id": U}, "/msgw/api/nic"); self.assertFalse(routes_msg.handle_get(h, "/msgw/api/nic"))
        self.assertIn("/msgw/widget.js", routes_static.STATIC); self.assertIn("/msgw/widget.css", routes_static.STATIC)


if __name__ == "__main__":
    unittest.main()


class T8bMirror(T8Messages):
    """E1b: e-maily ako záznamy v hlavnom vlákne prípadu, dedup, viditeľnosť, unread bez e-mailov, záznam odoslaného."""
    def _mail(self, mid, frm, to, subj, ts, snippet="ahoj"):
        self.conn.execute("INSERT OR IGNORE INTO emails(id, user_id, account_id, from_addr, from_name, domain, to_addr, subject, date, ts, snippet, folder, unread) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?,?,'INBOX',1)", (mid, U, "acc", frm, frm.split("@")[0], frm.split("@")[1], to, subj, "", ts, snippet))

    def test_t8_5_mirror_and_visibility(self):
        from src.modules import messages_mail, cases as cases_mod
        import time
        cases_mod.watch_case("helka@gmail.com", U, "email")
        now = int(time.time())
        self._mail("<m1@test>", "helka@gmail.com", "ja@firma.test", "Faktúra", now - 3600, "posielam faktúru")
        self._mail("<m2@test>", "helka@gmail.com", "ja@firma.test", "Druhý", now - 60)
        self.conn.commit()
        r = messages_mail.mirror_all(self.conn, U, 90); self.conn.commit()
        self.assertEqual(r.get("helka@gmail.com"), 2)
        self.assertEqual(messages_mail.mirror_all(self.conn, U, 90), {})          # dedup
        t = self.conn.execute("SELECT * FROM msg_threads WHERE case_id='helka@gmail.com' AND kind='case'").fetchone()
        self.assertIsNotNone(t)
        self.assertTrue(messages.is_member(self.conn, H, t["id"]))                   # Helka je člen hlavného vlákna
        th = messages.get_thread(self.conn, U, t["id"])
        self.assertEqual([m["kind"] for m in th["messages"]], ["email", "email"])
        self.assertIn("Predmet: Faktúra", th["messages"][0]["body"]); self.assertTrue(th["messages"][0]["meta"]["can_open"])
        self.assertEqual(messages.unread_total(self.conn, U), 0)                    # e-maily nezvyšujú badge
        th_h = messages.get_thread(self.conn, H, t["id"])
        self.assertEqual(len(th_h["messages"]), 2); self.assertFalse(th_h["messages"][0]["meta"]["can_open"])   # Helka vidí (je odosielateľ), bez odkazu
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (9,'Cudzi','c@x.test','x','','user')")
        self.conn.execute("INSERT INTO msg_members(thread_id, user_id, joined_at) VALUES (?,?,'')", (t["id"], 9)); self.conn.commit()
        self.assertEqual(len(messages.get_thread(self.conn, 9, t["id"])["messages"]), 0)   # cudzí člen e-maily nevidí
        # odoslaný mail → záznam out; chat správa v tom istom vlákne → časová os
        n = messages_mail.record_sent(self.conn, U, "ja@firma.test", "helka@gmail.com", "Re: Faktúra", "Ďakujem, uhradím.", "<out1@test>")
        self.assertEqual(n, 1)
        messages.send(self.conn, H, t["id"], "Super, ďakujem"); self.conn.commit()
        th = messages.get_thread(self.conn, U, t["id"])
        self.assertEqual([m["kind"] for m in th["messages"]], ["email", "email", "email", "text"])
        self.assertEqual(th["messages"][2]["direction"], "out")
