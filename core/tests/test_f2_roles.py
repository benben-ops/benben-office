"""T3 — F2 Roly, relevancia, notifikačná matica (docs/TESTING-PROTOCOL.md T3.1–T3.5 + doplnky).
Mock engine (tests/mock_engine.py cez settings.ai.engine — žiadny claude/npx), dočasná DB, žiadna sieť,
send_telegram zachytené monkeypatchom. T3.6 (doplnok): server 8772 nad tmp kópiou DB → login → GET /api/roles."""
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
from src.ai import engine
from src.modules import policy, relevance, roles, notify_matrix, notify
from src.pipeline import triage as triage_mod
from src.api import routes_roles

ACC = "acc-roles"
U = 1
MOCK_ENGINE = "python3 tests/mock_engine.py"


class FakeHandler:
    def __init__(self, user, path):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


def _get(user, path):
    h = FakeHandler(user, path)
    assert routes_roles.handle_get(h, path.split("?")[0])
    return h.sent


def _post(user, path, payload):
    h = FakeHandler(user, path)
    assert routes_roles.handle_post(h, path, payload)
    return h.sent


class T3Roles(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t3")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=U, email="ja@firma.test")
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhý', 'druhy@test.local', '', 'user')")
        self.conn.commit()
        self.admin = {"id": U, "role": "admin", "email": "a@b"}
        self.user2 = {"id": 2, "role": "user", "email": "druhy@test.local"}
        # mock engine cez kópiu settings (settings.json sa nemení) + počítadlo volaní engine
        self._orig_settings = db.load_settings
        base = self._orig_settings()
        db.load_settings = lambda: {**base, "ai": {**base["ai"], "engine": MOCK_ENGINE}}
        self.calls = []
        self._orig_run = engine.run_claude

        def _counted(prompt, settings, **kw):
            self.calls.append(prompt)
            return self._orig_run(prompt, settings, **kw)
        engine.run_claude = _counted
        # žiadne reálne Telegram správy
        self.sent = []
        self._orig_send = notify.send_telegram

        def _fake_send(text, user_id=1, conn=None, chat_id=None):
            self.sent.append((user_id, chat_id, text))
            return True
        notify.send_telegram = _fake_send

    def tearDown(self):
        db.load_settings = self._orig_settings
        engine.run_claude = self._orig_run
        notify.send_telegram = self._orig_send
        self.conn.close()

    def _mail(self, rowid):
        return helpers.mail_row(self.conn, rowid)

    def _rel(self, msg_id, user_id=U):
        return relevance.for_email(self.conn, user_id, msg_id)

    # ── seed ─────────────────────────────────────────────────────────────────
    def test_t3_0_seed(self):
        """Seed: 3 roly, user 1 = všetky, notify_rules 3×5 s predvolenými kanálmi; idempotentné."""
        self.assertEqual([r["id"] for r in roles.list_roles(self.conn)], ["obchodnik", "spravca_shopu", "admin"])
        self.assertEqual(set(roles.role_ids_for_user(self.conn, U)), {"obchodnik", "spravca_shopu", "admin"})
        self.assertEqual(roles.role_ids_for_user(self.conn, 2), ())
        rules = notify_matrix.rules_for_user(self.conn, U)
        self.assertEqual(len(rules), 15)
        by = {(r["role_id"], r["event"]): r for r in rules}
        self.assertEqual((by[("obchodnik", "new_mail_case")]["channel"], by[("obchodnik", "new_mail_case")]["min_level"]), ("telegram", "act"))
        self.assertEqual(by[("admin", "reply_due")]["channel"], "web")
        self.assertEqual(by[("admin", "quota_warn")]["channel"], "telegram")
        self.assertEqual(roles.seed(self.conn), 0)
        self.assertEqual(notify_matrix.seed(self.conn), 0)
        self.assertIn("Obchodník: dopyty zákazníkov", roles.get_role(self.conn, "obchodnik")["description"])

    # ── T3.1 ─────────────────────────────────────────────────────────────────
    def test_t3_1_relevance_and_max(self):
        """T3.1 mock engine: 1 mail → 3 mail_relevance, ai_category = max (act); prompt má ## Roly; návrh policy."""
        rid = helpers.seed_mail(self.conn, ACC, 101, user_id=U, unread=1, from_addr="klient@zakaznik.test",
                                subject="Dopyt na ponuku", body="Dobrý deň, prosím o cenovú ponuku na 20 ks.")
        n = triage_mod.run_triage()
        self.assertEqual(n, 1)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("## Roly", self.calls[0])
        self.assertIn("- `obchodnik` — Obchodník", self.calls[0])
        m = self._mail(rid)
        rel = self._rel(m["id"])
        self.assertEqual({k: v["level"] for k, v in rel.items()}, {"obchodnik": "act", "spravca_shopu": "info", "admin": "noise"})
        self.assertEqual(m["ai_category"], "act")          # max cez roly (mock priority = info)
        self.assertEqual(m["ai_done"], 1)
        self.assertEqual(m["ai_verdict"], "mock verdikt #0")
        # neznámy odosielateľ → návrh policy (act → watch), len raz
        props = policy.list_proposals(self.conn, U)
        self.assertEqual(len(props), 1)
        self.assertEqual((props[0]["key"], props[0]["verdict"]), ("email:klient@zakaznik.test", "watch"))
        self.assertEqual(triage_mod.run_triage(), 0)        # ai_done=1 → nič, engine sa nevolá
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(policy.list_proposals(self.conn, U)), 1)

    def test_t3_1b_roles_subset_and_prompt_without_placeholder(self):
        """Relevancia sa berie len pre roly usera; šablóna bez {{ROLES}} (admin override) dostane sekciu Roly."""
        roles.assign(self.conn, U, ["admin"])
        self.conn.commit()
        rid = helpers.seed_mail(self.conn, ACC, 102, user_id=U, from_addr="x@y.test", body="telo")
        tpl = "Skús.\n{{LEARNING}}\n## Vstup\n{{EMAILS}}\n## Výstup"
        prompt = triage_mod.build_prompt(tpl, [self._mail(rid)], "", roles.roles_for_user(self.conn, U))
        self.assertIn("## Roly", prompt)
        self.assertIn("- `admin` — Admin", prompt)
        self.assertNotIn("obchodnik", prompt)
        self.assertLess(prompt.find("## Roly"), prompt.find("## Vstup"))
        triage_mod.run_triage()
        m = self._mail(rid)
        self.assertEqual(list(self._rel(m["id"])), ["admin"])
        self.assertEqual(m["ai_category"], "noise")         # jediná rola admin → mock noise
        self.assertEqual(policy.list_proposals(self.conn, U)[0]["verdict"], "noise")
        # parse_ai ignoruje cudzie roly a neplatné úrovne
        self.assertEqual(relevance.parse_ai({"admin": {"level": "HIGH"}, "cudzia": {"level": "crit"}, "obchodnik": "zle"}, ("admin", "obchodnik")),
                         {"admin": {"level": "high", "reason": ""}})

    # ── T3.2 ─────────────────────────────────────────────────────────────────
    def test_t3_2_policy_noise_skips_engine(self):
        """T3.2 policy noise|block → engine nevolaný (0), ai_analysis='policy:<v>', kategória noise, apply_verdict (label)."""
        policy.set_policy(self.conn, U, "domain:newsletter.test", "noise")
        policy.set_policy(self.conn, U, "email:spam@zly.test", "block")
        self.conn.commit()
        r1 = helpers.seed_mail(self.conn, ACC, 201, user_id=U, from_addr="news@newsletter.test", body="akcia -50 %")
        r2 = helpers.seed_mail(self.conn, ACC, 202, user_id=U, from_addr="spam@zly.test", body="vyhral si")
        self.assertEqual(triage_mod.run_triage(), 2)
        self.assertEqual(len(self.calls), 0)
        m1, m2 = self._mail(r1), self._mail(r2)
        self.assertEqual((m1["ai_analysis"], m1["ai_category"], m1["ai_done"], m1["policy_verdict"]), ("policy:noise", "noise", 1, "noise"))
        self.assertEqual((m2["ai_analysis"], m2["ai_category"], m2["ai_done"], m2["policy_verdict"]), ("policy:block", "noise", 1, "block"))
        self.assertEqual(self._rel(m1["id"]), {})
        self.assertEqual(policy.list_proposals(self.conn, U), [])            # známy odosielateľ → žiadny návrh
        self.assertEqual(policy.get_policy(self.conn, U, "domain:newsletter.test")["hits"], 1)   # apply_verdict label
        self.assertEqual(m1["folder"], "INBOX")                                # label = nič nevykonať
        # mix: 1 policy + 1 AI → engine 1×, oba ai_done
        r3 = helpers.seed_mail(self.conn, ACC, 203, user_id=U, from_addr="p@partner.test", body="ahoj")
        r4 = helpers.seed_mail(self.conn, ACC, 204, user_id=U, from_addr="news2@newsletter.test", body="zľava")
        self.assertEqual(triage_mod.run_triage(), 2)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((self._mail(r3)["ai_done"], self._mail(r4)["ai_analysis"]), (1, "policy:noise"))

    # ── T3.3 ─────────────────────────────────────────────────────────────────
    def _watched_case(self, key, kind="domain"):
        db.upsert_case(self.conn, key, {"kind": kind, "watched": 1, "blocked": 0}, user_id=U)
        self.conn.commit()

    def test_t3_3_notify_matrix(self):
        """T3.3 notifikácia len roli s ≥ min_level (send_telegram zachytené), chat_id per user, bez AI súhrnu."""
        db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": "111"}, U)
        self._watched_case("zakaznik.test")
        self._watched_case("noise.test")
        now = int(time.time())
        r1 = helpers.seed_mail(self.conn, ACC, 301, user_id=U, from_addr="k@zakaznik.test", subject="Objednávka", body="x", ts=now)
        r2 = helpers.seed_mail(self.conn, ACC, 302, user_id=U, from_addr="n@noise.test", subject="Newsletter", body="x", ts=now)
        m1, m2 = self._mail(r1), self._mail(r2)
        relevance.set_many(self.conn, m1["id"], U, {"obchodnik": {"level": "act", "reason": "objednávka"}, "admin": {"level": "noise"}})
        relevance.set_many(self.conn, m2["id"], U, {"obchodnik": {"level": "info"}, "spravca_shopu": {"level": "noise"}, "admin": {"level": "noise"}})
        self.conn.execute("UPDATE emails SET ai_done=1, ai_category='act' WHERE rowid=?", (r1,))
        self.conn.execute("UPDATE emails SET ai_done=1, ai_category='info' WHERE rowid=?", (r2,))
        self.conn.commit()
        pending = notify.pending_cases(self.conn, U)
        self.assertEqual(set(pending), {"zakaznik.test", "noise.test"})
        self.assertEqual(pending["zakaznik.test"]["email_ids"], [m1["id"]])
        # (1) act pre obchodníka → 1 správa na chat 111 usera 1
        self.assertTrue(notify.notify_case(U, "zakaznik.test", pending["zakaznik.test"], None))
        self.assertEqual(len(self.sent), 1)
        uid, chat, text = self.sent[0]
        self.assertEqual((uid, chat), (U, "111"))
        self.assertIn("zakaznik.test", text); self.assertIn("Objednávka", text); self.assertIn("úroveň act", text)
        self.assertNotIn("Súhrn:", text)
        # (2) všetky roly pod min_level (info/noise) → nič sa nepošle, dedup sa zapíše (neopakuje sa)
        notify.notify_case(U, "noise.test", pending["noise.test"], None)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(notify.pending_cases(self.conn, U), {})
        # (3) recipients(): user 2 s rolou admin + chat 222 — dostane len keď admin relevancia ≥ act
        roles.assign(self.conn, 2, ["admin"]); db.set_settings(self.conn, {"notify.telegram_chat_id": "222"}, 2)
        self.conn.commit()
        rc = notify_matrix.recipients(self.conn, "new_mail_case", "act", {"obchodnik": "act", "admin": "noise"})
        self.assertEqual(rc, [(U, "telegram", "111")])
        rc = notify_matrix.recipients(self.conn, "new_mail_case", "act", {"obchodnik": "act", "admin": "high"})
        self.assertEqual(rc, [(U, "telegram", "111"), (2, "telegram", "222")])
        self.assertEqual(notify_matrix.recipients(self.conn, "new_mail_case", "act", {"admin": "high"}, user_ids=[U]), [(U, "telegram", "111")])
        # (4) kanál none / min_level vyšší → vynechané; reply_due → web
        notify_matrix.set_rule(self.conn, 2, "admin", "new_mail_case", channel="none")
        self.assertEqual(notify_matrix.recipients(self.conn, "new_mail_case", "crit", {"admin": "crit"}, user_ids=[2]), [])
        notify_matrix.set_rule(self.conn, U, "obchodnik", "new_mail_case", min_level="high")
        self.assertEqual(notify_matrix.recipients(self.conn, "new_mail_case", "act", {"obchodnik": "act"}, user_ids=[U]), [])
        self.assertEqual(notify_matrix.recipients(self.conn, "reply_due", "act", {"obchodnik": "act"}, user_ids=[U]), [(U, "web", None)])
        # (5) include_summary=1 → súhrn v texte; watch policy → event new_mail_watch
        analysis = {"ok": True, "cached": False, "analyzed": 1, "result": {"summary": "TAJNÝ SÚHRN", "recommendation": "odpovedať"}}
        info = dict(pending["zakaznik.test"], level="act")
        text, _ = notify.build_case_message(self.conn, U, "zakaznik.test", info, analysis)
        self.assertNotIn("TAJNÝ SÚHRN", text)
        db.set_settings(self.conn, {"notify.include_summary": "1"}, U)
        text, _ = notify.build_case_message(self.conn, U, "zakaznik.test", info, analysis)
        self.assertIn("TAJNÝ SÚHRN", text)
        policy.set_policy(self.conn, U, "domain:zakaznik.test", "watch", source="star"); self.conn.commit()
        ev, lvl, per = notify.case_event_and_levels(self.conn, U, "zakaznik.test", pending["zakaznik.test"])
        self.assertEqual((ev, lvl, per), ("new_mail_watch", "act", {"obchodnik": "act", "admin": "noise"}))
        # notify.enabled=0 → nič
        db.set_settings(self.conn, {"notify.enabled": "0"}, U)
        self.assertFalse(notify.notify_case(U, "zakaznik.test", pending["zakaznik.test"], None))
        self.assertEqual(len(self.sent), 1)

    # ── T3.4 ─────────────────────────────────────────────────────────────────
    def test_t3_4_triage_processes_read_mail(self):
        """T3.4 triage spracuje aj unread=0 (ai_done=0); strop cap_per_run sa zachová."""
        r_read = helpers.seed_mail(self.conn, ACC, 401, user_id=U, flags="\\Seen", from_addr="a@b.test", body="prečítaný")
        r_new = helpers.seed_mail(self.conn, ACC, 402, user_id=U, unread=1, from_addr="c@d.test", body="nový")
        self.assertEqual(self._mail(r_read)["unread"], 0)
        self.assertEqual(triage_mod.run_triage(limit=1), 1)          # cap 1 → najnovší (402), druhý odložený
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM emails WHERE ai_done=0").fetchone()[0], 1)
        self.assertEqual(triage_mod.run_triage(), 1)
        m = self._mail(r_read)
        self.assertEqual((m["ai_done"], m["unread"]), (1, 0))
        self.assertEqual(len(self._rel(m["id"])), 3)
        self.assertEqual(len(self.calls), 2)

    # ── T3.5 ─────────────────────────────────────────────────────────────────
    def test_t3_5_owner_scoping_and_endpoints(self):
        """T3.5 user 2 nevidí roly/relevancie user 1; admin CRUD + assign + audit; notify_rules len vlastné roly."""
        rid = helpers.seed_mail(self.conn, ACC, 501, user_id=U, from_addr="k@z.test", body="x")
        msg_id = self._mail(rid)["id"]
        relevance.set_many(self.conn, msg_id, U, {"obchodnik": {"level": "high", "reason": "r"}}); self.conn.commit()
        self.assertEqual(relevance.for_email(self.conn, 2, msg_id), {})
        code, body = _get(self.user2, f"/api/relevance?email_id={rid}")
        self.assertEqual(code, 404)
        code, body = _get(self.admin, f"/api/relevance?email_id={rid}")
        self.assertEqual((code, body["relevance"]["obchodnik"]["level"]), (200, "high"))
        code, body = _get(self.admin, f"/api/relevance?email_id={msg_id}")
        self.assertEqual(code, 200)
        code, body = _get(self.user2, "/api/roles")
        self.assertEqual((code, body["my_roles"], body["is_admin"]), (200, [], False))
        self.assertNotIn("assignments", body); self.assertNotIn("users", body)
        code, body = _get(self.admin, "/api/roles")
        self.assertEqual(sorted(body["assignments"]["1"]), ["admin", "obchodnik", "spravca_shopu"])
        self.assertEqual([u["id"] for u in body["users"]], [1, 2])
        # user 2 nesmie CRUD
        self.assertEqual(_post(self.user2, "/api/roles/save", {"id": "x", "description": "y"})[0], 403)
        self.assertEqual(_post(self.user2, "/api/roles/assign", {"user_id": 2, "role_ids": ["admin"]})[0], 403)
        # admin: nová rola, priradenie userovi 2 (+ seed matice), úprava popisu, mazanie
        code, body = _post(self.admin, "/api/roles/save", {"id": "Uctovnik", "name": "Účtovník", "description": "Účtovník: faktúry, DPH"})
        self.assertEqual((code, body["role"]["id"]), (200, "uctovnik"))
        self.assertEqual(_post(self.admin, "/api/roles/save", {"id": "zlé id!", "description": "x"})[0], 400)
        self.assertEqual(_post(self.admin, "/api/roles/save", {"id": "prazdna", "description": ""})[0], 400)
        code, body = _post(self.admin, "/api/roles/assign", {"user_id": 2, "role_ids": ["uctovnik", "admin"]})
        self.assertEqual((code, body["added"]), (200, ["admin", "uctovnik"]))
        self.assertEqual(set(roles.role_ids_for_user(self.conn, 2)), {"uctovnik", "admin"})
        self.assertEqual(len(notify_matrix.rules_for_user(self.conn, 2)), 10)
        self.conn.commit()   # rules_for_user dopĺňa defaulty (zápis) — neblokovať spojenie routy
        self.assertEqual(_post(self.admin, "/api/roles/assign", {"user_id": 2, "role_ids": ["neexistuje"]})[0], 400)
        code, body = _get(self.user2, "/api/roles")
        self.assertEqual(sorted(body["my_roles"]), ["admin", "uctovnik"])
        # matica: user 2 smie meniť len vlastné roly
        code, body = _post(self.user2, "/api/notify_rules", {"rules": [{"role_id": "obchodnik", "event": "new_mail_case", "channel": "none"}]})
        self.assertEqual(code, 400)
        code, body = _post(self.user2, "/api/notify_rules", {"rules": [{"role_id": "uctovnik", "event": "new_mail_case", "channel": "web", "min_level": "high"}], "include_summary": True})
        self.assertEqual(code, 200)
        r = [x for x in body["rules"] if x["role_id"] == "uctovnik" and x["event"] == "new_mail_case"][0]
        self.assertEqual((r["channel"], r["min_level"], body["include_summary"]), ("web", "high", True))
        self.assertEqual(_post(self.user2, "/api/notify_rules", {"rules": [{"role_id": "uctovnik", "event": "zla", "channel": "web"}]})[0], 400)
        code, body = _get(self.user2, "/api/notify_rules")
        self.assertEqual((code, len(body["rules"])), (200, 10))
        code, body = _post(self.admin, "/api/roles/delete", {"id": "uctovnik"})
        self.assertEqual((code, body["deleted"]), (200, 1))
        self.assertEqual(roles.role_ids_for_user(self.conn, 2), ("admin",))
        self.assertEqual(_post(self.admin, "/api/roles/delete", {"id": "uctovnik"})[0], 404)
        acts = [a["action"] for a in helpers.audit_rows(self.conn)]
        for a in ("role_save", "role_assign", "notify_rules_set", "role_delete"):
            self.assertIn(a, acts)

    def test_t3_5b_serialize_has_relevance(self):
        from src.api import serialize
        rid = helpers.seed_mail(self.conn, ACC, 601, user_id=U, from_addr="k@z.test", body="x")
        msg_id = self._mail(rid)["id"]
        relevance.set_many(self.conn, msg_id, U, {"admin": {"level": "crit", "reason": "DNS"}}); self.conn.commit()
        m = [x for x in serialize.mails_json(self.conn, U) if x["id"] == str(rid)][0]
        self.assertEqual(m["relevance"], {"admin": {"level": "crit", "reason": "DNS"}})
        self.assertEqual(serialize.mail_detail(self.conn, rid, U)["relevance"]["admin"]["level"], "crit")
        self.assertEqual(serialize.mail_detail(self.conn, rid, 2), None)
        m2 = [x for x in serialize.mails_json(self.conn, U) if x["id"] == str(rid)]
        self.assertEqual(len(m2), 1)


class T3Server(unittest.TestCase):
    """T3.6 (doplnok): server na 8772 nad tmp kópiou produkčnej DB → login → GET /api/roles, /api/notify_rules, /roles.js."""
    PORT = 8772

    def _http(self, path, data=None, cookie=None):
        url = f"http://127.0.0.1:{self.PORT}{path}"
        req = urllib.request.Request(url, method="POST" if data is not None else "GET")
        if data is not None:
            req.add_header("Content-Type", "application/json")
            req.add_header("Origin", f"http://127.0.0.1:{self.PORT}")   # V6 F5b: POST vyžaduje same-origin
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(req, data=json.dumps(data).encode() if data is not None else None, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}"), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def test_t3_6_server_roles_endpoint(self):
        helpers.redirect_audit_log()
        path = helpers.tmp_db("t3-server", from_prod=True)
        conn = helpers.init_db_isolated()
        from src.modules import auth
        email, pw = "t3-tester@test.local", "t3-heslo-1234567"
        self.assertTrue(auth.register("T3 Tester", email, pw, by_admin_user_id=1).get("ok"))
        conn.close()
        env = {**os.environ, "V6_DB_PATH": path, "V6_TEST_PORT": str(self.PORT)}
        proc = subprocess.Popen([sys.executable, "-m", "src.api.app"], cwd=helpers.BASE_DIR, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            for _ in range(60):
                try:
                    self._http("/api/health"); break
                except (urllib.error.URLError, ConnectionError, OSError):
                    if proc.poll() is not None:
                        self.fail("server skončil predčasne:\n" + (proc.stdout.read() or "")[-2000:])
                    time.sleep(0.5)
            self.assertEqual(self._http("/api/roles")[0], 401)
            code, body, hdr = self._http("/api/auth/login", {"email": email, "password": pw})
            self.assertEqual(code, 200, body)
            sid = [v for v in hdr.get_all("Set-Cookie") or [] if v.startswith("sid=")][0].split(";")[0]
            code, body, _ = self._http("/api/roles", cookie=sid)
            self.assertEqual(code, 200, body); self.assertTrue(body["ok"])
            self.assertEqual([r["id"] for r in body["roles"]], ["obchodnik", "spravca_shopu", "admin"])
            self.assertEqual(body["my_roles"], [])                       # nový user bez rolí
            self.assertNotIn("assignments", body)                        # nie admin
            code, body, _ = self._http("/api/notify_rules", cookie=sid)
            self.assertEqual((code, body["rules"]), (200, []))
            self.assertEqual(self._http("/api/roles/save", {"id": "x", "description": "y"}, cookie=sid)[0], 403)
            code, body, _ = self._http("/api/relevance?email_id=1", cookie=sid)
            self.assertEqual(code, 404)
            req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}/roles.js", headers={"Cookie": sid})
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual(r.status, 200); self.assertIn(b"window.Roles", r.read())
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
