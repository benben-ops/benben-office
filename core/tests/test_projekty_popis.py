"""Modul Projekty – popis jednou vetou a kľúč pri rovnakých názvoch (19. 11. 2026): popis vo vlastnej evidencii (založenie, úprava,
kontrola dĺžky a znakov), doplnenie stĺpca do existujúcej tabuľky s údajmi, popis z registra, súbor popisov (prednosť, orezanie,
zlý tvar, chýbajúci súbor, len na čítanie, veta len pre správcu), kľúč pri rovnakých názvoch, hľadanie v popise, obrazovky (plná
aj mobilná) vykreslené v programe node. Všetky údaje sú vymyslené."""
import hashlib
import json
import os
import shutil
import subprocess
import unittest
from unittest import mock

from tests import helpers, test_projekty_evidencia as te
from tests.test_projekty import polozka
from tests.projekty_obrazovky_node import SKRIPT
from src import mods
from src.store import db
from src.modules import projekty as pj
from src.api import routes_static

U, B = te.U, te.B


def reg(slug, nazov, typ, popis=None, ucel=""):
    p = polozka(slug, nazov, typ, ucel)
    if popis is not None:
        p["popis"] = popis
    return p


class TPopis(unittest.TestCase):
    # tá istá príprava a pomôcky ako pri vlastnej evidencii (správca U, bežný B, bez registra); trieda sa neberie do modulu menom,
    # aby sa jej testy nespúšťali druhý raz
    setUp, tearDown = te.TEvidencia.setUp, te.TEvidencia.tearDown
    s_registrom, get, post, pridaj, riadky, audit, odmietnute = (getattr(te.TEvidencia, m) for m in ("s_registrom", "get", "post", "pridaj", "riadky", "audit", "odmietnute"))

    def s_popismi(self, obsah, surovo=False):
        self.popisy = os.path.join(self.tmp, "popisy.json")
        with open(self.popisy, "w", encoding="utf-8") as f:
            f.write(obsah if surovo else json.dumps(obsah, ensure_ascii=False))
        p = mock.patch.dict(db.LOCAL_DEFAULTS, {pj.POPISY_KEY: self.popisy})
        p.start(); self.addCleanup(p.stop)

    def zoznam(self, uid=B, stav=""):
        return self.get(uid, "/api/projekty" + (f"?stav={stav}" if stav else "")).js

    def popisy_v_zozname(self, uid=B):
        return {p["kluc"]: p["popis"] for p in self.zoznam(uid)["projekty"]}

    # ── vlastná evidencia ──
    def test_01_popis_vo_vlastnej_evidencii(self):
        p = self.pridaj("obchod", "Obchod", popis="  Predáva tovar cez internet.  ", ucel="technický účel")
        self.assertEqual((p["popis"], p["ucel"]), ("Predáva tovar cez internet.", "technický účel"))
        self.assertEqual(self.riadky()[0]["popis"], "Predáva tovar cez internet.")
        self.assertEqual(self.pridaj("bez-popisu", "Bez popisu")["popis"], "")                               # popis je nepovinný
        self.assertEqual(self.popisy_v_zozname(), {"obchod": "Predáva tovar cez internet.", "bez-popisu": ""})
        self.assertEqual(self.get(B, "/api/projekty/obchod").js["projekt"]["popis"], "Predáva tovar cez internet.")
        h = self.post(U, action="uprav", kluc="obchod", popis="Nová veta o projekte.")
        self.assertEqual((h.code, h.js["bez_zmeny"], h.js["projekt"]["popis"], h.js["projekt"]["ucel"]), (200, False, "Nová veta o projekte.", "technický účel"))
        self.assertEqual(self.audit("prj_uprav"), [(U, "ui", "prj_uprav", "obchod", 1, "popis")])             # do záznamu ide názov poľa, nie veta
        self.assertEqual(self.post(U, action="uprav", kluc="obchod", nazov="Obchod 2").js["projekt"]["popis"], "Nová veta o projekte.")   # neposlaný popis ostáva
        self.assertEqual(self.post(U, action="uprav", kluc="obchod", popis="").js["projekt"]["popis"], "")   # dá sa vyprázdniť
        # kontrola: dĺžka, jeden riadok, znaky – rovnako ako názov; pridlhý text sa odmietne, neoreže
        self.odmietnute(400, "popis: najviac 160 znakov (teraz 161)", action="pridaj", kluc="k", nazov="N", popis="p" * 161)
        self.odmietnute(400, "popis: najviac 160 znakov (teraz 161)", action="uprav", kluc="obchod", popis="p" * 161)
        for viac in ("prvá veta\ndruhá veta", "prvá veta\rdruhá veta", "prvá\r\ndruhá"):
            self.odmietnute(400, "popis: musí byť na jednom riadku", action="pridaj", kluc="k", nazov="N", popis=viac)
            self.odmietnute(400, "popis: musí byť na jednom riadku", action="uprav", kluc="obchod", popis=viac)
        for znak in ("\x00", "\x07", "\t", "\x1b", "\x7f", "\x85", " ", " ", "‮", "⁦", "\ud800"):
            self.odmietnute(400, "popis: obsahuje riadiaci znak", action="pridaj", kluc="k", nazov="N", popis="veta" + znak + "x")
        for zly in (5, 1.5, True, {"a": 1}, ["veta"]):
            self.odmietnute(400, "popis: očakávam text", action="pridaj", kluc="k", nazov="N", popis=zly)
        self.assertEqual(len(self.pridaj("hranica", "Hranica", popis="p" * 160)["popis"]), 160)
        self.assertEqual(self.pridaj("znacky", "Značky", popis="<b>veta</b> & spol.")["popis"], "<b>veta</b> & spol.")   # značky sa uložia ako text
        self.assertEqual([r["kluc"] for r in self.riadky()], ["bez-popisu", "hranica", "obchod", "znacky"])   # nič z odmietnutého sa nezapísalo
        modul, ctx = mods.get("projekty"), {"conn": self.conn, "user_id": U, "settings": {}}                 # to isté cez spoločnú cestu modulov
        self.assertEqual(modul.handle("pridaj", {"kluc": "cez-modul", "nazov": "Cez modul", "popis": "Veta."}, ctx)["projekt"]["popis"], "Veta.")
        self.assertIn("jednom riadku", modul.handle("uprav", {"kluc": "cez-modul", "popis": "a\nb"}, ctx)["error"])

    def test_02_stlpec_sa_doplni_do_existujucej_tabulky(self):
        c = self.conn
        stare = [(s, t) for s, t in pj.STLPCE if s != "popis"]                                                # podoba tabuľky pred popisom
        c.execute("DROP TABLE projekty")
        c.execute("CREATE TABLE projekty (kluc TEXT PRIMARY KEY, " + ", ".join(f"{s} {t}" for s, t in stare) + ")")
        c.execute("INSERT INTO projekty (kluc, nazov, ucel, stav, schopnosti, odkaz, poznamka, zalozil, zalozene, zmenil, zmenene) VALUES "
                  "('stary-a', 'Starý A', 'účel A', 'aktivny', 'vie jedno\nvie druhé', 'https://a.example.com/', 'poznámka A', 'kto@example.test', '2026-01-02 03:04:05', 'kto@example.test', '2026-01-02 03:04:05')")
        c.execute("INSERT INTO projekty (kluc, nazov, stav, stav_pred) VALUES ('stary-b', 'Starý B', 'archiv', 'rutinovy')")
        c.commit()
        pred = self.riadky()
        self.assertNotIn("popis", pred[0])
        ostatne = "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'projekty%' AND name NOT LIKE 'sqlite_autoindex_projekty%' ORDER BY name"
        schema = [tuple(r) for r in c.execute(ostatne)]
        pj.ensure(c); c.commit()
        self.assertEqual([r[1] for r in c.execute("PRAGMA table_info(projekty)")], ["kluc"] + [s for s, _ in stare] + ["popis"])   # stĺpec pribudol na koniec
        self.assertEqual(self.riadky(), [dict(r, popis="") for r in pred])                                    # riadky ostali, popis je prázdny
        self.assertEqual([tuple(r) for r in c.execute(ostatne)], schema)                                      # nič iné sa nezmenilo
        po = [tuple(r) for r in c.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name")]
        for _ in range(2):                                                                                    # opakovaný štart nič nemení
            c.close()
            self.conn = c = helpers.init_db_isolated()
            zmeny = c.total_changes
            pj.ensure(c); mods.get("projekty").init_schema(c)
            self.assertEqual(c.total_changes, zmeny)
            self.assertEqual([tuple(r) for r in c.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name")], po)
            self.assertEqual(self.riadky(), [dict(r, popis="") for r in pred])
        p = self.get(U, "/api/projekty/stary-a").js["projekt"]
        self.assertEqual((p["nazov"], p["popis"], p["ucel"], p["schopnosti"], p["zalozene"]), ("Starý A", "", "účel A", ["vie jedno", "vie druhé"], "2. 1. 2026 03:04"))
        self.assertEqual(self.post(U, action="uprav", kluc="stary-a", popis="Doplnená veta.").js["projekt"]["popis"], "Doplnená veta.")
        self.assertEqual(self.post(U, action="obnov", kluc="stary-b").js["projekt"]["stav"], "rutinovy")      # ostatné akcie nad starším riadkom fungujú
        self.assertEqual(self.pridaj("novy-po", "Nový po doplnení", popis="Veta.")["popis"], "Veta.")
        c.execute("DROP TABLE projekty"); c.commit()                                                          # čerstvá tabuľka má stĺpec hneď
        pj.ensure(c)
        self.assertEqual([r[1] for r in c.execute("PRAGMA table_info(projekty)")], te.STLPCE)
        self.assertIn("popis", te.STLPCE)

    # ── register a súbor popisov ──
    def test_03_popis_z_registra(self):
        dlhy = "slovo " * 40                                                                                  # 240 znakov
        self.s_registrom({"projekty": [reg("reg-a", "Registrový A", "aktivny", "Stará sa o objednávky zákazníkov.", "technický účel A"),
                                       reg("reg-b", "Registrový B", "aktivny"),                              # bez poľa popis
                                       reg("reg-c", "Registrový C", "aktivny", dlhy),
                                       reg("reg-d", "Registrový D", "aktivny", "  prvý riadok\r\n\tdruhý\x00 riadok‮  koniec  "),
                                       reg("reg-e", "Registrový E", "aktivny", ["nie", "text"]), reg("reg-f", "Registrový F", "aktivny", 5),
                                       reg("reg-g", "Registrový G", "aktivny", ""), reg("reg-h", "Registrový H", "aktivny", "p" * 160)]})
        p = self.popisy_v_zozname()
        self.assertEqual((p["reg-a"], p["reg-b"], p["reg-e"], p["reg-f"], p["reg-g"]), ("Stará sa o objednávky zákazníkov.", "", "", "", ""))
        self.assertEqual((len(p["reg-c"]), p["reg-c"][-4:], p["reg-h"]), (pj.MAX_POPIS, "slo…", "p" * 160))   # dlhý sa oreže so znakom …; presne 160 ostáva
        self.assertEqual(p["reg-d"], "prvý riadok druhý riadok koniec")                                      # jeden riadok, bez riadiacich znakov
        d = self.get(B, "/api/projekty/reg-a").js["projekt"]
        self.assertEqual((d["popis"], d["ucel"]), ("Stará sa o objednávky zákazníkov.", "technický účel A"))  # účel ostáva vedľa popisu
        self.assertEqual(self.get(B, "/api/projekty/reg-d").js["projekt"]["popis"], "prvý riadok druhý riadok koniec")
        self.assertEqual(pj.popis_zo_suboru("x" * 159 + " y"), "x" * 159 + "…")
        for nie_text in (None, 5, 1.5, True, [], {}):
            self.assertEqual(pj.popis_zo_suboru(nie_text), "")

    def test_04_subor_popisov(self):
        self.s_registrom({"projekty": [reg("reg-a", "Registrový A", "aktivny", "popis z registra A"), reg("reg-b", "Registrový B", "aktivny", "popis z registra B"),
                                       reg("Reg-Velky", "Registrový s veľkými písmenami", "aktivny"), reg("reg-c", "Registrový C", "archiv")]})
        self.pridaj("vlastny", "Vlastný", popis="popis z formulára")
        admin = lambda: self.zoznam(U)["zdroj"].get("popisy", "")                                             # noqa: E731
        # nastavenie prázdne: popisy z registra; správcovi veta, že súbor popisov sa dá pripojiť; nesprávcovi nič
        with mock.patch.dict(db.LOCAL_DEFAULTS, {pj.POPISY_KEY: ""}):   # výslovne prázdne – nastavenia inštalácie, nad ktorou testy bežia, môžu kľúč mať vyplnený
            self.assertEqual(self.popisy_v_zozname(), {"reg-a": "popis z registra A", "reg-b": "popis z registra B", "Reg-Velky": "", "reg-c": "", "vlastny": "popis z formulára"})
            self.assertIn("dajú doplniť zo súboru popisov", admin()); self.assertIn(pj.POPISY_KEY, admin())
            self.assertNotIn("popisy", self.zoznam(B)["zdroj"])
        # súbor popisov: má prednosť pred registrom; vlastný projekt nemení; kľúč sa porovnáva presne
        self.s_popismi({"reg-a": "  Popis zo súboru A.  ", "reg-c": "d" * 200, "reg-velky": "malými písmenami nesedí", "vlastny": "nesmie prepísať formulár",
                        "nie-je": "projekt s týmto kľúčom nie je", "reg-b": ["nie", "text"], "cislo": 5, "prazdny": "  ", "riadky": "a\nb"})
        with open(self.popisy, "rb") as f:
            odtlacok = hashlib.sha256(f.read()).hexdigest(), os.stat(self.popisy).st_mtime_ns
        p = self.popisy_v_zozname()
        self.assertEqual((p["reg-a"], p["reg-b"], p["Reg-Velky"], p["vlastny"]), ("Popis zo súboru A.", "popis z registra B", "", "popis z formulára"))
        self.assertEqual((len(p["reg-c"]), p["reg-c"][-2:]), (160, "d…"))                                     # cudzí súbor: dlhý popis sa oreže
        self.assertEqual(self.get(B, "/api/projekty/reg-a").js["projekt"]["popis"], "Popis zo súboru A.")
        self.assertEqual(self.get(B, "/api/projekty/vlastny").js["projekt"]["popis"], "popis z formulára")
        v = admin()
        for cast in (self.popisy, pj.POPISY_KEY, "len na čítanie", "popisov: 6.", "Preskočené položky, ktoré nie sú text alebo sú prázdne: 3.", "nie je projekt s tým istým kľúčom: 4."):
            self.assertIn(cast, v, cast)
        b = self.zoznam(B)
        self.assertNotIn("popisy", b["zdroj"]); self.assertNotIn(self.tmp, json.dumps(b, ensure_ascii=False)); self.assertNotIn(pj.POPISY_KEY, json.dumps(b, ensure_ascii=False))
        self.assertEqual(self.post(U, action="uprav", kluc="vlastny", popis="zmenený vo formulári").js["projekt"]["popis"], "zmenený vo formulári")
        self.odmietnute(400, "len na čítanie", action="uprav", kluc="reg-a", popis="pokus o prepis")          # popis projektu z registra sa tu nemení
        with open(self.popisy, "rb") as f:                                                                    # súbor popisov modul nikdy nezapisuje
            self.assertEqual((hashlib.sha256(f.read()).hexdigest(), os.stat(self.popisy).st_mtime_ns), odtlacok)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["popisy.json", "register.json"])

        def zle(cast):                                                                                        # zoznam funguje ďalej, popisy sú z registra, správca vie prečo
            d = self.zoznam(U)
            self.assertEqual((d["ok"], d["zdroj"]["stav"], len(d["projekty"])), (True, "ok", 5))
            self.assertEqual({x["kluc"]: x["popis"] for x in d["projekty"]}["reg-a"], "popis z registra A")
            self.assertIn(cast, d["zdroj"]["popisy"]); self.assertIn("bez popisov z neho", d["zdroj"]["popisy"])
            self.assertIn(self.popisy, d["zdroj"]["popisy"]); self.assertIn(pj.POPISY_KEY, d["zdroj"]["popisy"])
            self.assertNotIn("popisy", self.zoznam(B)["zdroj"])
            self.assertEqual(self.get(B, "/api/projekty/reg-a").js["projekt"]["popis"], "popis z registra A")
            self.assertEqual(self.pridaj("po-" + str(len(self.riadky())), "Zakladanie ide ďalej")["popis"], "")   # pokazený súbor popisov nebráni zakladaniu
            self.conn.execute("DELETE FROM projekty WHERE kluc LIKE 'po-%'"); self.conn.commit()

        for obsah in (["reg-a", "veta"], "text", 5, None, [{"reg-a": "veta"}]):
            self.s_popismi(obsah); zle("má neočakávaný tvar")
        self.s_popismi('{"reg-a": "ve', surovo=True); zle("je poškodený")
        with open(self.popisy, "wb") as f:
            f.write(b"\xff\xfe\x00zle")
        zle("sa nedá prečítať")
        self.s_popismi({"reg-a": "veta", "vypln": "x" * 20000})
        with mock.patch.object(pj, "MAX_SUBOR", os.path.getsize(self.subor) + 100):                           # register sa zmestí, súbor popisov nie
            zle("je priveľký")
        os.remove(self.popisy); zle("sa nenašiel")
        os.mkdir(self.popisy); zle("sa nenašiel"); os.rmdir(self.popisy)
        # nastavenie: len text zo súboru nastavení inštalácie; relatívna cesta = vedľa inštalácie; databáza cestu neurčuje
        for hodnota in ("", "   ", 5, ["x"], None):
            db.LOCAL_DEFAULTS[pj.POPISY_KEY] = hodnota
            self.assertEqual(pj.cesta_popisov(), ""); self.assertIn("dajú doplniť", admin())
        db.LOCAL_DEFAULTS[pj.POPISY_KEY] = "vedla/config/popisy.json"
        self.assertEqual(pj.cesta_popisov(), os.path.join(os.path.dirname(db.BASE_DIR), "vedla/config/popisy.json"))
        db.LOCAL_DEFAULTS[pj.POPISY_KEY] = ""
        self.s_popismi({"reg-a": "veta zo súboru"})
        db.LOCAL_DEFAULTS[pj.POPISY_KEY] = ""
        self.conn.execute("INSERT OR REPLACE INTO settings(user_id, key, value) VALUES (1, ?, ?)", (pj.POPISY_KEY, self.popisy)); self.conn.commit()
        self.assertEqual((pj.cesta_popisov(), self.popisy_v_zozname()["reg-a"]), ("", "popis z registra A"))
        # bez registra sa súbor popisov nečíta a správca o ňom nič nedostane
        db.LOCAL_DEFAULTS[pj.POPISY_KEY] = self.popisy
        db.LOCAL_DEFAULTS[pj.REGISTER_KEY] = ""
        with mock.patch.object(pj, "nacitaj_popisy", side_effect=AssertionError("bez registra sa popisy nečítajú")):
            d = self.zoznam(U)
        self.assertEqual(([x["kluc"] for x in d["projekty"]], "popisy" in d["zdroj"]), (["vlastny"], False))
        with open(os.path.join(db.BASE_DIR, "config", "local-defaults.example.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)[pj.POPISY_KEY], "")                                                 # vzor nastavení má kľúč prázdny

    # ── rovnaké názvy ──
    def test_05_kluc_pri_rovnakych_nazvoch(self):
        self.s_registrom({"projekty": [reg("sklad-reg", "SKLAD", "aktivny"), reg("web-reg", "Web", "aktivny"), reg("web-stary", "Web", "archiv"),
                                       reg("jediny", "Jediný názov", "aktivny")]})
        self.pridaj("sklad-vlastny", "Sklad", stav="aktivny"); self.pridaj("sklad-treti", " sklad ", stav="novy"); self.pridaj("iny", "Iný")
        ukaz = lambda stav="": {p["kluc"]: p["ukaz_kluc"] for p in self.zoznam(B, stav)["projekty"]}          # noqa: E731
        self.assertEqual(ukaz(), {"sklad-reg": True, "sklad-vlastny": True, "sklad-treti": True, "web-reg": True, "web-stary": True, "jediny": False, "iny": False})
        self.assertEqual(ukaz("aktivny"), {"sklad-reg": True, "sklad-vlastny": True, "web-reg": False, "jediny": False})   # posudzuje sa zobrazený zoznam
        self.assertEqual(ukaz("novy"), {"sklad-treti": False, "iny": False})
        self.assertEqual(ukaz("archiv"), {"web-stary": False})
        self.post(U, action="uprav", kluc="sklad-vlastny", nazov="Sklad náhradných dielov"); self.post(U, action="uprav", kluc="sklad-treti", nazov="Tretí")
        self.assertEqual(ukaz()["sklad-reg"], False)                                                          # po premenovaní už kľúč netreba

    # ── obrazovky ──
    def test_06_obrazovky_v_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        zly = 'Predáva <b onclick="x()">tovar</b> & "služby" fialovým slonom.'
        self.s_registrom({"projekty": [reg("reg-a", "Registrový A", "aktivny", "Stará sa o objednávky zákazníkov.", "technický účel registra"),
                                       reg("sklad-reg", "SKLAD", "aktivny", "Sklad z registra."), reg("bez-popisu", "Bez popisu", "udrziavany", None, "len technický účel")]})
        self.s_popismi({"reg-a": "Veta zo súboru popisov."})
        self.pridaj("vlastny-a", "Vlastný A", stav="aktivny", popis=zly, ucel="technický účel vlastného")
        self.pridaj("sklad-vlastny", "Sklad", stav="novy")
        prazdne = {"spravca": {"ok": True, "projekty": [], "filtre": [{"kluc": "vsetky", "nazov": "Všetky", "pocet": 0}], "zdroj": {"stav": "nenastaveny", "veta": ""},
                               "prazdna_veta": pj.BEZ_PROJEKTOV, "smie_zapisovat": True, "stavy": []}}
        prazdne["bezny"] = dict(prazdne["spravca"], smie_zapisovat=False)
        udaje = {"prazdne": prazdne, "zoznam": {"spravca": self.zoznam(U), "bezny": self.zoznam(B)}, "hladaj": ["SLONOM", "zákazníkov", "súboru popisov", "technický účel", "nič také"],
                 "detail": {k: {"spravca": self.get(U, f"/api/projekty/{k}?zdroj={z}").js, "bezny": self.get(B, f"/api/projekty/{k}?zdroj={z}").js}
                            for k, z in (("vlastny-a", "vlastny"), ("reg-a", "register"))}}
        r = subprocess.run([node, "-e", SKRIPT], input=json.dumps(udaje, ensure_ascii=False),
                           capture_output=True, text=True, timeout=60, env=dict(os.environ, UI=routes_static.UI_DIR))
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        o = json.loads(r.stdout)
        p, m = o["plna"], o["mobil"]
        bezpecny = "Predáva &lt;b onclick=&quot;x()&quot;&gt;tovar&lt;/b&gt; &amp; &quot;služby&quot; fialovým slonom."
        for kto in ("spravca", "bezny"):
            z = p["zoznam_" + kto]
            # popis pod názvom; kde popis nie je, neukáže sa nič – ani účel, ani náhradná veta
            self.assertIn('<b>Registrový A</b><small class="prj-popis">Veta zo súboru popisov.</small>', z)
            self.assertIn(f'<b>Vlastný A</b><small class="prj-popis">{bezpecny}</small>', z); self.assertNotIn("<b onclick", z)
            self.assertIn("<b>Bez popisu</b></span>", z)
            for cast in ("technický účel", "účel nie je vyplnený", "Stará sa o objednávky"):
                self.assertNotIn(cast, z, cast)
            # kľúč malým písmom len pri rovnakých názvoch
            self.assertIn('<b>SKLAD</b><small class="prj-kluc">kľúč: sklad-reg</small><small class="prj-popis">Sklad z registra.</small>', z)
            self.assertIn('<b>Sklad</b><small class="prj-kluc">kľúč: sklad-vlastny</small></span>', z)
            self.assertEqual(z.count('class="prj-kluc"'), 2)
            self.assertIn("Hľadať v názve, popise a účele", z)
            # detail: popis hneď pod názvom, účel nižšie
            d = p["detail_vlastny-a_" + kto]
            self.assertLess(d.index("<h2>Vlastný A"), d.index(f'<div class="prj-popis-d">{bezpecny}</div>'))
            self.assertLess(d.index('class="prj-popis-d"'), d.index("technický účel vlastného")); self.assertNotIn("<b onclick", d)
            d = p["detail_reg-a_" + kto]
            self.assertIn('<div class="prj-popis-d">Veta zo súboru popisov.</div>', d); self.assertIn("technický účel registra", d)
        self.assertIn("popisy projektov z registra sa čítajú zo súboru", p["zoznam_spravca"]); self.assertIn(self.popisy, p["zoznam_spravca"])   # veta o súbore popisov len správcovi
        self.assertNotIn("popisy.json", p["zoznam_bezny"]); self.assertNotIn(pj.POPISY_KEY, p["zoznam_bezny"])
        # hľadanie hľadá aj v popise (bez ohľadu na veľkosť písmen)
        h = o["hladaj"]
        self.assertEqual((h["SLONOM"].count("prj-row"), "Vlastný A" in h["SLONOM"]), (1, True))
        self.assertEqual((h["súboru popisov"].count("prj-row"), "Registrový A" in h["súboru popisov"]), (1, True))
        self.assertIn("Hľadaniu nič nevyhovuje.", h["zákazníkov"])                                           # popis z registra prekryl súbor popisov – v zozname nie je
        self.assertEqual(h["technický účel"].count("prj-row"), 3); self.assertIn("Hľadaniu nič nevyhovuje.", h["nič také"])
        # formulár: pole popisu hneď pod názvom, jeden riadok, najviac 160 znakov, s vetou, kde sa ukazuje; úprava ho predvyplní
        f = p["form_novy"]
        self.assertLess(f.index('data-prj-pole="nazov"'), f.index('data-prj-pole="popis"')); self.assertLess(f.index('data-prj-pole="popis"'), f.index('data-prj-pole="stav"'))
        self.assertIn('<span>Popis jednou vetou</span><input class="prj-in" data-prj-pole="popis" maxlength="160" value="">', f)
        self.assertIn("ukazuje sa v zozname pod názvom", f); self.assertIn("nepovinné", f)
        self.assertIn(f'data-prj-pole="popis" maxlength="160" value="{bezpecny}"', p["form_uprav"])
        self.assertEqual(o["odoslane"]["popis"], "Popis z formulára"); self.assertIn('value="Popis z formulára"', p["form_chyba"])
        # mobil: to isté – popis pod názvom, kľúč len pri rovnakých názvoch, účel v zozname nie je; text ide na stránku ako text
        for kto in ("spravca", "bezny"):
            z = m["zoznam_" + kto]
            for cast in ("Registrový A Veta zo súboru popisov.", "Vlastný A " + zly, "SKLAD kľúč: sklad-reg Sklad z registra.", "Sklad kľúč: sklad-vlastny"):
                self.assertIn(cast, z, (kto, cast))
            self.assertEqual(z.count("kľúč: "), 2)
            for cast in ("technický účel", "účel nie je vyplnený", "popisy.json", pj.POPISY_KEY):
                self.assertNotIn(cast, z, (kto, cast))
            d = m["detail_vlastny-a_" + kto]
            self.assertTrue(d.startswith("Vlastný A " + zly), d[:120]); self.assertIn("technický účel vlastného", d)
            self.assertTrue(m["detail_reg-a_" + kto].startswith("Registrový A Veta zo súboru popisov."))
        self.assertEqual(o["mobil_znacky"], [])


if __name__ == "__main__":
    unittest.main()
