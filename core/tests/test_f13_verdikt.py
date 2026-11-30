"""F13 (14. 10. 2026): potvrdené verdikty (triage_examples) + pravidlo impersonation + auto-uzavretie akcií po Auto odpovedi.
Beží nad dočasnou kópiou schémy (in-memory sqlite), žiadny IMAP."""
import os
import sqlite3
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.store import db                      # noqa: E402
from src.modules import triage_examples, case_auto   # noqa: E402


def _mem():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE settings(user_id INTEGER, key TEXT, value TEXT, updated_at TEXT, PRIMARY KEY(user_id, key));
        CREATE TABLE accounts(id TEXT PRIMARY KEY, user_id INTEGER, email TEXT, kind TEXT, imap_host TEXT, imap_port INTEGER,
            smtp_host TEXT, smtp_port INTEGER, secret_ref TEXT, capabilities TEXT, created_at TEXT, last_uid INTEGER, uidvalidity INTEGER);
        CREATE TABLE emails(id TEXT PRIMARY KEY, user_id INTEGER, from_name TEXT, from_addr TEXT, subject TEXT, snippet TEXT, body TEXT,
            ai_category TEXT, ai_verdict TEXT, ai_kind TEXT, ai_confidence REAL, ai_analysis TEXT, ai_done INTEGER DEFAULT 0);
        CREATE TABLE case_actions(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, case_id TEXT, email_id TEXT, kind TEXT,
            proposed_at TEXT, status TEXT, note TEXT, updated_at TEXT);
        CREATE TABLE audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, user_id INTEGER, actor TEXT, action TEXT,
            target TEXT, email_id TEXT, ok INTEGER, detail TEXT);
    """)
    conn.execute("INSERT INTO accounts(id,user_id,email) VALUES ('g',1,'user_c5fea@gmail.com')")
    conn.execute("INSERT INTO accounts(id,user_id,email) VALUES ('a',1,'user_418b4@example-shop.example')")
    triage_examples.ensure(conn)
    return conn


class TestImpersonation(unittest.TestCase):
    def setUp(self):
        self.conn = _mem()
        # 25. 11. 2026: apply_impersonation prechádza ochranou správ (ochrana.kategoria_mailu) – zjednodušená schéma tu nemá jej tabuľky;
        # samotné pravidlo nad úplnou schémou stráži tests/test_drobnosti_01812.py (D4KategoriaNieSum.test_d4_podvod)
        from src.modules import ochrana
        p = mock.patch.object(ochrana, "kategoria_mailu", side_effect=lambda conn, uid, rowid, kat, kind: kat)
        p.start(); self.addCleanup(p.stop)

    def test_cudzia_adresa_s_nasim_menom(self):
        self.assertTrue(triage_examples.is_impersonation(self.conn, 1, "Bohuslav Šablón", "riaditel58@gmail.com"))
        self.assertTrue(triage_examples.is_impersonation(self.conn, 1, "bohuslav sablon", "ceo@podvod-a.example"))

    def test_vlastna_adresa_nie_je_podvod(self):
        self.assertFalse(triage_examples.is_impersonation(self.conn, 1, "Bohuslav Šablón", "user_418b4@example-shop.example"))
        self.assertFalse(triage_examples.is_impersonation(self.conn, 1, "Helka Čabrová", "user_090a0@gmail.com"))
        # vlastná doména (notifikácia e-shopu s menom vlastníka) a dôveryhodné notifikácie Googlu nie sú podvod
        self.assertFalse(triage_examples.is_impersonation(self.conn, 1, "Bohuslav Šablón", "obchod@example-shop.example"))
        self.assertFalse(triage_examples.is_impersonation(self.conn, 1, "Bohuslav Šablón (cez Disk Google)", "drive-shares-dm-noreply@google.com"))
        self.assertTrue(triage_examples.is_impersonation(self.conn, 1, "Bohuslav Šablón", "director@podvod-b.example"))

    def test_apply_bez_pravidla_len_verdikt(self):
        self.conn.execute("INSERT INTO emails(id,user_id,from_name,from_addr,subject) VALUES ('m1',1,'Bohuslav Šablón','x@y.z','Platba')")
        row = self.conn.execute("SELECT rowid, * FROM emails WHERE id='m1'").fetchone()
        res = triage_examples.apply_impersonation(self.conn, row)
        self.assertFalse(res["trashed"])
        e = self.conn.execute("SELECT ai_category, ai_verdict, ai_done, ai_confidence FROM emails WHERE id='m1'").fetchone()
        self.assertEqual((e["ai_category"], e["ai_done"]), ("noise", 1))
        self.assertIn("Podvod", e["ai_verdict"]); self.assertGreaterEqual(e["ai_confidence"], 0.99)

    def test_potvrdenie_zapne_pravidlo_a_prompt(self):
        self.conn.execute("INSERT INTO emails(id,user_id,from_name,from_addr,subject,snippet,ai_category,ai_verdict,ai_analysis) "
                          "VALUES ('m2',1,'Bohuslav Šablón','riaditel58@gmail.com','Platba','prevod 40 125','crit',"
                          "'Podozrenie na podvod – neplatiť','Pravdepodobný CEO podvod')")
        row = self.conn.execute("SELECT rowid, * FROM emails WHERE id='m2'").fetchone()
        self.assertFalse(triage_examples.rule_enabled(self.conn, 1))
        res = triage_examples.add(self.conn, 1, row, correct=True)
        self.assertEqual(res["pattern"], "impersonation"); self.assertTrue(res["rule_enabled"]); self.assertEqual(res["examples"], 1)
        sec = triage_examples.prompt_section(self.conn, 1)
        self.assertIn("SPRÁVNE", sec); self.assertIn("riaditel58@gmail.com", sec); self.assertIn("PRAVIDLO", sec)
        # nesprávny verdikt sa uloží ako „takto nie" a pravidlo nemení
        self.conn.execute("INSERT INTO emails(id,user_id,from_name,from_addr,subject,ai_category,ai_verdict,ai_analysis) "
                          "VALUES ('m3',1,'Helka','h@x.sk','Faktúra','noise','Šum','newsletter')")
        row3 = self.conn.execute("SELECT rowid, * FROM emails WHERE id='m3'").fetchone()
        res3 = triage_examples.add(self.conn, 1, row3, correct=False)
        self.assertIsNone(res3["pattern"]); self.assertIn("NESPRÁVNE", triage_examples.prompt_section(self.conn, 1))

    def test_apply_s_pravidlom_vola_kos(self):
        db.set_settings(self.conn, {triage_examples.RULE_KEY: "1"}, 1)
        self.conn.execute("INSERT INTO emails(id,user_id,from_name,from_addr,subject) VALUES ('m4',1,'Bohuslav Šablón','x@y.z','Platba')")
        row = self.conn.execute("SELECT rowid, * FROM emails WHERE id='m4'").fetchone()
        with mock.patch("src.modules.actions_flags.delete_mail", return_value={"ok": True}) as dm:
            res = triage_examples.apply_impersonation(self.conn, row)
        self.assertTrue(res["trashed"]); dm.assert_called_once()


class TestAutoReplyClosesActions(unittest.TestCase):
    def test_log_reply_uzavrie_pending(self):
        conn = _mem()
        now = db._now()
        for k in ("reply", "task", "none"):
            conn.execute("INSERT INTO case_actions(user_id,case_id,email_id,kind,proposed_at,status,note,updated_at) "
                         "VALUES (1,'user_090a0@gmail.com','e1',?,?,'pending','x',?)", (k, now, now))
        conn.execute("INSERT INTO case_actions(user_id,case_id,email_id,kind,proposed_at,status,note,updated_at) "
                     "VALUES (1,'iny.pripad','e2','reply',?,'pending','y',?)", (now, now))
        with mock.patch("src.modules.case_auto.count_today", return_value=1), \
             mock.patch("src.modules.case_auto.audit.log"):
            case_auto.log_reply(conn, 1, "user_090a0@gmail.com", "email", "<ref@x>", "test")
        rows = conn.execute("SELECT case_id, status, note FROM case_actions ORDER BY id").fetchall()
        self.assertEqual([r["status"] for r in rows], ["done", "done", "done", "pending"])
        self.assertIn("auto odpoveď email <ref@x>", rows[0]["note"])


if __name__ == "__main__":
    unittest.main()
