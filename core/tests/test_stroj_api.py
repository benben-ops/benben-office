"""Hardvér a systém – rozhranie pre správcu, „Skenovať teraz“, dlaždica Portálu a obrazovky (src/api/routes_stroj.py, ui/stroj.js,
ui/m/m_stroj.js). Sken sa v testoch nespúšťa naozaj: namiesto samostatného procesu sa zapíše vymyslený sken (tests/test_stroj_stav.sken)."""
import http.client
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from tests import helpers
from tests.stroj_obrazovky_node import SKRIPT
from tests.test_stroj_stav import T0, sken
from src.api import routes_static, routes_stroj
from src.modules import auth, portal, stroj_stav
from src.store import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def citaj(*cesta):
    with open(os.path.join(ROOT, *cesta), encoding="utf-8") as f:
        return f.read()


class _H:
    """Náhrada obsluhy požiadavky pre priame volanie ciest (rola a spôsob prihlásenia podľa testu)."""

    def __init__(self, role="admin", via=None):
        self._u, self.out = {"id": 1, "name": "t", "email": "t@x.test", "role": role}, None
        if via:
            self._u["via"] = via

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype, code=200):
        self.out = (code, json.loads(body))

    def get(self):
        routes_stroj.handle_get(self, routes_stroj.PATH)
        return self.out

    def post(self, **telo):
        routes_stroj.handle_post(self, routes_stroj.PATH, telo)
        return self.out


class TStrojApi(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("stroj_api")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'd@x.test', '', 'user')")
        self.conn.commit()
        self.tmp = os.path.join(helpers.TMP_DIR, "stroj_api")
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.dir = os.path.join(self.tmp, "skeny-stroja")
        self.cas = {"t": float(T0)}
        self.kody, self.behy = [], []
        routes_stroj._stav["posledny"] = 0.0
        self.zaplaty = [mock.patch.dict(db.LOCAL_DEFAULTS, {"stroj.priecinok": self.dir}), mock.patch.object(routes_stroj, "_cas", lambda: self.cas["t"]),
                        mock.patch.object(routes_stroj, "_spusti_sken", self.falosny_sken)]
        for z in self.zaplaty:
            z.start()
        for k in ("stroj.prahy", "stroj.jednotky", "stroj.historia_dni"):
            db.LOCAL_DEFAULTS.pop(k, None)

    def tearDown(self):
        for z in reversed(self.zaplaty):
            z.stop()
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def falosny_sken(self):
        """Namiesto samostatného procesu: zapíše vymyslený sken s časom „teraz“ (alebo vráti pripravený návratový kód)."""
        self.behy.append(self.cas["t"])
        if self.kody:
            return self.kody.pop(0)
        s = sken(); s["cas_ts"] = int(self.cas["t"])
        stroj_stav.uloz(s, stroj_stav.nastavenia(db.LOCAL_DEFAULTS), "tlacidlo")
        return 0

    # ── prístup ──
    def test_01_spravca_200_nespravca_403_neprihlaseny_401(self):
        sid1, sid2 = auth.create_session(self.conn, 1), auth.create_session(self.conn, 2)
        self.conn.commit()
        from src.api import app as app_mod
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            def req(method, path, sid=None, body=None):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                hdr = {"Origin": "http://127.0.0.1:%d" % port, "Content-Type": "application/json"}
                if sid:
                    hdr["Cookie"] = "sid=" + sid
                c.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdr)
                r = c.getresponse(); data = r.read(); c.close()
                try:
                    return r.status, json.loads(data)
                except ValueError:
                    return r.status, data.decode("utf-8", "replace")
            self.assertEqual(req("GET", "/api/stroj")[0], 401)                                           # neprihlásený
            self.assertEqual(req("POST", "/api/stroj", body={"action": "sken"})[0], 401)
            self.assertEqual(req("GET", "/api/stroj", sid2), (403, {"ok": False, "error": "forbidden"}))  # nesprávca
            self.assertEqual(req("POST", "/api/stroj", sid2, {"action": "sken"})[0], 403)
            self.assertEqual(self.behy, [])
            kod, d = req("GET", "/api/stroj", sid1)                                                      # správca
            self.assertEqual((kod, d["ok"], d["nastavene"], d["sken"]), (200, True, True, None))
            kod, d = req("POST", "/api/stroj", sid1, {"action": "sken"})
            self.assertEqual((kod, d["sken_vysledok"], d["sken"]["zdroj"], d["sken"]["cas_ts"]), (200, {"ok": True, "veta": "Sken prebehol."}, "tlacidlo", T0))
            kod, js = req("GET", "/stroj.js", sid1)
            self.assertEqual(kod, 200); self.assertIn("window.Stroj", js)
            self.assertEqual(req("GET", "/m/m_stroj.js", sid1)[0], 200)
            kod, p = req("GET", "/api/portal", sid1)
            self.assertIn("stroj", [t.get("id") for t in p["dlazdice"]])
            self.assertNotIn("stroj", [t.get("id") for t in req("GET", "/api/portal", sid2)[1]["dlazdice"]])
        finally:
            httpd.shutdown(); httpd.server_close()

    def test_02_pristupovy_kluc_rozhrania_a_nezname_akcie(self):
        self.assertEqual(_H("admin", via="token").get()[0], 403)                                         # len prihlásená relácia
        self.assertEqual(_H("admin", via="token").post(action="sken")[0], 403)
        self.assertEqual(_H("user").post(action="sken")[0], 403)
        self.assertEqual(self.behy, [])
        self.assertEqual(_H().post(action="zmaz")[0], 400); self.assertEqual(_H().post()[0], 400)
        self.assertFalse(routes_stroj.handle_get(_H(), "/api/ine")); self.assertFalse(routes_stroj.handle_post(_H(), "/api/ine", {}))
        self.assertEqual(helpers.audit_rows(self.conn, "stroj_sken"), [])

    def test_03_najviac_raz_za_60_s_a_audit(self):
        kod, d = _H().post(action="sken")
        self.assertEqual((kod, d["celkovo"]["stav"], d["sken"]["cas_ts"]), (200, "ok", T0))
        self.cas["t"] += 30
        kod, d = _H().post(action="sken")
        self.assertEqual((kod, d), (429, {"ok": False, "error": "Sken sa dá spustiť najviac raz za minútu – skús to o 30 s."}))
        self.cas["t"] += 29.5
        self.assertEqual(_H().post(action="sken")[0], 429)
        self.assertEqual(len(self.behy), 1)                                                              # odmietnuté pokusy sken nespustili
        self.cas["t"] += 0.5
        kod, d = _H().post(action="sken")
        self.assertEqual((kod, d["sken"]["cas_ts"], len(self.behy)), (200, T0 + 60, 2))                    # po 60 s áno – čas skenu sa zmenil
        riadky = helpers.audit_rows(self.conn, "stroj_sken")
        self.assertEqual([(r["user_id"], r["actor"], r["ok"], r["detail"]) for r in riadky], [(1, "ui", 1, "výsledný stav: v poriadku")] * 2)
        self.assertNotIn("stroj-test", json.dumps([dict(r) for r in riadky], ensure_ascii=False))        # audit bez údajov stroja
        routes_stroj._stav["posledny"] = 0.0                                                             # po reštarte služby: obmedzenie drží aj podľa času posledného skenu
        self.cas["t"] += 10
        self.assertEqual(_H().post(action="sken")[0], 429)
        self.assertTrue(routes_stroj._zamok.acquire(blocking=False))
        try:
            self.cas["t"] += 600
            self.assertEqual(_H().post(action="sken"), (429, {"ok": False, "error": "Sken práve beží – počkaj, kým skončí."}))   # dvojité kliknutie počas behu
        finally:
            routes_stroj._zamok.release()
        self.assertEqual(len(self.behy), 2)

    def test_04_nenastaveny_priecinok_a_neuspesny_sken(self):
        with mock.patch.dict(db.LOCAL_DEFAULTS, {"stroj.priecinok": ""}):
            kod, d = _H().get()
            self.assertEqual((kod, d["nastavene"], d["celkovo"]["stav"]), (200, False, "neviem"))
            self.assertIn("nie je nastavený", d["celkovo"]["veta"]); self.assertIn("stroj.priecinok", d["ako_zapnut"])
            kod, d = _H().post(action="sken")
            self.assertEqual(kod, 409); self.assertIn("Sken nie je nastavený", d["error"])
        self.assertEqual(self.behy, [])
        self.kody = [2, None]
        kod, d = _H().post(action="sken")
        self.assertEqual((kod, d["sken_vysledok"]["ok"], d["sken"]), (200, False, None)); self.assertIn("kód 2", d["sken_vysledok"]["veta"])
        self.cas["t"] += 61
        kod, d = _H().post(action="sken")
        self.assertIn("neskončil do 45 s", d["sken_vysledok"]["veta"])
        self.assertEqual([(r["ok"], r["detail"]) for r in helpers.audit_rows(self.conn, "stroj_sken")], [(0, "sken sa nepodaril: kód 2"), (0, "sken sa nepodaril: vypršal limit")])

    def test_05_samostatny_proces_s_pevnymi_parametrami(self):
        for z in self.zaplaty[2:]:
            z.stop()
        try:
            with mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
                self.assertEqual(routes_stroj._spusti_sken(), 0)
            a, k = run.call_args
            self.assertEqual(a[0], [sys.executable, os.path.join(ROOT, "scripts", "stroj_sken.py"), "--zdroj", "tlacidlo", "--ticho"])   # nič z požiadavky
            self.assertEqual((k["shell"], k["timeout"], k["stdin"]), (False, routes_stroj.LIMIT_PROCES, subprocess.DEVNULL))
            with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 45)):
                self.assertIsNone(routes_stroj._spusti_sken())
        finally:
            self.zaplaty[2].start()
        self.assertEqual((routes_stroj.MIN_ODSTUP, stroj_stav.nastavenia({})["priecinok"]), (60, ""))

    # ── dlaždica a zapojenie ──
    def test_06_dlazdica_len_spravcovi_a_nie_je_modul(self):
        d = {t.get("id"): t for t in portal.dlazdice(self.conn, 1)}
        self.assertEqual(d["stroj"], {"typ": "pohlad", "id": "stroj", "ikona": "🖥", "nazov": "Hardvér a systém", "popis": portal.STROJ["popis"], "m": "stroj",
                                      "stav": {"stav": "neviem", "text": "sken ešte neprebehol"}})          # stav z posledného skenu (tests/test_stroj_ukony.py)
        ids = [i for i in d if i]   # dlaždice-odkazy z nastavení inštalácie nemajú id a idú za pohľadmi
        self.assertEqual(ids[-1], "settings"); self.assertEqual(ids[-3:], ["stroj", "centrala", "settings"])
        self.assertNotIn("stroj", [t.get("id") for t in portal.dlazdice(self.conn, 2)])
        self.assertEqual(portal.nastav_uvod(self.conn, 1, "stroj")["uvod"], "stroj")                      # správca si ju môže zvoliť za úvodnú stránku
        with self.assertRaises(ValueError):
            portal.nastav_uvod(self.conn, 2, "stroj")
        self.assertFalse(os.path.exists(os.path.join(ROOT, "src", "mods", "stroj")))                      # žiadny manifest = nedá sa prideliť
        self.assertIsNone(self.conn.execute("SELECT 1 FROM modules WHERE key='stroj'").fetchone())
        self.assertEqual((routes_static.STATIC["/stroj.js"][0], routes_static.STATIC["/m/m_stroj.js"][0]), ("stroj.js", "m/m_stroj.js"))
        self.assertIn('<script src="stroj.js"></script>', citaj("ui", "index.html")); self.assertIn('<script src="/m/m_stroj.js"></script>', citaj("ui", "m", "index.html"))
        app_js, viac = citaj("ui", "app.js"), citaj("ui", "m", "m_viac.js")
        self.assertIn("Stroj.navItem()", app_js); self.assertIn("state.view==='stroj'", app_js)
        self.assertRegex(viac, r"role \|\| ''\) === 'admin' && M\.ma\('stroj'\)")
        self.assertLess(citaj("ui", "m", "index.html").index("m_stroj.js"), citaj("ui", "m", "index.html").index("m_viac.js"))
        for trieda in (".str-zhr-ok", ".str-zhr-pozor", ".str-zhr-zle", ".str-zhr-neviem", ".str-st-ok", ".str-st-zle"):
            self.assertIn(trieda, citaj("ui", "styles.css"))
        for trieda in (".m-str-veta.ok", ".m-str-veta.zle", ".m-chip.zle", ".m-str-r"):
            self.assertIn(trieda, citaj("ui", "m", "m.css"))
        self.assertNotIn("style=", citaj("ui", "stroj.js")); self.assertNotIn(".style", citaj("ui", "m", "m_stroj.js"))

    # ── obrazovky v node ──
    @unittest.skipUnless(shutil.which("node"), "node nie je nainštalovaný")
    def test_07_obrazovky_plna_aj_mobil(self):
        local = {"stroj.priecinok": self.dir}
        nenastavene, bez_skenu = stroj_stav.prehlad({}), stroj_stav.prehlad(local)
        s = sken()
        s["ulozisko"]["body"][0].update(percent=96.0); s["system"]["zotrvanie"] = False; s["hardver"]["teplota_c"] = None
        s["nezistene"] = {"hardver.teplota_c": "počítač snímače teploty takto neposkytuje"}
        s["identita"]["model"] = "<b>Model</b>"
        stroj_stav.uloz(s, stroj_stav.nastavenia(local), "casovac")
        plny = stroj_stav.prehlad(dict(local, **{"stroj.prahy": {"zaloha_h": [30, 60], "disk_pct": [99, 98]}}), T0 + 600)
        s2 = sken(); s2["cas_ts"] = T0 + 900; s2["cas"] = "2027-01-15 08:15:00"
        stroj_stav.uloz(s2, stroj_stav.nastavenia(local), "tlacidlo")
        po_skene = dict(stroj_stav.prehlad(local, T0 + 900), sken_vysledok={"ok": True, "veta": "Sken prebehol."})
        vstup = {"nenastavene": nenastavene, "bez_skenu": bez_skenu, "plny": plny, "po_skene": po_skene, "chyba": {"ok": False, "error": "forbidden"},
                 "odmietnute": {"ok": False, "error": "Sken sa dá spustiť najviac raz za minútu – skús to o 30 s."}}
        p = subprocess.run([shutil.which("node"), "-e", SKRIPT], input=json.dumps(vstup), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout.strip().splitlines()[-1])
        h = o["html"]
        # bez nastavenia a bez prvého skenu: pravdivá veta + ako zapnúť; tlačidlo len tam, kde je čo skenovať
        self.assertIn("⚪ Nedá sa zistiť – Sken tohto počítača nie je nastavený", h["nenastavene"]); self.assertIn("stroj.priecinok", h["nenastavene"])
        self.assertNotIn("data-str-act", h["nenastavene"]); self.assertNotIn("v poriadku", h["nenastavene"].split("Čo sa bez práv")[0])
        self.assertIn("ešte ani raz neprebehol", h["bez_skenu"]); self.assertIn('data-str-act="sken"', h["bez_skenu"]); self.assertIn("Ako sken zapnúť", h["bez_skenu"])
        self.assertIn("nepodarilo načítať (forbidden)", h["chyba"]); self.assertIn("nepodarilo načítať", h["nic"])
        # plný sken: každá skupina, štyri stavy s textom, platné prahy, história, chyba nastavenia
        for text in ("🔴 Treba zasiahnuť – ", "Chyba v nastavení modulu", "Stroj", "Úložisko", "Pamäť a zaťaženie", "Programy", "Služby a časovače", "Zálohy", "Verzia produktu",
                     "🟢 v poriadku", "🟠 pozor", "🔴 treba zasiahnuť", "⚪ nedá sa zistiť", "str-zhr-zle", "str-st-neviem", "obsadené 96,0 %", "Počítač snímače teploty takto neposkytuje.",
                     "Prahy, ktoré práve platia", "🟠 nad 30 h · 🔴 nad 60 h <i>(zmenené nastavením inštalácie)</i>", "🟠 od 85 % · 🔴 od 95 %", "🟠 pod 5 GB · 🔴 pod 1 GB",
                     "História", "disk 96,0 % (voľné 50,0 GB) · dostupná pamäť 50,0 %", "Posledný sken: 2027-01-15 08:00:00 (pred 10 min) · spustil: denný časovač · trval 0,5 s",
                     "zdravie diskov (SMART)", "nie preto, že sú v poriadku", "Na počítači nič nemení"):
            self.assertIn(text, h["plny"], text)
        self.assertIn("&lt;b&gt;Model&lt;/b&gt;", h["plny"]); self.assertNotIn("<b>Model</b>", h["plny"])       # údaje stroja sa vkladajú ako text
        self.assertNotIn("<table", h["plny"])
        pl = o["plna"]
        self.assertEqual(pl["nav_spravca"]["id"], "stroj"); self.assertEqual(pl["nav_spravca"]["label"], "Hardvér a systém"); self.assertGreaterEqual(pl["rail"], 1)
        self.assertIn("🖥 Hardvér a systém", pl["po_nacitani"]); self.assertIn("obsadené 96,0 %", pl["po_nacitani"])
        self.assertEqual(pl["volania"], [["/api/auth/me", "GET", None], ["/api/stroj", "GET", None], ["/api/stroj", "POST", {"action": "sken"}]])
        self.assertEqual(pl["volania_bez_kliku"], 2)                                                           # klik mimo tlačidla nič nespustí
        self.assertIn("Sken prebehol.", pl["po_skene"]); self.assertIn("🟢 V poriadku – ", pl["po_skene"]); self.assertIn("2027-01-15 08:15:00", pl["po_skene"])
        self.assertIn("⚠️ Sken sa dá spustiť najviac raz za minútu", pl["po_odmietnuti"]); self.assertIn("obsadené 96,0 %", pl["po_odmietnuti"])   # odmietnutie = veta, údaje ostávajú
        self.assertIsNone(pl["nav_bezny"]); self.assertIn("Túto časť vidí len správca.", pl["bezny"]); self.assertEqual(pl["volania_bezny"], ["/api/auth/me"])
        self.assertEqual(o["poradie"], {"stroj": 1, "iny": 0})                                                 # skript načítaný neskôr než štart aplikácie
        # mobil
        m = o["mobil"]
        self.assertEqual((m["bezny"], m["cesty_bezny"]), ("Túto časť vidí len správca.", []))
        self.assertEqual(m["obrazovka"], {"title": "Hardvér a systém", "parent": "viac", "label": None})
        for text in ("🔴 treba zasiahnuť – ", "Stroj", "Úložisko", "Zálohy", "🟢 v poriadku", "🟠 pozor", "⚪ nedá sa zistiť", "obsadené 96,0 %", "Prahy, ktoré práve platia",
                     "🟠 nad 30 h · 🔴 nad 60 h (zmenené nastavením inštalácie)", "História", "disk 96,0 % · dostupná pamäť 50,0 %", "Chyba v nastavení modulu", "zdravie diskov (SMART)"):
            self.assertIn(text, m["plny"], text)
        self.assertNotIn("<", m["plny"].replace("<b>Model</b>", ""))                                           # obrazovka nepíše značky
        self.assertEqual(m["tlacidla"], [["🔄 Skenovať teraz", "m-btn primary", "m-acts m-str-akcia", "div"]])   # tlačidlo má obal, nie je priamo v stĺpci
        self.assertEqual(m["tabulky"], 0)
        self.assertEqual(m["cesty"], [["/api/stroj", None], ["/api/stroj", {"action": "sken"}]])
        self.assertIn("Sken prebehol.", m["po_skene"]); self.assertIn("🟢 v poriadku – ", m["po_skene"]); self.assertEqual(m["toasty"], ["Sken prebehol."])
        self.assertIn("⚠️ Sken sa dá spustiť najviac raz za minútu", m["po_odmietnuti"]); self.assertIn("obsadené 96,0 %", m["po_odmietnuti"])
        self.assertIn("nie je nastavený", m["nenastavene"]); self.assertIn("stroj.priecinok", m["nenastavene"]); self.assertEqual(m["tlacidla_nenastavene"], 0)
        self.assertIn("ešte ani raz neprebehol", m["bez_skenu"]); self.assertEqual(m["tlacidla_bez_skenu"], 1)


if __name__ == "__main__":
    unittest.main()
