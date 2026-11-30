"""T5.5 LIVE (V6_LIVE=1) — výhradne účet `test-example-org` (user_f56bb@example-org.example, user 2), read-only + dry-run.

maintenance.report → obsahuje priečinky (INBOX) a MB; maintenance.cleanup(dry_run=True) → počet správ v INBOXe
pred = po (EXAMINE, nič sa nemaže). Produkčné účty sa nedotýkajú. Neplatné heslo / login zlyhá → SKIP (nie FAIL).
"""
import os
import unittest

from tests import helpers
from src.store import db
from src.connectors import imap_client
from src.modules import maintenance

LIVE = os.environ.get("V6_LIVE") == "1"


@unittest.skipUnless(LIVE, "live testy len s V6_LIVE=1")
class T5Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        helpers.tmp_db("live-f4", from_prod=True)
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

    def _inbox_count(self):
        c = imap_client.open_inbox(self.acc)
        try:
            return len(imap_client._search(c, "ALL"))
        finally:
            imap_client._safe_logout(c)

    def test_t5_5_report_and_dry_run(self):
        rep = maintenance.report(self.conn, helpers.TEST_USER_ID, helpers.TEST_ACCOUNT_ID)
        self.assertTrue(rep["ok"], rep)
        self.assertIn("INBOX", [f["folder"] for f in rep["folders"]])
        self.assertIsInstance(rep["total_mb"], float)
        self.assertIsNotNone(rep["inbox"]["mb"])
        n0 = self._inbox_count()
        dry = maintenance.cleanup(self.conn, helpers.TEST_USER_ID, helpers.TEST_ACCOUNT_ID, dry_run=True)
        self.assertTrue(dry["ok"], dry)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(self._inbox_count(), n0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='mailbox_cleanup'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
