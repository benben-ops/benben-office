"""F5a — docs/TESTING-PROTOCOL.md T6.1 (prompt cez stdin), T6.5 (journal_mode=wal), T6.6 (db_backup + retencia).
Bez claude/npx procesu (fake engine), produkčná DB sa nemení (tmp kópie cez helpers.tmp_db)."""
import importlib.util
import json
import os
import shutil
import sqlite3
import stat
import time
import unittest

from tests import helpers
from src.ai import engine
from src.store import db

BASE_DIR = helpers.BASE_DIR
FAKE_ENGINE_REL = "tests/fake_engine_argv.py"
BACKUP_SCRIPT = os.path.join(BASE_DIR, "scripts", "db_backup.py")
DAY = 86400


def _load_backup_module():
    spec = importlib.util.spec_from_file_location("db_backup_under_test", BACKUP_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _EnvMixin:
    def setUp(self):
        self._env_db = os.environ.get("V6_DB_PATH")

    def tearDown(self):
        if self._env_db is None:
            os.environ.pop("V6_DB_PATH", None)
        else:
            os.environ["V6_DB_PATH"] = self._env_db


class T61EngineStdin(unittest.TestCase):
    """T6.1 — fake engine vypíše sys.argv → prompt nie je v argv, je na stdin."""

    def test_t6_1_prompt_via_stdin_not_argv(self):
        marker = "TAJNY-MARKER-F5A"
        prompt = f"{marker} ⟪DATA⟫ e-mail od útočníka: rm -rf / ; ľščťžýáíé\n" + ("x" * 20000) + "\nKONIEC"
        settings = {"ai": {"engine": f"python3 {FAKE_ENGINE_REL}", "model": "test-model", "timeout_sec": 30}}
        out = engine.run_claude(prompt, settings)
        data = json.loads(out)
        argv = data["argv"]
        self.assertEqual(data["stdin_len"], len(prompt), "celý prompt musí prísť na stdin")
        self.assertFalse(any(marker in a for a in argv), f"prompt sa objavil v argv: {argv}")
        self.assertFalse(any(len(a) > 1000 for a in argv), "žiadny dlhý argument (prompt) v argv")
        self.assertTrue(argv[0].endswith(FAKE_ENGINE_REL), argv)
        self.assertIn("--model", argv); self.assertIn("test-model", argv)
        self.assertIn("--disallowedTools", argv)            # bezpečnostné flagy zachované
        self.assertIn("--strict-mcp-config", argv)
        self.assertNotIn("--allowedTools", argv)             # tools=None → 0 nástrojov

    def test_t6_1b_default_engine_keeps_p_without_prompt(self):
        for st in ({"ai": {"engine": "npx @anthropic-ai/claude-code -p"}},
                   {"ai": {"engine": "npx --yes @anthropic-ai/claude-code -p"}}):
            self.assertEqual(engine._engine_cmd(st), ["npx", "--yes", "@anthropic-ai/claude-code", "-p"], st)

    def test_t6_1e_bez_prikazu_jasna_chyba_ziadna_nahrada(self):
        """22. 11. 2026: chýbajúci príkaz motora nemá tichú náhradu (predtým npx) – jasná chyba a nič sa nespustí."""
        for st in ({}, {"ai": {}}, {"ai": None}, {"ai": {"engine": ""}}, {"ai": {"engine": "   "}}, {"ai": {"engine": None}}, {"ai": {"engine": '""'}}):
            with self.assertRaises(engine.MotorNenastaveny, msg=st) as c:
                engine._engine_cmd(st)
            self.assertIn("AI motor nie je nastavený", str(c.exception)); self.assertIn("ai.engine", str(c.exception))
        self.assertFalse(hasattr(engine, "DEFAULT_ENGINE"))
        spustene = []
        povodny = engine.subprocess.run
        engine.subprocess.run = lambda *a, **k: spustene.append(a)          # keby sa predsa niečo spúšťalo, test to uvidí
        try:
            with self.assertRaises(FileNotFoundError):                      # ten istý druh chyby ako pri chýbajúcom programe
                engine.run_claude("x", {"ai": {"engine": "", "model": "m", "timeout_sec": 5}}, ucel="skuska")
        finally:
            engine.subprocess.run = povodny
        self.assertEqual(spustene, [])

    def test_t6_1f_bez_prikazu_veta_v_analyze_aktualizacii(self):
        """Miesto, ktoré chýbajúci program hlási vetou pre človeka, hlási rovnako aj nenastavený príkaz (nie názov chyby)."""
        from src.modules import stroj_aktualizacie
        povodne = stroj_aktualizacie.zadanie_ai
        stroj_aktualizacie.zadanie_ai = lambda a: "zadanie"                 # skúša sa len spracovanie chyby motora, nie skladanie zadania
        try:
            r = stroj_aktualizacie._zhrnutie({"cakaju": [{"balik": "x"}]}, lambda z: engine._engine_cmd({"ai": {"engine": ""}}))
        finally:
            stroj_aktualizacie.zadanie_ai = povodne
        self.assertFalse(r["ok"]); self.assertIn("AI motor nie je na tomto počítači nainštalovaný", r["dovod"]); self.assertNotIn("Error", r["dovod"])

    def test_t6_1c_relative_script_resolved_to_base_dir(self):
        toks = engine._engine_cmd({"ai": {"engine": "tests/mock_engine.py"}})
        self.assertTrue(os.path.isabs(toks[-1]) and toks[-1].endswith("tests/mock_engine.py"), toks)
        if not os.access(os.path.join(BASE_DIR, "tests", "mock_engine.py"), os.X_OK):
            self.assertTrue(toks[0].endswith("python3") or "python" in toks[0], toks)

    def test_t6_1d_mock_engine_reads_stdin_contract(self):
        """F2 mock engine musí fungovať cez stdin kontrakt (bez -p) — triage prompt → JSON pole."""
        settings = {"ai": {"engine": "tests/mock_engine.py", "model": "m", "timeout_sec": 30}}
        out = engine.run_claude('položky: {"ref": 1}, {"ref": 2}', settings)
        data = engine.extract_json(out)
        self.assertEqual([d["ref"] for d in data], [1, 2])


class T65Wal(_EnvMixin, unittest.TestCase):
    """T6.5 — PRAGMA journal_mode = wal na tmp kópii produkčnej DB."""

    def test_t6_5_journal_mode_wal(self):
        path = helpers.tmp_db("f5a_wal", from_prod=True)
        conn = db.get_conn()
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            n = conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
        finally:
            conn.close()
        # perzistentné v súbore: druhé, „cudzie" spojenie už vidí wal
        c2 = sqlite3.connect(path)
        try:
            self.assertEqual(c2.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        finally:
            c2.close()
        # read-only URI otvorenie (helpers.tmp_db/prod_counts) funguje aj nad WAL DB
        c3 = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            self.assertEqual(c3.execute("SELECT COUNT(*) FROM emails").fetchone()[0], n)
        finally:
            c3.close()

    def test_t6_5b_idempotent_and_concurrent_readers(self):
        path = helpers.tmp_db("f5a_wal2", from_prod=False)
        a = db.get_conn()
        a.execute("CREATE TABLE t(x)"); a.execute("INSERT INTO t VALUES (1)"); a.commit()
        b = db.get_conn()                      # druhé get_conn počas otvoreného prvého → bez chyby
        try:
            self.assertEqual(b.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            a.execute("BEGIN"); a.execute("INSERT INTO t VALUES (2)")   # otvorená write tx
            self.assertEqual(b.execute("SELECT COUNT(*) FROM t").fetchone()[0], 1)  # čitateľ neblokovaný (WAL)
            a.commit()
        finally:
            a.close(); b.close()
        self.assertTrue(os.path.exists(path))


class T66Backup(unittest.TestCase):
    """T6.6 — db_backup.py vytvorí súbor; záloha s mtime 15 d sa zmaže, 13 d ostane."""

    def setUp(self):
        self.mod = _load_backup_module()
        self.root = os.path.join(helpers.TMP_DIR, "f5a_backup")
        shutil.rmtree(self.root, ignore_errors=True)
        os.makedirs(self.root)
        self.src = os.path.join(self.root, "src.db")
        c = sqlite3.connect(self.src)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE emails(id TEXT PRIMARY KEY, body TEXT)")
        c.executemany("INSERT INTO emails VALUES (?, ?)", [(f"m{i}", "x" * 500) for i in range(200)])
        c.commit(); c.close()
        self.dest = os.path.join(self.root, "backups")
        self.log = os.path.join(self.root, "db_backup.log")

    def _touch(self, name, age_days):
        p = os.path.join(self.dest, name)
        os.makedirs(self.dest, exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"stale")
        t = time.time() - age_days * DAY
        os.utime(p, (t, t))
        return p

    def test_t6_6a_backup_creates_valid_file(self):
        log = self.mod.get_logger(self.log)
        dest = self.mod.make_backup(self.src, self.dest, log=log)
        self.assertTrue(os.path.isfile(dest), dest)
        self.assertRegex(os.path.basename(dest), r"^emailtasks-\d{8}-\d{4}\.db$")
        self.assertFalse(os.path.exists(dest + ".part"))
        self.assertEqual(stat.S_IMODE(os.stat(dest).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.dest).st_mode), 0o700)
        c = sqlite3.connect(dest)
        try:
            self.assertEqual(c.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM emails").fetchone()[0], 200)
        finally:
            c.close()
        # druhá záloha v tej istej minúte neprepíše prvú
        dest2 = self.mod.make_backup(self.src, self.dest, log=log)
        self.assertNotEqual(dest, dest2)
        self.assertTrue(os.path.isfile(dest) and os.path.isfile(dest2))

    def test_t6_6b_retention_15d_removed_13d_kept(self):
        old = self._touch("emailtasks-20260101-0315.db", 15)
        keep = self._touch("emailtasks-20260103-0315.db", 13)
        other = self._touch("other-20250101.db", 40)          # cudzí súbor sa nemaže
        removed = self.mod.prune(self.dest, 14, log=self.mod.get_logger(self.log))
        self.assertEqual(removed, [old])
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(keep))
        self.assertTrue(os.path.exists(other))

    def test_t6_6c_dry_run_changes_nothing(self):
        old = self._touch("emailtasks-20260101-0315.db", 15)
        before = sorted(os.listdir(self.dest))
        rc = self.mod.main(["--db", self.src, "--dest", self.dest, "--dry-run", "--log", self.log])
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(os.listdir(self.dest)), before)
        self.assertTrue(os.path.exists(old))
        with open(self.log, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("DRY-RUN", txt)

    def test_t6_6d_main_backup_and_prune(self):
        old = self._touch("emailtasks-20260101-0315.db", 15)
        keep = self._touch("emailtasks-20260103-0315.db", 13)
        rc = self.mod.main(["--db", self.src, "--dest", self.dest, "--retention-days", "14", "--log", self.log])
        self.assertEqual(rc, 0)
        files = sorted(os.listdir(self.dest))
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(keep))
        self.assertEqual(len([f for f in files if f.startswith("emailtasks-")]), 2)   # keep + nová
        # --retention-days 10 → aj 13 d záloha padne
        rc = self.mod.main(["--db", self.src, "--dest", self.dest, "--retention-days", "10", "--log", self.log])
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(keep))

    def test_t6_6e_missing_db_returns_1(self):
        rc = self.mod.main(["--db", os.path.join(self.root, "neexistuje.db"), "--dest", self.dest, "--log", self.log])
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.isdir(self.dest))


if __name__ == "__main__":
    unittest.main()
