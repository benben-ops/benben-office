"""F22 (8. 11. 2026) — Správa používateľov (admin): zoznam + zmazanie používateľa.
Dočasná DB, žiadna sieť, súbory hesiel v dočasnom adresári (monkeypatch accounts.SECRETS_DIR)."""
import json
import os
import tempfile
import unittest

from tests import helpers
from src.modules import accounts as accounts_mod, users_admin
from src.api import routes_users


class FakeHandler:
    def __init__(self, user):
        self.user, self.sent = user, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


class T22Users(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t22")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Test User', 'test@example.test', '', 'user')")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (3, 'Druhý admin', 'admin2@example.test', '', 'admin')")
        helpers.seed_account(self.conn, "acc-u1", user_id=1, email="ja@example.test")
        helpers.seed_account(self.conn, "test-acc", user_id=2, email="test@example.test")
        helpers.seed_mail(self.conn, "test-acc", 1, user_id=2)
        self.conn.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES ('tok2', 2, '2026-01-01', '2099-01-01')")
        self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (2, 'core', 1, '')")
        self.conn.commit()
        self._tmp = tempfile.mkdtemp(prefix="t22-hesla-")
        self._orig_dir = accounts_mod.SECRETS_DIR
        accounts_mod.SECRETS_DIR = self._tmp
        with open(os.path.join(self._tmp, "test-acc"), "w", encoding="utf-8") as f:
            f.write("fake-heslo\n")
        self.admin = {"id": 1, "role": "admin", "email": "a@b"}
        self.admin2 = {"id": 3, "role": "admin", "email": "admin2@example.test"}
        self.user2 = {"id": 2, "role": "user", "email": "test@example.test"}

    def tearDown(self):
        accounts_mod.SECRETS_DIR = self._orig_dir
        for f in os.listdir(self._tmp):
            os.remove(os.path.join(self._tmp, f))
        os.rmdir(self._tmp)
        self.conn.close()

    def test_list_users_admin(self):
        h = FakeHandler(self.admin)
        self.assertTrue(routes_users.handle_get(h, "/api/admin/users"))
        code, d = h.sent
        self.assertEqual(code, 200); self.assertTrue(d["ok"]); self.assertEqual(d["me"], 1)
        u2 = next(u for u in d["users"] if u["id"] == 2)
        self.assertEqual(u2["accounts"], 1); self.assertEqual(u2["account_ids"], ["test-acc"])
        self.assertEqual(u2["emails"], 1); self.assertEqual(u2["modules"], 1)
        self.assertFalse(u2["has_password"])

    def test_list_users_forbidden_for_user(self):
        h = FakeHandler(self.user2)
        self.assertTrue(routes_users.handle_get(h, "/api/admin/users"))
        self.assertEqual(h.sent[0], 403)
        self.assertFalse(routes_users.handle_get(h, "/api/admin/other"))

    def test_delete_self_and_missing(self):
        self.assertEqual(users_admin.delete_user(self.conn, self.admin, 1)["error"], "nemôžeš zmazať seba")
        self.assertEqual(users_admin.delete_user(self.conn, self.admin, 999)["error"], "používateľ nenájdený")
        self.assertEqual(users_admin.delete_user(self.conn, self.admin, "x")["error"], "chýba user_id")
        self.assertEqual(users_admin.delete_user(self.conn, self.user2, 1)["error"], "forbidden")

    def test_delete_last_admin_blocked(self):
        self.conn.execute("DELETE FROM users WHERE id=3"); self.conn.commit()
        r = users_admin.delete_user(self.conn, self.admin2, 1)
        self.assertEqual(r["error"], "posledného admina nemožno zmazať")

    def test_delete_other_admin_allowed_when_two(self):
        r = users_admin.delete_user(self.conn, self.admin, 3)
        self.assertTrue(r["ok"])
        self.assertIsNone(self.conn.execute("SELECT id FROM users WHERE id=3").fetchone())

    def test_delete_user_removes_owned_rows_keeps_mail(self):
        h = FakeHandler(self.admin)
        self.assertTrue(routes_users.handle_post(h, "/api/admin/users/delete", {"user_id": 2}))
        code, d = h.sent
        self.assertEqual(code, 200, d); self.assertTrue(d["ok"])
        self.assertEqual(d["deleted"]["accounts"], ["test-acc"])
        self.assertEqual(d["deleted"]["secrets_removed"], ["test-acc"])
        self.assertFalse(os.path.exists(os.path.join(self._tmp, "test-acc")))
        c = self.conn
        self.assertIsNone(c.execute("SELECT id FROM users WHERE id=2").fetchone())
        self.assertEqual(c.execute("SELECT COUNT(*) FROM accounts WHERE user_id=2").fetchone()[0], 0)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM sessions WHERE user_id=2").fetchone()[0], 0)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM user_modules WHERE user_id=2").fetchone()[0], 0)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM emails WHERE user_id=2").fetchone()[0], 1)   # pošta ostáva
        self.assertEqual(c.execute("SELECT COUNT(*) FROM accounts WHERE id='acc-u1'").fetchone()[0], 1)
        self.assertEqual(len(helpers.audit_rows(c, action="admin.user_delete")), 1)

    def test_delete_forbidden_for_user_via_route(self):
        h = FakeHandler(self.user2)
        self.assertTrue(routes_users.handle_post(h, "/api/admin/users/delete", {"user_id": 1}))
        self.assertEqual(h.sent[0], 403)
        self.assertIsNotNone(self.conn.execute("SELECT id FROM users WHERE id=1").fetchone())


if __name__ == "__main__":
    unittest.main()
