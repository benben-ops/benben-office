"""T18 — F4 flow a lehoty (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1 §4 + §6 F4).
Dočasná DB (tests/_tmp/t18.db), žiadna sieť mimo 127.0.0.1:0 (T18.6 in-process server), žiadny AI engine, OFFICE_AI_NOTIFY=0.
T18.1 lehota: wait mail starší než wait.days → flow_wait.overdue_set, m.overdue_wait, COUNTS.overdue_wait/wait_days; mladší nie;
      wait.days=30 (per user) → 0; ✔ Hotovo mail nie je po lehote; ZERO CHANGE Triage (id + poradie) pred/po.
T18.2 auto_close: novší mail od rovnakého from_addr uzavrie čakajúci (decisions done payload.source=auto_wait, audit actor auto_wait,
      m.handled, COUNTS.waiting −1); cudzí odosielateľ neuzavrie; novší mail z vlákna (thread_ref = id čakajúceho) uzavrie;
      2. beh = 0 (idempotentné); run_all(user_id=1) nesiaha na usera 2; hook v run.run_fetch (text) prítomný.
T18.3 vyriešený prípad + nová akčná akcia po resolved_at → compute_case_state action_pending + PRESNE 1 udalosť event:state_change
      (opakovaný výpočet nepridá); c.flow v serialize.cases; informačná (none) akcia nestačí; reopen → stav bez explicit;
      ✓ Vyriešené znova → uzavrie aj accepted/modified, stav resolved, nový resolved_at → ďalšia neskoršia akcia = nová udalosť (1).
T18.4 akcia `task` sa uzavrie po ✔ Hotovo mailu (actions_done.set_done → reconcile: note „mail vybavený"); undone → nová akcia ostáva otvorená;
      reply akcia sa Hotovo mailu neuzatvára (len task).
T18.5 node --check ui/flow.js, counts.js, app.js; Flow.chip / todayBtn / eventBtn nad stubom (bez DOM); counts.js label „Čaká sa na odpoveď".
T18.6 in-process server 127.0.0.1:0: /api/action gen_event bez cookie 401, cudzí mail 404 (ownership), /flow.js 200,
      /data.js obsahuje "overdue_wait": true a "wait_days", POST /api/settings wait.days ako bežný user → 200 + uložené.
"""
import http.client
import json
import os
import subprocess
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402
from tests.i18n_obrazovka_node import s_vrstvou  # noqa: E402 – jazyková vrstva (22. 11. 2026): prevedené súbory obrazovky volajú Tx() a I18N
from src.store import db  # noqa: E402
from src.api import serialize, counts  # noqa: E402
from src.modules import actions_done, auth, cases as cases_mod, cases_state, flow_wait  # noqa: E402

ACC = "acc-test"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = int(time.time())
D = 86400


def _counts(conn, uid=1):
    accts = serialize.accounts(conn, uid)
    ml = serialize.mails(conn, accts, uid)
    return counts.build(conn, ml, serialize.tasks(conn, uid), serialize.cases(conn, uid), uid), ml


def _set_ai(conn, rowid, kind, cat="act"):
    conn.execute("UPDATE emails SET ai_kind=?, ai_category=?, ai_done=1, ai_verdict=?, ai_confidence=0.8 WHERE rowid=?",
                 (kind, cat, f"verdikt {kind}", rowid))
    conn.commit()


def _events(conn, uid, cid):
    return conn.execute("SELECT COUNT(*) FROM audit_log WHERE user_id=? AND target=? AND action='event:state_change'",
                        (uid, cid)).fetchone()[0]


class T18Flow(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t18")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        helpers.seed_account(c, ACC, user_id=1)
        helpers.seed_account(c, "acc-other", user_id=2, email="other@example.test")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'd@x.test', '', 'user')")
        db.set_settings(c, {"notify.enabled": "0"}, 1)
        # čakajúce maily usera 1: w1 starý (12 d), w2 čerstvý (2 d), w3 starý s neskorším ✔ Hotovo; d1 = treba odpovedať
        self.w1 = helpers.seed_mail(c, ACC, 1, flags="\\Seen", from_addr="partner@firma.test", subject="Cakame A", ts=NOW - 12 * D)
        self.w2 = helpers.seed_mail(c, ACC, 2, flags="\\Seen", from_addr="iny@firma.test", subject="Cakame B", ts=NOW - 2 * D)
        self.w3 = helpers.seed_mail(c, ACC, 3, flags="\\Seen", from_addr="treti@firma.test", subject="Cakame C", ts=NOW - 20 * D)
        self.d1 = helpers.seed_mail(c, ACC, 4, flags="", from_addr="partner@firma.test", subject="Dopyt", ts=NOW - 1 * D)
        self.o1 = helpers.seed_mail(c, "acc-other", 5, user_id=2, flags="\\Seen", from_addr="x@y.test", subject="Cudzi wait", ts=NOW - 30 * D)
        for r, k in ((self.w1, "wait"), (self.w2, "wait"), (self.w3, "wait"), (self.d1, "do"), (self.o1, "wait")):
            _set_ai(c, r, k, "high" if k == "do" else "act")
        self.id = lambda rid: helpers.mail_row(c, rid)["id"]

    def tearDown(self):
        self.conn.close()

    # ── T18.1 lehota ──
    def test_t18_1_overdue(self):
        c = self.conn
        self.assertEqual(flow_wait.wait_days(c, 1), 7)
        actions_done.set_done(self.w3, 1, "done", conn=c); c.commit()
        over = flow_wait.overdue_set(c, 1)
        self.assertEqual(over, {self.id(self.w1)})                     # w2 mladší, w3 ✔ Hotovo, d1 nie je wait
        cnt, ml = _counts(c)
        m = {x["id"]: x for x in ml}
        self.assertTrue(m[str(self.w1)]["overdue_wait"]); self.assertFalse(m[str(self.w2)]["overdue_wait"])
        self.assertFalse(m[str(self.w3)]["overdue_wait"]); self.assertFalse(m[str(self.d1)]["overdue_wait"])
        self.assertEqual((cnt["overdue_wait"], cnt["wait_days"], cnt["waiting"], cnt["waiting_total"]), (1, 7, 2, 3))
        snap = [x["id"] for x in ml]
        db.set_settings(c, {"wait.days": "30"}, 1)                     # per user: user 2 ostáva na 7
        self.assertEqual(flow_wait.overdue_set(c, 1), set())
        self.assertEqual(flow_wait.wait_days(c, 2), 7)
        self.assertEqual(flow_wait.overdue_set(c, 2), {self.id(self.o1)})
        db.set_settings(c, {"wait.days": "abc"}, 1)                    # neplatné → predvolené 7
        self.assertEqual(flow_wait.wait_days(c, 1), 7)
        cnt2, ml2 = _counts(c)
        self.assertEqual([x["id"] for x in ml2], snap)                 # ZERO CHANGE Triage: id + poradie
        self.assertEqual(cnt2["wait_days"], 7)

    # ── T18.2 auto-uzavretie ──
    def test_t18_2_auto_close(self):
        c = self.conn
        cnt0, _ = _counts(c)
        self.assertEqual(cnt0["waiting"], 3)
        cand = flow_wait.candidates(c, 1)                                   # d1 (partner@, 1 d) je novší než w1 (partner@, 12 d)
        self.assertEqual([(w["rowid"], n["id"]) for w, n in cand], [(self.w1, self.id(self.d1))])
        # dry-run nič nezapíše
        n_dec = c.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        flow_wait.auto_close(c, 1, dry_run=True)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM decisions").fetchone()[0], n_dec)
        # ostrý beh cez run_all (len user 1)
        res = flow_wait.run_all(user_id=1)
        self.assertEqual(res, {1: 1})
        dec = c.execute("SELECT type, payload FROM decisions WHERE user_id=1 AND email_id=?", (self.id(self.w1),)).fetchone()
        self.assertEqual(dec["type"], "done")
        pl = json.loads(dec["payload"])
        self.assertEqual((pl["source"], pl["by_email_id"], pl["match"]), ("auto_wait", self.id(self.d1), "odosielateľ"))
        self.assertEqual(len(helpers.audit_rows(c, action="done", target=self.id(self.w1))), 1)
        self.assertEqual(helpers.audit_rows(c, action="done", target=self.id(self.w1))[0]["actor"], "auto_wait")
        cnt1, ml1 = _counts(c)
        self.assertEqual(cnt1["waiting"], 2)
        self.assertTrue({x["id"]: x for x in ml1}[str(self.w1)]["handled"])
        self.assertEqual(flow_wait.run_all(user_id=1), {1: 0})                       # idempotentné
        self.assertEqual(c.execute("SELECT COUNT(*) FROM decisions WHERE user_id=2").fetchone()[0], 0)   # user 2 nedotknutý
        # cudzí odosielateľ neuzavrie w2 (iny@): nový mail od partner@ nemá vzťah
        helpers.seed_mail(c, ACC, 6, flags="", from_addr="partner@firma.test", subject="Dalsi od partnera", ts=NOW - 3600)
        self.assertEqual(flow_wait.run_all(user_id=1), {1: 0})
        # vlákno: nový mail od inej adresy, thread_ref = id čakajúceho w2 → uzavrie
        r7 = helpers.seed_mail(c, ACC, 7, flags="", from_addr="kolega@firma.test", subject="Re: Cakame B", ts=NOW - 1800)
        c.execute("UPDATE emails SET thread_ref=? WHERE rowid=?", (self.id(self.w2), r7)); c.commit()
        self.assertEqual(flow_wait.run_all(user_id=1), {1: 1})
        pl2 = json.loads(c.execute("SELECT payload FROM decisions WHERE user_id=1 AND email_id=?", (self.id(self.w2),)).fetchone()["payload"])
        self.assertEqual((pl2["match"], pl2["by_email_id"]), ("vlákno", self.id(r7)))
        # starší mail od odosielateľa (ts < čakajúci) neuzatvára w3
        helpers.seed_mail(c, ACC, 8, flags="\\Seen", from_addr="treti@firma.test", subject="Stary", ts=NOW - 40 * D)
        self.assertEqual(flow_wait.run_all(user_id=1), {1: 0})
        self.assertEqual(_counts(c)[0]["waiting"], 1)
        # user 2 cez run_all() bez user_id (všetci): o1 bez novšieho mailu → 0
        self.assertEqual(flow_wait.run_all(), {1: 0, 2: 0})
        src = open(os.path.join(ROOT, "src", "pipeline", "run.py"), encoding="utf-8").read()
        self.assertIn("flow_wait", src.split("def run_fetch")[1].split("def run_sync")[0])   # hook po fetch

    # ── T18.3 Vyriešené vs. neskoršie akcie ──
    def test_t18_3_resolved_vs_actions(self):
        c = self.conn
        cid = "firma.test"
        cases_mod.watch_case(cid, 1)
        db.add_case_action(c, 1, cid, self.id(self.w2), "reply", "pred vyriešením")
        c.commit()
        self.assertEqual(cases_mod.compute_case_state(c, cid, "domain", 1), "action_pending")
        r = cases_mod.resolve_case(cid, 1)
        self.assertEqual((r["state"], r["actions_closed"]), ("resolved", 1))
        case = db.get_case(c, cid, 1)
        self.assertTrue(case["resolved_at"])
        self.assertEqual(cases_mod.compute_case_state(c, cid, "domain", 1), "resolved")
        ev0 = _events(c, 1, cid)
        # informačná akcia po vyriešení nestačí
        db.add_case_action(c, 1, cid, self.id(self.d1), "none", "info"); c.commit()
        self.assertEqual(cases_mod.compute_case_state(c, cid, "domain", 1), "resolved")
        self.assertEqual(_events(c, 1, cid), ev0)
        # akčná akcia po resolved_at → action_pending + 1 udalosť
        time.sleep(0.01)
        db.add_case_action(c, 1, cid, self.id(self.d1), "task", "nová po vyriešení"); c.commit()
        self.assertEqual(cases_mod.compute_case_state(c, cid, "domain", 1), "action_pending")
        self.assertEqual(_events(c, 1, cid), ev0 + 1)
        for _ in range(3):
            cases_mod.compute_case_state(c, cid, "domain", 1)
        self.assertEqual(_events(c, 1, cid), ev0 + 1)                     # idempotentné
        cs = {x["id"]: x for x in serialize.cases(c, 1)}[cid]
        self.assertEqual((cs["state"], cs["flow"]["explicit_resolved"], cs["flow"]["late_actions"]), ("action_pending", True, 1))
        self.assertEqual(cs["flow"]["resolved_at"], case["resolved_at"])
        self.assertEqual(_events(c, 1, cid), ev0 + 1)                     # serialize nepridá ďalšiu
        # reopen → explicit stav zrušený, resolved_at NULL
        r = cases_mod.reopen_case(cid, 1)
        self.assertEqual(r["state"], "action_pending")
        self.assertFalse(db.get_case(c, cid, 1)["state"])
        self.assertEqual({x["id"]: x for x in serialize.cases(c, 1)}[cid]["flow"]["explicit_resolved"], False)
        # Vyriešené znova: uzavrie aj accepted/modified, nový resolved_at
        aid = c.execute("SELECT id FROM case_actions WHERE case_id=? AND kind='task'", (cid,)).fetchone()["id"]
        db.set_case_action(c, aid, 1, "accepted")
        time.sleep(0.01)
        r = cases_mod.resolve_case(cid, 1)
        self.assertEqual((r["state"], r["actions_closed"]), ("resolved", 2))   # task (accepted) + none (pending)
        self.assertEqual(cases_mod.compute_case_state(c, cid, "domain", 1), "resolved")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM case_actions WHERE case_id=? AND status IN ('pending','accepted','modified')", (cid,)).fetchone()[0], 0)
        # ďalšia neskoršia akčná akcia po novom resolved_at → nová udalosť (presne 1)
        time.sleep(0.01)
        db.add_case_action(c, 1, cid, None, "event", "odporúčanie"); c.commit()
        self.assertEqual(cases_mod.compute_case_state(c, cid, "domain", 1), "action_pending")
        self.assertEqual(_events(c, 1, cid), ev0 + 2)
        cases_mod.compute_case_state(c, cid, "domain", 1)
        self.assertEqual(_events(c, 1, cid), ev0 + 2)
        # cudzí user nevidí: user 2 nemá prípad
        self.assertEqual(cases_state.late_actions(c, 2, cid, case["resolved_at"]), 0)

    # ── T18.4 ✔ Hotovo mailu uzavrie akciu task ──
    def test_t18_4_task_closed_by_done(self):
        c = self.conn
        cid = "firma.test"
        cases_mod.watch_case(cid, 1)
        db.add_case_action(c, 1, cid, self.id(self.d1), "task", "urob úlohu")
        db.add_case_action(c, 1, cid, self.id(self.d1), "reply", "odpovedz")
        c.commit()
        self.assertEqual(cases_mod.reconcile_case_actions(1, cid, c), 0)
        actions_done.set_done(self.d1, 1, "done", conn=c); c.commit()
        self.assertEqual(cases_mod.reconcile_case_actions(1, cid, c), 1)
        rows = {r["kind"]: r for r in c.execute("SELECT kind, status, note FROM case_actions WHERE case_id=?", (cid,))}
        self.assertEqual(rows["task"]["status"], "done"); self.assertIn("mail vybavený", rows["task"]["note"])
        self.assertEqual(rows["reply"]["status"], "pending")               # reply len cez decisions reply
        # undone → nová task akcia ostáva otvorená; auto_wait done ju uzavrie tiež (rovnaký mechanizmus decisions done)
        actions_done.set_done(self.d1, 1, "undone", conn=c); c.commit()
        db.add_case_action(c, 1, cid, self.id(self.w1), "task", "druhá"); c.commit()
        self.assertEqual(cases_mod.reconcile_case_actions(1, cid, c), 0)
        self.assertTrue(cases_state.mail_handled(c, 1, self.id(self.d1)) is False)
        flow_wait.run_all(user_id=1)                                        # w1 ← d1 (partner@) → done auto_wait
        self.assertEqual(cases_mod.reconcile_case_actions(1, cid, c), 1)
        self.assertEqual(c.execute("SELECT status FROM case_actions WHERE case_id=? AND email_id=?", (cid, self.id(self.w1))).fetchone()["status"], "done")

    # ── T18.5 JS ──
    def test_t18_5_js(self):
        import shutil
        if not shutil.which("node"):   # 17. 11. 2026: čistý systém program node nemá → test sa preskočí, nie zlyhá
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        ui = os.path.join(ROOT, "ui")
        for f in ("flow.js", "counts.js", "app.js", "index.html"):
            if f.endswith(".js"):
                r = subprocess.run(["node", "--check", os.path.join(ui, f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('src="flow.js"', open(os.path.join(ui, "index.html"), encoding="utf-8").read())
        from src.api import routes_static
        self.assertIn("/flow.js", routes_static.STATIC if hasattr(routes_static, "STATIC") else open(os.path.join(ROOT, "src", "api", "routes_static.py"), encoding="utf-8").read())
        stub = r"""
const MAILS = [{id:'1', ai_kind:'wait', handled:false, overdue_wait:true, acct:'a'}, {id:'2', ai_kind:'wait', handled:true, overdue_wait:true, acct:'a'}, {id:'3', ai_kind:'do', handled:false, overdue_wait:false, acct:'a'}];
const COUNTS = {wait_days: 9, overdue_wait: 1, waiting: 1, waiting_total: 2};
const CASES = [{id:'firma.test', flow:{explicit_resolved:true, resolved_at:'2026-11-05T10:00:00+00:00', late_actions:2}, actions:{items:[{id:5, kind:'event', email_rowid:7}]}}];
const state = {view:'none', account:null};
const esc = s => String(s);
const document = {addEventListener(){}, querySelectorAll(){ return []; }, querySelector(){ return null; }, getElementById(){ return null; }};
const window = {Cases:{mount:async()=>{}, mountDetail:async()=>{}}};
const fs = require('fs');
eval(fs.readFileSync(process.env.FLOW_JS, 'utf8'));
const F = window.Flow;
const out = {chip1: F.chip(MAILS[0]), chip2: F.chip(MAILS[1]), chip3: F.chip(MAILS[2]), today: F.todayBtn(), ev: F.eventBtn(CASES[0].actions.items[0]), evno: F.eventBtn({kind:'task', email_rowid:7}), days: F.days, n: F.overdue().length, wrapped: !!window.Cases._flow};
console.log(JSON.stringify(out));
"""
        r = subprocess.run(["node", "-e", s_vrstvou(ui) + stub], capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, FLOW_JS=os.path.join(ui, "flow.js")))
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertIn("po lehote", o["chip1"]); self.assertEqual(o["chip2"], ""); self.assertEqual(o["chip3"], "")
        self.assertIn("⌛ 1 po lehote", o["today"]); self.assertIn('data-view="waiting"', o["today"])
        self.assertIn('data-flow-event="7"', o["ev"]); self.assertEqual(o["evno"], "")
        self.assertEqual((o["days"], o["n"], o["wrapped"]), (9, 1, True))
        cj = open(os.path.join(ui, "counts.js"), encoding="utf-8").read()
        self.assertIn("label: Tx('Čaká sa na odpoveď')", cj); self.assertIn("if (d.label) v.label = d.label", cj)

    # ── T18.6 HTTP ──
    def test_t18_6_http(self):
        c = self.conn
        cases_mod.watch_case("firma.test", 1)                               # aby /data.js obsahoval CASES s c.flow
        sid1 = auth.create_session(c, 1)
        sid2 = auth.create_session(c, 2)
        c.commit()
        from src.api import app as app_mod
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start()
        try:
            def req(method, path, sid=None, body=None):
                hc = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                hdr = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
                if sid:
                    hdr["Cookie"] = f"sid={sid}"
                hc.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdr)
                r = hc.getresponse(); data = r.read(); hc.close()
                try:
                    return r.status, json.loads(data)
                except ValueError:
                    return r.status, data
            self.assertEqual(req("POST", "/api/action", body={"type": "gen_event", "id": self.w1})[0], 401)       # bez cookie
            st, js = req("POST", "/api/action", sid2, {"type": "gen_event", "id": self.w1})                        # cudzí mail
            self.assertIn(st, (403, 404)); self.assertFalse(js.get("ok"))
            st, body = req("GET", "/flow.js", sid1)                                                                # statické UI (ako /groups.js)
            self.assertEqual(st, 200); self.assertIn(b"window.Flow", body)
            st, body = req("GET", "/data.js", sid1)
            self.assertEqual(st, 200); self.assertIn(b'"overdue_wait": true', body); self.assertIn(b'"wait_days": 7', body)
            self.assertIn(b'"flow": {', body)
            st, js = req("POST", "/api/settings", sid2, {"updates": {"wait.days": "3"}})                              # bežný user
            self.assertEqual((st, js["ok"]), (200, True))
            self.assertEqual(flow_wait.wait_days(c, 2), 3)
            self.assertEqual(flow_wait.wait_days(c, 1), 7)
        finally:
            httpd.shutdown(); httpd.server_close()


if __name__ == "__main__":
    unittest.main()
