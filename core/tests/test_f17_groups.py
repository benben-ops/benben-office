"""T17 — F3 automatické skupiny (5. 11. 2026, plán plans/plan-ux-audit-sekcie-hromadne-akcie-v1 §5 + §6 F3).
Dočasná DB (tests/_tmp/t17.db), žiadna sieť mimo 127.0.0.1:0 (T17.9 in-process server), žiadny AI engine, OFFICE_AI_NOTIFY=0.
T17.1 detekcia nad syntetickou DB → skupina Objednávky s 3 adresami (policy normal/watch) + triage_hint=info; Shoptet Pay „platba za
      objednávku" zostáva mimo; prah 20 mailov / 3 dni (15 mailov → nie; 25 mailov v 1 dni → nie); 2 prefixy rovnakého odosielateľa
      → jedna skupina; audit group_auto_create; idempotencia (2. beh = 0 nových); groups.auto=0 → run_all nič.
T17.2 limit 25 auto skupín (30 odosielateľov × 21 mailov z 3 dní → 25 + skipped_limit 5).
T17.3 preview nič nezapisuje (row count mail_groups + audit_log pred = po), zlý regex → ValueError.
T17.4 merge (pravidlá ∪, merged_into, hidden), hide/unhide, update auto → edited=1, delete auto → chyba; cudzia skupina → None/403.
T17.5 serialize.mails m.groups obsahuje id; ZERO CHANGE: snímka serialize.mails pred detekciou == snímka po detekcii bez poľa groups.
T17.6 routes_groups (stub handler): GET /api/groups 200, /api/groups/<id>/mails 200 + state, cudzie id 403, neexistujúce 404,
      POST update cudzej 403, preview 200/400, detect 200.
T17.7 learning_hints → veta v actions.get_learning_context; orchestrátor list_groups/group_set (schema, validate, exec).
T17.8 node --check ui/groups.js, app.js; groups.js navItem/chip/keyOf nad stubom (DOM-less).
T17.9 in-process server na 127.0.0.1:0 (ThreadingHTTPServer, ukončený v teste): bez cookie 401; s cookie /api/groups 200,
      /groups.js 200, cudzie /api/groups/<id>/mails 403.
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
from src.modules import actions, auth, groups, policy  # noqa: E402
from src.api import routes_groups, serialize  # noqa: E402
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


class T17Groups(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t17")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)
        helpers.seed_account(self.conn, "acc-other", user_id=2, email="other@example.test")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'd@x.test', '', 'user')")
        self.conn.commit()
        self.now = int(time.time())
        self.uid = 1000

    def tearDown(self):
        self.conn.close()

    def _mail(self, from_addr, subject, days_ago=0, user_id=1, acc=ACC, flags="\\Seen", **kw):
        self.uid += 1
        return helpers.seed_mail(self.conn, acc, self.uid, user_id=user_id, flags=flags, from_addr=from_addr, subject=subject,
                                 ts=self.now - days_ago * DAY - (self.uid % 50), **kw)

    def _seed_orders(self):
        """3 webshopy (policy normal/watch), Shoptet Pay (platba), malý webshop (10), banka (2 prefixy), 15 mailov, 25 v 1 dni."""
        c = self.conn
        policy.set_policy(c, 1, "email:obchod@example-shop.example", "watch", source="star")
        policy.set_policy(c, 1, "email:eshop@example-store.example", "normal", source="learned")
        policy.set_policy(c, 1, "email:webshop@example-company.example", "watch", source="star")
        policy.set_policy(c, 1, "email:info@shoptetpay.com", "normal", source="learned")
        c.commit()
        for i in range(25):
            self._mail("obchod@example-shop.example", f"[Example-shop.example] Objednávka 20260001{i:02d}", days_ago=i % 7, flags="" if i < 5 else "\\Seen")
        for i in range(22):
            self._mail("eshop@example-store.example", f"{'Re: ' if i % 3 else ''}Objednávka 20269001{i:02d} [Battery Predaj]", days_ago=i % 5)
        for i in range(21):
            self._mail("webshop@example-company.example", f"Nová objednávka #{1000 + i}", days_ago=i % 4)
        for i in range(24):
            self._mail("info@shoptetpay.com", f"Úspešná platba za objednávku č. 20260001{i:02d}", days_ago=i % 6)
        for i in range(10):
            self._mail("objednavky@maly.test", f"Objednávka {i}", days_ago=i)        # pod prahom
        for i in range(50):
            self._mail("b-mail@banka.test", f"{'Debet' if i % 2 else 'Stav'} na ucte (ID=0511{i:02d}/90582-1)", days_ago=i % 10)
        for i in range(15):
            self._mail("cron@server.test", f"Cron Notification - http://x.test/{i}", days_ago=i % 4)   # 15 < 20
        for i in range(25):
            self._mail("daily@jeden-den.test", f"Report {i}", days_ago=0)             # 25 mailov, 1 deň
        for i in range(22):
            self._mail("x@y.test", f"Cudzi report {i}", days_ago=i % 5, user_id=2, acc="acc-other")

    # ── T17.1 ──
    def test_t17_1_detect_orders_threshold_idempotent(self):
        self._seed_orders()
        c = self.conn
        dry = groups.detect(c, 1, dry_run=True)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM mail_groups").fetchone()[0], 0)      # dry-run nič nezapíše
        self.assertEqual(dry["order"]["n"], 25 + 22 + 21)
        res = groups.detect(c, 1, actor="sync")
        names = {g["name"]: g for g in groups.list_groups(c, 1)}
        self.assertIn("Objednávky", names)
        o = names["Objednávky"]
        self.assertEqual((o["source"], o["triage_hint"], o["icon"], o["edited"]), ("auto", "info", "🛒", 0))
        self.assertEqual(o["rules"]["senders"], ["eshop@example-store.example", "obchod@example-shop.example", "webshop@example-company.example"])
        self.assertEqual(o["rules"]["subject_regex"], "objednávk")
        self.assertTrue({"example-shop.example objednávka", "objednávka battery predaj", "nová objednávka"} <= set(o["rules"]["subject_prefixes"]))
        # Shoptet Pay nie je v Objednávkach (platba), ale má vlastnú skupinu; banka = 1 skupina s 2 prefixmi; pod prahom nič
        self.assertNotIn("info@shoptetpay.com", o["rules"]["senders"])
        by_sender = {g["rules"]["senders"][0]: g for g in names.values() if g["name"] != "Objednávky"}
        self.assertIn("info@shoptetpay.com", by_sender)
        self.assertEqual(sorted(by_sender["b-mail@banka.test"]["rules"]["subject_prefixes"]), ["debet na ucte id", "stav na ucte id"])
        self.assertTrue(by_sender["b-mail@banka.test"]["name"].endswith("– banka.test"))
        for bad in ("objednavky@maly.test", "cron@server.test", "daily@jeden-den.test", "x@y.test"):
            self.assertNotIn(bad, by_sender)
        self.assertEqual(len(names), 3)                                                        # Objednávky, shoptetpay, banka
        self.assertEqual(len(res["created"]), 3)
        self.assertEqual(len(helpers.audit_rows(c, action="group_auto_create")), 1 + 2 * 2)     # Objednávky (1) + kandidáti (create + detail)
        # match: objednávka z webshopu áno, platba nie, cudzí odosielateľ nie
        m_ok = {"from_addr": "obchod@example-shop.example", "domain": "example-shop.example", "subject": "Re: [Example-shop.example] Objednávka 2026000999"}
        self.assertTrue(groups.match(o["rules"], m_ok))
        self.assertFalse(groups.match(o["rules"], dict(m_ok, from_addr="info@shoptetpay.com", domain="shoptetpay.com")))
        self.assertFalse(groups.match(o["rules"], dict(m_ok, subject="Ohodnoťte Váš nákup")))
        # idempotencia + user 2 nič (22 mailov, ale cudzí user má vlastný beh → skupina len jeho)
        res2 = groups.detect(c, 1, actor="sync")
        self.assertEqual((len(res2["created"]), res2["covered"] > 0), (0, True))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM mail_groups WHERE user_id=1").fetchone()[0], 3)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM mail_groups WHERE user_id=2").fetchone()[0], 0)
        # run_all: groups.auto=0 → nič pre usera 2; auto zapnuté → skupina usera 2 vznikne (len jeho maily)
        db.set_settings(c, {"groups.auto": "0"}, 2)
        self.assertEqual(groups.run_all(user_id=2), {})
        db.set_settings(c, {"groups.auto": "1"}, 2)
        st = groups.run_all(user_id=2)
        self.assertEqual(st[2]["created"], 1)
        g2 = groups.list_groups(c, 2)[0]
        self.assertEqual(g2["rules"]["senders"], ["x@y.test"])
        self.assertIsNone(groups.get_group(c, 1, g2["id"]))                                     # owner-scoped
        # counts: Objednávky total 68, unread 5 (prvých 5 example-shop), open 0 (bez AI verdiktu)
        cnt = {g["name"]: g for g in groups.counts(c, 1)}
        self.assertEqual((cnt["Objednávky"]["total"], cnt["Objednávky"]["unread"], cnt["Objednávky"]["open"]), (68, 5, 0))
        ids = groups.group_mails(c, 1, o["id"], state="unread")
        self.assertEqual(len(ids), 5)
        self.assertEqual(len(groups.group_mails(c, 1, o["id"], state="all", limit=10)), 10)
        self.assertIsNone(groups.group_mails(c, 2, o["id"]))

    # ── T17.2 ──
    def test_t17_2_limit_25(self):
        for s in range(30):
            for i in range(21):
                self._mail(f"robot{s}@auto{s}.test", f"Report systému {i} - server", days_ago=i % 3)
        res = groups.detect(self.conn, 1)
        self.assertEqual((len(res["created"]), res["skipped_limit"], res["room"]), (25, 5, 0))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM mail_groups WHERE source='auto'").fetchone()[0], 25)
        res2 = groups.detect(self.conn, 1)
        self.assertEqual((len(res2["created"]), res2["skipped_limit"]), (0, 5))
        self.assertEqual(res2["auto_existing"], 25)
        # skrytá auto skupina sa počíta do limitu a jej maily zostávajú pokryté (žiadna duplicita)
        g = groups.list_groups(self.conn, 1)[0]
        groups.hide(self.conn, 1, g["id"], True); self.conn.commit()
        res3 = groups.detect(self.conn, 1)
        self.assertEqual((len(res3["created"]), res3["covered"]), (0, 25 * 21))

    # ── T17.3 ──
    def test_t17_3_preview_no_write(self):
        self._seed_orders()
        c = self.conn
        before = (c.execute("SELECT COUNT(*) FROM mail_groups").fetchone()[0], c.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])
        p = groups.preview(c, 1, {"senders": "obchod@example-shop.example, eshop@example-store.example", "subject_regex": "objednávk"})
        self.assertEqual((p["count"], p["unread"], len(p["samples"])), (47, 5, 10))
        self.assertNotIn("body", p["samples"][0])
        p2 = groups.preview(c, 1, {"domains": "banka.test", "subject_prefixes": "Stav na ucte"})
        self.assertEqual(p2["count"], 25)
        p3 = groups.preview(c, 1, {"senders": ["info@shoptetpay.com"], "has_attachment": True})
        self.assertEqual(p3["count"], 0)
        self.assertEqual(groups.preview(c, 1, {})["count"], 0)                                  # prázdne pravidlá = nič
        with self.assertRaises(Exception):
            groups.preview(c, 1, {"subject_regex": "("})
        after = (c.execute("SELECT COUNT(*) FROM mail_groups").fetchone()[0], c.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])
        self.assertEqual(before, after)

    # ── T17.4 ──
    def test_t17_4_merge_hide_update_delete(self):
        self._seed_orders()
        c = self.conn
        groups.detect(c, 1)
        names = {g["name"]: g for g in groups.list_groups(c, 1)}
        o, b = names["Objednávky"], next(g for g in names.values() if g["rules"]["senders"] == ["b-mail@banka.test"])
        u = groups.create(c, 1, "Moja", {"domains": "firma.test", "subject_regex": "faktúr"}, source="user"); c.commit()
        # merge banka → Moja: zoznamy ∪, regex OR, banka merged_into + hidden
        m = groups.merge(c, 1, u["id"], b["id"]); c.commit()
        self.assertEqual((m["rules"]["senders"], m["rules"]["domains"]), (["b-mail@banka.test"], ["firma.test"]))
        self.assertEqual(sorted(m["rules"]["subject_prefixes"]), ["debet na ucte id", "stav na ucte id"])
        bb = groups.get_group(c, 1, b["id"])
        self.assertEqual((bb["merged_into"], bb["hidden"]), (u["id"], 1))
        self.assertNotIn(b["id"], [g["id"] for g in groups.list_groups(c, 1)])                 # zlúčená mimo zoznamu
        self.assertEqual(groups.counts(c, 1, [m])[0]["total"], 50)
        with self.assertRaises(ValueError):
            groups.merge(c, 1, u["id"], u["id"])
        self.assertIsNone(groups.merge(c, 2, u["id"], o["id"]))                                 # cudzí user
        # hide / unhide + mail_groups_map rešpektuje hidden
        groups.hide(c, 1, o["id"], True); c.commit()
        self.assertEqual(groups.get_group(c, 1, o["id"])["hidden"], 1)
        self.assertFalse(any(o["id"] in v for v in groups.mail_groups_map(c, 1).values()))
        groups.hide(c, 1, o["id"], False); c.commit()
        self.assertTrue(any(o["id"] in v for v in groups.mail_groups_map(c, 1).values()))
        # update auto → edited=1, source auto; detekcia editovanú Objednávky nerozširuje (op skip-edited)
        up = groups.update(c, 1, o["id"], {"name": "Objednávky webshopov", "rules": dict(o["rules"], senders=o["rules"]["senders"][:2])}); c.commit()
        self.assertEqual((up["edited"], up["source"], up["name"]), (1, "auto", "Objednávky webshopov"))
        self.assertIsNone(groups.update(c, 2, o["id"], {"name": "x"}))
        with self.assertRaises(ValueError):
            groups.update(c, 1, o["id"], {"rules": {}})
        with self.assertRaises(ValueError):
            groups.delete(c, 1, o["id"])                                                         # auto sa nemaže
        self.assertTrue(groups.delete(c, 1, u["id"])); c.commit()
        self.assertIsNone(groups.get_group(c, 1, u["id"]))
        # set_op (HTTP/orchestrátor cesta): create/update/hide/merge/delete + kódy
        r = groups.set_op(1, {"op": "create", "name": "Faktúry", "domains": "ucto.test", "subject_regex": "faktúr", "triage_hint": "info"})
        self.assertTrue(r["ok"]); gid = r["group"]["id"]
        self.assertEqual(groups.set_op(2, {"op": "hide", "group_id": gid})["code"], 403)
        self.assertEqual(groups.set_op(1, {"op": "hide", "group_id": "neexistuje"})["code"], 404)
        self.assertEqual(groups.set_op(1, {"op": "zle"})["code"], 400)
        self.assertEqual(groups.set_op(1, {"op": "create", "name": "Prázdna"})["code"], 400)
        self.assertEqual(groups.set_op(1, {"op": "update", "group_id": gid, "subject_regex": "("})["code"], 400)
        self.assertTrue(groups.set_op(1, {"op": "update", "group_id": gid, "default_action": "mark_read", "senders": "a@ucto.test"})["ok"])
        g = groups.get_group(c, 1, gid)
        self.assertEqual((g["default_action"], g["rules"]["senders"], g["rules"]["domains"]), ("mark_read", ["a@ucto.test"], ["ucto.test"]))
        self.assertTrue(groups.set_op(1, {"op": "delete", "group_id": gid})["ok"])
        self.assertTrue(helpers.audit_rows(c, action="group_set"))

    # ── T17.5 ──
    def test_t17_5_serialize_groups_zero_change(self):
        self._seed_orders()
        c = self.conn
        accts = serialize.accounts(c, 1)
        before = serialize.mails(c, accts, 1)
        self.assertTrue(all(m["groups"] == [] for m in before))
        groups.detect(c, 1)
        after = serialize.mails(c, accts, 1)
        o = next(g for g in groups.list_groups(c, 1) if g["name"] == "Objednávky")
        tagged = [m for m in after if o["id"] in m["groups"]]
        self.assertEqual(len(tagged), 68)
        self.assertTrue(all(m["from_addr"] in o["rules"]["senders"] for m in tagged))
        strip = lambda ml: [dict(m, groups=[]) for m in ml]   # noqa: E731
        self.assertEqual(strip(after), before)                                                   # ZERO CHANGE Triage (poradie + polia)
        self.assertEqual([m["id"] for m in after], [m["id"] for m in before])
        js = serialize.build_data_js(c, 1)
        self.assertIn('"groups": ["%s"' % o["id"], js)

    # ── T17.6 ──
    def test_t17_6_routes(self):
        self._seed_orders()
        c = self.conn
        groups.detect(c, 1); c.close()
        self.conn = c = db.get_conn()
        o = next(g for g in groups.list_groups(c, 1) if g["name"] == "Objednávky")
        h = _H(1, "/api/groups"); self.assertTrue(routes_groups.handle_get(h, "/api/groups"))
        self.assertEqual((h.out[0], h.out[1]["auto"], len(h.out[1]["items"]), h.out[1]["limits"]["max_auto"]), (200, True, 3, 25))
        it = next(i for i in h.out[1]["items"] if i["id"] == o["id"])
        self.assertEqual((it["total"], it["unread"]), (68, 5))
        h = _H(1, f"/api/groups/{o['id']}/mails?state=unread&limit=3"); routes_groups.handle_get(h, f"/api/groups/{o['id']}/mails")
        self.assertEqual((h.out[0], h.out[1]["count"], h.out[1]["state"]), (200, 3, "unread"))
        h = _H(1, f"/api/groups/{o['id']}/mails?state=zle"); routes_groups.handle_get(h, f"/api/groups/{o['id']}/mails"); self.assertEqual(h.out[0], 400)
        h = _H(2, f"/api/groups/{o['id']}/mails"); routes_groups.handle_get(h, f"/api/groups/{o['id']}/mails"); self.assertEqual(h.out[0], 403)
        h = _H(1, "/api/groups/nic/mails"); routes_groups.handle_get(h, "/api/groups/nic/mails"); self.assertEqual(h.out[0], 404)
        self.assertFalse(routes_groups.handle_get(_H(1), "/api/nic"))
        h = _H(2); routes_groups.handle_post(h, "/api/groups", {"op": "update", "group_id": o["id"], "name": "x"}); self.assertEqual(h.out[0], 403)
        h = _H(1); routes_groups.handle_post(h, "/api/groups", {"op": "update", "group_id": o["id"], "name": "Objednávky e-shopov"}); self.assertEqual(h.out[0], 200)
        self.assertEqual(groups.get_group(c, 1, o["id"])["name"], "Objednávky e-shopov")
        h = _H(1); routes_groups.handle_post(h, "/api/groups", {"op": "zle"}); self.assertEqual(h.out[0], 400)
        h = _H(1); routes_groups.handle_post(h, "/api/groups/preview", {"rules": {"senders": "obchod@example-shop.example"}}); self.assertEqual((h.out[0], h.out[1]["count"]), (200, 25))
        h = _H(1); routes_groups.handle_post(h, "/api/groups/preview", {"subject_regex": "("}); self.assertEqual(h.out[0], 400)
        n_before = c.execute("SELECT COUNT(*) FROM mail_groups").fetchone()[0]
        h = _H(1); routes_groups.handle_post(h, "/api/groups/detect", {}); self.assertEqual((h.out[0], h.out[1]["ok"], h.out[1]["created"]), (200, True, []))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM mail_groups").fetchone()[0], n_before)
        self.assertFalse(routes_groups.handle_post(_H(1), "/api/nic", {}))

    # ── T17.7 ──
    def test_t17_7_learning_and_orchestrator(self):
        self._seed_orders()
        c = self.conn
        groups.detect(c, 1); c.close()
        self.conn = c = db.get_conn()
        hints = groups.learning_hints(c, 1)
        self.assertEqual(len(hints), 1)
        self.assertIn("„Objednávky“", hints[0]); self.assertIn("obchod@example-shop.example", hints[0]); self.assertIn("`info`", hints[0])
        self.assertIn("Objednávky", actions.get_learning_context(1))
        self.assertEqual(actions.get_learning_context(2), "")
        from src.ai import orchestrator_v6 as o6
        from src.ai import orchestrator as orch
        self.assertIn("list_groups", orch.ALLOWED_ACTIONS); self.assertIn("group_set", orch.ALLOWED_ACTIONS)
        r = o6.run_action(c, 1, "list_groups", {})
        self.assertTrue(r["ok"]); self.assertEqual(r["result"]["count"], 3)
        og = next(g for g in r["result"]["groups"] if g["name"] == "Objednávky")
        self.assertEqual((og["source"], og["total"], og["triage_hint"]), ("auto", 68, "info"))
        self.assertTrue(o6.run_action(c, 1, "group_set", {"op": "hide", "group_id": og["id"]})["ok"])    # write → návrh
        self.assertEqual(groups.get_group(c, 1, og["id"])["hidden"], 0)                                 # ešte nič (confirm)
        self.assertFalse(o6.run_action(c, 2, "group_set", {"op": "hide", "group_id": og["id"]})["ok"])  # cudzia → validate
        self.assertFalse(o6.run_action(c, 1, "group_set", {"op": "create"})["ok"])                        # bez name
        self.assertFalse(o6.run_action(c, 1, "group_set", {"op": "neznamy", "group_id": og["id"]})["ok"])
        self.assertFalse(o6.run_action(c, 1, "group_set", {"op": "update", "group_id": og["id"], "subject_regex": "("})["ok"])
        ex = groups.orch_group_set(1, {"op": "update", "group_id": og["id"], "senders": "a@b.test, c@d.test", "subject_prefixes": "Objednávka|Nová objednávka"}, "chat")
        self.assertTrue(ex["ok"])
        g = groups.get_group(c, 1, og["id"])
        self.assertEqual((g["rules"]["senders"], g["rules"]["subject_prefixes"], g["edited"]), (["a@b.test", "c@d.test"], ["objednávka", "nová objednávka"], 1))
        self.assertEqual(c.execute("SELECT actor FROM audit_log WHERE action='group_set' ORDER BY id DESC LIMIT 1").fetchone()[0], "chat")

    # ── T17.8 ──
    def test_t17_8_node_groups_js(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        for f in ("groups.js", "app.js", "bulk.js", "counts.js"):
            p = subprocess.run([node, "--check", os.path.join(ROOT, "ui", f)], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, f + ": " + p.stderr)
        stub = """
          const document = { addEventListener(){}, querySelector(){ return null; }, querySelectorAll(){ return []; }, getElementById(){ return null; }, createElement(){ return {style:{}, classList:{add(){},remove(){}}, appendChild(){}, remove(){}}; }, body:{appendChild(){}}, head:{appendChild(){}} };
          const window = globalThis; globalThis.document = document; const localStorage = {getItem(){return null;}, setItem(){}};
          const MAILS = [{id:'1', unread:true, acct:'a', groups:['g1'], from_addr:'a@x.test', domain:'x.test', priority:'info', ai_kind:'info'}, {id:'2', unread:false, acct:'a', groups:['g1','g2'], priority:'act', ai_kind:'do'}, {id:'3', unread:true, acct:'a', groups:[], priority:'info', ai_kind:'info'}];
          const state = {view:'triage', account:null, filter:'all', group:'smart'}; const CASES = []; const ACCOUNTS = [{id:'a', email:'a@a'}];
          const esc = s => String(s==null?'':s); const toast = () => {}; const renderRail = () => {}; const renderCenter = () => {}; const mailCard = m => '<card '+m.id+'>'; const emptyState = () => '<empty>';
          Object.assign(globalThis, {MAILS, state, esc, toast, CASES, ACCOUNTS, renderRail, renderCenter, mailCard, emptyState});
          globalThis.fetch = (path) => /[/]mails/.test(path) ? Promise.resolve({json: () => Promise.resolve({ok:true, ids:['1','2']})}) : Promise.resolve({json: () => Promise.resolve({ok:true, auto:true, limits:{max_auto:25,min_mails:20,min_days:3,window_days:180},
            items:[{id:'g1', name:'Objednávky', icon:'🛒', source:'auto', edited:0, hidden:0, triage_hint:'info', rules:{senders:['a@x.test']}, total:2, unread:1, open:1, last_ts:1},
                   {id:'g2', name:'Skrytá', icon:'🧩', source:'auto', edited:0, hidden:1, rules:{}, total:1, unread:0, open:0, last_ts:1}]})});
          __JS__
          const Gr = globalThis.Groups;
          const pre = Gr.navItem();
          setTimeout(() => {
            const nav = Gr.navItem(); const chip1 = Gr.chip(MAILS[0]), chip2 = Gr.chip(MAILS[1]), chip3 = Gr.chip(MAILS[2]);
            const keys = MAILS.map(Gr.keyOf); const view = Gr.view(); state.view = 'groups'; Gr.openGroup('g1');
            setTimeout(() => { const gv = Gr.view(); const list = Gr.listOf({id:'g1', rules:{}}).map(m=>m.id);
              console.log(JSON.stringify({pre: pre.count, nav: nav.count, id: nav.id, chip1: /Objednávky/.test(chip1) && /data-group-open="g1"/.test(chip1),
                chip2: /Objednávky/.test(chip2) && !/Skrytá/.test(chip2), chip3, keys, idx: /Objednávky/.test(view) && /skrytá/.test(view), gv: /card 1/.test(gv) && /card 2/.test(gv) && !/card 3/.test(gv), list})); }, 5);
          }, 5);
        """
        with open(os.path.join(ROOT, "ui", "groups.js"), encoding="utf-8") as f:
            js = f.read()
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + stub.replace("__JS__", js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertEqual((out["pre"], out["nav"], out["id"]), (1, 1, "groups"))     # pred načítaním: skupiny s nepreč. z m.groups; po: zo servera
        self.assertTrue(out["chip1"] and out["chip2"] and out["idx"] and out["gv"])
        self.assertEqual(out["chip3"], "")
        self.assertEqual(out["keys"], ["🛒 Objednávky", "🛒 Objednávky", "Bez skupiny"])
        self.assertEqual(out["list"], ["1", "2"])

    # ── T17.9 ──
    def test_t17_9_http_server_free_port(self):
        self._seed_orders()
        c = self.conn
        groups.detect(c, 1)
        o = next(g for g in groups.list_groups(c, 1) if g["name"] == "Objednávky")
        sid1 = auth.create_session(c, 1)
        sid2 = auth.create_session(c, 2)
        c.commit()
        from src.api import app as app_mod
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start()
        try:
            def req(method, path, sid=None, body=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                hdr = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
                if sid:
                    hdr["Cookie"] = f"sid={sid}"
                conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdr)
                r = conn.getresponse(); data = r.read(); conn.close()
                try:
                    return r.status, json.loads(data)
                except ValueError:
                    return r.status, data
            self.assertEqual(req("GET", "/api/groups")[0], 401)                                   # bez cookie
            self.assertEqual(req("POST", "/api/groups", body={"op": "hide", "group_id": o["id"]})[0], 401)
            st, js = req("GET", "/api/groups", sid1)
            self.assertEqual((st, js["ok"], len(js["items"])), (200, True, 3))
            st, js = req("GET", f"/api/groups/{o['id']}/mails?state=unread", sid1)
            self.assertEqual((st, js["count"]), (200, 5))
            self.assertEqual(req("GET", f"/api/groups/{o['id']}/mails", sid2)[0], 403)              # cudzie id
            self.assertEqual(req("POST", "/api/groups", sid2, {"op": "hide", "group_id": o["id"]})[0], 403)
            st, js = req("POST", "/api/groups/preview", sid1, {"senders": "obchod@example-shop.example"})
            self.assertEqual((st, js["count"]), (200, 25))
            st, body = req("GET", "/groups.js", sid1)
            self.assertEqual(st, 200); self.assertIn(b"window.Groups", body)
            st, body = req("GET", "/data.js", sid1)
            self.assertEqual(st, 200); self.assertIn(b'"groups": ["%s"' % o["id"].encode(), body)
        finally:
            httpd.shutdown(); httpd.server_close()


if __name__ == "__main__":
    unittest.main()
