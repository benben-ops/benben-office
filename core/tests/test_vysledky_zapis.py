"""Výsledky, krok 1 (19. 11. 2026) – zápis údajov, ktoré sa dovtedy nikde nezapisovali:
  A  počítadlo dopytov na AI motor (src/modules/vysledky_ai.py, src/ai/engine.py, tabuľka ai_dopyty)
  B  účel a vlastník podľa volajúceho (všetky miesta volania v zdroji + vybrané cesty naživo)
  C  udalosť pri vzniku návrhu odpovede (src/modules/vysledky_zapis.py, záznam udalostí)
  D  príznak pri odoslaní (bez úpravy / upravené / vlastné / neznáme; odpoveď / preposlanie / neznáme)
  E  migrácia tabuľky (prázdna databáza, existujúca databáza, opakovaný štart) a čistenie starých riadkov
AI motor je nahradený skriptom v tests/_tmp (žiadna sieť, žiadny skutočný program), odoslanie e-mailu záznamom, databáza dočasná.
Všetky údaje sú vymyslené. Tajný reťazec TAJNE sa vkladá do dopytu, odpovede aj chyby motora a nesmie sa objaviť v žiadnom zázname."""
import ast
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
from tests import helpers  # noqa: E402
from tests import test_auto_odpoved as tao  # noqa: E402
from tests.test_ai_motor import _spustitelny  # noqa: E402
from src.store import db, db_schema_vysledky  # noqa: E402
from src.ai import engine, orchestrator as orch  # noqa: E402
from src.modules import actions, ai_motor, ai_motor_platba as platba, audit, messages, messages_tg  # noqa: E402
from src.modules import vysledky_ai as va, vysledky_zapis as vz  # noqa: E402

TAJNE = "TAJNY-RETAZEC-" + "Qx7" * 5
ACC = "acc-test"
FAKE = r'''#!/usr/bin/env python3
import os, sys, time
d = os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(d, "stopa"), "a", encoding="utf-8") as f: f.write("beh\n")
except OSError: pass   # v ohrade (vlna 2b) je priečinok motora len na čítanie
vstup = sys.stdin.read()
if os.path.exists(os.path.join(d, "spi")): time.sleep(6)
if os.path.exists(os.path.join(d, "zlyhaj")):
    sys.stderr.write("chyba motora: " + vstup); sys.exit(3)
print("ozvena: " + vstup if os.path.exists(os.path.join(d, "ozvena")) else "OK")
'''


def _riadky(tabulka="ai_dopyty"):
    conn = db.get_conn()
    try:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {tabulka} ORDER BY id")]
    finally:
        conn.close()


def _udalosti(action, conn=None):
    c = conn or db.get_conn()
    try:
        return [dict(r) for r in c.execute("SELECT user_id, actor, action, target, detail FROM audit_log WHERE action=? ORDER BY id", (action,))]
    finally:
        if conn is None:
            c.close()


def _vsetko_ako_text():
    """Celá tabuľka dopytov, celý záznam udalostí a súbor záznamu ako jeden text – na hľadanie tajného reťazca."""
    text = json.dumps(_riadky(), ensure_ascii=False) + json.dumps(_riadky("audit_log"), ensure_ascii=False)
    if os.path.exists(helpers.audit.ACTIONS_LOG):
        with open(helpers.audit.ACTIONS_LOG, encoding="utf-8") as f:
            text += f.read()
    return text


def _cisty_stav():
    va._rad.clear(); va._logovane.clear(); va._cistene = 0.0


class _SMotorom(unittest.TestCase):
    """Spoločná príprava: dočasná databáza + náhradný program motora v tests/_tmp."""
    MENO = "vysledky"

    def setUp(self):
        zaznam = os.path.join(helpers.TMP_DIR, self.MENO + "_actions.log")     # vlastný súbor záznamu – spoločný obsahuje riadky iných testov
        if os.path.exists(zaznam):
            os.remove(zaznam)
        helpers.redirect_audit_log(zaznam)
        helpers.tmp_db(self.MENO)
        self.conn = helpers.init_db_isolated()
        self.d = os.path.join(helpers.TMP_DIR, self.MENO + "_motor"); os.makedirs(self.d, exist_ok=True)
        self.bin = os.path.join(self.d, "nahradny-motor")
        _spustitelny(self.bin, FAKE)
        for f in ("stopa", "zlyhaj", "spi", "ozvena"):
            if os.path.lexists(os.path.join(self.d, f)):
                os.remove(os.path.join(self.d, f))
        self.nast = {"ai": {"engine": self.bin + " -p", "model": "model-skuska", "timeout_sec": 20}}
        for p in (mock.patch.object(db, "load_settings", lambda: self.nast), mock.patch.object(ai_motor, "binary", lambda: self.bin),
                  mock.patch.object(platba, "subor_kluca", lambda: os.path.join(self.d, "tajne", "kluc")),
                  mock.patch.dict(db.APP_DEFAULTS, {"ai.platba": "", "ai.motor_ui": "1", "centrala.tmux_session": ""})):
            p.start(); self.addCleanup(p.stop)
        _cisty_stav(); self.addCleanup(_cisty_stav)
        self.addCleanup(self.conn.close)

    def _znacka(self, meno, je=True):
        cesta = os.path.join(self.d, meno)
        if je:
            open(cesta, "w").close()
        elif os.path.exists(cesta):
            os.remove(cesta)

    def _behov(self):
        cesta = os.path.join(self.d, "stopa")
        if not os.path.exists(cesta):
            return 0
        with open(cesta, encoding="utf-8") as f:
            return len(f.read().splitlines())


# ── A: počítadlo dopytov ─────────────────────────────────────────────────────
class TPocitadlo(_SMotorom):
    MENO = "vysledky_a"

    def test_uspesne_volanie_prave_jeden_riadok(self):
        pred = int(time.time())
        self.assertEqual(engine.run_claude("dopyt " + TAJNE, self.nast, ucel="triedenie", user_id=7), "OK")
        r = _riadky()
        self.assertEqual(len(r), 1); r = r[0]
        self.assertEqual((r["ucel"], r["model"], r["vysledok"], r["chyba"], r["user_id"], r["platba"], r["nastroje"]),
                         ("triedenie", "model-skuska", "ok", None, 7, "prihlasenie", 0))
        self.assertEqual((r["vstup_zn"], r["vystup_zn"]), (len("dopyt " + TAJNE), 2))
        self.assertIsInstance(r["ts"], int); self.assertTrue(pred <= r["ts"] <= int(time.time()))     # sekundy, tvar ako audit_log.ts
        self.assertTrue(0 <= r["trvanie_ms"] < 20000)
        self.assertEqual(self._behov(), 1); self.assertEqual(va.caka(), 0)
        engine.run_claude("druhý", self.nast, model="model-osoby", tools=["WebSearch", "WebFetch", "Bash"])
        r = _riadky()
        self.assertEqual(len(r), 2)                                                                     # každé volanie = jeden riadok
        self.assertEqual((r[1]["ucel"], r[1]["model"], r[1]["user_id"], r[1]["nastroje"]), ("ine", "model-osoby", None, 2))   # Bash sa nikdy nepovolí

    def test_chyba_motora_jeden_riadok_a_povodna_vynimka(self):
        self._znacka("zlyhaj")
        with self.assertRaises(RuntimeError) as e:
            engine.run_claude("dopyt " + TAJNE, self.nast, ucel="pripad", user_id=1)
        self.assertIn("rc=3", str(e.exception))
        r = _riadky()
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0]["vysledok"], r[0]["chyba"], r[0]["ucel"], r[0]["user_id"], r[0]["vystup_zn"], r[0]["platba"]),
                         ("chyba", "navratovy_kod", "pripad", 1, None, "prihlasenie"))
        self.assertFalse(TAJNE in _vsetko_ako_text())                                                     # text chyby motora sa nezapisuje

    def test_vyprsany_cas(self):
        self._znacka("spi")
        nast = {"ai": {**self.nast["ai"], "timeout_sec": 1}}
        with self.assertRaises(subprocess.TimeoutExpired):
            engine.run_claude("x", nast, ucel="prieskum")
        r = _riadky()
        self.assertEqual(len(r), 1); self.assertEqual((r[0]["vysledok"], r[0]["chyba"], r[0]["ucel"]), ("cas", "cas", "prieskum"))
        self.assertGreaterEqual(r[0]["trvanie_ms"], 900)

    def test_program_chyba_a_nepouzitelna_platba(self):
        with self.assertRaises(OSError):
            engine.run_claude("x", {"ai": {"engine": os.path.join(self.d, "nie-je") + " -p", "model": "m", "timeout_sec": 5}}, ucel="skuska")
        conn = db.get_conn()
        try:
            db.set_settings(conn, {platba.KEY: "kluc"}, 1)                                              # zvolený kľúč, súbor chýba → motor sa nespustí
        finally:
            conn.close()
        with self.assertRaises(platba.Chyba):
            engine.run_claude("x", self.nast, ucel="skuska")
        r = _riadky()
        self.assertEqual([(x["vysledok"], x["chyba"], x["platba"]) for x in r], [("chyba", "spustenie", "prihlasenie"), ("chyba", "platba", None)])
        self.assertEqual(self._behov(), 0)

    def test_ucel_neznamy_je_ine_a_vlastnik_z_bloku(self):
        for u in (None, "", "neexistuje", "TRIEDENIE ", 5):
            engine.run_claude("x", self.nast, ucel=u)
        self.assertEqual([x["ucel"] for x in _riadky()], ["ine", "ine", "ine", "triedenie", "ine"])
        with va.vlastnik(9):
            engine.run_claude("x", self.nast, ucel="rozhovor")
            engine.run_claude("x", self.nast, ucel="rozhovor", user_id=4)                               # parameter má prednosť
            with va.vlastnik(None):
                engine.run_claude("x", self.nast)
        engine.run_claude("x", self.nast)                                                               # po bloku bez vlastníka
        self.assertEqual(va.pre(12, engine.run_claude, "x", self.nast, ucel="hladanie"), "OK")
        engine.run_claude("x", self.nast, user_id="nie-cislo")
        self.assertEqual([x["user_id"] for x in _riadky()][5:], [9, 4, None, None, 12, None])
        self.assertTrue(set(x["ucel"] for x in _riadky()) <= set(va.UCELY))

    def test_ziadny_text_dopytu_ani_odpovede(self):
        self._znacka("ozvena")                                                                          # motor vráti tajný reťazec aj v odpovedi
        out = engine.run_claude("dopyt s tajomstvom " + TAJNE, self.nast, ucel="navrh_odpovede", user_id=1)
        self.assertIn(TAJNE, out)
        self._znacka("zlyhaj")
        with self.assertRaises(RuntimeError):
            engine.run_claude("dopyt s tajomstvom " + TAJNE, self.nast, ucel="navrh_odpovede", user_id=1)
        self.assertEqual(len(_riadky()), 2)
        self.assertFalse(TAJNE in _vsetko_ako_text()); self.assertFalse("tajomstvom" in _vsetko_ako_text())
        stlpce = {c[1] for c in self.conn.execute("PRAGMA table_info(ai_dopyty)")}
        self.assertEqual(stlpce, {"id", "ts", "ucel", "model", "trvanie_ms", "vysledok", "chyba", "user_id", "platba", "nastroje", "vstup_zn", "vystup_zn"})

    def test_chyba_zapisu_nezhodi_volanie(self):
        with mock.patch.object(va, "_spojenie", side_effect=sqlite3.OperationalError("database is locked")), mock.patch("builtins.print") as vypis:
            self.assertEqual(engine.run_claude("x", self.nast, ucel="triedenie", user_id=1), "OK")
            self.assertEqual(engine.run_claude("y", self.nast, ucel="triedenie", user_id=1), "OK")
        self.assertEqual(va.caka(), 2); self.assertEqual(_riadky(), [])
        self.assertEqual(vypis.call_count, 1)                                                           # tá istá chyba sa do logu vypíše raz
        self.assertIn("volanie AI pokračuje", vypis.call_args[0][0])
        self.assertEqual(engine.run_claude("z", self.nast, ucel="pripad"), "OK")                        # ďalšie volanie dopíše aj čakajúce
        self.assertEqual([x["ucel"] for x in _riadky()], ["triedenie", "triedenie", "pripad"]); self.assertEqual(va.caka(), 0)
        with mock.patch.object(va, "_uloz", side_effect=RuntimeError("pokazené")), mock.patch("builtins.print"):   # chyba v samotnom počítadle volanie nezmení
            self.assertEqual(engine.run_claude("x", self.nast, ucel="skuska"), "OK")
        z = va.zaciatok(object(), object(), object(), object())                                         # nezmyselné vstupy záznam nezhodia
        self.assertEqual((z["ucel"], z["user_id"], z["vstup_zn"]), ("ine", None, None))
        self.assertEqual(engine.run_claude("x", {"ai": {**self.nast["ai"]}}, ucel=object(), user_id=object()), "OK")
        self._znacka("zlyhaj")
        with mock.patch.object(va, "_uloz", side_effect=RuntimeError("pokazené")), mock.patch("builtins.print"):
            with self.assertRaises(RuntimeError) as e:                                                  # pôvodná chyba motora ostáva pôvodnou
                engine.run_claude("x", self.nast)
        self.assertIn("claude-code zlyhal", str(e.exception))

    def test_tabulka_chyba_a_databaza_sa_nezaklada(self):
        self.conn.execute("DROP TABLE ai_dopyty"); self.conn.commit()
        with mock.patch("builtins.print"):
            self.assertEqual(engine.run_claude("x", self.nast, ucel="triedenie"), "OK")                # služba ešte nebola reštartovaná
        self.assertEqual(va.caka(), 1)
        db_schema_vysledky.ensure(self.conn)
        self.assertTrue(va.dopis()); self.assertEqual(len(_riadky()), 1)
        nova = os.path.join(helpers.TMP_DIR, "vysledky_nie_je.db")
        if os.path.exists(nova):
            os.remove(nova)
        with mock.patch.object(db, "db_path", lambda: nova), mock.patch("builtins.print"):
            self.assertEqual(engine.run_claude("x", self.nast), "OK")
        self.assertFalse(os.path.exists(nova)); _cisty_stav()

    def test_zamknuta_databaza_volanie_nezdrzi(self):
        ina = sqlite3.connect(db.db_path())
        try:
            ina.execute("BEGIN IMMEDIATE")                                                              # iný zápis drží zámok
            t0 = time.monotonic()
            with mock.patch("builtins.print"):
                self.assertEqual(engine.run_claude("x", self.nast, ucel="triedenie", user_id=1), "OK")
            trvanie = time.monotonic() - t0
            ina.rollback()
        finally:
            ina.close()
        self.assertLess(trvanie, va.ZAPIS_LIMIT_S + 3.0)                                                # limit zápisu + beh náhradného programu
        self.assertEqual(va.caka(), 1)
        self.assertTrue(va.dopis())
        r = _riadky()
        self.assertEqual(len(r), 1); self.assertEqual((r[0]["ucel"], r[0]["vysledok"]), ("triedenie", "ok"))

    def test_rad_v_pamati_ma_strop(self):
        with mock.patch.object(va, "_spojenie", side_effect=sqlite3.OperationalError("x")), mock.patch("builtins.print"), mock.patch.object(va, "RAD_MAX", 5):
            for i in range(9):
                va.koniec(va.zaciatok("triedenie", i, "m", "x"), vystup="y")
        self.assertEqual(va.caka(), 5)
        self.assertTrue(va.dopis()); self.assertEqual([x["user_id"] for x in _riadky()], [4, 5, 6, 7, 8])


# ── B: účel a vlastník podľa volajúceho ──────────────────────────────────────
class TUcelPodlaVolajuceho(_SMotorom):
    MENO = "vysledky_b"

    def test_kazde_volanie_v_zdroji_ma_ucel_zo_zoznamu(self):
        najdene = []
        for koren, _d, subory in os.walk(os.path.join(BASE, "src")):
            for s in subory:
                if not s.endswith(".py"):
                    continue
                cesta = os.path.join(koren, s)
                with open(cesta, encoding="utf-8") as f:
                    strom = ast.parse(f.read())
                for uzol in ast.walk(strom):
                    if isinstance(uzol, ast.Call) and isinstance(uzol.func, ast.Attribute) and uzol.func.attr == "run_claude":
                        ucel = [k.value for k in uzol.keywords if k.arg == "ucel"]
                        self.assertTrue(ucel and isinstance(ucel[0], ast.Constant) and ucel[0].value in va.UCELY and ucel[0].value != va.INE,
                                        f"{os.path.relpath(cesta, BASE)}:{uzol.lineno} – volanie AI bez účelu zo zoznamu")
                        najdene.append(ucel[0].value)
        self.assertGreaterEqual(len(najdene), 17)                                                       # 17 miest volania v 13 súboroch k 19. 11. 2026
        self.assertEqual(set(najdene), set(va.UCELY) - {va.INE})                                        # každý účel zoznamu sa naozaj používa

    def test_cesty_nazivo(self):
        helpers.seed_account(self.conn, ACC, user_id=1)
        m = helpers.seed_mail(self.conn, ACC, 41, flags="", from_addr="partner@firma.test", subject="Dopyt", body="Prosím o ponuku. " + TAJNE)
        self.conn.commit()
        self.assertTrue(actions.gen_reply(m, 1)["ok"])
        self.assertTrue(ai_motor.test()["ok"])
        from src.modules import actions_events, actions_learning
        with mock.patch.object(engine, "extract_json", return_value={"has_event": False}):
            self.assertTrue(actions_events.gen_event(m, 1)["ok"])
        self.assertTrue(actions_learning.briefing(1)["ok"])
        self.assertTrue(actions.mail_chat(m, 1, "Čo chce odosielateľ?")["ok"])
        r = [(x["ucel"], x["user_id"], x["vysledok"]) for x in _riadky()]
        self.assertEqual(r, [("navrh_odpovede", 1, "ok"), ("skuska", None, "ok"), ("udalost", 1, "ok"), ("prehlad", 1, "ok"),
                             ("hladanie", 1, "ok"), ("rozhovor_mail", 1, "ok")])
        self.assertEqual(self._behov(), len(r) - (1 if engine._BWRAP else 0))                                                  # rozhovor nad správou beží v ohrade – tam motor stopu nezapíše (priečinok len na čítanie)
        self.assertNotIn(TAJNE, json.dumps(_riadky(), ensure_ascii=False))


# ── C + D: vznik návrhu a príznak odoslania (e-mail) ─────────────────────────
class TNavrhAOdoslanie(_SMotorom):
    MENO = "vysledky_cd"

    def setUp(self):
        super().setUp()
        c = self.conn
        helpers.seed_account(c, ACC, user_id=1)
        self.m = helpers.seed_mail(c, ACC, 41, flags="", from_addr="partner@firma.test", subject="Dopyt", body="Prosím o ponuku.")
        self.m2 = helpers.seed_mail(c, ACC, 42, flags="", from_addr="iny@firma.test", subject="Otázka", body="Kedy dodáte?")
        c.commit()
        self.sent = []
        p = mock.patch.object(actions.smtp_client, "send_mail", lambda acc, to, subj, body, **kw: (self.sent.append(body) or f"<odoslane-{len(self.sent)}@local>"))
        p.start(); self.addCleanup(p.stop)
        self.fake = helpers.FakeIMAP({41: set(), 42: set()})
        self._znacka("ozvena")                                                                          # návrh z motora = „ozvena: <dopyt>“

    def _priznaky(self):
        return [(u["actor"], u["target"], u["detail"]) for u in _udalosti(vz.ODOSLANIE)]

    def _posli(self, fn, *a, **kw):
        with helpers.patched_imap(self.fake):
            res = fn(*a, **kw)
        self.assertTrue(res.get("ok"), res)
        return res

    # C
    def test_vznik_navrhu_jedna_udalost_na_kazdej_ceste(self):
        g = actions.gen_reply(self.m, 1)                                                                # tlačidlo Pripraviť odpoveď (plná obrazovka aj mobil)
        self.assertEqual(_udalosti(vz.NAVRH_VZNIK), [{"user_id": 1, "actor": "ui", "action": "navrh_vznik", "target": g["draft_id"], "detail": "zdroj=button kto=clovek prepis=0"}])
        g2 = actions.gen_reply(self.m, 1)                                                               # opakované generovanie prepíše ten istý návrh
        self.assertEqual(g2["draft_id"], g["draft_id"])
        self.assertEqual(_udalosti(vz.NAVRH_VZNIK)[-1]["detail"], "zdroj=button kto=clovek prepis=1")
        actions._apply_mailchat_draft('Text.\n```draft\n{"body": "Návrh z rozhovoru ' + TAJNE + '"}\n```', self.m2, 1)   # rozhovor nad mailom
        self.assertEqual((_udalosti(vz.NAVRH_VZNIK)[-1]["actor"], _udalosti(vz.NAVRH_VZNIK)[-1]["detail"]), ("ui", "zdroj=mailchat kto=clovek prepis=0"))
        for actor, kto in (("chat", "clovek"), ("telegram", "clovek"), ("mcp", "automatika"), ("claude", "automatika")):   # okno asistenta / centrála
            res = orch.ALLOWED_ACTIONS["save_draft"]["exec"](1, {"rowid": self.m2, "body": "Návrh asistenta " + TAJNE}, actor)
            self.assertTrue(res["ok"], res)
            u = _udalosti(vz.NAVRH_VZNIK)[-1]
            self.assertEqual((u["actor"], u["target"], u["detail"]), (actor, res["draft_id"], f"zdroj=assistant kto={kto} prepis=0"))
        d = actions.save_reply_draft(1, self.m2, "Návrh služby", source="preskumat", actor="sluzba-auto")   # Preskúmať službou
        self.assertEqual((_udalosti(vz.NAVRH_VZNIK)[-1]["actor"], _udalosti(vz.NAVRH_VZNIK)[-1]["detail"]), ("sluzba-auto", "zdroj=preskumat kto=sluzba prepis=0"))
        actions.save_reply_draft(1, self.m2, "Návrh pravidla", source="automation")                     # pravidlo pošty (recenzie)
        self.assertEqual((_udalosti(vz.NAVRH_VZNIK)[-1]["actor"], _udalosti(vz.NAVRH_VZNIK)[-1]["detail"]), ("automation", "zdroj=automation kto=automatika prepis=0"))
        actions.save_reply_draft(1, self.m2, "Návrh bez pôvodu", source="assistant")                    # volajúci neuviedol, kto návrh vyžiadal
        self.assertEqual((_udalosti(vz.NAVRH_VZNIK)[-1]["actor"], _udalosti(vz.NAVRH_VZNIK)[-1]["detail"]), ("nezname", "zdroj=assistant kto=nezname prepis=0"))
        n = len(_udalosti(vz.NAVRH_VZNIK))
        self.assertEqual(n, 10)                                                                         # 10 uložení = 10 udalostí
        self.assertFalse(actions.save_reply_draft(1, self.m2, "   ")["ok"])                             # neuložený návrh = žiadna udalosť
        self.assertFalse(actions.save_reply_draft(1, 987654, "text")["ok"])
        self.assertEqual(len(_udalosti(vz.NAVRH_VZNIK)), n)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM reply_drafts").fetchone()[0], 9)       # 10 udalostí, z toho 1 prepis
        self.assertFalse(TAJNE in _vsetko_ako_text()); self.assertNotIn("firma.test", json.dumps(_udalosti(vz.NAVRH_VZNIK)))
        self.assertTrue(d["ok"])

    def test_preskumat_sluzbou_odovzdava_aktera_sluzby(self):
        with open(os.path.join(BASE, "src", "modules", "preskumat_sluzba.py"), encoding="utf-8") as f:
            self.assertIn("source=ZDROJ, actor=case_auto.ACTOR_SLUZBA", f.read())
        self.assertEqual(vz.kto("sluzba-auto"), "sluzba")

    # D
    def test_navrh_bez_upravy_upraveny_a_prepisany(self):
        g = actions.gen_reply(self.m, 1)
        self.assertTrue(actions.update_reply_draft(1, g["draft_id"], body=g["draft"])["ok"])           # uloženie bez zmeny (obrazovka ukladá vždy pred odoslaním)
        self.assertEqual(_udalosti(vz.NAVRH_UPRAVA), [])
        self._posli(actions.send_reply_draft, 1, g["draft_id"])
        self.assertEqual(self._priznaky(), [("ui", str(self.m), f"kanal=email druh=odpoved text=bez_upravy navrh={g['draft_id']} hlas=0")])
        g2 = actions.gen_reply(self.m2, 1)
        self.assertTrue(actions.update_reply_draft(1, g2["draft_id"], subject="Re: Iný predmet")["ok"])   # zmena predmetu nie je úprava textu
        self.assertEqual(_udalosti(vz.NAVRH_UPRAVA)[-1]["detail"], "telo=0 predmet=1 komu=0")
        self.assertEqual(vz.stav_navrhu(self.conn, 1, g2["draft_id"]), "bez_upravy")
        self.assertTrue(actions.update_reply_draft(1, g2["draft_id"], body="Upravený text " + TAJNE)["ok"])
        self.assertEqual((_udalosti(vz.NAVRH_UPRAVA)[-1]["target"], _udalosti(vz.NAVRH_UPRAVA)[-1]["detail"]), (g2["draft_id"], "telo=1 predmet=0 komu=0"))
        self.assertEqual(vz.stav_navrhu(self.conn, 1, g2["draft_id"]), "upravene")
        actions.gen_reply(self.m2, 1)                                                                   # nové generovanie prepíše upravený návrh → znova bez úpravy
        self.assertEqual(vz.stav_navrhu(self.conn, 1, g2["draft_id"]), "bez_upravy")
        self.assertTrue(actions.update_reply_draft(1, g2["draft_id"], body="Znova upravené")["ok"])
        self._posli(actions.send_reply_draft, 1, g2["draft_id"])
        self.assertEqual(self._priznaky()[-1], ("ui", str(self.m2), f"kanal=email druh=odpoved text=upravene navrh={g2['draft_id']} hlas=0"))
        self.assertEqual(len(self._priznaky()), 2); self.assertEqual(len(self.sent), 2)                 # jedno odoslanie = jedna udalosť
        self.assertFalse(TAJNE in _vsetko_ako_text())

    def test_navrh_spred_zavedenia_je_nezname(self):
        mid = helpers.mail_row(self.conn, self.m)["id"]
        self.conn.execute("INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, source, status, created_ts) VALUES ('stary-1', 1, ?, 'partner@firma.test', 'Re: Dopyt', 'Starý návrh', 'button', 'draft', 1)", (mid,))
        self.conn.commit()
        self.assertEqual(vz.stav_navrhu(self.conn, 1, "stary-1"), "nezname")                            # či ho niekto upravil pred zavedením, sa nedá zistiť
        self._posli(actions.send_reply_draft, 1, "stary-1")
        self.assertEqual(self._priznaky(), [("ui", str(self.m), "kanal=email druh=odpoved text=nezname navrh=stary-1 hlas=0")])
        mid2 = helpers.mail_row(self.conn, self.m2)["id"]
        self.conn.execute("INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, source, status, created_ts) VALUES ('stary-2', 1, ?, 'iny@firma.test', 'Re: Otázka', 'Starý návrh', 'button', 'draft', 1)", (mid2,))
        self.conn.commit()
        self.assertTrue(actions.update_reply_draft(1, "stary-2", body="Teraz upravený")["ok"])         # úprava po zavedení je istá
        self._posli(actions.send_reply_draft, 1, "stary-2")
        self.assertEqual(self._priznaky()[-1][2], "kanal=email druh=odpoved text=upravene navrh=stary-2 hlas=0")

    def test_odpoved_z_detailu_mailu(self):
        g = actions.gen_reply(self.m, 1)
        self._posli(actions.send_reply, self.m, 1, "  " + g["draft"].replace("\n", "\r\n") + "\n", actor="ui")   # ten istý text (konce riadkov nerozhodujú)
        self.assertEqual(self._priznaky()[-1], ("ui", str(self.m), f"kanal=email druh=odpoved text=bez_upravy navrh={g['draft_id']} hlas=0"))
        g2 = actions.gen_reply(self.m2, 1)
        self._posli(actions.send_reply, self.m2, 1, g2["draft"] + " A ešte dodatok " + TAJNE, actor="ui")
        self.assertEqual(self._priznaky()[-1], ("ui", str(self.m2), f"kanal=email druh=odpoved text=upravene navrh={g2['draft_id']} hlas=0"))
        self._posli(actions.send_reply, self.m2, 1, "Vlastný text bez návrhu " + TAJNE, actor="ui")    # návrhy mailu sú už uzavreté
        self.assertEqual(self._priznaky()[-1], ("ui", str(self.m2), "kanal=email druh=odpoved text=vlastne navrh=- hlas=0"))
        self.assertEqual(len(self._priznaky()), 3); self.assertFalse(TAJNE in _vsetko_ako_text())

    def test_neuvedeny_odosielatel_a_iny_nez_clovek(self):
        g = actions.gen_reply(self.m, 1)
        self._posli(actions.send_reply, self.m, 1, "Iný text", vybavene=False)                          # volajúci neuviedol, kto odosiela; návrh ostáva otvorený
        self.assertEqual(self._priznaky()[-1], ("nezname", str(self.m), f"kanal=email druh=odpoved text=nezname navrh={g['draft_id']} hlas=0"))
        self._posli(actions.send_reply, self.m, 1, "Text centrály", vybavene=False, actor="claude")    # centrála píše vlastný text, aj keď návrh existuje
        self.assertEqual(self._priznaky()[-1], ("claude", str(self.m), "kanal=email druh=odpoved text=vlastne navrh=- hlas=0"))
        self._posli(actions.send_reply, self.m2, 1, "Bez návrhu")                                       # žiadny návrh k mailu = isto vlastný text
        self.assertEqual(self._priznaky()[-1], ("nezname", str(self.m2), "kanal=email druh=odpoved text=vlastne navrh=- hlas=0"))
        self._posli(orch.ALLOWED_ACTIONS["send_reply"]["exec"], 1, {"rowid": self.m2, "body": "Hlasová verzia", "_vybavene": False, "_hlas": True}, "claude-auto")
        self.assertEqual(self._priznaky()[-1], ("claude-auto", str(self.m2), "kanal=email druh=odpoved text=vlastne navrh=- hlas=1"))
        self._posli(orch.ALLOWED_ACTIONS["send_reply"]["exec"], 1, {"rowid": self.m2, "body": "x", "_navrh": {"id": "abc-1; DROP", "text": "upravene"}}, "mcp")
        self.assertEqual(self._priznaky()[-1], ("mcp", str(self.m2), "kanal=email druh=odpoved text=upravene navrh=abc-1DROP hlas=0"))
        self._posli(orch.ALLOWED_ACTIONS["send_reply"]["exec"], 1, {"rowid": self.m2, "body": "x", "_navrh": {"id": "abc", "text": "vymyslene"}}, "mcp")
        self.assertEqual(self._priznaky()[-1][2], "kanal=email druh=odpoved text=vlastne navrh=- hlas=0")   # neplatný príznak z argumentov sa neprevezme

    def test_preposlanie(self):
        self._posli(actions.forward_mail, self.m, 1, "kolega@firma.test", "Pozri " + TAJNE, actor="ui")
        self._posli(orch.ALLOWED_ACTIONS["forward"]["exec"], 1, {"rowid": self.m, "to_addr": "kolega@firma.test"}, "chat")
        self.assertEqual(self._priznaky(), [("ui", str(self.m), "kanal=email druh=preposlanie text=vlastne navrh=- hlas=0"),
                                            ("chat", str(self.m), "kanal=email druh=preposlanie text=vlastne navrh=- hlas=0")])
        self.assertFalse(TAJNE in _vsetko_ako_text()); self.assertNotIn("kolega@", json.dumps(_udalosti(vz.ODOSLANIE)))

    def test_chyba_zapisu_udalosti_nezhodi_ulozenie_ani_odoslanie(self):
        povodny = audit.log

        def _pokazeny(conn, user_id, actor, action, *a, **kw):
            if action in (vz.NAVRH_VZNIK, vz.NAVRH_UPRAVA, vz.ODOSLANIE):
                raise sqlite3.OperationalError("database is locked")
            return povodny(conn, user_id, actor, action, *a, **kw)
        with mock.patch.object(audit, "log", _pokazeny), mock.patch("builtins.print") as vypis:
            g = actions.gen_reply(self.m, 1)
            self.assertTrue(g["saved_to_drafts"])
            self.assertTrue(actions.update_reply_draft(1, g["draft_id"], body="Zmenené")["ok"])
            self._posli(actions.send_reply_draft, 1, g["draft_id"])
            self._posli(actions.forward_mail, self.m2, 1, "kolega@firma.test", actor="ui")
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.conn.execute("SELECT status FROM reply_drafts WHERE id=?", (g["draft_id"],)).fetchone()[0], "sent")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM decisions WHERE type IN ('reply','forward')").fetchone()[0], 2)
        self.assertEqual(len(_udalosti(vz.NAVRH_VZNIK)) + len(_udalosti(vz.NAVRH_UPRAVA)) + len(_udalosti(vz.ODOSLANIE)), 0)
        self.assertTrue(any("udalosť" in str(v[0][0]) for v in vypis.call_args_list))                   # chyba je v logu služby

    def test_obrazovka_posiela_aktera(self):
        with open(os.path.join(BASE, "src", "api", "app.py"), encoding="utf-8") as f:
            zdroj = f.read()
        self.assertIn('actions.send_reply(rid, uid, payload.get("body", ""), payload.get("subject"), actor="ui")', zdroj)
        self.assertIn('payload.get("note", ""), actor="ui")', zdroj)
        with open(os.path.join(BASE, "src", "modules", "reviews.py"), encoding="utf-8") as f:
            self.assertIn('to_addr=to_addr, cc=cc, actor="automation")', f.read())


# ── D: automatická odpoveď, Telegram, Správy (príprava z testov automatickej odpovede) ──
class TOdoslanieKanaly(tao.TAutoOdpoved):
    def setUp(self):
        super().setUp()
        _cisty_stav()

    def _priznaky(self):
        return [(u["actor"], u["target"], u["detail"]) for u in _udalosti(vz.ODOSLANIE, self.conn)]

    def test_automaticka_odpoved_email(self):
        rowid = self._mail(11, "Ahoj, kedy bude uzávierka? " + TAJNE)
        self.outputs = [tao._j("odpoved", "Ahoj, uzávierka bude v piatok.")]
        d = self._draft()
        self.assertTrue(self._send(d["token_navrhu"])["ok"])
        self.assertEqual(self._priznaky(), [(tao.AUTO, str(rowid), f"kanal=email druh=odpoved text=bez_upravy navrh={d['token_navrhu']} hlas=0")])
        rowid2 = self._mail(12, "A ešte jedna otázka.")
        self.outputs = [tao._j("odpoved", "Druhá odpoveď.")]
        d2 = self._draft(actor="claude")
        self.assertTrue(self._send(d2["token_navrhu"], actor="claude", text="Text zmenený centrálou " + TAJNE)["ok"])
        self.assertEqual(self._priznaky()[-1], ("claude", str(rowid2), f"kanal=email druh=odpoved text=upravene navrh={d2['token_navrhu']} hlas=0"))
        self.assertEqual(len(self._priznaky()), 2); self.assertEqual(len(self.sent), 2)
        self.assertNotIn(TAJNE, json.dumps(_udalosti(vz.ODOSLANIE, self.conn), ensure_ascii=False))

    def test_telegram_a_spravy(self):
        r = messages_tg.send(self.conn, tao.U, tao.ZIAK, "Ahoj " + TAJNE, actor="ui"); self.conn.commit()
        self.assertEqual(self._priznaky()[-1], ("ui", f"outbox:{r['outbox_id']}", "kanal=tg druh=nezname text=vlastne navrh=- hlas=0"))   # odpoveď alebo nová správa sa z Telegramu presne nedá určiť
        r = messages_tg.send(self.conn, tao.U, tao.ZIAK, "Z návrhu", actor=tao.AUTO, priznak={"id": "n1", "text": "bez_upravy"}); self.conn.commit()
        self.assertEqual(self._priznaky()[-1], (tao.AUTO, f"outbox:{r['outbox_id']}", "kanal=tg druh=odpoved text=bez_upravy navrh=n1 hlas=0"))
        t = messages.create_thread(self.conn, tao.U, [tao.H]); self.conn.commit()
        tid = t["id"] if isinstance(t, dict) else t
        prva = messages.send(self.conn, tao.H, tid, "Otázka " + TAJNE); self.conn.commit()
        self.assertEqual(self._priznaky()[-1], ("ui", f"{tid}/{prva['id']}", "kanal=chat druh=nezname text=vlastne navrh=- hlas=0"))
        druha = messages.send(self.conn, tao.U, tid, "Odpoveď", reply_to=prva["id"]); self.conn.commit()
        self.assertEqual(self._priznaky()[-1], ("ui", f"{tid}/{druha['id']}", "kanal=chat druh=odpoved text=vlastne navrh=- hlas=0"))
        self.assertEqual(len(self._priznaky()), 4)                                                      # každá odoslaná správa = jedna udalosť
        self.assertNotIn(TAJNE, json.dumps(_udalosti(vz.ODOSLANIE, self.conn), ensure_ascii=False))


for _meno in dir(tao.TAutoOdpoved):                 # prevzatá je len príprava; testy automatickej odpovede bežia vo vlastnom súbore
    if _meno.startswith("test"):
        setattr(TOdoslanieKanaly, _meno, None)
del _meno


# ── E: migrácia a čistenie ───────────────────────────────────────────────────
class TMigraciaACistenie(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("vysledky_e")
        _cisty_stav(); self.addCleanup(_cisty_stav)

    def _tabulky(self, conn):
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','index')")}

    def test_prazdna_existujuca_a_opakovany_start(self):
        conn = helpers.init_db_isolated()                                                               # prázdna databáza
        try:
            self.assertTrue({"ai_dopyty", "idx_ai_dopyty_ts", "idx_ai_dopyty_user_ts"} <= self._tabulky(conn))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ai_dopyty").fetchone()[0], 0)
            # existujúca databáza spred zavedenia: tabuľka chýba, iné údaje sú
            conn.executescript("DROP INDEX idx_ai_dopyty_ts; DROP INDEX idx_ai_dopyty_user_ts; DROP TABLE ai_dopyty;")
            audit.log(conn, 1, "ui", "mark_read", "5", commit=True)
            pred = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("audit_log", "users", "modules", "settings")}
            schema_pred = {r[0]: r[1] for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE name NOT LIKE '%ai_dopyty%'")}
        finally:
            conn.close()
        conn = helpers.init_db_isolated()                                                               # štart služby nad existujúcou databázou
        try:
            self.assertIn("ai_dopyty", self._tabulky(conn))
            self.assertEqual(pred, {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in pred})
            self.assertEqual(schema_pred, {r[0]: r[1] for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE name NOT LIKE '%ai_dopyty%'")})
            teraz = int(time.time())
            conn.execute("INSERT INTO ai_dopyty(ts, ucel, trvanie_ms, vysledok) VALUES (?, 'triedenie', 5, 'ok')", (teraz,)); conn.commit()
            schema = [tuple(r) for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE name LIKE '%ai_dopyty%' ORDER BY name")]
        finally:
            conn.close()
        for _ in range(2):                                                                              # opakovaný štart nič nepokazí
            conn = helpers.init_db_isolated()
            try:
                db_schema_vysledky.ensure(conn)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM ai_dopyty").fetchone()[0], 1)
                self.assertEqual(schema, [tuple(r) for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE name LIKE '%ai_dopyty%' ORDER BY name")])
            finally:
                conn.close()

    def test_lehota_z_nastavenia(self):
        self.assertEqual(db.APP_DEFAULTS.get(va.KEY_DNI), "400"); self.assertEqual(va.dni(), 400)
        for hodnota, cakane in (("", 400), ("abc", 400), ("0", 400), ("-5", 400), ("5", 30), ("90", 90), (" 800 ", 800)):
            with mock.patch.dict(db.APP_DEFAULTS, {va.KEY_DNI: hodnota}):
                self.assertEqual(va.dni(), cakane, hodnota)

    def test_mazanie_starych_riadkov(self):
        conn = helpers.init_db_isolated()
        try:
            teraz = int(time.time())
            for dni_dozadu in (0, 399, 401, 800):
                conn.execute("INSERT INTO ai_dopyty(ts, ucel, trvanie_ms, vysledok, user_id) VALUES (?, 'triedenie', 5, 'ok', ?)", (teraz - dni_dozadu * 86400, dni_dozadu))
            conn.commit()
            self.assertEqual(va.vycisti(conn), 2); conn.commit()                                        # predvolených 400 dní
            self.assertEqual([r[0] for r in conn.execute("SELECT user_id FROM ai_dopyty ORDER BY id")], [0, 399])
            self.assertEqual(va.vycisti(conn), 0)
            self.assertEqual(va.vycisti(conn, lehota_dni=1), 1); conn.commit()                          # kratšia než najmenšia lehota sa neprijme (30 dní)
            self.assertEqual([r[0] for r in conn.execute("SELECT user_id FROM ai_dopyty ORDER BY id")], [0])
            # štart služby čistí
            conn.execute("INSERT INTO ai_dopyty(ts, ucel, trvanie_ms, vysledok, user_id) VALUES (?, 'pripad', 5, 'ok', 77)", (teraz - 500 * 86400,)); conn.commit()
            db_schema_vysledky.ensure(conn)
            self.assertEqual([r[0] for r in conn.execute("SELECT user_id FROM ai_dopyty ORDER BY id")], [0])
            # zápis čistí najviac raz za deň
            conn.execute("INSERT INTO ai_dopyty(ts, ucel, trvanie_ms, vysledok, user_id) VALUES (?, 'pripad', 5, 'ok', 78)", (teraz - 500 * 86400,)); conn.commit()
            va.koniec(va.zaciatok("skuska", 1, "m", "x"), vystup="y")
            self.assertEqual([r[0] for r in conn.execute("SELECT user_id FROM ai_dopyty ORDER BY id")], [0, 1])
            conn.execute("INSERT INTO ai_dopyty(ts, ucel, trvanie_ms, vysledok, user_id) VALUES (?, 'pripad', 5, 'ok', 79)", (teraz - 500 * 86400,)); conn.commit()
            va.koniec(va.zaciatok("skuska", 2, "m", "x"), vystup="y")
            self.assertEqual([r[0] for r in conn.execute("SELECT user_id FROM ai_dopyty ORDER BY id")], [0, 1, 79, 2])   # dnes sa už čistilo
            va._cistene = time.monotonic() - va.CISTENIE_KAZDYCH_S - 1                                   # o deň neskôr
            va.koniec(va.zaciatok("skuska", 3, "m", "x"), vystup="y")
            self.assertEqual([r[0] for r in conn.execute("SELECT user_id FROM ai_dopyty ORDER BY id")], [0, 1, 2, 3])
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
