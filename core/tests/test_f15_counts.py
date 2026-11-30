"""T15 — F1 počítadlá, stav „vybavené", odpoveď zo Sent (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1).
Dočasná DB (tests/_tmp/t15.db), žiadna sieť, žiadny AI engine (mock), OFFICE_AI_NOTIFY=0.
T15.1 ZERO CHANGE: serialize.mails (Triage) pred/po `done` — rovnaké id a poradie, len m.handled; COUNTS/USERS v data.js.
T15.2 `done` → COUNTS.respond klesne o 1 (Triage nie); `undone` vráti; cudzí mail → nenájdený; batch done.
T15.3 sent záznam s In-Reply-To → decisions reply (source=sent) → m.replied, respond −1, idempotentné (2. beh 0),
      case_actions reply uzavreté cez reconcile; hook v sync_sent.sync_all (fake IMAP) to isté.
T15.4 propose_new: prečítaný mail bez pravidla → žiadny návrh; neprečítaný → 'none'; sync \\Seen → návrh dismissed.
T15.5 USERS z tabuľky users ('me' + id), Zdieľané: COUNTS.shared=0 → counts.js skryje položku (node), 1 zdieľaná → zobrazí.
T15.6 /api/action done|undone a /api/batch done cez handle_post (stub handler), 404 cudzí mail, 400 zlé id.
T15.7 skripty f15_* dry-run nad kópiou DB nič nezmenia (snímka tabuliek pred = po).
"""
import json
import os
import shutil
import subprocess
import unittest

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402
from tests.i18n_obrazovka_node import s_vrstvou  # noqa: E402 – jazyková vrstva (22. 11. 2026): prevedené súbory obrazovky volajú Tx() a I18N
from src.store import db  # noqa: E402
from src.api import serialize, counts  # noqa: E402
from src.modules import actions_done, autoproc  # noqa: E402
from src.pipeline import reply_match, sync_sent, sync as sync_mod  # noqa: E402

ACC = "acc-test"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _H:
    def __init__(self, uid):
        self._u, self.out = {"id": uid, "name": "t", "email": "t@x", "role": "user"}, None

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, json.loads(body) if body else None)


def _counts(conn, uid=1):
    accts = serialize.accounts(conn, uid)
    ml = serialize.mails(conn, accts, uid)
    return counts.build(conn, ml, serialize.tasks(conn, uid), serialize.cases(conn, uid), uid), ml


class T15Counts(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t15")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)
        helpers.seed_account(self.conn, "acc-other", user_id=2, email="other@example.test")
        c = self.conn
        # maily: 1 nepreč. do/high, 2 preč. do/act, 3 preč. wait, 4 preč. info (bez pravidla), 5 nepreč. info, 6 cudzí user
        db.set_settings(c, {"respond.max_age_days": "0"}, 1)   # 27. 11. 2026: maily testu sú z roku 2023 – okno sekcie Treba odpovedať vypnuté (okno overuje tests/test_kontrola_vykonaneho.py)
        self.r1 = helpers.seed_mail(c, ACC, 1, flags="", from_addr="partner@firma.test", subject="Dopyt A", ts=1_700_000_000)
        self.r2 = helpers.seed_mail(c, ACC, 2, flags="\\Seen", from_addr="partner@firma.test", subject="Dopyt B", ts=1_700_000_100)
        self.r3 = helpers.seed_mail(c, ACC, 3, flags="\\Seen", from_addr="iny@firma.test", subject="Cakame", ts=1_700_000_200)
        self.r4 = helpers.seed_mail(c, ACC, 4, flags="\\Seen", from_addr="news@info.test", subject="Info", ts=1_700_000_300)
        self.r5 = helpers.seed_mail(c, ACC, 5, flags="", from_addr="news2@info.test", subject="Info 2", ts=1_700_000_400)
        self.r6 = helpers.seed_mail(c, "acc-other", 6, user_id=2, flags="", from_addr="x@y.test", subject="Cudzi")
        ai = {self.r1: ("do", "high"), self.r2: ("do", "act"), self.r3: ("wait", "act"), self.r4: ("info", "info"),
              self.r5: ("info", "info"), self.r6: ("do", "high")}
        for rid, (k, cat) in ai.items():
            c.execute("UPDATE emails SET ai_kind=?, ai_category=?, ai_done=1, ai_verdict=?, ai_confidence=0.8 WHERE rowid=?",
                      (k, cat, f"verdikt {k}", rid))
        c.commit()
        self.id1 = helpers.mail_row(c, self.r1)["id"]
        self.id2 = helpers.mail_row(c, self.r2)["id"]
        self.id3 = helpers.mail_row(c, self.r3)["id"]

    def tearDown(self):
        self.conn.close()

    # ── T15.1 + T15.2 ──
    def test_t15_1_2_done_undone_zero_change(self):
        cnt0, ml0 = _counts(self.conn)
        self.assertEqual((cnt0["respond"], cnt0["respond_total"], cnt0["waiting"], cnt0["triage"], cnt0["triage_total"]),
                         (2, 2, 1, 2, 5))
        self.assertTrue(all(("handled" in m and "replied" in m and "overdue_wait" in m) for m in ml0))
        self.assertFalse(any(m["handled"] or m["replied"] for m in ml0))
        order0 = [m["id"] for m in ml0]
        res = actions_done.set_done(self.r2, 1, "done")
        self.assertEqual((res["ok"], res["handled"]), (True, True))
        cnt1, ml1 = _counts(self.conn)
        self.assertEqual([m["id"] for m in ml1], order0)                      # ZERO CHANGE Triage (výber aj poradie)
        self.assertEqual(cnt1["triage_total"], cnt0["triage_total"])
        self.assertEqual(cnt1["respond"], cnt0["respond"] - 1)                 # Treba odpovedať −1
        self.assertEqual(cnt1["respond_total"], cnt0["respond_total"])
        self.assertTrue(next(m for m in ml1 if m["id"] == str(self.r2))["handled"])
        row = self.conn.execute("SELECT type, state FROM decisions WHERE email_id=? ORDER BY recorded_at", (self.id2,)).fetchall()
        self.assertEqual([(r["type"], r["state"]) for r in row], [("done", "executed")])
        self.assertEqual(helpers.mail_row(self.conn, self.r2)["unread"], 0)    # žiadna zmena IMAP stavu
        self.assertTrue(helpers.audit_rows(self.conn, action="done", target=self.id2))
        res = actions_done.set_done(self.r2, 1, "undone")
        self.assertTrue(res["ok"] and not res["handled"])
        cnt2, _ = _counts(self.conn)
        self.assertEqual(cnt2["respond"], cnt0["respond"])                     # undone vráti
        # cudzí mail → nenájdený; batch done nad 2 vlastnými + 1 cudzím
        self.assertFalse(actions_done.set_done(self.r6, 1, "done")["ok"])
        b = actions_done.batch(1, "done", [self.r1, self.r3, self.r6])
        self.assertEqual((b["affected"], sorted(b["applied"]), [f["id"] for f in b["failed"]]), (2, sorted([self.r1, self.r3]), [self.r6]))
        cnt3, _ = _counts(self.conn)
        self.assertEqual((cnt3["respond"], cnt3["waiting"]), (1, 0))
        self.assertEqual(actions_done.batch(1, "x", [1])["ok"], False)
        # data.js obsahuje COUNTS aj USERS
        js = serialize.build_data_js(self.conn, 1)
        self.assertIn("const COUNTS = ", js); self.assertIn("const USERS = ", js)
        cj = json.loads([l for l in js.splitlines() if l.startswith("const COUNTS = ")][0][len("const COUNTS = "):-1])
        self.assertEqual((cj["respond"], cj["waiting"], cj["shared"], cj["window_days"]), (1, 0, 0, 90))

    # ── T15.3 ──
    def test_t15_3_reply_from_sent(self):
        from src.store import db_schema_sent as sent_db
        from src.modules import cases as cases_mod
        c = self.conn
        db.upsert_case(c, "firma.test", {"kind": "domain", "watched": 1}, user_id=1)
        self.assertTrue(db.add_case_action(c, 1, "firma.test", self.id2, "reply", "odpovedať"))
        c.commit()
        cnt0, _ = _counts(c)
        sent_db.upsert_imap(c, {"user_id": 1, "account_id": ACC, "message_id": "<sent-1@example.test>", "raw_uid": 501,
                                "folder": "Sent", "origin": "client", "thread_ref": self.id2, "from_addr": "tester@example.test",
                                "to_addr": "partner@firma.test", "cc_addr": "", "subject": "Re: Dopyt B", "date": "",
                                "ts": 1_700_000_500, "flags": ""})
        sent_db.upsert_imap(c, {"user_id": 1, "account_id": ACC, "message_id": "<sent-2@example.test>", "raw_uid": 502,
                                "folder": "Sent", "origin": "client", "thread_ref": "<neexistuje@x.test>", "from_addr": "tester@example.test",
                                "to_addr": "partner@firma.test", "cc_addr": "", "subject": "Re: Dopyt A", "date": "",
                                "ts": 1_700_000_600, "flags": ""})
        c.commit()
        self.assertEqual(len(reply_match.candidates(c, 1)), 1)
        fb = reply_match.fallback_candidates(c, 1)                        # len report: Re: Dopyt A → mail 1
        self.assertEqual([x["email_rowid"] for x in fb], [self.r1])
        res = reply_match.run(c, 1)
        self.assertEqual(res, {"matched": 1, "cases": 1})
        d = c.execute("SELECT payload FROM decisions WHERE email_id=? AND type='reply'", (self.id2,)).fetchall()
        self.assertEqual(len(d), 1); self.assertEqual(json.loads(d[0]["payload"])["source"], "sent")
        self.assertEqual(reply_match.run(c, 1)["matched"], 0)                   # idempotentné
        self.assertEqual(c.execute("SELECT COUNT(*) FROM decisions WHERE type='reply'").fetchone()[0], 1)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM decisions WHERE email_id=?", (self.id1,)).fetchone()[0], 0)   # fallback nezapísaný
        cnt1, ml1 = _counts(c)
        self.assertEqual(cnt1["respond"], cnt0["respond"] - 1)
        self.assertTrue(next(m for m in ml1 if m["id"] == str(self.r2))["replied"])
        acts = cases_mod.case_actions_view(c, 1, "firma.test")
        self.assertEqual([(a["kind"], a["status"]) for a in acts], [("reply", "done")])
        self.assertTrue(helpers.audit_rows(c, action="reply_match"))
        # hook v sync_sent.sync_all: ďalší Sent mail (fake IMAP) s In-Reply-To na mail 1 → spárované cez hook
        hdr = (f"Message-ID: <sent-3@mail.test>\r\nFrom: tester@example.test\r\nTo: partner@firma.test\r\n"
               f"Subject: Re: Dopyt A\r\nIn-Reply-To: {self.id1}\r\nDate: Thu, 23 Oct 2026 08:00:00 +0200\r\n\r\nx\r\n").encode()
        fake = helpers.FakeIMAP({}, sent={503: hdr})
        with helpers.patched_imap(fake):
            out = sync_sent.sync_all(c, [db.get_account(c, ACC)], days=3650)
        self.assertEqual(out["reply:1"]["matched"], 1)
        cnt2, _ = _counts(c)
        self.assertEqual(cnt2["respond"], cnt0["respond"] - 2)

    # ── T15.4 ──
    def test_t15_4_propose_new_no_none_for_read(self):
        c = self.conn
        n = autoproc.propose_new(c, 1)
        rows = {r["email_id"]: r for r in c.execute("SELECT email_id, action, status FROM mail_proposals WHERE user_id=1")}
        id4 = helpers.mail_row(c, self.r4)["id"]; id5 = helpers.mail_row(c, self.r5)["id"]
        self.assertNotIn(id4, rows)                                   # prečítaný bez pravidla → žiadny návrh
        self.assertNotIn(self.id2, rows); self.assertNotIn(self.id3, rows)
        self.assertEqual((rows[id5]["action"], rows[id5]["status"]), ("none", "pending"))   # neprečítaný → none
        self.assertEqual((rows[self.id1]["action"], rows[self.id1]["status"]), ("none", "pending"))
        self.assertEqual(n, 2)
        self.assertEqual(autoproc.propose_new(c, 1), 0)               # idempotentné
        # sync: mail 5 prečítaný na serveri (\Seen) → unread=0 + návrh 'none' dismissed; mail 1 ostáva pending
        sync_mod._resync_flags(c, ACC, {5: "\\Seen", 1: ""})
        self.assertEqual(helpers.mail_row(c, self.r5)["unread"], 0)
        st = {r["email_id"]: r["status"] for r in c.execute("SELECT email_id, status FROM mail_proposals WHERE user_id=1")}
        self.assertEqual((st[id5], st[self.id1]), ("dismissed", "pending"))
        self.assertEqual(autoproc.dismiss_none(c, 1, id5), 0)        # už zahodený → 0

    # ── T15.5 ──
    def test_t15_5_users_and_shared_hidden(self):
        c = self.conn
        c.execute("INSERT OR REPLACE INTO users(id, name, email, created_at) VALUES (1, 'Bono Test', 'b@x.test', '')")
        c.execute("INSERT OR REPLACE INTO users(id, name, email, created_at) VALUES (2, 'Druhy User', 'd@x.test', '')")
        c.commit()
        u = counts.users_map(c, 1)
        self.assertEqual(set(u) >= {"me", "1", "2"}, True)
        self.assertEqual((u["me"]["name"], u["me"]["init"], u["2"]["init"]), ("Bono Test", "BT", "DU"))
        self.assertEqual(counts.users_map(c, 2)["me"]["name"], "Druhy User")
        cnt, _ = _counts(c)
        self.assertEqual(cnt["shared"], 0)
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        stub = """
          const COUNTS = __COUNTS__; const SETTINGS = {window_days: 90}; const CASES = []; const DRAFTS = []; const EVENTS = [];
          const MAILS = [{id:'1', unread:true, ai_kind:'do', priority:'high', handled:false, replied:false, acct:'a'},
                         {id:'2', unread:false, ai_kind:'do', priority:'act', handled:true, replied:false, acct:'a'},
                         {id:'3', unread:false, ai_kind:'wait', priority:'act', handled:false, replied:false, acct:'a'}];
          const TASKS = {today: [], week: [], later: [__SHARED__]};
          const state = {view: 'respond', account: null, filter: 'all'};
          const window = globalThis; const toast = () => {}; const esc = s => s;
          const viewList = (t, s, l) => JSON.stringify({t, s, n: l.length});
          globalThis.state = state; globalThis.MAILS = MAILS; globalThis.TASKS = TASKS; globalThis.CASES = CASES;
          globalThis.COUNTS = COUNTS; globalThis.SETTINGS = SETTINGS; globalThis.viewList = viewList; globalThis.toast = toast;
          __JS__
          const views = [{id:'triage', count: 3}, {id:'respond', count: 2}, {id:'waiting', count: 1}, {id:'shared', count: ''},
                         {id:'archive', count: ''}, {id:'trash', count: ''}, {id:'settings', count: ''}];
          Counts.applyRail(views);
          const v = Object.fromEntries(views.map(x => [x.id, x.count]));
          const respondView = JSON.parse(Counts.view('respond')), btnDone = Counts.doneBtn(MAILS[1]);
          Counts.afterDone('undone', MAILS[1]);
          console.log(JSON.stringify({ids: views.map(x => x.id), v, respondView,
                                      btn: !!Counts.doneBtn(MAILS[0]), btnDone, afterUndone: Counts.nums.respond(),
                                      tri: Counts.triageSub(MAILS, 90), title: views[0].title}));
        """
        with open(os.path.join(ROOT, "ui", "counts.js"), encoding="utf-8") as f:
            js_src = f.read()
        def run(shared_tasks):
            src = stub.replace('__COUNTS__', json.dumps(cnt)).replace('__SHARED__', shared_tasks).replace('__JS__', js_src)
            p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + src], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout.strip().splitlines()[-1])
        out = run("")
        self.assertNotIn("shared", out["ids"])                                   # Zdieľané skryté pri 0
        self.assertEqual((out["v"]["triage"], out["v"]["respond"], out["v"]["waiting"]), (1, 1, 1))
        self.assertEqual((out["v"]["archive"], out["v"]["trash"]), (cnt["archive"], cnt["trash"]))
        self.assertEqual(out["respondView"]["n"], 1); self.assertIn("bez ✔ Hotovo", out["respondView"]["s"])
        self.assertTrue(out["btn"]); self.assertEqual(out["btnDone"], "")
        self.assertEqual(out["afterUndone"], 2)                                  # undone → späť medzi otvorené
        self.assertIn("okno sťahovania 90 dní", out["tri"]); self.assertIn("bez AI verdiktu", out["tri"])
        self.assertIn("Neprečítané", out["title"])
        out2 = run("{id:'t1', shared:'2', owner:'me'}")
        self.assertIn("shared", out2["ids"]); self.assertEqual(out2["v"]["shared"], 1)

    # ── T15.6 ──
    def test_t15_6_handle_post(self):
        h = _H(1)
        self.assertTrue(actions_done.handle_post(h, "/api/action", {"type": "done", "id": self.r1}))
        self.assertEqual((h.out[0], h.out[1]["ok"], h.out[1]["handled"]), (200, True, True))
        self.assertTrue(actions_done.handle_post(h, "/api/action", {"type": "undone", "id": self.r1}))
        self.assertEqual((h.out[0], h.out[1]["handled"]), (200, False))
        self.assertTrue(actions_done.handle_post(h, "/api/action", {"type": "done", "id": self.r6}))
        self.assertEqual(h.out[0], 404)                                           # cudzí mail
        self.assertTrue(actions_done.handle_post(h, "/api/action", {"type": "done", "id": "abc"}))
        self.assertEqual(h.out[0], 400)
        self.assertFalse(actions_done.handle_post(h, "/api/action", {"type": "mark_read", "id": self.r1}))   # ostatné → app.py
        self.assertFalse(actions_done.handle_post(h, "/api/batch", {"action": "archive", "ids": [1]}))
        self.assertTrue(actions_done.handle_post(h, "/api/batch", {"action": "done", "ids": [self.r1, self.r3]}))
        self.assertEqual((h.out[0], h.out[1]["affected"]), (200, 2))
        self.assertTrue(actions_done.handle_post(h, "/api/batch", {"action": "done", "ids": []}))
        self.assertEqual(h.out[0], 400)
        cnt, _ = _counts(self.conn)
        self.assertEqual((cnt["respond"], cnt["waiting"]), (1, 0))

    # ── T15.7 ──
    def test_t15_7_scripts_dry_run_no_change(self):
        from src.store import db_schema_sent as sent_db
        c = self.conn
        autoproc.propose_new(c, 1)
        c.execute("UPDATE emails SET unread=0 WHERE rowid=?", (self.r1,)); c.commit()   # pending none nad prečítaným
        sent_db.upsert_imap(c, {"user_id": 1, "account_id": ACC, "message_id": "<s@x>", "raw_uid": 9, "folder": "Sent",
                                "origin": "client", "thread_ref": self.id2, "from_addr": "t@x", "to_addr": "partner@firma.test",
                                "cc_addr": "", "subject": "Re: Dopyt B", "date": "", "ts": 1_700_000_900, "flags": ""})
        c.commit()
        snap = lambda: [tuple(r) for t in ("mail_proposals", "decisions", "audit_log") for r in c.execute(f"SELECT * FROM {t}")]   # noqa: E731
        before = snap()
        env = dict(os.environ, OFFICE_AI_NOTIFY="0", PYTHONPATH=ROOT)
        for s in ("f15_cleanup_proposals.py", "f15_mark_replied.py"):
            p = subprocess.run(["python3", os.path.join(ROOT, "scripts", s), "--db", os.environ["V6_DB_PATH"]],
                               capture_output=True, text=True, timeout=60, env=env, cwd=ROOT)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("DRY-RUN", p.stdout); self.assertIn("Nič sa nezmenilo", p.stdout)
            if s.startswith("f15_cleanup"):
                self.assertIn("nad prečítanými mailmi v Doručených: 1", p.stdout)
            else:
                self.assertIn("zapíše --apply): 1", p.stdout)
        self.assertEqual(snap(), before)


if __name__ == "__main__":
    unittest.main()
