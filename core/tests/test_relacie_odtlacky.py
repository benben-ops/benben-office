"""Krok B (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v2-2026-11-23.md): kľúče relácií v tabuľke `sessions` ako odtlačok
SHA-256 – prihlásenie, odhlásenie, vypršanie, prevod starých relácií, prepínač (scripts/relacie_odtlacky.py). Dočasná databáza
(tests/_tmp/relacie*.db), vymyslené účty, žiadna sieť; skúšobná obsluha HTTP beží v procese testu na voľnom porte tohto počítača."""
import http.client
import json
import os
import sqlite3
import subprocess
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

from tests import helpers
from src.api import guards
from src.modules import auth
from src.store import db

ADMIN = ("spravca@example.test", "Heslo-Spravcu-1234")
USER = ("pouzivatel@example.test", "Heslo-Pouzivatela-1234")
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
SKRIPT = os.path.join(helpers.BASE_DIR, "scripts", "relacie_odtlacky.py")


def _iso(delta):
    return (datetime.now(timezone.utc) + delta).isoformat()


class Zaklad(unittest.TestCase):
    DB = "relacie"

    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db(self.DB)
        self.conn = helpers.init_db_isolated()
        a = auth.register("Správca", *ADMIN)
        u = auth.register("Používateľ", *USER, by_admin_user_id=a["user_id"])
        self.admin_id, self.user_id = a["user_id"], u["user_id"]

    def tearDown(self):
        self.conn.close()

    def ulozene(self):
        return [r[0] for r in self.conn.execute("SELECT token FROM sessions ORDER BY rowid")]

    def riadok(self, ulozeny):
        return self.conn.execute("SELECT * FROM sessions WHERE token=?", (ulozeny,)).fetchone()

    def nastav(self, ulozeny, **polia):
        for k, v in polia.items():
            self.conn.execute(f"UPDATE sessions SET {k}=? WHERE token=?", (v, ulozeny))
        self.conn.commit()


class TRelacieOdtlacky(Zaklad):
    def test_01_predvolene_vypnute_sprava_sa_ako_doteraz(self):
        self.assertEqual(db.APP_DEFAULTS[auth.ODTLACKY_KEY], "0"); self.assertFalse(auth.odtlacky_zapnute(self.conn))
        tok = auth.create_session(self.conn, self.user_id)
        self.assertEqual(self.ulozene(), [tok])                              # pôvodná podoba – čitateľ so starým kódom ju nájde
        self.assertEqual(auth.get_session_user(self.conn, tok)["id"], self.user_id)
        self.assertEqual(auth.stav_odtlackov(self.conn), {"zapnute": False, "odtlacky": 0, "povodne": 1})
        auth.delete_session(self.conn, tok)
        self.assertEqual(self.ulozene(), []); self.assertIsNone(auth.get_session_user(self.conn, tok))

    def test_02_prevod_starych_relacii_nikto_sa_neprihlasuje_znova(self):
        t1, t2 = auth.create_session(self.conn, self.user_id), auth.create_session(self.conn, self.admin_id)
        self.conn.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                          ("stara-bez-aktivity", self.user_id, _iso(-HOUR), _iso(29 * DAY)))   # riadok bez poslednej aktivity
        self.conn.commit()
        self.nastav(t1, last_seen=_iso(-timedelta(seconds=100)))
        pred = {t: tuple(self.riadok(t))[1:] for t in (t1, t2, "stara-bez-aktivity")}        # všetko okrem kľúča
        self.assertEqual(auth.zapni_odtlacky(self.conn), 3)
        self.assertTrue(auth.odtlacky_zapnute(self.conn))
        self.assertEqual(auth.stav_odtlackov(self.conn), {"zapnute": True, "odtlacky": 3, "povodne": 0})
        for t in pred:
            self.assertIsNone(self.riadok(t))                                # kľúč v tabuľke už nie je
            self.assertEqual(tuple(self.riadok(auth.odtlacok(t)))[1:], pred[t])   # používateľ, vznik, platnosť, aktivita bez zmeny
        self.assertEqual(auth.get_session_user(self.conn, t1)["id"], self.user_id)   # tá istá cookie platí ďalej
        self.assertEqual(auth.get_session_user(self.conn, t2)["id"], self.admin_id)
        self.assertEqual(auth.get_session_user(self.conn, "stara-bez-aktivity")["email"], USER[0])
        self.assertEqual(auth.zapni_odtlacky(self.conn), 0)                  # opakovanie nič nepokazí
        self.assertEqual(auth.get_session_user(self.conn, t1)["id"], self.user_id)

    def test_03_v_tabulke_nie_je_hodnota_pouzitelna_ako_kluc(self):
        t1 = auth.create_session(self.conn, self.user_id)
        auth.zapni_odtlacky(self.conn)
        t2 = auth.create_session(self.conn, self.admin_id)                   # nová relácia po zapnutí
        hodnoty = self.ulozene()
        self.assertEqual(len(hodnoty), 2); self.assertNotIn(t1, hodnoty); self.assertNotIn(t2, hodnoty)
        for h in hodnoty:
            self.assertTrue(h.startswith(auth.ODTLACOK_ZNACKA)); self.assertEqual(len(h), len(auth.ODTLACOK_ZNACKA) + 64)
            self.assertIsNone(auth.get_session_user(self.conn, h))           # odtlačok z databázy ako cookie
            self.assertIsNone(auth.get_session_user(self.conn, h[len(auth.ODTLACOK_ZNACKA):]))
            auth.delete_session(self.conn, h)                                # ani odhlásiť sa ním nedá
        self.assertEqual(self.ulozene(), hodnoty)
        self.assertEqual(auth.get_session_user(self.conn, t2)["id"], self.admin_id)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM sessions WHERE token=?", (t2,)).fetchone())   # tak hľadá proces so STARÝM kódom → preto reštart čitateľov pred zapnutím
        for zle in ("", None, "x", auth.ODTLACOK_ZNACKA, auth.odtlacok("x")):
            self.assertIsNone(auth.get_session_user(self.conn, zle))

    def test_04_prihlasenie_a_odhlasenie(self):
        auth.zapni_odtlacky(self.conn)
        guards.reset_login_state()
        r = auth.login(*USER)
        self.assertTrue(r["ok"]); tok = r["token"]
        self.assertEqual(self.ulozene(), [auth.odtlacok(tok)])
        self.assertEqual(auth.get_session_user(self.conn, tok), {"id": self.user_id, "name": "Používateľ", "email": USER[0], "role": "user"})
        self.assertFalse(auth.login(USER[0], "zle-heslo")["ok"]); self.assertEqual(len(self.ulozene()), 1)
        auth.delete_session(self.conn, tok)
        self.assertEqual(self.ulozene(), []); self.assertIsNone(auth.get_session_user(self.conn, tok))
        auth.delete_session(self.conn, None); auth.delete_session(self.conn, "")     # bez chyby

    def test_05_vyprsanie(self):
        auth.zapni_odtlacky(self.conn)
        idle = auth.create_session(self.conn, self.user_id)
        self.nastav(auth.odtlacok(idle), last_seen=_iso(-23 * HOUR))
        self.assertTrue(auth.get_session_user(self.conn, idle))
        self.nastav(auth.odtlacok(idle), last_seen=_iso(-25 * HOUR))
        self.assertIsNone(auth.get_session_user(self.conn, idle)); self.assertIsNone(self.riadok(auth.odtlacok(idle)))   # neplatná sa zmaže
        stara = auth.create_session(self.conn, self.user_id)
        self.nastav(auth.odtlacok(stara), created_at=_iso(-31 * DAY))
        self.assertIsNone(auth.get_session_user(self.conn, stara)); self.assertIsNone(self.riadok(auth.odtlacok(stara)))
        po = auth.create_session(self.conn, self.user_id)
        self.nastav(auth.odtlacok(po), expires_at=_iso(-timedelta(seconds=1)))
        self.assertIsNone(auth.get_session_user(self.conn, po))
        ziva = auth.create_session(self.conn, self.user_id)                  # posledná aktivita sa zapisuje aj pri odtlačku
        stary_cas = _iso(-timedelta(seconds=400))
        self.nastav(auth.odtlacok(ziva), last_seen=stary_cas)
        self.assertTrue(auth.get_session_user(self.conn, ziva)); self.assertGreater(self.riadok(auth.odtlacok(ziva))["last_seen"], stary_cas)
        a, b = auth.create_session(self.conn, self.user_id), auth.create_session(self.conn, self.user_id)
        self.nastav(auth.odtlacok(a), expires_at=_iso(-HOUR)); self.nastav(auth.odtlacok(b), last_seen=_iso(-25 * HOUR))
        self.assertEqual(auth.purge_expired(self.conn), 2); self.assertEqual(self.ulozene(), [auth.odtlacok(ziva)])

    def test_06_riadok_od_procesu_so_starym_kodom_sa_prevedie_pri_pouziti(self):
        auth.zapni_odtlacky(self.conn)
        self.conn.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                          ("zapisal-stary-kod", self.user_id, _iso(-HOUR), _iso(29 * DAY)))
        self.conn.commit()
        ro = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)       # spojenie len na čítanie: platí, len sa neprevedie
        try:
            self.assertEqual(auth.get_session_user(ro, "zapisal-stary-kod")["id"], self.user_id)
        finally:
            ro.close()
        self.assertEqual(self.ulozene(), ["zapisal-stary-kod"])
        self.assertEqual(auth.get_session_user(self.conn, "zapisal-stary-kod")["id"], self.user_id)
        self.assertEqual(self.ulozene(), [auth.odtlacok("zapisal-stary-kod")])
        self.assertEqual(auth.get_session_user(self.conn, "zapisal-stary-kod")["id"], self.user_id)

    def test_07_vypnutie_a_zmena_hesla(self):
        auth.zapni_odtlacky(self.conn)
        t1 = auth.create_session(self.conn, self.user_id)
        auth.vypni_odtlacky(self.conn)
        t2 = auth.create_session(self.conn, self.user_id)
        self.assertEqual(self.ulozene(), [auth.odtlacok(t1), t2])            # nové v pôvodnej podobe, prevedené platia ďalej
        self.assertTrue(auth.get_session_user(self.conn, t1)); self.assertTrue(auth.get_session_user(self.conn, t2))
        self.assertEqual(self.ulozene(), [auth.odtlacok(t1), t2])            # pri vypnutom prepínači sa pri použití neprevádza
        self.conn.execute("DELETE FROM sessions WHERE user_id=?", (self.user_id,)); self.conn.commit()   # tak ruší relácie zmena hesla a zmazanie účtu
        self.assertIsNone(auth.get_session_user(self.conn, t1)); self.assertIsNone(auth.get_session_user(self.conn, t2))


class TRelacieHttp(Zaklad):
    DB = "relacie_http"

    def setUp(self):
        super().setUp()
        guards.reset_login_state()
        from src.api import app as app_mod
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        guards.reset_login_state()
        super().tearDown()

    def req(self, method, path, body=None, sid=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdr = {"Origin": "http://127.0.0.1:%d" % self.port, "Content-Type": "application/json"}
        if sid:
            hdr["Cookie"] = "sid=" + sid
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdr)
        r = c.getresponse(); data = r.read(); cookie = r.getheader("Set-Cookie") or ""; c.close()
        return r.status, json.loads(data), cookie

    def _sid(self, cookie):
        return cookie.split("sid=", 1)[1].split(";", 1)[0]

    def test_prihlasenie_cez_obsluhu_pred_aj_po_zapnuti(self):
        kod, r, cookie = self.req("POST", "/api/auth/login", {"email": USER[0], "password": USER[1]})
        self.assertEqual((kod, r["ok"]), (200, True)); stara = self._sid(cookie)
        self.assertEqual(self.ulozene(), [stara])
        self.assertEqual(auth.zapni_odtlacky(self.conn), 1)                  # zapnutie za behu obsluhy
        kod, r, _c = self.req("GET", "/api/auth/me", sid=stara)
        self.assertEqual((r["ok"], r["user"]["email"]), (True, USER[0]))     # prihlásený pred zapnutím ostáva prihlásený
        kod, r, cookie = self.req("POST", "/api/auth/login", {"email": ADMIN[0], "password": ADMIN[1]})
        nova = self._sid(cookie)
        self.assertEqual(sorted(self.ulozene()), sorted([auth.odtlacok(stara), auth.odtlacok(nova)]))
        self.assertEqual(self.req("GET", "/api/auth/me", sid=nova)[1]["user"]["role"], "admin")
        self.assertEqual(self.req("GET", "/api/accounts", sid=nova)[0], 200)
        for h in self.ulozene():                                             # hodnota z databázy ako cookie neprihlási
            self.assertFalse(self.req("GET", "/api/auth/me", sid=h)[1]["ok"]); self.assertEqual(self.req("GET", "/api/accounts", sid=h)[0], 401)
        kod, r, cookie = self.req("POST", "/api/auth/logout", {}, sid=nova)
        self.assertEqual(kod, 200); self.assertIn("Max-Age=0", cookie)
        self.assertFalse(self.req("GET", "/api/auth/me", sid=nova)[1]["ok"]); self.assertEqual(self.ulozene(), [auth.odtlacok(stara)])
        self.nastav(auth.odtlacok(stara), last_seen=_iso(-25 * HOUR))        # vypršanie nečinnosťou
        self.assertEqual(self.req("GET", "/api/accounts", sid=stara)[0], 401); self.assertEqual(self.ulozene(), [])


class TSkriptOdtlackov(Zaklad):
    DB = "relacie_skript"

    def _skript(self, *prikaz):
        env = dict(os.environ, V6_DB_PATH=self.db_path, OFFICE_AI_NOTIFY="0")
        von = subprocess.run([sys.executable, SKRIPT, *prikaz], capture_output=True, text=True, timeout=60, env=env, cwd=helpers.BASE_DIR)
        return von.returncode, json.loads(von.stdout.strip().splitlines()[-1])

    def test_stav_zapni_vypni(self):
        t1 = auth.create_session(self.conn, self.user_id)
        self.assertEqual(self._skript("stav"), (0, {"ok": True, "zapnute": False, "odtlacky": 0, "povodne": 1}))
        kod, r = self._skript("zapni")                                       # bez potvrdenia o reštarte čitateľov sa nič nezmení
        self.assertEqual(kod, 2); self.assertIn("--citatelia-restartovani", r["error"]); self.assertEqual(self.ulozene(), [t1])
        self.assertFalse(auth.odtlacky_zapnute(self.conn))
        self.assertEqual(self._skript("zapni", "--citatelia-restartovani"), (0, {"ok": True, "prevedene": 1, "zapnute": True, "odtlacky": 1, "povodne": 0}))
        self.assertEqual(self.ulozene(), [auth.odtlacok(t1)]); self.assertEqual(auth.get_session_user(self.conn, t1)["id"], self.user_id)
        self.assertEqual(self._skript("zapni", "--citatelia-restartovani")[1]["prevedene"], 0)
        self.assertEqual(self._skript("vypni"), (0, {"ok": True, "zapnute": False, "odtlacky": 1, "povodne": 0}))
        a = self.conn.execute("SELECT actor, detail FROM audit_log WHERE action='session_hash_set' ORDER BY id").fetchall()
        self.assertEqual([(x["actor"], x["detail"]) for x in a], [("script", "zapnute prevedene=1"), ("script", "zapnute prevedene=0"), ("script", "vypnute")])
        self.assertNotIn(t1, json.dumps([tuple(x) for x in a]))

    def test_chybajuca_databaza_sa_nezaklada(self):
        cesta = os.path.join(helpers.TMP_DIR, "relacie-neexistuje.db")
        if os.path.exists(cesta):
            os.remove(cesta)
        env = dict(os.environ, V6_DB_PATH=cesta, OFFICE_AI_NOTIFY="0")
        von = subprocess.run([sys.executable, SKRIPT, "stav"], capture_output=True, text=True, timeout=60, env=env, cwd=helpers.BASE_DIR)
        self.assertEqual(von.returncode, 2); self.assertFalse(os.path.exists(cesta))


if __name__ == "__main__":
    unittest.main()
