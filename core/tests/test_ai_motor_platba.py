"""AI motor – spôsob platby (19. 11. 2026, krok S5) – src/modules/ai_motor_platba.py, src/ai/engine.py, src/api/routes_ai_motor.py.
Program claude je nahradený skriptom v tests/_tmp (žiadna sieť, žiadny skutočný účet, žiadny skutočný kľúč – kľúč je vymyslený a poskladaný
z častí). Náhradný program si premennú kľúča overí sám a zapíše len jej odtlačok, nikdy hodnotu. Súbor kľúča je v tests/_tmp, databáza dočasná."""
import hashlib
import json
import os
import stat
import sys
import unittest
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
from tests import helpers  # noqa: E402
from tests.test_ai_motor import _H, _spustitelny  # noqa: E402
from src.store import db  # noqa: E402
from src.modules import ai_motor, ai_motor_platba as platba, centrala, centrala_zhrnutie  # noqa: E402
from src.api import routes_ai_motor  # noqa: E402
from src.ai import engine  # noqa: E402

KLUC = "sk-" + "ant-" + "skuska-" + "Ab1_" * 12            # vymyslená hodnota v tvare kľúča API
INY = "sk-" + "ant-" + "druhy-" + "Zz9-" * 12
PREMENNA = "ANTHROPIC" + "_API_KEY"
FAKE = r'''#!/usr/bin/env python3
import hashlib, os, sys
d = os.path.dirname(os.path.abspath(__file__))
a = sys.argv[1:]
if a == ["--version"]: print("9.9.9 (Fake Claude)"); sys.exit(0)
if a[:1] == ["auth"]: print('{"loggedIn": false, "authMethod": "none"}'); sys.exit(0)
with open(os.path.join(d, "stopa"), "a", encoding="utf-8") as f: f.write(" ".join(a) + "\n")     # stopa: len behy motora (-p)
k = os.environ.get("ANTHROPIC" + "_API_KEY")
with open(os.path.join(d, "prostredie"), "w", encoding="utf-8") as f:      # len odtlačok a príznaky – hodnota kľúča sa nikam nezapisuje
    f.write("kluc=%s token=%s ucet=%s" % (hashlib.sha256(k.encode()).hexdigest() if k else "nie",
            "ano" if os.environ.get("ANTHROPIC_AUTH_TOKEN") else "nie", "ano" if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") else "nie"))
sys.stdin.read()
if os.path.exists(os.path.join(d, "zlyhaj")):
    sys.stderr.write("chyba overenia: " + (k or "bez kľúča")); sys.exit(1)
print("OK")
'''


def _odtlacok(h):
    return hashlib.sha256(h.encode()).hexdigest()


class TPlatba(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("aimotor_platba")
        db.init_db()
        self.d = os.path.join(helpers.TMP_DIR, "aimotor_platba"); os.makedirs(self.d, exist_ok=True)
        self.bin, self.subor = os.path.join(self.d, "claude"), os.path.join(self.d, "tajne", "ai-motor-kluc")
        _spustitelny(self.bin, FAKE)
        for f in ("stopa", "prostredie", "zlyhaj", os.path.join("tajne", "ai-motor-kluc"), os.path.join("tajne", "ai-motor-kluc.novy")):
            if os.path.lexists(os.path.join(self.d, f)):
                os.remove(os.path.join(self.d, f))
        self.nast = {"ai": {"engine": self.bin + " -p", "model": "model-skuska", "timeout_sec": 20}}
        prostredie = {k: v for k, v in os.environ.items() if k not in platba.VZDY_ODOBRAT + platba.PRI_KLUCI_ODOBRAT}
        for p in (mock.patch.object(ai_motor, "binary", lambda: self.bin), mock.patch.object(platba, "subor_kluca", lambda: self.subor),
                  mock.patch.object(db, "load_settings", lambda: self.nast), mock.patch.dict(os.environ, prostredie, clear=True),
                  mock.patch.dict(db.APP_DEFAULTS, {"ai.motor_ui": "1", "ai.platba": "", "centrala.tmux_session": ""})):
            p.start(); self.addCleanup(p.stop)

    def _subor(self, meno):
        with open(os.path.join(self.d, meno), encoding="utf-8") as f:
            return f.read()

    def _je(self, meno):
        return os.path.exists(os.path.join(self.d, meno))

    def _nastav_v_db(self, hodnota):
        conn = db.get_conn()
        try:
            db.set_settings(conn, {platba.KEY: hodnota}, 1)
        finally:
            conn.close()

    def _zaznamy(self):
        """Celý audit (databáza aj súbor) ako jeden text – na kontrolu, že v ňom kľúč nie je."""
        conn = db.get_conn()
        try:
            riadky = [dict(r) for r in conn.execute("SELECT action, ok, detail, target FROM audit_log ORDER BY id")]
        finally:
            conn.close()
        subor = ""
        if os.path.exists(helpers.audit.ACTIONS_LOG):
            with open(helpers.audit.ACTIONS_LOG, encoding="utf-8") as f:
                subor = f.read()
        return riadky, json.dumps(riadky, ensure_ascii=False) + subor

    def test_predvolene_prihlasenie_a_kluc_sa_podprocesu_neodovzda(self):
        self.assertEqual(platba.sposob(), ("prihlasenie", None))
        with mock.patch.dict(os.environ, {PREMENNA: KLUC, "ANTHROPIC_AUTH_TOKEN": "iny-udaj", "CLAUDE_CODE_OAUTH_TOKEN": "ucet"}):   # služba ich má vo vlastnom prostredí
            self.assertEqual(engine.run_claude("x", self.nast), "OK")
            self.assertTrue(ai_motor.status()["platba"]["v_prostredi_sluzby"])
        self.assertEqual(self._subor("prostredie"), "kluc=nie token=nie ucet=ano")     # prihlásenie účtom ostáva, kľúč ani iný údaj platby nie
        r = ai_motor.test()
        self.assertEqual((r["ok"], r["sposob"], r["sposob_nazov"]), (True, "prihlasenie", "predplatnom (prihlásenie účtom)"))
        p = ai_motor.status()["platba"]
        self.assertEqual((p["sposob"], p["chyba"], p["kluc"]["stav"], p["meni_sa"], p["v_prostredi_sluzby"]), ("prihlasenie", "", "chyba", True, False))

    def test_kluc_ulozenie_prepnutie_a_beh(self):
        kod, r = _H().post("kluc_uloz", hodnota="  " + KLUC + "\n")
        self.assertEqual((kod, r["ok"]), (200, True), r); self.assertNotIn(KLUC, json.dumps(r))
        self.assertEqual(stat.S_IMODE(os.stat(self.subor).st_mode), 0o600); self.assertFalse(os.path.lexists(self.subor + ".novy"))
        self.assertEqual(platba.sposob()[0], "prihlasenie")                      # uloženie kľúča samo spôsob nemení
        kod, r = _H().post("platba_nastav", sposob="kluc")
        self.assertEqual((kod, r["ok"], r["stara"], r["nova"]), (200, True, "prihlasenie", "kluc")); self.assertNotIn("audit", r)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "ucet", "ANTHROPIC_AUTH_TOKEN": "iny-udaj"}):
            kod, r = _H().post("test")
        self.assertEqual((kod, r["ok"], r["answer"], r["sposob"], r["sposob_nazov"]), (200, True, "OK", "kluc", "kľúči API (platba podľa spotreby)"))
        self.assertEqual(self._subor("prostredie"), "kluc=%s token=nie ucet=nie" % _odtlacok(KLUC))   # podproces dostal práve uložený kľúč a nič iné
        self.assertNotIn(KLUC, self._subor("stopa"))                              # kľúč nie je v príkazovom riadku
        self.assertNotIn(PREMENNA, os.environ)                                    # prostredie služby (a tým iné podprocesy) kľúč nedostalo
        h = _H(); routes_ai_motor.handle_get(h, "/api/ai_motor")
        self.assertEqual((h.out[1]["platba"]["sposob"], h.out[1]["platba"]["kluc"]["ulozeny"], h.out[1]["platba"]["chyba"]), ("kluc", True, ""))
        self.assertNotIn(KLUC, json.dumps(h.out[1]))
        riadky, text = self._zaznamy()
        self.assertNotIn(KLUC, text); self.assertNotIn(KLUC[:20], text)
        zmena = [x for x in riadky if x["action"] == "ai_motor_platba_nastav"]
        self.assertEqual((len(zmena), zmena[0]["ok"], zmena[0]["detail"]), (1, 1, "prihlasenie → kluc"))
        self.assertEqual([x["detail"] for x in riadky if x["action"] == "ai_motor_kluc_uloz"], ["novy"])
        self.assertEqual([x["detail"] for x in riadky if x["action"] == "ai_motor_test"], ["platba=kluc"])

    def test_ziadne_tiche_prepnutie(self):
        self._nastav_v_db("kluc")                                                 # zvolený kľúč, súbor chýba
        with self.assertRaises(platba.Chyba) as e:
            engine.run_claude("x", self.nast)
        self.assertIn("súbor kľúča chýba", str(e.exception)); self.assertIn("sám neprepol", str(e.exception))
        self.assertFalse(self._je("stopa"), "náhradný program sa nesmel spustiť")
        r = ai_motor.test()
        self.assertEqual((r["ok"], r["sposob"]), (False, "kluc")); self.assertIn("súbor kľúča chýba", r["error"])
        self.assertIn("súbor kľúča chýba", ai_motor.status()["platba"]["chyba"])
        os.makedirs(os.path.dirname(self.subor), exist_ok=True)
        for obsah, prava, text in ((KLUC, 0o644, "práva 644"), ("", 0o600, "prázdny"), ("heslo " + KLUC, 0o600, "nemá tvar"), (KLUC, 0o640, "práva 640")):
            with open(self.subor, "w", encoding="utf-8") as f:
                f.write(obsah)
            os.chmod(self.subor, prava)
            with self.assertRaises(platba.Chyba) as e:
                engine.run_claude("x", self.nast)
            self.assertIn(text, str(e.exception)); self.assertNotIn(KLUC, str(e.exception))
            p = ai_motor.status()["platba"]
            self.assertFalse(p["kluc"]["ulozeny"]); self.assertTrue(p["kluc"]["je_subor"]); self.assertIn(text, p["chyba"]); self.assertNotIn(KLUC, json.dumps(p))
        os.remove(self.subor); os.symlink(self.bin, self.subor)                   # odkaz namiesto súboru sa nečíta
        with self.assertRaises(platba.Chyba):
            engine.run_claude("x", self.nast)
        os.remove(self.subor)
        self.assertFalse(self._je("stopa"))
        self._nastav_v_db("nieco-ine")                                            # neznáma hodnota = tiež chyba, nie prihlásenie
        with self.assertRaises(platba.Chyba) as e:
            engine.run_claude("x", self.nast)
        self.assertIn("neznámu hodnotu", str(e.exception)); self.assertEqual(ai_motor.status()["platba"]["sposob"], "")
        with mock.patch.object(db, "db_path", side_effect=OSError("x")):           # spôsob sa nedá zistiť
            self.assertEqual(platba.sposob(), (None, "spôsob platby AI motora sa nedá zistiť (OSError)"))
        self.assertFalse(self._je("stopa"))

    def test_kluc_nie_je_v_chybe_motora(self):
        _H().post("kluc_uloz", hodnota=KLUC); _H().post("platba_nastav", sposob="kluc")
        open(os.path.join(self.d, "zlyhaj"), "w").close()                         # náhradný program vypíše kľúč do chyby a skončí neúspechom
        kod, r = _H().post("test")
        self.assertEqual((kod, r["ok"]), (200, False)); self.assertIn("[kľúč skrytý]", r["error"]); self.assertNotIn(KLUC, json.dumps(r))
        with self.assertRaises(RuntimeError) as e:
            engine.run_claude("x", self.nast)
        self.assertNotIn(KLUC, str(e.exception))
        self.assertNotIn(KLUC, self._zaznamy()[1])

    def test_zly_tvar_nahradenie_odstranenie(self):
        for zly in ("", None, 12, "sk-" + "ant-kratky", "iny-" + KLUC, KLUC + " a", KLUC[:20] + "\n" + KLUC[20:], "sk-" + "ant-" + "x" * 400, ["a"]):
            kod, r = _H().post("kluc_uloz", hodnota=zly)
            self.assertEqual((kod, r["ok"]), (400, False), zly); self.assertNotIn(KLUC, json.dumps(r))
        self.assertFalse(os.path.lexists(self.subor))
        kod, r = _H().post("platba_nastav", sposob="kluc")                        # bez uloženého kľúča sa na kľúč prepnúť nedá
        self.assertEqual((kod, r["ok"]), (409, False)); self.assertIn("najprv kľúč uložte", r["error"]); self.assertEqual(platba.sposob()[0], "prihlasenie")
        self.assertEqual(_H().post("platba_nastav", sposob="zadarmo")[0], 400)
        self.assertEqual(_H().post("kluc_odstran")[0], 409)                       # nie je čo odstrániť
        self.assertEqual(_H().post("kluc_uloz", hodnota=KLUC)[0], 200)
        kod, r = _H().post("kluc_uloz", hodnota=INY)                              # nahradenie len s potvrdením
        self.assertEqual((kod, r["ok"]), (409, False)); self.assertEqual(platba._citaj_kluc()[0], KLUC)
        kod, r = _H().post("kluc_uloz", hodnota=INY, nahradit=True)
        self.assertEqual((kod, r["ok"]), (200, True)); self.assertEqual(platba._citaj_kluc()[0], INY)
        self.assertEqual(_H().post("platba_nastav", sposob="kluc")[0], 200)
        kod, r = _H().post("kluc_odstran")                                        # kým motor beží na kľúči, odstrániť sa nedá
        self.assertEqual((kod, r["ok"]), (409, False)); self.assertTrue(os.path.exists(self.subor))
        self.assertEqual(_H().post("platba_nastav", sposob="prihlasenie")[1]["stara"], "kluc")
        kod, r = _H().post("kluc_odstran")
        self.assertEqual((kod, r["ok"]), (200, True)); self.assertFalse(os.path.lexists(self.subor))
        self.assertEqual(engine.run_claude("x", self.nast), "OK"); self.assertEqual(self._subor("prostredie"), "kluc=nie token=nie ucet=nie")
        riadky, text = self._zaznamy()
        self.assertNotIn(KLUC, text); self.assertNotIn(INY, text)
        self.assertEqual([x["detail"] for x in riadky if x["action"] == "ai_motor_kluc_uloz" and x["ok"]], ["novy", "nahradeny"])
        self.assertEqual([x["detail"] for x in riadky if x["action"] == "ai_motor_kluc_odstran" and x["ok"]], ["odstraneny"])

    def test_bez_prav_spravcu(self):
        h = _H("user"); routes_ai_motor.handle_get(h, "/api/ai_motor")
        self.assertEqual(h.out, (403, {"ok": False, "error": "forbidden"}))
        for akcia, extra in (("platba_nastav", {"sposob": "kluc"}), ("kluc_uloz", {"hodnota": KLUC}), ("kluc_odstran", {})):
            self.assertEqual(_H("user").post(akcia, **extra)[0], 403, akcia)
        self.assertFalse(os.path.lexists(self.subor)); self.assertEqual(platba.sposob()[0], "prihlasenie")

    def test_vypnuta_obrazovka_len_zobrazenie(self):
        _H().post("kluc_uloz", hodnota=KLUC); _H().post("platba_nastav", sposob="kluc")
        with mock.patch.dict(db.APP_DEFAULTS, {"ai.motor_ui": ""}), mock.patch.object(ai_motor, "_run", side_effect=AssertionError("príkaz sa nesmie spustiť")):
            h = _H(); routes_ai_motor.handle_get(h, "/api/ai_motor"); s = h.out[1]
            self.assertEqual((h.out[0], s["enabled"], sorted(s)), (200, False, ["enabled", "ok", "platba"]))
            p = s["platba"]
            self.assertEqual((p["sposob"], p["nazov"], p["kluc"]["ulozeny"], p["meni_sa"]), ("kluc", "kľúči API (platba podľa spotreby)", True, False))
            self.assertIn("len zobrazenie", p["preco_nie"]); self.assertNotIn(KLUC, json.dumps(s))
            for akcia, extra in (("platba_nastav", {"sposob": "prihlasenie"}), ("kluc_uloz", {"hodnota": INY, "nahradit": True}), ("kluc_odstran", {})):
                kod, r = _H().post(akcia, **extra)
                self.assertEqual((kod, r["ok"]), (409, False), akcia); self.assertIn("vypnutá", r["error"])
            self.assertEqual((platba.sposob()[0], platba._citaj_kluc()[0]), ("kluc", KLUC))      # nič sa nezmenilo
        self.assertFalse(self._je("stopa"))

    def test_nastavenie_instalacie_a_databaza_bez_tabulky(self):
        with mock.patch.dict(db.APP_DEFAULTS, {"ai.platba": "kluc"}):             # predvolená hodnota inštalácie
            self.assertEqual(platba.sposob(), ("kluc", None))
            self._nastav_v_db("prihlasenie"); self.assertEqual(platba.sposob(), ("prihlasenie", None))   # hodnota správcu má prednosť
        helpers.tmp_db("aimotor_platba_prazdna")                                  # databáza ešte nevznikla → nikto nič nenastavil
        self.assertEqual(platba.sposob(), ("prihlasenie", None)); self.assertFalse(os.path.exists(db.db_path()))

    def test_karta_centrala_neklame(self):
        zap = {"rezim": "balik", "riadky": [], "sparovanie": {"hotove": True}}
        s = centrala_zhrnutie.zhrnutie({"ma": False}, zap, {"stav": "nebezi"}, False)
        self.assertIn("Prihlásenie majú spoločné.", s["vysvetlenie"]); self.assertIn("(to isté prihlásenie používa aj AI motor)", s["veta"])
        k = centrala_zhrnutie.zhrnutie({"ma": False}, zap, {"stav": "nebezi"}, False, motor_na_kluci=True)
        self.assertNotIn("spoločné", k["vysvetlenie"]); self.assertIn(platba.CENTRALA_VETA, k["vysvetlenie"])
        self.assertNotIn("používa", k["veta"]); self.assertIn("Prihlásenie ešte chýba.", k["veta"])
        self.assertIn("Prihlásenie je hotové, chýba však potrebný program.", centrala_zhrnutie.zhrnutie({"ma": False}, zap, {"stav": "nebezi"}, True, motor_na_kluci=True)["veta"])
        self.assertFalse(platba.na_kluci())
        _H().post("kluc_uloz", hodnota=KLUC); _H().post("platba_nastav", sposob="kluc")
        self.assertTrue(platba.na_kluci())
        with mock.patch.object(centrala, "_tmux", lambda: None):
            d = centrala_zhrnutie.dopln({"instalacia": {"ma": False}, "zapnutie": dict(zap), "stav": {"okno": {"stav": "nebezi"}}})
        self.assertIn(platba.CENTRALA_VETA, d["zhrnutie"]["vysvetlenie"])

    def test_obrazovky(self):
        def ui(*cesta):
            with open(os.path.join(BASE, "ui", *cesta), encoding="utf-8") as f:
                return f.read()
        for js in (ui("ai_motor.js"), ui("m", "m_aimotor.js")):
            for text in ("Motor beží na", "predplatnom (prihlásenie účtom)", "kľúči API (platba podľa spotreby)", "platba_nastav", "kluc_uloz", "kluc_odstran",
                         "password", "Naozaj zmeniť spôsob platby?", "Naozaj odstrániť kľúč?", "Naozaj nahradiť uložený kľúč?", "preco_nie", "skúška bežala na",
                         "právami 600"):
                self.assertIn(text, js)
            for zle in ("style=", ".style.", "confirm(", "localStorage", "console.log", "sk-ant", "ai.platba", "ai.motor_ui\"", "€", "$ "):
                self.assertNotIn(zle, js)
        self.assertIn(".aim-kluc", ui("styles.css"))
        for js in (ui("centrala_zapnutie.js"), ui("m", "m_centrala_zapnutie.js")):
            self.assertIn("motor_na_kluci", js); self.assertIn("kľúč sa centrály netýka", js)
        for veta in (platba.ROZDIEL, platba.LEN_ZOBRAZENIE, platba.CENTRALA_VETA) + tuple(platba.POPIS.values()):
            self.assertNotIn("ai.", veta); self.assertNotRegex(veta, r"\d")       # bez názvov nastavení, bez cien a čísel limitov


if __name__ == "__main__":
    unittest.main()
