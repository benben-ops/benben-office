"""Hardvér a systém – analýza aktualizácií v jazyku čitateľa (24. 11. 2026, oprava pre verziu 0.18.6).

Analýza sa ukladá v jazyku inštalácie; obrazovka (stav → posledna, historia) ju ukazuje v jazyku prihláseného:
  (a) slovenská inštalácia, slovenský čitateľ: uložené znenie znak po znaku, len bez pomocného poľa „zdroj“;
  (b) slovenská inštalácia, anglický čitateľ: vety programu zložené znova z uložených údajov – bez diakritiky a bez chýbajúceho prekladu,
      počty, kľúče, balíky a príkazy tie isté; zhrnutie AI sa neprekladá a nesie poznámku, v akom jazyku ho AI napísala;
  (c) anglická inštalácia, slovenský čitateľ: slovenské vety ako pri slovenskej inštalácii;
  (d) analýza staršej verzie (bez „zdroj“) sa ukáže v uloženom znení; história nesie verdikt podľa kľúča;
  (e) správa na Telegram ostáva v jazyku inštalácie."""
import json
import os
import re
from unittest import mock

from tests.test_stroj_aktualizacie import T0, _Zaklad, nasucho, zoznam
from src import i18n
from src.modules import stroj_aktualizacie as A

DIA = re.compile("[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ]")


def bez_zdroja(a):
    return {k: v for k, v in a.items() if k != "zdroj"}


class TJazykCitatela(_Zaklad):
    MENO = "stroj_aktualizacie_jazyk"

    def setUp(self):
        super().setUp()
        self.addCleanup(i18n.nastav_jazyk, None)

    def posledna(self, kod):
        with i18n.v_jazyku(kod):
            return A.stav(self.dir)

    def test_01_slovensky_citatel_vidi_ulozene_znenie(self):
        a = self.analyza(self.ai("Čaká niekoľko opráv."))
        self.assertEqual(a["zdroj"]["jazyk"], "sk"); self.assertEqual(a["zdroj"]["ai_jazyk"], "sk")
        s = self.posledna("sk")
        self.assertEqual(s["posledna"], bez_zdroja(a))                                  # (a) bez poznámky, bez zmeny
        self.assertNotIn("zdroj", json.dumps(s, ensure_ascii=False))

    def test_02_anglicky_citatel_na_slovenskej_instalacii(self):
        self.vystupy["nasucho"] = (0, nasucho(("curl", "libc6", "python3.12"), zadrzane=("nginx",), odstranene=("stary",)))
        sk = self.analyza(self.ai("Čaká niekoľko opráv."))
        self.analyza(teraz=T0 + 120)                                                    # druhá analýza → prvá je v histórii
        en = self.posledna("en")
        p = en["posledna"]
        prva = [h for h in en["historia"] if h["cas"] == sk["cas"][:16]][0]                # história: verdikt podľa kľúča
        self.assertEqual((sk["verdikt"]["kluc"], prva["verdikt"]), ("pozor", "pozor"))
        self.assertEqual(prva["text"], i18n._nacitaj("en")["sluzba"]["texty"]["Pozor, najprv si prečítaj"])
        vsetko = json.dumps(en, ensure_ascii=False)
        self.assertFalse(DIA.search(vsetko), DIA.findall(vsetko))                       # (b) nič slovenské
        self.assertNotIn("[", vsetko.replace("[{", "").replace("[]", "").replace('["', "").replace("[[", "").replace("[0", "").replace("[1", ""))
        # posledná (druhá) analýza: počty, kľúče, balíky a príkazy tie isté ako v uloženej
        ulozena = bez_zdroja(A._posledna(self.dir)[1])
        self.assertEqual((p["verdikt"]["kluc"], p["cakaju"], p["cas"], p["nasucho"]["ok"]), (ulozena["verdikt"]["kluc"], ulozena["cakaju"], ulozena["cas"], ulozena["nasucho"]["ok"]))
        self.assertEqual([(s["kluc"], s["pocet"], [(b["meno"], b["z"], b["na"]) for b in s["baliky"]]) for s in p["skupiny"]],
                         [(s["kluc"], s["pocet"], [(b["meno"], b["z"], b["na"]) for b in s["baliky"]]) for s in ulozena["skupiny"]])
        self.assertEqual([x["prikaz"] for x in p["prikazy"]], [x["prikaz"] for x in ulozena["prikazy"]])
        self.assertEqual((len(p["postup"]), len(p["verdikt"]["dovody"])), (len(ulozena["postup"]), len(ulozena["verdikt"]["dovody"])))
        self.assertNotEqual(p["verdikt"]["text"], ulozena["verdikt"]["text"])
        self.assertIn("2 h ago", p["zoznamy"]["veta"]); self.assertIn("sudo apt update", p["zoznamy"]["veta"])
        self.assertEqual(p["ai"]["dovod"], i18n._nacitaj("en")["sluzba"]["texty"]["AI motor sa pri tomto behu nevolal"])
        with open(A._posledna(self.dir)[0], encoding="utf-8") as f:                       # súbor sa výpisom nemení
            self.assertEqual(json.load(f), A._posledna(self.dir)[1])
        self.assertTrue(DIA.search(json.dumps(ulozena, ensure_ascii=False)))             # uložené ostáva slovensky (jazyk inštalácie)

    def test_03_zhrnutie_ai_sa_nepreklada_ale_nesie_poznamku(self):
        a = self.analyza(self.ai("Čaká niekoľko opráv."))
        p = self.posledna("en")["posledna"]
        self.assertEqual(p["ai"]["text"], a["ai"]["text"])                               # voľný text AI ostáva, ako ho AI napísala
        self.assertEqual(p["ai"]["poznamka"], "The AI wrote this summary in Slovak.")
        self.assertNotIn("poznamka", self.posledna("sk")["posledna"]["ai"])
        with mock.patch("src.ai.jazyk_vystupov.kod", lambda: "en"):   # ai.jazyk_vystupov = en
            b = self.analyza(self.ai("Several fixes are waiting."), teraz=T0 + 60)
        self.assertEqual(b["zdroj"]["ai_jazyk"], "en")
        self.assertEqual(self.posledna("sk")["posledna"]["ai"]["poznamka"], "Zhrnutie napísala AI po anglicky.")
        self.assertNotIn("poznamka", self.posledna("en")["posledna"]["ai"])

    def test_04_anglicka_instalacia_slovensky_citatel(self):
        sk = bez_zdroja(self.analyza(teraz=T0))
        os.unlink(A._posledna(self.dir)[0])
        with mock.patch.object(i18n, "jazyk_instalacie", lambda: "en"):
            en = self.analyza(teraz=T0)
            self.assertFalse(DIA.search(json.dumps(bez_zdroja(en), ensure_ascii=False)))  # uložené anglicky
            self.assertEqual(self.posledna("sk")["posledna"], sk)                         # (c) slovensky ako pri slovenskej inštalácii
            self.assertEqual(self.posledna("en")["posledna"], bez_zdroja(en))
            self.assertIn("System update analysis", A.sprava(en))                                # (e) Telegram v jazyku inštalácie
        with i18n.v_jazyku("en"):
            self.assertEqual(A.sprava(A._posledna(self.dir)[1]), A.sprava(en))

    def test_05_starsia_analyza_v_ulozenom_zneni(self):
        a = self.analyza()
        cesta = A._posledna(self.dir)[0]
        stara = bez_zdroja(a)
        with open(cesta, "w", encoding="utf-8") as f:
            json.dump(stara, f, ensure_ascii=False)
        self.assertEqual(self.posledna("en")["posledna"], stara)                         # (d) bez údajov sa vety zložiť nedajú
        self.analyza(teraz=T0 + 60)
        self.assertEqual(self.posledna("en")["historia"][0]["text"], i18n._nacitaj("en")["sluzba"]["texty"]["Naplánuj si reštart"])
        self.assertEqual(self.posledna("sk")["historia"][0]["text"], "Naplánuj si reštart")

    def test_06_dovody_ako_udaj_v_jazyku_citatela(self):
        self.vystupy = {"zoznam": (0, zoznam("curl", "nginx")), "nasucho": (100, "")}
        a = self.analyza()
        self.assertEqual(a["zdroj"]["nasucho_dovod"], ["príkaz %s skončil chybou (kód %s)", ["apt-get", 100]])
        self.assertIn("príkaz apt-get skončil chybou (kód 100)", a["nasucho"]["veta"])
        p = self.posledna("en")["posledna"]
        self.assertIn("apt-get", p["nasucho"]["veta"]); self.assertIn("100", p["nasucho"]["veta"]); self.assertFalse(DIA.search(p["nasucho"]["veta"]))
        self.vystupy["zoznam"] = (0, "čosi iné\n")
        with i18n.v_jazyku("en"):
            chyba = A.analyzuj(self.dir, teraz=T0 + 60)["error"]
        self.assertFalse(DIA.search(chyba.replace("čosi", "")), chyba)                    # celá veta v jazyku požiadavky (predtým zmes)
        self.vystupy["zoznam"] = (0, zoznam("curl", "nginx"))
        with mock.patch.object(A, "_mtime", lambda c: T0 if c == A.stroj_sken_dopln.SUBOR_RESTART else None):
            r = self.analyza(teraz=T0 + 120)
        self.assertEqual(r["zdroj"]["restart_kvoli"], [])
        self.assertTrue(r["restart_caka"].startswith("Reštart počítača čaká už teraz"))
        self.assertFalse(DIA.search(self.posledna("en")["posledna"]["restart_caka"]))

    # ── 25. 11. 2026 (0.18.8): zhrnutie AI v oboch jazykoch jedným volaním ──
    DVOJ = "[SK]\nČaká 35 aktualizácií, naplánuj si reštart.\n\n[EN]\n35 updates are waiting, plan a restart."

    def test_07_zhrnutie_v_jazyku_citatela_bez_poznamky(self):
        a = self.analyza(self.ai(self.DVOJ))
        self.assertEqual(len(self.zadania), 1)                                              # jedno volanie AI
        self.assertIn("riadok [SK]", self.zadania[0]); self.assertIn("riadok [EN]", self.zadania[0])
        self.assertEqual(a["ai"]["text"], "Čaká 35 aktualizácií, naplánuj si reštart.")    # uložené / Telegram: jazyk výstupov AI (sk)
        self.assertEqual(a["zdroj"]["ai_texty"], {"sk": "Čaká 35 aktualizácií, naplánuj si reštart.", "en": "35 updates are waiting, plan a restart."})
        en, sk = self.posledna("en")["posledna"]["ai"], self.posledna("sk")["posledna"]["ai"]
        self.assertEqual((en["text"], "poznamka" in en), ("35 updates are waiting, plan a restart.", False))
        self.assertEqual(sk, a["ai"])
        self.assertIn("Zhrnutie AI: Čaká 35 aktualizácií", A.sprava(A._posledna(self.dir)[1]))
        self.assertNotIn("[SK]", json.dumps(a, ensure_ascii=False).replace('"ai_texty"', ""))

    def test_08_anglicka_instalacia_ulozene_anglicky(self):
        with mock.patch.object(i18n, "jazyk_instalacie", lambda: "en"), mock.patch("src.ai.jazyk_vystupov.kod", lambda: "en"):
            a = self.analyza(self.ai(self.DVOJ))
            self.assertEqual(a["ai"]["text"], "35 updates are waiting, plan a restart.")
            self.assertIn("AI summary: 35 updates", A.sprava(a))
            self.assertEqual(self.posledna("sk")["posledna"]["ai"]["text"], "Čaká 35 aktualizácií, naplánuj si reštart.")
            self.assertNotIn("poznamka", self.posledna("sk")["posledna"]["ai"])

    def test_09_chybajuca_cast_alebo_bez_znaciek(self):
        a = self.analyza(self.ai("[SK] Čaká niekoľko opráv.\n[EN]   "))                   # anglická časť prázdna → doterajšie správanie
        self.assertEqual(a["zdroj"]["ai_texty"], {"sk": "Čaká niekoľko opráv."})
        p = self.posledna("en")["posledna"]["ai"]
        self.assertEqual((p["text"], p["poznamka"]), ("Čaká niekoľko opráv.", "The AI wrote this summary in Slovak."))
        b = self.analyza(self.ai("[EN]: Several fixes are waiting."), teraz=T0 + 60)       # len druhý jazyk → hlavné znenie z neho
        self.assertEqual((b["ai"]["text"], b["zdroj"]["ai_jazyk"]), ("Several fixes are waiting.", "en"))
        self.assertEqual(self.posledna("sk")["posledna"]["ai"]["poznamka"], "Zhrnutie napísala AI po anglicky.")
        c = self.analyza(self.ai("[SK]\n\n[EN]\n"), teraz=T0 + 120)                          # značky bez textu = prázdna odpoveď
        self.assertEqual((c["ai"]["ok"], c["ai"]["dovod"]), (False, "AI motor vrátil prázdnu odpoveď"))
        self.assertEqual(A.casti("Úvod navyše [SK] a [EN] b [SK] c", "sk"), {"sk": "a", "en": "b"})   # text pred značkou sa zahodí, opakovaná značka nie
        self.assertEqual(A.casti("bez značiek", "en"), {"en": "bez značiek"})
