"""Jazyková vrstva, krok 4b (23. 11. 2026): služba modulu Hardvér a systém – oblasti sluzba_stroj_stav a sluzba_stroj_ukony.

Nad SKUTOČNÝM slovníkom src/i18n/en (cesta A doplnku R2a plánu):
  (a) do súborov skenu sa zapisuje VŽDY slovensky – jazyk požiadavky ani inštalácie zapísané údaje nemení;
  (b) v angličtine nesie každý riadok vyhodnotenia slovenskú identitu a program podľa nej vyberie tie isté riadky a tie isté úkony;
  (c) obrazovka dostane uložený sken v jazyku čitateľa (názov skupiny ostáva slovenský – je to kľúč obrazovky), bez chýbajúceho prekladu;
      sken, ktorý zapísala iná verzia programu, sa ukáže v uloženom slovenskom znení;
  (d) uložený slovenský text (dôvod zo skenu, výsledok overenia) sa pri výpise preloží, neznámy ostáva nezmenený;
  (e) analýza aktualizácií sa ukladá v jazyku inštalácie, pokyn pre AI ostáva slovenský;
  (f) vety a formáty dávajú v slovenčine znak po znaku to isté ako pred prevodom."""
import copy
import json
import os
import re
import shutil
import unittest
from unittest import mock

from tests import helpers
from tests.test_stroj_stav import PRAHY, T0, jednotka, sken
from src import i18n
from src.modules import hlasenia_sken, stroj_akt_pravidla, stroj_aktualizacie, stroj_grafy, stroj_jazyk, stroj_stav, stroj_ukony, stroj_upozornenia, stroj_verzie

DIA = re.compile("[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ]")
GB = 1024 ** 3


def zly_sken():
    """Vymyslený sken, v ktorom je čo najviac vecí zle, nezistených alebo zo starších údajov – prejde čo najviac viet vyhodnotenia."""
    s = sken()
    s["nezistene"] = {"hardver.teplota_c": "počítač snímače teploty takto neposkytuje", "system.zotrvanie": "príkaz loginctl neodpovedal do 5 s",
                      "jednotky.zlyhane": "príkaz systemctl skončil chybou (kód 1)", "ulozisko.velkost_logy": "nezmerané – priečinok sa nestihol prejsť do 5 s",
                      "verzia.zmena": "priečinok inštalácie nie je pod správou verzií", "prihlasenie.centrala": "dátum konca prihlásenia centrály nie je zapísaný v nastaveniach inštalácie"}
    s["identita"].update(typ="notebook", prostredie="kontajner", prostredie_detail="podľa značky kontajnera v súborovom systéme")
    s["hardver"].update(teplota_c=None, pamat_limit_kb=2 * 1024 * 1024, disky=[{"nazov": "sda", "velkost": 500 * GB, "druh": "otočný", "model": None}])
    s["system"].update(zotrvanie=None, sluzby_uctu=False, sluzby_uctu_dovod="program systemctl nie je nainštalovaný", restart_caka=True, beh_s=70 * 86400, cas_synchronizovany=False,
                       aktualizacie={"cakaju": 12, "bezpecnostne": 3, "stav_ts": T0 - 3600, "kontrola_ts": T0 - 9 * 86400, "automaticke": False, "restart_ts": T0 - 20 * 86400,
                                     "restart_kvoli": ["linux-image"], "bezpecnostne_od_ts": T0 - 15 * 86400, "restart_od_ts": T0 - 20 * 86400})
    s["ulozisko"]["body"] = [{"ucely": ["koreň systému", "priečinok inštalácie"], "cesta": "/", "velkost": 100 * GB, "obsadene": 99 * GB, "volne": GB // 2, "percent": 99.5, "inody_volne_pct": 1.0},
                             {"ucely": ["zálohy"], "cesta": "/mnt/z", "sietovy": True}, {"ucely": ["dáta"], "cesta": "/d", "chyba": True}]
    s["ulozisko"]["velkosti"]["logy"] = None
    s["pamat"].update(dostupna_pct=2.0, dostupna_kb=1000, plati_limit=True, swap_pouzite_pct=80.0, zataz15_na_jadro=4.0, zataz=[4.0, 4.0, 4.0])
    s["siet"] = {"port": 8123, "rozsah": "všetky adresy", "pocuva": False}
    s["programy"]["git"] = {"pritomny": False}
    s["programy"]["bun"] = {"pritomny": False}
    s["programy"]["claude"] = {"pritomny": True, "cesta": "/usr/bin/claude", "verzia": "2.1.0"}
    s["jednotky"].update(sluzba=jednotka("jadro-test.service", aktivna="failed"), zlyhane=None,
                         casovace=[jednotka("zaloha-test.timer", posledny_vysledok="exit-code"), jednotka("cistenie-test.timer", aktivna="inactive")])
    s["zalohy"] = {"posledna_ts": T0 - 100 * 3600, "posledna_velkost": 5 * 1024 * 1024, "pocet": 7,
                   "overenie": {"cas_ts": T0 - 86400, "ok": False, "zaloha": "z.db", "zaloha_ts": T0 - 2 * 86400, "sprava": "súbor zálohy sa nedá čítať ako databáza: file is not a database"}}
    s["prihlasenie"] = {"motor": {"plati_do_ts": T0 + 3600, "zapisane_ts": T0 - 86400}, "centrala": {}}
    s["certifikat"] = {"host": "kancelaria.example.test", "port": 443, "rezim": "zapnute",
                       "vysledok": {"ok": False, "plati_do_ts": None, "dovod": "web na vlastnej adrese neodpovedal do 5 s", "cas_ts": T0 - 3600}}
    s["instalacia"] = {"priecinok": "/opt/inst", "koren_produktu": None, "centrala": True}
    s["verzia"] = {"produkt": "9.9.9", "zmena": None}
    return s


def texty(riadok):
    return " | ".join(str(riadok.get(k) or "") for k in ("nazov", "hodnota", "veta", "novsia", "poznamka"))


class TSluzba4b(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.join(helpers.TMP_DIR, "i18n_sluzba_4b")
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.makedirs(self.tmp)
        self.dir = os.path.join(self.tmp, "skeny")
        self.local = {"stroj.priecinok": self.dir, "stroj.jednotky": {"sluzba": "jadro-test.service", "casovace": ["zaloha-test.timer", "cistenie-test.timer"], "zaloha": "zaloha-test.timer"}}

    def _uloz(self, s, jazyk="sk"):
        with i18n.v_jazyku(jazyk):
            return stroj_stav.uloz(s, stroj_stav.nastavenia(self.local), "casovac")

    def _subory(self):
        von = {}
        for koren, _d, mena in os.walk(self.dir):
            for m in mena:
                if m not in ("sken.log", "PROFIL.md"):
                    with open(os.path.join(koren, m), encoding="utf-8") as f:
                        von[m] = f.read()
        return von

    def test_01_subory_skenu_su_slovenske_v_kazdom_jazyku(self):
        for s in (sken, zly_sken):
            self._uloz(s(), "sk")
            sk = self._subory()
            shutil.rmtree(self.dir)
            v = self._uloz(s(), "en")
            self.assertEqual(self._subory(), sk)                       # (a) zapísané údaje sú bajt po bajte rovnaké
            self.assertFalse(DIA.search(v["veta"]), v["veta"])         # veta pre volajúceho je v jeho jazyku
            self.assertNotIn("[", v["veta"] + v["verdikt"]["veta"])
            shutil.rmtree(self.dir)

    def test_02_identita_riadkov_a_tie_iste_ukony(self):
        for s in (sken(), zly_sken()):
            sk = stroj_stav.vyhodnot(s, PRAHY, T0)
            with i18n.v_jazyku("en"):
                en = stroj_stav.vyhodnot(copy.deepcopy(s), PRAHY, T0)
            self.assertEqual([stroj_jazyk.ident(x) for x in en["riadky"]], sk["riadky"])          # (b) slovenská podoba = slovenské vyhodnotenie
            self.assertEqual([x["skupina"] for x in en["riadky"]], [x["skupina"] for x in sk["riadky"]])
            self.assertEqual(en["stav"], sk["stav"])
            self.assertEqual([(u["stav"], u["prikaz"]) for u in en["ukony"]], [(u["stav"], u["prikaz"]) for u in sk["ukony"]])
            self.assertEqual([bool(x.get("prikaz")) for x in en["riadky"]], [bool(x.get("prikaz")) for x in sk["riadky"]])
            for x in en["riadky"]:
                self.assertFalse(DIA.search(texty(x)), texty(x))
                self.assertNotIn("[", texty(x).replace("[upgradable", ""))
            for u in en["ukony"]:
                t = " | ".join(str(u.get(k) or "") for k in ("ukon", "veta", "poznamka"))
                self.assertFalse(DIA.search(t), t)
                self.assertNotIn("[", t)
        with i18n.v_jazyku("en"):
            ver = stroj_stav.verdikt(zly_sken())
        self.assertFalse(DIA.search(ver["veta"] + " ".join(ver["prisposobenia"])), ver)     # aj veta o programe bun z tabuľky stroj_ukony
        self.assertEqual(ver["kod"], stroj_stav.verdikt(zly_sken())["kod"])
        self.assertNotIn("_sk", sk["riadky"][0])                       # v slovenčine riadok pomocné pole nemá

    def test_03_hlasenia_vyberu_tie_iste_riadky(self):
        s = zly_sken()
        with mock.patch.object(hlasenia_sken, "sken_pre_spravu", lambda now=None: {"nastavene": True, "sken": s, "vek_s": 60, "dovod": "", "prahy": PRAHY}):
            for kluc in hlasenia_sken.SEKCIE:
                sk = hlasenia_sken.vysledok(kluc, T0)
                with mock.patch.object(i18n, "jazyk_instalacie", lambda: "en"):
                    en = hlasenia_sken.vysledok(kluc, T0)
                with i18n.v_jazyku("en"):                               # jazyk požiadavky riadky hlásenia nemení – píšu sa v jazyku inštalácie
                    self.assertEqual(hlasenia_sken.vysledok(kluc, T0), sk)
                self.assertEqual((en["status"], len(en["lines"])), (sk["status"], len(sk["lines"])), kluc)
                self.assertEqual([x[:1] if x[:1] in "🔴🟠⚪" else "" for x in en["lines"]], [x[:1] if x[:1] in "🔴🟠⚪" else "" for x in sk["lines"]])
                self.assertFalse(DIA.search("\n".join(en["lines"])), en["lines"])
                self.assertNotIn("[", "\n".join(en["lines"]))

    def test_04_obrazovka_dostane_ulozeny_sken_v_jazyku_citatela(self):
        self._uloz(zly_sken())
        sk = stroj_stav.prehlad(self.local, T0 + 60)
        with i18n.v_jazyku("en"):
            en = stroj_stav.prehlad(self.local, T0 + 60)
        self.assertEqual(json.loads(json.dumps(sk)), sk)
        json.dumps(en)                                                  # (c) žiadne pomocné pole, dá sa odoslať
        self.assertTrue(all("_sk" not in x for x in en["sken"]["riadky"]))
        self.assertEqual([x["skupina"] for x in en["sken"]["riadky"]], [x["skupina"] for x in sk["sken"]["riadky"]])   # kľúč obrazovky ostáva slovenský
        self.assertEqual([x["stav"] for x in en["sken"]["riadky"]], [x["stav"] for x in sk["sken"]["riadky"]])
        self.assertEqual([(u["stav"], u["prikaz"], u.get("analyza")) for u in en["ukony"]], [(u["stav"], u["prikaz"], u.get("analyza")) for u in sk["ukony"]])
        self.assertEqual(en["celkovo"]["stav"], sk["celkovo"]["stav"])
        vidno = [texty(x) for x in en["sken"]["riadky"]] + [" | ".join(str(u.get(k) or "") for k in ("ukon", "veta", "poznamka")) for u in en["ukony"]]
        vidno += [en["celkovo"]["veta"], en["vek"]["veta"], en["vek"]["text"], en["upozornenia"]["veta"], en["overenie_verzii"]["veta"], en["aktualizacie"]["veta"]]
        vidno += en["bez_prav"] + list(en["stav_text"].values()) + [p["nazov"] + " " + str(p["jednotka"]) for p in en["prahy"]]
        vidno += [p["nazov"] for p in (en["grafy"] or {}).get("popisy") or []] + [o["veta"] or "" for o in (en["grafy"] or {}).get("okna") or []]
        for t in vidno:
            self.assertFalse(DIA.search(t), t)
            self.assertNotIn("[", t)
        self.assertEqual([x["nazov"] for x in sk["sken"]["riadky"]][:2], ["Názov počítača", "Účet služby"])
        self.assertIn("Computer", " ".join(x["nazov"] for x in en["sken"]["riadky"]))

    def test_05_sken_inej_verzie_ostava_v_ulozenom_zneni(self):
        self._uloz(sken())
        cesta = os.path.join(self.dir, "posledny.json")
        with open(cesta, encoding="utf-8") as f:
            d = json.load(f)
        d["vyhodnotenie"]["riadky"][0]["veta"] = "Veta zo staršej verzie programu."
        with open(cesta, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        with i18n.v_jazyku("en"):
            en = stroj_stav.prehlad(self.local, T0 + 60)
        self.assertEqual(en["sken"]["riadky"][0]["veta"], "Veta zo staršej verzie programu.")
        self.assertEqual(en["sken"]["riadky"][1]["nazov"], "Účet služby")          # celé vyhodnotenie ostalo slovenské – nič sa nemieša
        self.assertTrue(en["ok"])

    def test_06_ulozeny_text_pri_vypise(self):
        self.assertEqual(stroj_jazyk.ulozeny("príkaz loginctl neodpovedal do 5 s"), "príkaz loginctl neodpovedal do 5 s")      # (f) slovenčina bez zmeny
        with i18n.v_jazyku("en"):
            for sk_text in ("príkaz loginctl neodpovedal do 5 s", "priečinok inštalácie", "len tento počítač", "otočný", "profil zmenený",
                            "miesto na disku sa nedalo prečítať (PermissionError)", "poistka komunikácie správu zamietla (bez dôvodu)", stroj_ukony.AKO_CENTRALA,
                            stroj_upozornenia.AKO_NASTAVIT, stroj_verzie.AKO_NASTAVIT):
                en = stroj_jazyk.ulozeny(sk_text)
                self.assertNotEqual(en, sk_text)
                self.assertFalse(DIA.search(en), en)
                self.assertNotIn("[", en)
            self.assertIn("loginctl", stroj_jazyk.ulozeny("príkaz loginctl neodpovedal do 5 s"))
            self.assertIn("5", stroj_jazyk.ulozeny("príkaz loginctl neodpovedal do 5 s"))
            self.assertIn(stroj_upozornenia.KLUC, stroj_jazyk.ulozeny(stroj_upozornenia.AKO_NASTAVIT))
            for cudzie in ("kvm", "Model X", "úplne neznámy text", "", None, 5):       # (d) čo slovník nepozná, ostáva – nikdy [chýbajúci preklad]
                self.assertEqual(stroj_jazyk.ulozeny(cudzie), cudzie)

    def test_07_porovnavane_texty_sa_neprekladaju(self):
        """Zber skenu a pamäť upozornení nesmú závisieť od jazyka: zdroj týchto súborov vrstvu len označuje (Tx_), nikdy neprekladá."""
        koren = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for subor in ("src/modules/stroj_sken.py", "src/modules/stroj_sken_dopln.py"):
            with open(os.path.join(koren, subor), encoding="utf-8") as f:
                zdroj = f.read()
            self.assertFalse(re.search(r"\bTx[in]?\(", zdroj), subor)
        with i18n.v_jazyku("en"), mock.patch.object(i18n, "jazyk_instalacie", lambda: "en"):
            s = zly_sken()
            self._uloz(s, "en")
            with open(os.path.join(self.dir, "posledny.json"), encoding="utf-8") as f:
                ulozeny = json.load(f)
            veci = stroj_upozornenia.veci(ulozeny)
        self._uloz(zly_sken())
        with open(os.path.join(self.dir, "posledny.json"), encoding="utf-8") as f:
            veci_sk = stroj_upozornenia.veci(json.load(f))
        self.assertTrue(veci_sk)
        self.assertEqual([v["vec"] for v in veci], [v["vec"] for v in veci_sk])             # kľúč pamäte odoslaných = slovenský názov riadku
        self.assertTrue(veci_sk[0]["text"].startswith("🔴 Hardvér a systém: "))
        for v in veci:
            self.assertFalse(DIA.search(v["text"]), v["text"])
            self.assertNotIn("[", v["text"])

    def test_08_analyza_v_jazyku_instalacie_a_pokyn_ai_slovensky(self):
        zoznam = {"libc6": {"z": "2.39-0", "na": "2.39-1", "bezp": True}, "nginx": {"z": "1.24", "na": "1.26", "bezp": False}, "vim": {"z": "9.0", "na": "9.1", "bezp": True}}
        nasucho = {"inst": {}, "odstranene": ["stary"], "zadrzane": ["drzany", "drzany2"], "odlozene": []}
        sk = stroj_akt_pravidla.roztried(zoznam, nasucho)
        with i18n.v_jazyku("en"):
            self.assertEqual(stroj_akt_pravidla.roztried(zoznam, nasucho), sk)             # (e) jazyk požiadavky uloženú analýzu nemení
        with mock.patch.object(i18n, "jazyk_instalacie", lambda: "en"):
            en = stroj_akt_pravidla.roztried(zoznam, nasucho)
            en_bez = stroj_akt_pravidla.roztried({"nginx": zoznam["nginx"], "git": {"z": "1", "na": "2", "bezp": False}}, {"inst": {}, "odstranene": [], "zadrzane": [], "odlozene": []})
        sk_bez = stroj_akt_pravidla.roztried({"nginx": zoznam["nginx"], "git": {"z": "1", "na": "2", "bezp": False}}, {"inst": {}, "odstranene": [], "zadrzane": [], "odlozene": []})
        self.assertEqual((en["verdikt"]["kluc"], en["cakaju"], [s["pocet"] for s in en["skupiny"]]), (sk["verdikt"]["kluc"], sk["cakaju"], [s["pocet"] for s in sk["skupiny"]]))
        self.assertEqual([p["prikaz"] for p in en["prikazy"]], [p["prikaz"] for p in sk["prikazy"]])
        self.assertEqual(len(en["postup"]), len(sk["postup"]))
        self.assertEqual(len(en_bez["postup"]), len(sk_bez["postup"]))
        self.assertIn("brána webu sa reštartuje sama", sk_bez["vypadok"])                 # čo sa reštartuje – z tabuľky, v slovenčine ako pred prevodom
        self.assertIn("nič sa nereštartuje", sk_bez["postup"][-1])
        vsetko = json.dumps([en, en_bez], ensure_ascii=False)
        self.assertFalse(DIA.search(vsetko), DIA.findall(vsetko))
        self.assertNotIn("[", vsetko.replace("[{", "").replace("[]", "").replace('["', "").replace("[[", ""))
        for co, _restart in ((k[1], k[2]) for k in stroj_akt_pravidla.KANCELARIA):
            with i18n.v_jazyku("en"):
                self.assertNotIn("; ", i18n.Tx(co))
        en.update(ai={"ok": False}, cas="2027-01-15 08:00:00")
        zadanie = stroj_aktualizacie.zadanie_ai(en)
        self.assertIn("VERDIKT PRAVIDIEL: Pozor, najprv si prečítaj", zadanie)
        self.assertIn("SKUPINA: Bezpečnostné opravy (2)", zadanie)
        self.assertEqual(zadanie, stroj_aktualizacie.zadanie_ai(dict(sk, ai={"ok": False}, cas="2027-01-15 08:00:00")))

    def test_09_slovencina_znak_po_znaku(self):
        self.assertEqual((stroj_stav.pred(30), stroj_stav.pred(3 * 3600), stroj_stav.pred(5 * 86400)), ("pred chvíľou", "pred 3 h", "pred 5 dní"))
        self.assertEqual((stroj_stav._c(45.04), stroj_stav._c(0.126, 2), stroj_ukony.datum(T0)[-4:].isdigit()), ("45,0", "0,13", True))
        self.assertRegex(stroj_ukony.datum(T0, True), r"^\d{1,2}\. \d{1,2}\. \d{4} \d\d:\d\d$")
        self.assertEqual(stroj_akt_pravidla._balikov(1) + stroj_akt_pravidla._balikov(3) + stroj_akt_pravidla._balikov(7) + stroj_akt_pravidla._balikov(0), "1 balík3 balíky7 balíkov0 balíkov")
        self.assertEqual(stroj_grafy._dni_slovo(1) + stroj_grafy._dni_slovo(2) + stroj_grafy._dni_slovo(5), "deňdnidní")
        with i18n.v_jazyku("en"):
            self.assertEqual((stroj_stav.pred(30), stroj_stav.pred(3 * 3600), stroj_stav.pred(5 * 86400)), ("a moment ago", "3 h ago", "5 days ago"))
            self.assertEqual((stroj_stav._c(45.04), stroj_akt_pravidla._balikov(1), stroj_akt_pravidla._balikov(3)), ("45.0", "1 package", "3 packages"))
            self.assertRegex(stroj_ukony.datum(T0, True), r"^\d{1,2} [A-Z][a-z]{2} \d{4} \d\d:\d\d$")
            self.assertEqual(stroj_ukony.dlazdica({})["text"], "scan is not configured")
        prahy_sk = stroj_stav.prehlad({})["prahy"]
        self.assertEqual(([p["nazov"] for p in prahy_sk][:1], sorted({p["jednotka"] for p in prahy_sk})), (["obsadené miesto na disku"], ["", "%", "GB", "dní", "h", "°C"]))
        with i18n.v_jazyku("en"):
            self.assertEqual(sorted({p["jednotka"] for p in stroj_stav.prehlad({})["prahy"]}), ["", "%", "GB", "days", "h", "°C"])


if __name__ == "__main__":
    unittest.main()
