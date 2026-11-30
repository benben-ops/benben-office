"""Centrála – zapnutie bez ručnej práce v termináli (19. 11. 2026): tri údaje do inštrukcií centrály, inštalácia doplnku Telegram, spárovanie
účtu Telegram kódom z karty a návod na zotrvanie účtu len vtedy, keď treba. Moduly src/modules/centrala_instrukcie.py, centrala_parovanie.py,
centrala_zapnutie(_ukony).py a cesta /api/centrala.

Všetko nad dočasnou inštaláciou testov zapnutia (tests/test_centrala_zapnutie.Zaklad): náhradné skripty balíka a náhradné príkazy, dočasný
priečinok nastavení programu Claude aj doplnku. Žiadny skutočný program claude, systemctl ani okno, žiadna sieť, nič sa neposiela.
Čísla účtov a kódy sú vymyslené.

  D1 kontrola troch údajov (viacriadkový pokus, zložené zátvorky, riadiace znaky, dĺžka) a ich odovzdanie skriptu balíka
  D2 doplnenie do existujúceho súboru s nevyplnenými miestami: riadok „Súbory centrály“ nie je splnený, ostatný text ostáva
  D3 inštalácia doplnku náhradným skriptom; pri bežiacej centrále sa neponúka
  D4 zapnutie bez spárovania, spárovanie kódom v tvare súboru doplnku, kód ani číslo účtu nejdú do odpovede ani do záznamu
  D5 návod na zotrvanie účtu len keď zotrvanie nie je zapnuté alebo sa nedá zistiť
  D6 skutočný skript balíka (len keď je balík dostupný – premenná OFFICE_TEST_SETUP_DIR alebo priečinok install vedľa jadra)
  D7 jazyk (angličtina krok 8): skript dostane jazyk obrazovky (OFFICE_LANG) – výstup na kartu v ňom; šablóna inštrukcií podľa jazyka inštalácie
"""
import json
import os
import shutil
import stat
import subprocess
import time
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests.test_centrala_zapnutie import PRIPRAV, UDAJE, Zaklad, _H, _subor   # noqa: E402
from src import i18n   # noqa: E402
from src.store import db   # noqa: E402
from src.modules import centrala_instrukcie as ins, centrala_parovanie as par, centrala_zapnutie as cz   # noqa: E402

HODINA_MS = 60 * 60 * 1000


class TInstrukcie(Zaklad):
    def test_d1_pripravit_vyplni_a_hodnoty_sa_kontroluju(self):
        instr = os.path.join(self.ctrl, "CLAUDE.md")
        zle = ({}, dict(UDAJE, nazov=""), dict(UDAJE, jazyk="   "), dict(UDAJE, nazov="Kancelária\nĎalší riadok s pokynom"), dict(UDAJE, oslovenie="Jana\r\n# Nadpis"),
               dict(UDAJE, nazov="Kancelária {{JAZYK}}"), dict(UDAJE, nazov="a}}b"), dict(UDAJE, jazyk="sk\x00"), dict(UDAJE, jazyk="sk‮"), dict(UDAJE, nazov="x y"),
               dict(UDAJE, oslovenie="`x`"), dict(UDAJE, nazov="<b>"), dict(UDAJE, nazov="a" * 81), dict(UDAJE, oslovenie="b" * 61), dict(UDAJE, jazyk="c" * 41), dict(UDAJE, nazov=["x"]))
        for udaje in zle:
            kod, r = _H().post("priprav", **udaje)
            self.assertEqual((kod, r["ok"]), (400, False), udaje); self.assertIn("pole „", r["error"])
        self.assertFalse(os.path.exists(self.stopa)); self.assertFalse(os.path.exists(instr))          # neplatná hodnota nič nespustila
        kod, d = _H().post("priprav", nazov="  Kancelária A-B (pobočka 2), s.r.o. ", oslovenie="pán O'Neil", jazyk="slovenčina / English")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon"))
        self.assertEqual(self.citaj(instr), "# instrukcie Kancelária A-B (pobočka 2), s.r.o.\n(pán O'Neil) Jazyk: slovenčina / English\n")
        z = d["zapnutie"]; self.assertTrue(z["riadky"][2]["splnene"])
        self.assertEqual((z["ukony"]["priprav"], z["ukony"]["dopln_instrukcie"], z["ukony"]["polia_instrukcii"]), (False, False, False))
        a = self.audit()[-1]; self.assertEqual((a["action"], a["ok"], a["detail"]), ("centrala_priprav", 1, "kod=0 doplnok=0"))
        self.assertNotIn("Kancelária", json.dumps(self.audit(), ensure_ascii=False))                    # hodnoty polí do záznamu nejdú

    def test_d1_navrh_hodnot_z_instalacie(self):
        with mock.patch.dict(db.APP_DEFAULTS, {"org.name": "Skúšobná organizácia", "instalacia.nazov": "Iný názov"}):   # nález N3 (0.18.6): názov inštalácie má prednosť
            self.assertEqual(_H().get()[1]["zapnutie"]["instrukcie_navrh"], {"nazov": "Iný názov", "oslovenie": "t", "jazyk": ""})
        with mock.patch.dict(db.APP_DEFAULTS, {"org.name": "Skúšobná organizácia", "instalacia.nazov": ""}):            # bez názvu inštalácie → názov organizácie
            self.assertEqual(_H().get()[1]["zapnutie"]["instrukcie_navrh"]["nazov"], "Skúšobná organizácia")
        with mock.patch.dict(db.APP_DEFAULTS, {"org.name": "", "instalacia.nazov": "Názov {{x}}"}):  # čo neprejde kontrolou, sa nenavrhne
            self.assertEqual(_H().get()[1]["zapnutie"]["instrukcie_navrh"]["nazov"], "")
        self.assertEqual(ins.over(UDAJE), ({"CENTRALA_NAZOV": "Skúšobná kancelária", "CENTRALA_OSLOVENIE": "pani Jana", "CENTRALA_JAZYK": "slovenčina"}, ""))

    def test_d2_doplnenie_do_existujuceho_suboru(self):
        """Súbory vznikli staršou verziou balíka, v inštrukciách ostali nevyplnené miesta a správca si súbor medzitým upravil."""
        _subor(os.path.join(self.claude, ".credentials.json"), "{}")
        instr = os.path.join(self.ctrl, "CLAUDE.md")
        _subor(instr, "# centrála {{NAZOV_INSTALACIE}}\nvlastný riadok správcu\n({{OSLOVENIE_SPRAVCU}}) Jazyk: {{JAZYK}}\n{{PAMAT: voliteľné}}\nkoniec {{…}} {{VLASTNE}}\n", 0o644)
        _subor(os.path.join(self.ctrl, ".claude", "settings.local.json"), json.dumps({"enabledPlugins": {cz.DOPLNOK: True}, "permissions": {"deny": ["a"]}}))
        _subor(cz.cesty()["jednotka"], "")
        s = cz.stav()
        self.assertFalse(s["riadky"][2]["splnene"]); self.assertIn("nevyplnené miesta (4)", s["riadky"][2]["text"])    # súbory sú, ale „splnené“ to nie je
        u = s["ukony"]; self.assertEqual((u["priprav"], u["dopln_instrukcie"], u["polia_instrukcii"], u["zapni"]), (False, True, True, False)); self.assertIn("Súbory centrály", u["zapni_dovod"])
        self.assertEqual(_H().post("priprav", **UDAJE)[0], 409)
        kod, r = _H().post("dopln_instrukcie", **dict(UDAJE, oslovenie="Jana\nĎalší riadok s pokynom"))
        self.assertEqual(kod, 400); self.assertFalse(os.path.exists(self.stopa)); self.assertIn("{{OSLOVENIE_SPRAVCU}}", self.citaj(instr))   # viacriadkový pokus odmietnutý
        kod, d = _H().post("dopln_instrukcie", **UDAJE)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon")); self.assertEqual(self.citaj(self.stopa), "zapni --dopln-instrukcie\n")
        self.assertEqual(self.citaj(instr), "# centrála Skúšobná kancelária\nvlastný riadok správcu\n(pani Jana) Jazyk: slovenčina\nkoniec {{…}} {{VLASTNE}}\n")   # ostatný text ostal
        self.assertIn("{{NAZOV_INSTALACIE}}", self.citaj(instr + ".bak-skuska"))                        # záloha pôvodného súboru (robí skript balíka)
        z = d["zapnutie"]; self.assertTrue(z["riadky"][2]["splnene"]); self.assertEqual((z["ukony"]["dopln_instrukcie"], z["ukony"]["polia_instrukcii"]), (False, False))
        a = self.audit()[-1]; self.assertEqual((a["action"], a["ok"], a["detail"]), ("centrala_dopln_instrukcie", 1, "kod=0 ostalo=0"))
        self.assertEqual(_H().post("dopln_instrukcie", **UDAJE)[0], 409)                                # už nie je čo doplniť
        self.assertTrue(z["ukony"]["doplnok"])                                                          # doplnok tu ešte nie je → samostatný úkon
        kod, d = _H().post("nainstaluj_doplnok")
        self.assertEqual((kod, d["ukon"]["ok"], d["zapnutie"]["doplnok_pripraveny"], d["zapnutie"]["ukony"]["doplnok"]), (200, True, True, False))
        self.assertEqual(_H().post("nainstaluj_doplnok")[0], 409)

    def test_d2_chyba_skriptu_pri_doplneni(self):
        _subor(os.path.join(self.ctrl, "CLAUDE.md"), "# {{NAZOV_INSTALACIE}}\n")
        _subor(os.path.join(self.setup, "zapni-centralu.sh"), "#!/bin/sh\necho 'CHYBA: nejde to'; exit 1\n", 0o700)
        kod, d = _H().post("dopln_instrukcie", **UDAJE)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, False)); self.assertIn("nepodarilo doplniť", d["ukon"]["error"]); self.assertFalse(d["zapnutie"]["riadky"][2]["splnene"])


class TDoplnok(Zaklad):
    def test_d3_pripravit_nainstaluje_a_zlyhanie_sa_da_zopakovat(self):
        _subor(os.path.join(self.claude, ".credentials.json"), "{}"); _subor(os.path.join(self.koren, "zlyhaj-doplnok"))
        kod, d = _H().post("priprav", **UDAJE)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, False)); self.assertIn("doplnok Telegram sa nepodarilo nainštalovať", d["ukon"]["error"]); self.assertEqual(self.citaj(self.stopa), PRIPRAV)
        z = d["zapnutie"]; self.assertTrue(z["riadky"][2]["splnene"])                                   # súbory sú pripravené, chýba len doplnok
        self.assertEqual((z["doplnok_pripraveny"], z["ukony"]["doplnok"], z["ukony"]["zapni"]), (False, True, False)); self.assertIn("Doplnok Telegram", z["ukony"]["zapni_dovod"])
        self.assertIn("nie je nainštalovaný", z["riadky"][3]["text"])
        os.remove(os.path.join(self.koren, "zlyhaj-doplnok"))
        kod, d = _H().post("nainstaluj_doplnok")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True)); self.assertTrue(d["zapnutie"]["doplnok_pripraveny"]); self.assertTrue(self.citaj(self.stopa).endswith("zapni --nainstaluj-doplnok\n"))
        a = self.audit()[-1]; self.assertEqual((a["action"], a["ok"], a["detail"]), ("centrala_nainstaluj_doplnok", 1, "kod=0"))
        self.assertEqual(self.citaj(self.program), "nespustiteľný súbor")                               # služba program Claude nespustila

    def test_d3_zoznam_nainstalovanych_a_beziaca_centrala(self):
        self.assertFalse(par.nainstalovany(self.claude))
        _subor(os.path.join(self.claude, "plugins", "installed_plugins.json"), json.dumps({"version": 2, "plugins": {cz.DOPLNOK: [{"scope": "local"}]}}))
        self.assertTrue(par.nainstalovany(self.claude))
        os.remove(os.path.join(self.claude, "plugins", "installed_plugins.json"))
        self.priprav_vsetko(sparovane=False); shutil.rmtree(os.path.join(self.claude, "plugins"))      # doplnok zmizol a centrála beží → inštalácia sa neponúka
        self.ma_centralu(); _subor(os.path.join(self.koren, "bezi"))
        u = cz.stav()["ukony"]; self.assertEqual((u["doplnok"], u["doplnok_dovod"]), (False, "doplnok sa inštaluje len pri vypnutej centrále"))
        self.assertEqual(_H().post("nainstaluj_doplnok")[0], 409); self.assertEqual(self.citaj(self.stopa), PRIPRAV)


class TParovanie(Zaklad):
    KOD, KTO = "a1b2c3", "7654321"

    def zoznam(self, **zmeny):
        """Zoznam prístupu v tvare, aký zapisuje doplnok (2 medzery, nový riadok na konci)."""
        teraz = int(time.time() * 1000)
        d = {"dmPolicy": "pairing", "allowFrom": [], "groups": {},
             "pending": {self.KOD: {"senderId": self.KTO, "chatId": self.KTO, "createdAt": teraz, "expiresAt": teraz + HODINA_MS, "replies": 1}}, "ackReaction": "👀"}
        d.update(zmeny); _subor(self.pristup, json.dumps(d, ensure_ascii=False, indent=2) + "\n")
        return d

    def precitaj(self):
        return json.loads(self.citaj(self.pristup))

    def poistka(self, s):
        return {x["id"]: x for x in s["poistky"]}["odosielatelia"]

    def test_d4_zapnutie_bez_sparovania_a_sparovanie_kodom(self):
        self.priprav_vsetko(sparovane=False)
        s = cz.stav()
        self.assertEqual([r["splnene"] for r in s["riadky"]][:4], [True, True, True, False]); self.assertIn("ešte nie je spárovaný", s["riadky"][3]["text"])
        self.assertEqual((s["ukony"]["zapni"], s["ukony"]["zapni_dovod"], s["ukony"]["sparuj"], s["sparovanie"]["hotove"]), (True, "", True, False))   # spárovanie nie je podmienkou zapnutia
        p = self.poistka(s); self.assertEqual(p["stav"], "pozor"); self.assertIn("pošle len párovací kód", p["text"])
        kod, r = _H().post("sparuj", kod=self.KOD); self.assertEqual(kod, 409); self.assertIn("kód nesedí alebo už neplatí", r["error"])     # robot ešte nič nevydal
        kod, d = _H().post("zapni", okno="skuska")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon"))
        z = d["zapnutie"]; self.assertEqual((z["veta"], z["prikaz_okno"]), ("centrála beží – čaká na spárovanie účtu Telegram", "tmux attach -t skuska"))
        zh = d["zhrnutie"]; self.assertEqual((zh["poloha"], zh["ton"], zh["stit"]), ("bezi_caka_sparovanie", "pozor", "čaká na spárovanie"))
        self.assertEqual(zh["veta"], "Centrála beží, ale ešte nie je spárovaná s vaším účtom Telegram – vaše správy zatiaľ neprijíma."); self.assertIn("pošle vám kód", zh["dalej"])
        self.zoznam()                                                      # správca napísal robotovi → doplnok zapísal čakajúci kód
        self.assertEqual(cz.stav()["sparovanie"], {"hotove": False, "cakaju": 1, "bezi": True})
        for zly in ("", "a1b2c", "a1b2c3d", "g1b2c3", "a1b2 c3", "../../x", None, 123456):
            self.assertEqual(_H().post("sparuj", kod=zly)[0], 400, zly)
        self.assertEqual(_H().post("sparuj", kod="ffffff")[0], 409)
        self.assertEqual(self.precitaj()["allowFrom"], [])                 # nesprávny kód nič nezmenil
        kod, d = _H().post("sparuj", kod=" A1B2C3 ")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon"))
        a = self.precitaj()
        self.assertEqual((a["dmPolicy"], a["allowFrom"], a["pending"], a["groups"], a["ackReaction"]), ("allowlist", [self.KTO], {}, {}, "👀"))   # ako skill doplnku; ostatné kľúče ostali
        self.assertTrue(self.citaj(self.pristup).endswith("}\n")); self.assertIn('\n  "dmPolicy": "allowlist"', self.citaj(self.pristup))
        self.assertEqual(stat.S_IMODE(os.stat(self.pristup).st_mode), 0o600); self.assertFalse(os.path.exists(self.pristup + ".karta.tmp"))
        self.assertEqual(self.citaj(os.path.join(os.path.dirname(self.pristup), "approved", self.KTO)), self.KTO)    # potvrdenie pre doplnok
        z = d["zapnutie"]
        self.assertEqual((z["veta"], z["sparovanie"]["hotove"], z["ukony"]["sparuj"], z["ukony"]["len_povolenych"], z["prikaz_okno"]), ("centrála beží", True, False, False, ""))
        self.assertTrue(z["riadky"][3]["splnene"]); self.assertEqual(d["zhrnutie"]["poloha"], "bezi")
        p = self.poistka(z); self.assertEqual((p["stav"], p["text"]), ("ok", "robot prijíma správy len od povolených odosielateľov (počet: 1); ostatným neodpovedá"))
        self.assertEqual(_H().post("sparuj", kod=self.KOD)[0], 409)        # už spárované
        von = json.dumps(d, ensure_ascii=False) + json.dumps(self.audit(), ensure_ascii=False)
        for tajne in (self.KOD, self.KTO, "A1B2C3"):
            self.assertNotIn(tajne, von, tajne)                            # kód ani číslo účtu nie sú v odpovedi ani v zázname
        self.assertEqual([(x["ok"], x["detail"]) for x in self.audit() if x["action"] == "centrala_sparuj"][-3:], [(0, "nesedi"), (1, "sparovane"), (0, "odmietnuté")])

    def test_d4_neplatny_kod_a_poskodeny_zoznam(self):
        self.priprav_vsetko(sparovane=False)
        teraz = int(time.time() * 1000)
        self.zoznam(pending={self.KOD: {"senderId": self.KTO, "chatId": self.KTO, "createdAt": teraz - 2 * HODINA_MS, "expiresAt": teraz - 1000, "replies": 1}})
        self.assertEqual(cz.stav()["sparovanie"]["cakaju"], 0)
        kod, r = _H().post("sparuj", kod=self.KOD); self.assertEqual(kod, 409); self.assertIn("už neplatí", r["error"]); self.assertEqual(self.precitaj()["allowFrom"], [])
        self.zoznam(pending={self.KOD: {"senderId": "../../x", "chatId": self.KTO, "expiresAt": teraz + HODINA_MS}})
        kod, r = _H().post("sparuj", kod=self.KOD); self.assertEqual(kod, 409); self.assertIn("neočakávaný tvar", r["error"])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.pristup), "approved")))
        _subor(self.pristup, "{ toto nie je json")
        s = cz.stav(); self.assertEqual((s["ukony"]["sparuj"], s["sparovanie"]["hotove"]), (False, False)); self.assertIn("nedá prečítať", s["riadky"][3]["text"])
        self.assertEqual(self.poistka(s)["stav"], "pozor")
        self.assertEqual(_H().post("sparuj", kod=self.KOD)[0], 409); self.assertEqual(self.citaj(self.pristup), "{ toto nie je json")
        _subor(self.pristup, json.dumps({"allowFrom": "nie zoznam"})); self.assertEqual(par.pristup(self.pristup)["stav"], "chyba")

    def test_d4_doplnok_prepise_zapis_a_druhy_pokus(self):
        """Doplnok zapisuje ten istý súbor: keď zápis služby prepíše starým stavom, služba to pri overení zistí a zápis zopakuje."""
        self.priprav_vsetko(sparovane=False); povodny = self.zoznam()
        pocet = {"n": 0}

        def doplnok_prepise(_s):
            pocet["n"] += 1
            if pocet["n"] == 1:
                _subor(self.pristup, json.dumps(povodny))
        with mock.patch.object(par.time, "sleep", doplnok_prepise):
            kod, d = _H().post("sparuj", kod=self.KOD)
        self.assertEqual((kod, d["ukon"]["ok"], pocet["n"]), (200, True, 2)); self.assertEqual(self.precitaj()["allowFrom"], [self.KTO])
        self.zoznam()
        with mock.patch.object(par.time, "sleep", lambda _s: _subor(self.pristup, json.dumps(povodny))):   # prepíše zakaždým
            r = par.sparuj(cz.cesty(), self.KOD)
        self.assertEqual((r["ok"], r["audit"]), (False, "prepisane")); self.assertIn("skús to znova", r["error"])

    def test_d4_len_povolenych_po_parovani_v_terminali(self):
        self.priprav_vsetko(sparovane=False)
        self.assertEqual(_H().post("len_povolenych")[0], 409)              # nikto nie je povolený → zoznam by robota umlčal aj pre správcu
        self.zoznam(allowFrom=[self.KTO], pending={})                      # spárované inak, režim ostal „párovanie“
        s = cz.stav(); self.assertEqual((s["riadky"][3]["splnene"], s["ukony"]["sparuj"], s["ukony"]["len_povolenych"]), (True, False, True))
        p = self.poistka(s); self.assertEqual(p["stav"], "pozor"); self.assertIn("Prijímať len povolených", p["text"])
        kod, d = _H().post("len_povolenych")
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True)); self.assertEqual((self.precitaj()["dmPolicy"], self.precitaj()["allowFrom"]), ("allowlist", [self.KTO]))
        self.assertEqual(self.poistka(d["zapnutie"])["stav"], "ok"); self.assertFalse(d["zapnutie"]["ukony"]["len_povolenych"])

    def test_d4_mimo_balika_len_pocty_a_ziadny_zapis(self):
        self.ma_centralu(); self.zoznam(allowFrom=[self.KTO])
        s = cz.stav(); self.assertEqual(s["rezim"], "mimo_balika")
        p = self.poistka(s); self.assertEqual(p["stav"], "pozor"); self.assertNotIn("stlač", p["text"]); self.assertNotIn(self.KTO, json.dumps(s))
        for akcia, extra in (("sparuj", {"kod": self.KOD}), ("len_povolenych", {}), ("dopln_instrukcie", UDAJE), ("nainstaluj_doplnok", {})):
            kod, r = _H().post(akcia, **extra); self.assertEqual(kod, 409, akcia); self.assertIn("mimo balíka", r["error"])
        self.assertEqual(self.precitaj()["dmPolicy"], "pairing"); self.assertFalse(os.path.exists(self.stopa))   # mimo balíka sa nič nezapisuje ani nespúšťa


class TZotrvanie(Zaklad):
    def test_d5_navod_len_ked_zotrvanie_nie_je_zapnute(self):
        self.assertEqual(cz.stav()["prikaz_zotrvanie"], "sudo loginctl enable-linger ucet-sluzby")      # vypnuté → návod s príkazom
        _subor(os.path.join(self.bin, "loginctl"), '#!/bin/sh\necho "Linger=yes"\n', 0o700)
        s = cz.stav(); self.assertTrue(s["riadky"][4]["splnene"]); self.assertEqual(s["prikaz_zotrvanie"], "")   # zapnuté → žiadny návod
        _subor(os.path.join(self.bin, "loginctl"), '#!/bin/sh\nexit 1\n', 0o700)
        s = cz.stav(); self.assertFalse(s["riadky"][4]["splnene"]); self.assertIn("nedá sa zistiť", s["riadky"][4]["text"]); self.assertTrue(s["prikaz_zotrvanie"])   # nedá sa zistiť → návod ostáva
        os.remove(os.path.join(self.bin, "loginctl"))
        self.assertTrue(cz.stav()["prikaz_zotrvanie"])

    def test_d5_obrazovky_kreslia_navod_len_z_udaju(self):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(base, "ui", "centrala_zapnutie.js"), encoding="utf-8") as f:
            self.assertIn("if (!z.prikaz_zotrvanie) return '';", f.read())
        with open(os.path.join(base, "ui", "m", "m_centrala_zapnutie.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("zotrvanie: !!(z && z.rezim === 'balik' && z.prikaz_zotrvanie)", js); self.assertIn("if (o.zotrvanie) box.append(", js)


def _balik():
    c = os.environ.get("OFFICE_TEST_SETUP_DIR") or os.path.join(os.path.dirname(db.BASE_DIR), "install", "controller-setup")
    return c if os.path.isfile(os.path.join(c, "zapni-centralu.sh")) and os.path.isfile(os.path.join(c, "CLAUDE.md.sablona")) else ""


@unittest.skipUnless(_balik(), "balík zapnutia nie je vedľa jadra (v zdroji sa spúšťa s premennou OFFICE_TEST_SETUP_DIR)")
class TSkutocnySkript(Zaklad):
    """D6: skutočný zapni-centralu.sh nad dočasnou inštaláciou; program claude, tmux a systemctl sú náhradné skripty v dočasnom domovskom priečinku."""

    def setUp(self):
        super().setUp()
        shutil.rmtree(self.setup); shutil.copytree(_balik(), self.setup)
        os.makedirs(os.path.join(self.ctrl, "config"), exist_ok=True)
        for meno, telo in (("tmux", "exit 1"), ("systemctl", "exit 3"), ("loginctl", "echo Linger=no"),
                           ("claude", 'echo "claude $*" >> "$OFFICE_ROOT/stopa"\n[ "$1 $2" = "plugin install" ] || exit 7\n'
                                      'mkdir -p "$CLAUDE_CONFIG_DIR/plugins/cache/claude-plugins-official/telegram/0.0.7"\n: > "$CLAUDE_CONFIG_DIR/plugins/cache/claude-plugins-official/telegram/0.0.7/server.ts"\necho nainstalovane')):
            _subor(os.path.join(self.domov, ".bun", "bin", meno), "#!/bin/sh\n" + telo + "\n", 0o700)   # prvé miesto v PATH skriptu balíka

    def test_d6_pripravit_doplni_a_nainstaluje(self):
        _subor(os.path.join(self.claude, ".credentials.json"), "{}")
        kod, d = _H().post("priprav", **UDAJE)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon"))
        text = self.citaj(os.path.join(self.ctrl, "CLAUDE.md"))
        self.assertTrue(text.startswith("# CLAUDE.md – centrála inštalácie Skúšobná kancelária\n")); self.assertIn("(pani Jana), cez kanál Telegram a v tomto okne. Jazyk: slovenčina.", text)
        self.assertNotIn("{{", text); self.assertNotIn("Miesta na doplnenie", text); self.assertIn(self.koren + "/controller", text)
        self.assertEqual(self.citaj(self.stopa), "claude plugin install telegram@claude-plugins-official -s local\n")
        z = d["zapnutie"]; self.assertEqual(([r["splnene"] for r in z["riadky"]][2], z["doplnok_pripraveny"], z["ukony"]["dopln_instrukcie"]), (True, True, False))
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.ctrl, ".claude", "settings.local.json")).st_mode), 0o600)

    def test_d6_stary_subor_s_upravou_spravcu(self):
        instr = os.path.join(self.ctrl, "CLAUDE.md")
        stary = ("# CLAUDE.md – centrála inštalácie {{NAZOV_INSTALACIE}}\n\n> Šablóna z balíka `controller-setup`. Miesta `{{…}}` doplní správca inštalácie (zoznam je na konci); `/x` dopĺňa\n"
                 "> `zapni-centralu.sh --priprav` sám. Tento súbor si centrála sama nemení – zmenu robí správca.\n\n## 1. Čo si\n- správca ({{OSLOVENIE_SPRAVCU}}). Jazyk: {{JAZYK}}.\n\n"
                 "## 1a. Vlastné pravidlo správcu\n- Toto pridal správca ručne.\n\n## 9. Pamäť medzi reláciami (voliteľné)\n{{PAMAT: ak je nainštalovaná časť pamäte, sem patrí pravidlo; inak tento odsek zmaž.}}\n\n"
                 "## 10. Miesta na doplnenie (správca)\n| Značka | Čo doplniť |\n|---|---|\n| `{{NAZOV_INSTALACIE}}` | ako sa inštalácia volá |\n| `{{PAMAT: …}}` | pravidlo pamäte |\n")
        _subor(instr, stary, 0o644)
        self.assertEqual(ins.nevyplnene(instr), ["JAZYK", "NAZOV_INSTALACIE", "OSLOVENIE_SPRAVCU", "PAMAT"])
        kod, d = _H().post("dopln_instrukcie", **UDAJE)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon"))
        self.assertEqual(self.citaj(instr), "# CLAUDE.md – centrála inštalácie Skúšobná kancelária\n\n> Vytvorené z balíka `controller-setup`. Tento súbor si centrála sama nemení – zmenu robí správca.\n\n"
                         "## 1. Čo si\n- správca (pani Jana). Jazyk: slovenčina.\n\n## 1a. Vlastné pravidlo správcu\n- Toto pridal správca ručne.\n")
        zalohy = [f for f in os.listdir(self.ctrl) if f.startswith("CLAUDE.md.bak-")]
        self.assertEqual(len(zalohy), 1); self.assertEqual(self.citaj(os.path.join(self.ctrl, zalohy[0])), stary)   # záloha pred zápisom
        _subor(instr, "# {{NAZOV_INSTALACIE}}\n")
        r = subprocess.run(["/bin/bash", os.path.join(self.setup, "zapni-centralu.sh"), "--dopln-instrukcie"], capture_output=True, text=True, timeout=30,
                           env={"HOME": self.domov, "PATH": "/usr/bin:/bin", "OFFICE_ROOT": self.koren, "CENTRALA_NAZOV": "Riadok\nDruhý riadok", "CENTRALA_OSLOVENIE": "x", "CENTRALA_JAZYK": "y"})
        self.assertNotEqual(r.returncode, 0); self.assertEqual(self.citaj(instr), "# {{NAZOV_INSTALACIE}}\n")   # skript viacriadkovú hodnotu odmietne aj sám

    @unittest.skipUnless(os.path.isfile(os.path.join(_balik(), "CLAUDE.md.en.sablona")), "balík bez anglickej šablóny (pred krokom 8)")
    def test_d7_jazyk_vystupu_a_sablony(self):
        _subor(os.path.join(self.claude, ".credentials.json"), "{}")
        with i18n.v_jazyku("en"):                                    # anglická obrazovka, slovenská inštalácia
            kod, d = _H().post("priprav", **UDAJE)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon"))
        self.assertIn("created: controller/CLAUDE.md", d["ukon"]["vystup"]); self.assertNotIn("vytvorené", d["ukon"]["vystup"])
        self.assertTrue(self.citaj(os.path.join(self.ctrl, "CLAUDE.md")).startswith("# CLAUDE.md – centrála inštalácie Skúšobná kancelária\n"))
        for f in ("CLAUDE.md", os.path.join(".claude", "settings.local.json")):
            os.remove(os.path.join(self.ctrl, f))
        os.remove(os.path.join(self.domov, ".config", "systemd", "user", "benben-office-controller.service"))
        _subor(self.nastavenia, json.dumps({"ui.language": "en"}))   # anglická inštalácia, slovenská obrazovka
        with i18n.v_jazyku("sk"):
            kod, d = _H().post("priprav", **UDAJE)
        self.assertEqual((kod, d["ukon"]["ok"]), (200, True), d.get("ukon"))
        self.assertIn("vytvorené: controller/CLAUDE.md", d["ukon"]["vystup"])
        text = self.citaj(os.path.join(self.ctrl, "CLAUDE.md"))
        self.assertTrue(text.startswith("# CLAUDE.md – Controller of the installation Skúšobná kancelária\n")); self.assertIn("(pani Jana), over the Telegram channel", text)
        self.assertNotIn("{{", text)


if __name__ == "__main__":
    unittest.main()
