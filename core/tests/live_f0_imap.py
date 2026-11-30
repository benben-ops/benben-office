"""T1.7–T1.8 LIVE (V6_LIVE=1) — výhradne účet `test-example-org` (user_f56bb@example-org.example, user 2).

Tok: SMTP z test-example-org na user_f56bb@example-org.example (unikátny predmet) → čakaj na doručenie (IMAP SEARCH,
read-only) → sync účtu do DOČASNEJ DB → mark_read → server FLAGS obsahuje \\Seen → mark_unread →
neobsahuje → flag → \\Flagged → unflag → upratanie (presun testovacieho mailu do Koša).
Produkčné účty sa nedotýkajú. Ak SMTP zlyhá → SKIP (nie FAIL). Audit → skutočný logs/actions.log (T1.8).
"""
import os
import time
import unittest
import uuid

from tests import helpers
from src.store import db
from src.modules import actions, audit, pending
from src.connectors import imap_client, smtp_client
from src.pipeline import sync as sync_mod

LIVE = os.environ.get("V6_LIVE") == "1"
WAIT_SEC = 90


@unittest.skipUnless(LIVE, "live testy len s V6_LIVE=1")
class T1Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.tmp_db("live-f0", from_prod=True)     # kópia: obsahuje účet test-example-org (secret_ref)
        cls.conn = helpers.init_db_isolated()
        cls.acc = db.get_account(cls.conn, helpers.TEST_ACCOUNT_ID)
        if not cls.acc or cls.acc["user_id"] != helpers.TEST_USER_ID:
            raise unittest.SkipTest("účet test-example-org (user 2) nie je v DB")
        cls.token = f"V6-F0-{uuid.uuid4().hex[:10]}"
        probe = imap_client.test_connection(cls.acc)       # read-only login + EXAMINE
        if not probe.get("ok"):
            raise unittest.SkipTest(f"účet test-example-org: IMAP login zlyhal ({probe.get('error')}) — "
                                    f"obnov config/secrets/{cls.acc['id']} (heslo sa nevypisuje)")

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def _server_flags(self, uid):
        c = imap_client.open_inbox(self.acc)
        try:
            return imap_client.fetch_flags(c, [uid]).get(uid, "")
        finally:
            imap_client._safe_logout(c)

    def _wait_uid(self):
        deadline = time.time() + WAIT_SEC
        while time.time() < deadline:
            c = imap_client.open_inbox(self.acc)
            try:
                uids = imap_client._search(c, "SUBJECT", f'"{self.token}"')
            finally:
                imap_client._safe_logout(c)
            if uids:
                return uids[-1]
            time.sleep(5)
        return None

    def test_t1_7_smtp_fetch_mark_flags(self):
        acc = self.acc
        self.assertEqual(acc["email"], "user_f56bb@example-org.example")
        try:
            smtp_client.send_mail(acc, acc["email"], f"{self.token} test IMAP-first",
                                  "Automatický test V6 F0 (docs/TESTING-PROTOCOL.md T1.7). Možno zmazať.")
        except Exception as e:
            self.skipTest(f"SMTP odoslanie zlyhalo: {type(e).__name__}: {str(e)[:160]}")
        uid = self._wait_uid()
        if uid is None:
            self.skipTest(f"testovací mail nedorazil do {WAIT_SEC} s (SUBJECT {self.token})")
        # sync účtu do dočasnej DB (IMAP read-only) → riadok s raw_uid
        sync_mod.sync_account(self.conn, acc, db.load_settings())
        row = self.conn.execute("SELECT rowid, * FROM emails WHERE account_id=? AND raw_uid=? AND user_id=?",
                                (acc["id"], uid, helpers.TEST_USER_ID)).fetchone()
        self.assertIsNotNone(row, "mail po syncu nie je v DB")
        rid = row["rowid"]
        print(f"\n   T1.7 uid={uid} rowid={rid} subject={row['subject']!r}")
        try:
            r = actions.mark_read(rid, helpers.TEST_USER_ID); self.assertTrue(r["ok"], r)
            self.assertIn("\\Seen", self._server_flags(uid))
            self.assertEqual(helpers.mail_row(self.conn, rid)["unread"], 0)
            r = actions.mark_unread(rid, helpers.TEST_USER_ID); self.assertTrue(r["ok"], r)
            self.assertNotIn("\\Seen", self._server_flags(uid))
            self.assertEqual(helpers.mail_row(self.conn, rid)["unread"], 1)
            r = actions.flag(rid, helpers.TEST_USER_ID); self.assertTrue(r["ok"], r)
            self.assertIn("\\Flagged", self._server_flags(uid))
            self.assertEqual(helpers.mail_row(self.conn, rid)["starred"], 1)
            r = actions.unflag(rid, helpers.TEST_USER_ID); self.assertTrue(r["ok"], r)
            self.assertNotIn("\\Flagged", self._server_flags(uid))
            self.assertEqual(pending.count(self.conn, helpers.TEST_USER_ID), 0)
            # resync nad živými flagmi nič nemení (DB = server)
            c = imap_client.open_inbox(acc)
            try:
                fl = imap_client.fetch_flags(c, [uid])
            finally:
                imap_client._safe_logout(c)
            self.assertEqual(sync_mod._resync_flags(self.conn, acc["id"], fl), 0)
        finally:
            # upratanie testovacieho mailu (Kôš) — len účet test-example-org
            actions.delete_mail(rid, helpers.TEST_USER_ID)
        type(self).mail_id = row["id"]

    def test_t1_8_actions_log(self):
        """T1.8 logs/actions.log obsahuje riadky z T1.7; rotácia 2 MB × 5."""
        mid = getattr(type(self), "mail_id", None)
        if not mid:
            self.skipTest("T1.7 neprebehol (SMTP/doručenie) — niet čo overiť")
        cfg = audit.rotation_config()
        self.assertEqual((cfg["max_bytes"], cfg["backups"]), (audit.ACTIONS_LOG_MAX_BYTES, audit.ACTIONS_LOG_BACKUPS))
        self.assertTrue(cfg["path"].endswith(os.path.join("logs", "actions.log")))
        txt = open(cfg["path"], encoding="utf-8").read()
        for act in ("mark_read", "mark_unread", "flag", "unflag", "delete"):
            self.assertIn(f"action={act} target={mid}", txt, act)
        rows = self.conn.execute("SELECT action, ok FROM audit_log WHERE target=? ORDER BY id", (mid,)).fetchall()
        self.assertEqual([r["action"] for r in rows], ["mark_read", "mark_unread", "flag", "unflag", "delete"])
        self.assertTrue(all(r["ok"] == 1 for r in rows))


if __name__ == "__main__":
    unittest.main()
