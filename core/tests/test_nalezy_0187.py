"""Nálezy opakovanej skúšky 0.18.7 v kontajneri (25. 11. 2026) opravené pre verziu 0.18.8.

  R3  register Automatizácie: názov zabudovanej rutiny (záloha databázy, čistenie schránok, sken stroja) v jazyku prihláseného,
      keď je uložený predvolený názov inštalátora (v ktoromkoľvek jazyku) alebo kľúč; vlastný názov správcu sa nemení
  R4  ostatné riadky pri štarte služby (komunikácia, relácie, skúšobný režim, Telegram poll, kanál osobného bota) v jazyku inštalácie
  R5  výsledok skenu stroja a analýzy aktualizácií v registri (riadok sken.log „zdroj=… stav=…“) vetou v jazyku prihláseného
  G   docstring case_auto bez osobného mena a adresy
R8 (popisy čítacích akcií claude_case.py actions) stráži tests/test_nalezy_cistej_en_0186.py (test_s1). Bez siete, dočasná databáza."""
import ast
import contextlib
import io
import os
import re
import unittest
from unittest import mock

from tests import helpers
from src import i18n
from src.store import db
from src.modules import automatizacia as A, automatizacia_logy as L
from src.mods.automatizacia import manifest as man

ROOT = helpers.BASE_DIR
DIA = re.compile(r"[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ]")
SKEN = "2026-11-25 08:05:01 zdroj=instalator stav=pozor trvanie=3.2s prikazov=41 nezistene=2 profil=vytvoreny zmazane=0"
ANALYZA = "2026-11-25 08:09:00 analyza aktualizacii verdikt=restart caka=35 bezpecnostne=3 restart=2 kancelaria=1 pozor=0 ostatne=29 nasucho=ano ai=ano trvanie=12.4s"
# HARDCODED: kľúče rutín, ktoré naozaj zapisuje inštalátor produktu – install/55-timers.sh (slovník `want` a cyklus premenovania
# „for i, k in enumerate((…))“); nález N1 opakovanej skúšky 0.18.11: test mal kľúč zálohy „zaloha-db“, inštalátor píše „zaloha-databazy“.
KLUCE_INSTALATORA = ("zaloha-databazy", "cistenie-schranok", "sken-stroja")
ZALOHA = "2026-11-25 03:15:02,114 INFO hotovo: záloha=emailtasks-20261125-0315.db, zmazané=0, ponechané=14, retencia=14 d"


class R5Vysledok(unittest.TestCase):
    def tearDown(self):
        i18n.nastav_jazyk(None)

    def test_sken_a_analyza_v_jazyku_citatela(self):
        with i18n.v_jazyku("en"):
            s, a, z = L.vysledok_pre_citatela(SKEN), L.vysledok_pre_citatela(ANALYZA), L.vysledok_pre_citatela(ZALOHA)
        self.assertEqual(s, "2026-11-25 08:05:01 machine scan: started by installer, status needs checking, duration 3.2 s, commands 41, "
                            "data not found 2, profile created, old files deleted 0")
        self.assertEqual(a, "2026-11-25 08:09:00 update analysis: verdict %s, packages waiting 35, with AI summary, duration 12.4 s"
                         % i18n._preloz("en", "Naplánuj si reštart"))
        self.assertTrue(z.startswith("2026-11-25 03:15:02,114 INFO ")); self.assertIn("14", z)
        for t in (s, a, z):
            self.assertFalse(DIA.search(t), t); self.assertNotIn("[", t); self.assertNotIn("zdroj=", t)

    def test_slovensky_citatel_a_nezname_riadky_bez_zmeny(self):
        with i18n.v_jazyku("sk"):
            for r in (SKEN, ANALYZA, ZALOHA):
                self.assertIs(L.vysledok_pre_citatela(r), r)
        with i18n.v_jazyku("en"):
            for r in (None, "", "2026-11-25 08:00:00 certifikat overeny=1", "zdroj=x", SKEN.replace("stav=pozor", "stav=novy")[:-1] + "x"):
                self.assertEqual(L.vysledok_pre_citatela(r), r)
            self.assertIn("status novy", L.vysledok_pre_citatela(SKEN.replace("stav=pozor", "stav=novy")))   # neznáma hodnota ostáva kódom
            self.assertEqual(L.vysledok_pre_citatela("Database backup done"), "Database backup done")          # už anglický (anglická inštalácia)


class R3NazvyAR5Register(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("nalezy_0187")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.addCleanup(i18n.nastav_jazyk, None)
        zaloha, cistenie, sken = KLUCE_INSTALATORA
        for key, nazov in ((zaloha, "Záloha databázy"), (cistenie, "Mailbox cleaning"), (sken, "sken-stroja"),
                           ("zaloha-db", "Database backup"), ("vlastna", "Moja rutina")):   # zaloha-db = starší kľúč (staršia inštalácia)
            A._ensure_key(self.conn, key, nazov, "cron", adapter="logy")      # tak ako adapter_logy (názov z nastavení inštalácie)
        A._ensure_key(self.conn, "zaloha-db-2", "Nočná záloha", "cron", adapter="logy")   # iný kľúč: názov je údaj
        A.beh_jednorazovo(self.conn, "sken-stroja", "warn", vysledok=SKEN, trigger_ref="t1")
        self.conn.commit()

    def nazvy(self, kod):
        with i18n.v_jazyku(kod):
            return {p["key"]: p["nazov"] for p in A.prehlad(self.conn)["polozky"]}

    def test_nazvy_zabudovanych_rutin_v_jazyku_prihlaseneho(self):
        en, sk = self.nazvy("en"), self.nazvy("sk")
        kluce = KLUCE_INSTALATORA + ("zaloha-db",)
        self.assertEqual([en[k] for k in kluce], ["Database backup", "Mailbox cleaning", "Machine scan", "Database backup"])
        self.assertEqual([sk[k] for k in kluce], ["Záloha databázy", "Čistenie schránok", "Sken stroja", "Záloha databázy"])
        self.assertEqual((en["vlastna"], sk["vlastna"], en["zaloha-db-2"]), ("Moja rutina", "Moja rutina", "Nočná záloha"))   # vlastné názvy ostávajú
        self.assertEqual((L.nazov("zaloha-databazy", "Moja záloha"), L.nazov("zaloha-db", "Moja záloha")), ("Moja záloha", "Moja záloha"))
        with i18n.v_jazyku("en"):
            self.assertEqual(A.tok(self.conn, "sken-stroja")["nazov"], "Machine scan")
            zoznam = {p["key"]: p["nazov"] for p in man.handle("zoznam", {}, {"conn": self.conn, "user_id": 1})["polozky"]}
        self.assertEqual((zoznam["zaloha-databazy"], zoznam["zaloha-db"]), ("Database backup", "Database backup"))
        self.assertEqual(A.get_automation(self.conn, "zaloha-databazy")["nazov"], "Záloha databázy")             # uložené sa nemení

    def test_n1_kluce_modulu_su_kluce_instalatora(self):
        """Nález N1 opakovanej skúšky 0.18.11: modul pozná presne kľúče, ktoré zapisuje inštalátor, a starší kľúč zálohy."""
        self.assertEqual(set(L.NAZVY_RUTIN), set(KLUCE_INSTALATORA) | {"zaloha-db"})
        self.assertEqual(set(L.NAZVY_INSTALATORA), set(L.NAZVY_RUTIN))

    def test_vysledok_skenu_v_registri(self):
        with i18n.v_jazyku("en"):
            p = {x["key"]: x for x in A.prehlad(self.conn)["polozky"]}["sken-stroja"]["posledny"]["vysledok"]
            h = A.historia(self.conn, "sken-stroja")[0]["vysledok"]
            t = A.tok(self.conn, "sken-stroja")["posledny"]["vysledok"]
        self.assertTrue(p == h == t and p.startswith("2026-11-25 08:05:01 machine scan: started by installer"), p)
        with i18n.v_jazyku("sk"):
            self.assertEqual(A.historia(self.conn, "sken-stroja")[0]["vysledok"], SKEN)
        self.assertEqual(self.conn.execute("SELECT vysledok FROM automation_runs WHERE key='sken-stroja'").fetchone()[0], SKEN)


class R4StartoveRiadky(unittest.TestCase):
    def test_riadky_v_jazyku_instalacie(self):
        from src.api import app
        from src.modules import telegram_in, tg_kanal
        R = app.STARTOVE_RIADKY
        with mock.patch.dict(db.APP_DEFAULTS, {"ui.language": "en"}):
            en = [i18n.Txi(R["migracia_preskocena"], pocet=3), i18n.Txi(R["relacie"], pocet=0), i18n.Txi(R["skusobny"]), i18n.Txi(R["log_rotovany"]),
                  i18n.Txi(R["migracia"], vysledok="ok"), i18n.Txi(telegram_in.RIADKY["vypnuty"], dovod="notify.poll_enabled ≠ 1"),
                  i18n.Txi(telegram_in.RIADKY["vypnuty_koniec"], dovod="x"), i18n.Txi(telegram_in.RIADKY["zapnuty"]),
                  i18n.Txi(tg_kanal.RIADKY["zapnuty"]), i18n.Txi(tg_kanal.RIADKY["vypnuty"], dovod=tg_kanal.VYPNUTY)]
            self.assertEqual(en[0], "▸ communication: migration skipped (people: 3)")
            self.assertEqual(en[5], "▸ Telegram poll off: notify.poll_enabled ≠ 1")
            self.assertEqual(en[9], "▸ Telegram channel of the personal bot off: tg_kanal.enabled ≠ 1")
            for t in en:
                self.assertFalse(DIA.search(t), t); self.assertNotIn("[", t)
            von = io.StringIO()
            with mock.patch.object(telegram_in, "poll_config", lambda conn: (False, "notify.poll_enabled ≠ 1", None)), \
                    mock.patch.object(telegram_in.db, "get_conn", lambda: mock.Mock()), contextlib.redirect_stdout(von):
                self.assertIsNone(telegram_in.start_from_settings())
            self.assertEqual(von.getvalue(), "▸ Telegram poll off: notify.poll_enabled ≠ 1\n")
        self.assertEqual(i18n.Txi(R["migracia_preskocena"], pocet=3), "▸ komunikácia: migrácia preskočená (osoby: 3)")   # slovensky ako predtým
        self.assertEqual(i18n.Txi(tg_kanal.RIADKY["vypnuty"], dovod=tg_kanal.VYPNUTY), "▸ Telegram kanál osobného bota vypnutý: tg_kanal.enabled ≠ 1")

    def test_ziadny_slovensky_text_v_print_pri_starte(self):
        for subor, funkcie in (("src/api/app.py", ("main",)), ("src/modules/telegram_in.py", ("start_from_settings", "_loop")),
                               ("src/modules/tg_kanal.py", ("start_from_settings",))):
            with open(os.path.join(ROOT, subor), encoding="utf-8") as f:
                strom = ast.parse(f.read())
            for fn in (n for n in strom.body if isinstance(n, ast.FunctionDef) and n.name in funkcie):
                for volanie in (n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print"):
                    texty = [c.value for a in volanie.args for c in ast.walk(a) if isinstance(c, ast.Constant) and isinstance(c.value, str)]
                    self.assertEqual([t for t in texty if DIA.search(t)], [], "%s:%d" % (subor, volanie.lineno))


class GDocstring(unittest.TestCase):
    def test_case_auto_bez_mena_a_adresy(self):
        from src.modules import case_auto
        doc = case_auto.__doc__
        self.assertNotRegex(doc, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}")
        self.assertNotIn("Bohuslav", doc); self.assertNotIn("cabrova", doc.lower())
        self.assertIn("limit 40 automatických odpovedí za deň", doc)


if __name__ == "__main__":
    unittest.main()
