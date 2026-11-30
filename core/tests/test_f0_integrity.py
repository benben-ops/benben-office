"""T1 — F0 Integrita (docs/TESTING-PROTOCOL.md T1.1–T1.6). Fake IMAP, dočasná DB, žiadna sieť."""
import imaplib
import os
import time
import unittest

from tests import helpers
from src.store import db
from src.modules import actions, pending, audit
from src.pipeline import sync as sync_mod

ACC = "acc-test"


class T1Integrity(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t1")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)

    def tearDown(self):
        self.conn.close()

    def _mail(self, uid, flags=""):
        return helpers.seed_mail(self.conn, ACC, uid, flags=flags)

    def test_t1_1_store_ok(self):
        """T1.1 STORE OK → unread=0, audit ok=1, žiadny pending."""
        rid = self._mail(11)
        fake = helpers.FakeIMAP({11: set()})
        with helpers.patched_imap(fake):
            res = actions.mark_read(rid, 1)
        self.assertTrue(res["ok"], res)
        self.assertIn("\\Seen", fake.msgs[11])
        self.assertEqual(helpers.mail_row(self.conn, rid)["unread"], 0)
        rows = helpers.audit_rows(self.conn, action="mark_read")
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0]["ok"], 1); self.assertEqual(rows[0]["actor"], "ui")
        self.assertEqual(pending.count(self.conn, 1), 0)
        self.assertTrue(os.path.exists(audit.ACTIONS_LOG))
        self.assertIn("action=mark_read", open(audit.ACTIONS_LOG, encoding="utf-8").read())

    def test_t1_2_store_error_keeps_db(self):
        """T1.2 STORE vyhodí IMAP4.error → DB nezmenená, pending_writes=1, audit ok=0."""
        rid = self._mail(12)
        fake = helpers.FakeIMAP({12: set()}, fail_uids=[12])
        with helpers.patched_imap(fake):
            res = actions.mark_read(rid, 1)
        self.assertFalse(res["ok"]); self.assertTrue(res.get("pending"))
        self.assertEqual(helpers.mail_row(self.conn, rid)["unread"], 1)
        self.assertNotIn("\\Seen", fake.msgs[12])
        self.assertEqual(pending.count(self.conn, 1), 1)
        p = self.conn.execute("SELECT * FROM pending_writes").fetchone()
        self.assertEqual((p["op"], p["account_id"], p["attempts"]), ("seen", ACC, 0))
        rows = helpers.audit_rows(self.conn, action="mark_read")
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0]["ok"], 0)
        # rozhodnutie (decisions) sa bez IMAP OK nezapisuje
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], 0)

    def test_t1_2b_connect_error_keeps_db(self):
        """T1.2 variant: zlyhá login/spojenie (OSError) → rovnaké správanie."""
        rid = self._mail(13)
        with helpers.patched_imap(None, connect_error=OSError("connection refused")):
            res = actions.mark_unread(rid, 1)
        self.assertFalse(res["ok"]); self.assertEqual(pending.count(self.conn, 1), 1)
        self.assertEqual(self.conn.execute("SELECT op FROM pending_writes").fetchone()["op"], "unseen")

    def test_t1_3_retry_after_recovery(self):
        """T1.3 retry po obnovení → pending zmizne, unread=0, audit timer ok=1; odstup rešpektovaný."""
        rid = self._mail(14)
        fake = helpers.FakeIMAP({14: set()}, fail_all=True)
        with helpers.patched_imap(fake):
            actions.mark_read(rid, 1)
        self.assertEqual(pending.count(self.conn, 1), 1)
        with helpers.patched_imap(fake):   # ešte pred uplynutím odstupu → nič sa nespracuje
            st = pending.retry_all(now=int(time.time()))
        self.assertEqual(st["processed"], 0)
        # server stále v poruche → attempts=1, riadok ostáva
        with helpers.patched_imap(fake):
            st = pending.retry_all(now=int(time.time()) + 120)
        self.assertEqual((st["processed"], st["failed"]), (1, 1))
        self.assertEqual(self.conn.execute("SELECT attempts FROM pending_writes").fetchone()[0], 1)
        self.assertEqual(helpers.mail_row(self.conn, rid)["unread"], 1)
        # obnovenie → odstup po 1. pokuse je 120 s
        fake.fail_all = False
        with helpers.patched_imap(fake):
            st = pending.retry_all(now=int(time.time()) + 400)
        self.assertEqual(st["applied"], 1, st)
        self.assertEqual(pending.count(self.conn, 1), 0)
        self.assertEqual(helpers.mail_row(self.conn, rid)["unread"], 0)
        self.assertIn("\\Seen", fake.msgs[14])
        rows = helpers.audit_rows(self.conn, action="mark_read")
        self.assertEqual([r["ok"] for r in rows], [0, 0, 1])
        self.assertEqual(rows[-1]["actor"], "timer")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions WHERE type='mark_read'").fetchone()[0], 1)

    def test_t1_3b_exhausted_after_max_attempts(self):
        """T1.3 doplnok: po 10 pokusoch riadok ostáva s last_error (UI „Nedoručené zmeny")."""
        rid = self._mail(15)
        fake = helpers.FakeIMAP({15: set()}, fail_all=True)
        with helpers.patched_imap(fake):
            actions.mark_read(rid, 1)
            t = int(time.time())
            for _ in range(12):
                t += 4000
                pending.retry_all(now=t)
        p = self.conn.execute("SELECT * FROM pending_writes").fetchone()
        self.assertEqual(p["attempts"], pending.MAX_ATTEMPTS)
        self.assertTrue(p["last_error"])
        self.assertTrue(pending.list_pending(self.conn, 1)[0]["exhausted"])
        self.assertEqual(helpers.mail_row(self.conn, rid)["unread"], 1)

    def test_t1_4_resync_skips_pending(self):
        """T1.4 _resync_flags neprepíše mail s pending_write; ostatné prepíše podľa servera."""
        rid_p = self._mail(21)            # user klikol „prečítané", IMAP zlyhal → pending
        rid_n = self._mail(22)            # bežný mail
        with helpers.patched_imap(helpers.FakeIMAP({21: set()}, fail_all=True)):
            actions.mark_read(rid_p, 1)
        self.assertEqual(pending.count(self.conn, 1), 1)
        # server: 21 stále neprečítaný, 22 medzitým prečítaný + hviezdička
        n = sync_mod._resync_flags(self.conn, ACC, {21: "", 22: "\\Seen \\Flagged"})
        self.assertEqual(n, 1)
        self.assertEqual(helpers.mail_row(self.conn, rid_p)["unread"], 1)   # nedotknutý (pending)
        r22 = helpers.mail_row(self.conn, rid_n)
        self.assertEqual((r22["unread"], r22["starred"]), (0, 1))
        a = helpers.audit_rows(self.conn, action="resync_flags")
        self.assertEqual(len(a), 1); self.assertIn("skipped_pending=1", a[0]["detail"])
        # po doručení pending zápisu už resync mail znova rieši (server = náš stav → bez zmeny)
        fake = helpers.FakeIMAP({21: set()})
        with helpers.patched_imap(fake):
            pending.retry_all(now=int(time.time()) + 100)
        self.assertEqual(pending.count(self.conn, 1), 0)
        self.assertEqual(sync_mod._resync_flags(self.conn, ACC, {21: "\\Seen"}), 0)

    def test_t1_5_bulk_partial_failure(self):
        """T1.5 bulk 3 UID, 1 zlyhá → applied 2, failed 1, DB len pre 2, pending 1."""
        rids = [self._mail(u) for u in (31, 32, 33)]
        fake = helpers.FakeIMAP({31: set(), 32: set(), 33: set()}, fail_uids=[32])
        with helpers.patched_imap(fake):
            res = actions.batch_action(1, "mark_read", rids)
        self.assertTrue(res["ok"])
        self.assertEqual(sorted(res["applied"]), sorted([rids[0], rids[2]]))
        self.assertEqual([f["id"] for f in res["failed"]], [rids[1]])
        self.assertEqual(res["affected"], 2)
        self.assertEqual([helpers.mail_row(self.conn, r)["unread"] for r in rids], [0, 1, 0])
        self.assertIn("\\Seen", fake.msgs[31]); self.assertNotIn("\\Seen", fake.msgs[32])
        self.assertEqual(pending.count(self.conn, 1), 1)
        oks = [r["ok"] for r in helpers.audit_rows(self.conn, action="mark_read")]
        self.assertEqual(sorted(oks), [0, 1, 1])

    def test_t1_5b_archive_and_trash(self):
        """archive (MOVE do \\All) a delete (MOVE do Trash) — IMAP-first + locations preč; bez \\All = trvalá chyba."""
        ra = self._mail(41); rt = self._mail(42)
        fake = helpers.FakeIMAP({41: set(), 42: set()})
        with helpers.patched_imap(fake):
            self.assertTrue(actions.archive(ra, 1)["ok"])
            self.assertTrue(actions.delete_mail(rt, 1)["ok"])
        self.assertEqual(helpers.mail_row(self.conn, ra)["folder"], "archived")
        self.assertEqual(helpers.mail_row(self.conn, rt)["folder"], "trash")
        self.assertIn(41, fake.folders["All Mail"]); self.assertIn(42, fake.folders["Trash"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM email_locations").fetchone()[0], 0)
        rn = self._mail(43)
        with helpers.patched_imap(helpers.FakeIMAP({43: set()}, with_all_folder=False)):
            res = actions.archive(rn, 1)
        self.assertFalse(res["ok"]); self.assertFalse(res.get("pending"))
        self.assertEqual(helpers.mail_row(self.conn, rn)["folder"], "INBOX")
        self.assertEqual(pending.count(self.conn, 1), 0)   # trvalé zlyhanie sa neopakuje

    def test_t1_5c_flag_unflag(self):
        """flag/unflag → \\Flagged + emails.starred; návrh (mail_proposals) sa hviezdičkou neuzatvára."""
        rid = self._mail(51)
        self.conn.execute("INSERT INTO mail_proposals(user_id,email_id,action,status,created_ts) VALUES (1,?,?,'pending',?)",
                          (helpers.mail_row(self.conn, rid)["id"], "mark_read", int(time.time())))
        self.conn.commit()
        fake = helpers.FakeIMAP({51: set()})
        with helpers.patched_imap(fake):
            self.assertTrue(actions.flag(rid, 1)["ok"])
            self.assertIn("\\Flagged", fake.msgs[51]); self.assertEqual(helpers.mail_row(self.conn, rid)["starred"], 1)
            self.assertTrue(actions.unflag(rid, 1)["ok"])
        self.assertNotIn("\\Flagged", fake.msgs[51]); self.assertEqual(helpers.mail_row(self.conn, rid)["starred"], 0)
        self.assertEqual(self.conn.execute("SELECT status FROM mail_proposals").fetchone()[0], "pending")

    def test_t1_6_backfill_on_prod_copy(self):
        """T1.6 backfill nad kópiou produkčnej DB: nezhody = 0; starred = počet \\Flagged; b.sablon.kind='imap'."""
        self.conn.close()
        helpers.tmp_db("t1-backfill", from_prod=True)
        self.conn = helpers.init_db_isolated()
        import importlib.util
        spec = importlib.util.spec_from_file_location("f0_backfill", os.path.join(helpers.BASE_DIR, "scripts", "f0_backfill.py"))
        bf = importlib.util.module_from_spec(spec); spec.loader.exec_module(bf)
        before = bf.analyze(self.conn)
        res = bf.run(self.conn, dry_run=False, use_imap=False, log=lambda *a: None)
        after = res["after"]
        print(f"\n   T1.6 nezhody {before['mismatch_unread0_noseen']} → {after['mismatch_unread0_noseen']}, "
              f"starred {before['starred']} → {after['starred']} (\\Flagged={after['flagged']}), kind zle {before['kind_wrong']} → {after['kind_wrong']}")
        self.assertEqual(after["mismatch_unread0_noseen"], 0)
        self.assertEqual(after["mismatch_unread1_seen"], 0)
        self.assertEqual(after["starred"], after["flagged"])
        self.assertEqual(after["kind_wrong"], 0)
        kinds = {a["id"]: a["kind"] for a in after["accounts"]}
        if "b.sablon" in kinds:
            self.assertEqual(kinds["b.sablon"], "imap")
        if "example-org-gmail" in kinds:
            self.assertEqual(kinds["example-org-gmail"], "gmail")
        # idempotentné
        res2 = bf.run(self.conn, dry_run=False, use_imap=False, log=lambda *a: None)
        self.assertEqual(sum(res2["changed"].values()), 0)


if __name__ == "__main__":
    unittest.main()
