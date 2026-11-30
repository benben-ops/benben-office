"""A3 DENNÉ KONTROLY (9. 11. 2026) — src/modules/denne_kontroly.py + manifest akcie kontroly / kontroly_poslat / kontroly_nastav.
Dočasná DB (helpers.tmp_db → V6_DB_PATH), žiadna sieť: notify.send_telegram je VŽDY podvrhnuté, OFFICE_AI_NOTIFY=0 (okrem testov ticku/poslania,
kde sa env prepne na 1 len s podvrhnutým odoslaním a po teste vráti). Produkčná DB sa nikdy nemení, nikdy reálna správa."""
import os
import time
import unittest
from datetime import date, timedelta

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402
from src.store import db  # noqa: E402
from src.modules import denne_kontroly as DK, automatizacia as A, notify, reports  # noqa: E402
from src.mods.automatizacia import manifest as man  # noqa: E402

UID = 1
# pevný „dnes“ pre deterministické testy: pondelok 9. 11. 2026
DNES = date(2026, 11, 9)
VCERA, PREDVCEROM, ZAJTRA = DNES - timedelta(days=1), DNES - timedelta(days=2), DNES + timedelta(days=1)


def _ts(d, hh, mm):
    return time.mktime((d.year, d.month, d.day, hh, mm, 0, 0, 0, -1))


class TDenneKontroly(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("tdk")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Test User', 'test@example.test', '', 'user')")
        c.commit()
        self.sent = []
        self._orig_send = notify.send_telegram
        notify.send_telegram = self._fake_send
        self._env = os.environ.get("OFFICE_AI_NOTIFY")
        os.environ["OFFICE_AI_NOTIFY"] = "0"
        self.send_ok = True

    def tearDown(self):
        notify.send_telegram = self._orig_send
        if self._env is None:
            os.environ.pop("OFFICE_AI_NOTIFY", None)
        else:
            os.environ["OFFICE_AI_NOTIFY"] = self._env
        self.conn.close()

    def _fake_send(self, text, user_id=1, conn=None, chat_id=None, reply_markup=None, parse_mode=None):
        self.sent.append({"text": text, "user_id": user_id, "reply_markup": reply_markup, "parse_mode": parse_mode})
        return self.send_ok

    def _task(self, tid, title, due, status="open", priority=None, uid=UID):
        self.conn.execute("INSERT INTO tasks(id, user_id, title, notes, due, status, priority, source, created_at, updated_at) "
                          "VALUES (?,?,?,?,?,?,?, 'manual', '2026-11-01', '2026-11-01')",
                          (tid, uid, title, "", due.isoformat() if isinstance(due, date) else due, status, priority))

    def _event(self, eid, summary, start, uid=UID):
        self.conn.execute("INSERT INTO events(id, user_id, summary, start, end, location, source, created_at) VALUES (?,?,?,?,?,?, 'ai', '2026-11-01')",
                          (eid, uid, summary, start, start, "Kancelária"))

    def _seed(self):
        self._task("t-dnes-1", "Zavolať dodávateľovi batérií", DNES, priority="high")
        self._task("t-dnes-2", "Odoslať faktúru", DNES)
        self._task("t-vcera", "Po termíne včera", VCERA, priority="crit")
        self._task("t-predvcerom", "Po termíne predvčerom s veľmi dlhým názvom úlohy, ktorý sa musí skrátiť", PREDVCEROM)
        self._task("t-zajtra", "Pripraviť ponuku na zajtra", ZAJTRA, priority="act")
        self._task("t-done", "Hotová úloha dnes", DNES, status="done")
        self._task("t-cudzi", "Cudzia úloha dnes", DNES, uid=2)
        self._task("t-bez", "Bez termínu", "")
        self._event("e-dnes", "Porada", f"{DNES.isoformat()}T09:30:00")
        self._event("e-zajtra", "Servis auta", f"{ZAJTRA.isoformat()}T14:00:00")
        self.conn.commit()

    def _notify_on(self):
        db.set_settings(self.conn, {"notify.enabled": "1", "notify.telegram_chat_id": "1"}, UID)
        os.environ["OFFICE_AI_NOTIFY"] = "1"

    # ── compose ──────────────────────────────────────────────────────────────
    def test_compose_rano(self):
        self._seed()
        now = _ts(DNES, 7, 0)
        z = DK.zostav(self.conn, UID, "rano", now)
        t = z["text"]
        self.assertTrue(t.startswith("🗓 Ranná kontrola · pondelok 9. 11. 2026"))
        self.assertIn("📌 Úlohy dnes (2)", t); self.assertIn("• Zavolať dodávateľovi batérií (vysoká)", t); self.assertIn("• Odoslať faktúru", t)
        self.assertIn("⏰ Po termíne (2)", t); self.assertIn("• Po termíne včera (8. 11., 1 deň po termíne, kritická)", t)
        self.assertIn("2 dni po termíne", t); self.assertIn("…", t)                       # dlhý názov skrátený na 60
        self.assertIn("📅 Kalendár dnes (1)", t); self.assertIn("• 09:30 Porada – Kancelária", t)
        self.assertNotIn("Hotová úloha", t); self.assertNotIn("Cudzia úloha", t); self.assertNotIn("Bez termínu", t); self.assertNotIn("zajtra", t.lower())
        self.assertEqual(z["pocty"], {"dnes": 2, "po_termine": 2, "zajtra": 0, "udalosti": 1})
        self.assertEqual([u["id"] for u in z["ulohy"]], ["t-dnes-1", "t-dnes-2", "t-predvcerom", "t-vcera"])   # priorita high pred None; po termíne najstaršie prvé
        self.assertEqual(DK.compose(self.conn, UID, "rano", now), t)
        self.assertEqual(DK.riadok_suhrn(self.conn, UID, now), "Úlohy: 2 dnes · 2 po termíne")

    def test_compose_poobede_a_prazdny_den(self):
        self._seed()
        t = DK.compose(self.conn, UID, "poobede", _ts(DNES, 16, 0))
        self.assertTrue(t.startswith("🗓 Poobedná kontrola · zajtra utorok 10. 11."))
        self.assertIn("📌 Úlohy na zajtra (1)", t); self.assertIn("• Pripraviť ponuku na zajtra (akcia)", t)
        self.assertIn("📅 Kalendár zajtra (1)", t); self.assertIn("• 14:00 Servis auta", t)
        self.assertNotIn("Odoslať faktúru", t)
        # prázdny deň → krátka správa (Q5: pošle sa, nech je kontrola viditeľná)
        prazdny = _ts(DNES + timedelta(days=30), 7, 0)
        self.assertIn("Žiadne úlohy na dnes ani po termíne", DK.zostav(self.conn, 2, "rano", _ts(VCERA, 7, 0))["text"])   # user 2: včera nič
        self.assertIn("Žiadne úlohy na zajtra", DK.compose(self.conn, UID, "poobede", prazdny))
        self.assertEqual(len(DK.compose(self.conn, UID, "poobede", prazdny).splitlines()), 2)                               # nadpis + 1 riadok
        with self.assertRaises(ValueError):
            DK.compose(self.conn, UID, "vecer", prazdny)

    def test_compose_limit_riadkov(self):
        for i in range(DK.MAX_RIADKOV + 3):
            self._task(f"t-m-{i}", f"Úloha {i:02d}", DNES)
        self.conn.commit()
        t = DK.compose(self.conn, UID, "rano", _ts(DNES, 7, 0))
        self.assertIn(f"📌 Úlohy dnes ({DK.MAX_RIADKOV + 3})", t)
        self.assertIn("… a 3 ďalších", t)
        self.assertEqual(sum(1 for ln in t.splitlines() if ln.startswith("• ")), DK.MAX_RIADKOV)

    # ── klávesnica ───────────────────────────────────────────────────────────
    def test_klavesnica_max4_a_riadok_pripadov(self):
        self._seed()
        z = DK.zostav(self.conn, UID, "rano", _ts(DNES, 7, 0))
        kb = DK.klavesnica(z["ulohy"], self.conn, UID)
        rows = kb["keyboard"]
        self.assertEqual(rows[-1], [[{"text": "📋 Všetky otvorené prípady"}]][0])
        hot = [r[0]["text"] for r in rows[:-1]]
        self.assertEqual(len(hot), 4)
        self.assertTrue(all(h.startswith("✅ Hotovo: ") for h in hot))
        self.assertTrue(all(len(h) - len("✅ Hotovo: ") <= DK.TLACIDLO_MAX for h in hot))
        self.assertIn("✅ Hotovo: Odoslať faktúru", hot)
        self.assertIn("✅ Hotovo: Po termíne predvčerom s veľ…", hot)
        self.assertFalse(kb["one_time_keyboard"])
        # 5 úloh → stále 4 tlačidlá + riadok prípadov; 0 úloh → len riadok prípadov
        self._task("t-dnes-3", "Piata", DNES); self.conn.commit()
        z = DK.zostav(self.conn, UID, "rano", _ts(DNES, 7, 0)); self.assertEqual(len(z["ulohy"]), 5)
        self.assertEqual(len(DK.klavesnica(z["ulohy"], self.conn, UID)["keyboard"]), 5)
        self.assertEqual(DK.klavesnica([], self.conn, UID)["keyboard"], [[{"text": "📋 Všetky otvorené prípady"}]])

    # ── beh + odoslanie ──────────────────────────────────────────────────────
    def test_poslat_beh_ok_a_warn(self):
        self._seed(); self._notify_on()
        n0 = self.conn.execute("SELECT COUNT(*) FROM automations").fetchone()[0]
        res = DK.poslat(self.conn, UID, "rano", _ts(DNES, 7, 0))
        self.assertTrue(res["ok"] and res["sent"]); self.assertEqual(res["status"], "ok")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["text"], res["text"]); self.assertIsNone(self.sent[0]["parse_mode"])
        self.assertEqual(len(self.sent[0]["reply_markup"]["keyboard"]), 5)
        a = A.get_automation(self.conn, DK.KEY_RANO)
        self.assertEqual((a["zdroj"], a["rezim"], a["zapnuta"], a["spustac"], a["kde"]), ("cas", "auto", 1, "07:00 denne", "v6 _scheduler"))
        self.assertEqual(a["kroky"], DK.KROKY)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM automations").fetchone()[0], n0 + 1)   # kľúč vzniká až pri prvom odoslaní
        b = A.get_beh(self.conn, res["run_id"])
        self.assertEqual((b["key"], b["status"], b["actor"], b["vysledok"]), (DK.KEY_RANO, "ok", "automation", "2 úloh dnes, 2 po termíne, 1 udalostí"))
        self.assertEqual([k["nazov"] for k in b["kroky"]], DK.KROKY); self.assertTrue(all(k["stav"] == "ok" for k in b["kroky"]))
        self.assertNotIn("Zavolať", str(b))                                  # bez názvov úloh v behu
        # zlyhanie Telegramu → warn beh s chybou
        self.send_ok = False
        res2 = DK.poslat(self.conn, UID, "poobede", _ts(DNES, 16, 0))
        self.assertFalse(res2["sent"]); self.assertEqual(res2["status"], "warn")
        b2 = A.get_beh(self.conn, res2["run_id"])
        self.assertEqual((b2["key"], b2["status"]), (DK.KEY_POOBEDE, "warn")); self.assertIn("Telegram", b2["chyba"])
        self.assertEqual(b2["kroky"][2]["stav"], "warn"); self.assertEqual(b2["vysledok"], "1 úloh zajtra, 1 udalostí")

    def test_poslat_skipped_bez_notify(self):
        self._seed()                                                          # OFFICE_AI_NOTIFY=0
        res = DK.poslat(self.conn, UID, "rano", _ts(DNES, 7, 0))
        self.assertFalse(res["sent"]); self.assertEqual(res["status"], "skipped"); self.assertEqual(res["reason"], "OFFICE_AI_NOTIFY=0")
        self.assertEqual(self.sent, [])
        self.assertEqual(A.get_beh(self.conn, res["run_id"])["status"], "skipped")

    # ── tick ─────────────────────────────────────────────────────────────────
    def test_tick_dedup_okno_a_enabled(self):
        self._seed(); self._notify_on()
        # pred časom nič
        self.assertIsNone(DK.tick(_ts(DNES, 6, 59))); self.assertEqual(self.sent, [])
        # 07:00 → ranná; 2× ten istý deň = 1 odoslanie
        r = DK.tick(_ts(DNES, 7, 0)); self.assertIn("rano", r); self.assertEqual(len(self.sent), 1)
        self.assertIsNone(DK.tick(_ts(DNES, 7, 0, ) + 30)); self.assertEqual(len(self.sent), 1)
        self.assertEqual(db.get_setting(self.conn, DK.SETTING_LAST_DAY["rano"], UID), DNES.isoformat())
        self.assertEqual(DK.due(self.conn, UID, "rano", _ts(DNES, 8, 0)), (False, "dnes už poslané"))
        # 16:00 → poobedná
        r = DK.tick(_ts(DNES, 16, 5)); self.assertIn("poobede", r); self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1]["text"].startswith("🗓 Poobedná kontrola"))
        # ďalší deň znova
        r = DK.tick(_ts(ZAJTRA, 7, 1)); self.assertIn("rano", r); self.assertEqual(len(self.sent), 3)
        # okno: reštart po 17:30 → poobedná sa spätne NEPOSIELA a deň sa neoznačí
        self.assertEqual(DK.due(self.conn, UID, "poobede", _ts(ZAJTRA, 17, 31))[0], False)
        self.assertIn("mimo okna", DK.due(self.conn, UID, "poobede", _ts(ZAJTRA, 17, 31))[1])
        self.assertIsNone(DK.tick(_ts(ZAJTRA, 17, 31))); self.assertEqual(len(self.sent), 3)
        self.assertEqual(db.get_setting(self.conn, DK.SETTING_LAST_DAY["poobede"], UID), DNES.isoformat())
        self.assertTrue(DK.due(self.conn, UID, "poobede", _ts(ZAJTRA, 17, 29))[0])   # tesne v okne ešte áno
        # enabled=0 → nič, bez behu
        n_beh = self.conn.execute("SELECT COUNT(*) FROM automation_runs").fetchone()[0]
        db.set_settings(self.conn, {DK.SETTING_ENABLED: "0"}, UID)
        self.assertIsNone(DK.tick(_ts(ZAJTRA, 16, 0))); self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM automation_runs").fetchone()[0], n_beh)
        db.set_settings(self.conn, {DK.SETTING_ENABLED: "1"}, UID)
        # vypnutá v registri (prepínač dlaždice) → nič
        A.prepnut(self.conn, DK.KEY_POOBEDE, False); self.conn.commit()
        self.assertEqual(DK.due(self.conn, UID, "poobede", _ts(ZAJTRA, 16, 0)), (False, "vypnutá v registri"))
        self.assertIsNone(DK.tick(_ts(ZAJTRA, 16, 0))); self.assertEqual(len(self.sent), 3)

    def test_tick_zlyhanie_tg_backoff(self):
        self._seed(); self._notify_on(); self.send_ok = False
        now = _ts(ZAJTRA, 7, 0)
        self.assertIn("rano", DK.tick(now)); self.assertEqual(len(self.sent), 1)
        self.assertEqual(db.get_setting(self.conn, DK.SETTING_FAIL_N["rano"], UID), "1")
        self.assertIsNone(db.get_setting(self.conn, DK.SETTING_LAST_DAY["rano"], UID))
        self.assertIsNone(DK.tick(now + 30))                                   # backoff 10 min
        self.assertIn("rano", DK.tick(now + DK.RETRY_SEC)); self.assertIn("rano", DK.tick(now + 2 * DK.RETRY_SEC))
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(db.get_setting(self.conn, DK.SETTING_LAST_DAY["rano"], UID), ZAJTRA.isoformat())   # po 3 pokusoch deň uzavretý
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM automation_runs WHERE key=? AND status='warn'", (DK.KEY_RANO,)).fetchone()[0], 3)
        # OFFICE_AI_NOTIFY=0 → tick nič nerobí
        os.environ["OFFICE_AI_NOTIFY"] = "0"
        self.assertIsNone(DK.tick(_ts(ZAJTRA, 16, 0))); self.assertEqual(len(self.sent), 3)

    # ── ranný súhrn ──────────────────────────────────────────────────────────
    def test_produce_posta_riadok(self):
        import tempfile
        self._seed()
        prev = os.environ.get("HLASENIA_DIR"); d = tempfile.mkdtemp(prefix="tdk-hl-"); os.environ["HLASENIA_DIR"] = d
        try:
            reports.produce_posta(self.conn, UID, _ts(DNES, 7, 0))
            obj = reports.read_status("posta")
            self.assertEqual(obj["lines"][3], "Úlohy: 2 dnes · 2 po termíne")
            self.assertTrue(obj["lines"][2].startswith("Úlohy po termíne: 2"))
        finally:
            if prev is None:
                os.environ.pop("HLASENIA_DIR", None)
            else:
                os.environ["HLASENIA_DIR"] = prev
            for f in os.listdir(d):
                os.remove(os.path.join(d, f))
            os.rmdir(d)

    # ── manifest ─────────────────────────────────────────────────────────────
    def test_manifest_kontroly(self):
        self._seed()
        c = self.conn
        ctx1, ctx2 = {"user_id": 1, "conn": c, "settings": {}}, {"user_id": 2, "conn": c, "settings": {}}
        import types
        from unittest import mock
        hodiny = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("__")})
        hodiny.time = lambda: _ts(DNES, 7, 0)   # 17. 11. 2026: náhľad počíta s dnešným dňom – test má vzorové úlohy k pevnému dátumu, preto pevné hodiny
        with mock.patch.object(DK, "time", hodiny):
            r = man.handle("kontroly", {}, ctx2)
        self.assertTrue(r["ok"]); self.assertFalse(r["admin"]); self.assertTrue(r["enabled"])
        self.assertEqual((r["rano"], r["poobede"]), ("07:00", "16:00"))
        self.assertIn("🗓 Ranná kontrola", r["nahlad"]["rano"]); self.assertIn("🗓 Poobedná kontrola", r["nahlad"]["poobede"])
        self.assertIsNone(r["behy"]["rano"]); self.assertEqual(r["pocty"]["rano"]["po_termine"], 2)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM automation_runs WHERE key IN (?,?)", (DK.KEY_RANO, DK.KEY_POOBEDE)).fetchone()[0], 0)   # len náhľad
        self.assertEqual(self.sent, [])
        # nastav: user 403/„len admin“, admin validácia + zápis + audit
        self.assertEqual(man.handle("kontroly_nastav", {"rano": "08:00"}, ctx2), {"ok": False, "error": "len admin"})
        self.assertFalse(man.handle("kontroly_nastav", {"rano": "25:00"}, ctx1)["ok"])
        self.assertFalse(man.handle("kontroly_nastav", {"poobede": "abc"}, ctx1)["ok"])
        self.assertFalse(man.handle("kontroly_nastav", {}, ctx1)["ok"])
        r = man.handle("kontroly_nastav", {"enabled": False, "rano": "6:30", "poobede": "17:15"}, ctx1)
        self.assertTrue(r["ok"]); self.assertFalse(r["enabled"]); self.assertEqual((r["rano"], r["poobede"]), ("06:30", "17:15"))
        self.assertEqual(db.get_setting(c, DK.SETTING_CAS["rano"], UID), "06:30")
        rows = helpers.audit_rows(c, action="kontroly_nastav"); self.assertEqual(len(rows), 1); self.assertEqual(rows[0]["actor"], "ui")
        self.assertEqual(DK.due(c, UID, "rano", _ts(DNES, 6, 30))[1], "kontroly.enabled=0")
        man.handle("kontroly_nastav", {"enabled": True}, ctx1)
        # poslat: user odmietnutý; admin pri OFFICE_AI_NOTIFY=0 → ok False (skipped beh), nič neposlané
        self.assertEqual(man.handle("kontroly_poslat", {"kedy": "rano"}, ctx2), {"ok": False, "error": "len admin"})
        self.assertFalse(man.handle("kontroly_poslat", {"kedy": "vecer"}, ctx1)["ok"])
        r = man.handle("kontroly_poslat", {"kedy": "rano"}, ctx1)
        self.assertFalse(r["ok"]); self.assertEqual(r["status"], "skipped"); self.assertEqual(self.sent, [])
        # admin s podvrhnutým odoslaním → ok, beh ok, audit, dedup last_day NEDOTKNUTÝ, spúšťač registra podľa nového času
        self._notify_on()
        r = man.handle("kontroly_poslat", {"kedy": "poobede"}, ctx1)
        self.assertTrue(r["ok"] and r["sent"]); self.assertEqual(len(self.sent), 1)
        b = A.get_beh(c, r["run_id"]); self.assertEqual((b["status"], b["actor"]), ("ok", "ui"))
        self.assertEqual(A.get_automation(c, DK.KEY_POOBEDE)["spustac"], "17:15 denne")
        self.assertIsNone(db.get_setting(c, DK.SETTING_LAST_DAY["poobede"], UID))
        rows = helpers.audit_rows(c, action="kontroly_poslat"); self.assertEqual(len(rows), 2); self.assertEqual(rows[-1]["target"], DK.KEY_POOBEDE)
        st = man.handle("kontroly", {}, ctx1)
        self.assertTrue(st["admin"]); self.assertEqual(st["behy"]["poobede"]["status"], "ok"); self.assertEqual(st["behy"]["rano"]["status"], "skipped")
        # zmena času po existencii záznamu → register spúšťač sa aktualizuje
        man.handle("kontroly_nastav", {"poobede": "16:45"}, ctx1)
        self.assertEqual(A.get_automation(c, DK.KEY_POOBEDE)["spustac"], "16:45 denne")


if __name__ == "__main__":
    unittest.main()
