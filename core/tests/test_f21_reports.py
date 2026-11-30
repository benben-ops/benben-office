"""T21 — F1 ranný súhrn hlásení (6. 11. 2026, plán plans/plan-ranny-suhrn-hlaseni-v2-2026-11-06.md §3, §5 F1).
Dočasná DB (tests/_tmp/t21.db), JSON stavy v tests/_tmp/hlasenia (env HLASENIA_DIR), žiadna sieť (notify.send_telegram a ssh
producenti nahradené), OFFICE_AI_NOTIFY=0 (okrem explicitne mockovaného odoslania v T21.6).
T21.1 write_status validácia (slug, status, period, lines, title, url) + zápis/čítanie.
T21.2 compose bez JSON: posta/zalohy/infra „bez hlásenia od nikdy", sekcia z nastavení (off) chýba, hlavička 🟠 3.
T21.3 starý ts (27 h) → „bez hlásenia od <ts>"; čerstvý JSON → riadky escapované (<b> v riadku).
T21.4 report.<modul>=off vynechá; weekly len v týždennom compose (nastavenie aj period v JSON).
T21.5 limit 4 000 zn. — skrátené riadky, tagy neporušené.
T21.6 daily_tick: dedup report.last_day (2× tick = 1 odoslanie), pred report.time nič, ďalší deň znova; neúspech → backoff + po 3 pokusoch deň uzavretý;
      report.enabled=0 → nič; reports_log.
T21.7 produce_posta z dát DB (prípad za 24 h, otvorená akcia, úloha po termíne, AI-auto dnes).
T21.8 skupiny.json sa zlúči do sekcie 📬; groups_auto._maybe_notify pri report.enabled=1 zapíše JSON a nepošle TG.
T21.9 routy (stub): overview, preview, history, POST send — 403 ne-admin, 409 pri OFFICE_AI_NOTIFY=0.
T21.10 notify.send_telegram parse_mode: bez parametra chýba, s "HTML" prítomný (urlopen nahradený).
T21.11 node --check ui/reports.js, ui/app.js (ak je node).
T21.12 zoznam sekcií: bez nastavenia len všeobecné; s nastavením hlasenia.sekcie poradie („za“), názvy, ikony, predvolený režim, premenovanie
       všeobecnej sekcie; nastavenie v rannej správe aj v prehľade obrazovky.
T21.13 zlý tvar nastavenia: zrozumiteľné vety v prehľade (errors), žiadny pád, dobré položky platia.
T21.14 bez súkromných kontrol a bez skenu stroja: Zálohy a Stav počítača nie sú „ok“, hlavička ich nepočíta medzi skontrolované; evidencia Automatizácie = skipped.
T21.15 texty obrazovky ui/reports.js: bez značiek fáz, bez odkazu na dokument mimo produktu, bez názvov sekcií konkrétnej inštalácie.
"""
import io
import json
import os
import shutil
import subprocess
import time
import unittest
import urllib.request

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HDIR = os.path.join(ROOT, "tests", "_tmp", "hlasenia")
os.environ["HLASENIA_DIR"] = HDIR

from src.store import db  # noqa: E402
from src.modules import reports, notify, groups_auto  # noqa: E402
from src.api import routes_reports  # noqa: E402

UID = 1
NOW = time.mktime((2026, 11, 5, 8, 30, 0, 0, 0, -1))   # štvrtok 5. 11. 2026 08:30 (weekday 3 → nie pondelok)


class _H:
    def __init__(self, uid, role="user", path="/"):
        self._u, self.out, self.code, self.path = {"id": uid, "name": "t", "email": "t@x", "role": role}, None, None, path

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="", code=200, extra_headers=None):
        self.out, self.code = json.loads(body), code


def _clean_dir():
    shutil.rmtree(HDIR, ignore_errors=True)
    os.makedirs(HDIR, exist_ok=True)


SEKCIE = [   # vymyslené sekcie inštalácie (nastavenie hlasenia.sekcie)
    {"kluc": "sklad", "ikona": "📦", "nazov": "Sklad", "rezim": "off", "za": "posta"},
    {"kluc": "dochadzka", "ikona": "🕘", "nazov": "Dochádzka", "za": "sklad"},
    {"kluc": "vozidla", "nazov": "Vozidlá", "rezim": "weekly"},
]
_CHYBA = object()


def _sekcie(hodnota=_CHYBA):
    """Nastavenie hlasenia.sekcie len v pamäti testu (bez argumentu = kľúč v nastaveniach nie je)."""
    if hodnota is _CHYBA:
        db.LOCAL_DEFAULTS.pop(reports.SEKCIE_KEY, None)
    else:
        db.LOCAL_DEFAULTS[reports.SEKCIE_KEY] = hodnota


def _no_producers():
    """Interní producenti bez ssh/systemctl — zapíšu pevné JSON."""
    reports.produce_posta = lambda conn, uid, now=None: reports.write_status("posta", "ok", "Pošta a prípady", ["P1"], ts=reports.now_iso(now))
    reports.produce_zalohy = lambda now=None: reports.write_status("zalohy", "ok", "Zálohy", ["Z1"], ts=reports.now_iso(now))
    reports.produce_infra = lambda now=None: reports.write_status("infra", "warn", "Infra", ["I1"], ts=reports.now_iso(now))


class T21Reports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        helpers.tmp_db("t21")
        helpers.init_db_isolated()
        cls.sekcie_orig = db.LOCAL_DEFAULTS.get(reports.SEKCIE_KEY, _CHYBA)
        cls.orig = (reports.produce_posta, reports.produce_zalohy, reports.produce_infra, notify.send_telegram)

    @classmethod
    def tearDownClass(cls):
        reports.produce_posta, reports.produce_zalohy, reports.produce_infra, notify.send_telegram = cls.orig
        _sekcie(cls.sekcie_orig)

    def setUp(self):
        _clean_dir()
        _sekcie()
        reports.produce_posta, reports.produce_zalohy, reports.produce_infra, notify.send_telegram = self.orig
        conn = db.get_conn()
        conn.execute("DELETE FROM settings WHERE key LIKE 'report.%'")
        conn.execute("DELETE FROM settings WHERE key LIKE 'groups.auto_notify%'")
        conn.execute("DELETE FROM reports_log")
        conn.commit(); conn.close()

    # T21.1
    def test_t21_1_write_status_validation(self):
        for bad in ({"modul": "Zle Meno"}, {"modul": "x", "status": "bad"}, {"modul": "x", "status": "ok", "period": "monthly"},
                    {"modul": "x", "status": "ok", "lines": "nie zoznam"}, {"modul": "x", "status": "ok", "lines": [], "title": ""},
                    {"modul": "x", "status": "ok", "lines": [], "title": "T", "detail_url": "ftp://x"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                reports.write_status(bad.get("modul"), bad.get("status", "ok"), bad.get("title", "T"), bad.get("lines", []),
                                     period=bad.get("period", "daily"), detail_url=bad.get("detail_url"))
        self.assertEqual(os.listdir(HDIR), [])
        p = reports.write_status("zalohy", "ok", "Zálohy", [" a ", "b<b>"], meta={"n": 1}, detail_url="https://x/y")
        self.assertTrue(os.path.isfile(p) and p.endswith("zalohy.json"))
        obj = reports.read_status("zalohy")
        self.assertEqual((obj["modul"], obj["status"], obj["period"], obj["lines"], obj["meta"], obj["detail_url"]),
                         ("zalohy", "ok", "daily", ["a", "b<b>"], {"n": 1}, "https://x/y"))
        self.assertIsNotNone(reports.parse_ts(obj["ts"]))
        with open(os.path.join(HDIR, "rozbity.json"), "w") as f:
            f.write("{nie json")
        self.assertIsNone(reports.read_status("rozbity"))
        self.assertEqual(set(reports.list_status()), {"zalohy"})

    # T21.2
    def test_t21_2_compose_missing(self):
        _sekcie(SEKCIE)
        conn = db.get_conn()
        try:
            text = reports.compose(conn, UID, NOW)
        finally:
            conn.close()
        self.assertTrue(text.startswith("<b>🌅 Ranný súhrn · štvrtok 5. 11. 2026 · 🟢 0/3 modulov OK | 🟠 3 upozornení | 🔴 0 alarmov</b>"), text[:120])
        for m in ("posta", "zalohy", "infra"):
            self.assertIn(f"⚠️ {m}: bez hlásenia od nikdy", text)
        self.assertNotIn("Sklad", text)
        self.assertNotIn("Dochádzka", text)
        self.assertIn(f'<a href="{reports.PAGE_URL}">Hlásenia', text) if reports.PAGE_URL else self.assertNotIn('#hlasenia', text)
        self.assertLessEqual(len(text), reports.LIMIT)

    # T21.3
    def test_t21_3_stale_and_fresh(self):
        reports.write_status("zalohy", "ok", "Zálohy", ["staré"], ts=reports.now_iso(NOW - 27 * 3600))
        reports.write_status("posta", "alarm", "Pošta & prípady", ["riadok <b>tučný</b> & spol"], ts=reports.now_iso(NOW - 3600))
        conn = db.get_conn()
        try:
            text = reports.compose(conn, UID, NOW)
        finally:
            conn.close()
        self.assertIn("⚠️ zalohy: bez hlásenia od 4. 11. 05:30", text)
        self.assertNotIn("staré", text)
        self.assertIn("<b>📬 Pošta &amp; prípady</b> 🔴", text)
        self.assertIn("riadok &lt;b&gt;tučný&lt;/b&gt; &amp; spol", text)
        self.assertIn("🟢 0/3 modulov OK | 🟠 2 upozornení | 🔴 1 alarmov", text)

    # T21.4
    def test_t21_4_mode_off_weekly(self):
        for m in ("posta", "zalohy", "infra"):
            reports.write_status(m, "ok", m, [f"{m}-riadok"], ts=reports.now_iso(NOW))
        _sekcie(SEKCIE)
        reports.write_status("sklad", "ok", "Sklad", ["eko-riadok"], ts=reports.now_iso(NOW))
        reports.write_status("repa", "warn", "Repá", ["repa-riadok"], period="weekly", ts=reports.now_iso(NOW - 3 * 86400))
        conn = db.get_conn()
        try:
            db.set_settings(conn, {"report.zalohy": "off", "report.sklad": "weekly"}, UID)
            daily = reports.compose(conn, UID, NOW)
            weekly = reports.compose(conn, UID, NOW, weekly=True)
        finally:
            conn.close()
        self.assertNotIn("zalohy", daily); self.assertNotIn("Zálohy", daily)
        self.assertNotIn("eko-riadok", daily); self.assertNotIn("repa-riadok", daily)      # weekly nastavenie / weekly period → len pondelok
        self.assertIn("posta-riadok", daily); self.assertIn("infra-riadok", daily)
        self.assertIn("eko-riadok", weekly); self.assertIn("repa-riadok", weekly); self.assertIn("(týždenný)", weekly)
        self.assertNotIn("Zálohy", weekly)
        self.assertLess(weekly.index("<b>📦 Sklad"), weekly.index("<b>🖥 infra"))   # poradie zo zoznamu sekcií („za“: posta)
        self.assertLess(weekly.index("<b>🧩 Vozidlá"), weekly.index("<b>🧩 Repá"))   # sekcia z nastavení pred voľným stavovým súborom

    # T21.5
    def test_t21_5_limit_4000(self):
        reports.write_status("posta", "ok", "Pošta", [f"riadok {i} " + "x" * 200 for i in range(40)], ts=reports.now_iso(NOW))
        reports.write_status("zalohy", "ok", "Zálohy", ["z <b>" + "y" * 500], ts=reports.now_iso(NOW))
        reports.write_status("infra", "ok", "Infra", ["krátky"], ts=reports.now_iso(NOW))
        conn = db.get_conn()
        try:
            text = reports.compose(conn, UID, NOW)
        finally:
            conn.close()
        self.assertLessEqual(len(text), reports.LIMIT)
        self.assertGreater(len(text), 3000)
        self.assertEqual(text.count("<b>"), text.count("</b>"))
        self.assertEqual(text.count("<a "), text.count("</a>"))
        self.assertIn("…", text)
        self.assertIn("krátky", text)
        self.assertTrue(text.endswith("Hlásenia · detail a história</a>"))
        import re
        self.assertFalse(re.search(r"<(?!/?(b|i|a)\b)", text), "cudzí tag / zlomený tag")

    # T21.6
    def test_t21_6_daily_tick_dedup(self):
        _no_producers()
        sent = []
        notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None, reply_markup=None, parse_mode=None: (sent.append((text, parse_mode)), True)[1]
        conn = db.get_conn()
        db.set_settings(conn, {"notify.enabled": "1", "report.time": "07:00"}, UID)
        conn.close()
        os.environ["OFFICE_AI_NOTIFY"] = "1"
        try:
            self.assertIsNone(reports.daily_tick(NOW))                       # report.enabled=0 (default) → nič
            conn = db.get_conn(); db.set_settings(conn, {"report.enabled": "1"}, UID); conn.close()
            self.assertIsNone(reports.daily_tick(NOW - 2 * 3600))            # 06:30 < 07:00
            res = reports.daily_tick(NOW)
            self.assertTrue(res and res["sent"] and res["kind"] == "daily")
            self.assertIsNone(reports.daily_tick(NOW + 60))                   # dedup report.last_day
            self.assertIsNone(reports.daily_tick(NOW + 10 * 3600))
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][1], "HTML")
            self.assertIn("P1", sent[0][0]); self.assertIn("I1", sent[0][0])
            # ďalší deň znova (piatok)
            self.assertTrue(reports.daily_tick(NOW + 86400)["sent"])
            self.assertEqual(len(sent), 2)
            # pondelok 9. 11. → weekly
            res = reports.daily_tick(NOW + 4 * 86400)
            self.assertEqual(res["kind"], "weekly")
            # neúspech: backoff 10 min, po 3 pokusoch deň uzavretý
            notify.send_telegram = lambda *a, **k: False
            t0 = NOW + 5 * 86400
            r = reports.daily_tick(t0); self.assertTrue(r and not r["sent"])
            self.assertIsNone(reports.daily_tick(t0 + 60))
            self.assertTrue(reports.daily_tick(t0 + 700) is not None)
            self.assertTrue(reports.daily_tick(t0 + 1400) is not None)
            self.assertIsNone(reports.daily_tick(t0 + 2100))                 # 3 neúspechy → last_day
            conn = db.get_conn()
            try:
                self.assertEqual(db.get_setting(conn, "report.last_day", UID), time.strftime("%Y-%m-%d", time.localtime(t0)))
                self.assertEqual(db.get_setting(conn, "report.fail_n", UID), "0")
                rows = reports.history(conn, days=3650)
            finally:
                conn.close()
            self.assertEqual([r["sent_ok"] for r in rows], [0, 0, 0, 1, 1, 1])
            self.assertEqual(rows[-1]["kind"], "daily"); self.assertEqual(rows[0]["day"], time.strftime("%Y-%m-%d", time.localtime(t0)))
            # OFFICE_AI_NOTIFY=0 → tick nič nerobí
            os.environ["OFFICE_AI_NOTIFY"] = "0"
            self.assertIsNone(reports.daily_tick(NOW + 10 * 86400))
            self.assertEqual(len(sent), 3)
        finally:
            os.environ["OFFICE_AI_NOTIFY"] = "0"

    # T21.7
    def test_t21_7_produce_posta(self):
        conn = db.get_conn()
        try:
            today = time.strftime("%Y-%m-%d", time.localtime(NOW))
            yesterday = time.strftime("%Y-%m-%d", time.localtime(NOW - 86400))
            from datetime import datetime, timezone
            conn.execute("INSERT INTO cases(id, user_id, kind, title, created_at) VALUES (?,?,?,?,?)",
                         ("t21-case", UID, "email", "T21", datetime.fromtimestamp(NOW - 3600, timezone.utc).isoformat()))
            conn.execute("INSERT INTO cases(id, user_id, kind, title, created_at) VALUES (?,?,?,?,?)",
                         ("t21-old", UID, "email", "T21 old", datetime.fromtimestamp(NOW - 3 * 86400, timezone.utc).isoformat()))
            conn.execute("INSERT INTO case_actions(user_id, case_id, kind, status) VALUES (?,?,?,?)", (UID, "t21-case", "reply", "pending"))
            conn.execute("INSERT INTO case_actions(user_id, case_id, kind, status) VALUES (?,?,?,?)", (UID, "t21-case", "task", "done"))
            conn.execute("INSERT INTO tasks(id, user_id, title, due, status) VALUES (?,?,?,?,?)", ("t21-t1", UID, "po termíne", yesterday, "open"))
            conn.execute("INSERT INTO tasks(id, user_id, title, due, status) VALUES (?,?,?,?,?)", ("t21-t2", UID, "🤖 AI-auto [x]: dnes", today, "open"))
            conn.execute("INSERT INTO tasks(id, user_id, title, due, status) VALUES (?,?,?,?,?)", ("t21-t3", UID, "🤖 AI-auto [x]: hotová", yesterday, "done"))
            m0 = reports._midnight(NOW)
            conn.execute("INSERT INTO audit_log(ts, user_id, actor, action, target, ok, detail) VALUES (?,?,?,?,?,1,?)",
                         (int(m0 - 3600), UID, "claude-auto", "auto_reply", "helka", "email x"))
            conn.execute("INSERT INTO audit_log(ts, user_id, actor, action, target, ok, detail) VALUES (?,?,?,?,?,1,?)",
                         (int(m0 - 7200), UID, "claude-auto", "tg_send", "helka", "tg"))
            conn.execute("INSERT INTO audit_log(ts, user_id, actor, action, target, ok, detail) VALUES (?,?,?,?,?,1,?)",
                         (int(m0 - 7000), UID, "claude-auto", "auto_reply", "helka", "telegram dup"))   # duplicita tg → nepočíta sa
            conn.execute("INSERT INTO audit_log(ts, user_id, actor, action, target, ok, detail) VALUES (?,?,?,?,?,1,?)",
                         (int(m0 + 60), UID, "claude-auto", "auto_reply", "lidka", "dnes, nie včera"))
            conn.commit()
            reports.produce_posta(conn, UID, NOW)
        finally:
            conn.close()
        obj = reports.read_status("posta")
        self.assertEqual(obj["status"], "ok")
        self.assertEqual(obj["lines"][0], "Nové prípady za 24 h: 1 · otvorené akcie: 1")
        self.assertEqual(obj["lines"][1], "AUTO odpovede včera: 2/40 (1 prípad)")   # id prípadu (môže byť e-mail) do správy nejde
        self.assertEqual(obj["lines"][2], "Úlohy po termíne: 1 · 🤖 AI-auto dnes: 1")
        self.assertEqual(obj["meta"]["ai_auto_overdue"], 0)

    # T21.8
    def test_t21_8_groups_merge(self):
        reports.write_status("posta", "ok", "Pošta a prípady", ["P1"], ts=reports.now_iso(NOW))
        reports.write_status("skupiny", "ok", "Automatika skupín", ["🤖 Automatika skupín: 5 mailov v 2 behoch", "• 📰 Newslettre: 5 × prečítané"], ts=reports.now_iso(NOW))
        reports.write_status("zalohy", "ok", "Zálohy", ["Z1"], ts=reports.now_iso(NOW))
        reports.write_status("infra", "ok", "Infra", ["I1"], ts=reports.now_iso(NOW))
        conn = db.get_conn()
        try:
            text = reports.compose(conn, UID, NOW)
            self.assertIn("P1\n🤖 Automatika skupín: 5 mailov v 2 behoch\n• 📰 Newslettre: 5 × prečítané", text)
            self.assertNotIn("<b>🧩 skupiny", text)
            self.assertIn("🟢 3/3 modulov OK", text)
            # groups_auto._maybe_notify: report.enabled=1 → JSON skupiny, žiadny TG
            os.remove(os.path.join(HDIR, "skupiny.json"))
            calls = []
            notify.send_telegram = lambda *a, **k: (calls.append(a), True)[1]
            db.set_settings(conn, {"groups.auto_notify": "1", "notify.enabled": "1", "report.enabled": "1"}, UID)
            groups_auto.today = lambda conn_, uid, now=None: [{"applied": 3, "icon": "📰", "name": "News", "action": "mark_read"}]
        finally:
            conn.close()
        os.environ["OFFICE_AI_NOTIFY"] = "1"
        try:
            self.assertFalse(groups_auto._maybe_notify(UID, NOW))
            obj = reports.read_status("skupiny")
            self.assertEqual(obj["lines"], ["🤖 Automatika skupín 2026-11-05: 3 mailov v 1 behoch", "• 📰 News: 3 × prečítané"])
            self.assertEqual(calls, [])
            # report.enabled=0 → pôvodné správanie (TG súhrn + dedup)
            conn = db.get_conn(); db.set_settings(conn, {"report.enabled": "0"}, UID); conn.close()
            self.assertTrue(groups_auto._maybe_notify(UID, NOW))
            self.assertEqual(len(calls), 1)
            self.assertFalse(groups_auto._maybe_notify(UID, NOW + 60))
        finally:
            os.environ["OFFICE_AI_NOTIFY"] = "0"
            del groups_auto.today

    # T21.9
    def test_t21_9_routes(self):
        _no_producers()
        h = _H(UID, "admin", "/api/reports/overview")
        self.assertTrue(routes_reports.handle_get(h, "/api/reports/overview"))
        self.assertTrue(h.out["ok"])
        mods = {m["modul"]: m for m in h.out["modules"]}
        self.assertEqual([m["modul"] for m in h.out["modules"]], ["posta", "zalohy", "infra"])   # bez nastavenia len všeobecné sekcie
        self.assertEqual(h.out["errors"], [])
        _sekcie(SEKCIE)
        self.assertTrue(routes_reports.handle_get(h, "/api/reports/overview"))
        mods = {m["modul"]: m for m in h.out["modules"]}
        self.assertEqual([m["modul"] for m in h.out["modules"]], ["posta", "sklad", "dochadzka", "zalohy", "infra", "vozidla"])
        self.assertIs(mods["sklad"]["pending"], True); self.assertEqual(mods["sklad"]["mode"], "off")
        self.assertIs(mods["posta"]["pending"], False)
        self.assertEqual(mods["posta"]["mode"], "daily"); self.assertIsNone(mods["posta"]["ts"])
        self.assertEqual(h.out["settings"]["time"], "07:00"); self.assertFalse(h.out["settings"]["enabled"])
        h = _H(UID, "user", "/api/reports/preview?weekly=1")   # 25. 11. 2026: Hlásenia len správca
        self.assertTrue(routes_reports.handle_get(h, "/api/reports/preview"))
        self.assertEqual(h.code, 403)
        h = _H(UID, "admin", "/api/reports/preview?weekly=1")
        self.assertTrue(routes_reports.handle_get(h, "/api/reports/preview"))
        self.assertEqual(h.out["kind"], "weekly"); self.assertIn("P1", h.out["text"]); self.assertLessEqual(h.out["length"], 4000)
        self.assertTrue(os.path.isfile(os.path.join(HDIR, "infra.json")))
        h = _H(UID, "user", "/api/reports/send")
        self.assertTrue(routes_reports.handle_post(h, "/api/reports/send", {}))
        self.assertEqual(h.code, 403)
        h = _H(UID, "admin", "/api/reports/send")
        self.assertTrue(routes_reports.handle_post(h, "/api/reports/send", {}))
        self.assertEqual(h.code, 409); self.assertEqual(h.out["reason"], "OFFICE_AI_NOTIFY=0"); self.assertIn("Z1", h.out["text"])
        h = _H(UID, "user", "/api/reports/history?days=30")
        self.assertTrue(routes_reports.handle_get(h, "/api/reports/history"))
        self.assertEqual(h.code, 403)
        h = _H(UID, "admin", "/api/reports/history?days=30")
        self.assertTrue(routes_reports.handle_get(h, "/api/reports/history"))
        self.assertEqual(h.out["rows"], [])
        self.assertFalse(routes_reports.handle_get(_H(UID), "/api/groups"))
        self.assertFalse(routes_reports.handle_post(_H(UID), "/api/settings", {}))

    # T21.10
    def test_t21_10_send_telegram_parse_mode(self):
        seen = []

        class _Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_urlopen(req, timeout=None):
            seen.append(dict(urllib.parse.parse_qsl(req.data.decode())))
            return _Resp(b'{"ok": true}')
        import urllib.parse
        orig_open, orig_tok, orig_chat = urllib.request.urlopen, notify._token, notify._chat_id
        urllib.request.urlopen, notify._token, notify._chat_id = fake_urlopen, (lambda c, u=1: "T"), (lambda c, u=1: "42")
        try:
            self.assertTrue(notify.send_telegram("a", UID))
            self.assertTrue(notify.send_telegram("<b>b</b>", UID, parse_mode="HTML"))
        finally:
            urllib.request.urlopen, notify._token, notify._chat_id = orig_open, orig_tok, orig_chat
        self.assertNotIn("parse_mode", seen[0]); self.assertEqual(seen[0]["text"], "a")
        self.assertEqual(seen[1]["parse_mode"], "HTML"); self.assertEqual(seen[1]["text"], "<b>b</b>")

    # T21.11
    def test_t21_11_node_check(self):
        if not shutil.which("node"):
            self.skipTest("node nie je dostupný")
        for f in ("reports.js", "app.js"):
            r = subprocess.run(["node", "--check", os.path.join(ROOT, "ui", f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{f}: {r.stderr[:300]}")
        with open(os.path.join(ROOT, "ui", "index.html"), encoding="utf-8") as f:
            self.assertIn('<script src="reports.js">', f.read())
        from src.api import routes_static
        self.assertIn("/reports.js", routes_static.STATIC)

    # T21.12
    def test_t21_12_zoznam_sekcii(self):
        z = reports.zoznam()
        self.assertEqual(z["sekcie"], [("posta", "📬", "Pošta a prípady"), ("zalohy", "💾", "Zálohy"), ("infra", "🖥", "Stav počítača")])
        self.assertEqual((z["rezim"], z["z_nastaveni"], z["chyby"]), ({"posta": "daily", "zalohy": "daily", "infra": "daily"}, set(), []))
        _sekcie([])
        self.assertEqual([m[0] for m in reports.zoznam()["sekcie"]], ["posta", "zalohy", "infra"])
        _sekcie(SEKCIE + [{"kluc": "infra", "nazov": "Servery"}])
        z = reports.zoznam()
        self.assertEqual(z["sekcie"], [("posta", "📬", "Pošta a prípady"), ("sklad", "📦", "Sklad"), ("dochadzka", "🕘", "Dochádzka"),
                                       ("zalohy", "💾", "Zálohy"), ("infra", "🖥", "Servery"), ("vozidla", "🧩", "Vozidlá")])
        self.assertEqual(z["rezim"], {"posta": "daily", "zalohy": "daily", "infra": "daily", "sklad": "off", "dochadzka": "off", "vozidla": "weekly"})
        self.assertEqual((z["z_nastaveni"], z["chyby"]), ({"sklad", "dochadzka", "vozidla"}, []))
        conn = db.get_conn()
        try:
            self.assertEqual([reports.mode(conn, UID, m) for m in ("sklad", "vozidla", "infra", "volny-slug")], ["off", "weekly", "daily", "daily"])
            db.set_settings(conn, {"report.sklad": "daily", "report.dochadzka": "daily"}, UID)
            denna = reports.compose(conn, UID, NOW)
            tyzdenna = reports.compose(conn, UID, NOW, weekly=True)
            ov = reports.overview(conn, UID, NOW)
        finally:
            conn.close()
        poradie = [denna.index(x) for x in ("<b>📬 Pošta a prípady</b>", "<b>📦 Sklad</b>", "<b>🕘 Dochádzka</b>", "<b>💾 Zálohy</b>", "<b>🖥 Servery</b>")]
        self.assertEqual(poradie, sorted(poradie))
        self.assertIn("🟢 0/5 modulov OK | 🟠 5 upozornení", denna); self.assertNotIn("Vozidlá", denna)
        self.assertIn("⚠️ sklad: bez hlásenia od nikdy", denna)
        self.assertLess(tyzdenna.index("<b>🖥 Servery</b>"), tyzdenna.index("<b>🧩 Vozidlá</b>"))
        self.assertEqual([(m["modul"], m["name"], m["emoji"], m["mode"], m["pending"], m["internal"]) for m in ov["modules"]],
                         [("posta", "Pošta a prípady", "📬", "daily", False, True), ("sklad", "Sklad", "📦", "daily", True, False),
                          ("dochadzka", "Dochádzka", "🕘", "daily", True, False), ("zalohy", "Zálohy", "💾", "daily", False, True),
                          ("infra", "Servery", "🖥", "daily", False, True), ("vozidla", "Vozidlá", "🧩", "weekly", True, False)])

    # T21.13
    def test_t21_13_zly_tvar_nastavenia(self):
        _sekcie({"kluc": "sklad"})                       # nie zoznam
        z = reports.zoznam()
        self.assertEqual([m[0] for m in z["sekcie"]], ["posta", "zalohy", "infra"])
        self.assertEqual(len(z["chyby"]), 1); self.assertIn("musí byť zoznam", z["chyby"][0])
        _sekcie(["sklad", {"kluc": "Zlý Kľúč", "nazov": "X"}, {"kluc": "bez-nazvu"}, {"kluc": "skupiny", "nazov": "S"},
                 {"kluc": "sklad", "nazov": "Sklad", "rezim": "mesacne", "za": "neexistuje"}, {"kluc": "sklad", "nazov": "Sklad 2"},
                 {"kluc": "dlhy", "nazov": "n" * 61}, None, {"kluc": "dobra", "nazov": "Dobrá", "rezim": "daily", "za": "posta"}])
        z = reports.zoznam()
        self.assertEqual(z["sekcie"], [("posta", "📬", "Pošta a prípady"), ("dobra", "🧩", "Dobrá"), ("zalohy", "💾", "Zálohy"),
                                       ("infra", "🖥", "Stav počítača"), ("sklad", "🧩", "Sklad")])
        self.assertEqual((z["rezim"]["sklad"], z["rezim"]["dobra"]), ("off", "daily"))
        self.assertEqual(len(z["chyby"]), 9, z["chyby"])
        for veta in z["chyby"]:
            self.assertTrue(veta.startswith("hlasenia.sekcie, položka "), veta)
            self.assertNotIn("Traceback", veta)
        conn = db.get_conn()
        try:
            text = reports.compose(conn, UID, NOW)            # služba pri zlom nastavení nespadne
            ov = reports.overview(conn, UID, NOW)
        finally:
            conn.close()
        self.assertIn("<b>🧩 Dobrá</b>", text)
        self.assertEqual(ov["errors"], z["chyby"])
        h = _H(UID, "admin", "/api/reports/overview")
        self.assertTrue(routes_reports.handle_get(h, "/api/reports/overview"))
        self.assertEqual((h.code, len(h.out["errors"])), (200, 9))

    # T21.14
    def test_t21_14_bez_kontrol_nie_je_ok(self):
        orig_local = reports._local
        reports._local = lambda: None                     # inštalácia bez súkromného súboru kontrol
        orig_sken = db.LOCAL_DEFAULTS.pop("stroj.priecinok", None)   # …a bez nastaveného skenu stroja (so skenom: tests/test_hlasenia_sken.py)
        conn = db.get_conn()
        try:
            reports.write_status("posta", "ok", "Pošta a prípady", ["P1"], ts=reports.now_iso(NOW))
            reports.produce_zalohy(NOW); reports.produce_infra(NOW)
            text = reports.compose(conn, UID, NOW)
            ov = {m["modul"]: m for m in reports.overview(conn, UID, NOW)["modules"]}
            from src.modules import automatizacia as A
            A.adapter_reports(conn)
            behy = {k: A.posledny_beh(conn, f"hlasenie-{k}") for k in ("posta", "zalohy", "infra")}
        finally:
            reports._local = orig_local
            if orig_sken is not None:
                db.LOCAL_DEFAULTS["stroj.priecinok"] = orig_sken
            conn.close()
        for k, nazov in (("zalohy", "Zálohy"), ("infra", "Stav počítača")):
            obj = reports.read_status(k)
            self.assertEqual((obj["status"], obj["title"], obj["lines"]), ("warn", nazov, ["v tejto inštalácii sa zatiaľ nekontroluje"]))
            self.assertTrue(ov[k]["unchecked"])
            self.assertEqual(behy[k]["status"], "skipped")
            self.assertIn("zatiaľ nekontroluje", behy[k]["vysledok"]); self.assertNotIn("reports_local", behy[k]["vysledok"])
        self.assertFalse(ov["posta"]["unchecked"]); self.assertEqual(behy["posta"]["status"], "ok")
        self.assertIn("🟢 1/1 kontrolovaných v poriadku | 🟠 0 upozornení | 🔴 0 alarmov | ⚪ 2 bez kontroly</b>", text)
        self.assertNotIn("3/3", text); self.assertNotIn("reports_local", text); self.assertNotIn("nie sú nastavené", text)
        self.assertIn("<b>💾 Zálohy</b> ⚪", text); self.assertIn("<b>🖥 Stav počítača</b> ⚪", text)
        # sekcia so skutočnou kontrolou (stav bez značky) sa počíta ako doteraz
        reports.write_status("zalohy", "ok", "Zálohy", ["Z1"], ts=reports.now_iso(NOW))
        reports.write_status("infra", "warn", "Infra", ["I1"], ts=reports.now_iso(NOW))
        conn = db.get_conn()
        try:
            text = reports.compose(conn, UID, NOW)
        finally:
            conn.close()
        self.assertIn("🟢 2/3 modulov OK | 🟠 1 upozornení | 🔴 0 alarmov</b>", text); self.assertNotIn("⚪", text)

    # T21.15
    def test_t21_15_texty_obrazovky(self):
        import re
        with open(os.path.join(ROOT, "ui", "reports.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIsNone(re.search(r"\bF[0-9]\b", js), "značka fázy v texte obrazovky")
        for zle in ("producent", "docs/", "schema-v1", "bez JSON", "reports_local"):
            self.assertNotIn(zle, js)
        for subor in ("ui/reports.js", "src/modules/reports.py", "src/api/routes_reports.py"):
            with open(os.path.join(ROOT, subor), encoding="utf-8") as f:
                obsah = f.read().lower()
            self.assertNotIn("we" + "bshop", obsah, subor)      # názvy sekcií konkrétnej inštalácie do programu nepatria
            self.assertNotIn("ekono" + "mika", obsah, subor)
        self.assertIn("čaká na údaje", js); self.assertIn("nekontroluje sa", js); self.assertIn("ov.errors", js)
        self.assertIn("Teraz v súhrne", js)                       # veta o obsahu súhrnu sa skladá zo skutočného zoznamu sekcií


if __name__ == "__main__":
    unittest.main()
