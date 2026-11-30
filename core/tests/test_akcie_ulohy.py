"""Krok C.1 (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v2-2026-11-23.md): úlohy v zozname povolených akcií – čítanie
otvorených úloh podľa predpony názvu a termínu, vytvorenie, úprava a stav cez návrh a potvrdenie. Dočasná databáza, vymyslené údaje,
skript centrály beží nad ňou (bez siete)."""
import json
import os
import subprocess
import sys
import unittest

from tests import helpers
from src.store import db
from src.modules import actions_tasks
from src.ai import actions_ulohy, orchestrator as orch, orchestrator_v6 as v6

U, H = 1, 3
AUTO = "🤖 AI-auto"
SKRIPT = os.path.join(helpers.BASE_DIR, "scripts", "claude_case.py")


class TAkcieUlohy(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db("akcie_ulohy")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka", "helka@example.test", "x"))
        c.commit()
        self.t = {}
        for kluc, uid, nazov, due in (("stara", U, AUTO + " [projekt]: skontrolovať feed", "2026-11-20"), ("dnes", U, AUTO + ": overiť zálohu", "2026-11-23"),
                                      ("neskor", U, AUTO + ": mesačný audit", "2026-12-07"), ("bez", U, AUTO + ": bez termínu", None),
                                      ("ina", U, "Zavolať dodávateľovi", "2026-11-21"), ("hotova", U, AUTO + ": už hotová", "2026-11-19"),
                                      ("cudzia", H, AUTO + ": úloha Helky", "2026-11-20")):
            self.t[kluc] = actions_tasks.create_task_manual(uid, nazov, due)["task_id"]
        actions_tasks.set_task_status(self.t["hotova"], U, "done")

    def tearDown(self):
        self.conn.close()

    def _citaj(self, uid=U, actor="claude", **args):
        r = v6.run_action(self.conn, uid, "tasks_open", args, actor=actor)
        self.assertTrue(r["ok"], r); self.assertEqual(r["kind"], "read")
        return r["result"]

    def _vykonaj(self, name, args, uid=U, actor="claude"):
        p = v6.run_action(self.conn, uid, name, dict(args), actor=actor); self.conn.commit()
        if not p["ok"]:
            return p
        self.assertEqual(p["kind"], "write")                                # zápis = najprv návrh
        return orch.confirm_action(uid, p["proposal"]["token"], actor=actor)

    def _uloha(self, tid):
        return self.conn.execute("SELECT title, due, notes, status, source, user_id FROM tasks WHERE id=?", (tid,)).fetchone()

    def _audit(self, action):
        return [(r["actor"], r["target"], r["ok"], r["detail"]) for r in
                self.conn.execute("SELECT actor, target, ok, detail FROM audit_log WHERE action=? ORDER BY id", (action,))]

    def test_01_registracia(self):
        for meno, druh in (("tasks_open", "read"), ("create_task_manual", "write"), ("update_task", "write"), ("set_task_status", "write")):
            self.assertIn(meno, orch.ALLOWED_ACTIONS); self.assertEqual(orch.ALLOWED_ACTIONS[meno]["kind"], druh)
            self.assertIn(meno, [x["name"] for x in v6.registry()])
            self.assertIn(meno, v6.TOOL_CATALOG_ADDENDUM)
        self.assertFalse(any(orch.ALLOWED_ACTIONS[m]["destructive"] for m in actions_ulohy.ACTIONS if orch.ALLOWED_ACTIONS[m]["kind"] == "write"))

    def test_02_citanie_podla_predpony_a_terminu(self):
        r = self._citaj()
        self.assertEqual(r["pocet"], 5)                                      # všetky otvorené úlohy používateľa 1, hotová ani cudzia nie
        self.assertEqual([u["id"] for u in r["ulohy"]], [self.t[k] for k in ("stara", "ina", "dnes", "neskor", "bez")])   # podľa termínu, bez termínu na konci
        self.assertEqual(sorted(r["ulohy"][0]), ["created_at", "due", "id", "notes", "source", "title"])
        r = self._citaj(prefix=AUTO)
        self.assertEqual([u["id"] for u in r["ulohy"]], [self.t[k] for k in ("stara", "dnes", "neskor", "bez")])
        r = self._citaj(prefix=AUTO, due_do="2026-11-23")
        self.assertEqual([u["id"] for u in r["ulohy"]], [self.t["stara"], self.t["dnes"]])    # do termínu vrátane; bez termínu sa vynechá
        self.assertEqual(self._citaj(prefix=AUTO, due_do="2026-11-19")["ulohy"], [])
        self.assertEqual(self._citaj(prefix=AUTO + " [projekt]")["pocet"], 1)
        self.assertEqual(self._citaj(prefix="🤖 ai-auto")["pocet"], 0)        # predpona presne
        r = self._citaj(limit=2)
        self.assertEqual((r["pocet"], len(r["ulohy"])), (5, 2))
        self.assertEqual([u["id"] for u in self._citaj(uid=H)["ulohy"]], [self.t["cudzia"]])   # každý len svoje
        for zle in ({"due_do": "23. 11. 2026"}, {"due_do": "2026-13-40"}, {"limit": 0}, {"nezname": 1}):
            self.assertFalse(v6.run_action(self.conn, U, "tasks_open", zle, actor="claude")["ok"], zle)

    def test_03_vytvorenie_cez_navrh_a_potvrdenie(self):
        p = v6.run_action(self.conn, U, "create_task_manual", {"title": AUTO + ": nová", "due": "2026-11-30", "notes": "poznámka"}, actor="claude")
        self.conn.commit()
        self.assertEqual((p["ok"], p["kind"], p["proposal"]["label"]), (True, "write", "Vytvoriť úlohu: " + AUTO + ": nová"))
        self.assertEqual(self._citaj(prefix=AUTO + ": nová")["pocet"], 0)    # návrh ešte nič nezapísal
        res = orch.confirm_action(U, p["proposal"]["token"], actor="claude")
        self.assertTrue(res["ok"], res)
        tid = res["result"]["task_id"]
        self.assertEqual(tuple(self._uloha(tid)), (AUTO + ": nová", "2026-11-30", "poznámka", "open", "manual", U))
        self.assertEqual(self._audit("task_create"), [("claude", tid, 1, "due=2026-11-30 nazov=" + AUTO + ": nová")])
        self.assertFalse(orch.confirm_action(U, p["proposal"]["token"], actor="claude")["ok"])   # návrh sa dá potvrdiť raz
        bez = self._vykonaj("create_task_manual", {"title": "bez termínu"})
        self.assertIsNone(self._uloha(bez["result"]["task_id"])["due"])
        for zle in ({"title": "  "}, {}, {"title": "x", "due": "zajtra"}, {"title": "x" * 201}, {"title": "x", "rowid": 1}):
            self.assertFalse(self._vykonaj("create_task_manual", zle)["ok"], zle)

    def test_04_uprava(self):
        tid = self.t["dnes"]
        res = self._vykonaj("update_task", {"task_id": tid, "due": "2026-11-25"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(tuple(self._uloha(tid))[:3], (AUTO + ": overiť zálohu", "2026-11-25", None))   # ostatné polia bez zmeny
        self.assertTrue(self._vykonaj("update_task", {"task_id": tid, "title": "Nový názov", "notes": "n", "due": ""})["ok"])
        self.assertEqual(tuple(self._uloha(tid))[:3], ("Nový názov", None, "n"))             # prázdny termín = bez termínu
        self.assertEqual([a[3] for a in self._audit("task_update")], ["polia=due", "polia=title,due,notes"])
        for zle, chyba in (({"task_id": tid}, "nič na úpravu"), ({"task_id": tid, "title": " "}, "prázdny názov"), ({"task_id": tid, "due": "2026-02-30"}, "platný dátum"),
                           ({"task_id": self.t["cudzia"], "title": "x"}, "úloha nenájdená"), ({"task_id": "neexistuje", "title": "x"}, "úloha nenájdená"),
                           ({"title": "x"}, "task_id")):
            r = self._vykonaj("update_task", zle)
            self.assertFalse(r["ok"]); self.assertIn(chyba, r["error"])
        self.assertEqual(self._uloha(self.t["cudzia"])["title"], AUTO + ": úloha Helky")

    def test_05_stav(self):
        tid = self.t["stara"]
        p = v6.run_action(self.conn, U, "set_task_status", {"task_id": tid, "status": "done"}, actor="claude-auto"); self.conn.commit()
        self.assertEqual(p["proposal"]["label"], "Úloha → hotová: " + AUTO + " [projekt]: skontrolovať feed")
        self.assertEqual(self._uloha(tid)["status"], "open")
        self.assertTrue(orch.confirm_action(U, p["proposal"]["token"], actor="claude-auto")["ok"])
        self.assertEqual(self._uloha(tid)["status"], "done")
        self.assertNotIn(tid, [u["id"] for u in self._citaj(prefix=AUTO)["ulohy"]])
        self.assertTrue(self._vykonaj("set_task_status", {"task_id": tid, "status": "open"})["ok"])
        self.assertEqual(self._uloha(tid)["status"], "open")
        self.assertEqual(self._audit("task_status"), [("claude-auto", tid, 1, "status=done"), ("claude", tid, 1, "status=open")])
        for zle, chyba in (({"task_id": tid, "status": "zrusena"}, "status musí byť"), ({"task_id": self.t["cudzia"], "status": "done"}, "úloha nenájdená"),
                           ({"task_id": tid}, "status")):
            r = self._vykonaj("set_task_status", zle)
            self.assertFalse(r["ok"]); self.assertIn(chyba, r["error"])
        self.assertEqual(self._uloha(self.t["cudzia"])["status"], "open")
        p = v6.run_action(self.conn, U, "set_task_status", {"task_id": tid, "status": "done"}, actor="claude"); self.conn.commit()
        self.assertFalse(orch.confirm_action(H, p["proposal"]["token"], actor="claude")["ok"])    # cudzí návrh sa potvrdiť nedá

    def test_06_skript_centraly_bez_priameho_pristupu(self):
        env = {k: v for k, v in os.environ.items() if k != "V6_ACTOR"}
        env.update(V6_DB_PATH=self.db_path, OFFICE_AI_NOTIFY="0")

        def skript(*prikaz):
            von = subprocess.run([sys.executable, SKRIPT, *prikaz], capture_output=True, text=True, timeout=60, env=env, cwd=helpers.BASE_DIR)
            return von.returncode, json.loads(von.stdout)
        kod, r = skript("act", "tasks_open", json.dumps({"prefix": AUTO, "due_do": "2026-11-23"}))
        self.assertEqual(kod, 0); self.assertEqual([u["id"] for u in r["result"]["ulohy"]], [self.t["stara"], self.t["dnes"]])
        kod, r = skript("act", "set_task_status", json.dumps({"task_id": self.t["stara"], "status": "done"}))
        self.assertEqual(kod, 0)
        kod, r = skript("confirm", r["proposal"]["token"])
        self.assertEqual((kod, r["ok"]), (0, True)); self.assertEqual(self._uloha(self.t["stara"])["status"], "done")
        kod, r = skript("--actor", "claude-auto", "act", "create_task_manual", json.dumps({"title": AUTO + ": kontrola o 7 dní", "due": "2026-11-30"}))
        kod, r = skript("--actor", "claude-auto", "confirm", r["proposal"]["token"])
        self.assertTrue(r["ok"]); self.assertEqual(self._uloha(r["result"]["task_id"])["due"], "2026-11-30")
        kod, r = skript("actions")
        self.assertEqual({r[m]["kind"] for m in ("create_task_manual", "update_task", "set_task_status")}, {"write"}); self.assertEqual(r["tasks_open"]["kind"], "read")


if __name__ == "__main__":
    unittest.main()
