"""T16 — F2 výber a hromadné akcie + Späť + Audit (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1 §6).
Dočasná DB (tests/_tmp/t16.db), fake IMAP, žiadna sieť, žiadny AI engine, žiadne SMTP (send_reply_draft nahradené), OFFICE_AI_NOTIFY=0.
T16.1 /api/batch mark_unread|flag: fake IMAP 3 UID / 1 zlyhá → applied 2 + pending_writes 1 (vzor T1.5); flag → starred + policy watch/star.
T16.2 bulk archive → bulk_log + súhrnný audit; Späť (audit_revert.revert) → restore: folder INBOX, nový raw_uid + location,
      audit undo_of=<id>; opakované vrátenie → 400; správa, ktorá v Archíve nie je → failed; purge z Koša → DELETE + EXPUNGE.
T16.3 bulk case actions → jedna transakcia, JEDNA udalosť state_change per prípad, audit case_action_done bulk n=…; cudzie id → 403.
T16.4 task bulk done/reopen/postpone/delete + /api/tasks (hotové, email_rowid, ai_auto); cudzie id → 403.
T16.5 draft bulk_dismiss; bulk_send cez existujúcu cestu (nahradená), recipient_changed → failed; cudzie id → 403.
T16.6 audit_revert.recent: príznaky revertable/reverted_by, per-mail bulk riadky skryté; revert cudzieho záznamu → 403.
T16.7 routes_bulk.handle_get/handle_post (stub handler): kódy 200/400/403/404.
T16.8 node: bulk.js výber (toggle, selectAll, chunk ≤ 500, inverzia) nad stubom DOM-less API.
"""
import email
import imaplib
import json
import os
import re
import shutil
import subprocess
import time
import unittest

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402
from tests.i18n_obrazovka_node import s_vrstvou  # noqa: E402 – jazyková vrstva (22. 11. 2026): prevedené súbory obrazovky volajú Tx() a I18N
from src.store import db  # noqa: E402
from src.modules import actions, actions_bulk, audit_revert, cases as cases_mod, cases_bulk, cases_v6, drafts_bulk  # noqa: E402
from src.modules import pending, policy, tasks_bulk  # noqa: E402
from src.api import routes_bulk  # noqa: E402

ACC = "acc-test"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FolderFakeIMAP(helpers.FakeIMAP):
    """FakeIMAP + SEARCH/MOVE/COPY/STORE/EXPUNGE v inom priečinku než INBOX (restore z \\All/Trash, purge).
    MOVE/COPY do INBOXu dáva nový UID (ako reálny server) a prenáša meta (Message-ID)."""

    def _box(self):
        return self.msgs if self.selected in (None, "INBOX") else self.folders.setdefault(self.selected, {})

    def _new_uid(self):
        all_uids = list(self.msgs) + [u for f in self.folders.values() for u in f] + [100]
        return max(all_uids) + 1

    def uid(self, cmd, *args):
        cmd = cmd.upper()
        box = self._box()
        if box is self.msgs:
            return super().uid(cmd, *args)
        self.calls.append((cmd,) + tuple(args))
        if cmd == "SEARCH":
            crit = [a for a in args if a]
            hname, needle = str(crit[1]), str(crit[2]).strip('"')
            found = [u for u in box if (email.message_from_bytes(self._raw(u)).get(hname) or "").strip() == needle]
            return "OK", [" ".join(str(u) for u in sorted(found)).encode()]
        uids = self._parse_uidset(args[0])
        self._maybe_fail(cmd, uids)
        if cmd in ("MOVE", "COPY"):
            dest = args[1].strip('"')
            for u in uids:
                if u in box:
                    target = self.msgs if dest == "INBOX" else self.folders.setdefault(dest, {})
                    nu = self._new_uid()
                    target[nu] = set(box[u]); self.meta[nu] = dict(self.meta.get(u, {}))
                    if cmd == "MOVE":
                        del box[u]
            return "OK", [b""]
        if cmd == "STORE":
            flags = set(re.findall(r"\\[A-Za-z]+", args[2]))
            for u in uids:
                if u in box:
                    (box[u].update if args[1].startswith("+") else box[u].difference_update)(flags)
            return "OK", [b""]
        raise imaplib.IMAP4.error(f"FolderFakeIMAP: nepodporovaný {cmd}")

    def expunge(self):
        box = self._box()
        for u in [u for u, f in box.items() if "\\Deleted" in f]:
            del box[u]
        return "OK", [b""]


class _H:
    def __init__(self, uid, path="/"):
        self._u, self.out, self.path = {"id": uid, "name": "t", "email": "t@x", "role": "user"}, None, path

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, json.loads(body) if body else None)


def _raw(uid, mid, frm="partner@firma.test"):
    return f"From: {frm}\r\nSubject: Test {uid}\r\nMessage-ID: {mid}\r\n\r\nbody {uid}\r\n".encode()


class T16Bulk(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t16")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)
        helpers.seed_account(self.conn, "acc-other", user_id=2, email="other@example.test")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'd@x.test', '', 'user')")
        self.conn.commit()
        actions_bulk.SYNC_FOR_TESTS = True
        self.r = {}
        for u in (31, 32, 33):
            self.r[u] = helpers.seed_mail(self.conn, ACC, u, flags="\\Seen", from_addr="partner@firma.test", subject=f"Dopyt {u}")
        self.r6 = helpers.seed_mail(self.conn, "acc-other", 6, user_id=2, flags="", from_addr="x@y.test", subject="Cudzi")
        self.mid = {u: helpers.mail_row(self.conn, self.r[u])["id"] for u in self.r}

    def tearDown(self):
        actions_bulk.SYNC_FOR_TESTS = False
        self.conn.close()

    def _fake(self, flags=None, **kw):
        meta = {u: {"raw": _raw(u, self.mid[u])} for u in self.r}
        return FolderFakeIMAP(flags if flags is not None else {u: {"\\Seen"} for u in self.r}, meta=meta, **kw)

    # ── T16.1 ──
    def test_t16_1_mark_unread_flag_partial(self):
        rids = [self.r[31], self.r[32], self.r[33]]
        fake = self._fake(fail_uids=[32])
        with helpers.patched_imap(fake):
            res = actions_bulk.run_action(1, "mark_unread", rids)
        self.assertEqual((res["ok"], res["affected"], sorted(res["applied"]), [f["id"] for f in res["failed"]]),
                         (True, 2, sorted([rids[0], rids[2]]), [rids[1]]))
        self.assertEqual([helpers.mail_row(self.conn, x)["unread"] for x in rids], [1, 0, 1])
        self.assertNotIn("\\Seen", fake.msgs[31]); self.assertIn("\\Seen", fake.msgs[32])
        self.assertEqual(pending.count(self.conn, 1), 1)
        self.assertEqual(sorted(r["ok"] for r in helpers.audit_rows(self.conn, action="mark_unread")), [0, 1, 1])
        # flag: starred + policy watch/star (ako jednotlivé flag), cudzí mail nie je v applied
        with helpers.patched_imap(self._fake()):
            res = actions_bulk.run_action(1, "flag", [rids[0], self.r6])
        self.assertEqual((res["affected"], res["applied"]), (1, [rids[0]]))
        self.assertEqual(helpers.mail_row(self.conn, rids[0])["starred"], 1)
        self.assertEqual(helpers.mail_row(self.conn, self.r6)["starred"] or 0, 0)
        p = policy.get_policy(self.conn, 1, "email:partner@firma.test")
        self.assertEqual((p["verdict"], p["source"]), ("watch", "star"))
        self.assertFalse(actions_bulk.start(1, "zle", [1])["ok"])
        self.assertFalse(actions_bulk.start(1, "flag", [])["ok"])

    # ── T16.2 ──
    def test_t16_2_archive_undo_restore_purge(self):
        ra, rb, rc = self.r[31], self.r[32], self.r[33]
        fake = self._fake()
        with helpers.patched_imap(fake):
            res = actions_bulk.start(1, "archive", [ra, rb])
        self.assertTrue(res["ok"] and res["started"]); bid, aid = res["bulk_id"], res["audit_id"]
        b = actions_bulk.get(self.conn, 1, bid)
        self.assertEqual((b["status"], sorted(b["applied"]), b["inverse"]), ("done", sorted([ra, rb]), "restore"))
        self.assertEqual([helpers.mail_row(self.conn, x)["folder"] for x in (ra, rb)], ["archived", "archived"])
        arow = self.conn.execute("SELECT * FROM audit_log WHERE id=?", (aid,)).fetchone()
        self.assertEqual((arow["action"], arow["target"], arow["ok"]), ("bulk_archive", f"bulk#{bid}", 1))
        self.assertIn("bulk n=2/2", arow["detail"])
        self.assertIn(31, fake.folders["All Mail"]); self.assertNotIn(31, fake.msgs)
        # Audit: beh je vratný; Späť → restore (COPY z \All do INBOX = nový uid), audit undo_of
        rec = {r["id"]: r for r in audit_revert.recent(self.conn, 1)}
        self.assertTrue(rec[aid]["revertable"]); self.assertEqual((rec[aid]["n"], rec[aid]["inverse"]), (2, "restore"))
        self.assertFalse(any((r["detail"] or "").startswith("bulk uid=") for r in rec.values()))   # per-mail riadky skryté
        with helpers.patched_imap(fake):
            rv = audit_revert.revert(1, aid)
        self.assertTrue(rv["ok"]); self.assertEqual(rv["reverted"], aid)
        b2 = actions_bulk.get(self.conn, 1, rv["bulk_id"])
        self.assertEqual((b2["status"], sorted(b2["applied"]), b2["undo_of"]), ("done", sorted([ra, rb]), aid))
        for x in (ra, rb):
            row = helpers.mail_row(self.conn, x)
            self.assertEqual(row["folder"], "INBOX")
            self.assertIn(row["raw_uid"], fake.msgs)                       # nový INBOX uid
            self.assertEqual([l["raw_uid"] for l in db.get_locations(self.conn, 1, row["id"])], [row["raw_uid"]])
        self.assertIn("undo_of=%d" % aid, self.conn.execute("SELECT detail FROM audit_log WHERE id=?", (rv["audit_id"],)).fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions WHERE type='restore'").fetchone()[0], 2)
        rec = {r["id"]: r for r in audit_revert.recent(self.conn, 1)}
        self.assertEqual((rec[aid]["revertable"], rec[aid]["reverted_by"]), (False, rv["audit_id"]))
        self.assertEqual(audit_revert.revert(1, aid)["code"], 400)                # už vrátené
        self.assertEqual(audit_revert.revert(2, aid)["code"], 403)                # cudzí
        self.assertEqual(audit_revert.revert(1, 999999)["code"], 404)
        # restore správy, ktorá v Archíve nie je (len DB folder) → failed, bez pending; kôš: delete → purge
        self.conn.execute("UPDATE emails SET folder='archived' WHERE rowid=?", (rc,)); self.conn.commit()
        fake2 = self._fake()
        with helpers.patched_imap(fake2):
            res = actions_bulk.run_action(1, "restore", [rc, self.r6])
        self.assertEqual((res["affected"], len(res["failed"])), (0, 2))
        errs = " | ".join(f["error"] for f in res["failed"])
        self.assertIn("nenašla", errs); self.assertIn("nenájdená", errs); self.assertEqual(pending.count(self.conn, 1), 0)
        self.conn.execute("UPDATE emails SET folder='INBOX' WHERE rowid=?", (rc,)); self.conn.commit()
        fake3 = self._fake()
        with helpers.patched_imap(fake3):
            self.assertEqual(actions_bulk.run_action(1, "delete", [rc])["affected"], 1)
            self.assertEqual(helpers.mail_row(self.conn, rc)["folder"], "trash")
            self.assertEqual(actions_bulk.run_action(1, "purge", [rc, ra])["affected"], 1)   # ra nie je v Koši → failed
        self.assertIsNone(helpers.mail_row(self.conn, rc)); self.assertEqual(fake3.folders["Trash"], {})
        self.assertTrue(helpers.audit_rows(self.conn, action="purge"))
        self.assertIn("neexistuje inverzia", audit_revert.revert(1, helpers.audit_rows(self.conn, action="purge")[0]["id"])["error"])

    # ── T16.3 ──
    def test_t16_3_case_actions_bulk(self):
        c = self.conn
        db.upsert_case(c, "firma.test", {"kind": "domain", "watched": 1}, user_id=1)
        db.upsert_case(c, "y.test", {"kind": "domain", "watched": 1}, user_id=2)
        for u, kind in ((31, "reply"), (32, "task"), (33, "none")):
            self.assertTrue(db.add_case_action(c, 1, "firma.test", self.mid[u], kind, "x"))
        self.assertTrue(db.add_case_action(c, 2, "y.test", helpers.mail_row(c, self.r6)["id"], "reply", "x"))
        c.commit()
        ids = {r["kind"]: r["id"] for r in c.execute("SELECT id, kind FROM case_actions WHERE user_id=1")}
        foreign = c.execute("SELECT id FROM case_actions WHERE user_id=2").fetchone()[0]
        res = cases_bulk.action_status_bulk(1, [ids["reply"], ids["task"], foreign], "done")
        self.assertEqual(res["code"], 403)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM case_actions WHERE status='done'").fetchone()[0], 0)
        res = cases_bulk.action_status_bulk(1, [ids["reply"], ids["task"]], "done")
        self.assertEqual((res["ok"], res["affected"], sorted(res["applied"])), (True, 2, sorted([ids["reply"], ids["task"]])))
        self.assertEqual(res["by_case"]["firma.test"]["n"], 2)
        st = {r["id"]: r["status"] for r in c.execute("SELECT id, status FROM case_actions")}
        self.assertEqual((st[ids["reply"]], st[ids["task"]], st[ids["none"]], st[foreign]), ("done", "done", "done", "pending"))   # none: reconcile (prečítaná)
        ev = c.execute("SELECT COUNT(*) FROM audit_log WHERE user_id=1 AND action='event:state_change' AND target='firma.test'").fetchone()[0]
        self.assertEqual(ev, 1)                                                                 # JEDNA udalosť za celý beh
        evs = [e for e in cases_v6.events(c, 1, "firma.test") if e["event"] == "state_change"]
        self.assertEqual(len(evs), 1); self.assertIn("hromadne 2 akcií", evs[0]["detail"])
        a = helpers.audit_rows(c, action="case_action_done", target="firma.test")
        self.assertEqual(len(a), 1); self.assertIn("bulk n=2", a[0]["detail"])
        self.assertEqual(cases_bulk.action_status_bulk(1, [ids["none"]], "modified")["code"], 400)
        res = cases_bulk.action_status_bulk(1, [ids["none"]], "modified", kind="event")
        self.assertEqual(c.execute("SELECT kind, status FROM case_actions WHERE id=?", (ids["none"],)).fetchone()[:], ("event", "modified"))
        self.assertEqual(cases_bulk.action_status_bulk(1, [ids["none"]], "modified", kind="event")["failed"][0]["error"], "akcia už má tento druh")
        self.assertEqual(cases_bulk.action_status_bulk(1, [], "done")["code"], 400)

    # ── T16.4 ──
    def test_t16_4_tasks_bulk(self):
        c = self.conn
        t1 = actions.create_task_manual(1, "🤖 AI-auto [x]: prvá")["task_id"]
        t2 = actions.create_task_manual(1, "druhá", due="2026-01-05")["task_id"]
        t3 = actions.create_task(self.r[31], 1)["task_id"]
        c.execute("INSERT INTO tasks(id, user_id, title, status, created_at, updated_at) VALUES ('t-other', 2, 'cudzia', 'open', '', '')")
        c.commit()
        lst = tasks_bulk.list_all(c, 1)
        self.assertEqual((lst["counts"]["open"], lst["counts"]["done"], lst["counts"]["ai_auto"]), (3, 0, 1))
        t3i = next(t for t in lst["open"] if t["id"] == t3)
        self.assertEqual((t3i["email_rowid"], t3i["linked_email_id"], t3i["ai_auto"]), (self.r[31], self.mid[31], False))
        self.assertEqual(tasks_bulk.bulk(1, "done", [t1, "t-other"])["code"], 403)
        self.assertEqual(tasks_bulk.bulk(1, "done", [t1, t2])["affected"], 2)
        lst = tasks_bulk.list_all(c, 1)
        self.assertEqual((lst["counts"]["open"], lst["counts"]["done"]), (1, 2))
        self.assertEqual(tasks_bulk.bulk(1, "reopen", [t1])["affected"], 1)
        self.assertEqual(c.execute("SELECT status FROM tasks WHERE id=?", (t1,)).fetchone()[0], "open")
        self.assertEqual(tasks_bulk.bulk(1, "postpone", [t2, t3])["affected"], 2)
        due2 = c.execute("SELECT due FROM tasks WHERE id=?", (t2,)).fetchone()[0]
        due3 = c.execute("SELECT due FROM tasks WHERE id=?", (t3,)).fetchone()[0]
        self.assertEqual(due2, due3)                                   # starý termín (2026-01) → dnes + 7, bez termínu → dnes + 7
        self.assertEqual(tasks_bulk._postponed("2099-01-01").isoformat(), "2099-01-08")
        self.assertEqual(tasks_bulk.bulk(1, "delete", [t2])["affected"], 1)
        self.assertIsNone(c.execute("SELECT 1 FROM tasks WHERE id=?", (t2,)).fetchone())
        self.assertEqual(tasks_bulk.bulk(1, "x", [t1])["code"], 400)
        self.assertTrue(helpers.audit_rows(c, action="task_delete"))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM tasks WHERE user_id=2").fetchone()[0], 1)

    # ── T16.5 ──
    def test_t16_5_drafts_bulk(self):
        c = self.conn
        for did, u, rc in (("d1", 31, 0), ("d2", 32, 1), ("d3", 33, 0)):
            c.execute("INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, source, recipient_changed, status, created_ts) "
                      "VALUES (?,1,?,'partner@firma.test','Re','text','assistant',?,'draft',1)", (did, self.mid[u], rc))
        c.execute("INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, source, status, created_ts) "
                  "VALUES ('d-other',2,'x','a@b','s','b','assistant','draft',1)")
        c.commit()
        self.assertEqual(drafts_bulk.bulk_dismiss(1, ["d1", "d-other"])["code"], 403)
        res = drafts_bulk.bulk_dismiss(1, ["d1"])
        self.assertEqual((res["affected"], c.execute("SELECT status FROM reply_drafts WHERE id='d1'").fetchone()[0]), (1, "dismissed"))
        self.assertEqual(drafts_bulk.bulk_dismiss(1, ["d1"])["failed"][0]["id"], "d1")   # už zahodený
        sent = []
        orig = actions.send_reply_draft
        actions.send_reply_draft = lambda uid, did: (sent.append(did) or {"ok": True, "to": "x"})
        try:
            res = drafts_bulk.bulk_send(1, ["d2", "d3"])
        finally:
            actions.send_reply_draft = orig
        self.assertEqual((res["applied"], [f["id"] for f in res["failed"]], sent), (["d3"], ["d2"], ["d3"]))   # d2 iný príjemca → jednotlivo
        self.assertEqual(drafts_bulk.bulk_send(1, ["d-other"])["code"], 403)
        self.assertEqual(drafts_bulk.bulk_send(1, ["d"] * 21)["code"], 400)
        self.assertTrue(helpers.audit_rows(c, action="draft_send"))

    # ── T16.6 + T16.7 ──
    def test_t16_6_7_routes_and_revert_scoping(self):
        h = _H(1)
        self.assertTrue(routes_bulk.handle_post(h, "/api/batch", {"action": "done", "ids": [self.r[31], self.r6]}))
        self.assertEqual((h.out[0], h.out[1]["done"], h.out[1]["affected"], [f["id"] for f in h.out[1]["failed"]]), (200, True, 1, [self.r6]))
        aid = h.out[1]["audit_id"]
        self.assertTrue(routes_bulk.handle_post(h, "/api/batch", {"action": "done", "ids": []})); self.assertEqual(h.out[0], 400)
        self.assertTrue(routes_bulk.handle_post(h, "/api/batch", {"action": "done", "ids": "x"})); self.assertEqual(h.out[0], 400)
        self.assertFalse(routes_bulk.handle_post(h, "/api/batch", {"action": "neznama", "ids": [1]}))   # → app.py
        # Späť po jednotlivej akcii z karty: undo_target → undo_of posledného auditu (done nad mailom 31)
        self.assertTrue(routes_bulk.handle_post(h, "/api/batch", {"action": "undone", "ids": [self.r[31]], "undo_target": {"action": "done", "id": self.r[31]}}))
        self.assertEqual(h.out[0], 200)
        d = self.conn.execute("SELECT detail FROM audit_log WHERE id=?", (h.out[1]["audit_id"],)).fetchone()[0]
        self.assertIn("undo_of=", d)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions WHERE type='undone'").fetchone()[0], 1)
        # audit revert: cudzí záznam 403, neexistujúci 404, hotový `done` beh už vrátený cez undo_target? nie — undo_of ukazuje na
        # per-mail riadok 'done' (resolve_undo_target), súhrnný bulk_done ostáva vratný
        self.assertTrue(routes_bulk.handle_post(_H(2), "/api/audit/revert", {"id": aid}));
        h2 = _H(2); routes_bulk.handle_post(h2, "/api/audit/revert", {"id": aid}); self.assertEqual(h2.out[0], 403)
        h3 = _H(1); routes_bulk.handle_post(h3, "/api/audit/revert", {"id": 999999}); self.assertEqual(h3.out[0], 404)
        h4 = _H(1); routes_bulk.handle_post(h4, "/api/audit/revert", {"id": "x"}); self.assertEqual(h4.out[0], 400)
        # bulk prípady / úlohy / drafty cez routy: cudzie id → 403
        db.upsert_case(self.conn, "y.test", {"kind": "domain", "watched": 1}, user_id=2)
        self.assertTrue(db.add_case_action(self.conn, 2, "y.test", helpers.mail_row(self.conn, self.r6)["id"], "reply", "x")); self.conn.commit()
        fa = self.conn.execute("SELECT id FROM case_actions WHERE user_id=2").fetchone()[0]
        h5 = _H(1); routes_bulk.handle_post(h5, "/api/case_action", {"type": "action_status_bulk", "ids": [fa], "status": "done"}); self.assertEqual(h5.out[0], 403)
        self.assertFalse(routes_bulk.handle_post(h5, "/api/case_action", {"type": "action_status", "action_id": fa, "status": "done"}))
        self.conn.execute("INSERT INTO tasks(id, user_id, title, status, created_at, updated_at) VALUES ('t-other', 2, 'cudzia', 'open', '', '')"); self.conn.commit()
        h6 = _H(1); routes_bulk.handle_post(h6, "/api/task_action", {"type": "bulk", "op": "done", "ids": ["t-other"]}); self.assertEqual(h6.out[0], 403)
        self.assertFalse(routes_bulk.handle_post(h6, "/api/task_action", {"type": "done", "id": "t-other"}))
        h7 = _H(1); routes_bulk.handle_post(h7, "/api/draft_action", {"action": "bulk_dismiss", "ids": ["nic"]}); self.assertEqual(h7.out[0], 403)
        self.assertFalse(routes_bulk.handle_post(h7, "/api/draft_action", {"action": "dismiss", "id": "nic"}))
        # GET: /api/tasks, /api/audit/recent, /api/bulk/<id>
        g = _H(1, "/api/tasks"); self.assertTrue(routes_bulk.handle_get(g, "/api/tasks")); self.assertEqual(g.out[1]["counts"]["open"], 0)
        g = _H(1, "/api/audit/recent?limit=5"); self.assertTrue(routes_bulk.handle_get(g, "/api/audit/recent"))
        self.assertTrue(1 <= len(g.out[1]["items"]) <= 5); self.assertIn("label", g.out[1]["items"][0])
        g = _H(2, "/api/bulk/1"); routes_bulk.handle_get(g, "/api/bulk/1"); self.assertEqual(g.out[0], 404)   # cudzí beh neviditeľný
        g = _H(1, "/api/bulk/1"); routes_bulk.handle_get(g, "/api/bulk/1"); self.assertEqual((g.out[0], g.out[1]["bulk"]["action"]), (200, "done"))
        self.assertFalse(routes_bulk.handle_get(g, "/api/nic"))
        # IMAP akcia cez routu s obsadeným behom → ok False + busy (bez bulk_log riadku)
        from src.pipeline import run as _run
        _run._status["running"] = "fetch"
        try:
            hb = _H(1); routes_bulk.handle_post(hb, "/api/batch", {"action": "archive", "ids": [self.r[31]]})
        finally:
            _run._status["running"] = None
        self.assertEqual((hb.out[0], hb.out[1]["ok"], hb.out[1].get("busy")), (200, False, True))

    # ── T16.8 ──
    def test_t16_8_node_bulk_js(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        for f in ("bulk.js", "bulk_cases.js", "bulk_tasks.js", "audit.js", "app.js", "counts.js"):
            p = subprocess.run([node, "--check", os.path.join(ROOT, "ui", f)], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, f + ": " + p.stderr)
        stub = """
          const document = { addEventListener(){}, querySelector(){ return null; }, querySelectorAll(){ return []; }, getElementById(){ return null; }, createElement(){ return {style:{}, classList:{add(){},remove(){}}, appendChild(){}, remove(){}}; }, body:{appendChild(){}}, head:{appendChild(){}} };
          const window = globalThis; globalThis.document = document; const localStorage = {getItem(){return null;}, setItem(){}};
          const MAILS = [{id:'1', unread:true, acct:'a', proposal:{action:'mark_read'}}, {id:'2', unread:false, acct:'a'}, {id:'3', unread:false, acct:'a'}];
          const state = {view:'respond', account:null, filter:'all'}; const CASES = []; const TASKS = {today:[],week:[],later:[]}; const DRAFTS = [];
          const esc = s => String(s==null?'':s); const toast = () => {}; const renderRail = () => {}; const renderCenter = () => {};
          globalThis.MAILS = MAILS; globalThis.state = state; globalThis.esc = esc; globalThis.toast = toast; globalThis.CASES = CASES;
          globalThis.TASKS = TASKS; globalThis.DRAFTS = DRAFTS; globalThis.renderRail = renderRail; globalThis.renderCenter = renderCenter;
          globalThis.fetch = () => Promise.resolve({json: () => Promise.resolve({ok:true})});
          __JS__
          const B = globalThis.Bulk;
          B.bar(MAILS);                      // view respond → nový výber
          B.toggle('1'); B.toggle('2'); B.toggle('2');
          const sel1 = B.selected().slice();
          B.selectAll(MAILS); const n = B.selected().length;
          const chunks = B.chunks(Array.from({length: 1203}, (_, i) => i)).map(c => c.length);
          const cb = B.cb(MAILS[0]), bar3 = /Vybrané \\(3\\)/.test(B.bar(MAILS)), prop = B.withProposal().length;
          B.clear(); const none = B.bar([]) === '';
          console.log(JSON.stringify({sel1, n, chunks, inv: [B.inverse('archive'), B.inverse('mark_read'), B.inverse('purge')],
                                      cb: /data-sel="1"/.test(cb) && /checked/.test(cb), bar: bar3, none, prop}));
        """
        with open(os.path.join(ROOT, "ui", "bulk.js"), encoding="utf-8") as f:
            js = f.read()
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + stub.replace("__JS__", js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertEqual((out["sel1"], out["n"], out["chunks"]), (["1"], 3, [500, 500, 203]))
        self.assertEqual(out["inv"], ["restore", "mark_unread", None])
        self.assertTrue(out["cb"] and out["bar"] and out["none"]); self.assertEqual(out["prop"], 1)


if __name__ == "__main__":
    unittest.main()
