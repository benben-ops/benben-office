"""F7 — kontext prípadu (docs/plans/case-context-v2.md). Dočasná DB (tests/_tmp), produkčná DB sa nemení.
Spustenie: python3 -m unittest tests.test_f7_case_context -v
"""
import json
import unittest

from tests import helpers
from src.store import db
from src.modules import case_context as cc
from src.ai import orchestrator as orch, orchestrator_v6 as v6

UID = 1


class TestF7CaseContext(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.tmp_db("f7_case_context")
        helpers.redirect_audit_log()
        db.init_db()

    def setUp(self):
        self.conn = db.get_conn()

    def tearDown(self):
        self.conn.close()

    def test_t7_1_layers_and_merge(self):
        c = self.conn
        cc.set_section(c, UID, "*", "tone", "Podpis: Bohuslav Šablón. Vždy cc user_c5fea@gmail.com.", actor="user")
        cc.set_section(c, UID, "example-trade.example", "instructions", "Zápisy len po ok.", actor="user")
        cc.set_section(c, UID, "user_090a0@gmail.com", "goals", "Overiť postup výpočtu obratu.", actor="user",
                       lida_session_id="d1f41a8a-aad", lida_imprint_id="7760")
        cc.add_link(c, UID, "user_090a0@gmail.com", "user_660bd@example-trade.example", "same_person")
        cc.set_section(c, UID, "user_660bd@example-trade.example", "tactics", "Neprezradiť −3 000.", actor="user")
        # e-mailový prípad na gmail.com: doména gmail.com nemá kontext; child_of doplní example-trade.example
        cc.add_link(c, UID, "user_090a0@gmail.com", "example-trade.example", "child_of")
        ctx = cc.get_context(c, UID, "user_090a0@gmail.com")
        self.assertEqual(ctx["layers"][0], "*")
        self.assertEqual(ctx["layers"][-1], "user_090a0@gmail.com")
        self.assertIn("example-trade.example", ctx["layers"])
        self.assertIn("user_660bd@example-trade.example", ctx["layers"])
        self.assertEqual([i["layer"] for i in ctx["sections"]["tone"]], ["*"])
        self.assertEqual([i["layer"] for i in ctx["sections"]["instructions"]], ["example-trade.example"])
        self.assertEqual([i["layer"] for i in ctx["sections"]["tactics"]], ["user_660bd@example-trade.example"])
        g = ctx["sections"]["goals"][0]
        self.assertEqual((g["lida_session_id"], g["lida_imprint_id"]), ("d1f41a8a-aad", "7760"))
        # riadok v cases vznikol (watched 0), '*' nie
        self.assertIsNotNone(db.get_case(c, "user_090a0@gmail.com", UID))
        self.assertIsNone(db.get_case(c, "*", UID))

    def test_t7_2_append_versions_history(self):
        c = self.conn
        r1 = cc.set_section(c, UID, "firma-a.example", "notes", "24. 9.: poslaný mail.", actor="claude", lida_session_id="s1")
        r2 = cc.set_section(c, UID, "firma-a.example", "notes", "25. 9.: odpoveď.", actor="claude", mode="append", reason="reakcia", lida_session_id="s2")
        self.assertEqual((r1["version"], r2["version"]), (1, 2))
        ctx = cc.get_context(c, UID, "firma-a.example")
        self.assertEqual(ctx["sections"]["notes"][0]["content"], "24. 9.: poslaný mail.\n25. 9.: odpoveď.")
        h = cc.history(c, UID, "firma-a.example")
        self.assertEqual([x["mode"] for x in h], ["append", "replace"])
        self.assertEqual(h[0]["lida_session_id"], "s2")
        with self.assertRaises(ValueError):
            cc.set_section(c, UID, "firma-a.example", "nope", "x")
        with self.assertRaises(ValueError):
            cc.set_section(c, UID, "firma-a.example", "facts", "x" * 9000)

    def test_t7_3_parties(self):
        c = self.conn
        p = cc.set_party(c, UID, "user_090a0@gmail.com", "Helka (Aneta Čabrová)", addresses="user_090a0@gmail.com, user_660bd@example-trade.example",
                         role="účtovníčka", goals=json.dumps([{"goal": "správne uzávierky", "status": "identified"},
                                                              {"goal": "nemať dodatočnú prácu", "status": "assumed", "evidence": "odhad"}]))
        self.assertEqual(len(p["addresses"]), 2)
        self.assertEqual([g["status"] for g in p["goals"]], ["identified", "assumed"])
        p2 = cc.set_party(c, UID, "user_090a0@gmail.com", "Helka (Aneta Čabrová)", style="vecne, stručne")   # upsert zachová ciele
        self.assertEqual(len(p2["goals"]), 2); self.assertEqual(p2["style"], "vecne, stručne")
        with self.assertRaises(ValueError):
            cc.set_party(c, UID, "x.sk", "Y", goals='[{"goal":"a","status":"maybe"}]')
        md = cc.export_md(cc.get_context(c, UID, "user_090a0@gmail.com"))
        self.assertIn("## Účastníci a ich ciele", md); self.assertIn("[assumed] nemať dodatočnú prácu", md)

    def test_t7_4_actions_whitelist_and_confirm(self):
        c = self.conn
        self.assertIn("case_context", orch.ALLOWED_ACTIONS); self.assertIn("case_context_set", orch.ALLOWED_ACTIONS)
        r = v6.run_action(c, UID, "case_context_set", {"case_id": "Firma-c.example", "section": "facts", "content": "test",
                                                       "lida_session": "d1f41a8a-aad", "lida_imprint": "7761"}, actor="claude")
        self.assertTrue(r["ok"]); self.assertEqual(r["kind"], "write")
        tok = r["proposal"]["token"]
        res = orch.confirm_action(UID, tok, actor="claude")
        self.assertTrue(res.get("ok"), res)
        rd = v6.run_action(c, UID, "case_context", {"case_id": "firma-c.example"}, actor="claude")
        self.assertTrue(rd["ok"]); f = rd["result"]["sections"]["facts"][0]
        self.assertEqual((f["content"], f["updated_by"], f["lida_session_id"]), ("test", "claude", "d1f41a8a-aad"))
        bad = v6.run_action(c, UID, "case_context_set", {"case_id": "firma-c.example", "section": "zle", "content": "x"}, actor="claude")
        self.assertFalse(bad["ok"])
        lk = v6.run_action(c, UID, "case_link_set", {"case_id": "a@firma-c.example", "related_case_id": "firma-c.example", "relation": "child_of"}, actor="claude")
        self.assertTrue(orch.confirm_action(UID, lk["proposal"]["token"], actor="claude").get("ok"))
        self.assertIn("firma-c.example", cc.layers(c, UID, "a@firma-c.example"))


if __name__ == "__main__":
    unittest.main()
