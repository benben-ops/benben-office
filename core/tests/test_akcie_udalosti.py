"""Udalosti kalendára v zozname povolených akcií (24. 11. 2026, src/ai/actions_udalosti.py): čítanie v rozsahu dátumov, ručné vytvorenie
(aj viacdňové), úprava a zmazanie cez návrh a potvrdenie, viazanie na vlastníka, audit s aktérom, anglické znenie chýb. Dočasná databáza,
vymyslené údaje, skript centrály beží nad ňou (bez siete)."""
import json
import os
import subprocess
import sys
import unittest

from tests import helpers
from src.store import db
from src.modules import actions_events
from src.ai import actions_udalosti, orchestrator as orch, orchestrator_v6 as v6

U, H = 1, 3
SKRIPT = os.path.join(helpers.BASE_DIR, "scripts", "claude_case.py")
VYSTAVA = "Výstava – test, Mesto"


class TAkcieUdalosti(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db("akcie_udalosti")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka", "helka@example.test", "x"))
        c.commit()
        self.e = {}
        for kluc, uid, nazov, od, do in (("stara", U, "Stará porada", "2026-01-10T10:00:00", "2026-01-10T11:00:00"),
                                         ("buduca", U, "Školenie", "2030-05-02T09:00:00", "2030-05-04T16:00:00"),
                                         ("cudzia", H, "Udalosť Helky", "2030-05-03T09:00:00", "2030-05-03T10:00:00")):
            self.e[kluc] = actions_events.create_event_manual(uid, nazov, od, do)["event_id"]

    def tearDown(self):
        self.conn.close()

    def _citaj(self, uid=U, **args):
        r = v6.run_action(self.conn, uid, "events_open", args, actor="claude")
        self.assertTrue(r["ok"], r); self.assertEqual(r["kind"], "read")
        return r["result"]

    def _vykonaj(self, name, args, uid=U, actor="claude"):
        p = v6.run_action(self.conn, uid, name, dict(args), actor=actor); self.conn.commit()
        if not p["ok"]:
            return p
        self.assertEqual(p["kind"], "write")                                # zápis = najprv návrh
        return orch.confirm_action(uid, p["proposal"]["token"], actor=actor)

    def _udalost(self, eid):
        return self.conn.execute("SELECT summary, start, end, location, notes, source, user_id, linked_email_id FROM events WHERE id=?", (eid,)).fetchone()

    def _audit(self, action):
        return [(r["actor"], r["target"], r["ok"], r["detail"]) for r in
                self.conn.execute("SELECT actor, target, ok, detail FROM audit_log WHERE action=? ORDER BY id", (action,))]

    def test_01_registracia(self):
        for meno, druh in (("events_open", "read"), ("create_event_manual", "write"), ("update_event_manual", "write"), ("delete_event_manual", "write")):
            self.assertIn(meno, orch.ALLOWED_ACTIONS); self.assertEqual(orch.ALLOWED_ACTIONS[meno]["kind"], druh)
            self.assertIn(meno, [x["name"] for x in v6.registry()])
            self.assertIn(meno, v6.TOOL_CATALOG_ADDENDUM)
            self.assertNotIn("firewall", orch.ALLOWED_ACTIONS[meno])                     # nič sa neposiela – poistka komunikácie sa netýka
        self.assertEqual({m for m in actions_udalosti.ACTIONS if orch.ALLOWED_ACTIONS[m].get("destructive")}, {"delete_event_manual"})
        self.assertIn("create_event", orch.ALLOWED_ACTIONS)                                  # pôvodná akcia z e-mailu ostáva

    def test_02_citanie_v_rozsahu(self):
        r = self._citaj(od="2026-01-01")
        self.assertEqual([u["id"] for u in r["udalosti"]], [self.e["stara"], self.e["buduca"]])   # cudzia nie
        self.assertEqual(sorted(r["udalosti"][0]), ["end", "id", "location", "notes", "source", "start", "summary", "z_mailu"])
        self.assertEqual([u["id"] for u in self._citaj()["udalosti"]], [self.e["buduca"]])        # bez od = od dnes
        self.assertEqual([u["id"] for u in self._citaj(od="2030-05-04", do="2030-05-04")["udalosti"]], [self.e["buduca"]])   # viacdňová zasahuje
        self.assertEqual(self._citaj(od="2030-05-05")["udalosti"], [])
        self.assertEqual(self._citaj(od="2026-01-01", do="2026-01-09")["udalosti"], [])
        self.assertEqual(self._citaj(od="2026-01-01", limit=1)["pocet"], 2)
        self.assertEqual([u["id"] for u in self._citaj(uid=H, od="2026-01-01")["udalosti"]], [self.e["cudzia"]])
        for zle in ({"od": "4. 3. 2027"}, {"do": "2027-02-30"}, {"od": "2027-03-05", "do": "2027-03-04"}, {"limit": 0}, {"nezname": 1}):
            self.assertFalse(v6.run_action(self.conn, U, "events_open", zle, actor="claude")["ok"], zle)

    def test_03_vytvorenie_viacdnova_cez_navrh(self):
        args = {"summary": VYSTAVA, "date": "2027-03-04", "date_end": "2027-03-07", "location": "Areál výstaviska"}
        p = v6.run_action(self.conn, U, "create_event_manual", dict(args), actor="claude"); self.conn.commit()
        self.assertEqual((p["ok"], p["kind"]), (True, "write"))
        self.assertEqual(p["proposal"]["label"], "Vytvoriť udalosť: " + VYSTAVA + " (2027-03-04 09:00 – 2027-03-07 10:00)")
        self.assertEqual(self._citaj(od="2027-03-01", do="2027-03-31")["pocet"], 0)                           # návrh ešte nič nezapísal
        res = orch.confirm_action(U, p["proposal"]["token"], actor="claude")
        self.assertTrue(res["ok"], res)
        eid = res["result"]["event_id"]
        self.assertEqual(tuple(self._udalost(eid)), (VYSTAVA, "2027-03-04T09:00:00", "2027-03-07T10:00:00", "Areál výstaviska", "", "manual", U, None))
        self.assertEqual(self._audit("event_create"), [("claude", eid, 1, "start=2027-03-04T09:00:00 end=2027-03-07T10:00:00 nazov=" + VYSTAVA)])
        self.assertFalse(orch.confirm_action(U, p["proposal"]["token"], actor="claude")["ok"])   # návrh sa dá potvrdiť raz
        self.assertEqual([u["id"] for u in self._citaj(od="2027-03-06", do="2027-03-06")["udalosti"]], [eid])
        ev = [e for e in __import__("src.api.serialize", fromlist=["events"]).events(self.conn, U) if e["id"] == eid][0]
        self.assertEqual(ev["source"], "manual")                                             # obrazovka kalendára ju vypíše
        r = self._vykonaj("create_event_manual", {"summary": "Porada", "date": "2027-01-15", "time": "14:30", "time_end": "15:15"})
        self.assertEqual(tuple(self._udalost(r["result"]["event_id"]))[1:3], ("2027-01-15T14:30:00", "2027-01-15T15:15:00"))
        r = self._vykonaj("create_event_manual", {"summary": "Bez času", "date": "2027-01-16"}, actor="claude-auto")
        self.assertEqual(tuple(self._udalost(r["result"]["event_id"]))[1:3], ("2027-01-16T09:00:00", "2027-01-16T10:00:00"))
        self.assertEqual(self._audit("event_create")[-1][0], "claude-auto")

    def test_04_zle_datumy_a_casy(self):
        for zle, chyba in (({"summary": " ", "date": "2027-03-04"}, "summary nesmie byť prázdny"), ({"date": "2027-03-04"}, "summary"),
                           ({"summary": "x"}, "date"), ({"summary": "x", "date": "4. 3. 2027"}, "RRRR-MM-DD"),
                           ({"summary": "x", "date": "2027-02-29"}, "platný dátum"), ({"summary": "x", "date": "2027-03-04", "time": "9:00"}, "HH:MM"),
                           ({"summary": "x", "date": "2027-03-04", "time": "24:00"}, "HH:MM"), ({"summary": "x", "date": "2027-03-04", "time_end": "12:61"}, "HH:MM"),
                           ({"summary": "x", "date": "2027-03-07", "date_end": "2027-03-04"}, "date_end nesmie byť pred date"),
                           ({"summary": "x", "date": "2027-03-04", "time": "10:00", "time_end": "09:00"}, "po začiatku"),
                           ({"summary": "x", "date": "2027-03-04", "rowid": 1}, "neznáme argumenty"), ({"summary": "x" * 201, "date": "2027-03-04"}, "pridlhý")):
            r = self._vykonaj("create_event_manual", zle)
            self.assertFalse(r["ok"], zle); self.assertIn(chyba, r["error"], zle)
        self.assertEqual(self._audit("event_create"), [])

    def test_05_uprava_a_cudzia(self):
        eid = self.e["buduca"]
        p = v6.run_action(self.conn, U, "update_event_manual", {"event_id": eid, "location": "Sála 2"}, actor="claude"); self.conn.commit()
        self.assertEqual(p["proposal"]["label"], "Upraviť udalosť: Školenie")
        self.assertTrue(orch.confirm_action(U, p["proposal"]["token"], actor="claude")["ok"])
        self.assertEqual(tuple(self._udalost(eid))[:4], ("Školenie", "2030-05-02T09:00:00", "2030-05-04T16:00:00", "Sála 2"))   # čas bez zmeny
        self.assertTrue(self._vykonaj("update_event_manual", {"event_id": eid, "date": "2030-06-01", "date_end": "2030-06-02", "time_end": "12:00"})["ok"])
        self.assertEqual(tuple(self._udalost(eid))[1:3], ("2030-06-01T09:00:00", "2030-06-02T12:00:00"))
        self.assertEqual([a[3] for a in self._audit("event_update")], ["polia=location", "polia=start,end start=2030-06-01T09:00:00 end=2030-06-02T12:00:00"])
        for zle, chyba in (({"event_id": eid}, "nič na úpravu"), ({"event_id": eid, "summary": " "}, "prázdny názov"),
                           ({"event_id": eid, "time": "10:00"}, "vyžaduje date"), ({"event_id": eid, "date": "2030-02-30"}, "platný dátum"),
                           ({"event_id": self.e["cudzia"], "summary": "x"}, "udalosť nenájdená"), ({"event_id": "neexistuje", "summary": "x"}, "udalosť nenájdená"),
                           ({"summary": "x"}, "event_id")):
            r = self._vykonaj("update_event_manual", zle)
            self.assertFalse(r["ok"], zle); self.assertIn(chyba, r["error"], zle)
        self.assertEqual(self._udalost(self.e["cudzia"])["summary"], "Udalosť Helky")
        p = v6.run_action(self.conn, U, "update_event_manual", {"event_id": eid, "summary": "y"}, actor="claude"); self.conn.commit()
        self.assertFalse(orch.confirm_action(H, p["proposal"]["token"], actor="claude")["ok"])    # cudzí návrh sa potvrdiť nedá
        self.assertEqual(self._udalost(eid)["summary"], "Školenie")

    def test_06_zmazanie(self):
        eid = self.e["stara"]
        p = v6.run_action(self.conn, U, "delete_event_manual", {"event_id": eid}, actor="claude"); self.conn.commit()
        self.assertTrue(p["proposal"]["destructive"] if "destructive" in p["proposal"] else orch.ALLOWED_ACTIONS["delete_event_manual"]["destructive"])
        self.assertEqual(p["proposal"]["label"], "Zmazať udalosť: Stará porada (2026-01-10 10:00 – 11:00)")
        self.assertIsNotNone(self._udalost(eid))
        self.assertTrue(orch.confirm_action(U, p["proposal"]["token"], actor="claude")["ok"])
        self.assertIsNone(self._udalost(eid))
        self.assertEqual(self._audit("event_delete"), [("claude", eid, 1, "start=2026-01-10T10:00:00 nazov=Stará porada")])
        for zle in ({"event_id": eid}, {"event_id": self.e["cudzia"]}, {}):
            self.assertFalse(self._vykonaj("delete_event_manual", zle)["ok"], zle)
        self.assertIsNotNone(self._udalost(self.e["cudzia"]))

    def test_07_anglicke_znenie_chyb(self):
        from src import i18n
        prikazy = (("create_event_manual", {"summary": "x", "date": "2027-03-04", "time": "25:00"}),
                   ("create_event_manual", {"summary": "x", "date": "2027-03-07", "date_end": "2027-03-04"}),
                   ("create_event_manual", {"summary": "x", "date": "2027-03-04", "time": "10:00", "time_end": "09:00"}),
                   ("update_event_manual", {"event_id": self.e["buduca"], "summary": " "}),
                   ("update_event_manual", {"event_id": self.e["buduca"], "time": "10:00"}),
                   ("delete_event_manual", {"event_id": self.e["cudzia"]}))

        def chyby():
            out = [self._vykonaj(n, a)["error"] for n, a in prikazy]
            return out + [v6.run_action(self.conn, U, "events_open", {"od": "2027-03-05", "do": "2027-03-04"}, actor="claude")["error"]]
        sk = chyby()
        self.assertEqual(sk, ["time musí byť čas v tvare HH:MM", "date_end nesmie byť pred date", "koniec udalosti musí byť po začiatku",
                              "prázdny názov udalosti", "zmena času udalosti vyžaduje date (a podľa potreby time, date_end, time_end)",
                              "udalosť nenájdená", "do nesmie byť pred od"])
        with i18n.v_jazyku("en"):
            en = chyby()
            p = v6.run_action(self.conn, U, "delete_event_manual", {"event_id": self.e["stara"]}, actor="claude"); self.conn.commit()
            en.append(p["proposal"]["label"])
        self.assertEqual(en, ["time must be a time in the form HH:MM", "date_end must not be before date", "the event end must be after its start",
                              "empty event name", "changing the event time requires date (and time, date_end, time_end as needed)",
                              "event not found", "do must not be before od", "Delete event: Stará porada (2026-01-10 10:00 – 11:00)"])
        self.assertEqual([t for t in en[:-1] if "[" in t or any(ch in t for ch in "áäčďéíĺľňóôŕšťúýž")], [])

    def test_08_skript_centraly(self):
        env = {k: v for k, v in os.environ.items() if k != "V6_ACTOR"}
        env.update(V6_DB_PATH=self.db_path, OFFICE_AI_NOTIFY="0")

        def skript(*prikaz):
            von = subprocess.run([sys.executable, SKRIPT, *prikaz], capture_output=True, text=True, timeout=60, env=env, cwd=helpers.BASE_DIR)
            return von.returncode, json.loads(von.stdout)
        kod, r = skript("act", "create_event_manual", json.dumps({"summary": VYSTAVA, "date": "2027-03-04", "date_end": "2027-03-07", "location": "Areál"}))
        self.assertEqual(kod, 0); self.assertEqual(r["kind"], "write")
        kod, r = skript("confirm", r["proposal"]["token"])
        self.assertEqual((kod, r["ok"]), (0, True))
        eid = r["result"]["event_id"]
        kod, r = skript("act", "events_open", json.dumps({"od": "2027-03-01", "do": "2027-03-31"}))
        self.assertEqual([u["id"] for u in r["result"]["udalosti"]], [eid])
        kod, r = skript("--actor", "claude", "actions")
        self.assertEqual({r[m]["kind"] for m in ("create_event_manual", "update_event_manual", "delete_event_manual")}, {"write"})
        self.assertEqual(r["events_open"]["kind"], "read"); self.assertTrue(r["delete_event_manual"]["destructive"])


if __name__ == "__main__":
    unittest.main()
