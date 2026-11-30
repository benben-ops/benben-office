"""Komunikácia v2 krok 3 (16. 11. 2026, plans/plan-komunikacia-v2-krok03-2026-11-16.md): nástroje AI chatu nad správou — strop určuje správca.
C1 strop (predvolený = dnešné predvolené voľby, správca neobmedzený), C2 vynútenie v actions._mailchat_tools (voľba ∩ strop),
C3 bežné ukladanie nastavení (nad strop = vypnuté, kľúč stropu sa zapísať nedá), C4 akcia osoba_nastroj_set (len správca, audit,
osoba bez účtu → chyba, režim AUTO nesmie), C5 karta osoby + nastavenia prihláseného.
Dočasná DB tests/_tmp/nastroje.db; žiadna sieť, žiadny AI motor (volá sa len výber nástrojov). PII: len example.test."""
import json
import unittest

from tests import helpers
from src.store import db
from src.modules import actions, komunikacia as km, komunikacia_migracia as mig
from src.api import guards, routes_comm, serialize
from src.ai import orchestrator as orch, orchestrator_v6 as v6

U, H, T = 1, 3, 5
VSETKY = ["Read", "Grep", "Glob", "WebSearch", "WebFetch"]


class _H:
    """Náhrada HTTP handlera pre routes_comm.handle_get."""
    def __init__(self, user, path):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype, code=200):
        self.sent = (code, json.loads(body))


class TNastrojeChatu(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("nastroje")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@example.test', name='Správca' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka Testová", "helka@example.test", "x"))
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (T, "Test User", "tester@example.test", "x"))
        c.commit()
        mig.run(c, U); c.commit()
        self.helka = km.osoba_by_ucet(c, H)["id"]
        self.spravca = km.osoba_by_ucet(c, U)["id"]
        self.ziak = km.nova_osoba(c, "Žiak", "neregistrovany", "neregistrovany", charakter="ziak-9"); c.commit()

    def tearDown(self):
        self.conn.close()

    def _act(self, name, args, actor="chat", uid=U):
        r = v6.run_action(self.conn, uid, name, args, actor=actor)
        if not r.get("ok"):
            return r
        return helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor)   # O6 (30. 11. 2026): akcie osôb vykoná len potvrdenie človeka

    def _audit(self):
        return self.conn.execute("SELECT user_id, actor, target, detail FROM audit_log WHERE action='osoba_nastroj_set' ORDER BY id").fetchall()

    def _vsetko_zapni(self, uid):
        db.set_settings(self.conn, {km.VOLBA_PREFIX + n: "1" for n in km.NASTROJE_CHATU}, uid)

    # ── C1 + C2: predvolený strop = dnešné správanie ──
    def test_predvoleny_strop_nic_nemeni(self):
        c = self.conn
        self.assertEqual(km.strop_nastrojov(c, H), {"read": 1, "grep": 0, "glob": 0, "websearch": 0, "webfetch": 0})
        self.assertEqual({n: km.strop_nastrojov(c, H)[n] for n in km.NASTROJE_CHATU},
                         {n: int(db.APP_DEFAULTS[km.VOLBA_PREFIX + n]) for n in km.NASTROJE_CHATU})   # strop = predvolené voľby
        self.assertEqual(actions._mailchat_tools(c, H), ["Read"])          # bez vlastných volieb: ako pred zmenou
        db.set_settings(c, {"mailchat.tool.read": "0"}, H)                  # ubrať si používateľ smie
        self.assertEqual(actions._mailchat_tools(c, H), [])
        self.assertEqual(c.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'mailchat.strop.%'").fetchone()[0], 0)   # čítanie nič nezapisuje

    def test_volba_nad_strop_sa_neuplatni(self):
        c = self.conn
        self._vsetko_zapni(H)                                               # voľby zapísané mimo kontroly (napr. staršie hodnoty)
        self.assertEqual(actions._mailchat_tools(c, H), ["Read"])
        self.assertTrue(self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "websearch", "on": True})["ok"])
        self.assertEqual(actions._mailchat_tools(c, H), ["Read", "WebSearch"])
        self.assertEqual(actions._mailchat_tools(c, T), ["Read"])           # strop jednej osoby sa netýka iného účtu
        self.assertTrue(self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "read", "on": False})["ok"])
        self.assertEqual(actions._mailchat_tools(c, H), ["WebSearch"])
        self.assertEqual(db.get_setting(c, "mailchat.tool.read", H), "1")   # voľba používateľa sa stropom neprepisuje

    def test_spravca_neobmedzeny(self):
        c = self.conn
        self.assertEqual(km.strop_nastrojov(c, U), {n: 1 for n in km.NASTROJE_CHATU})
        self.assertEqual(actions._mailchat_tools(c, U), ["Read"])           # predvolené voľby správcu bez zmeny
        self._vsetko_zapni(U)
        self.assertEqual(actions._mailchat_tools(c, U), VSETKY)
        upd, skipped = guards.filter_settings({"id": U, "role": "admin"}, {"mailchat.tool.webfetch": "1", "auto.x": "1"})
        self.assertEqual((upd, skipped), ({"mailchat.tool.webfetch": "1", "auto.x": "1"}, []))
        r = self._act("osoba_nastroj_set", {"osoba_id": self.spravca, "nastroj": "grep", "on": False})
        self.assertFalse(r["ok"]); self.assertIn("správcu", r["error"])
        self.assertEqual(actions._mailchat_tools(c, U), VSETKY)

    # ── C3: bežné ukladanie nastavení ──
    def test_ulozenie_nad_strop_odmietnute(self):
        c = self.conn
        user = {"id": H, "role": "user"}
        upd, skipped = guards.filter_settings(user, {"mailchat.tool.read": "1", "mailchat.tool.websearch": "1", "mailchat.tool.grep": "0", "wait.days": "3"})
        self.assertEqual(upd, {"mailchat.tool.read": "1", "wait.days": "3"})   # nad stropom sa nezapíše nič (ani "0") — TG
        self.assertEqual(sorted(skipped), ["mailchat.tool.grep", "mailchat.tool.websearch"])
        db.set_settings(c, upd, H)                                          # to isté, čo robí POST /api/settings
        self.assertEqual(c.execute("SELECT COUNT(*) FROM settings WHERE user_id=? AND key='mailchat.tool.websearch'", (H,)).fetchone()[0], 0)
        self.assertEqual(actions._mailchat_tools(c, H), ["Read"])
        self.assertTrue(self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "websearch", "on": True})["ok"])
        self.assertEqual(actions._mailchat_tools(c, H), ["Read", "WebSearch"])   # po povolení správcom je zapnutý hneď
        upd, skipped = guards.filter_settings(user, {"mailchat.tool.websearch": "1"})
        self.assertEqual((upd, skipped), ({"mailchat.tool.websearch": "1"}, []))   # po povolení správcom si ho zapne

    def test_kluc_stropu_sa_beznym_ulozenim_neda_zapisat(self):
        for user in ({"id": H, "role": "user"}, {"id": U, "role": "admin"}):
            upd, skipped = guards.filter_settings(user, {"mailchat.strop.websearch": "1"})
            self.assertEqual((upd, skipped), ({}, ["mailchat.strop.websearch"]))      # prázdne updates + skipped = endpoint vráti 403
            upd, skipped = guards.filter_settings(user, {"mailchat.strop.websearch": "1", "wait.days": "3"})
            self.assertEqual((upd, skipped), ({"wait.days": "3"}, ["mailchat.strop.websearch"]))
        self.assertEqual(km.strop_nastrojov(self.conn, H)["websearch"], 0)

    # ── C4: akcia ──
    def test_akcia_len_spravca_a_audit(self):
        c = self.conn
        r = self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "grep", "on": True}, uid=T)
        self.assertFalse(r["ok"]); self.assertEqual(r["error"], "len admin")
        r = self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "grep", "on": True}, actor="claude-auto")
        self.assertFalse(r["ok"]); self.assertIn("AUTO", r["error"])
        self.assertFalse(v6.run_action(c, U, "osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "bash", "on": True})["ok"])   # mimo zoznamu
        self.assertFalse(v6.run_action(c, U, "osoba_nastroj_set", {"osoba_id": "nie", "nastroj": "grep", "on": True})["ok"])
        self.assertEqual(km.strop_nastrojov(c, H)["grep"], 0); self.assertEqual(self._audit(), [])
        r = self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "grep", "on": True}, actor="claude")
        self.assertTrue(r["ok"], r)
        self.assertEqual(km.strop_nastrojov(c, H)["grep"], 1)
        self.assertEqual(c.execute("SELECT value FROM settings WHERE user_id=? AND key='mailchat.strop.grep'", (H,)).fetchone()["value"], "1")
        self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "grep", "on": True})    # bez zmeny = bez auditu
        self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "grep", "on": False})
        a = self._audit()
        self.assertEqual([(x["user_id"], x["actor"], x["target"], x["detail"]) for x in a],
                         [(U, "claude", self.helka, "Helka Testová: grep: 0 → 1"), (U, "chat", self.helka, "Helka Testová: grep: 1 → 0")])
        self.assertEqual([z["action"] for z in km.zmeny_osoby(c, U, self.helka)], ["osoba_nastroj_set", "osoba_nastroj_set"])

    def test_osoba_bez_uctu_chyba(self):
        r = v6.run_action(self.conn, U, "osoba_nastroj_set", {"osoba_id": self.ziak, "nastroj": "read", "on": True})
        self.assertFalse(r["ok"]); self.assertEqual(r["error"], "osoba nemá účet v aplikácii")
        with self.assertRaises(ValueError):
            km.nastav_strop(self.conn, U, self.ziak, "read", 1, "chat")
        self.assertEqual(self._audit(), [])

    # ── C5: karta osoby + nastavenia prihláseného ──
    def test_karta_a_nastavenia(self):
        c = self.conn
        admin = {"id": U, "role": "admin"}
        db.set_settings(c, {"mailchat.tool.grep": "1"}, H)
        self._act("osoba_nastroj_set", {"osoba_id": self.helka, "nastroj": "webfetch", "on": True})
        h = _H(admin, "/api/comm/osoba?id=" + self.helka); routes_comm.handle_get(h, "/api/comm/osoba")
        n = h.sent[1]["osoba"]["nastroje_chatu"]
        self.assertEqual(n["strop"], {"read": 1, "grep": 0, "glob": 0, "websearch": 0, "webfetch": 1})
        self.assertEqual(n["volba"], {"read": 1, "grep": 1, "glob": 0, "websearch": 0, "webfetch": 1})   # povolené správcom = hneď zapnuté (TG)
        self.assertEqual(n["plati"], {"read": 1, "grep": 0, "glob": 0, "websearch": 0, "webfetch": 1})
        self.assertEqual(actions._mailchat_tools(c, H), ["Read", "WebFetch"])
        db.set_settings(c, {"mailchat.tool.webfetch": "0"}, H)                        # výslovné vypnutie používateľom platí
        self.assertEqual(actions._mailchat_tools(c, H), ["Read"])
        db.set_settings(c, {"mailchat.tool.webfetch": "1"}, H)
        self.assertFalse(n["neobmedzeny"])
        self.assertEqual(h.sent[1]["zmeny"][0]["action"], "osoba_nastroj_set")
        h = _H(admin, "/api/comm/osoba?id=" + self.ziak); routes_comm.handle_get(h, "/api/comm/osoba")
        self.assertNotIn("nastroje_chatu", h.sent[1]["osoba"])                        # osoba bez účtu blok nemá
        h = _H(admin, "/api/comm/osoba?id=" + self.spravca); routes_comm.handle_get(h, "/api/comm/osoba")
        self.assertTrue(h.sent[1]["osoba"]["nastroje_chatu"]["neobmedzeny"])
        s = serialize.settings_obj(c, [], H)
        self.assertEqual(s["mailchat_strop"], {"read": True, "grep": False, "glob": False, "websearch": False, "webfetch": True})
        self.assertEqual(s["mailchat_tools"]["grep"], True)                           # voľba sa vracia bez zmeny tvaru
        self.assertEqual(serialize.settings_obj(c, [], U)["mailchat_strop"], {t: True for t in km.NASTROJE_CHATU})


if __name__ == "__main__":
    unittest.main()
