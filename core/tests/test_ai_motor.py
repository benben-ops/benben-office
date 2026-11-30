"""AI motor (17. 11. 2026) – src/modules/ai_motor.py: vypnuté predvolene (žiadny príkaz sa nespustí), stav, celé prihlásenie odkazom a kódom,
zlý kód, zrušenie, odhlásenie. Program claude je nahradený skriptom v tests/_tmp (žiadna sieť, žiadny skutočný účet, žiadny skutočný claude).
Centrála (18. 11. 2026): beží alebo sa to nedá zistiť → režim „len stav“ – náhradný program sa nespustí ani raz (nevznikne jeho stopa),
prihlásenie a odhlásenie vracajú 409, skúška ide cez engine.run_claude s prázdnou konfiguráciou MCP. Program tmux je tiež nahradený skriptom."""
import json
import os
import sys
import unittest
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
from tests import helpers  # noqa: E402
from src.store import db  # noqa: E402
from src.modules import ai_motor, ai_motor_stav, centrala  # noqa: E402
from src.api import routes_ai_motor  # noqa: E402
from src.ai import engine  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
d = os.path.dirname(os.path.abspath(__file__))
m = os.path.join(d, "prihlaseny")
a = sys.argv[1:]
with open(os.path.join(d, "stopa"), "a", encoding="utf-8") as f: f.write(" ".join(a) + "\n")   # stopa: každé spustenie náhradného programu
if a == ["--version"]: print("9.9.9 (Fake Claude)")
elif a[:2] == ["auth", "status"]: print(json.dumps({"loggedIn": os.path.exists(m), "authMethod": "claude.ai" if os.path.exists(m) else "none", "loginExpiresAt": None}))
elif a[:2] == ["auth", "logout"]:
    if os.path.exists(m): os.remove(m)
elif a[:2] == ["auth", "login"]:
    print("Opening browser to sign in…"); print("If the browser didn't open, visit: https://prihlasenie.test/authorize?state=abc"); sys.stdout.write("Paste code here if prompted > "); sys.stdout.flush()
    if sys.stdin.readline().strip() == "KOD-123": open(m, "w").close(); print("ok")
    else: print("zly kod"); sys.exit(1)
elif a[:1] == ["-p"]: sys.stdin.read(); print("OK")
'''
FAKE_TMUX = "#!/bin/sh\n# náhrada tmux: has-session -t =<okno> → 0 len pre okno 'skuska'\n[ \"$1\" = has-session ] && [ \"$3\" = '=skuska' ] && exit 0\nexit 1\n"


def _spustitelny(cesta, obsah):
    if os.path.exists(cesta):
        os.remove(cesta)
    with os.fdopen(os.open(cesta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "w", encoding="utf-8") as f:   # spustiteľný hneď pri vzniku
        f.write(obsah)


class _H:
    def __init__(self, role="admin"):
        self._u, self.out = {"id": 1, "name": "t", "email": "t@x", "role": role}, None

    def _auth_user(self):
        return self._u

    def post(self, action, **extra):
        assert routes_ai_motor.handle_post(self, "/api/ai_motor", dict(action=action, **extra))
        return self.out

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, json.loads(body) if body else None)


class TAiMotor(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("aimotor")
        db.init_db()
        d = os.path.join(helpers.TMP_DIR, "aimotor"); os.makedirs(d, exist_ok=True)
        self.bin, self.tmux = os.path.join(d, "claude"), os.path.join(d, "tmux")
        self.marker, self.stopa = os.path.join(d, "prihlaseny"), os.path.join(d, "stopa")
        _spustitelny(self.bin, FAKE); _spustitelny(self.tmux, FAKE_TMUX)
        for f in (self.marker, self.stopa):
            if os.path.exists(f):
                os.remove(f)
        self.p = [mock.patch.object(ai_motor, "binary", lambda: self.bin), mock.patch.object(centrala, "_tmux", lambda: self.tmux),
                  mock.patch.dict(db.APP_DEFAULTS, {"ai.motor_ui": "1", "centrala.tmux_session": ""})]   # prázdne = inštalácia centrálu nemá
        for p in self.p:
            p.start(); self.addCleanup(p.stop)       # úklid v opačnom poradí (aj voči _centrala), nastavenia sa nevylejú do iných testov

    def tearDown(self):
        ai_motor.login_cancel()

    def _centrala(self, okno):
        p = mock.patch.dict(db.APP_DEFAULTS, {"centrala.tmux_session": okno}); p.start(); self.addCleanup(p.stop)

    def test_vypnute_predvolene_nic_nespusta(self):
        with mock.patch.dict(db.APP_DEFAULTS, {"ai.motor_ui": ""}), mock.patch.object(ai_motor, "_run", side_effect=AssertionError("príkaz sa nesmie spustiť")):
            s = ai_motor.status()                      # krok S5: vypnuté = len zobrazenie spôsobu platby (tests/test_ai_motor_platba.py)
            self.assertEqual({k: v for k, v in s.items() if k != "platba"}, {"ok": True, "enabled": False}); self.assertFalse(s["platba"]["meni_sa"])
            self.assertFalse(ai_motor.login_start()["ok"]); self.assertFalse(ai_motor.logout()["ok"]); self.assertFalse(ai_motor.test()["ok"])
        self.assertFalse(os.path.exists(self.stopa))

    def test_stav(self):
        s = ai_motor.status()
        self.assertTrue(s["enabled"] and s["installed"]); self.assertEqual(s["version"], "9.9.9 (Fake Claude)"); self.assertFalse(s["logged_in"]); self.assertFalse(s["login_pending"])
        self.assertEqual((s["rezim"], s["centrala"]), ("plny", "nema")); self.assertIsNone(s["posledny_beh"])

    def test_prihlasenie_odkazom_a_kodom_a_odhlasenie(self):
        r = ai_motor.login_start()
        self.assertTrue(r["ok"], r); self.assertEqual(r["url"], "https://prihlasenie.test/authorize?state=abc")
        s = ai_motor.status(); self.assertTrue(s["login_pending"]); self.assertEqual(s["login_url"], r["url"])
        r = ai_motor.login_code("KOD-123")
        self.assertTrue(r["ok"], r); self.assertTrue(r["status"]["logged_in"]); self.assertFalse(r["status"]["login_pending"])
        self.assertTrue(ai_motor.logout()["ok"]); self.assertFalse(ai_motor.status()["logged_in"])

    def test_zly_kod_a_neplatny_vstup(self):
        self.assertTrue(ai_motor.login_start()["ok"])
        for zly in ("", "a\nb", "x" * 601):
            self.assertEqual(ai_motor.login_code(zly)["error"], "neplatný kód")
        r = ai_motor.login_code("iny-kod")
        self.assertFalse(r["ok"]); self.assertFalse(r["status"]["logged_in"])
        self.assertIn("neprebieha", ai_motor.login_code("KOD-123")["error"])       # po pokuse je prihlásenie ukončené

    def test_zrusenie(self):
        self.assertTrue(ai_motor.login_start()["ok"]); self.assertTrue(ai_motor.login_cancel()["ok"]); self.assertFalse(ai_motor.status()["login_pending"])

    def test_centrala_nebezi_plny_rezim_cez_http(self):
        self._centrala("ine-okno")                       # okno s týmto názvom náhradný tmux nepozná → nebeží
        h = _H(); self.assertTrue(routes_ai_motor.handle_get(h, "/api/ai_motor"))
        self.assertEqual(h.out[0], 200); self.assertEqual((h.out[1]["rezim"], h.out[1]["centrala"], h.out[1]["version"]), ("plny", "nebezi", "9.9.9 (Fake Claude)"))
        kod, r = _H().post("login_start"); self.assertEqual(kod, 200); self.assertTrue(r["ok"], r)
        self.assertEqual(_H().post("login_cancel")[0], 200); self.assertEqual(_H().post("logout")[0], 200)
        self.assertEqual(_H("user").post("logout")[0], 403)

    def _len_stav(self, centrala_stav):
        """Spoločné overenie režimu „len stav“: žiadne spustenie náhradného programu, 409 na prihlásenie aj odhlásenie, skúška cez engine."""
        with mock.patch.object(ai_motor, "_run", side_effect=AssertionError("príkaz sa nesmie spustiť")), \
                mock.patch.object(ai_motor.pty, "fork", side_effect=AssertionError("prihlasovací príkaz sa nesmie spustiť")):
            h = _H(); self.assertTrue(routes_ai_motor.handle_get(h, "/api/ai_motor")); s = h.out[1]
            self.assertEqual((h.out[0], s["rezim"], s["centrala"]), (200, "len_stav", centrala_stav)); self.assertTrue(s["rezim_dovod"])
            self.assertTrue(s["installed"]); self.assertEqual(s["version"], ""); self.assertIsNone(s["logged_in"])   # verzia: nezistená bez spustenia
            self.assertEqual(s["ucet"], ai_motor_stav.UCET_CENTRALA); self.assertFalse(s["login_pending"])
            self.assertEqual(s["engine"], str(db.load_settings()["ai"]["engine"])); self.assertEqual(s["model"], str(db.load_settings()["ai"]["model"]))
            for akcia, extra in (("login_start", {}), ("login_code", {"code": "KOD-123"}), ("logout", {})):
                kod, r = _H().post(akcia, **extra)
                self.assertEqual(kod, 409, akcia); self.assertFalse(r["ok"]); self.assertIn("beží centrála", r["error"]); self.assertNotIn("http", r)
            self.assertEqual(_H().post("login_cancel")[0], 200)
            with mock.patch.object(engine, "run_claude", return_value="OK") as rc:
                kod, r = _H().post("test")
            self.assertEqual((kod, r["ok"], r["answer"]), (200, True, "OK")); self.assertEqual(rc.call_count, 1)
            self.assertEqual(rc.call_args.kwargs, {"ucel": "skuska"})        # 19. 11. 2026: len účel pre počítadlo dopytov; bez nástrojov a bez čítania súborov (predvolené = 0 nástrojov)
            pb = ai_motor.status()["posledny_beh"]; self.assertEqual((pb["ok"], pb["zdroj"]), (True, "skúška motora")); self.assertGreater(pb["ts"], 0)
        self.assertFalse(os.path.exists(self.stopa), "náhradný program claude sa v režime len stav nesmie spustiť")
        self.assertFalse(os.path.exists(self.marker))

    def test_centrala_bezi_len_stav(self):
        self._centrala("skuska"); self._len_stav("bezi")

    def test_centrala_nezname_je_bezpecny_rezim(self):
        self._centrala("skuska")
        with mock.patch.object(centrala, "_tmux", lambda: None):                       # tmux na počítači nie je
            self._len_stav("nezname")
        with mock.patch.object(centrala, "_tmux", lambda: self.tmux + "-niet"):        # tmux zlyhá pri spustení
            self._len_stav("nezname")
        self._centrala("zlý názov!")                                                   # nastavenie v nepovolenom tvare
        self._len_stav("nezname")
        with mock.patch.object(centrala, "okno", side_effect=RuntimeError("x")):       # nečakaná chyba kontroly
            self.assertEqual(ai_motor_stav.rezim()["rezim"], "len_stav")

    def test_centrala_nabehne_pocas_prihlasenia(self):
        self.assertTrue(ai_motor.login_start()["ok"]); self.assertTrue(ai_motor.status()["login_pending"])
        self._centrala("skuska")
        s = ai_motor.status(); self.assertEqual(s["rezim"], "len_stav"); self.assertFalse(s["login_pending"]); self.assertIsNone(ai_motor._login["pid"])

    def test_verzia_z_ciela_odkazu_bez_spustenia(self):
        d = os.path.join(helpers.TMP_DIR, "aimotor", "share", "versions"); os.makedirs(d, exist_ok=True)
        ciel, odkaz = os.path.join(d, "2.1.325"), os.path.join(helpers.TMP_DIR, "aimotor", "odkaz-claude")
        _spustitelny(ciel, FAKE)
        if os.path.islink(odkaz):
            os.remove(odkaz)
        os.symlink(ciel, odkaz)
        self.assertEqual(ai_motor_stav.verzia_bez_spustenia(odkaz), "2.1.325"); self.assertEqual(ai_motor_stav.verzia_bez_spustenia(self.bin), "")
        self._centrala("skuska")
        with mock.patch.object(ai_motor, "binary", lambda: odkaz):
            self.assertEqual(ai_motor.status()["version"], "2.1.325")
        self.assertFalse(os.path.exists(os.path.join(d, "stopa")))

    def test_skuska_ide_s_prazdnou_konfiguraciou_mcp(self):
        """Skutočný engine.run_claude nad náhradným programom: jediné spustenie, s --strict-mcp-config a prázdnou konfiguráciou MCP."""
        self._centrala("skuska")
        nast = {"ai": {"engine": self.bin + " -p", "model": "model-skuska", "timeout_sec": 20}}
        with mock.patch.object(db, "load_settings", lambda: nast):
            r = ai_motor.test()
        self.assertTrue(r["ok"], r); self.assertEqual(r["answer"], "OK")
        with open(self.stopa, encoding="utf-8") as f:
            riadky = f.read().splitlines()
        self.assertEqual(len(riadky), 1); self.assertTrue(riadky[0].startswith("-p --model model-skuska --strict-mcp-config --mcp-config " + engine.EMPTY_MCP))
        self.assertIn("--disallowedTools", riadky[0]); self.assertNotIn("--allowedTools", riadky[0])

    def test_obrazovky_ukazuju_rezim_bez_stylov(self):
        def ui(*cesta):
            with open(os.path.join(BASE, "ui", *cesta), encoding="utf-8") as f:
                return f.read()
        for js in (ui("ai_motor.js"), ui("m", "m_aimotor.js")):
            self.assertIn("len stav – beží centrála", js); self.assertIn("plný režim", js); self.assertIn("len_stav", js)
            self.assertIn("dostupné, keď centrála nebeží", js); self.assertNotIn("style=", js); self.assertNotIn(".style.", js); self.assertNotIn("confirm(", js)
        self.assertIn(".aim-mode-stav", ui("styles.css"))


if __name__ == "__main__":
    unittest.main()
