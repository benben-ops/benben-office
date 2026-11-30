"""T2.7 LIVE (V6_LIVE=1) — výhradne účet `test-example-org` (user_f56bb@example-org.example, user 2).

Tok: IMAP login (read-only probe; ak zlyhá → SKIP) → vyber najnovší mail v INBOXe test-example-org →
IMAP STORE +FLAGS \\Flagged (mutácia LEN testovacieho účtu) → sync účtu do DOČASNEJ DB →
emails.starred=1 + sender_policy(email:<from>) verdict watch/source star → upratanie: STORE -FLAGS.
Produkčné účty sa nedotýkajú; produkčná DB sa nemení (tests/_tmp/live-f1.db).
"""
import os
import unittest

from tests import helpers
from src.store import db
from src.modules import policy
from src.connectors import imap_client
from src.pipeline import sync as sync_mod

LIVE = os.environ.get("V6_LIVE") == "1"


@unittest.skipUnless(LIVE, "live testy len s V6_LIVE=1")
class T2Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        helpers.tmp_db("live-f1", from_prod=True)     # kópia: obsahuje účet test-example-org (secret_ref)
        cls.conn = helpers.init_db_isolated()
        cls.acc = db.get_account(cls.conn, helpers.TEST_ACCOUNT_ID)
        if not cls.acc or cls.acc["user_id"] != helpers.TEST_USER_ID:
            raise unittest.SkipTest("účet test-example-org (user 2) nie je v DB")
        probe = imap_client.test_connection(cls.acc)
        if not probe.get("ok"):
            raise unittest.SkipTest(f"účet test-example-org: IMAP login zlyhal ({probe.get('error')}) — "
                                    f"obnov config/secrets/{cls.acc['id']} (heslo sa nevypisuje)")

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def _store(self, uid, add):
        c = imap_client.connect(self.acc)
        try:
            c.select("INBOX")
            typ, _ = c.uid("STORE", str(uid), "+FLAGS" if add else "-FLAGS", "(\\Flagged)")
            return typ == "OK"
        finally:
            imap_client._safe_logout(c)

    def test_t2_7_flagged_to_starred_and_policy(self):
        """T2.7 \\Flagged na serveri → po sync starred=1 + policy watch/star pre odosielateľa."""
        c = imap_client.open_inbox(self.acc)
        try:
            uids = imap_client._search(c, "ALL")
        finally:
            imap_client._safe_logout(c)
        if not uids:
            self.skipTest("INBOX test-example-org je prázdny — nie je čo označiť")
        uid = uids[-1]
        self.assertTrue(self._store(uid, True), "STORE +FLAGS \\Flagged zlyhal")
        try:
            sync_mod.sync_account(self.conn, self.acc, db.load_settings())
            r = self.conn.execute("SELECT rowid, user_id, from_addr, starred FROM emails WHERE account_id=? AND raw_uid=?",
                                  (self.acc["id"], uid)).fetchone()
            self.assertIsNotNone(r, "mail sa po sync nenašiel v DB")
            self.assertEqual(r["starred"], 1)
            self.assertEqual(r["user_id"], helpers.TEST_USER_ID)
            p = policy.get_policy(self.conn, helpers.TEST_USER_ID, f"email:{r['from_addr']}")
            self.assertIsNotNone(p, "policy pre odosielateľa nevznikla")
            self.assertIn(p["verdict"], ("watch", "case"))
            # odstránenie hviezdičky: starred=0, policy ostáva
            self.assertTrue(self._store(uid, False))
            sync_mod.sync_account(self.conn, self.acc, db.load_settings())
            r2 = self.conn.execute("SELECT starred FROM emails WHERE account_id=? AND raw_uid=?", (self.acc["id"], uid)).fetchone()
            self.assertEqual(r2["starred"], 0)
            self.assertIsNotNone(policy.get_policy(self.conn, helpers.TEST_USER_ID, f"email:{r['from_addr']}"))
        finally:
            self._store(uid, False)   # upratanie (idempotentné)


if __name__ == "__main__":
    unittest.main()
