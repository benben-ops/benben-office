"""T19 — F5a celá skupina klikom + F5c automatika skupín (5. 11. 2026, plán plans/plan-skupiny-automatika-v1 §3–§6, §7 prvá možnosť).
Dočasná DB (tests/_tmp/t19.db), fake IMAP, žiadna sieť mimo 127.0.0.1:0 (T19.9 in-process server), žiadny AI engine, OFFICE_AI_NOTIFY=0.
T19.1 schéma (hook db_schema_v6.ensure), set/get/validate (enum, purge/odoslanie nikdy, policy bez verdiktu, action2 ≠ action), enabled_at pri off→on,
      cudzia skupina → None, audit group_automation_set.
T19.2 F5a process_group: scope unread → bulk_log + audit bulk_mark_read + audit group_process „group n=… action=…"; Späť cez audit_revert;
      done synchrónne; case/policy per odosielateľ; 403 cudzia, 404 neexistuje, 400 purge/zlý scope/prázdny stav/bez confirm (routa).
T19.3 preview nič nezapíše; mode off → nič; mode preview → len záznam behu (žiadny bulk_log, decisions, IMAP).
T19.4 mode on, scope new: len maily po enabled_at; actor group-auto, audit „group= run=", marker decisions group_auto; 2. beh = 0 (idempotentné);
      autoproc.propose_new nevytvorí návrh pre pokryté maily; scope all → aj existujúce.
T19.5 výnimky samostatne: starred, príloha, verdikt do/wait (vypnuteľné), otvorená akcia prípadu, ručne neprečítané, kľúčové slovo,
      policy watch (vypnuteľné), policy case (VŽDY).
T19.6 strop 500/beh (520 → 500 + 20 v ďalšom behu) a denný limit (10 → 10 dnes, 0 druhýkrát, ďalší deň znova).
T19.7 mail v 2 skupinách s automatikou → najmiernejšia akcia (prečítané), kôš preskočený ako conflict.
T19.8 druhá akcia po N dňoch: prečítané hneď, archív po 3 d (mladší čaká), reakcia usera po zapnutí = výnimka.
T19.9 globálny vypínač; routes (stub) GET/POST automation, preview, runs, cudzie 403; in-process server 127.0.0.1:0: bez cookie 401, /groups_auto.js 200.
T19.10 node --check ui/groups_auto.js, groups.js, app.js; GroupsAuto.row/card/todayBtn nad stubom (DOM-less).
"""
import http.client
import json
import os
import shutil
import subprocess
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402
from src.store import db  # noqa: E402
from src.modules import actions_bulk, audit_revert, auth, autoproc, groups, groups_auto, groups_process, policy  # noqa: E402
from src.api import routes_group_auto, routes_groups  # noqa: E402
from tests.i18n_obrazovka_node import s_vrstvou  # noqa: E402 – jazyková vrstva (22. 11. 2026, krok 2c): prevedené súbory obrazovky volajú Tx() a I18N

ACC = "acc-test"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = 86400


class _H:
    def __init__(self, uid, path="/"):
        self._u, self.out, self.path = {"id": uid, "name": "t", "email": "t@x", "role": "user"}, None, path

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, json.loads(body) if body else None)


class T19GroupAuto(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t19")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)
        helpers.seed_account(self.conn, "acc-other", user_id=2, email="other@example.test")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'd@x.test', '', 'user')")
        self.conn.commit()
        actions_bulk.SYNC_FOR_TESTS = True
        self.T0 = int(time.time()) - 10 * DAY        # „zapnutie" v minulosti; nové maily = po T0
        self.uid = 1000
        self.flags = {}

    def tearDown(self):
        actions_bulk.SYNC_FOR_TESTS = False
        self.conn.close()

    # ── pomocné ──
    def _mail(self, from_addr, subject, ts, unread=True, user_id=1, acc=ACC, **cols):
        self.uid += 1
        rid = helpers.seed_mail(self.conn, acc, self.uid, user_id=user_id, flags="" if unread else "\\Seen", from_addr=from_addr, subject=subject, ts=ts)
        self.flags[self.uid] = set() if unread else {"\\Seen"}
        if cols:
            self.conn.execute("UPDATE emails SET " + ", ".join(f"{k}=?" for k in cols) + " WHERE rowid=?", (*cols.values(), rid))
            self.conn.commit()
        return rid

    def _group(self, name, senders, user_id=1, **kw):
        g = groups.create(self.conn, user_id, name, {"senders": senders}, source="user", **kw)
        self.conn.commit()
        return g

    def _fake(self, **kw):
        return helpers.FakeIMAP(flags=self.flags, **kw)

    def _set(self, gid, now=None, **fields):
        a = groups_auto.set_automation(self.conn, 1, gid, fields, now=now or self.T0)
        self.conn.commit()
        return a

    def _row(self, rid):
        return helpers.mail_row(self.conn, rid)

    def _runs(self, gid=None):
        q = "SELECT * FROM group_automation_runs" + (" WHERE group_id=?" if gid else "") + " ORDER BY id"
        return self.conn.execute(q, (gid,) if gid else ()).fetchall()

    def _snapshot(self):
        c = self.conn
        return (c.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], c.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0],
                c.execute("SELECT COUNT(*) FROM bulk_log").fetchone()[0] if c.execute("SELECT 1 FROM sqlite_master WHERE name='bulk_log'").fetchone() else 0,
                c.execute("SELECT COUNT(*) FROM group_automation_runs").fetchone()[0],
                tuple(c.execute("SELECT rowid, unread, folder, starred FROM emails ORDER BY rowid").fetchall()))

    # ── T19.1 ──
    def test_t19_1_schema_set_get_validate(self):
        c = self.conn
        self.assertTrue(c.execute("SELECT 1 FROM sqlite_master WHERE name='group_automations'").fetchone())
        self.assertTrue(c.execute("SELECT 1 FROM sqlite_master WHERE name='group_automation_runs'").fetchone())
        g = self._group("Banka", ["b-mail@banka.test"])
        self.assertIsNone(groups_auto.get(c, 1, g["id"]))
        d = groups_auto.defaults(g["id"], 1)
        self.assertEqual((d["mode"], d["scope"], d["action"], d["daily_limit"], d["exceptions"]["verdict_do_wait"]), ("off", "new", "mark_read", 200, 1))
        for bad in ({"action": "purge"}, {"action": "send"}, {"action": "mark_unread"}, {"mode": "auto"}, {"scope": "x"},
                    {"action": "policy"}, {"action": "policy", "policy_verdict": "case"}, {"action": "archive", "action2": "archive"},
                    {"action2": "purge"}, {"daily_limit": "x"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                groups_auto.validate(bad)
        a = self._set(g["id"], mode="off", action="mark_read", exceptions={"verdict_do_wait": 0, "keywords": "Reklamácia, error,, error"})
        self.assertEqual((a["mode"], a["enabled_at"], a["exceptions"]["verdict_do_wait"], a["exceptions"]["keywords"]), ("off", 0, 0, ["reklamácia", "error"]))
        a = self._set(g["id"], mode="preview", scope="all", action="mark_read", action2="archive", action2_after_days=3, daily_limit=50)
        self.assertEqual((a["mode"], a["enabled_at"], a["scope"], a["action2"], a["action2_after_days"], a["daily_limit"]), ("preview", self.T0, "all", "archive", 3, 50))
        a2 = self._set(g["id"], now=self.T0 + 500, mode="on")
        self.assertEqual((a2["mode"], a2["enabled_at"], a2["id"]), ("on", self.T0, a["id"]))                  # enabled_at ostáva (preview → on)
        a3 = self._set(g["id"], now=self.T0 + 900, mode="on", reset_since=1)
        self.assertEqual(a3["enabled_at"], self.T0 + 900)
        a4 = self._set(g["id"], now=self.T0 + 1000, mode="off"); a5 = self._set(g["id"], now=self.T0 + 2000, mode="on")
        self.assertEqual((a4["enabled_at"], a5["enabled_at"]), (self.T0 + 900, self.T0 + 2000))                 # off → on = nový čas
        p = self._set(g["id"], mode="on", action="policy", policy_verdict="noise")
        self.assertEqual(p["params"], {"policy_verdict": "noise"})
        self.assertIsNone(groups_auto.set_automation(c, 2, g["id"], {"mode": "on"}))                            # cudzia skupina
        self.assertIsNone(groups_auto.set_automation(c, 1, "neexistuje", {"mode": "on"}))
        self.assertEqual(len(groups_auto.list_all(c, 1)), 1); self.assertEqual(groups_auto.list_all(c, 2), [])
        self.assertEqual(len(groups_auto.list_all(c, 1, modes=("on",))), 1)
        rows = helpers.audit_rows(c, action="group_automation_set")
        self.assertGreaterEqual(len(rows), 7); self.assertIn("mode=on", rows[-1]["detail"]); self.assertIn("action=policy", rows[-1]["detail"])
        self.assertTrue(groups_auto.enabled(c, 1))
        db.set_settings(c, {groups_auto.SETTING_ENABLED: "0"}, 1); self.assertFalse(groups_auto.enabled(c, 1))

    # ── T19.2 ──
    def test_t19_2_process_group(self):
        c = self.conn
        g = self._group("Cron", ["cron@server.test"])
        r1 = self._mail("cron@server.test", "Cron 1", self.T0 - 100); r2 = self._mail("cron@server.test", "Cron 2", self.T0 - 90)
        r3 = self._mail("cron@server.test", "Cron 3", self.T0 - 80); r4 = self._mail("cron@server.test", "Cron 4", self.T0 - 70, unread=False)
        self._mail("x@y.test", "Cudzi", self.T0, user_id=2, acc="acc-other")
        with helpers.patched_imap(self._fake()):
            res = groups_process.process_group(1, g["id"], "mark_read", "unread")
        self.assertTrue(res["ok"]); self.assertEqual((res["n"], res["group_id"], res["scope"]), (3, g["id"], "unread"))
        b = actions_bulk.get(c, 1, res["bulk_id"])
        self.assertEqual((b["status"], sorted(b["applied"]), b["actor"], b["action"]), ("done", sorted([r1, r2, r3]), "ui", "mark_read"))
        self.assertTrue(all(not self._row(r)["unread"] for r in (r1, r2, r3)))
        gp = helpers.audit_rows(c, action="group_process")
        self.assertEqual(len(gp), 1); self.assertEqual(gp[0]["target"], g["id"]); self.assertIn("group n=3 action=mark_read scope=unread", gp[0]["detail"])
        self.assertIn("bulk n=3/3", helpers.audit_rows(c, action="bulk_mark_read")[-1]["detail"])
        # Späť / Audit vrátiť = inverzia s undo_of
        with helpers.patched_imap(self._fake()):
            u = audit_revert.revert(1, res["audit_id"])
        self.assertTrue(u["ok"]); self.assertEqual(u["action"], "mark_unread")
        self.assertTrue(all(self._row(r)["unread"] for r in (r1, r2, r3)))
        self.assertIn(f"undo_of={res['audit_id']}", helpers.audit_rows(c, action="bulk_mark_unread")[-1]["detail"])
        # done synchrónne (DB-only) nad všetkými stavmi; „read" scope = len prečítané
        res = groups_process.process_group(1, g["id"], "done", "all")
        self.assertTrue(res["ok"] and res["done"]); self.assertEqual(sorted(res["applied"]), sorted([r1, r2, r3, r4]))
        res = groups_process.process_group(1, g["id"], "flag", "read")
        self.assertEqual(res["n"], 1)   # fake IMAP nepatchnutý → zlyhá na spojení, ale výber id je správny (len r4 prečítaný)
        # chyby
        self.assertEqual(groups_process.process_group(2, g["id"], "mark_read", "all")["code"], 403)
        self.assertEqual(groups_process.process_group(1, "nic", "mark_read", "all")["code"], 404)
        self.assertEqual(groups_process.process_group(1, g["id"], "purge", "all")["code"], 400)
        self.assertEqual(groups_process.process_group(1, g["id"], "mark_read", "zle")["code"], 400)
        self.assertEqual(groups_process.process_group(1, g["id"], "mark_read", "open")["code"], 400)     # 0 otvorených
        self.assertEqual(groups_process.process_group(1, g["id"], "policy", "all")["code"], 400)         # bez verdiktu
        # case / policy per odosielateľ
        res = groups_process.process_group(1, g["id"], "case", "all")
        self.assertTrue(res["ok"]); self.assertEqual(res["affected"], 4)
        self.assertEqual(c.execute("SELECT watched FROM cases WHERE user_id=1 AND id='server.test'").fetchone()[0], 1)
        res = groups_process.process_group(1, g["id"], "policy", "all", policy_verdict="noise")
        self.assertTrue(res["ok"]); self.assertEqual(policy.resolve(c, 1, "cron@server.test", "server.test")[0], "noise")
        self.assertEqual(len(helpers.audit_rows(c, action="group_process")), 5)    # mark_read, done, flag, case, policy
        # routa: bez confirm 400, s confirm 200, cudzí 403, neznáma cesta → False
        h = _H(1); routes_group_auto.handle_post(h, f"/api/groups/{g['id']}/process", {"action": "done", "scope": "all"}); self.assertEqual(h.out[0], 400)
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{g['id']}/process", {"action": "undone", "scope": "all", "confirm": True})
        self.assertEqual(h.out[0], 400, h.out)                                                         # undone nie je akcia lišty skupiny
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{g['id']}/process", {"action": "done", "scope": "all", "confirm": True})
        self.assertEqual(h.out[0], 200, h.out); self.assertEqual(h.out[1].get("affected"), 4, h.out)
        h = _H(2); routes_groups.handle_post(h, f"/api/groups/{g['id']}/process", {"action": "done", "scope": "all", "confirm": True}); self.assertEqual(h.out[0], 403)
        self.assertFalse(routes_group_auto.handle_post(_H(1), "/api/groups", {}))
        self.assertFalse(routes_group_auto.handle_get(_H(1), "/api/groups"))

    # ── T19.3 ──
    def test_t19_3_preview_off_preview_mode(self):
        c = self.conn
        g = self._group("Banka", ["b-mail@banka.test"])
        for i in range(6):
            self._mail("b-mail@banka.test", f"Debet {i}", self.T0 + 100 + i, unread=(i < 4))
        before = self._snapshot()
        pv = groups_auto.preview(c, 1, g["id"], {"mode": "on", "scope": "all", "action": "mark_read"})
        self.assertEqual((pv["matched"], pv["would_apply"], pv["would_apply2"], pv["skipped"].get("already"), len(pv["samples"])), (6, 4, 0, 2, 4))
        self.assertNotIn("body", pv["samples"][0]); self.assertEqual(pv["samples"][0]["action"], "mark_read")
        self.assertIsNone(groups_auto.preview(c, 2, g["id"], {}))
        with self.assertRaises(ValueError):
            groups_auto.preview(c, 1, g["id"], {"action": "purge"})
        self.assertEqual(self._snapshot(), before)                                                     # náhľad nič nezapísal
        # mode off → nič (ani záznam behu)
        self._set(g["id"], mode="off", scope="all", action="mark_read")
        self.assertEqual(groups_auto.run_all(user_id=1, now=self.T0 + 1000), {1: []})
        self.assertEqual(self._runs(), [])
        # mode preview → len záznam behu, žiadny IMAP / bulk_log / decisions
        self._set(g["id"], mode="preview", scope="all", action="mark_read")
        b2 = self._snapshot()
        with helpers.patched_imap(self._fake(fail_all=True)):
            res = groups_auto.run_all(user_id=1, now=self.T0 + 1000)
        self.assertEqual((len(res[1]), res[1][0]["mode"], res[1][0]["would"], res[1][0]["applied"]), (1, "preview", 4, 0))
        runs = self._runs(); self.assertEqual((len(runs), runs[0]["mode"], runs[0]["matched"], runs[0]["applied"]), (1, "preview", 6, 0))
        after = self._snapshot()
        self.assertEqual((after[0], after[2], after[4]), (b2[0], b2[2], b2[4]))                       # decisions, bulk_log, maily nezmenené
        self.assertEqual(after[3], b2[3] + 1)
        self.assertTrue(all("\\Seen" not in self.flags[u] for u in list(self.flags)[:4]))

    # ── T19.4 ──
    def test_t19_4_mode_on_scope_new_idempotent_autoproc(self):
        c = self.conn
        g = self._group("Banka", ["b-mail@banka.test"])
        old = [self._mail("b-mail@banka.test", f"Starý {i}", self.T0 - 1000 - i) for i in range(2)]
        a = self._set(g["id"], mode="on", scope="new", action="mark_read")
        new = [self._mail("b-mail@banka.test", f"Nový {i}", self.T0 + 10 + i) for i in range(3)]
        other = self._mail("iny@firma.test", "Mimo skupiny", self.T0 + 50)
        with helpers.patched_imap(self._fake()):
            res = groups_auto.run_all(user_id=1, now=self.T0 + 100)
        r = res[1][0]
        self.assertEqual((r["mode"], r["applied"], r["failed"], r["skipped"].get("older_than_enabled")), ("on", 3, 0, 2))
        self.assertTrue(all(not self._row(x)["unread"] for x in new)); self.assertTrue(all(self._row(x)["unread"] for x in old))
        b = actions_bulk.get(c, 1, r["bulk_ids"][0])
        self.assertEqual((b["actor"], b["status"], sorted(b["applied"])), ("group-auto", "done", sorted(new)))
        au = helpers.audit_rows(c, action="bulk_mark_read")[-1]
        self.assertEqual(au["actor"], "group-auto"); self.assertIn(f"group={g['id']}", au["detail"]); self.assertIn(f"run={r['run_id']}", au["detail"]); self.assertIn("bulk n=3/3", au["detail"])
        runs = self._runs(); self.assertEqual((len(runs), runs[0]["applied"], runs[0]["bulk_log_id"], runs[0]["audit_id"]), (1, 3, b["id"], au["id"]))
        markers = c.execute("SELECT email_id, payload FROM decisions WHERE type='group_auto'").fetchall()
        self.assertEqual(len(markers), 3)
        pl = json.loads(markers[0]["payload"]); self.assertEqual((pl["source"], pl["action"], pl["run"]), (f"group_auto:{a['id']}", "mark_read", r["run_id"])); self.assertEqual(len(pl["own"]), 1)
        # 2. beh = nič (žiadny nový záznam behu)
        with helpers.patched_imap(self._fake()):
            res2 = groups_auto.run_all(user_id=1, now=self.T0 + 200)
        self.assertEqual(res2, {1: []}); self.assertEqual(len(self._runs()), 1)
        # autoproc: pokryté maily bez návrhu, mail mimo skupiny s návrhom
        newer = self._mail("b-mail@banka.test", "Nový 9", self.T0 + 300)
        self.assertEqual(groups_auto.covered_ids(c, 1), {self._row(newer)["id"]} | {self._row(x)["id"] for x in new})
        n = autoproc.propose_new(c, 1)
        props = {r["email_id"] for r in c.execute("SELECT email_id FROM mail_proposals WHERE user_id=1")}
        self.assertNotIn(self._row(newer)["id"], props); self.assertIn(self._row(other)["id"], props); self.assertIn(self._row(old[0])["id"], props)
        self.assertGreaterEqual(n, 2)
        # scope all → aj existujúce (2 staré)
        self._set(g["id"], mode="on", scope="all", action="mark_read")
        with helpers.patched_imap(self._fake()):
            res3 = groups_auto.run_all(user_id=1, now=self.T0 + 400)
        self.assertEqual(res3[1][0]["applied"], 3)                                                      # 2 staré + Nový 9
        self.assertTrue(all(not self._row(x)["unread"] for x in old))
        # cudzí user bez automatiky → nič; run_all(user_id=None) prejde všetkých
        self.assertEqual(groups_auto.run_all(now=self.T0 + 500), {1: [], 2: []})

    # ── T19.5 ──
    def test_t19_5_exceptions(self):
        c = self.conn
        g = self._group("Rôzne", ["a@d.test", "casey@d.test", "watchy@d.test"])
        policy.set_policy(c, 1, "email:casey@d.test", "case"); policy.set_policy(c, 1, "email:watchy@d.test", "watch"); c.commit()
        ts = self.T0 + 100
        m_ok = self._mail("a@d.test", "Normál", ts)
        m_star = self._mail("a@d.test", "Hviezda", ts, starred=1)
        m_att = self._mail("a@d.test", "Príloha", ts, has_attachment=1)
        m_do = self._mail("a@d.test", "Treba", ts, ai_kind="do", ai_category="act")
        m_wait = self._mail("a@d.test", "Čaká", ts, ai_kind="wait")
        m_case = self._mail("a@d.test", "Akcia prípadu", ts)
        c.execute("INSERT INTO case_actions(user_id, case_id, email_id, kind, proposed_at, status) VALUES (1, 'd.test', ?, 'reply', '', 'pending')", (self._row(m_case)["id"],))
        m_man = self._mail("a@d.test", "Ručne neprečítané", ts)
        for t in ("mark_read", "mark_unread"):
            c.execute("INSERT INTO decisions(id, user_id, email_id, type, state, recorded_at, executed_at) VALUES (?, 1, ?, ?, 'executed', ?, ?)",
                      (t + "-x", self._row(m_man)["id"], t, "2026-11-05T0%d:00:00" % (1 if t == "mark_read" else 2), ""))
        m_kw = self._mail("a@d.test", "Reklamácia batérie", ts)
        m_pc = self._mail("casey@d.test", "Od prípadu", ts)
        m_pw = self._mail("watchy@d.test", "Od sledovaného", ts)
        c.commit()
        self._set(g["id"], mode="on", scope="new", action="mark_read", exceptions={"keywords": ["reklamác"]})
        pv = groups_auto.preview(c, 1, g["id"], {})
        self.assertEqual((pv["matched"], pv["would_apply"]), (10, 1))
        self.assertEqual({k: v for k, v in pv["skipped"].items()},
                         {"starred": 1, "attachment": 1, "verdict_do_wait": 2, "open_case_action": 1, "unread_manual": 1, "keyword": 1, "policy_case": 1, "policy_watch": 1})
        self.assertEqual(pv["samples"][0]["rowid"], str(m_ok))
        # vypnutie výnimiek (policy case ostáva brzdou vždy)
        off = {"starred": 0, "attachment": 0, "verdict_do_wait": 0, "open_case_action": 0, "unread_manual": 0, "policy_watch": 0, "keywords": []}
        pv2 = groups_auto.preview(c, 1, g["id"], {"exceptions": off})
        self.assertEqual((pv2["would_apply"], pv2["skipped"]), (9, {"policy_case": 1}))
        # hotový „wait" už nie je výnimka; samostatné vypnutie len do/wait
        pv3 = groups_auto.preview(c, 1, g["id"], {"exceptions": {"verdict_do_wait": 0, "keywords": ["reklamác"]}})   # exceptions = celý objekt (ako UI)
        self.assertEqual(pv3["would_apply"], 3)
        from src.modules import actions_done
        actions_done.set_done(m_wait, 1)
        pv4 = groups_auto.preview(c, 1, g["id"], {})
        self.assertEqual((pv4["would_apply"], pv4["skipped"]["verdict_do_wait"]), (2, 1))
        # ostrý beh s výnimkami: len Normál + hotový Čaká
        with helpers.patched_imap(self._fake()):
            res = groups_auto.run_all(user_id=1, now=self.T0 + 200)
        self.assertEqual(res[1][0]["applied"], 2)
        self.assertTrue(self._row(m_star)["unread"] and self._row(m_pc)["unread"] and self._row(m_pw)["unread"] and self._row(m_kw)["unread"])
        self.assertFalse(self._row(m_ok)["unread"])
        # policy watch vypnuté per skupina → sledovaný odosielateľ sa spracuje; case nikdy
        self._set(g["id"], mode="on", scope="new", action="mark_read", exceptions=dict(off, keywords=["reklamác"]))
        with helpers.patched_imap(self._fake()):
            res = groups_auto.run_all(user_id=1, now=self.T0 + 300)
        self.assertEqual(res[1][0]["applied"], 6)
        self.assertFalse(self._row(m_pw)["unread"]); self.assertTrue(self._row(m_pc)["unread"] and self._row(m_kw)["unread"])
        self.assertEqual(res[1][0]["skipped"], {"policy_case": 1, "keyword": 1, "done_before": 2})

    # ── T19.6 ──
    def test_t19_6_caps(self):
        c = self.conn
        g = self._group("Veľká", ["big@d.test"])
        rows = [self._mail("big@d.test", f"Big {i}", self.T0 + 1 + i) for i in range(520)]
        self._set(g["id"], mode="on", scope="new", action="mark_read", daily_limit=5000)
        pv = groups_auto.preview(c, 1, g["id"], {})
        self.assertEqual((pv["would_apply"], pv["skipped"]["cap_run"], pv["cap"]), (500, 20, 500))
        with helpers.patched_imap(self._fake()):
            r1 = groups_auto.run_all(user_id=1, now=self.T0 + 1000)[1][0]
            r2 = groups_auto.run_all(user_id=1, now=self.T0 + 1100)[1][0]
            r3 = groups_auto.run_all(user_id=1, now=self.T0 + 1200)
        self.assertEqual((r1["applied"], r1["skipped"]["cap_run"], r2["applied"], r3), (500, 20, 20, {1: []}))
        self.assertTrue(all(not self._row(x)["unread"] for x in rows))
        # denný limit 10 na inej skupine (ten istý deň 2× → 10 + 0; ďalší deň → zvyšok)
        g2 = self._group("Malá", ["small@d.test"])
        for i in range(15):
            self._mail("small@d.test", f"Small {i}", self.T0 + 1 + i)
        self._set(g2["id"], mode="on", scope="new", action="mark_read", daily_limit=10)
        day = groups_auto._day0(self.T0 + 2000) + 3600
        pv = groups_auto.preview(c, 1, g2["id"], {}, now=day)
        self.assertEqual((pv["would_apply"], pv["skipped"]["cap_daily"], pv["cap_daily"]), (10, 5, 10))
        with helpers.patched_imap(self._fake()):
            ra = groups_auto.run_all(user_id=1, now=day)[1]
            rb = groups_auto.run_all(user_id=1, now=day + 60)[1]
            rc = groups_auto.run_all(user_id=1, now=day + DAY)[1]
        self.assertEqual(([x["applied"] for x in ra], rb, [x["applied"] for x in rc]), ([10], [], [5]))

    # ── T19.7 ──
    def test_t19_7_conflict_gentlest(self):
        c = self.conn
        gx = self._group("Kôš", ["dup@d.test"]); gy = self._group("Prečítať", ["dup@d.test"])
        m = self._mail("dup@d.test", "Dvakrát", self.T0 + 100)
        self._set(gx["id"], mode="on", scope="new", action="delete"); self._set(gy["id"], mode="on", scope="new", action="mark_read")
        pvx = groups_auto.preview(c, 1, gx["id"], {}); pvy = groups_auto.preview(c, 1, gy["id"], {})
        self.assertEqual((pvx["would_apply"], pvx["skipped"].get("conflict"), pvy["would_apply"]), (0, 1, 1))
        with helpers.patched_imap(self._fake()):
            res = groups_auto.run_all(user_id=1, now=self.T0 + 200)[1]
        by = {r["group_id"]: r for r in res}
        self.assertEqual((by[gy["id"]]["applied"], gx["id"] in by), (1, False))                       # kôš: nič na spracovanie → bez behu
        row = self._row(m); self.assertEqual((row["unread"], row["folder"]), (0, "INBOX"))
        self.assertTrue(all(len(r) for r in helpers.audit_rows(c, action="bulk_mark_read")))
        self.assertEqual(helpers.audit_rows(c, action="bulk_delete"), [])

    # ── T19.8 ──
    def test_t19_8_action2_after_days(self):
        c = self.conn
        g = self._group("Banka", ["b-mail@banka.test"])
        old = self._mail("b-mail@banka.test", "Starý 5 d", self.T0 - 5 * DAY)
        young = self._mail("b-mail@banka.test", "Mladý 1 d", self.T0 - 1 * DAY)
        touched = self._mail("b-mail@banka.test", "Dotknutý", self.T0 - 6 * DAY, unread=False)
        self._set(g["id"], mode="on", scope="all", action="mark_read", action2="archive", action2_after_days=3)
        c.execute("INSERT INTO decisions(id, user_id, email_id, type, state, recorded_at, executed_at) VALUES ('r1', 1, ?, 'reply', 'executed', ?, ?)",
                  (self._row(touched)["id"], groups_auto._utc_iso(self.T0 + 5), ""))
        c.commit()
        pv = groups_auto.preview(c, 1, g["id"], {}, now=self.T0 + 100)
        self.assertEqual((pv["would_apply"], pv["would_apply2"], pv["skipped"]), (2, 0, {"user_reacted": 1}))   # jeden dôvod per mail
        with helpers.patched_imap(self._fake()):
            r1 = groups_auto.run_all(user_id=1, now=self.T0 + 100)[1][0]                                 # prečítané hneď
            r2 = groups_auto.run_all(user_id=1, now=self.T0 + 200)[1][0]                                 # archív po odklade (starý už ≥ 3 d)
            r3 = groups_auto.run_all(user_id=1, now=self.T0 + 300)
        self.assertEqual((r1["applied"], r2["applied"], r3), (2, 1, {1: []}))
        self.assertEqual(r2["skipped"].get("action2_wait"), 1); self.assertEqual(r2["skipped"].get("user_reacted"), 1)
        self.assertEqual((self._row(old)["folder"], self._row(young)["folder"], self._row(touched)["folder"]), ("archived", "INBOX", "INBOX"))
        self.assertEqual(helpers.audit_rows(c, action="bulk_archive")[-1]["actor"], "group-auto")
        # mladý po 3 dňoch → archív; reakcia usera (mark_unread) na starý už archivovaný nič nemení; 2× beh idempotentné
        with helpers.patched_imap(self._fake()):
            r4 = groups_auto.run_all(user_id=1, now=self.T0 + 3 * DAY)[1][0]
            r5 = groups_auto.run_all(user_id=1, now=self.T0 + 3 * DAY + 10)
        self.assertEqual((r4["applied"], r5), (1, {1: []})); self.assertEqual(self._row(young)["folder"], "archived")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM decisions WHERE type='group_auto'").fetchone()[0], 4)

    # ── T19.9 ──
    def test_t19_9_global_switch_routes_http(self):
        c = self.conn
        g = self._group("Banka", ["b-mail@banka.test"])
        m = self._mail("b-mail@banka.test", "Nový", self.T0 + 100)
        self._set(g["id"], mode="on", scope="new", action="mark_read")
        db.set_settings(c, {groups_auto.SETTING_ENABLED: "0"}, 1)
        self.assertEqual((groups_auto.run_user(1, now=self.T0 + 200), groups_auto.covered_ids(c, 1)), ([], set()))
        self.assertEqual(self._runs(), []); self.assertTrue(self._row(m)["unread"])
        self.assertFalse(groups_auto.preview(c, 1, g["id"], {})["enabled_global"])
        db.set_settings(c, {groups_auto.SETTING_ENABLED: "1"}, 1)
        # routy (stub)
        h = _H(1); self.assertTrue(routes_groups.handle_get(h, f"/api/groups/{g['id']}/automation"))
        self.assertEqual((h.out[0], h.out[1]["automation"]["mode"], h.out[1]["enabled_global"], h.out[1]["actions"]), (200, "on", True, list(groups_auto.ACTIONS)))
        h = _H(2); routes_groups.handle_get(h, f"/api/groups/{g['id']}/automation"); self.assertEqual(h.out[0], 403)
        h = _H(1); routes_groups.handle_get(h, "/api/groups/nic/automation"); self.assertEqual(h.out[0], 404)
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{g['id']}/automation", {"mode": "preview", "action": "purge"}); self.assertEqual(h.out[0], 400)
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{g['id']}/automation", {"mode": "preview", "action": "archive", "exceptions": {"verdict_do_wait": 0}})
        self.assertEqual((h.out[0], h.out[1]["automation"]["mode"], h.out[1]["automation"]["exceptions"]["verdict_do_wait"]), (200, "preview", 0))
        h = _H(2); routes_groups.handle_post(h, f"/api/groups/{g['id']}/automation", {"mode": "off"}); self.assertEqual(h.out[0], 403)
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{g['id']}/automation/preview", {"action": "mark_read"}); self.assertEqual((h.out[0], h.out[1]["would_apply"]), (200, 1))
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{g['id']}/automation/preview", {"action": "purge"}); self.assertEqual(h.out[0], 400)
        h = _H(1, "/api/groups/automation/runs?limit=5"); routes_groups.handle_get(h, "/api/groups/automation/runs")
        self.assertEqual((h.out[0], h.out[1]["enabled"], h.out[1]["notify"], h.out[1]["today"], h.out[1]["runs"]), (200, True, False, [], []))
        # dnes: beh on → today + revertable; notify bez nastavenia nič neposiela
        self._set(g["id"], mode="on", scope="new", action="mark_read")
        with helpers.patched_imap(self._fake()):
            groups_auto.run_all(user_id=1)
        t = groups_auto.today(c, 1)
        self.assertEqual((len(t), t[0]["applied"], t[0]["revertable"], t[0]["name"]), (1, 1, True, "Banka"))
        self.assertFalse(groups_auto._maybe_notify(1))
        db.set_settings(c, {groups_auto.SETTING_NOTIFY: "1", "notify.enabled": "1"}, 1)
        self.assertFalse(groups_auto._maybe_notify(1))                                                  # OFFICE_AI_NOTIFY=0 → nikdy
        # in-process server
        sid1 = auth.create_session(c, 1); sid2 = auth.create_session(c, 2); c.commit()
        from src.api import app as app_mod
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True); th.start()
        try:
            def req(method, path, sid=None, body=None):
                cn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                hdr = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
                if sid:
                    hdr["Cookie"] = f"sid={sid}"
                cn.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdr)
                r = cn.getresponse(); data = r.read(); cn.close()
                try:
                    return r.status, json.loads(data)
                except ValueError:
                    return r.status, data
            self.assertEqual(req("POST", f"/api/groups/{g['id']}/process", body={"action": "done", "scope": "all", "confirm": True})[0], 401)
            self.assertEqual(req("GET", f"/api/groups/{g['id']}/automation")[0], 401)
            st, js = req("GET", f"/api/groups/{g['id']}/automation", sid1); self.assertEqual((st, js["automation"]["action"]), (200, "mark_read"))
            self.assertEqual(req("GET", f"/api/groups/{g['id']}/automation", sid2)[0], 403)
            self.assertEqual(req("POST", f"/api/groups/{g['id']}/process", sid2, {"action": "done", "scope": "all", "confirm": True})[0], 403)
            st, js = req("POST", f"/api/groups/{g['id']}/process", sid1, {"action": "done", "scope": "all", "confirm": True}); self.assertEqual((st, js["affected"]), (200, 1))
            st, js = req("GET", "/api/groups/automation/runs", sid1); self.assertEqual((st, len(js["today"])), (200, 1))
            st, body = req("GET", "/groups_auto.js", sid1); self.assertEqual(st, 200); self.assertIn(b"window.GroupsAuto", body)
            st, js = req("POST", "/api/settings", sid1, {"updates": {groups_auto.SETTING_ENABLED: "0"}}); self.assertEqual(st, 200)
            self.assertEqual(req("GET", "/api/groups/automation/runs", sid1)[1]["enabled"], False)
        finally:
            httpd.shutdown(); httpd.server_close()

    # ── T19.10 ──
    def test_t19_10_node_groups_auto_js(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        for f in ("groups_auto.js", "groups.js", "app.js", "bulk.js"):
            p = subprocess.run([node, "--check", os.path.join(ROOT, "ui", f)], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, f + ": " + p.stderr)
        with open(os.path.join(ROOT, "ui", "index.html"), encoding="utf-8") as f:
            self.assertIn('src="groups_auto.js"', f.read())
        from src.api import routes_static
        self.assertIn("/groups_auto.js", routes_static.STATIC)
        stub = """
          const document = { addEventListener(){}, querySelector(){ return null; }, querySelectorAll(){ return []; }, getElementById(){ return null; }, createElement(){ return {style:{}, classList:{add(){},remove(){}}, appendChild(){}, remove(){}}; }, body:{appendChild(){}}, head:{appendChild(){}} };
          const window = globalThis; globalThis.document = document;
          const MAILS = [{id:'1', unread:true, acct:'a', groups:['g1']}]; const state = {view:'groups', account:null};
          const esc = s => String(s==null?'':s); const toast = () => {}; const renderRail = () => {}; let rc = 0; const renderCenter = () => { rc++; };
          globalThis.Groups = { state: { mstate:'unread', cur:'g1', items:[{id:'g1', name:'Banka', total:10, unread:4, open:1, default_action:'mark_read'}] }, load(){} };
          globalThis.Bulk = { INVERSE:{mark_read:'mark_unread'}, LABEL:{}, waitRun: async()=>true, runBatch: async()=>({applied:[],failed:[]}) };
          Object.assign(globalThis, {MAILS, state, esc, toast, renderRail, renderCenter});
          globalThis.fetch = (path) => /automation\\/runs/.test(path) ? Promise.resolve({json: () => Promise.resolve({ok:true, enabled:true, notify:false, today:[{run_id:1, group_id:'g1', name:'Banka', icon:'🧩', action:'mark_read', applied:7, audit_id:55, revertable:true}], runs:[], labels:{mark_read:'prečítané'}})})
            : Promise.resolve({json: () => Promise.resolve({ok:true, enabled_global:true, automation:{id:'a1', mode:'preview', scope:'new', action:'mark_read', action2:null, action2_after_days:0, params:{}, exceptions:{unread_manual:1, open_case_action:1, starred:1, attachment:1, verdict_do_wait:0, policy_watch:1, keywords:['error']}, daily_limit:200, enabled_at:1}, runs:[], limits:{max_per_run:500, default_daily:200}, actions:[], actions2:[], labels:{}, skip_labels:{}})});
          __JS__
          const GA = globalThis.GroupsAuto; const g = Groups.state.items[0];
          const row = GA.row(g, MAILS); const pre = GA.card(g); const t0 = GA.todayBtn();
          setTimeout(() => { const card = GA.card(g); GA.state.open['g1'] = true; const open = GA.card(g); const t1 = GA.todayBtn();
            console.log(JSON.stringify({row: /Celá skupina — neprečítané \\(4\\)/.test(row) && /data-ga-act="mark_read"/.test(row) && /btn-approve/.test(row) && /data-ga-policy/.test(row) && !/purge/.test(row),
              pre: /načítavam/.test(pre), card: /Náhľad/.test(card) && /data-ga-toggle/.test(card) && !/data-ga-save/.test(card),
              open: /data-ga-save/.test(open) && /data-ga-preview/.test(open) && /verdikt AI treba odpovedať/.test(open) && /value="error"/.test(open) && /ex_policy_watch/.test(open),
              t0: /🤖 0 automatikou/.test(t0), t1: /🤖 7 automatikou/.test(t1) && /data-ga-revert="55"/.test(t1), rc})); }, 10);
        """
        with open(os.path.join(ROOT, "ui", "groups_auto.js"), encoding="utf-8") as f:
            js = f.read()
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + stub.replace("__JS__", js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertTrue(out["row"] and out["pre"] and out["card"] and out["open"] and out["t0"] and out["t1"], out)
        self.assertGreaterEqual(out["rc"], 1)


if __name__ == "__main__":
    unittest.main()
