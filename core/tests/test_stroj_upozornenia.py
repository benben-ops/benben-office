"""Hardvér a systém – okamžité upozornenie správcovi pri červenom stave (krok 9 plánu v2; src/modules/stroj_upozornenia.py, scripts/stroj_sken.py).
ŽIADNA správa v testoch neodíde: odoslanie je vždy nahradené záchytom, OFFICE_AI_NOTIFY je počas testu "0" (okrem jednej skúšky cesty
služby, kde je notify.send_telegram nahradené záchytom a spojenie von zakázané). Skeny sú vymyslené, všetko sa zapisuje do tests/_tmp.
P1 červený stav → jedna správa, tvar textu, pamäť v súbore           P2 druhý sken v ten istý deň → žiadna; ďalší deň znova
P3 štvrtá vec v ten istý deň → žiadna (limit 3)                      P4 oranžová → žiadna
P5 vypínač vypnutý / nenastavený / neplatný → žiadna + veta          P6 sken z tlačidla a iných zdrojov → žiadna
P7 zlyhanie odoslania nezhodí sken a neráta sa ako odoslané          P8 cesta služby: poistka, vypnuté upozornenia, OFFICE_AI_NOTIFY=0
P9 ranná správa: podklad (posledny.json) ostáva bajt po bajte       P10 obrazovky v node (plná aj mobil)     P11 čistota nových súborov"""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import unittest
import urllib.request
from unittest import mock

from tests import helpers
from tests.stroj_obrazovky_node import SKRIPT
from tests.test_stroj_stav import T0, sken
from src.modules import comm_firewall, notify, stroj_stav, stroj_upozornenia as U
from src.store import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEN = 86400


def citaj(*cesta):
    with open(os.path.join(*cesta), encoding="utf-8") as f:
        return f.read()


def cerveny(n=1):
    """Vymyslený sken s `n` červenými riadkami (1 = plný disk; ďalšie: pamäť, teplota, chýbajúci git, služba jadra)."""
    s = sken()
    s["ulozisko"]["body"][0].update(percent=96.0)
    if n >= 2:
        s["pamat"].update(dostupna_pct=2.0)
    if n >= 3:
        s["hardver"]["teplota_c"] = 99.0
    if n >= 4:
        s["programy"]["git"] = {"pritomny": False}
    if n >= 5:
        s["jednotky"]["sluzba"].update(aktivna="failed")
    return s


class TStrojUpozornenia(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "stroj_upozornenia")
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        self.dir = os.path.join(self.tmp, "skeny-stroja")
        self.local = {"stroj.priecinok": self.dir, "stroj.upozornenia": "1"}
        self.zachyt = []
        self.telegram = mock.Mock(return_value=True)
        self.zaplaty = [mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"}), mock.patch.object(notify, "send_telegram", self.telegram),
                        mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("test sa pokúsil o spojenie von"))]
        for z in self.zaplaty:
            z.start()

    def tearDown(self):
        for z in reversed(self.zaplaty):
            z.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def odosli(self, text):
        self.zachyt.append(text)
        return True

    def uloz(self, s, zdroj="casovac", local=None):
        return stroj_stav.uloz(s, stroj_stav.nastavenia(local or self.local), zdroj)

    def po(self, teraz=T0, zdroj="casovac", local=None, odosli=None):
        return U.po_skene(local or self.local, self.dir, zdroj, teraz=teraz, odosli=odosli or self.odosli)

    def pamat(self):
        return json.loads(citaj(self.dir, U.SUBOR))

    # ── P1, P2 ──
    def test_01_cerveny_stav_jedna_sprava_a_druhy_sken_ziadna(self):
        self.uloz(cerveny())
        self.assertEqual(self.po(), {"odoslane": 1, "dovod": ""})
        self.assertEqual(len(self.zachyt), 1)
        text = self.zachyt[0]
        self.assertTrue(text.startswith("🔴 Hardvér a systém: Disk: koreň systému, priečinok inštalácie (obsadené 96,0 % · voľné 50,0 GB z 100,0 GB) – Miesto je takmer vyčerpané"), text)
        self.assertIn(". Čo spraviť: Uvoľni miesto na disku (koreň systému, priečinok inštalácie).", text)
        self.assertIn("\nPríkaz: du -xh --max-depth=1 / 2>/dev/null | sort -h | tail -n 15", text)
        self.assertIn("nič nemaže", text)
        p = self.pamat()
        self.assertEqual((len(p["odoslane"]), p["odoslane"][0]["vec"], p["posledne"]["text"], p["pokus"]["ok"]), (1, "Úložisko|Disk: koreň systému, priečinok inštalácie", text, True))
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dir, U.SUBOR)).st_mode), 0o600)
        self.assertIn("upozornenia cervene=1 odoslane=1", citaj(self.dir, "sken.log"))
        # druhý sken v ten istý deň (aj v novom procese – pamäť je súbor): žiadna správa
        self.uloz(cerveny())
        self.assertEqual(self.po(T0 + 3600), {"odoslane": 0, "dovod": "tá istá vec už dnes odišla"})
        self.assertEqual(len(self.zachyt), 1)
        # ďalší deň tá istá vec znova raz; pamäť drží len dnešný deň
        self.assertEqual(self.po(T0 + DEN)["odoslane"], 1)
        self.assertEqual((len(self.zachyt), len(self.pamat()["odoslane"])), (2, 1))
        # obrazovka: zapnuté + posledné odoslané kedy a čo
        st = stroj_stav.prehlad(self.local, T0 + DEN)["upozornenia"]
        self.assertEqual(st["rezim"], "zapnute"); self.assertIn("zapnuté", st["veta"]); self.assertIn("najviac 1× denne, spolu najviac 3 denne", st["veta"])
        self.assertIn("Posledné odoslané upozornenie: ", st["posledne"]); self.assertIn("🔴 Hardvér a systém: Disk: koreň systému", st["posledne"]); self.assertIsNone(st["pokus"])

    # ── P3 ──
    def test_02_limit_tri_spravy_denne_a_vlastne_limity(self):
        self.uloz(cerveny(5))
        self.assertEqual(self.po(), {"odoslane": 3, "dovod": "dnešný limit správ je vyčerpaný (3)"})
        self.assertEqual([t.split(" – ")[0].split(" (")[0] for t in self.zachyt],
                         ["🔴 Hardvér a systém: Teplota", "🔴 Hardvér a systém: Disk: koreň systému, priečinok inštalácie", "🔴 Hardvér a systém: Dostupná pamäť"])
        self.assertEqual(self.po(T0 + 7200)["odoslane"], 0)                                   # štvrtá vec v ten istý deň → žiadna
        self.assertEqual(len(self.zachyt), 3)
        self.assertEqual(self.po(T0 + DEN)["odoslane"], 3)                                    # nový deň, nový limit
        # limity sú pevné predvolené, prepísateľné nastavením
        self.assertEqual(U.nastavenie({})["limity"], {"ta_ista_vec_denne": 1, "spolu_denne": 3})
        vlastne = dict(self.local, **{"stroj.upozornenia_limity": {"spolu_denne": 1, "ta_ista_vec_denne": 2, "_popis": "x"}})
        self.zachyt.clear(); os.unlink(os.path.join(self.dir, U.SUBOR))
        self.assertEqual(self.po(local=vlastne)["odoslane"], 1)
        self.assertEqual(self.po(T0 + 60, local=vlastne), {"odoslane": 0, "dovod": "dnešný limit správ je vyčerpaný (1)"})
        self.assertIn("limity zmenené nastavením inštalácie", U.stav(vlastne, self.dir)["veta"])
        for zle in ({"spolu_denne": 0}, {"spolu_denne": True}, {"spolu_denne": "3"}, {"nieco": 2}, [3]):
            n = U.nastavenie({"stroj.upozornenia": "1", "stroj.upozornenia_limity": zle})
            self.assertEqual((n["limity"], len(n["chyby"])), (U.LIMITY, 1), zle)
            self.assertEqual(len(stroj_stav.nastavenia(dict(self.local, **{"stroj.upozornenia_limity": zle}))["chyby"]), 1)   # viditeľná chyba na obrazovke

    # ── P4 ──
    def test_03_oranzova_sa_neposiela(self):
        s = sken(); s["system"]["zotrvanie"] = False; s["ulozisko"]["body"][0].update(percent=90.0)
        self.assertEqual(self.uloz(s)["stav"], "pozor")
        self.assertEqual(self.po(), {"odoslane": 0, "dovod": "žiadny červený riadok"})
        self.uloz(sken())
        self.assertEqual(self.po()["odoslane"], 0)
        self.assertEqual(self.zachyt, []); self.assertFalse(os.path.exists(os.path.join(self.dir, U.SUBOR)))

    # ── P5 ──
    def test_04_vypinac_vypnuty_nenastaveny_neplatny(self):
        self.uloz(cerveny())
        for hodnota, rezim, text in (("0", "vypnute", "vypnuté nastavením inštalácie"), (None, "nenastavene", "upozornenia nie sú nastavené"), (1, "neplatne", "neplatnú hodnotu"),
                                     ("ano", "neplatne", "neplatnú hodnotu"), (True, "neplatne", "neplatnú hodnotu"), ("", "neplatne", "neplatnú hodnotu")):
            local = {"stroj.priecinok": self.dir}
            if hodnota is not None:
                local["stroj.upozornenia"] = hodnota
            self.assertEqual(self.po(local=local)["odoslane"], 0, hodnota)
            st = stroj_stav.prehlad(local, T0)["upozornenia"]
            self.assertEqual(st["rezim"], rezim, hodnota); self.assertIn(text, st["veta"]); self.assertIn("nepríde žiadna správa" if rezim != "neplatne" else "neposielajú", st["veta"])
            self.assertIsNone(st["posledne"])
            self.assertEqual(len(stroj_stav.nastavenia(local)["chyby"]), 1 if rezim == "neplatne" else 0, hodnota)   # chýbajúci kľúč nie je chyba, neplatný áno
        self.assertEqual(self.zachyt, []); self.assertFalse(os.path.exists(os.path.join(self.dir, U.SUBOR)))
        self.assertIn('"stroj.upozornenia": "1"', stroj_stav.prehlad({"stroj.priecinok": self.dir}, T0)["upozornenia"]["veta"])   # ako zapnúť
        self.assertEqual(stroj_stav.prehlad({}, T0)["upozornenia"]["rezim"], "nenastavene")                                        # aj bez nastaveného skenu
        self.assertEqual(self.po()["odoslane"], 1)                                                                                 # zapnuté → ide

    # ── P6 ──
    def skript(self):
        spec = importlib.util.spec_from_file_location("stroj_sken_skript_upoz", os.path.join(ROOT, "scripts", "stroj_sken.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def beh(self, argv, zber, base, odosli="zachyt"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kod = self.skript().main(argv, zber=zber, base=base, env={}, system="Linux", odosli=self.odosli if odosli == "zachyt" else odosli)
        return kod, out.getvalue()

    def instalacia(self, **navyse):
        base = os.path.join(self.tmp, "inst")
        os.makedirs(os.path.join(base, "config"), exist_ok=True)
        with open(os.path.join(base, "config", "local-defaults.json"), "w", encoding="utf-8") as f:
            json.dump(dict({"stroj.priecinok": self.dir}, **navyse), f)
        return base

    def test_05_len_sken_z_casovaca(self):
        base = self.instalacia(**{"stroj.upozornenia": "1"})
        for zdroj in ("tlacidlo", "hlasenia", "aktualizacia", "instalator", "rucne"):
            kod, _out = self.beh(["--zdroj", zdroj], lambda cfg: cerveny(), base)
            self.assertEqual(kod, 0, zdroj)
            self.assertEqual(self.po(zdroj=zdroj)["odoslane"], 0, zdroj)
            self.assertEqual(self.po(zdroj="casovac")["dovod"], "posledný sken nie je čitateľný sken z denného časovača", zdroj)   # uložený sken nie je z časovača
        self.assertEqual(self.zachyt, []); self.assertFalse(os.path.exists(os.path.join(self.dir, U.SUBOR)))
        kod, out = self.beh(["--zdroj", "casovac"], lambda cfg: cerveny(), base)
        self.assertEqual(kod, 0); self.assertEqual(len(self.zachyt), 1); self.assertIn("Upozornenia správcovi: odoslané 1.", out); self.assertIn("stav: treba zasiahnuť", out)
        kod, out = self.beh(["--zdroj", "casovac", "--ticho"], lambda cfg: cerveny(), base)                                       # druhý beh v ten istý deň
        self.assertEqual((kod, out, len(self.zachyt)), (0, "", 1))
        # bez vypínača v nastaveniach inštalácie sa z časovača neposiela
        os.unlink(os.path.join(self.dir, U.SUBOR))
        self.assertEqual(self.beh(["--zdroj", "casovac"], lambda cfg: cerveny(), self.instalacia())[0], 0)
        self.assertEqual(len(self.zachyt), 1)
        # skúšobný priečinok bez náhrady odoslania: cesta služby sa vôbec nevolá
        with mock.patch.object(U, "odosli_sluzbou") as sluzba:
            self.assertEqual(self.beh(["--zdroj", "casovac"], lambda cfg: cerveny(), self.instalacia(**{"stroj.upozornenia": "1"}), odosli=None)[0], 0)
        sluzba.assert_not_called(); self.telegram.assert_not_called()

    # ── P7 ──
    def test_06_zlyhanie_odoslania_nezhodi_sken(self):
        base = self.instalacia(**{"stroj.upozornenia": "1"})

        def padne(text):
            raise RuntimeError("porucha siete")
        kod, out = self.beh(["--zdroj", "casovac"], lambda cfg: cerveny(2), base, odosli=padne)
        self.assertEqual(kod, 0); self.assertIn("Sken zapísaný", out); self.assertNotIn("Upozornenia správcovi", out)
        self.assertEqual(json.loads(citaj(self.dir, "posledny.json"))["vyhodnotenie"]["stav"], "zle")                               # sken ostáva platný
        p = self.pamat()
        self.assertEqual((p["odoslane"], p["posledne"], p["pokus"]["ok"], p["pokus"]["dovod"]), ([], None, False, "odoslanie zlyhalo (RuntimeError)"))
        self.assertIn("sa nepodaril: odoslanie zlyhalo (RuntimeError).", stroj_stav.prehlad(self.local)["upozornenia"]["pokus"])
        pokusy = []
        self.assertEqual(self.po(odosli=lambda t: pokusy.append(t) or (False, "upozornenia služby sú vypnuté")), {"odoslane": 0, "dovod": "upozornenia služby sú vypnuté"})
        self.assertEqual(len(pokusy), 1)                                                                                            # po neúspechu sa ďalšie veci neskúšajú
        self.assertEqual(self.po(odosli=lambda t: False)["dovod"], "správu sa nepodarilo odoslať")
        self.assertEqual(self.po()["odoslane"], 2)                                                                                  # neúspech sa neráta – ďalší sken pošle
        self.assertIsNone(stroj_stav.prehlad(self.local)["upozornenia"]["pokus"])
        # ani poškodená pamäť či chyba vnútri modulu nevyhodí výnimku
        with open(os.path.join(self.dir, U.SUBOR), "w", encoding="utf-8") as f:
            f.write("{nie je json")
        self.assertEqual(self.po(T0 + 5 * DEN)["odoslane"], 2)
        with mock.patch.object(U, "veci", side_effect=ValueError("x")):
            self.assertEqual(self.po(T0 + 9 * DEN), {"odoslane": 0, "dovod": "upozornenia zlyhali (ValueError: x)"})
        self.assertEqual(U.stav(self.local, os.path.join(self.tmp, "nie-je"))["posledne"], "Zatiaľ neodišlo žiadne upozornenie.")
        self.telegram.assert_not_called()

    # ── P8 ──
    def test_07_cesta_sluzby_poistka_a_vypinace(self):
        self.uloz(cerveny())
        self.assertEqual(U.odosli_sluzbou("x"), (False, "odosielanie správ je vypnuté (OFFICE_AI_NOTIFY=0)"))                       # prostredie testov
        self.assertEqual(U.po_skene(self.local, self.dir, "casovac", teraz=T0)["dovod"], "odosielanie správ je vypnuté (OFFICE_AI_NOTIFY=0)")
        self.telegram.assert_not_called()
        helpers.redirect_audit_log()
        helpers.tmp_db("stroj_upozornenia")
        conn = helpers.init_db_isolated()
        try:
            conn.execute("UPDATE users SET role='admin' WHERE id=1")
            db.set_settings(conn, {"notify.enabled": "0", "notify.telegram_chat_id": "424242"}, 1)
            conn.commit()
            with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "1"}), mock.patch.object(notify, "_token", return_value=None):   # odoslanie ostáva nahradené záchytom
                self.assertEqual(U.odosli_sluzbou("x"), (False, "upozornenia služby sú vypnuté (nastavenie notify.enabled)"))
                db.set_settings(conn, {"notify.enabled": "1"}, 1); conn.commit()
                with mock.patch.object(comm_firewall, "posud_system", return_value={"allowed": False, "reason": "skúška"}):
                    self.assertEqual(U.odosli_sluzbou("x"), (False, "poistka komunikácie správu zamietla (skúška)"))
                self.telegram.assert_not_called()
                self.assertEqual(U.po_skene(self.local, self.dir, "casovac", teraz=T0), {"odoslane": 1, "dovod": ""})               # cez poistku a upozornenia služby
                self.assertEqual(self.telegram.call_count, 1)
                a = self.telegram.call_args
                self.assertTrue(a.args[0].startswith("🔴 Hardvér a systém: Disk: ")); self.assertEqual(a.args[1], 1); self.assertEqual(a.kwargs, {})   # správca, jeho chat, čistý text
                r = conn.execute("SELECT actor, target, ok, detail FROM audit_log WHERE action='comm_system' ORDER BY id DESC LIMIT 1").fetchone()
                self.assertEqual((r["actor"], r["target"], r["ok"]), ("stroj", "…4242", 1))
                self.assertIn("akcia=stroj_upozornenie kanal=tg", r["detail"]); self.assertIn("vysledok=povolene", r["detail"]); self.assertIn("chat správcu", r["detail"])
                self.telegram.return_value = False                                                                                  # Telegram správu neprijal
                self.assertEqual(U.odosli_sluzbou("x")[0], False)
                with mock.patch.object(db, "db_path", return_value=os.path.join(self.tmp, "nie-je.db")):
                    self.assertEqual(U.odosli_sluzbou("x"), (False, "databáza služby neexistuje"))
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "nie-je.db")))
        finally:
            conn.close()

    # ── P9 ──
    def test_08_ranna_sprava_sa_nemeni(self):
        self.uloz(cerveny(3))
        pred = citaj(self.dir, "posledny.json")
        den = citaj(self.dir, "skeny", os.listdir(os.path.join(self.dir, "skeny"))[0])
        pred_subory = set(os.listdir(self.dir))
        self.assertEqual(self.po()["odoslane"], 3)
        self.assertEqual(citaj(self.dir, "posledny.json"), pred)                         # podklad ranných sekcií (Zálohy, Stav počítača) ostáva bajt po bajte
        self.assertEqual(citaj(self.dir, "skeny", os.listdir(os.path.join(self.dir, "skeny"))[0]), den)
        self.assertEqual(sorted(set(os.listdir(self.dir)) - pred_subory), [U.SUBOR])    # pribudol jediný súbor – pamäť odoslaných
        for rel in ("src/modules/reports.py", "src/modules/reports_local.py", "src/modules/hlasenia_sken.py", "src/modules/denne_kontroly.py"):
            if not os.path.isfile(os.path.join(ROOT, rel)):   # súkromný súbor kontrol inštalácie v kópii produktu nie je
                continue
            self.assertNotIn("stroj_upozorn", citaj(ROOT, rel), rel)                     # ranná správa o module upozornení nevie
        self.assertNotIn("reports", citaj(ROOT, "src", "modules", "stroj_upozornenia.py"))   # a modul upozornení nesiaha na rannú správu

    # ── P10 ──
    @unittest.skipUnless(shutil.which("node"), "node nie je nainštalovaný")
    def test_09_obrazovky_plna_aj_mobil(self):
        self.uloz(cerveny())
        self.po()
        zapnute = stroj_stav.prehlad(self.local, T0 + 600)
        self.po(T0 + DEN, odosli=lambda t: (False, "skúšobný <b>dôvod</b>"))
        s_pokusom = stroj_stav.prehlad(self.local, T0 + 600)
        nenastavene = stroj_stav.prehlad({"stroj.priecinok": self.dir}, T0 + 600)
        vypnute = stroj_stav.prehlad(dict(self.local, **{"stroj.upozornenia": "0"}), T0 + 600)
        vstup = {"nenastavene": nenastavene, "bez_skenu": vypnute, "plny": zapnute, "po_skene": s_pokusom, "chyba": {"ok": False, "error": "forbidden"}, "odmietnute": {"ok": False, "error": "x"}}
        p = subprocess.run([shutil.which("node"), "-e", SKRIPT], input=json.dumps(vstup), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout.strip().splitlines()[-1])
        h, m = o["html"], o["mobil"]
        for text in ("🔔 Upozornenia pri červenom stave: zapnuté", "Posledné odoslané upozornenie: ", "🔴 Hardvér a systém: Disk: koreň systému"):
            self.assertIn(text, h["plny"], text); self.assertIn(text, m["plny"], text)
        self.assertNotIn("sa nepodaril", h["plny"])
        self.assertEqual(h["plny"].count("🔔"), 1)
        self.assertIn("🔔 Upozornenia pri červenom stave: upozornenia nie sú nastavené", h["nenastavene"]); self.assertIn("&quot;stroj.upozornenia&quot;: &quot;1&quot;", h["nenastavene"])
        self.assertIn("Upozornenia pri červenom stave: upozornenia nie sú nastavené", m["nenastavene"])
        self.assertIn("🔔 Upozornenia pri červenom stave: vypnuté nastavením inštalácie", h["bez_skenu"]); self.assertIn("vypnuté nastavením inštalácie", m["bez_skenu"])
        self.assertIn("⚠️ Posledný pokus", o["plna"]["po_skene"]); self.assertIn("skúšobný &lt;b&gt;dôvod&lt;/b&gt;", o["plna"]["po_skene"]); self.assertNotIn("<b>dôvod</b>", o["plna"]["po_skene"])
        self.assertIn("⚠️ Posledný pokus", m["po_skene"])
        # staršia odpoveď služby bez údajov o upozorneniach: riadok sa neukáže a obrazovka nespadne
        self.assertNotIn("🔔", h["chyba"]); self.assertNotIn("🔔", h["nic"])

    # ── P11 ──
    def test_10_cistota_novych_suborov(self):
        for rel in ("src/modules/stroj_upozornenia.py", "tests/test_stroj_upozornenia.py", "scripts/stroj_sken.py"):
            text = citaj(ROOT, rel)
            self.assertIsNone(re.search(r"(?<!\d)\d{9,13}(?!\d)", text), rel)
            self.assertNotIn("/" + "home/", text, rel)
            self.assertIsNone(re.search(r"shell\s*=\s*True|os\.system|popen", text, re.I) if not rel.startswith("tests/") else None, rel)
        self.assertLessEqual(len(citaj(ROOT, "src", "modules", "stroj_upozornenia.py").splitlines()), 250)
        self.assertLessEqual(len(citaj(ROOT, "src", "modules", "stroj_stav.py").splitlines()), 800)
        text = citaj(ROOT, "src", "modules", "stroj_upozornenia.py")
        self.assertNotIn('.get(KLUC, "1")', text); self.assertNotIn(".get(KLUC, '1')", text)   # žiadna tichá predvolená hodnota vypínača
        self.assertEqual(U.nastavenie({})["rezim"], "nenastavene")


if __name__ == "__main__":
    unittest.main()
