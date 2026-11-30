"""Prílohy navrhnutej odpovede (18. 11. 2026): src/modules/draft_prilohy.py, actions.update_reply_draft(attach=…), ponuka príloh
pôvodného mailu v actions.get_reply_draft. Dočasná databáza, súbory v dočasnom priečinku, bez siete."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from src.store import db   # noqa: E402
from src.modules import actions, draft_prilohy   # noqa: E402

U = 1


class DraftPrilohy(unittest.TestCase):
    def setUp(self):
        helpers.tmp_db("draft_prilohy")
        helpers.init_db_isolated()
        helpers.redirect_audit_log()
        self.dir = tempfile.mkdtemp(prefix="draftpril-")
        p = mock.patch.object(db, "BASE_DIR", self.dir); p.start(); self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.dir, True)
        conn = db.get_conn()
        helpers.seed_account(conn)
        helpers.seed_mail(conn, "acc-test", 1, msg_id="<m1@example.test>", body="Dobrý deň")
        db.save_attachments(conn, "<m1@example.test>", U, [
            {"filename": "cennik.pdf", "mime_type": "application/pdf", "size_bytes": 3, "is_inline": 0, "payload": b"abc"},
            {"filename": "logo.png", "mime_type": "image/png", "size_bytes": 3, "is_inline": 1, "content_id": "x", "payload": b"png"}])
        self.orig = conn.execute("SELECT id FROM attachments WHERE filename='cennik.pdf'").fetchone()[0]
        conn.execute("INSERT INTO users(id, name, email, role) SELECT 2, 'iny', 'iny@example.test', 'user' "
                     "WHERE NOT EXISTS (SELECT 1 FROM users WHERE id=2)") if self._ma_users(conn) else None
        db.save_attachments(conn, "<cudzi@example.test>", 2, [
            {"filename": "cudzie.pdf", "mime_type": "application/pdf", "size_bytes": 1, "is_inline": 0, "payload": b"x"}])
        self.cudzia = conn.execute("SELECT id FROM attachments WHERE filename='cudzie.pdf'").fetchone()[0]
        conn.execute("INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, source, status, created_ts) "
                     "VALUES ('d1', ?, '<m1@example.test>', 'sender@example.test', 'Re: Test', 'text', 'button', 'draft', 1)", (U,))
        conn.commit(); conn.close()

    @staticmethod
    def _ma_users(conn):
        return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone())

    def _attach(self):
        conn = db.get_conn()
        try:
            return json.loads(conn.execute("SELECT attach FROM reply_drafts WHERE id='d1'").fetchone()[0] or "[]")
        finally:
            conn.close()

    def test_ponuka_len_skutocne_prilohy_povodneho_mailu(self):
        d = actions.get_reply_draft(U, "d1")["draft"]
        self.assertEqual([a["filename"] for a in d["orig_attachments"]], ["cennik.pdf"])
        self.assertEqual(d["attachments"], [])

    def test_pridat_odobrat_a_cudzia_priloha(self):
        r = actions.update_reply_draft(U, "d1", attach=[self.orig, self.cudzia, "zle", self.orig])
        self.assertTrue(r["ok"])
        self.assertEqual(self._attach(), [self.orig])                 # cudzia, neplatná a zdvojená sa nepridajú
        self.assertTrue(actions.update_reply_draft(U, "d1", body="nový text")["ok"])
        self.assertEqual(self._attach(), [self.orig])                 # bez poľa attach sa prílohy nemenia
        self.assertTrue(actions.update_reply_draft(U, "d1", attach=[])["ok"])
        self.assertEqual(self._attach(), [])

    def test_nahraj_subor(self):
        r = draft_prilohy.nahraj(U, "d1", "C:\\Users\\x\\ponuka 2026.pdf", b"%PDF-1.4 obsah")
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["filename"], r["mime_type"], r["size_bytes"], r["attach_count"]), ("ponuka 2026.pdf", "application/pdf", 14, 1))
        self.assertEqual(self._attach(), [r["att_id"]])
        d = actions.get_reply_draft(U, "d1")["draft"]
        self.assertEqual([a["filename"] for a in d["attachments"]], ["ponuka 2026.pdf"])
        conn = db.get_conn()
        try:
            a = db.get_attachment(conn, r["att_id"])
        finally:
            conn.close()
        with open(os.path.join(self.dir, a["file_path"]), "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 obsah")
        r2 = draft_prilohy.nahraj(U, "d1", "ponuka 2026.pdf", b"druhy")   # rovnaký názov = druhá príloha, prvá ostáva
        self.assertEqual(r2["attach_count"], 2)

    def test_nahraj_cudzi_alebo_odoslany_navrh(self):
        self.assertFalse(draft_prilohy.nahraj(2, "d1", "a.txt", b"a")["ok"])
        self.assertFalse(draft_prilohy.nahraj(U, "neexistuje", "a.txt", b"a")["ok"])
        conn = db.get_conn(); conn.execute("UPDATE reply_drafts SET status='sent' WHERE id='d1'"); conn.commit(); conn.close()
        self.assertFalse(draft_prilohy.nahraj(U, "d1", "a.txt", b"a")["ok"])
        self.assertEqual(self._attach(), [])


if __name__ == "__main__":
    unittest.main()
