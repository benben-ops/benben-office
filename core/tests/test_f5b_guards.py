"""F5b — docs/TESTING-PROTOCOL.md T6.2 (admin gating fetch/sync), T6.3 (session idle 24 h / absolútne 30 d),
T6.4 (Origin/Referer pri POST) + lockout per účet, sessions.last_seen a KOMPATIBILITA `src.modules.auth`
s office-gateway/authgate.py a office-economy/app/ekoauth.py (rovnaké volania nad vlastným sqlite3 spojením).
Tmp DB (helpers.tmp_db), žiadny IMAP (fake účty so secret_ref, ktorý neexistuje → okamžitá chyba, nič sa nesťahuje),
žiadny claude/npx, server len 127.0.0.1:8772 krátko."""
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta

from tests import helpers
from src.store import db
from src.modules import auth, api_tokens, actions_flags
from src.api import guards
from src.pipeline import run, triage as triage_mod, sync as sync_mod
from src.modules import autoproc

PORT = 8772
URL = f"http://127.0.0.1:{PORT}"
ADMIN = ("f5b-admin@test.local", "admin-heslo-1234")
USER = ("f5b-user@test.local", "user-heslo-12345")
HOUR, DAY = timedelta(hours=1), timedelta(days=1)


def _iso(delta):
    return (datetime.now(timezone.utc) + delta).isoformat()


def _setup_users():
    """Bootstrap: prvá registrácia = admin, druhú pridá admin. → (admin_id, user_id)."""
    a = auth.register("F5b Admin", *ADMIN)
    assert a.get("ok") and a["role"] == "admin", a
    u = auth.register("F5b User", *USER, by_admin_user_id=a["user_id"])
    assert u.get("ok") and u["role"] == "user", u
    return a["user_id"], u["user_id"]


def _session_row(conn, token):
    return conn.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone()


def _set(conn, token, **cols):
    for k, v in cols.items():
        conn.execute(f"UPDATE sessions SET {k}=? WHERE token=?", (v, token))
    conn.commit()


# ══ T6.3 + last_seen + purge + kompatibilita (unit) ═══════════════════════════
class T63Sessions(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db("f5b_sessions")
        self.conn = helpers.init_db_isolated()
        self.admin_id, self.user_id = _setup_users()

    def tearDown(self):
        self.conn.close()

    def test_a_last_seen_column_and_5min_throttle(self):
        """sessions.last_seen existuje (nullable), plní sa pri create, aktualizuje max 1× za 5 min."""
        info = {c[1]: c for c in self.conn.execute("PRAGMA table_info(sessions)")}
        self.assertIn("last_seen", info)
        self.assertEqual(info["last_seen"][3], 0, "last_seen musí byť nullable (add-only kompatibilita)")
        tok = auth.create_session(self.conn, self.user_id)
        self.assertTrue(_session_row(self.conn, tok)["last_seen"])
        recent = _iso(-timedelta(seconds=100))
        _set(self.conn, tok, last_seen=recent)
        self.assertEqual(auth.get_session_user(self.conn, tok)["id"], self.user_id)
        self.assertEqual(_session_row(self.conn, tok)["last_seen"], recent, "do 5 min sa last_seen nezapisuje")
        old = _iso(-timedelta(seconds=400))
        _set(self.conn, tok, last_seen=old)
        self.assertTrue(auth.get_session_user(self.conn, tok))
        self.assertGreater(_session_row(self.conn, tok)["last_seen"], old, "po 5 min sa last_seen obnoví")

    def test_b_t6_3_idle_24h(self):
        tok = auth.create_session(self.conn, self.user_id)
        _set(self.conn, tok, last_seen=_iso(-23 * HOUR))
        self.assertTrue(auth.get_session_user(self.conn, tok), "23 h idle = platná")
        _set(self.conn, tok, last_seen=_iso(-25 * HOUR))
        self.assertIsNone(auth.get_session_user(self.conn, tok), "T6.3: 25 h idle → None")
        self.assertIsNone(_session_row(self.conn, tok), "neplatná session sa zmaže")

    def test_c_t6_3_absolute_30d(self):
        tok = auth.create_session(self.conn, self.user_id)
        _set(self.conn, tok, created_at=_iso(-29 * DAY), last_seen=_iso(-HOUR), expires_at=_iso(5 * DAY))
        self.assertTrue(auth.get_session_user(self.conn, tok), "29 d = platná")
        _set(self.conn, tok, created_at=_iso(-31 * DAY))
        self.assertIsNone(auth.get_session_user(self.conn, tok), "T6.3: 31 d od vytvorenia → None (aj s čerstvým last_seen)")
        self.assertIsNone(_session_row(self.conn, tok))
        tok2 = auth.create_session(self.conn, self.user_id)
        _set(self.conn, tok2, expires_at=_iso(-timedelta(seconds=1)))
        self.assertIsNone(auth.get_session_user(self.conn, tok2), "expires_at v minulosti → None (pôvodné správanie)")

    def test_d_settings_override(self):
        db.set_settings(self.conn, {"auth.idle_hours": "1", "auth.absolute_days": "2"}, 1)
        self.assertEqual(auth.session_limits(self.conn), (1.0, 2.0))
        tok = auth.create_session(self.conn, self.user_id)
        _set(self.conn, tok, last_seen=_iso(-2 * HOUR))
        self.assertIsNone(auth.get_session_user(self.conn, tok), "auth.idle_hours=1 → 2 h idle neplatná")
        tok = auth.create_session(self.conn, self.user_id)
        _set(self.conn, tok, created_at=_iso(-3 * DAY))
        self.assertIsNone(auth.get_session_user(self.conn, tok), "auth.absolute_days=2 → 3 d neplatná")
        db.set_settings(self.conn, {"auth.idle_hours": "", "auth.absolute_days": ""}, 1)
        self.assertEqual(auth.session_limits(self.conn), (24.0, 30.0), "prázdne = APP_DEFAULTS")

    def test_e_legacy_row_without_last_seen(self):
        """Riadok zapísaný v5 kódom (bez last_seen) je platný; NULL last_seen = created_at."""
        self.conn.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                          ("legacy-tok", self.user_id, _iso(-HOUR), _iso(29 * DAY)))
        self.conn.commit()
        self.assertEqual(auth.get_session_user(self.conn, "legacy-tok")["email"], USER[0])
        self.assertTrue(_session_row(self.conn, "legacy-tok")["last_seen"], "po validácii sa last_seen doplní")
        self.conn.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                          ("legacy-idle", self.user_id, _iso(-25 * HOUR), _iso(29 * DAY)))
        self.conn.commit()
        self.assertIsNone(auth.get_session_user(self.conn, "legacy-idle"), "NULL last_seen → idle od created_at")

    def test_f_purge_expired_and_login(self):
        fresh = auth.create_session(self.conn, self.user_id)
        exp = auth.create_session(self.conn, self.user_id); _set(self.conn, exp, expires_at=_iso(-HOUR))
        idle = auth.create_session(self.conn, self.user_id); _set(self.conn, idle, last_seen=_iso(-25 * HOUR))
        old = auth.create_session(self.conn, self.user_id); _set(self.conn, old, created_at=_iso(-31 * DAY))
        self.assertEqual(auth.purge_expired(self.conn), 3)
        left = {r[0] for r in self.conn.execute("SELECT token FROM sessions")}
        self.assertEqual(left, {fresh})
        exp2 = auth.create_session(self.conn, self.user_id); _set(self.conn, exp2, expires_at=_iso(-HOUR))
        res = auth.login(*USER)
        self.assertTrue(res.get("ok") and res.get("token"))
        left = {r[0] for r in self.conn.execute("SELECT token FROM sessions")}
        self.assertEqual(left, {fresh, res["token"]}, "login upratal expirovanú session")
        self.assertEqual(auth.login(USER[0], "zle-heslo"), {"ok": False, "error": "nesprávny e-mail alebo heslo"})

    def test_g_compat_authgate_ekoauth_calls(self):
        """Presne tie volania, ktoré robia authgate.py (_user/_has/logout) a ekoauth.py (verify_user, sso_*):
        vlastné sqlite3 spojenie (Row + busy_timeout), import `from src.modules import auth as v5auth`."""
        from src.modules import auth as v5auth
        self.assertEqual(v5auth.SESSION_DAYS, 30)                    # ekoauth: SESSION_DAYS = v5auth.SESSION_DAYS
        for row_factory in (sqlite3.Row, None):                      # authgate/ekoauth = Row; plain conn = poistka
            conn = sqlite3.connect(self.db_path, timeout=5)
            conn.row_factory = row_factory
            conn.execute("PRAGMA busy_timeout=5000")
            try:
                sid = v5auth.create_session(conn, self.user_id)     # ekoauth.sso_create_session
                u = v5auth.get_session_user(conn, sid)              # authgate._user / ekoauth.sso_get_user
                self.assertEqual(set(u), {"id", "name", "email", "role"})
                self.assertEqual((u["id"], u["email"], u["role"]), (self.user_id, USER[0], "user"))
                self.assertTrue(v5auth.has_module(conn, self.user_id, "core"))       # authgate._has
                self.assertFalse(v5auth.has_module(conn, self.user_id, "ekonomika"))  # bez grantu
                self.assertIsNone(v5auth.get_session_user(conn, "neexistujuci"))
                self.assertIsNone(v5auth.get_session_user(conn, None))
                v5auth.delete_session(conn, sid)                    # authgate logout / ekoauth.sso_delete_session
                self.assertIsNone(v5auth.get_session_user(conn, sid))
                pw_hash = conn.execute("SELECT pw_hash FROM users WHERE id=?", (self.user_id,)).fetchone()[0]
                self.assertTrue(v5auth.verify_password(USER[1], pw_hash))            # ekoauth.verify_user
                self.assertFalse(v5auth.verify_password("zle", pw_hash))
            finally:
                conn.close()
        cols = {c[1] for c in self.conn.execute("PRAGMA table_info(sessions)")}
        self.assertTrue({"token", "user_id", "created_at", "expires_at"} <= cols, "pôvodná schéma sessions nezmenená")
        # cookie sa volá `sid` (authgate číta jar.get('sid')) — overí sa v serverovom teste T5bServer.test_04


# ══ Lockout per účet (unit nad guards) ═══════════════════════════════════════
class T5bLockout(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("f5b_lock")
        self.conn = helpers.init_db_isolated()
        guards.reset_login_state()
        self.t = [1_000_000.0]
        guards._clock = lambda: self.t[0]

    def tearDown(self):
        guards._clock = time.time
        guards.reset_login_state()
        self.conn.close()

    def _fail(self, n, email="nikto@test.local"):
        """n zlyhaní z RÔZNYCH IP (okno per IP+e-mail nezasiahne) → posledný lock_sec."""
        out = 0
        for i in range(n):
            out = guards.login_failed(f"10.0.{i // 250}.{i % 250 + 1}", email)
        return out

    def test_a_exponential_lockout_and_cap(self):
        em = "nikto@test.local"
        self.assertEqual(self._fail(4), 0)
        self.assertTrue(guards.login_allowed("192.0.2.9", em))
        self.assertEqual(guards.login_failed("192.0.2.9", em), 30, "5. zlyhanie → 30 s")
        self.assertFalse(guards.login_allowed("192.0.2.9", em))   # A6 (1. 12. 2026): zámok platí pre adresy, ktoré na účte zlyhali (predtým pre každú adresu)
        self.assertFalse(guards.login_allowed("10.0.%d.%d" % (0, 1), em))   # adresa z _fail(); zložená, aby ju výroba produktu neprepísala inak než v _fail
        locked, remaining = guards.lockout_state(em)
        self.assertTrue(locked); self.assertTrue(0 < remaining <= 31)
        self.t[0] += 31
        self.assertTrue(guards.login_allowed("192.0.2.2", em), "po 30 s znova povolené")
        self.assertEqual(guards.login_failed("192.0.2.2", em), 60, "6. → ×2")
        self.t[0] += 61
        self.assertEqual(guards.login_failed("192.0.2.3", em), 120)
        for expected in (240, 480, 900, 900):          # strop 15 min
            self.t[0] += 901
            self.assertEqual(guards.login_failed("192.0.2.4", em), expected)
        failed = helpers.audit_rows(self.conn, action="login_failed", target=em)
        locked_rows = helpers.audit_rows(self.conn, action="login_locked", target=em)
        self.assertEqual(len(failed), 11)
        self.assertEqual(len(locked_rows), 7)
        self.assertIn("lock_sec=30", locked_rows[0]["detail"])
        self.assertIn("lock_sec=900", locked_rows[-1]["detail"])
        guards.login_ok("192.0.2.4", em)
        self.assertEqual(guards.lockout_state(em), (False, 0))
        self.assertTrue(guards.login_allowed("192.0.2.4", em))

    def test_b_ip_window_independent_of_lockout(self):
        em = "okno@test.local"
        for _ in range(5):
            guards.login_failed("192.0.2.1", em)        # rovnaká IP+e-mail → okno vyčerpané + lockout 30 s
        self.assertFalse(guards.login_allowed("192.0.2.1", em))
        self.t[0] += 31                                # lockout vypršal, okno (300 s) trvá
        self.assertFalse(guards.login_allowed("192.0.2.1", em), "okno per IP+e-mail ostáva 5 min")
        self.assertTrue(guards.login_allowed("192.0.2.2", em), "iná IP: len lockout rozhoduje")
        self.t[0] += 300
        self.assertTrue(guards.login_allowed("192.0.2.1", em))

    def test_c_base_from_settings(self):
        db.set_settings(self.conn, {"auth.lockout_base_sec": "10"}, 1)
        self.assertEqual(self._fail(5, "base@test.local"), 10)
        self.t[0] += 11
        self.assertEqual(self._fail(1, "base@test.local"), 20)


# ══ T6.2 — scope behov (unit nad run.py / triage / actions_flags) ═════════════
class T62Scope(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("f5b_scope")
        self.conn = helpers.init_db_isolated()
        self.admin_id, self.user_id = _setup_users()
        helpers.seed_account(self.conn, "acc-u1", user_id=self.admin_id, email="a1@example.test")
        helpers.seed_account(self.conn, "acc-u2", user_id=self.user_id, email="u2@example.test")
        for i in range(2):
            helpers.seed_mail(self.conn, "acc-u1", 100 + i, user_id=self.admin_id, body="x")
            helpers.seed_mail(self.conn, "acc-u2", 200 + i, user_id=self.user_id, body="x")
        self.conn.execute("UPDATE emails SET ai_done=0"); self.conn.commit()
        self.calls = {"sync": [], "triage": [], "autoproc": [], "analyze": []}
        self._orig = (sync_mod.sync_account, run.triage_mod.run_triage, run.autoproc.run_all, run._auto_analyze_cases)
        sync_mod.sync_account = lambda conn, acc, settings: self.calls["sync"].append(acc["id"]) or {}
        run.triage_mod.run_triage = lambda **kw: self.calls["triage"].append(kw.get("user_id")) or 0
        run.autoproc.run_all = lambda **kw: self.calls["autoproc"].append(kw.get("user_id")) or {}
        run._auto_analyze_cases = lambda uid=None: self.calls["analyze"].append(uid) or 0

    def tearDown(self):
        sync_mod.sync_account, run.triage_mod.run_triage, run.autoproc.run_all, run._auto_analyze_cases = self._orig
        self.conn.close()

    def test_a_run_fetch_scoped_vs_all(self):
        res = run.run_fetch(user_id=self.user_id)
        self.assertTrue(res["ok"])
        self.assertEqual(self.calls["sync"], ["acc-u2"], "T6.2: ne-admin fetch len nad vlastným účtom")
        self.assertEqual((self.calls["triage"], self.calls["autoproc"], self.calls["analyze"]),
                         ([self.user_id], [self.user_id], [self.user_id]))
        for k in self.calls:
            self.calls[k].clear()
        res = run.run_fetch()                                   # scheduler/admin: default nezmenený
        self.assertTrue(res["ok"])
        self.assertEqual(sorted(self.calls["sync"]), ["acc-u1", "acc-u2"])
        self.assertEqual(self.calls["triage"], [None])

    def test_b_run_sync_scoped_vs_all(self):
        res = run.run_sync(user_id=self.user_id)
        self.assertEqual(set(res["core"]), {self.user_id})
        self.assertTrue(res["core"][self.user_id]["skipped"])
        res = run.run_sync()
        self.assertTrue({1, self.admin_id, self.user_id} <= set(res["core"]))

    def test_c_triage_sql_scoped(self):
        run.triage_mod.run_triage = self._orig[1]                # reálny run_triage, AI vetva sa nespustí
        seen = []
        orig_split = triage_mod._split_by_policy
        triage_mod._split_by_policy = lambda conn, rows: seen.extend(rows) or ([], [], [])
        try:
            self.assertEqual(triage_mod.run_triage(user_id=self.user_id), 0)
            self.assertEqual({r["user_id"] for r in seen}, {self.user_id})
            self.assertEqual(len(seen), 2)
            seen.clear()
            triage_mod.run_triage()
            self.assertEqual({r["user_id"] for r in seen}, {self.admin_id, self.user_id})
        finally:
            triage_mod._split_by_policy = orig_split

    def test_d_autoproc_scoped(self):
        run.autoproc.run_all = self._orig[2]
        stats = autoproc.run_all(user_id=self.user_id)
        self.assertEqual(set(stats), {self.user_id})
        self.assertTrue({1, self.admin_id, self.user_id} <= set(autoproc.run_all()))

    def test_e_batch_endpoints_user_scoped(self):
        """batch_approve / proposals / empty_trash idú cez _select_inbox(user_id, …) — cudzie maily sa nevyberú."""
        rows = actions_flags._select_inbox(self.user_id, "1=1", ())
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["account_id"] == "acc-u2" for r in rows), "len účet usera 2")
        rows = actions_flags._select_inbox(self.admin_id, "1=1", ())
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["account_id"] == "acc-u1" for r in rows))
        self.assertEqual(guards.scope_user_id({"id": 7, "role": "admin"}), None)
        self.assertEqual(guards.scope_user_id({"id": 7, "role": "user"}), 7)
        allowed, skipped = guards.filter_settings({"id": 7, "role": "user"},
                                                  {"auto.fetch_interval_min": "5", "triage.cap_per_run": "1",
                                                   "sync.window_days": "9", "auth.idle_hours": "1",
                                                   "sync.core_path": "/x", "cases.auto_analyze": "1"})
        self.assertEqual(set(skipped), {"auto.fetch_interval_min", "triage.cap_per_run", "sync.window_days", "auth.idle_hours",
                                        "sync.core_path"})   # A1 (1. 12. 2026): cesta synchronizácie patrí medzi kľúče správcu
        self.assertEqual(set(allowed), {"cases.auto_analyze"})
        self.assertEqual(guards.filter_settings({"id": 1, "role": "admin"}, {"auto.x": "1"}), ({"auto.x": "1"}, []))


# ══ Server 8772 — T6.4 Origin, cookie atribúty, T6.3 cez HTTP, T6.2 cez HTTP, settings gating, lockout ══
class T5bServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        cls.db_path = helpers.tmp_db("f5b_server")
        conn = helpers.init_db_isolated()
        cls.admin_id, cls.user_id = _setup_users()
        helpers.seed_account(conn, "acc-u1", user_id=cls.admin_id, email="a1@example.test")
        helpers.seed_account(conn, "acc-u2", user_id=cls.user_id, email="u2@example.test")
        cls.read_token = api_tokens.create(conn, cls.user_id, "f5b-read", ["read"])["token"]
        conn.commit()   # api_tokens.create necommituje (commit robí volajúci)
        conn.close()
        cls.log_path = os.path.join(helpers.TMP_DIR, "f5b_server.log")
        cls.log_f = open(cls.log_path, "w")
        env = {**os.environ, "V6_DB_PATH": cls.db_path, "V6_TEST_PORT": str(PORT)}
        cls.proc = subprocess.Popen([sys.executable, "-m", "src.api.app"], cwd=helpers.BASE_DIR, env=env,
                                    stdout=cls.log_f, stderr=subprocess.STDOUT, text=True)
        for _ in range(60):
            try:
                if cls._http("/api/health")[0] == 200:
                    break
            except (urllib.error.URLError, ConnectionError, OSError):
                if cls.proc.poll() is not None:
                    raise RuntimeError("server skončil predčasne: " + open(cls.log_path).read()[-2000:])
                time.sleep(0.5)
        else:
            cls.proc.terminate(); cls.log_f.close()   # 17. 11. 2026: pri neúspechu nenechať skúšobný server bežať (osirotený proces držal port služby)
            raise RuntimeError("server 8772 nenabehol")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.log_f.close()

    @staticmethod
    def _http(path, data=None, headers=None):
        req = urllib.request.Request(URL + path, method="POST" if data is not None else "GET")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, data=json.dumps(data).encode() if data is not None else None, timeout=15) as r:
                return r.status, json.loads(r.read() or b"{}"), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def _login(self, creds, extra=None):
        code, body, hdr = self._http("/api/auth/login", {"email": creds[0], "password": creds[1]},
                                     {"Origin": URL, **(extra or {})})
        self.assertEqual(code, 200, body)
        sc = hdr.get("Set-Cookie", "")
        self.assertTrue(sc.startswith("sid="), sc)
        return sc.split(";", 1)[0], sc

    def _conn(self):
        c = sqlite3.connect(self.db_path, timeout=5)
        c.row_factory = sqlite3.Row
        return c

    def _wait_run(self, cookie, prev_last, timeout=40):
        """/api/run_status vyžaduje prihlásenie → cookie."""
        for _ in range(timeout * 4):
            st = self._http("/api/run_status", headers={"Cookie": cookie})[1]
            if st.get("running") is None and st.get("last_fetch") and st.get("last_fetch") != prev_last:
                return st
            time.sleep(0.25)
        self.fail("beh fetch neskončil včas")

    def test_01_t6_4_origin_missing_without_bearer_403(self):
        code, body, _ = self._http("/api/action", {"type": "flag", "id": 1})
        self.assertEqual((code, body), (403, {"ok": False, "error": "origin"}))
        code, body, _ = self._http("/api/action", {"type": "flag", "id": 1}, {"Origin": "null"})
        self.assertEqual((code, body["error"]), (403, "origin"), "Origin: null = ako chýbajúci")
        c = self._conn()
        try:
            rows = c.execute("SELECT detail FROM audit_log WHERE action='origin_rejected'").fetchall()
        finally:
            c.close()
        self.assertGreaterEqual(len(rows), 2)
        self.assertIn("bez Origin/Referer a bez Bearer", rows[0]["detail"])

    def test_02_t6_4_origin_allowed_or_foreign(self):
        for hdrs in ({"Origin": "http://office.local"}, {"Origin": "https://office.local:8443"},
                     {"Origin": URL}, {"Referer": f"{URL}/index.html"},
                     {"Origin": "http://stroj_bdf68.local:8770"}, {"Origin": "http://192.0.2.84:8770"}):
            code, body, _ = self._http("/api/action", {"type": "flag", "id": 1}, hdrs)
            self.assertEqual((code, body.get("error")), (401, "unauthorized"), hdrs)   # prešiel guardom → auth
        cookie, _ = self._login(USER)
        for hdrs in ({"Origin": "http://evil.example"}, {"Referer": "https://evil.example/x"},
                     {"Origin": "http://office.local.evil.example"}):
            code, body, _ = self._http("/api/action", {"type": "flag", "id": 1}, {**hdrs, "Cookie": cookie})
            self.assertEqual((code, body), (403, {"ok": False, "error": "origin"}), hdrs)   # aj s platnou session

    def test_03_t6_4_login_exempt_and_bearer_without_origin(self):
        code, body, _ = self._http("/api/auth/login", {"email": "x@test.local", "password": "zle-heslo"})
        self.assertEqual((code, body["error"]), (401, guards.GENERIC_LOGIN_ERROR), "login bez Origin nie je 403")
        code, body, _ = self._http("/api/action", {"type": "flag", "id": 1}, {"Authorization": "Bearer v6_neplatny"})
        self.assertEqual((code, body.get("error")), (401, "unauthorized"), "Bearer bez Origin prejde guardom")
        code, body, _ = self._http("/api/settings", {"updates": {"cases.auto_analyze": "1"}},
                                   {"Authorization": f"Bearer {self.read_token}"})
        self.assertEqual(code, 403); self.assertIn("API tokenu", body["error"])   # prešiel Origin aj auth → token_forbids (TOKEN_NEVER)
        code, body, _ = self._http("/api/action", {"type": "flag", "id": 1},
                                   {"Authorization": f"Bearer {self.read_token}", "Origin": "http://evil.example"})
        self.assertEqual(body.get("error"), "origin", "cudzí Origin odmietnutý aj s Bearer")

    def test_04_cookie_sid_attributes(self):
        cookie, sc = self._login(ADMIN)
        self.assertTrue(sc.startswith("sid=") and not sc.startswith("__Host-"), sc)
        for attr in ("HttpOnly", "SameSite=Lax", "Path=/", "Max-Age="):
            self.assertIn(attr, sc)
        self.assertNotIn("Secure", sc, "lokálny http bez Secure")
        _, sc2 = self._login(ADMIN, {"X-Forwarded-Proto": "https"})
        self.assertIn("; Secure", sc2, "za nginx (https) Secure")
        code, body, hdr = self._http("/api/auth/logout", {}, {"Origin": URL, "Cookie": cookie})
        self.assertEqual(code, 200)
        self.assertIn("Max-Age=0", hdr.get("Set-Cookie", ""))

    def test_05_t6_3_idle_and_absolute_over_http(self):
        cookie, _ = self._login(USER)
        tok = cookie.split("=", 1)[1]
        self.assertEqual(self._http("/api/accounts", headers={"Cookie": cookie})[0], 200)
        c = self._conn()
        try:
            _set(c, tok, last_seen=_iso(-25 * HOUR))
            self.assertEqual(self._http("/api/accounts", headers={"Cookie": cookie})[0], 401, "T6.3 idle 24 h → 401")
            self.assertIsNone(_session_row(c, tok))
            cookie, _ = self._login(USER)
            tok = cookie.split("=", 1)[1]
            _set(c, tok, created_at=_iso(-31 * DAY))
            self.assertEqual(self._http("/api/auth/me", headers={"Cookie": cookie})[1]["ok"], False, "T6.3 absolute 30 d")
            self.assertIsNone(_session_row(c, tok))
        finally:
            c.close()

    def test_06_t6_2_fetch_scoped_over_http(self):
        cookie, _ = self._login(USER)
        prev = self._http("/api/run_status", headers={"Cookie": cookie})[1].get("last_fetch")
        code, body, _ = self._http("/api/fetch", {}, {"Origin": URL, "Cookie": cookie})
        self.assertEqual((code, body.get("started")), (200, True))
        self._wait_run(cookie, prev)
        log = open(self.log_path, encoding="utf-8", errors="replace").read()
        self.assertIn("❌ acc-u2", log, "vlastný účet sa skúsil (secret neexistuje → chyba, IMAP sa nevolá)")
        self.assertNotIn("acc-u1", log, "T6.2: ne-admin nespustil fetch nad cudzím účtom")
        acookie, _ = self._login(ADMIN)
        prev = self._http("/api/run_status", headers={"Cookie": acookie})[1].get("last_fetch")
        self.assertEqual(self._http("/api/fetch", {}, {"Origin": URL, "Cookie": acookie})[1].get("started"), True)
        self._wait_run(acookie, prev)
        log = open(self.log_path, encoding="utf-8", errors="replace").read()
        self.assertIn("❌ acc-u1", log, "admin: všetky účty")

    def test_07_settings_admin_gating(self):
        cookie, _ = self._login(USER)
        upd = {"auto.fetch_interval_min": "5", "triage.cap_per_run": "1", "cases.auto_analyze": "1"}
        code, body, _ = self._http("/api/settings", {"updates": upd}, {"Origin": URL, "Cookie": cookie})
        self.assertEqual(code, 200)
        self.assertEqual(sorted(body["skipped"]), ["auto.fetch_interval_min", "triage.cap_per_run"])
        code, body, _ = self._http("/api/settings", {"updates": {"auto.sync_interval_min": "3"}}, {"Origin": URL, "Cookie": cookie})
        self.assertEqual((code, body["error"]), (403, "forbidden"))
        c = self._conn()
        try:
            keys = {r[0] for r in c.execute("SELECT key FROM settings WHERE user_id=?", (self.user_id,))}
        finally:
            c.close()
        self.assertIn("cases.auto_analyze", keys)
        self.assertFalse({k for k in keys if k.startswith(("auto.", "triage."))})
        acookie, _ = self._login(ADMIN)
        code, body, _ = self._http("/api/settings", {"updates": {"auto.fetch_interval_min": "0"}}, {"Origin": URL, "Cookie": acookie})
        self.assertEqual((code, body), (200, {"ok": True, "skipped": []}))

    def test_08_lockout_over_http(self):
        for i in range(5):     # rôzne IP (X-Forwarded-For) → okno per IP+e-mail nezasiahne, lockout per účet áno
            code, body, _ = self._http("/api/auth/login", {"email": USER[0], "password": "zle"},
                                       {"X-Forwarded-For": f"10.9.9.{i + 1}"})
            self.assertEqual((code, body["error"]), (401, guards.GENERIC_LOGIN_ERROR))
        code, body, _ = self._http("/api/auth/login", {"email": USER[0], "password": USER[1]},
                                   {"X-Forwarded-For": "192.0.2.1"})   # A6 (1. 12. 2026): adresa, ktorá na účte zlyhala (predtým ľubovoľná adresa)
        self.assertEqual((code, body["error"]), (429, guards.THROTTLE_ERROR), "aj správne heslo počas lockoutu → 429")
        c = self._conn()
        try:
            self.assertEqual(len(helpers.audit_rows(c, action="login_failed", target=USER[0])), 5)
            locked = helpers.audit_rows(c, action="login_locked", target=USER[0])
        finally:
            c.close()
        self.assertEqual(len(locked), 1)
        self.assertIn("lock_sec=30", locked[0]["detail"])


# ══ Predvolené hodnoty v programe bez mena pôvodnej inštalácie (22. 11. 2026, krok 3 plánu nastavení inštalátora) ══
class PredvoleneBezMenaInstalacie(unittest.TestCase):
    def test_predvolene_povodne_meno_nie_je(self):
        """Bez config/local-defaults.json (čistá inštalácia pred nastavením) smie zápis prísť len z tohto počítača a cesta k súboru
        kľúča osobného robota nenesie meno pôvodnej inštalácie. Vlastný proces, lebo hodnoty inštalácie sa zlievajú pri načítaní modulu."""
        env = dict(os.environ, OFFICE_LOCAL_DEFAULTS="")          # prázdne = žiadny súbor inštalácie (src/store/db.py _local_defaults)
        kod = ("import json; from src.store import db; "
               "print(json.dumps([db.LOCAL_DEFAULTS, db.APP_DEFAULTS['auth.allowed_origins'], db.APP_DEFAULTS['tg_kanal.token_file']]))")
        p = subprocess.run([sys.executable, "-c", kod], capture_output=True, text=True, timeout=30, env=env, cwd=db.BASE_DIR)
        self.assertEqual(p.returncode, 0, p.stderr)
        instalacia, povody, subor = json.loads(p.stdout)
        self.assertEqual(instalacia, {}, "skúška musí bežať bez nastavení inštalácie")
        self.assertEqual(povody, "127.0.0.1,localhost")
        for meno in ("office.local", "office-local"):
            self.assertNotIn(meno, povody); self.assertNotIn(meno, subor)
        self.assertTrue(subor.startswith("~/.config/") and subor.endswith(".token"), subor)


if __name__ == "__main__":
    unittest.main()
