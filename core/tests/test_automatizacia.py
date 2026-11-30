"""A0 AUTOMATIZÁCIA (9. 11. 2026) — register + evidencia behov + adaptéry + modul + CLI + whitelist akcia.
Dočasná DB (helpers.tmp_db → V6_DB_PATH), žiadna sieť, HLASENIA_DIR do tests/_tmp (adaptér reports nečíta reálne súbory),
adaptéry nad falošnými riadkami; CLI beh.py cez subprocess s env V6_DB_PATH (db.db_path() ho rešpektuje)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

from tests import helpers
from src.store import db, db_schema_automatizacia as schema
from src.modules import automatizacia as A
from src.modules import mail_rules as MR
from src.mods.automatizacia import manifest as man
from src.ai import orchestrator as orch, orchestrator_v6 as v6
# A2 (9. 11. 2026): init_db seeduje aj pravidlá pošty → register má navyše kľúče pravidiel, ktoré nie sú v inventári (recenzia-google = existujúci adaptér reviews)
POCET_REGISTRA = A.SEED_COUNT + MR.POCET_NOVYCH_V_REGISTRI

BEH_PY = os.path.join(helpers.BASE_DIR, "scripts", "beh.py")


def _iso_ago(days=0, hours=0):
    return (datetime.now().astimezone() - timedelta(days=days, hours=hours)).isoformat(timespec="seconds")


class TAutomatizacia(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db("ta0")
        self._hl = tempfile.mkdtemp(prefix="ta0-hlasenia-")
        self._hl_prev = os.environ.get("HLASENIA_DIR")       # test_f21 nastavuje env pri importe – po teste ho vrátiť
        os.environ["HLASENIA_DIR"] = self._hl
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Test User', 'test@example.test', '', 'user')")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        if self._hl_prev is None:
            os.environ.pop("HLASENIA_DIR", None)
        else:
            os.environ["HLASENIA_DIR"] = self._hl_prev
        for f in os.listdir(self._hl):
            os.remove(os.path.join(self._hl, f))
        os.rmdir(self._hl)

    # ── schéma + seed ────────────────────────────────────────────────────────
    def test_ensure_idempotent_and_seed(self):
        c = self.conn
        schema.ensure(c); schema.ensure(c)                      # 2× bez chyby
        self.assertTrue(schema.has_tables(c))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM automations").fetchone()[0], POCET_REGISTRA)   # init_db už seedol (inventár + pravidlá pošty A2)
        self.assertEqual(A.seed(c), 0)                           # druhý seed nič nepridá
        self.assertEqual(c.execute("SELECT COUNT(*) FROM automations").fetchone()[0], POCET_REGISTRA)
        keys = {r["key"] for r in c.execute("SELECT key FROM automations")}
        for k in (A.KEY_SKUPINY, A.KEY_RECENZIE, A.KEY_RANNY_SUHRN, A.KEY_EKO_REFRESH, A.KEY_EKO_TG, "rutina-example-site"):
            self.assertIn(k, keys)
        # seed neprepíše upravený riadok
        A.prepnut(c, A.KEY_SKUPINY, False); c.commit()
        A.seed(c)
        self.assertEqual(A.get_automation(c, A.KEY_SKUPINY)["zapnuta"], 0)
        # zdroje len z povolenej množiny, rezim info, kroky = list
        for a in A.list_automations(c):
            self.assertIn(a["zdroj"], A.ZDROJE); self.assertIn(a["rezim"], ("info", "auto", "navrh")); self.assertIsInstance(a["kroky"], list)   # A2: pravidlá pošty majú auto/navrh
        self.assertEqual(len(A.list_automations(c, zdroj="cron")), len([a for a in A.list_automations(c) if a["zdroj"] == "cron"]))
        with self.assertRaises(ValueError):
            A.register_upsert(c, {"key": "x", "nazov": "x", "zdroj": "vesmir"})

    # ── beh lifecycle ────────────────────────────────────────────────────────
    def test_beh_lifecycle(self):
        c = self.conn
        rid = A.beh_start(c, A.KEY_RANNY_SUHRN, actor="test")
        self.assertEqual(A.get_beh(c, rid)["status"], "running")
        A.beh_krok(c, rid, "zostaviť", "ok", ms=12, detail="posta@example.test ok")
        A.beh_krok(c, rid, "odoslať", "ok", ms=30)
        time.sleep(0.01)
        b = A.beh_koniec(c, rid, "ok", vysledok="súhrn poslaný na example-org@x.sk", odkaz="/#hlasenia", audit_ids=[1, 2])
        self.assertEqual(b["status"], "ok"); self.assertIsNotNone(b["finished"]); self.assertIsNotNone(b["ms"])
        self.assertEqual(len(b["kroky"]), 2); self.assertEqual(b["audit_ids"], "1,2")
        self.assertNotIn("@", b["vysledok"]); self.assertNotIn("@", b["kroky"][0]["detail"])   # adresy sa neukladajú
        self.assertEqual(A.posledny_beh(c, A.KEY_RANNY_SUHRN)["id"], rid)
        with self.assertRaises(ValueError):
            A.beh_start(c, "neexistuje-xyz")
        with self.assertRaises(ValueError):
            A.beh_koniec(c, rid, "running")
        with self.assertRaises(ValueError):
            A.beh_koniec(c, 999999, "ok")
        rid2 = A.beh_jednorazovo(c, A.KEY_RANNY_SUHRN, "error", chyba="padlo", kroky=["a", {"nazov": "b", "stav": "error", "ms": 5}])
        b2 = A.get_beh(c, rid2)
        self.assertEqual(b2["status"], "error"); self.assertEqual(b2["kroky"][1]["stav"], "error"); self.assertEqual(b2["ms"], 0)
        t = A.tok(c, A.KEY_RANNY_SUHRN)
        self.assertEqual(t["posledny"]["id"], rid2); self.assertTrue(len(t["kroky"]) >= 1)
        self.assertEqual(len(A.historia(c, A.KEY_RANNY_SUHRN)), 2)
        self.assertEqual([x["id"] for x in A.historia(c, A.KEY_RANNY_SUHRN, len_chyby=True)], [rid2])

    def test_prehlad_pocita_7_dni(self):
        c = self.conn
        k = A.KEY_EKO_TG
        A.beh_jednorazovo(c, k, "ok", started=_iso_ago(days=1), finished=_iso_ago(days=1))
        A.beh_jednorazovo(c, k, "error", chyba="x", started=_iso_ago(days=2), finished=_iso_ago(days=2))
        A.beh_jednorazovo(c, k, "error", chyba="starý", started=_iso_ago(days=20), finished=_iso_ago(days=20))
        A.beh_jednorazovo(c, k, "warn", started=_iso_ago(hours=1), finished=_iso_ago(hours=1))
        p = A.prehlad(c)
        self.assertEqual(p["pocet"], POCET_REGISTRA)
        it = next(x for x in p["polozky"] if x["key"] == k)
        self.assertEqual(it["behy_7d"], 3); self.assertEqual(it["chyby_7d"], 1); self.assertEqual(it["varovania_7d"], 1)
        self.assertEqual(it["posledny"]["status"], "warn"); self.assertEqual(it["zdroj"], "cron"); self.assertEqual(it["rezim"], "info")
        self.assertEqual(it["zapnuta"], 1)
        nic = next(x for x in p["polozky"] if x["key"] == "auto-sync")
        self.assertIsNone(nic["posledny"]); self.assertEqual(nic["behy_7d"], 0)

    def test_unique_dedup_trigger_ref(self):
        c = self.conn
        r1 = A.beh_jednorazovo(c, A.KEY_RECENZIE, "ok", trigger_ref="reviews:42")
        r2 = A.beh_jednorazovo(c, A.KEY_RECENZIE, "error", trigger_ref="reviews:42")
        self.assertEqual(r1, r2)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM automation_runs WHERE key=?", (A.KEY_RECENZIE,)).fetchone()[0], 1)
        self.assertEqual(A.beh_start(c, A.KEY_RECENZIE, trigger_ref="reviews:42"), r1)
        # bez trigger_ref sa duplicity nekontrolujú
        A.beh_jednorazovo(c, A.KEY_RECENZIE, "ok"); A.beh_jednorazovo(c, A.KEY_RECENZIE, "ok")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM automation_runs WHERE key=?", (A.KEY_RECENZIE,)).fetchone()[0], 3)

    # ── adaptéry ─────────────────────────────────────────────────────────────
    def test_adapter_group_auto(self):
        c = self.conn
        from src.modules import groups_auto
        groups_auto.ensure(c)
        now = int(time.time())
        c.execute("INSERT INTO group_automation_runs(automation_id, user_id, group_id, ts, mode, action, matched, applied, actor, error, audit_id) "
                  "VALUES ('a1', 1, 'g1', ?, 'on', 'mark_read', 5, 4, 'group-auto', NULL, 77)", (now - 60,))
        c.execute("INSERT INTO group_automation_runs(automation_id, user_id, group_id, ts, mode, action, matched, applied, actor, error) "
                  "VALUES ('a1', 1, 'g1', ?, 'on', 'archive', 2, 0, 'group-auto', 'IMAP padol')", (now - 30,))
        c.execute("INSERT INTO group_automation_runs(automation_id, user_id, group_id, ts, mode, action, matched, applied, actor) "
                  "VALUES ('a2', 1, 'g2', ?, 'preview', 'delete', 9, 0, 'ui')", (now,))
        c.commit()
        self.assertEqual(A.adapter_group_auto(c), 3)
        self.assertEqual(A.adapter_group_auto(c), 0)                     # dedup
        h = A.historia(c, A.KEY_SKUPINY)
        self.assertEqual(len(h), 3)
        st = {x["trigger_ref"]: x for x in h}
        self.assertEqual(st["group_auto:1"]["status"], "ok"); self.assertEqual(st["group_auto:1"]["audit_ids"], "77")
        self.assertEqual(st["group_auto:2"]["status"], "error"); self.assertEqual(st["group_auto:2"]["chyba"], "IMAP padol")
        self.assertEqual(st["group_auto:3"]["status"], "skipped")

    def test_adapter_reviews_reports_logy(self):
        c = self.conn
        db.set_settings(c, {"reviews.sent.101": str(int(time.time()) - 100), "reviews.sent.102": str(int(time.time()))}, 1)
        self.assertEqual(A.adapter_reviews(c), 2); self.assertEqual(A.adapter_reviews(c), 0)
        self.assertEqual(A.posledny_beh(c, A.KEY_RECENZIE)["trigger_ref"], "reviews:102")
        # reports_log + hlásenie JSON (HLASENIA_DIR = tmp)
        from src.modules import reports
        c.execute("INSERT INTO reports_log(day, kind, text, sent_ok, ts) VALUES ('2026-11-09', 'daily', '<b>x</b>', 1, ?)", (int(time.time()),))
        c.execute("INSERT INTO reports_log(day, kind, text, sent_ok, ts) VALUES ('2026-11-08', 'daily', '<b>y</b>', 0, ?)", (int(time.time()) - 86400,))
        c.commit()
        reports.write_status("testmodul", "alarm", "Test", ["riadok 1", "kontakt a@b.sk"])
        n = A.adapter_reports(c)
        self.assertEqual(n, 3); self.assertEqual(A.adapter_reports(c), 0)
        self.assertEqual({x["status"] for x in A.historia(c, A.KEY_RANNY_SUHRN)}, {"ok", "error"})
        hb = A.posledny_beh(c, "hlasenie-testmodul")
        self.assertEqual(hb["status"], "error"); self.assertNotIn("a@b.sk", hb["vysledok"])
        self.assertEqual(A.get_automation(c, "hlasenie-testmodul")["zdroj"], "cron")
        # logy: čerstvý → ok, starý → warn; rovnaký mtime → dedup
        d = tempfile.mkdtemp(prefix="ta0-logy-")
        try:
            fresh, old = os.path.join(d, "fresh.log"), os.path.join(d, "old.log")
            with open(fresh, "w") as f:
                f.write("prvý\nposledný riadok od x@y.sk\n")
            with open(old, "w") as f:
                f.write("starý\n")
            os.utime(old, (time.time() - 3 * 86400, time.time() - 3 * 86400))
            logy = {"test-log-fresh": (fresh, 86400), "test-log-old": (old, 86400), "test-log-missing": (os.path.join(d, "nic*.log"), 60)}
            self.assertEqual(A.adapter_logy(c, logy=logy), 2); self.assertEqual(A.adapter_logy(c, logy=logy), 0)
            self.assertEqual(A.posledny_beh(c, "test-log-fresh")["status"], "ok")
            self.assertNotIn("@", A.posledny_beh(c, "test-log-fresh")["vysledok"])
            self.assertEqual(A.posledny_beh(c, "test-log-old")["status"], "warn")
            self.assertIsNone(A.get_automation(c, "test-log-missing"))
            # 19. 11. 2026: názov rutiny z nastavenia (tretia položka) – nový riadok ho dostane, riadok s kľúčom ako názvom sa premenuje,
            # názov upravený správcom sa nemení
            self.assertEqual(A.get_automation(c, "test-log-fresh")["nazov"], "test-log-fresh")
            A.adapter_logy(c, logy={"test-log-fresh": (fresh, 86400, "Skúšobná rutina"), "test-log-nova": (old, 86400, "Nová rutina")})
            self.assertEqual(A.get_automation(c, "test-log-fresh")["nazov"], "Skúšobná rutina")
            self.assertEqual(A.get_automation(c, "test-log-nova")["nazov"], "Nová rutina")
            c.execute("UPDATE automations SET nazov='Moje meno' WHERE key='test-log-nova'")
            A.adapter_logy(c, logy={"test-log-nova": (old, 86400, "Nová rutina")})
            self.assertEqual(A.get_automation(c, "test-log-nova")["nazov"], "Moje meno")
        finally:
            for f in os.listdir(d):
                os.remove(os.path.join(d, f))
            os.rmdir(d)

    def test_adapter_ekonomika_agenti_obnov(self):
        c = self.conn
        import sqlite3
        d = tempfile.mkdtemp(prefix="ta0-eko-")
        try:
            eko = os.path.join(d, "ekonomika_daily.db")
            e = sqlite3.connect(eko)
            e.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT, finished TEXT, step TEXT, status TEXT, rows INTEGER, note TEXT)")
            e.execute("INSERT INTO runs(started, finished, step, status, rows, note) VALUES ('2026-11-09 06:01:26','2026-11-09 06:02:28','refresh','ok',0,'rc=0')")
            e.execute("INSERT INTO runs(started, finished, step, status, rows, note) VALUES ('2026-11-09 06:02:28','2026-11-09 06:02:28','load','ok',28099,'firmy')")
            e.execute("INSERT INTO runs(started, finished, step, status, rows, note) VALUES ('2026-11-09 07:00:56','2026-11-09 07:00:56','telegram','error',0,'TG')")
            e.commit(); e.close()
            self.assertEqual(A.adapter_ekonomika(c, path=eko), 3); self.assertEqual(A.adapter_ekonomika(c, path=eko), 0)
            self.assertEqual(A.adapter_ekonomika(c, path=os.path.join(d, "chyba.db")), 0)
            self.assertEqual(len(A.historia(c, A.KEY_EKO_REFRESH)), 2)
            tg = A.posledny_beh(c, A.KEY_EKO_TG)
            self.assertEqual(tg["status"], "error"); self.assertEqual(tg["ms"], 0); self.assertEqual(tg["kroky"][0]["nazov"], "telegram")
            r = A.posledny_beh(c, A.KEY_EKO_REFRESH)
            self.assertEqual(r["trigger_ref"], "eko:2")
            # agenti: projekty.json → sessions/_stav.json
            sd = os.path.join(d, "sessions"); os.makedirs(sd)
            with open(os.path.join(sd, "_stav.json"), "w") as f:
                json.dump({"projekt": "testproj", "stav": "hotovo", "agent_id": "abc123", "agent_type": "testproj", "zaciatok": "2026-11-09T06:56",
                           "koniec": "2026-11-09T10:31", "posledny_zaznam": "/x/sessions/a.md", "tokeny_beh": 10, "websearch_beh": 0,
                           "porusenie": [], "poznamka": "ok"}, f)
            pj = os.path.join(d, "projekty.json")
            with open(pj, "w") as f:
                json.dump({"projekty": [{"slug": "testproj", "sessions_dir": sd}, {"slug": "bez", "sessions_dir": os.path.join(d, "nie")}]}, f)
            self.assertEqual(A.adapter_agenti(c, projekty_path=pj), 1); self.assertEqual(A.adapter_agenti(c, projekty_path=pj), 0)
            b = A.posledny_beh(c, "rutina-testproj")
            self.assertEqual(b["status"], "ok"); self.assertEqual(b["odkaz"], "/x/sessions/a.md"); self.assertEqual(b["trigger_ref"], "agent:abc123")
            self.assertEqual(b["ms"], int((datetime(2026, 11, 9, 10, 31) - datetime(2026, 11, 9, 6, 56)).total_seconds() * 1000))
            with open(os.path.join(sd, "_stav.json"), "w") as f:
                json.dump({"projekt": "testproj", "stav": "hotovo", "agent_id": "def456", "zaciatok": "2026-11-09T11:00", "koniec": "2026-11-09T11:05",
                           "porusenie": ["sudo cez ssh"]}, f)
            self.assertEqual(A.adapter_agenti(c, projekty_path=pj), 1)
            self.assertEqual(A.posledny_beh(c, "rutina-testproj")["status"], "error")
            self.assertEqual(A.adapter_agenti(c, projekty_path=os.path.join(d, "nie.json")), 0)
        finally:
            import shutil
            shutil.rmtree(d)
        out = A.obnov_adaptery(c)                 # fail-open: všetky kľúče, čísla alebo 'chyba: …'
        self.assertEqual(set(out), set(A.ADAPTERY))
        for v in out.values():
            self.assertTrue(isinstance(v, int) or str(v).startswith("chyba:"), v)

    # ── modul (manifest.handle) ──────────────────────────────────────────────
    def test_manifest_handle(self):
        c = self.conn
        from src import mods
        self.assertIn("automatizacia", mods.all_manifests())
        self.assertEqual(man.MANIFEST["nav"]["label"], "AUTOMATIZÁCIA"); self.assertEqual(man.MANIFEST["mail_actions"], [])
        self.assertIsNotNone(c.execute("SELECT 1 FROM modules WHERE key='automatizacia'").fetchone())   # sync_registry
        ctx1, ctx2 = {"user_id": 1, "conn": c, "settings": {}}, {"user_id": 2, "conn": c, "settings": {}}
        r = man.handle("prehlad", {}, ctx1)
        self.assertTrue(r["ok"]); self.assertEqual(r["pocet"], POCET_REGISTRA); self.assertIn("posledny", r["polozky"][0])
        self.assertTrue(man.handle("zoznam", {"zdroj": "cron"}, ctx1)["ok"])
        self.assertTrue(man.handle("tok", {"key": "auto-sync"}, ctx1)["ok"])
        self.assertFalse(man.handle("tok", {"key": "nie"}, ctx1)["ok"])
        self.assertTrue(man.handle("historia", {"key": "auto-sync", "limit": 5, "len_chyby": True}, ctx1)["ok"])
        self.assertFalse(man.handle("historia", {"key": "nie"}, ctx1)["ok"])
        rp = man.handle("pravidla", {}, ctx1); self.assertTrue(rp["ok"]); self.assertEqual(len(rp["pravidla"]), len(MR.DEFAULT_RULES))   # A2: init_db seeduje 5 pravidiel (user 1)
        self.assertEqual({r["nazov"] for r in rp["pravidla"]}, {d["nazov"] for d in MR.DEFAULT_RULES})
        # prepnut: user → odmietnuté bez zmeny; admin → zmena + audit actor ui
        self.assertEqual(man.handle("prepnut", {"key": "auto-sync", "zapnuta": 0}, ctx2), {"ok": False, "error": "len admin"})
        self.assertEqual(A.get_automation(c, "auto-sync")["zapnuta"], 1)
        r = man.handle("prepnut", {"key": "auto-sync", "zapnuta": "0"}, ctx1)
        self.assertTrue(r["ok"]); self.assertEqual(A.get_automation(c, "auto-sync")["zapnuta"], 0)
        rows = helpers.audit_rows(c, action="automation_toggle")
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0]["actor"], "ui"); self.assertEqual(rows[0]["target"], "auto-sync")
        self.assertFalse(man.handle("prepnut", {"key": "nie", "zapnuta": 1}, ctx1)["ok"])
        self.assertFalse(man.handle("prepnut", {"key": "auto-sync"}, ctx1)["ok"])
        r = man.handle("obnov_adaptery", {}, ctx1)
        self.assertTrue(r["ok"]); self.assertEqual(set(r["adaptery"]), set(A.ADAPTERY))
        self.assertFalse(man.handle("neznama", {}, ctx1)["ok"])

    # ── whitelist akcia automation_run (orchestrator) ───────────────────────
    def test_orchestrator_automation_run(self):
        c = self.conn
        spec = orch.ALLOWED_ACTIONS["automation_run"]
        self.assertEqual(spec["kind"], "write"); self.assertFalse(spec["destructive"]); self.assertTrue(spec["actor_arg"])
        self.assertEqual(v6.json_schema(spec)["required"], ["key", "status"])
        self.assertIn("jedno z", v6.run_action(c, 1, "automation_run", {"key": "auto-sync", "status": "zle"}, "chat")["error"])
        self.assertIn("neznáma automatizácia", v6.run_action(c, 1, "automation_run", {"key": "nie-je", "status": "ok"}, "chat")["error"])
        res = v6.run_action(c, 1, "automation_run", {"key": "rutina-example-site", "status": "ok", "vysledok": "2 opravy, TG poslané",
                                                      "odkaz": "/x/sessions/2026-11-09-0656-palec-dole.md", "trigger_ref": "session:2026-11-09-0656",
                                                      "kroky": json.dumps(["zber", {"nazov": "oprava", "stav": "ok", "ms": 1200}])}, "claude")   # O6 (30. 11. 2026): návrh potvrdí aktér, ktorý ho vytvoril
        self.assertTrue(res["ok"] and res["kind"] == "write", res)
        self.assertEqual(res["proposal"]["label"], "Zapísať beh automatizácie")
        out = orch.confirm_action(1, res["proposal"]["token"], actor="claude")
        self.assertTrue(out["ok"], out)
        rid = out["result"]["result"]["run_id"]
        b = A.get_beh(c, rid)
        self.assertEqual(b["status"], "ok"); self.assertEqual(b["actor"], "claude"); self.assertEqual(b["kroky"][1]["ms"], 1200)
        self.assertEqual(b["trigger_ref"], "session:2026-11-09-0656")
        # dedup cez trigger_ref aj cez akciu
        res2 = v6.run_action(c, 1, "automation_run", {"key": "rutina-example-site", "status": "error", "trigger_ref": "session:2026-11-09-0656"}, "claude")
        out2 = orch.confirm_action(1, res2["proposal"]["token"], actor="claude")
        self.assertEqual(out2["result"]["result"]["run_id"], rid)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM automation_runs WHERE key='rutina-example-site'").fetchone()[0], 1)

    # ── CLI beh.py (subprocess, V6_DB_PATH) ──────────────────────────────────
    def test_cli_beh_py(self):
        env = dict(os.environ, V6_DB_PATH=self.db_path)

        def run(*args):
            return subprocess.run([sys.executable, "-I", BEH_PY, *args], capture_output=True, text=True, env=env, cwd=helpers.BASE_DIR, timeout=60)

        r = run("zoznam")
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("auto-sync · cas", r.stdout)
        r = run("start", "zaloha-db-v6", "--actor", "timer", "--ref", "timer:2026-11-09")
        self.assertEqual(r.returncode, 0, r.stderr)
        rid = int(r.stdout.strip())
        self.assertEqual(run("krok", str(rid), "dump", "ok", "--ms", "350", "--detail", "12 MB").returncode, 0)
        r = run("koniec", str(rid), "ok", "--vysledok", "záloha OK", "--odkaz", "logs/db_backup.log")
        self.assertEqual(r.returncode, 0, r.stderr); self.assertTrue(r.stdout.startswith(f"{rid} ok "))
        b = A.get_beh(self.conn, rid)
        self.assertEqual(b["status"], "ok"); self.assertEqual(b["actor"], "timer"); self.assertEqual(b["kroky"][0]["ms"], 350)
        self.assertIsNotNone(b["ms"]); self.assertEqual(b["vysledok"], "záloha OK")
        r = run("raz", "zaloha-db-v6", "error", "--chyba", "disk plný", "--ref", "timer:2026-11-10")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(A.get_beh(self.conn, int(r.stdout.strip()))["chyba"], "disk plný")
        # neznámy key → exit 2, nič sa nezapíše
        before = self.conn.execute("SELECT COUNT(*) FROM automation_runs").fetchone()[0]
        r = run("start", "neexistuje-xyz")
        self.assertEqual(r.returncode, 2); self.assertIn("neznáma automatizácia", r.stderr)
        self.assertEqual(run("raz", "zaloha-db-v6", "zly-stav").returncode, 2)
        self.assertEqual(run("koniec", "999999", "ok").returncode, 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM automation_runs").fetchone()[0], before)


    # ── A4 (9. 11. 2026): AUTO odpovede z audit_log + rutiny projektov + CLI centrály ─────────────────────────
    def test_a4_adapter_audit_auto(self):
        c = self.conn
        self.assertEqual(A.adapter_audit_auto(c), 0)                        # bez riadkov nič (kľúč sa nezakladá nanovo)
        ts = int(time.time()) - 600
        c.execute("INSERT INTO audit_log(ts,user_id,actor,action,target,account_id,ok,detail) VALUES (?,?,?,?,?,?,?,?)",
                  (ts, 1, "claude-auto", "auto_reply", "helka.test@example.test", None, 1, "mail 20771 odpoveď na dopyt (adresa helka.test@example.test)"))
        c.execute("INSERT INTO audit_log(ts,user_id,actor,action,target,account_id,ok,detail) VALUES (?,?,?,?,?,?,?,?)",
                  (ts + 60, 1, "claude-auto", "auto_reply", "damius", None, 1, "telegram 100000003 odpoveď"))
        c.execute("INSERT INTO audit_log(ts,user_id,actor,action,target,account_id,ok,detail) VALUES (?,?,?,?,?,?,?,?)",
                  (ts + 120, 1, "claude-auto", "auto_reply", "damius", None, 0, "telegram 100000003 zlyhalo"))
        c.execute("INSERT INTO audit_log(ts,user_id,actor,action,target,account_id,ok,detail) VALUES (?,?,?,?,?,?,?,?)",
                  (ts + 180, 1, "claude", "case_action_done", "x", None, 1, "iná akcia – nie auto_reply"))
        c.commit()
        self.assertEqual(A.adapter_audit_auto(c), 3)
        self.assertEqual(A.adapter_audit_auto(c), 0)                        # dedup audit:<id>
        h = A.historia(c, A.KEY_AUTO, limit=10)
        self.assertEqual(len(h), 3)
        st = sorted(b["status"] for b in h); self.assertEqual(st, ["error", "ok", "ok"])
        for b in h:
            self.assertNotIn("@", (b["vysledok"] or "") + (b["odkaz"] or "") + (b["chyba"] or ""))   # adresy nikdy
            self.assertTrue(b["actor"].startswith("adapter:audit:claude-auto")); self.assertTrue(b["trigger_ref"].startswith("audit:"))
        mail = [b for b in h if "kanál mail" in (b["vysledok"] or "")][0]
        self.assertIsNone(mail["odkaz"])                                     # prípad = e-mail → bez odkazu
        tg = [b for b in h if b["status"] == "ok" and "kanál telegram" in (b["vysledok"] or "")][0]
        self.assertEqual(tg["odkaz"], "#case/damius"); self.assertTrue(tg["started"].startswith(datetime.fromtimestamp(ts + 60).strftime("%Y-%m-%dT%H:%M")))
        self.assertIn("audit_auto", A.ADAPTERY)
        self.assertEqual(set(A.obnov_adaptery(c)), set(A.ADAPTERY))

    def test_a4_registruj_rutiny_a_cli_centraly(self):
        c = self.conn
        reg = {"projekty": [
            {"slug": "test-proj", "rutiny": [
                {"nazov": "palec-dole", "cas": "06:25", "spusta": "CronCreate centrály", "rola": "vykonny", "model": "claude-opus-5-5", "vystup": "oprava + TG"},
                {"nazov": "backup", "cas": "03:15", "spusta": "timer – bez AI", "rola": None, "model": None, "vystup": "záloha"}]},
            {"slug": "bez-rutin", "rutiny": []}]}
        pj = os.path.join(helpers.TMP_DIR, "ta4-projekty.json")
        with open(pj, "w", encoding="utf-8") as f:
            json.dump(reg, f)
        pred = c.execute("SELECT COUNT(*) FROM automations").fetchone()[0]
        keys = A.registruj_rutiny_projektov(c, pj)
        self.assertEqual(keys, ["rutina-test-proj-palec-dole"])              # rutina bez roly (timer) sa neregistruje
        self.assertEqual(c.execute("SELECT COUNT(*) FROM automations").fetchone()[0], pred + 1)
        r = A.get_automation(c, "rutina-test-proj-palec-dole")
        self.assertEqual((r["zdroj"], r["rezim"], r["zapnuta"], r["vlastnik"], r["spustac"], r["adapter"]), ("rutina", "info", 1, "test-proj", "06:25", None))
        self.assertEqual(len(r["kroky"]), 3); self.assertIn("beh.py start", r["kroky"][0]); self.assertIn("beh.py koniec", r["kroky"][2])
        A.prepnut(c, "rutina-test-proj-palec-dole", 0); c.commit()
        self.assertEqual(A.registruj_rutiny_projektov(c, pj), keys)          # idempotentné, zapnuta=0 ostáva
        self.assertEqual(A.get_automation(c, "rutina-test-proj-palec-dole")["zapnuta"], 0)
        self.assertEqual(A.registruj_rutiny_projektov(c, os.path.join(helpers.TMP_DIR, "neexistuje.json")), [])
        # CLI ako centrála: start pri delegácii → koniec po kontrole hand-backu s odkazom na záznam
        env = dict(os.environ, V6_DB_PATH=self.db_path)
        run = lambda *a: subprocess.run([sys.executable, "-I", BEH_PY, *a], capture_output=True, text=True, env=env, cwd=helpers.BASE_DIR, timeout=60)
        r1 = run("start", "rutina-test-proj-palec-dole", "--actor", "centrala", "--ref", "agent:a495c119cbc1362e7")
        self.assertEqual(r1.returncode, 0, r1.stderr); rid = int(r1.stdout.strip())
        self.assertEqual(A.get_beh(c, rid)["status"], "running")
        r2 = run("koniec", str(rid), "warn", "--vysledok", "kontrola: OPRAVENÉ: chýbal riadok Ručne pre usera", "--odkaz", "/opt/office/user/sessions/2026-11-09-0656-palec-dole.md")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        b = A.get_beh(c, rid)
        self.assertEqual((b["status"], b["actor"], b["trigger_ref"]), ("warn", "centrala", "agent:a495c119cbc1362e7"))
        self.assertTrue(b["odkaz"].endswith("palec-dole.md"))
        r3 = run("start", "rutina-test-proj-palec-dole", "--actor", "centrala", "--ref", "agent:a495c119cbc1362e7")   # dedup: ten istý agent → ten istý beh
        self.assertEqual(int(r3.stdout.strip()), rid)
        self.assertEqual(A.posledny_beh(c, "rutina-test-proj-palec-dole")["id"], rid)


if __name__ == "__main__":
    unittest.main()
