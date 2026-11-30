"""Centrála (18. 11. 2026) – src/modules/centrala.py + GET /api/centrala: len správca (inak 403), bez nastavení „nenastavené“ bez chyby,
počty a pokrytie z dočasného súboru povolení a zamietnutí, výstup bez adries a bez textu príkazu, chýbajúci tmux → „neznáme“.
Program tmux je nahradený skriptom v tests/_tmp (skutočné okno centrály sa nikdy nekontroluje), nič sa neposiela ani nemení.
Krok 2: POST /api/centrala – zrušenie čakajúceho znamenia (nesprávca 403, len to, čo naozaj čaká, audit bez adresy) a prah z nastavenia."""
import json
import os
import pathlib
import sys
import time
import unittest
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
from tests import helpers  # noqa: E402
from src.store import db  # noqa: E402
from src.modules import audit, case_auto, centrala, centrala_znamenia  # noqa: E402
from src.api import routes_centrala, routes_static, routes_v6b  # noqa: E402

ADRESA = "tajna.osoba@priklad-firma.test"
TEXT = "Dobry den toto je tajny text spravy"
PRAZDNE = {k: "" for k in centrala.KEYS}
FAKE_TMUX = "#!/bin/sh\n# náhrada tmux: has-session -t =<okno> → 0 len pre okno 'skuska'\n[ \"$1\" = has-session ] && [ \"$3\" = '=skuska' ] && exit 0\nexit 1\n"


class _H:
    def __init__(self, role):
        self._u, self.out = {"id": 1, "name": "t", "email": "t@x", "role": role}, None

    def _auth_user(self):
        return self._u

    def post(self, payload):
        assert routes_centrala.handle_post(self, "/api/centrala", payload)
        return self.out

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, json.loads(body) if body else None)


def _pravidlo(zvysok, script=None):
    return f"Bash(python3 -I {script or centrala.SCRIPT} {zvysok} *)"


class TCentrala(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("centrala")
        db.init_db()
        self.d = os.path.join(helpers.TMP_DIR, "centrala"); os.makedirs(os.path.join(self.d, "docs"), exist_ok=True)
        self.tmux = os.path.join(self.d, "tmux")
        if os.path.exists(self.tmux):
            os.remove(self.tmux)
        with os.fdopen(os.open(self.tmux, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "w", encoding="utf-8") as f:   # spustiteľný hneď pri vzniku
            f.write(FAKE_TMUX)
        self.perm = os.path.join(self.d, "settings.local.json")
        with open(self.perm, "w", encoding="utf-8") as f:
            json.dump({"permissions": {"allow": [
                _pravidlo("--actor claude-auto act auto_send"), _pravidlo("--actor claude act send_reply"), _pravidlo("act send_reply"),
                _pravidlo("--actor claude-auto act auto_draft"), _pravidlo("--actor claude confirm"),
                _pravidlo("--actor claude act delete", script="/ina/cesta/claude_case.py"),
                "Bash(python3 *)", f"Bash(echo {ADRESA})", "WebFetch(domain:example.test)"], "deny": ["Bash(sudo *)"]}}, f)
        self.denied = os.path.join(self.d, "denied.jsonl")
        prikaz = f"python3 -I {centrala.SCRIPT} --actor claude-auto act auto_send {{\"to\": \"{ADRESA}\", \"body\": \"{TEXT}\"}}"
        with open(self.denied, "w", encoding="utf-8") as f:
            f.write("toto nie je json\n")
            f.write(json.dumps({"ts": "2026-11-18T09:29:00+01:00", "tool_name": "Bash", "tool_input": json.dumps({"command": prikaz}),
                                "permission_mode": "auto", "reason": f"[Unsanctioned Communication] {ADRESA}"}) + "\n")
            f.write(json.dumps({"ts": "2026-11-18T09:40:00+01:00", "tool_name": "mcp__gmail__send", "tool_input": json.dumps({"to": ADRESA, "body": TEXT}),
                                "permission_mode": "auto", "reason": None}) + "\n")
        with open(os.path.join(self.d, "docs", "plan-skuska.md"), "w", encoding="utf-8") as f:
            f.write("# plán\n")
        self.cfg = {"centrala.tmux_session": "skuska", "centrala.permissions_file": self.perm, "centrala.denied_log": self.denied,
                    "centrala.docs_dir": os.path.join(self.d, "docs")}
        self.p = [mock.patch.dict(db.APP_DEFAULTS, self.cfg), mock.patch.object(centrala, "_tmux", lambda: self.tmux)]
        for p in self.p:
            p.start()
        conn = db.get_conn()
        now = int(time.time())
        db.set_settings(conn, {"cases.auto_pending." + ADRESA: str(now - 25 * 60), "cases.preskumat_pending.firma.test": str(now - 120),
                               "signal.projekt.rutina": str(now - 60), "signal.payload.projekt.rutina": TEXT, "cases.auto_pending.prazdny": ""}, 1)
        conn.execute("INSERT INTO auto_navrhy(id, user_id, case_id, kanal, typ, text, vytvorene, stav) VALUES ('n1', 1, ?, 'email', 'odpoved', ?, ?, 'novy')",
                     (ADRESA, TEXT, "2026-11-01T10:00:00+00:00"))
        audit.log(conn, 1, "claude-auto", "auto_reply", ADRESA, None, ok=True, detail=f"email <{ADRESA}> auto_send odpoved navrh=n0")
        audit.log(conn, 1, "claude-auto", "comm_deny", ADRESA, None, ok=False,
                  detail=f"stage=propose skupina=- kanal=email actor=claude-auto akcia=send_reply to={ADRESA} cc=- dovod=adresát {ADRESA} nie je v žiadnej skupine")
        conn.commit(); conn.close()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def test_nespravca_403_spravca_200_a_zapojenie(self):
        h = _H("user"); self.assertTrue(routes_centrala.handle_get(h, "/api/centrala")); self.assertEqual(h.out[0], 403); self.assertNotIn("stav", h.out[1])
        h = _H("admin"); self.assertTrue(routes_centrala.handle_get(h, "/api/centrala")); self.assertEqual(h.out[0], 200); self.assertTrue(h.out[1]["ok"])
        self.assertFalse(routes_centrala.handle_get(_H("admin"), "/api/ine"))
        self.assertEqual(routes_static.STATIC["/centrala.js"][0], "centrala.js"); self.assertIn("/api/centrala", routes_v6b.TOKEN_NEVER)
        ui = lambda n: pathlib.Path(BASE, "ui", n).read_text(encoding="utf-8")   # noqa: E731
        self.assertIn('<script src="centrala.js"></script>', ui("index.html")); self.assertIn("Centrala.mount()", ui("app.js"))
        # 19. 11. 2026: karta má vlastnú položku v menu; v Nastaveniach je na jej mieste odkaz (celá karta len bez súboru pohľadu – staršia služba)
        self.assertIn("""${window.CentralaPohlad ? CentralaPohlad.settingsLink() : '<div id="centralaBox"></div>'}<div id="adminModules">""", ui("app_nastavenia.js"))

    def test_bez_nastaveni_nenastavene_bez_chyby(self):
        with mock.patch.dict(db.APP_DEFAULTS, PRAZDNE), mock.patch.object(centrala.subprocess, "run", side_effect=AssertionError("príkaz sa nesmie spustiť")):
            d = centrala.prehlad()
        self.assertTrue(d["ok"]); self.assertFalse(d["nastavena"]); self.assertEqual(d["chyba_nastavenia"], list(centrala.KEYS))
        self.assertEqual(d["stav"]["okno"]["stav"], "nezname"); self.assertIn("centrala.tmux_session", d["stav"]["okno"]["dovod"])
        for cast in ("povolenia", "zamietnutia_centraly", "dokumentacia"):
            self.assertFalse(d[cast]["nastavene"]); self.assertIn("prázdne", d[cast]["dovod"])
        self.assertTrue(d["popis"]); self.assertEqual(len(d["stav"]["znamenia"]), 3)   # údaje služby sa ukážu aj bez nastavení centrály

    def test_okno_bezi_nebezi_nezname(self):
        self.assertEqual(centrala.okno(), {"stav": "bezi", "okno": "skuska"})
        with mock.patch.dict(db.APP_DEFAULTS, {"centrala.tmux_session": "ine"}):
            self.assertEqual(centrala.okno()["stav"], "nebezi")
        with mock.patch.object(centrala, "_tmux", lambda: None):
            o = centrala.okno(); self.assertEqual(o["stav"], "nezname"); self.assertIn("tmux", o["dovod"])
        with mock.patch.dict(db.APP_DEFAULTS, {"centrala.tmux_session": "a; rm -rf /"}), mock.patch.object(centrala.subprocess, "run", side_effect=AssertionError("nespustiť")):
            self.assertEqual(centrala.okno()["stav"], "nezname")
        with mock.patch.object(centrala.subprocess, "run", side_effect=centrala.subprocess.TimeoutExpired("tmux", 5)):
            self.assertEqual(centrala.okno()["stav"], "nezname")

    def test_povolenia_pocty_a_pokrytie(self):
        p = centrala.povolenia()
        self.assertTrue(p["nastavene"]); self.assertEqual(p["pocty"], {"allow": 9, "deny": 1, "ask": 0})
        self.assertEqual(dict(p["nastroje"]), {"Bash": 8, "WebFetch": 1}); self.assertEqual(p["presne_pravidla"], 5); self.assertEqual(p["pravidla_inej_cesty"], 1)
        tab = {t["akcia"]: t for t in p["tabulka"]}
        self.assertEqual(tab["auto_send"], {"akcia": "auto_send", "claude": False, "claude_auto": True, "bez_aktera": False})
        self.assertEqual(tab["send_reply"], {"akcia": "send_reply", "claude": True, "claude_auto": False, "bez_aktera": True})
        self.assertEqual(tab["confirm"]["claude"], True); self.assertFalse(tab["confirm"]["claude_auto"])
        self.assertFalse(tab["delete"]["claude"])   # pravidlo s inou cestou skriptu sa neráta
        self.assertIn("create_task", p["bez_povolenia"]); self.assertIn("delete", p["bez_povolenia"]); self.assertNotIn("auto_send", p["bez_povolenia"])
        self.assertEqual(p["mimo_zapisovych"], ["auto_draft"]); self.assertEqual(len(p["tabulka"]), p["zapisovych_akcii"] + 1)
        with mock.patch.dict(db.APP_DEFAULTS, {"centrala.permissions_file": os.path.join(self.d, "nie-je.json")}):
            self.assertFalse(centrala.povolenia()["nastavene"])

    def test_zamietnutia_stav_log_dokumentacia(self):
        d = centrala.prehlad()
        z = d["zamietnutia_centraly"]["zoznam"]
        self.assertEqual(len(z), 2); self.assertEqual((z[0]["nastroj"], z[0]["akcia"], z[0]["dovod"]), ("mcp__gmail__send", "", "bez udania dôvodu"))
        self.assertEqual((z[1]["nastroj"], z[1]["akcia"], z[1]["akter"], z[1]["rezim"]), ("Bash", "auto_send", "claude-auto", "auto"))
        self.assertEqual(z[1]["dovod"], "[Unsanctioned Communication] [adresa]")
        s = d["stav"]
        zn = {x["druh"]: x for x in s["znamenia"]}
        self.assertEqual(set(zn), {"auto", "preskumat", "rutina"}); self.assertEqual(zn["auto"]["nazov"], "tajna.osoba"); self.assertEqual(zn["auto"]["vek_min"], 25)
        self.assertEqual(zn["rutina"]["nazov"], "projekt.rutina"); self.assertGreater(zn["auto"]["vek_min"], s["upozornit_min"])
        self.assertEqual(s["navrhy"]["pocet"], 1); self.assertEqual((s["navrhy"]["zoznam"][0]["typ"], s["navrhy"]["zoznam"][0]["plati"]), ("odpoved", False))
        self.assertEqual((s["posledna_odpoved"]["kanal"], s["posledna_odpoved"]["pripad"]), ("email", "tajna.osoba"))
        zp = s["zamietnutia_poistky"][0]
        self.assertEqual((zp["akter"], zp["akcia"], zp["kanal"]), ("claude-auto", "send_reply", "email")); self.assertEqual(zp["dovod"], "adresát [adresa] nie je v žiadnej skupine")
        druhy = [r["druh"] for r in d["log"]]
        for druh in ("zamietnuté povolením", "comm_deny", "auto_reply", "znamenie čaká (auto)"):
            self.assertIn(druh, druhy)
        self.assertLessEqual(len(d["log"]), centrala.N_LOG); self.assertEqual(d["log"], sorted(d["log"], key=lambda r: r["ts"] or 0, reverse=True))
        self.assertEqual([x["nazov"] for x in d["dokumentacia"]["zoznam"]], ["plan-skuska.md"]); self.assertEqual(d["chyba_nastavenia"], [])

    def test_vystup_bez_adresy_a_textu_prikazu(self):
        h = _H("admin"); routes_centrala.handle_get(h, "/api/centrala")
        text = json.dumps(h.out[1], ensure_ascii=False)
        for zakazane in (ADRESA, "priklad-firma.test", TEXT, "tajny text", "python3 -I", centrala.SCRIPT, "Bash(echo"):
            self.assertNotIn(zakazane, text)
        self.assertNotIn("@", text)

    def _nastavenie(self, key):
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT value FROM settings WHERE user_id=1 AND key=?", (key,)).fetchone()
            return None if r is None else r["value"]
        finally:
            conn.close()

    def test_zrusenie_znamenia_len_spravca_a_len_cakajuce(self):
        zn = {x["druh"]: x for x in centrala.prehlad()["stav"]["znamenia"]}
        auto, kluc, priznak = zn["auto"], "cases.auto_pending." + ADRESA, case_auto.UPOZORNENE_PREFIX + ADRESA
        conn = db.get_conn(); db.set_settings(conn, {priznak: self._nastavenie(kluc), "notify.enabled": "1"}, 1); conn.close()
        self.assertEqual(len(auto["id"]), 16); self.assertNotIn("kluc", auto); self.assertIsNotNone(centrala.prehlad()["stav"]["znamenia"][0]["upozornene"])
        telo = {"action": "zrus_znamenie", "id": auto["id"], "ts": auto["ts"]}
        self.assertEqual(_H("user").post(telo)[0], 403); self.assertTrue(self._nastavenie(kluc))                 # nesprávca nič nezruší
        self.assertEqual(_H("admin").post({"action": "zmaz_vsetko", "id": auto["id"]})[0], 400)
        self.assertFalse(routes_centrala.handle_post(_H("admin"), "/api/ine", telo))
        for zle in ({"id": "0" * 16, "ts": auto["ts"]}, {"id": centrala_znamenia._odtlacok("notify.enabled"), "ts": 1}, {"id": kluc, "ts": auto["ts"]},
                    {"id": auto["id"], "ts": auto["ts"] + 1}, {"id": None}):                                      # neexistujúce, cudzie nastavenie, iný čas
            code, d = _H("admin").post(dict(zle, action="zrus_znamenie"))
            self.assertEqual(code, 409); self.assertFalse(d["ok"]); self.assertNotIn("@", d["error"])
        self.assertTrue(self._nastavenie(kluc)); self.assertEqual(self._nastavenie("notify.enabled"), "1")
        code, d = _H("admin").post(telo)
        self.assertEqual(code, 200); self.assertTrue(d["ok"]); self.assertEqual(d["zrusene"], {"druh": "auto", "nazov": "tajna.osoba"})
        self.assertEqual({x["druh"] for x in d["stav"]["znamenia"]}, {"preskumat", "rutina"}); self.assertNotIn("@", json.dumps(d, ensure_ascii=False))
        self.assertEqual(self._nastavenie(kluc), ""); self.assertIsNone(self._nastavenie(priznak))               # príznak „upozornené“ zmizol so znamením
        conn = db.get_conn(); r = [dict(x) for x in conn.execute("SELECT * FROM audit_log WHERE action=?", (centrala_znamenia.AUDIT_ZRUSENE,))]; conn.close()
        self.assertEqual(len(r), 1); self.assertEqual((r[0]["target"], r[0]["actor"], r[0]["user_id"]), ("tajna.osoba", "ui", 1))
        self.assertIn("druh=auto", r[0]["detail"]); self.assertNotIn("@", json.dumps(r[0], ensure_ascii=False)); self.assertNotIn("priklad-firma", json.dumps(r[0]))
        self.assertEqual(_H("admin").post(telo)[0], 409)                                                         # druhé zrušenie toho istého už nemá čo zrušiť
        for druh, kluc2 in (("preskumat", "cases.preskumat_pending.firma.test"), ("rutina", "signal.projekt.rutina")):
            code, d = _H("admin").post({"action": "zrus_znamenie", "id": zn[druh]["id"], "ts": zn[druh]["ts"]})
            self.assertEqual((code, d["zrusene"]["druh"]), (200, druh)); self.assertEqual(self._nastavenie(kluc2), "")
        self.assertEqual(self._nastavenie("signal.payload.projekt.rutina"), TEXT); self.assertEqual(d["stav"]["znamenia"], [])
        self.assertIn(centrala_znamenia.AUDIT_ZRUSENE, [x["druh"] for x in d["log"]])

    def test_prah_z_nastavenia_a_zapojenie_kroku_2(self):
        self.assertEqual(db.APP_DEFAULTS[centrala_znamenia.NASTAVENIE], "10"); self.assertFalse(hasattr(centrala, "UPOZORNIT_MIN"))
        for hodnota, lim in (("30", 30), ("0", 0), ("x", None), ("", None)):
            with mock.patch.dict(db.APP_DEFAULTS, {centrala_znamenia.NASTAVENIE: hodnota}):
                s = centrala.prehlad()["stav"]
            self.assertEqual(s["upozornit_min"], lim); self.assertEqual(s["upozornit_dovod"] is None, lim is not None)
        ui = lambda n: pathlib.Path(BASE, n).read_text(encoding="utf-8")   # noqa: E731
        js = ui("ui/centrala.js")
        for text in ("zrus_znamenie", "Naozaj zrušiť?", "s.upozornit_min", "x.upozornene"):
            self.assertIn(text, js)
        self.assertNotIn("confirm(", js); self.assertNotIn("style=", js); self.assertIn(".cen-zrus", ui("ui/styles.css"))
        self.assertIn("routes_centrala.handle_post(self, path, payload)", ui("src/api/app.py"))

    def test_len_koniec_suboru_zamietnuti(self):
        with open(self.denied, "a", encoding="utf-8") as f:
            for i in range(40):
                f.write(json.dumps({"ts": f"2026-11-18T10:{i:02d}:00+01:00", "tool_name": "Bash", "tool_input": "{}", "reason": "r" + str(i)}) + "\n")
        with mock.patch.object(centrala, "TAIL_BYTES", 600):
            z = centrala.zamietnutia_centraly()["zoznam"]
        self.assertTrue(0 < len(z) <= centrala.N_ZAMIETNUTI); self.assertEqual(z[0]["dovod"], "r39"); self.assertTrue(all(x["ts"] for x in z))


if __name__ == "__main__":
    unittest.main()
