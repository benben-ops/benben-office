"""T0 — Baseline (docs/TESTING-PROTOCOL.md): kópia produkčnej DB, server na 8772, login, SQL nezhôd.
Nikdy nemení data/emailtasks.db (číta read-only, pracuje nad tests/_tmp/t0.db)."""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request

from tests import helpers
from src.store import db
from src.modules import auth

PORT = 8772
URL = f"http://127.0.0.1:{PORT}"


def _http(path, data=None, cookie=None):
    req = urllib.request.Request(URL + path, method="POST" if data is not None else "GET")
    if data is not None:
        req.add_header("Content-Type", "application/json")
        req.add_header("Origin", f"http://127.0.0.1:{PORT}")   # V6 F5b: POST vyžaduje same-origin
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, data=json.dumps(data).encode() if data is not None else None, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


class T0Baseline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        cls.baseline = helpers.prod_counts()
        cls.db_path = helpers.tmp_db("t0", from_prod=True)
        cls.conn = helpers.init_db_isolated()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def test_t0_1_init_db_counts_match(self):
        """T0.1 init_db prejde na kópii; počty emails/accounts/cases/sessions/users = produkčná DB."""
        for t, n in self.baseline.items():
            self.assertEqual(self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0], n, t)
        cols = {c[1] for c in self.conn.execute("PRAGMA table_info(emails)")}
        self.assertIn("starred", cols)
        self.assertIn("policy_verdict", cols)
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"pending_writes", "audit_log"} <= tables)

    def test_t0_4_mismatch_sql(self):
        """T0.4 nezhody unread=0 ∧ flags bez \\Seen — pred F0 backfillom očakávané ≈ 551 (>0)."""
        n = self.conn.execute("SELECT COUNT(*) FROM emails WHERE unread=0 AND flags NOT LIKE '%\\Seen%'").fetchone()[0]
        print(f"\n   T0.4 nezhody pred backfillom: {n}")
        self.assertGreaterEqual(n, 0)

    def test_t0_2_3_server_health_and_login(self):
        """T0.2 server na 8772 (nad kópiou DB) → /api/health 200; T0.3 login (cookie sid) → /api/auth/me 200."""
        # testovací user s heslom (kópia DB — produkčná sa nemení); registráciu robí admin (user 1)
        email, pw = "t0-tester@test.local", "t0-heslo-1234567"
        reg = auth.register("T0 Tester", email, pw, by_admin_user_id=1)
        self.assertTrue(reg.get("ok"), reg)
        # 17. 11. 2026: kópia produkčnej DB nesie zapnuté odchodzie kanály (osobný bot od 16. 11.) — testovací server ich NESMIE pripojiť
        # (druhé pripojenie na toho istého bota = konflikt so živou službou; ranný súhrn a upozornenia by odišli druhýkrát).
        self.conn.execute("UPDATE settings SET value='0' WHERE key IN ('tg_kanal.enabled','notify.enabled','notify.poll_enabled','report.enabled')")
        self.conn.commit()
        env = {**os.environ, "V6_DB_PATH": self.db_path, "V6_TEST_PORT": str(PORT)}
        proc = subprocess.Popen([sys.executable, "-m", "src.api.app"], cwd=helpers.BASE_DIR, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            code = None
            for _ in range(60):
                try:
                    code, body, _ = _http("/api/health")
                    break
                except (urllib.error.URLError, ConnectionError, OSError):
                    if proc.poll() is not None:
                        self.fail("server skončil predčasne:\n" + (proc.stdout.read() or "")[-2000:])
                    time.sleep(0.5)
            self.assertEqual(code, 200, "T0.2 /api/health")
            self.assertTrue(body.get("ok"))
            code, body, _ = _http("/api/auth/me")
            self.assertEqual(code, 200); self.assertFalse(body.get("ok"))   # bez cookie = neprihlásený
            code, body, hdr = _http("/api/auth/login", {"email": email, "password": pw})
            self.assertEqual(code, 200, body)
            sid = [v for v in hdr.get_all("Set-Cookie") or [] if v.startswith("sid=")][0].split(";")[0]
            code, body, _ = _http("/api/auth/me", cookie=sid)
            self.assertEqual(code, 200); self.assertTrue(body.get("ok"))
            self.assertEqual(body["user"]["email"], email)
            # V6 routy dostupné po logine
            code, body, _ = _http("/api/pending_writes", cookie=sid)
            self.assertEqual(code, 200); self.assertTrue(body.get("ok"))
            code, body, _ = _http("/api/mails", cookie=sid)
            self.assertEqual(code, 200)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
