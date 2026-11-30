"""Modul Projekty – čítanie registra zo súboru (19. 11. 2026, krok 1; vlastná evidencia a zápisy: test_projekty_evidencia.py): register zo súboru (dobrý tvar, neznáme polia, zlý tvar, chýbajúci súbor, bez
nastavenia), zakázané polia sa nedostanú do výstupu, filtre, detail, veta o centrále (s centrálou / bez), oprávnenia, odkaz na panel,
synchronizácia evidencie modulov zachová existujúci riadok aj pridelenie, dlaždica Portálu. Register je vždy vymyslený dočasný súbor."""
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from tests import helpers
from src import mods
from src.store import db
from src.modules import auth, centrala, centrala_instalacia as ci, centrala_zapnutie as cz, centrala_zhrnutie, portal, projekty as pj
from src.api import routes_projekty as rp, routes_static

PRIDELENIA = "SELECT user_id, module_key, granted, granted_at FROM user_modules WHERE module_key != 'msg' ORDER BY 1, 2"   # msg prideľuje štart služby správcovi sám
U, B = 1, 2                                    # správca, bežný používateľ
TAJNE = "TAJNE-NESMIE-VON"                     # značka v poliach, ktoré sa do výstupu nesmú dostať
POVOLENE = {"kluc", "nazov", "popis", "stav", "stav_nazov", "ucel", "rutiny", "zdroj"}


def polozka(slug, nazov, typ, ucel="", rutiny=None):
    return {"slug": slug, "nazov": nazov, "typ": typ, "ucel": ucel, "rutiny": rutiny or [],
            "cesta": f"/{TAJNE}/priecinok/{slug}", "kontakty": {"osoba": TAJNE + "@example.test"}, "zakazy": [TAJNE + " zákaz"],
            "rozpocet": {"limit": TAJNE}, "agent": {"subor": TAJNE}, "sessions_dir": TAJNE, "nezname_pole": {"hlboko": [TAJNE]}}


REGISTER = {"verzia": 3, "zakazy_globalne": [TAJNE], "rozpocet": {"x": TAJNE}, "projekty": [
    polozka("ukazka-a", "Ukážka A", "aktivny", "prvý ukážkový projekt",
            [{"nazov": "ranná kontrola", "cas": "07:00", "model": TAJNE, "spusta": TAJNE, "vystup": TAJNE}, {"nazov": "", "cas": "x"}, "nie je slovník"]),
    polozka("ukazka-b", "Ukážka B", "udrziavany", "druhý ukážkový projekt"),
    polozka("ukazka-c", "Ukážka C", "archiv"),
    polozka("ukazka-d", "Ukážka D", "aktivny", "o fialovom slonovi"),
    polozka("ukazka-e", "", "nieco-nove"),
]}


class H:
    """Náhrada obsluhy požiadavky: prihlásený používateľ, adresa; odpovede sa zbierajú."""

    def __init__(self, uid, path):
        self.uid, self.path, self.out = uid, path, []

    def _auth_user(self):
        return {"id": self.uid}

    def _send(self, body, ctype, code=200, extra_headers=None):
        self.out.append((body, code))

    @property
    def js(self):
        return json.loads(self.out[-1][0])

    @property
    def code(self):
        return self.out[-1][1]


class TProjekty(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("projekty")
        self.conn = helpers.init_db_isolated()
        self.tmp = tempfile.mkdtemp(prefix="prj-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conn.execute("INSERT INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (B, "Bežný", "bezny@example.test", "x"))
        self.conn.execute("DELETE FROM user_modules")
        self.conn.execute("UPDATE users SET role='admin' WHERE id=?", (U,))
        self.conn.commit()
        self.subor = os.path.join(self.tmp, "register.json")
        self.zapis(REGISTER)
        p = mock.patch.dict(db.LOCAL_DEFAULTS, {pj.REGISTER_KEY: self.subor})
        p.start(); self.addCleanup(p.stop)
        db.LOCAL_DEFAULTS.pop(pj.PANEL_KEY, None)
        p2 = mock.patch.dict(db.APP_DEFAULTS, {ci.KEY: ""})          # predvolene: inštalácia bez centrály
        p2.start(); self.addCleanup(p2.stop)

    def tearDown(self):
        self.conn.close()

    def zapis(self, obsah, surovo=False):
        with open(self.subor, "w", encoding="utf-8") as f:
            f.write(obsah if surovo else json.dumps(obsah, ensure_ascii=False))

    def odtlacok(self):
        with open(self.subor, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest(), os.stat(self.subor).st_mtime_ns

    def prideleny(self, uid):
        self.conn.execute("UPDATE modules SET enabled=1 WHERE key='projekty'")
        self.conn.execute("INSERT OR REPLACE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,'projekty',1,'')", (uid,))
        self.conn.commit()

    def get(self, uid, path):
        h = H(uid, path)
        self.assertTrue(rp.handle_get(h, path.split("?", 1)[0]))
        return h

    def bez_registra(self):
        db.LOCAL_DEFAULTS.pop(pj.REGISTER_KEY, None)

    def s_centralou(self, okno, rezim):
        for p in (mock.patch.dict(db.APP_DEFAULTS, {ci.KEY: "okno-test"}), mock.patch.object(centrala, "okno", lambda: {"stav": okno}),
                  mock.patch.object(cz, "stav", lambda o=None: {"rezim": rezim, "riadky": [], "veta": ""})):
            p.start(); self.addCleanup(p.stop)

    # ── evidencia modulu a zapojenie ──
    def test_01_modul_v_evidencii(self):
        man = mods.manifest("projekty")
        self.assertEqual((man["key"], man["name"], man["nav"]), ("projekty", "Projekty", {"ic": "🧭", "label": "Projekty"}))
        self.assertEqual(self.conn.execute("SELECT enabled FROM modules WHERE key='projekty'").fetchone()["enabled"], 0)   # nový modul vzniká vypnutý
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM user_modules WHERE module_key='projekty'").fetchone()[0], 0)   # a nikomu pridelený
        self.assertEqual(routes_static.STATIC["/projekty.js"][0], "projekty.js")
        with open(os.path.join(routes_static.UI_DIR, "projekty.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("'/api/projekty'", js)                                         # zápisy idú na jedinú cestu modulu
        self.assertEqual(man["version"], "3")

    # ── čítanie registra ──
    def test_02_dobry_tvar_a_zakazane_polia(self):
        self.prideleny(U); self.prideleny(B)
        pred = self.odtlacok()
        h = self.get(U, "/api/projekty")
        d = h.js
        self.assertEqual((h.code, d["ok"], d["stav"]), (200, True, "vsetky"))
        self.assertEqual([p["kluc"] for p in d["projekty"]], ["ukazka-a", "ukazka-d", "ukazka-b", "ukazka-c", "ukazka-e"])   # podľa stavu, potom názvu
        a = d["projekty"][0]
        self.assertEqual(set(a), (POVOLENE - {"rutiny"}) | {"n_rutin", "ukaz_kluc"})
        self.assertEqual((a["nazov"], a["stav"], a["stav_nazov"], a["ucel"], a["n_rutin"], a["zdroj"]),
                         ("Ukážka A", "aktivny", "aktívny", "prvý ukážkový projekt", 1, "register"))
        e = d["projekty"][-1]
        self.assertEqual((e["nazov"], e["stav"], e["stav_nazov"]), ("ukazka-e", "ine", "iný"))      # bez názvu = kľúč; neznámy stav = iný
        z = d["zdroj"]
        self.assertEqual((z["stav"], z["pocet"], z["preskocene"]), ("ok", 5, 0))
        self.assertIn("len na čítanie", z["veta"]); self.assertIn(z["zmenene"], z["veta"]); self.assertIn("projektov: 5", z["veta"])
        self.assertEqual((d["evidencia"], d["oznacit_zdroj"], d["rovnake_kluce"]), ({"pocet": 0, "veta": ""}, True, []))
        self.assertNotIn("cesta", z)
        self.assertIn(self.subor, z["spravca"]); self.assertIn(pj.REGISTER_KEY, z["spravca"])       # cestu a názov nastavenia vidí len správca
        zb = self.get(B, "/api/projekty").js["zdroj"]
        self.assertNotIn("spravca", zb); self.assertNotIn(self.tmp, json.dumps(zb, ensure_ascii=False))
        # do výstupu sa nedostane nič okrem povolených polí – ani v zozname, ani v detaile, ani cez spoločnú cestu modulov
        det = self.get(B, "/api/projekty/ukazka-a").js
        self.assertEqual(set(det["projekt"]), POVOLENE)
        modul = mods.get("projekty")
        ctx = {"conn": self.conn, "user_id": B, "settings": {}}
        vsetko = json.dumps([d, det, self.get(B, "/api/projekty").js, modul.handle("zoznam", {}, ctx), modul.handle("detail", {"kluc": "ukazka-a"}, ctx)], ensure_ascii=False)
        self.assertNotIn(TAJNE, vsetko)
        for zakazane in ('"cesta"', "kontakty", "zakazy", "rozpocet", "sessions_dir", "nezname_pole", "agent"):
            self.assertNotIn(zakazane, vsetko)
        # nič sa nezapísalo: súbor registra je bajt po bajte rovnaký a nezmenil sa mu čas
        self.assertEqual(pred, self.odtlacok())
        self.assertEqual(os.listdir(self.tmp), ["register.json"])

    def test_03_filtre(self):
        self.prideleny(U)
        d = self.get(U, "/api/projekty").js
        self.assertEqual([(f["kluc"], f["nazov"], f["pocet"]) for f in d["filtre"]],
                         [("vsetky", "Všetky", 5), ("aktivny", "Aktívne", 2), ("udrziavany", "Udržiavané", 1), ("rutinovy", "Rutinové", 0),
                          ("novy", "Nové", 0), ("archiv", "Archív", 1), ("ine", "Iné", 1)])
        d = self.get(U, "/api/projekty?stav=aktivny").js
        self.assertEqual(([p["kluc"] for p in d["projekty"]], d["stav"]), (["ukazka-a", "ukazka-d"], "aktivny"))
        self.assertEqual(d["filtre"][0]["pocet"], 5)                                 # počty filtrov sú vždy z celého zoznamu
        self.assertEqual([p["kluc"] for p in self.get(U, "/api/projekty?stav=archiv").js["projekty"]], ["ukazka-c"])
        self.assertEqual(self.get(U, "/api/projekty?stav=rutinovy").js["projekty"], [])
        self.assertEqual([p["kluc"] for p in self.get(U, "/api/projekty?stav=vsetky").js["projekty"]], [p["kluc"] for p in self.get(U, "/api/projekty").js["projekty"]])
        h = self.get(U, "/api/projekty?stav=hocico")
        self.assertEqual((h.code, h.js["ok"]), (400, False))
        self.zapis({"projekty": [polozka("ukazka-a", "Ukážka A", "aktivny")]})
        self.assertNotIn("ine", [f["kluc"] for f in self.get(U, "/api/projekty").js["filtre"]])   # filter „Iné“ len keď má čo ukázať

    def test_04_detail(self):
        self.prideleny(B)
        h = self.get(B, "/api/projekty/ukazka-a")
        self.assertEqual(h.code, 200)
        p = h.js["projekt"]
        self.assertEqual(p["rutiny"], [{"nazov": "ranná kontrola", "cas": "07:00"}])   # z rutiny len názov a čas; bez názvu a neslovník preč
        self.assertEqual((p["kluc"], p["nazov"], p["stav_nazov"], p["ucel"]), ("ukazka-a", "Ukážka A", "aktívny", "prvý ukážkový projekt"))
        self.assertEqual(self.get(B, "/api/projekty/ukazka-c").js["projekt"]["rutiny"], [])
        for zly in ("neexistuje", "..%2F..%2Fetc", "a b", ""):
            h = self.get(B, "/api/projekty/" + zly)
            self.assertEqual((h.code, h.js["ok"]), (404, False))
        modul, ctx = mods.get("projekty"), {"conn": self.conn, "user_id": B, "settings": {}}
        self.assertEqual(modul.handle("detail", {"kluc": "ukazka-b"}, ctx)["projekt"]["nazov"], "Ukážka B")
        self.assertEqual(modul.handle("detail", {"kluc": ["x"]}, ctx), {"ok": False, "error": "projekt neexistuje"})
        self.assertEqual(modul.handle("zoznam", {"stav": "hocico"}, ctx)["ok"], False)
        for zapis in ("pridaj", "uprav", "archivuj", "obnov", "zmaz"):
            self.assertEqual(modul.handle(zapis, {"kluc": "ukazka-a", "nazov": "x"}, ctx),
                             {"ok": False, "error": "projekty smie zakladať a upravovať len správca"})   # nesprávca nezapisuje ani cez spoločnú cestu modulov

    def test_05_zly_tvar_chybajuci_subor_bez_nastavenia(self):
        self.prideleny(U); self.prideleny(B)

        def stav():
            d = self.get(U, "/api/projekty")
            self.assertEqual((d.code, d.js["ok"], d.js["projekty"]), (200, True, []))    # nikdy pád ani chybový kód – veta na obrazovke
            self.assertEqual(self.get(U, "/api/projekty/ukazka-a").code, 404)
            return d.js["zdroj"]["stav"], d.js["zdroj"]["veta"]

        os.remove(self.subor)
        self.assertEqual(stav(), ("necitatelny", "Súbor so zoznamom projektov sa nenašiel – projekty z neho sa nedajú zobraziť."))
        os.mkdir(self.subor)                                                         # priečinok namiesto súboru
        self.assertEqual(stav()[0], "necitatelny")
        os.rmdir(self.subor)
        self.zapis('{"projekty": [', surovo=True)
        self.assertEqual(stav()[0], "zly_tvar"); self.assertIn("poškodený", stav()[1])
        with open(self.subor, "wb") as f:
            f.write(b"\xff\xfe\x00zle")
        self.assertEqual(stav()[0], "necitatelny")
        for obsah in ({"projekty": "text"}, {"ine": []}, "text", 5, None, {"projekty": {"a": 1}}):
            self.zapis(obsah)
            s = stav()
            self.assertEqual(s[0], "zly_tvar", obsah); self.assertIn("neočakávaný tvar", s[1])
        self.zapis(REGISTER)
        with mock.patch.object(pj, "MAX_SUBOR", 10):
            self.assertEqual(stav()[0], "necitatelny"); self.assertIn("priveľký", stav()[1])
        self.assertNotIn("spravca", self.get(B, "/api/projekty").js["zdroj"])
        # priamo zoznam je tiež platný tvar; položky bez platného kľúča a opakované kľúče sa preskočia a spočítajú
        self.zapis([polozka("ukazka-a", "Ukážka A", "novy"), polozka("ukazka-a", "Druhá s tým istým kľúčom", "novy"), polozka("zlý kľúč", "X", "novy"),
                    {"nazov": "bez kľúča"}, {"slug": 5}, "text", None, polozka("ukazka-f", ["nie text"], ["nie text"], {"nie": "text"}, "nie zoznam")])
        d = self.get(U, "/api/projekty").js
        self.assertEqual(([(p["kluc"], p["nazov"], p["stav"], p["ucel"], p["n_rutin"]) for p in d["projekty"]], d["zdroj"]["pocet"], d["zdroj"]["preskocene"]),
                         ([("ukazka-a", "Ukážka A", "novy", "", 0), ("ukazka-f", "ukazka-f", "ine", "", 0)], 2, 6))
        self.assertIn("Preskočené", d["zdroj"]["veta"])
        # bez nastavenia a bez vlastných projektov: pravdivá veta, žiadny sľub navyše; názov nastavenia len v pomocnej vete pre správcu
        self.bez_registra()
        for hodnota in (None, "", "   ", 5, ["x"]):
            if hodnota is not None:
                db.LOCAL_DEFAULTS[pj.REGISTER_KEY] = hodnota
            d = self.get(U, "/api/projekty").js
            self.assertEqual((d["projekty"], d["zdroj"]["stav"], d["zdroj"]["veta"], d["zdroj"]["spravca"]), ([], "nenastaveny", "", pj.BEZ_ZOZNAMU_SPRAVCA))
            self.assertEqual((d["prazdna_veta"], d["smie_zapisovat"], d["oznacit_zdroj"]), ("Projekty tu zatiaľ nie sú.", True, False))
            self.assertEqual([f["pocet"] for f in d["filtre"]], [0] * 6)
            b = self.get(B, "/api/projekty").js
            self.assertEqual((b["zdroj"], b["centrala"]["veta"], b["smie_zapisovat"]), ({"stav": "nenastaveny", "veta": ""}, pj.BEZ_CENTRALY, False))
        self.assertNotIn(pj.REGISTER_KEY, pj.BEZ_PROJEKTOV)
        for subor in ("src/modules/projekty.py", "ui/projekty.js", "ui/m/m_projekty.js"):      # sľub z kroku 1 je preč – zakladanie už je
            with open(os.path.join(db.BASE_DIR, subor), encoding="utf-8") as f:
                self.assertNotIn("ďalšej verzii", f.read(), subor)

    def test_06_cesta_registra(self):
        self.assertEqual(pj.cesta_registra(), self.subor)                             # absolútna cesta ostáva
        db.LOCAL_DEFAULTS[pj.REGISTER_KEY] = "vedla/config/register.json"
        self.assertEqual(pj.cesta_registra(), os.path.join(os.path.dirname(db.BASE_DIR), "vedla/config/register.json"))   # relatívna = vedľa inštalácie
        self.bez_registra()
        self.assertEqual(pj.cesta_registra(), "")
        self.conn.execute("INSERT OR REPLACE INTO settings(user_id, key, value) VALUES (1, ?, ?)", (pj.REGISTER_KEY, self.subor)); self.conn.commit()
        self.assertEqual(pj.cesta_registra(), "")                                    # nastavenie v databáze cestu NEurčuje (len súbor inštalácie)

    # ── centrála ──
    def test_07_centrala_bez_a_s(self):
        self.prideleny(B)
        with mock.patch.object(centrala, "okno", side_effect=AssertionError("bez centrály sa okno nezisťuje")):
            c = self.get(B, "/api/projekty").js["centrala"]
        self.assertEqual(c, {"ma": False, "ton": "neviem", "stit": "nemá", "veta": "Táto inštalácia centrálu nemá."})
        self.s_centralou("bezi", cz.MIMO)
        c = self.get(B, "/api/projekty").js["centrala"]
        self.assertEqual((c["ma"], c["ton"], c["stit"]), (True, "ok", "beží"))
        self.assertEqual(c["veta"], "Centrála beží – spustená mimo balíka zapnutia.")      # len stav; dodatok karty Centrála o zapínaní sem nepatrí
        self.assertIn("odtiaľto sa nezapína ani nevypína", centrala_zhrnutie.MIMO_VETA)    # text karty Centrála ostal
        self.assertEqual(set(c), {"ma", "ton", "stit", "veta"})                      # len jedna veta – podrobnosti ostávajú na karte Centrála

    def test_08_centrala_dalsie_polohy(self):
        self.s_centralou("nebezi", cz.MIMO)
        c = pj.centrala_veta()
        self.assertEqual((c["ma"], c["ton"], c["stit"]), (True, "pozor", "nebeží")); self.assertIn("nebeží", c["veta"])
        self.assertNotIn("odtiaľto", c["veta"]); self.assertTrue(c["veta"].endswith("."))
        with mock.patch.object(centrala, "okno", lambda: {"stav": "nezname"}):
            self.assertEqual((pj.centrala_veta()["ton"], pj.centrala_veta()["stit"]), ("neviem", "neznáme"))
        with mock.patch.object(centrala, "okno", lambda: {"stav": "bezi"}), mock.patch.object(cz, "stav", lambda o=None: {"rezim": cz.BALIK, "riadky": []}):
            self.assertEqual(pj.centrala_veta()["veta"], "Centrála beží.")
        with mock.patch.object(cz, "stav", side_effect=RuntimeError("x")):           # chyba zisťovania nezhodí zoznam projektov
            self.assertEqual(pj.centrala_veta(), {"ma": None, "ton": "neviem", "stit": "neznáme", "veta": pj.CENTRALA_NEZISTENA})
            self.prideleny(U)
            d = self.get(U, "/api/projekty").js
            self.assertEqual((d["ok"], len(d["projekty"]), d["centrala"]["veta"]), (True, 5, pj.CENTRALA_NEZISTENA))

    # ── oprávnenia ──
    def test_09_opravnenia(self):
        for cesta in ("/api/projekty", "/api/projekty?stav=aktivny", "/api/projekty/ukazka-a"):
            for uid in (U, B):                                                       # ani správca nemá modul bez pridelenia
                h = self.get(uid, cesta)
                self.assertEqual((h.code, h.js), (403, {"ok": False, "error": "modul Projekty nie je pridelený"}))
        self.prideleny(B)
        self.assertEqual(self.get(B, "/api/projekty").code, 200)                      # číta každý, komu je modul pridelený
        self.assertEqual(self.get(U, "/api/projekty").code, 403)
        self.conn.execute("UPDATE modules SET enabled=0 WHERE key='projekty'"); self.conn.commit()
        self.assertEqual(self.get(B, "/api/projekty").code, 403)                      # vypnutý modul nečíta nikto
        self.assertFalse(rp.handle_get(H(B, "/api/ine"), "/api/ine")); self.assertFalse(rp.handle_get(H(B, "/api/projektyx"), "/api/projektyx"))

    # ── odkaz na podrobný panel ──
    def test_10_panel(self):
        self.prideleny(B)
        self.assertIsNone(self.get(B, "/api/projekty").js["panel"])                   # bez nastavenia sa odkaz neukáže
        for hodnota, cakane in (("https://panel.example.com/", {"url": "https://panel.example.com/"}), ("/panel", {"url": "/panel"}),
                                ({"url": "http://panel.example.com/x"}, {"url": "http://panel.example.com/x"}),
                                ({"port": 3000, "cesta": "/stav"}, {"port": 3000, "cesta": "/stav"}), ({"port": "3000"}, {"port": 3000, "cesta": "/"}),
                                ("", None), ("javascript:alert(1)", None), ("//zly.example.com/", None), ({"port": "abc"}, None), ({"port": 0}, None),
                                ({"port": 70000}, None), ({"port": 3000, "cesta": "//x"}, None), ({"port": 3000, "cesta": "x"}, None), ({}, None), (5, None), (["x"], None)):
            with mock.patch.dict(db.LOCAL_DEFAULTS, {pj.PANEL_KEY: hodnota}):
                self.assertEqual(self.get(B, "/api/projekty").js["panel"], cakane, hodnota)

    # ── evidencia modulov: existujúci riadok a pridelenie ostávajú ──
    def test_11_synchronizacia_zachova_riadok_a_pridelenie(self):
        c = self.conn
        # stav inštalácie, kde riadok `projekty` existoval skôr než manifest: povolený, s vlastným nastavením, pridelený jednému používateľovi
        c.execute("DELETE FROM modules WHERE key='projekty'")
        c.execute("INSERT INTO modules(key, name, description, version, enabled, config, created_at, updated_at) VALUES "
                  "('projekty', 'Starý názov', 'starý popis vonkajšej aplikácie', '0', 1, '{\"vlastne\": 1}', '2026-01-01', '2026-01-01')")
        c.execute("INSERT INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?, 'projekty', 1, '2026-01-02')", (U,))
        c.execute("INSERT INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?, 'dokumenty', 1, '2026-01-03')", (B,))
        c.commit()
        pridelenia = [tuple(r) for r in c.execute(PRIDELENIA)]
        ostatne = [tuple(r) for r in c.execute("SELECT key, enabled, config FROM modules WHERE key != 'projekty' ORDER BY key")]

        def over():
            r = c.execute("SELECT name, description, version, enabled, config, created_at FROM modules WHERE key='projekty'").fetchone()
            man = mods.manifest("projekty")
            self.assertEqual((r["enabled"], r["config"], r["created_at"]), (1, '{"vlastne": 1}', "2026-01-01"))       # povolenie a nastavenie ostali
            self.assertEqual((r["name"], r["description"], r["version"]), (man["name"], man["description"], man["version"]))   # mení sa len názov, popis, verzia
            self.assertEqual([tuple(x) for x in c.execute(PRIDELENIA)], pridelenia)
            self.assertEqual([tuple(x) for x in c.execute("SELECT key, enabled, config FROM modules WHERE key != 'projekty' ORDER BY key")], ostatne)
            self.assertTrue(auth.has_module(c, U, "projekty")); self.assertFalse(auth.has_module(c, B, "projekty"))   # nikomu ďalšiemu sa nepridelil
            self.assertEqual(c.execute("SELECT COUNT(*) FROM modules WHERE key='projekty'").fetchone()[0], 1)

        mods.sync_registry(c); over()
        mods.sync_registry(c); over()                                                # opakovane
        c.close()
        self.conn = c = helpers.init_db_isolated()                                   # celý štart služby nad tou istou databázou
        over()
        self.assertEqual(self.get(U, "/api/projekty").code, 200); self.assertEqual(self.get(B, "/api/projekty").code, 403)

    # ── dlaždica Portálu ──
    def test_12_dlazdica_portalu(self):
        vonkajsia = [{"nazov": "Podrobný panel", "ikona": "🧭", "port": 3000, "cesta": "/", "modul": "projekty"}]

        def dlazdice(uid):
            with mock.patch.dict(db.LOCAL_DEFAULTS, {"portal.dlazdice": vonkajsia}):
                return portal.dlazdice(self.conn, uid)

        self.assertNotIn("mod:projekty", [t.get("id") for t in dlazdice(U)])          # bez pridelenia dlaždica nie je
        self.assertEqual([t for t in dlazdice(U) if t["typ"] == "odkaz"], [])
        self.prideleny(U)
        d = dlazdice(U)
        t = next(x for x in d if x.get("id") == "mod:projekty")
        self.assertEqual(t, {"typ": "pohlad", "id": "mod:projekty", "ikona": "🧭", "nazov": "Projekty", "popis": mods.manifest("projekty")["description"],
                             "m": "projekty"})                                       # na úzkom displeji sa otvorí mobilná obrazovka (/m?o=projekty)
        self.assertEqual([x["id"] for x in d if x.get("id", "").startswith("mod:") and "m" in x], ["mod:projekty"])   # ostatné moduly ostávajú v plnej verzii
        self.assertLessEqual(len(t["popis"]), 70)
        self.assertEqual([x["nazov"] for x in d if x["typ"] == "odkaz"], ["Podrobný panel"])   # vonkajšia dlaždica s tým istým kľúčom ostáva vedľa
        self.assertNotIn("mod:projekty", [x.get("id") for x in dlazdice(B)])


if __name__ == "__main__":
    unittest.main()
