"""Hardvér a systém – denné overenie novších verzií cez internet (krok 11 plánu v2; src/modules/stroj_verzie.py, scripts/stroj_sken.py).
ŽIADNE spojenie von v testoch nevznikne: spojenie je vždy nahradené záchytom (parameter `stiahni`), a navyše sú počas každého testu
nahradené urllib.request.urlopen aj socket.socket.connect počítadlom – test na konci overí, že k sieti nesiahlo nič. Žiadna správa
neodíde (OFFICE_AI_NOTIFY je "0"). Skeny sú vymyslené, všetko sa zapisuje do tests/_tmp.
V1 bez internetu: sken prejde, veta „novšia verzia sa neoveruje“      V2 vypínač vypnutý / nenastavený / neplatný: žiadne spojenie von
V3 novšia verzia → riadok + úkon s príkazom; rovnaká → bez úkonu      V4 výsledok starší než 3 dni → neoveruje sa
V5 táto inštalácia je zdroj / kópia produktu bez určeného zdroja      V6 zlyhanie overenia nezhodí sken (výnimka, tvar, limit času)
V7 tlačidlo a iné zdroje skenu overenie nespúšťajú                    V8 požiadavka: len adresa a limit, žiadne údaje o inštalácii
V9 obrazovky v node (plná aj mobil)                                   V10 čistota nových súborov"""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from tests import helpers
from tests.stroj_obrazovky_node import SKRIPT
from tests.test_stroj_stav import T0, riadok, sken
from src.modules import stroj_stav, stroj_ukony, stroj_verzie as V

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEN = 86400
CLAUDE, BUN = V.ZDROJE["claude"]["adresa"], V.ZDROJE["bun"]["adresa"]


def citaj(*cesta):
    with open(os.path.join(*cesta), encoding="utf-8") as f:
        return f.read()


def stroj(claude="2.1.300", bun="1.2.0", koren=None):
    """Vymyslený sken: Claude a bun s danou verziou (None pri bun = nie je nainštalovaný), inštalácia s centrálou."""
    s = sken()
    s["programy"]["claude"]["verzia"] = claude
    s["programy"]["bun"] = {"pritomny": True, "cesta": "/usr/bin/bun", "verzia": bun} if bun else {"pritomny": False}
    s["instalacia"] = {"priecinok": "/srv/produkt/core" if koren else "/srv/zdroj", "koren_produktu": koren, "centrala": True}
    return s


def odpovede(claude="2.1.305", bun="1.2.0"):
    return {CLAUDE: json.dumps({"name": "x", "version": claude}).encode(), BUN: json.dumps({"tag_name": "bun-v" + bun, "name": "x"}).encode()}


class TStrojVerzie(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "stroj_verzie")
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        self.dir = os.path.join(self.tmp, "skeny-stroja")
        self.local = {"stroj.priecinok": self.dir, V.KLUC: "1"}
        self.volania = []
        self.urlopen, self.connect = mock.Mock(side_effect=AssertionError("test sa pokúsil o spojenie von")), mock.Mock(side_effect=AssertionError("test sa pokúsil o spojenie von"))
        self.zaplaty = [mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"}), mock.patch.object(urllib.request, "urlopen", self.urlopen),
                        mock.patch.object(socket.socket, "connect", self.connect)]
        for z in self.zaplaty:
            z.start()

    def tearDown(self):
        self.connect.assert_not_called()                 # skutočné spojenie von nevzniklo v žiadnom teste
        for z in reversed(self.zaplaty):
            z.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def zachyt(self, odp=None, chyba=None):
        def stiahni(adresa, limit):
            self.volania.append((adresa, limit))
            if chyba:
                raise chyba
            return (odp or odpovede())[adresa]
        return stiahni

    def uloz(self, s, zdroj="casovac", local=None):
        return stroj_stav.uloz(s, stroj_stav.nastavenia(local or self.local), zdroj)

    def over(self, teraz=T0, zdroj="casovac", local=None, **k):
        return V.over(local or self.local, self.dir, zdroj, teraz=teraz, stiahni=self.zachyt(**k))

    def prehlad(self, teraz=T0 + 600, local=None):
        return stroj_stav.prehlad(local or self.local, teraz)

    def vysledok(self):
        return json.loads(citaj(self.dir, V.SUBOR))

    def skript(self):
        spec = importlib.util.spec_from_file_location("stroj_sken_skript_verzie", os.path.join(ROOT, "scripts", "stroj_sken.py"))
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def beh(self, argv, s, base, stiahni, env=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kod = self.skript().main(argv, zber=lambda cfg: s, base=base, env=env or {}, system="Linux", odosli=lambda t: True, stiahni=stiahni)
        return kod, out.getvalue()

    def instalacia(self, **navyse):
        base = os.path.join(self.tmp, "inst")
        os.makedirs(os.path.join(base, "config"), exist_ok=True)
        with open(os.path.join(base, "config", "local-defaults.json"), "w", encoding="utf-8") as f:
            json.dump(dict({"stroj.priecinok": self.dir}, **navyse), f)
        return base

    # ── V1 ──
    def test_01_bez_internetu_sken_prejde_a_veta_neoveruje(self):
        base = self.instalacia(**{V.KLUC: "1"})
        kod, out = self.beh(["--zdroj", "casovac"], stroj(), base, self.zachyt(chyba=urllib.error.URLError("sieť je nedostupná")))
        self.assertEqual(kod, 0); self.assertIn("Sken zapísaný", out); self.assertIn("stav: v poriadku", out)
        self.assertEqual([a for a, _l in self.volania], [CLAUDE, BUN])
        v = self.vysledok()
        self.assertEqual(v["programy"], {m: {"ok": False, "dovod": "bez spojenia s internetom alebo so zdrojom"} for m in ("claude", "bun")})
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dir, V.SUBOR)).st_mode), 0o600)
        self.assertIn(" verzie pytane=2 overene=0 dovod=claude: bez spojenia", citaj(self.dir, "sken.log"))
        d = self.prehlad(time.time() + 60)
        self.assertEqual(d["celkovo"]["stav"], "ok")                                          # sken ostáva platný a zelený
        for nazov, prikaz in (("Claude", "claude update"), ("bun", "bun upgrade")):
            r = riadok(d["sken"], nazov)
            self.assertTrue(r["novsia"].startswith("Novšia verzia sa neoveruje (overenie "), r["novsia"])
            self.assertIn("sa nepodarilo: bez spojenia s internetom alebo so zdrojom) – over si ju sám príkazom nižšie.", r["novsia"])
            self.assertEqual(r["prikaz"], prikaz)
            self.assertNotIn("aktuáln", r["novsia"])
        self.assertEqual(d["ukony"], [])
        self.assertIn("Claude – bez spojenia s internetom alebo so zdrojom; bun – bez spojenia", d["overenie_verzii"]["posledne"])

    # ── V2 ──
    def test_02_vypinac_vypnuty_nenastaveny_neplatny_ziadne_spojenie(self):
        self.uloz(stroj())
        self.assertEqual(self.over()["overene"], 2)                                           # zapnuté: výsledok existuje…
        os.unlink(os.path.join(self.dir, V.SUBOR)); self.volania.clear()
        for hodnota, rezim, text in (("0", "vypnute", "overenie je vypnuté nastavením inštalácie"), (None, "nenastavene", "overenie nie je nastavené"),
                                     (1, "neplatne", "nastavenie overenia má neplatnú hodnotu"), ("ano", "neplatne", "neplatnú hodnotu"), (True, "neplatne", "neplatnú hodnotu"),
                                     ("", "neplatne", "neplatnú hodnotu")):
            local = {"stroj.priecinok": self.dir}
            if hodnota is not None:
                local[V.KLUC] = hodnota
            self.assertEqual(V.over(local, self.dir, "casovac", teraz=T0), {"overene": 0, "dovod": V.DOVOD_REZIMU[rezim]}, hodnota)   # BEZ náhrady: skutočná cesta
            self.assertEqual(self.over(local=local)["overene"], 0, hodnota)
            base = self.instalacia(**({} if hodnota is None else {V.KLUC: hodnota}))
            self.assertEqual(self.beh(["--zdroj", "casovac", "--ticho"], stroj(), base, self.zachyt())[0], 0, hodnota)                # celý beh z časovača
            d = self.prehlad(local=local)
            self.assertEqual(d["overenie_verzii"]["rezim"], rezim, hodnota); self.assertIn("neoverujú", d["overenie_verzii"]["veta"]); self.assertIsNone(d["overenie_verzii"]["posledne"])
            self.assertEqual(riadok(d["sken"], "Claude")["novsia"], "Novšia verzia sa neoveruje (%s) – over si ju sám príkazom nižšie." % V.DOVOD_REZIMU[rezim])
            self.assertIn(text, riadok(d["sken"], "bun")["novsia"]); self.assertEqual(d["ukony"], [])
            self.assertEqual(len(stroj_stav.nastavenia(local)["chyby"]), 1 if rezim == "neplatne" else 0, hodnota)                    # chýbajúci kľúč nie je chyba, neplatný áno
        self.assertEqual(self.volania, []); self.urlopen.assert_not_called(); self.connect.assert_not_called()                       # žiadne spojenie von
        self.assertFalse(os.path.exists(os.path.join(self.dir, V.SUBOR)))
        d = self.prehlad(local={"stroj.priecinok": self.dir})
        self.assertIn('"stroj.overenie_verzii": "1"', d["overenie_verzii"]["veta"]); self.assertIn("na internet sa nič neposiela", d["overenie_verzii"]["veta"])   # ako zapnúť
        self.assertEqual(stroj_stav.prehlad({}, T0)["overenie_verzii"]["rezim"], "nenastavene")                                      # aj bez nastaveného skenu
        # vypnuté neskôr: starý výsledok sa už nepoužije
        self.over(odp=odpovede("9.0.0"))
        self.assertEqual(len(self.prehlad()["ukony"]), 1)
        d = self.prehlad(local=dict(self.local, **{V.KLUC: "0"}))
        self.assertEqual(d["ukony"], []); self.assertIn("vypnuté", riadok(d["sken"], "Claude")["novsia"])

    # ── V3 ──
    def test_03_novsia_verzia_riadok_a_ukon(self):
        self.uloz(stroj())
        self.assertEqual(self.over(), {"overene": 2, "dovod": ""})
        v = self.vysledok()
        self.assertEqual((v["cas_ts"], v["cas"], v["programy"]), (T0, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(T0)), {"claude": {"ok": True, "najnovsia": "2.1.305"}, "bun": {"ok": True, "najnovsia": "1.2.0"}}))
        d = self.prehlad()
        kedy = stroj_ukony.datum(T0, True)
        c, b = riadok(d["sken"], "Claude"), riadok(d["sken"], "bun")
        self.assertEqual(c["novsia"], "Dostupná novšia verzia 2.1.305 (overené %s)." % kedy)
        self.assertEqual(b["novsia"], "Novšia verzia nie je – najnovšia vydaná je 1.2.0 (overené %s)." % kedy)
        self.assertEqual(d["ukony"], [{"stav": "novsia", "ukon": "Aktualizuj program Claude", "prikaz": "claude update", "poznamka": stroj_ukony.CENTRALA_POZOR,
                                       "veta": "Claude: nainštalovaná verzia 2.1.300, dostupná novšia 2.1.305 (%s)." % ("overené " + kedy)}])
        self.assertEqual(d["celkovo"]["stav"], "ok")                                          # novšia verzia farbu stavu nemení
        self.assertEqual(riadok(d["sken"], "git")["novsia"], stroj_ukony.SO_SYSTEMOM); self.assertNotIn("prikaz", riadok(d["sken"], "git"))
        self.assertIn("zapnuté", d["overenie_verzii"]["veta"]); self.assertIn("bez údajov o inštalácii", d["overenie_verzii"]["veta"])
        self.assertEqual(d["overenie_verzii"]["posledne"], "Naposledy overené %s: Claude – najnovšia vydaná 2.1.305; bun – najnovšia vydaná 1.2.0." % kedy)
        # porovnanie je číselné (2.1.99 < 2.1.305), novšia nainštalovaná nie je „dostupná novšia“; obe novšie → dva úkony
        for mam, naj, ukonov in (("2.1.99", "2.1.305", 1), ("2.1.305", "2.1.305", 0), ("2.2.0", "2.1.305", 0), ("2.1.305", "2.1.305.1", 1)):
            self.uloz(stroj(claude=mam)); self.over(odp=odpovede(naj))
            self.assertEqual(len(self.prehlad()["ukony"]), ukonov, (mam, naj))
        self.uloz(stroj(bun="bun 1.1.9")); self.over(odp=odpovede("2.1.305", "1.2.0"))
        self.assertEqual([(u["ukon"], u["prikaz"]) for u in self.prehlad()["ukony"]], [("Aktualizuj bun", "bun upgrade"), ("Aktualizuj program Claude", "claude update")])   # v poradí riadkov obrazovky
        # nainštalovaná verzia neznáma → neporovnáva sa; program, ktorý tu nie je, sa von nepýta a riadok ostáva „chýba“
        self.uloz(stroj(claude=None, bun=None)); self.volania.clear(); self.over()
        self.assertEqual([a for a, _l in self.volania], [CLAUDE])
        d = self.prehlad()
        self.assertEqual(d["ukony"][0]["ukon"], "Doinštaluj program bun"); self.assertEqual(len(d["ukony"]), 1)
        self.assertNotIn("novsia", riadok(d["sken"], "bun"))
        # sken z tlačidla po overení číta posledný výsledok (sám sa nepýta)
        self.volania.clear(); self.uloz(stroj(), "tlacidlo")
        self.assertEqual(riadok(self.prehlad()["sken"], "Claude")["novsia"], "Dostupná novšia verzia 2.1.305 (overené %s)." % kedy); self.assertEqual(self.volania, [])

    # ── V4 ──
    def test_04_vysledok_starsi_nez_tri_dni(self):
        self.uloz(stroj()); self.over()
        self.assertEqual(len(self.prehlad(T0 + 3 * DEN - 60)["ukony"]), 1 + 1)                 # ešte platí (+ úkon „spusti nový sken“ – sken je starý)
        d = self.prehlad(T0 + 3 * DEN + 60)
        kedy = stroj_ukony.datum(T0, True)
        self.assertEqual(riadok(d["sken"], "Claude")["novsia"], "Novšia verzia sa neoveruje (posledné overenie %s je staršie než 3 dni) – over si ju sám príkazom nižšie." % kedy)
        self.assertEqual([u["ukon"] for u in d["ukony"]], ["Spusti nový sken"]); self.assertEqual(riadok(d["sken"], "Claude")["prikaz"], "claude update")
        self.assertIn("Výsledok je starší než 3 dni a už neplatí.", d["overenie_verzii"]["posledne"])
        # zapnuté, ale overenie ešte neprebehlo; poškodený súbor = to isté, nie výnimka
        for obsah in (None, "{nie je json", "[]", '{"cas_ts": true, "programy": {}}', '{"cas_ts": 5}'):
            os.unlink(os.path.join(self.dir, V.SUBOR)) if os.path.exists(os.path.join(self.dir, V.SUBOR)) else None
            if obsah is not None:
                with open(os.path.join(self.dir, V.SUBOR), "w", encoding="utf-8") as f:
                    f.write(obsah)
            d = self.prehlad()
            self.assertEqual(riadok(d["sken"], "Claude")["novsia"], "Novšia verzia sa neoveruje (overenie zatiaľ neprebehlo – beží raz denne po dennom skene) – over si ju sám príkazom nižšie.", obsah)
            self.assertEqual(d["overenie_verzii"]["posledne"], "Overenie zatiaľ neprebehlo – prebehne po najbližšom dennom skene.", obsah)
        # podvrhnutý výsledok s textom namiesto verzie sa nepoužije
        with open(os.path.join(self.dir, V.SUBOR), "w", encoding="utf-8") as f:
            json.dump({"cas_ts": T0, "programy": {"claude": {"ok": True, "najnovsia": "<b>zle</b>"}, "bun": "x"}}, f)
        d = self.prehlad()
        self.assertIn("sa nepodarilo: dôvod nie je známy", riadok(d["sken"], "Claude")["novsia"]); self.assertIn("program ešte nebol nainštalovaný", riadok(d["sken"], "bun")["novsia"])
        self.assertEqual(d["ukony"], []); self.assertNotIn("<b>", json.dumps(d["overenie_verzii"]))

    # ── V5 ──
    def test_05_tato_instalacia_je_zdroj(self):
        self.uloz(stroj()); self.over(odp=odpovede("9.0.0", "9.0.0"))
        d = self.prehlad()
        self.assertEqual(riadok(d["sken"], "Verzia")["novsia"], V.PRODUKT_ZDROJ); self.assertIn("táto inštalácia je zdroj", V.PRODUKT_ZDROJ)
        self.assertNotIn("prikaz", riadok(d["sken"], "Verzia"))
        self.assertEqual(sorted(u["ukon"] for u in d["ukony"]), ["Aktualizuj bun", "Aktualizuj program Claude"])           # o produkte žiadny úkon
        self.uloz(stroj(koren="/srv/produkt")); self.volania.clear(); self.over()
        r = riadok(self.prehlad()["sken"], "Verzia")
        self.assertEqual((r["novsia"], r["prikaz"]), (V.PRODUKT_BEZ_ZDROJA, "cd /srv/produkt && bash install/update.sh"))
        self.assertIn("Novšia verzia sa neoveruje (zdroj nie je určený", r["novsia"])
        self.assertEqual(sorted(V.ZDROJE), ["bun", "claude"]); self.assertEqual({a for a, _l in self.volania}, {CLAUDE, BUN})   # na produkt sa von nepýta nikto
        s = stroj(); del s["instalacia"]; self.uloz(s)                                                                      # starší sken bez údaja o inštalácii
        self.assertNotIn("novsia", riadok(self.prehlad()["sken"], "Verzia"))

    # ── V6 ──
    def test_06_zlyhanie_overenia_nezhodi_sken(self):
        base = self.instalacia(**{V.KLUC: "1"})
        for chyba, dovod in ((RuntimeError("porucha"), "overenie zlyhalo (RuntimeError)"), (TimeoutError("čas"), "zdroj neodpovedal do 5 s"),
                             (urllib.error.URLError(TimeoutError("čas")), "zdroj neodpovedal do 5 s"), (ConnectionRefusedError("nie"), "bez spojenia s internetom alebo so zdrojom"),
                             (urllib.error.HTTPError(CLAUDE, 403, "zakázané", None, None), "zdroj odpovedal chybou 403")):
            kod, out = self.beh(["--zdroj", "casovac"], stroj(), base, self.zachyt(chyba=chyba))
            self.assertEqual(kod, 0, dovod); self.assertIn("Sken zapísaný", out)
            self.assertEqual(json.loads(citaj(self.dir, "posledny.json"))["vyhodnotenie"]["stav"], "ok")
            self.assertEqual(self.vysledok()["programy"]["claude"], {"ok": False, "dovod": dovod})
        # odpoveď v inom tvare, priveľká, nie JSON, verzia s cudzím textom
        for odp in (b"<html>", b"[]", json.dumps({"version": "2.1.305 <b>x</b>"}).encode(), json.dumps({"version": 5}).encode(), b" " * (V.ODPOVED_MAX + 1), "text", None,
                    json.dumps({"tag_name": "v1.2.0"}).encode()):
            self.assertEqual(self.over(odp={CLAUDE: odp, BUN: odp}), {"overene": 0, "dovod": "claude: odpoveď zdroja nemá očakávaný tvar; bun: odpoveď zdroja nemá očakávaný tvar"}, odp)
        # limit na jeden zdroj: pomalý zdroj neblokuje dlhšie; limit spolu: na ďalší zdroj už nezvýši čas
        with mock.patch.object(V, "LIMIT_ZDROJ_S", 0.2):
            zac = time.monotonic()
            r = V.over(self.local, self.dir, "casovac", teraz=T0, stiahni=lambda a, l: time.sleep(1.5) or b"{}")
            self.assertLess(time.monotonic() - zac, 1.2)
            self.assertEqual(r["overene"], 0); self.assertIn("claude: zdroj neodpovedal do", r["dovod"])
        with mock.patch.object(V, "LIMIT_SPOLU_S", 0):
            self.volania.clear()
            self.assertIn("na overenie nezvýšil čas (limit 0 s spolu)", self.over()["dovod"]); self.assertEqual(self.volania, [])
        self.assertEqual((V.LIMIT_ZDROJ_S, V.LIMIT_SPOLU_S, V.PLATNOST_DNI), (5, 15, 3))
        self.assertTrue(all(l <= 5 for _a, l in self.volania))
        # chyba vnútri modulu ani nečitateľný sken nevyhodia výnimku – overenie pri čítaní obrazovky tiež nie
        with mock.patch.object(V, "_over", side_effect=ValueError("x")):
            self.assertEqual(self.over(), {"overene": 0, "dovod": "overenie zlyhalo (ValueError: x)"})
        with mock.patch.object(V, "_pouzi", side_effect=ValueError("x")), mock.patch.object(V, "_kedy", side_effect=ValueError("y")):
            d = self.prehlad()
        self.assertEqual(riadok(d["sken"], "Claude")["novsia"], stroj_ukony.NEOVERUJE); self.assertIsNone(d["overenie_verzii"]["posledne"])
        self.assertEqual(V.over(self.local, os.path.join(self.tmp, "nie-je"), "casovac"), {"overene": 0, "dovod": "posledný sken sa nedá prečítať"})
        self.assertEqual(V.over(self.local, "", "casovac")["dovod"], "sken nie je nastavený")

    # ── V7 ──
    def test_07_tlacidlo_a_ine_zdroje_overenie_nespustaju(self):
        base = self.instalacia(**{V.KLUC: "1"})
        for zdroj in ("tlacidlo", "hlasenia", "aktualizacia", "instalator", "rucne"):
            self.assertEqual(self.beh(["--zdroj", zdroj], stroj(), base, self.zachyt())[0], 0, zdroj)
            self.assertEqual(self.over(zdroj=zdroj), {"overene": 0, "dovod": "sken nespustil denný časovač"}, zdroj)
        self.assertEqual(self.volania, []); self.assertFalse(os.path.exists(os.path.join(self.dir, V.SUBOR)))
        self.assertEqual(self.beh(["--zdroj", "casovac"], stroj(), base, self.zachyt())[0], 0)
        self.assertEqual(len(self.volania), 2); self.assertTrue(self.vysledok()["programy"]["claude"]["ok"])
        # poradie: overenie beží až po uložení skenu (v okamihu pýtania už posledny.json existuje)
        shutil.rmtree(self.dir); videne = []
        self.beh(["--zdroj", "casovac"], stroj(), base, lambda a, l: videne.append(os.path.isfile(os.path.join(self.dir, "posledny.json"))) or odpovede()[a])
        self.assertEqual(videne, [True, True])
        # skúšobný priečinok bez náhrady spojenia a sken s --dir nad vlastnou inštaláciou: overenie sa vôbec nevolá; bez --dir áno
        nastavenia = os.path.join(base, "config", "local-defaults.json")
        with mock.patch.object(V, "over") as over:
            self.assertEqual(self.beh(["--zdroj", "casovac"], stroj(), base, None)[0], 0)
            self.assertEqual(self.beh(["--zdroj", "casovac", "--dir", self.dir], stroj(), ROOT, None, env={"OFFICE_LOCAL_DEFAULTS": nastavenia})[0], 0)
            over.assert_not_called()
            self.assertEqual(self.beh(["--zdroj", "tlacidlo"], stroj(), ROOT, None, env={"OFFICE_LOCAL_DEFAULTS": nastavenia})[0], 0)
            over.assert_not_called()
            self.assertEqual(self.beh(["--zdroj", "casovac"], stroj(), ROOT, None, env={"OFFICE_LOCAL_DEFAULTS": nastavenia})[0], 0)
            self.assertEqual((over.call_count, over.call_args.args[1:], over.call_args.kwargs), (1, (self.dir, "casovac"), {"stiahni": None}))
        # rozhranie obrazovky (GET aj „Skenovať teraz“) modul overenia von nevolá – číta len súbor
        text = citaj(ROOT, "src", "api", "routes_stroj.py")
        self.assertNotIn("stroj_verzie", text); self.assertNotIn("casovac", text.split("def handle_post")[1])
        self.assertNotIn("stiahni", citaj(ROOT, "src", "modules", "stroj_stav.py")); self.assertNotIn("stroj_verzie.over", citaj(ROOT, "src", "modules", "stroj_stav.py"))

    # ── V8 ──
    def test_08_poziadavka_bez_udajov_o_instalacii(self):
        self.uloz(stroj())

        class Odpoved:
            def __init__(self, telo): self.telo = telo
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return self.telo[:n]
        volania = []
        self.urlopen.side_effect = lambda *a, **k: volania.append((a, k)) or Odpoved(odpovede()[a[0]])
        self.assertEqual(V.over(self.local, self.dir, "casovac", teraz=T0), {"overene": 2, "dovod": ""})                   # skutočná funkcia stiahni() nad záchytom urlopen
        self.assertEqual([a for a, _k in volania], [(CLAUDE,), (BUN,)])                                                     # len holá adresa: žiadny objekt požiadavky, hlavičky ani telo
        self.assertTrue(all(set(k) == {"timeout"} and 0 < k["timeout"] <= 5 for _a, k in volania))
        for z in V.ZDROJE.values():
            self.assertRegex(z["adresa"], r"^https://[a-z0-9.-]+/[A-Za-z0-9@/_.-]+$")                                       # pevná verejná adresa bez parametrov
            for cudzie in ("?", "&", "#", "=", "%", "stroj-test", "tester", "9.9.9", "abc1234"):
                self.assertNotIn(cudzie, z["adresa"])
        text = citaj(ROOT, "src", "modules", "stroj_verzie.py")
        self.assertEqual(len(re.findall(r"https?://", text)), len(V.ZDROJE))                                               # adresy sú len v zozname ZDROJE
        self.assertEqual(text.count("urlopen("), 1); self.assertNotIn("Request(", text); self.assertNotIn("headers", text); self.assertNotIn("data=", text)
        for zakazane in ("subprocess", "os.system", "popen", "shell", "socket", "http.client", "requests"):
            self.assertNotIn(zakazane, text.replace("urllib.request", ""), zakazane)                                        # nič nespúšťa, inak sa nespája
        v = citaj(self.dir, V.SUBOR)
        for cudzie in ("stroj-test", "tester", "9.9.9"):
            self.assertNotIn(cudzie, v)

    # ── V9 ──
    @unittest.skipUnless(shutil.which("node"), "node nie je nainštalovaný")
    def test_09_obrazovky_plna_aj_mobil(self):
        self.uloz(stroj()); self.over()
        novsia = self.prehlad()
        self.over(odp={CLAUDE: b"x", BUN: b"x"})
        with open(os.path.join(self.dir, V.SUBOR), "w", encoding="utf-8") as f:
            json.dump({"cas_ts": T0, "programy": {"claude": {"ok": False, "dovod": "skúšobný <b>dôvod</b>"}}}, f)
        zlyhalo = self.prehlad()
        nenastavene = stroj_stav.prehlad({}, T0)
        vypnute = self.prehlad(local=dict(self.local, **{V.KLUC: "0"}))
        vstup = {"nenastavene": nenastavene, "bez_skenu": vypnute, "plny": novsia, "po_skene": zlyhalo, "chyba": {"ok": False, "error": "forbidden"}, "odmietnute": {"ok": False, "error": "x"},
                 "ukony": novsia, "netreba": vypnute}
        p = subprocess.run([shutil.which("node"), "-e", SKRIPT], input=json.dumps(vstup), capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout.strip().splitlines()[-1])
        h, m = o["html"], o["mobil"]
        for text in ("🌐 Overenie novších verzií cez internet: zapnuté", "Naposledy overené ", "Claude – najnovšia vydaná 2.1.305", "⬆️ Aktualizuj program Claude",
                     "Claude: nainštalovaná verzia 2.1.300, dostupná novšia 2.1.305", "Dostupná novšia verzia 2.1.305", "Novšia verzia nie je – najnovšia vydaná je 1.2.0", "najprv centrálu vypni"):
            self.assertIn(text, h["plny"], text); self.assertIn(text, m["plny"], text)
        self.assertEqual(h["plny"].count("🌐"), 1); self.assertIn('class="str-uk str-uk-novsia"', h["plny"])
        self.assertEqual(h["plny"].count("<code>claude update</code>"), 2)                       # pri riadku programu aj v zozname „Čo treba spraviť“ – len text na skopírovanie
        self.assertNotIn("Aktualizovať teraz", h["plny"]); self.assertEqual(len(re.findall(r"data-str-act=", h["plny"])), 1)   # jediná akcia obrazovky je sken
        self.assertNotIn("Nič netreba", h["plny"]); self.assertIn("Nič netreba", h["bez_skenu"])
        self.assertIn("🌐 Overenie novších verzií cez internet: nie je nastavené", h["nenastavene"]); self.assertIn("&quot;stroj.overenie_verzii&quot;: &quot;1&quot;", h["nenastavene"])
        self.assertIn("Overenie novších verzií cez internet: nie je nastavené", m["nenastavene"])
        self.assertIn("🌐 Overenie novších verzií cez internet: vypnuté nastavením inštalácie", h["bez_skenu"]); self.assertIn("Novšia verzia sa neoveruje (overenie je vypnuté nastavením inštalácie)", h["bez_skenu"])
        self.assertIn("vypnuté nastavením inštalácie", m["nic_netreba"]); self.assertIn("Novšia verzia sa neoveruje (overenie je vypnuté", m["nic_netreba"])
        self.assertIn("skúšobný &lt;b&gt;dôvod&lt;/b&gt;", o["plna"]["po_skene"]); self.assertNotIn("<b>dôvod</b>", o["plna"]["po_skene"])
        self.assertIn("Novšia verzia sa neoveruje (overenie", m["po_skene"])
        # staršia odpoveď služby bez údajov o overení: riadok sa neukáže a obrazovka nespadne
        self.assertNotIn("🌐", h["chyba"]); self.assertNotIn("🌐", h["nic"])
        # štýly: okraj úkonu používa len premenné, ktoré daný súbor štýlov pozná (mobil nemá premenné plnej verzie)
        mcss = citaj(ROOT, "ui", "m", "m.css")
        self.assertIn(".m-str-uk.novsia{border-left-color:var(--mut)}", mcss); self.assertIn("--mut:", mcss)
        self.assertIn(".str-uk-novsia { border-left-color: var(--ink-3); }", citaj(ROOT, "ui", "stroj.css")); self.assertIn("--ink-3:", citaj(ROOT, "ui", "styles.css"))

    # ── V10 ──
    def test_10_cistota_novych_suborov(self):
        for rel in ("src/modules/stroj_verzie.py", "tests/test_stroj_verzie.py", "scripts/stroj_sken.py"):
            text = citaj(ROOT, rel)
            self.assertIsNone(re.search(r"(?<!\d)\d{9,13}(?!\d)", text), rel)
            self.assertNotIn("/" + "home/", text, rel)
            self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", text.replace("@" + "anthropic-ai/claude-code", "")), rel)
        self.assertLessEqual(len(citaj(ROOT, "src", "modules", "stroj_verzie.py").splitlines()), 250)
        self.assertLessEqual(len(citaj(ROOT, "src", "modules", "stroj_stav.py").splitlines()), 800)
        text = citaj(ROOT, "src", "modules", "stroj_verzie.py")
        self.assertNotIn('.get(KLUC, "1")', text); self.assertNotIn(".get(KLUC, '1')", text)   # žiadna tichá predvolená hodnota vypínača
        self.assertEqual(V.nastavenie({})["rezim"], "nenastavene"); self.assertEqual(V.nastavenie(None)["rezim"], "nenastavene")
        vzor = json.loads(citaj(ROOT, "config", "local-defaults.example.json"))
        self.assertNotIn(V.KLUC, vzor); self.assertTrue(vzor["_stroj.overenie_verzii.popis"])   # vzor nesie len popis – hodnotu zapisuje inštalátor


if __name__ == "__main__":
    unittest.main()
