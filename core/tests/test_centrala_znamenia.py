"""Centrála krok 2 (18. 11. 2026) – src/modules/centrala_znamenia.py + case_auto: znamenie Auto sa uvoľní po ručnej odpovedi osobe prípadu
(e-mail, chat, Telegram; aktér claude po súhlase aj správca sám) bez zmeny počítadla automatických odpovedí, a správca dostane po
`centrala.upozornit_min` minútach práve jedno upozornenie (po reštarte nie znova, 0 = vypnuté, príznak sa maže so znamením).
Dočasná databáza, žiadna sieť: odoslanie je nahradené zoznamom, skutočná cesta upozornení je nahradená a pri OFFICE_AI_NOTIFY=0 sa nevolá."""
import json
import os
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from tests import helpers
from src.store import db
from src.modules import audit, case_auto, centrala_znamenia as cz, messages, notify
from src.ai import orchestrator

U, H = 1, 3
CID = "helka@gmail.com"   # voľná schránka → prípad = adresa osoby (ako tests/test_f9_auto.py)
PEND, FLAG = case_auto.PENDING_PREFIX + CID, case_auto.UPOZORNENE_PREFIX + CID


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


class TZnamenia(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("centrala_znamenia")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka", CID, "x"))
        for uid in (U, H):
            self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, "msg"))
        case_auto.set_auto(self.conn, U, CID, True, actor="test")
        self.conn.commit()
        self.p = [mock.patch.dict(db.APP_DEFAULTS, {cz.NASTAVENIE: "10"}),
                  mock.patch.object(notify, "send_telegram", side_effect=AssertionError("skutočné odoslanie sa v teste nesmie zavolať"))]
        for p in self.p:
            p.start()
        self.now = int(time.time())

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.conn.close()

    def _caka(self, pred_min):
        raw = str(self.now - pred_min * 60)
        db.set_settings(self.conn, {PEND: raw}, U)
        return raw

    def _val(self, key):
        c = db.get_conn()
        try:
            r = c.execute("SELECT value FROM settings WHERE user_id=1 AND key=?", (key,)).fetchone()
            return None if r is None else r["value"]
        finally:
            c.close()

    def _odpoved_mailom(self, komu, ts):
        self.conn.execute("INSERT INTO decisions(id, user_id, email_id, type, state, payload, recorded_at, executed_at) VALUES (?,?,?,'reply','executed',?,?,?)",
                          (f"d{komu}{ts}", U, "<m@x>", json.dumps({"to": komu, "subject": "Re"}), _iso(ts), _iso(ts)))
        self.conn.commit()

    # ── bod 2: ručná odpoveď uvoľní znamenie, limit sa nemení ──
    def test_rucny_mail_aktera_claude_uvolni_a_limit_sa_nemeni(self):
        self._caka(20)
        self._odpoved_mailom(CID, self.now - 30 * 60)              # odpoveď spred vzniku znamenia sa neráta
        self._odpoved_mailom("ina.osoba@inde.test", self.now - 60)   # odpoveď inej osobe sa neráta
        self.assertFalse(case_auto.clear_pending_if_replied(self.conn, CID, U)); self.assertTrue(self._val(PEND))
        self._odpoved_mailom(CID.upper(), self.now - 60)           # send_reply po súhlase správcu: zápis v decisions, žiadny audit prípadu
        self.assertEqual(cz.rucna_odpoved(self.conn, CID, U, self.now - 20 * 60), "email")
        self.assertTrue(case_auto.clear_pending_if_replied(self.conn, CID, U)); self.conn.commit()
        self.assertEqual(self._val(PEND), "")
        self.assertEqual(case_auto.count_today(self.conn, CID, U), 0); self.assertEqual(case_auto.count_effective(self.conn, CID, U), 0)
        c = case_auto.check(self.conn, CID, U)
        self.assertTrue(c["allowed"]); self.assertFalse(c["human_replied"]); self.assertEqual(c["count_today"], 0)   # prednosť človeka sa nemení
        r = helpers.audit_rows(self.conn, cz.AUDIT_UVOLNENE, CID)
        self.assertEqual(len(r), 1); self.assertEqual(r[0]["actor"], "system"); self.assertIn("email", r[0]["detail"])

    def test_po_potvrdeni_akcie_odoslania_sa_uvolni_hned(self):
        self._caka(5); self._odpoved_mailom(CID, self.now - 10)
        orchestrator._uvolni_znamenia(U, "delete"); self.assertTrue(self._val(PEND))      # iná akcia znamenia neprezerá
        orchestrator._uvolni_znamenia(U, "send_reply"); self.assertEqual(self._val(PEND), "")
        with mock.patch.object(cz, "uvolni_po_odpovedi", side_effect=RuntimeError("x")):   # chyba uvoľnenia nesmie pokaziť výsledok akcie
            orchestrator._uvolni_znamenia(U, "tg_send")

    def test_chat_a_telegram(self):
        tid = messages.create_thread(self.conn, H, [U], "Test"); self.conn.commit()
        messages.send(self.conn, H, tid, "otázka osoby"); self.conn.commit()          # správa osoby auto prípadu → znamenie
        raw = self._val(PEND); self.assertTrue(raw)
        self.assertIsNone(cz.rucna_odpoved(self.conn, CID, U, int(raw)))               # správa osoby sama znamenie neuvoľní
        messages.send(self.conn, U, tid, "odpoveď centrály po súhlase", kind="claude", actor="claude"); self.conn.commit()
        self.assertEqual(cz.rucna_odpoved(self.conn, CID, U, int(raw)), "chat")
        self.assertEqual(case_auto.tick(U, send_fn=lambda t: self.fail("poistka sa nemá spustiť"), upozorni_fn=lambda t: self.fail("bez upozornenia")), 0)
        self.assertEqual(self._val(PEND), ""); self.assertEqual(case_auto.count_today(self.conn, CID, U), 0)
        self.conn.execute("DELETE FROM msg_messages")
        for smer, ocakavane in (("in", None), ("out", "telegram")):
            self.conn.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, created_at, direction) VALUES (?,?,?,'telegram',?,?)",
                              (tid, U, "x", _iso(self.now), smer))
            self.assertEqual(cz.rucna_odpoved(self.conn, CID, U, self.now - 60), ocakavane)

    def test_automaticka_odpoved_sa_pocita_ako_doteraz(self):
        self._caka(5)
        self.assertEqual(case_auto.log_reply(self.conn, U, CID, "email", "<mid@x>", "odpoveď"), 1)
        self.assertEqual(self._val(PEND), ""); self.assertEqual(helpers.audit_rows(self.conn, cz.AUDIT_UVOLNENE), [])

    # ── bod 3: upozornenie správcovi ──
    def test_upozornenie_prave_raz_a_po_restarte_nie_znova(self):
        raw = self._caka(11)
        self.conn.execute("INSERT INTO auto_navrhy(id, user_id, case_id, kanal, typ, text, vytvorene, stav) VALUES ('n1', 1, ?, 'email', 'odpoved', ?, ?, 'novy')",
                          (CID, "tajný text návrhu", _iso(self.now - 60))); self.conn.commit()
        up, fb = [], []
        self.assertEqual(case_auto.tick(U, send_fn=fb.append, upozorni_fn=up.append), 0)
        self.assertEqual((len(up), fb), (1, []))
        self.assertIn("helka", up[0]); self.assertIn("11 min", up[0]); self.assertIn("je pripravený", up[0]); self.assertIn("Nastavenia › Centrála", up[0])
        for zakazane in (CID, "@", "gmail", "tajný text"):
            self.assertNotIn(zakazane, up[0])
        self.assertEqual(self._val(FLAG), raw); self.assertEqual(self._val(PEND), raw)   # znamenie ostáva, 60-minútová poistka sa nemení
        self.assertEqual(len(helpers.audit_rows(self.conn, cz.AUDIT_UPOZORNENIE, CID)), 1)
        case_auto._LAST_TICK[0] = 0.0                                                    # „reštart“: v pamäti nič, príznak je v databáze
        for _ in range(2):
            self.assertEqual(case_auto.tick(U, send_fn=fb.append, upozorni_fn=up.append), 0)
        self.assertEqual(len(up), 1)
        self.assertEqual(case_auto.count_today(self.conn, CID, U), 0)

    def test_stav_navrhu_v_texte(self):
        self._caka(15); up = []
        self.assertTrue(cz.upozorni(self.conn, U, CID, self._val(PEND), up.append)); self.assertIn("zatiaľ nie je pripravený", up[0])
        self.conn.execute("INSERT INTO auto_navrhy(id, user_id, case_id, kanal, typ, text, vytvorene, stav) VALUES ('n2', 1, ?, 'email', 'odpoved', 'x', ?, 'novy')",
                          (CID, _iso(self.now - 3000)))
        self.conn.execute("DELETE FROM settings WHERE key=?", (FLAG,))
        self.assertTrue(cz.upozorni(self.conn, U, CID, self._val(PEND), up.append)); self.assertIn("už vypršal", up[1])

    def test_nula_vypnute_neplatne_a_mlade_znamenie(self):
        self._caka(30); up = []
        for hodnota, ocakavane in (("0", (0, None)), ("", None), ("desat", None), ("-5", None), ("45", (45, None))):
            with mock.patch.dict(db.APP_DEFAULTS, {cz.NASTAVENIE: hodnota}):
                lim, dovod = cz.upozornit_min()
                if ocakavane:
                    self.assertEqual((lim, dovod), ocakavane)
                else:
                    self.assertIsNone(lim); self.assertIn(cz.NASTAVENIE, dovod)
                self.assertEqual(case_auto.tick(U, send_fn=up.append, upozorni_fn=up.append), 0)
        self.assertEqual(up, []); self.assertIsNone(self._val(FLAG))     # 0 = vypnuté, neplatné = neposiela sa, 45 min ešte neuplynulo

    def test_priznak_sa_maze_so_znamenim_a_nove_znamenie_upozorni_znova(self):
        up = []
        raw = self._caka(12); case_auto.tick(U, upozorni_fn=up.append); self.assertEqual(self._val(FLAG), raw)
        case_auto.zrus_pending(self.conn, CID, U); self.assertEqual(self._val(PEND), ""); self.assertIsNone(self._val(FLAG))
        for zrusenie in (lambda: case_auto.log_reply(self.conn, U, CID, "email", "<m@x>"), lambda: case_auto.set_auto(self.conn, U, CID, False, actor="test")):
            db.set_settings(self.conn, {PEND: raw, FLAG: raw}, U); zrusenie(); self.conn.commit(); self.assertIsNone(self._val(FLAG))
        case_auto.set_auto(self.conn, U, CID, True, actor="test"); self.conn.commit()
        self.conn.execute("DELETE FROM audit_log"); self.conn.commit()
        raw2 = str(self.now - 14 * 60); db.set_settings(self.conn, {PEND: raw2}, U)
        case_auto.tick(U, upozorni_fn=up.append); self.assertEqual(len(up), 2); self.assertEqual(self._val(FLAG), raw2)
        db.set_settings(self.conn, {PEND: str(self.now - 4000), FLAG: str(self.now - 4000)}, U); fb = []       # po 60 min poistka ako doteraz
        self.assertEqual(case_auto.tick(U, send_fn=fb.append, upozorni_fn=up.append), 1)
        self.assertEqual((len(fb), len(up)), (1, 2)); self.assertIsNone(self._val(FLAG)); self.assertEqual(self._val(PEND), "")

    def test_skutocna_cesta_respektuje_vypnutie_a_neuspech(self):
        raw = self._caka(12)
        db.set_settings(self.conn, {"notify.enabled": "1"}, U)
        with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"}):                      # self.p: skutočné odoslanie by test zhodilo
            self.assertFalse(cz.upozorni(self.conn, U, CID, raw)); self.assertIsNone(self._val(FLAG))
        with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "1"}):
            db.set_settings(self.conn, {"notify.enabled": "0"}, U)
            self.assertFalse(cz.upozorni(self.conn, U, CID, raw))
            db.set_settings(self.conn, {"notify.enabled": "1"}, U); poslane = []
            with mock.patch.object(notify, "send_telegram", lambda t, *a, **k: False):   # neúspech → bez príznaku, ďalší beh skúsi znova
                self.assertFalse(cz.upozorni(self.conn, U, CID, raw)); self.assertIsNone(self._val(FLAG))
            with mock.patch.object(notify, "send_telegram", lambda t, *a, **k: poslane.append(t) or True):
                self.assertTrue(cz.upozorni(self.conn, U, CID, raw)); self.assertFalse(cz.upozorni(self.conn, U, CID, raw))
            self.assertEqual(len(poslane), 1); self.conn.commit(); self.assertEqual(self._val(FLAG), raw)


if __name__ == "__main__":
    unittest.main()
