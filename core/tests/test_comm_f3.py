"""F3 komunikačný firewall (11. 11. 2026, plans/plan-komunikacny-firewall-v1-2026-11-11.md): zoznam prípadov nesie príznak `auto`
(serialize.cases, oprava „cabrova má auto VYPNUTÉ?" — detail ho mal, zoznam nie), prepínanie POST /api/case/auto ďalej funguje,
GET /api/comm/stav (len admin) vracia skupiny, členov AUTO s dnešnými počtami, tickety a posledné rozhodnutia firewallu.
Dočasná DB (tests/_tmp/f3comm.db), žiadna sieť, žiadny claude. Adresy len testovacie (example.test, helka@gmail.com ako test_comm_firewall)."""
import json
import unittest

from tests import helpers
from src.store import db
from src.modules import audit, case_auto, comm_firewall as fw
from src.api import routes_cases, routes_comm, serialize

U, N = 1, 2
CID = "helka@gmail.com"
CUDZI = "cudzi@example.test"
ACC_MAIL = "me@example.test"


class FakeHandler:
    def __init__(self, user, path):
        self.user, self.path, self.sent, self.headers = user, path, None, {}

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


class TCommF3(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("f3comm")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (?,?,?,'','user')", (N, "Bežný", "n@example.test"))
        helpers.seed_account(self.conn, acc_id="acc-f3", user_id=U, email=ACC_MAIL)
        db.upsert_case(self.conn, CID, {"kind": "email", "watched": 1}, U)
        self.conn.commit()
        self.admin, self.user = {"id": U, "role": "admin"}, {"id": N, "role": "user"}

    def tearDown(self):
        self.conn.close()

    def _get(self, user, path):
        h = FakeHandler(user, path)
        self.assertTrue(routes_comm.handle_get(h, path))
        return h.sent

    def _auto(self):
        return {c["id"]: c["auto"] for c in serialize.cases(self.conn, U)}

    # ── 1. zoznam prípadov nesie `auto` + prepínanie ──
    def test_cases_list_auto_flag_and_toggle(self):
        self.assertIn(CID, self._auto()); self.assertFalse(self._auto()[CID])
        h = FakeHandler(self.admin, "/api/case/auto")
        self.assertTrue(routes_cases.handle_post(h, "/api/case/auto", {"case_id": CID, "on": True}))
        code, body = h.sent
        self.assertEqual((code, body["ok"], body["auto"]), (200, True, True))   # detail (_meta) má auto
        self.assertTrue(self._auto()[CID])                                      # zoznam (serialize.cases) má auto — oprava F3
        self.assertEqual(case_auto.list_auto(self.conn, U), [CID])
        h = FakeHandler(self.admin, "/api/case/auto")
        routes_cases.handle_post(h, "/api/case/auto", {"case_id": CID, "on": False})
        self.assertFalse(h.sent[1]["auto"]); self.assertFalse(self._auto()[CID])
        h = FakeHandler(self.user, "/api/case/auto")   # nie admin, cudzí prípad → 404 (neprezrádza existenciu)
        routes_cases.handle_post(h, "/api/case/auto", {"case_id": CID, "on": True})
        self.assertEqual(h.sent[0], 404)
        self.assertEqual(serialize.cases(self.conn, N), [])

    # ── 2. GET /api/comm/stav ──
    def test_stav_admin_only(self):
        code, body = self._get(self.user, routes_comm.PATH)
        self.assertEqual((code, body["ok"]), (403, False))
        self.assertFalse(routes_comm.handle_get(FakeHandler(self.admin, "/api/comm/ine"), "/api/comm/ine"))
        code, body = self._get(self.admin, routes_comm.PATH)
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertEqual(body["auto"], []); self.assertEqual(body["tickets"], []); self.assertEqual(body["decisions"], [])
        self.assertEqual(body["firewall"]["default"], "deny")
        self.assertIn("AUTO", body["groups"]); self.assertEqual(body["groups"]["AUTO"]["limit_den"], 40)
        self.assertIn("user_75991@example-trade.example", body["interne"]["clenovia"]); self.assertIn(ACC_MAIL, body["interne"]["ucty"])
        self.assertIn("user_660bd@example-trade.example", body["system"]["clenovia"]); self.assertIn("reviews", body["system"]["len_akcie"])
        self.assertEqual(body["limit_ticket"], 5); self.assertNotIn("chyba", body)

    def test_stav_content(self):
        case_auto.set_auto(self.conn, U, CID, True, actor="test")
        for i in range(3):
            audit.log(self.conn, U, case_auto.ACTOR, "msg_send", CID, None, ok=True, detail=f"{i}")
        self.conn.commit()
        self.assertFalse(fw.check(self.conn, "claude", "email", CUDZI, action="send_reply")["allowed"])   # comm_deny
        self.assertTrue(fw.check(self.conn, "claude-auto", "email", CID, action="send_reply", stage="navrh")["allowed"])   # comm_allow + cc_add
        fw.ticket_set(self.conn, U, CUDZI, "nový dodávateľ", "chat")
        code, body = self._get(self.admin, routes_comm.PATH)
        self.assertEqual(code, 200)
        self.assertEqual(body["auto"], [{"case_id": CID, "count_today": 3, "limit": 40, "exists": True}])
        self.assertEqual([t["adresa"] for t in body["tickets"]], [CUDZI]); self.assertEqual(body["tickets"][0]["dovod"], "nový dodávateľ")
        d = body["decisions"]
        self.assertEqual(len(d), 2); self.assertTrue(d[0]["id"] > d[1]["id"])   # najnovšie prvé
        allow, deny = d[0], d[1]
        self.assertEqual((allow["ok"], allow["skupina"], allow["kanal"], allow["actor"], allow["akcia"], allow["stage"], allow["target"], allow["ticket_mozny"]),
                         (True, "AUTO", "email", "claude-auto", "send_reply", "navrh", CID, False))
        self.assertEqual(allow["cc_add"], "user_c5fea@gmail.com"); self.assertEqual(allow["cc"], "")
        self.assertEqual((deny["ok"], deny["skupina"], deny["kanal"], deny["target"], deny["ticket_mozny"]), (False, "", "email", CUDZI, True))
        self.assertIn(CUDZI, deny["dovod"]); self.assertIn("comm_ticket_set", deny["dovod"])
        case_auto.set_auto(self.conn, U, "neexistuje.test", True, actor="test"); self.conn.commit()   # člen AUTO bez prípadu usera
        body = self._get(self.admin, routes_comm.PATH)[1]
        self.assertEqual([(a["case_id"], a["exists"]) for a in body["auto"]], [(CID, True), ("neexistuje.test", False)])

    def test_stav_config_invalid(self):
        db.set_settings(self.conn, {fw.GROUPS_KEY: "{nie json"}, U); self.conn.commit()
        fw.check(self.conn, "claude", "email", CUDZI)
        code, body = self._get(self.admin, routes_comm.PATH)
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertIn("neplatná konfigurácia comm.groups", body["chyba"])
        self.assertEqual(body["groups"], {}); self.assertEqual(len(body["decisions"]), 1); self.assertFalse(body["decisions"][0]["ok"])

    def test_parse_detail(self):
        p = routes_comm.parse_detail("stage=vykonanie skupina=- kanal=email actor=claude akcia=- to=a@x.test,b@x.test cc=- "
                                     "dovod=adresát a@x.test nie je v žiadnej povolenej skupine (AUTO/INTERNE); povolenie = akcia comm_ticket_set")
        self.assertEqual((p["stage"], p["skupina"], p["kanal"], p["actor"], p["akcia"], p["to"], p["cc"]), ("vykonanie", "", "email", "claude", "", "a@x.test,b@x.test", ""))
        self.assertTrue(p["dovod"].startswith("adresát a@x.test nie je")); self.assertNotIn("cc_add", p)
        p2 = routes_comm.parse_detail("stage=navrh skupina=AUTO kanal=email actor=claude-auto akcia=send_reply to=h@x.test cc=- cc_add=k@x.test dovod=prípad v skupine AUTO")
        self.assertEqual((p2["cc"], p2["cc_add"], p2["dovod"]), ("", "k@x.test", "prípad v skupine AUTO"))
        self.assertEqual(routes_comm.parse_detail(None), {}); self.assertEqual(routes_comm.parse_detail("starý detail bez kľúčov"), {})


if __name__ == "__main__":
    unittest.main()
