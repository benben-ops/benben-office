"""Viac profilov na osobu (18. 11. 2026, plans/plan-viac-profilov-na-osobu-a-prieskum-v1-2026-11-18.md kroky A a B).

A: nový profil „Obchodný poradca – prieskum trhu“ (riadok v zozname profilov + súbor s textom).
B: tabuľka osoba_profily (idempotentne), ďalšie profily v karte osoby, zápis akciou osoba_set {dalsie_profily} s kontrolami a záznamom zmien,
   blok „Ďalšie oblasti…“ v zadaní pre AI pri 0 / 1 / 2 ďalších profiloch (bez ďalších profilov výstup bez zmeny), riadok signálu, zoznam osôb,
   čítacie API bez textov profilov, databáza bez tabuľky (služba pred reštartom), riadok „Ďalšie profily“ v ui/komunikacia_osoba.js.
Dočasná DB tests/_tmp/viacprofilov.db; žiadna sieť, žiadny claude. PII: len example.test.
"""
import json
import os
import shutil
import subprocess
import unittest

from tests import helpers
from src.store import db, db_schema_komunikacia as sk
from src.modules import komunikacia as km, komunikacia_profily as kp
from src.api import routes_comm
from src.ai import orchestrator as orch, orchestrator_v6 as v6

U, H, T = 1, 3, 5
HELKA = "helka@example.test"
ROOT = helpers.BASE_DIR
NOVY = "obchodny-poradca"


class _H:
    """Náhrada HTTP handlera pre routes_comm.handle_get."""
    def __init__(self, user, path):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype, code=200):
        self.sent = (code, json.loads(body))


class TViacProfilov(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("viacprofilov")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@example.test', name='Správca' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka Testová", HELKA, "x"))
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (T, "Test User", "t@example.test", "x"))
        self.helka = km.nova_osoba(c, "Helka Testová", "registrovany", "uctovnik", ucet_user_id=H, auto=1, charakter="ekonom")
        km.pridaj_kanal(c, self.helka, "email", HELKA, primarny=1)
        self.bez = km.nova_osoba(c, "Bez Profilu", "neregistrovany", "neregistrovany", charakter="iny-kontakt")
        c.execute("UPDATE osoby SET charakter=NULL WHERE id=?", (self.bez,))
        c.commit()

    def tearDown(self):
        self.conn.close()

    def _act(self, args, actor="chat", uid=U):
        r = v6.run_action(self.conn, uid, "osoba_set", args, actor=actor)
        if not r.get("ok"):
            return r
        return helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor)

    def _set(self, hodnota, oid=None, **dalsie):
        return self._act({"osoba_id": oid or self.helka, "dalsie_profily": hodnota, **dalsie})

    def _karta(self, oid=None):
        return km.karta_osoby(self.conn, U, km.osoba_get(self.conn, oid or self.helka))

    def _audit(self):
        return [r["detail"] for r in self.conn.execute("SELECT detail FROM audit_log WHERE action='osoba_set' ORDER BY id")]

    # ── A: nový profil v zozname profilov + súbor ──
    def test_novy_profil_v_seede(self):
        c = self.conn
        self.assertIn(NOVY, [x[0] for x in sk.CHARAKTERY_SEED])
        ch = km.charakter_get(c, NOVY)
        self.assertEqual((ch["nazov"], ch["pre_stav"], ch["predvolena_pre_rolu"], ch["odoslanie_zakazane"], ch["subor"]),
                         ("Obchodný poradca – prieskum trhu", "oba", None, 0, f"data/charaktery/{NOVY}.md"))
        self.assertNotIn("chyba", ch)
        self.assertTrue(ch["text"].startswith("# Profil: Obchodný poradca – prieskum trhu"))
        for sekcia in ("## Kto", "## Tón", "## Smie", "## Nikdy", "## Eskalácia", "## Dĺžka/jazyk"):
            self.assertIn(sekcia, ch["text"])
        self.assertIn("Nikdy nič nezverejňovať", ch["text"]); self.assertIn("Nikdy firemné dáta mimo prístupu", ch["text"])
        self.assertNotIn(NOVY, sk.ROLA_CHARAKTER.values())                       # bez predvolenej roly
        # existujúca databáza bez nového profilu: štart služby ho doplní, upravené riadky nemení
        c.execute("DELETE FROM charaktery WHERE id=?", (NOVY,)); c.execute("UPDATE charaktery SET nazov='Môj ekonóm' WHERE id='ekonom'")
        r = sk.ensure(c)
        self.assertEqual((r["charaktery"], r["chybaju_subory"]), (1, []))
        self.assertEqual(c.execute("SELECT nazov FROM charaktery WHERE id='ekonom'").fetchone()[0], "Môj ekonóm")
        self.assertEqual(sk.ensure(c)["charaktery"], 0)

    # ── B: tabuľka ──
    def test_tabulka_idempotentne(self):
        c = self.conn
        stlpce = [r[1] for r in c.execute("PRAGMA table_info(osoba_profily)")]
        self.assertEqual(stlpce, ["osoba_id", "charakter_id", "poradie"])
        pred = [r[1] for r in c.execute("PRAGMA table_info(osoby)")]
        self.assertTrue(self._set("pravnik")["ok"])
        sk.ensure(c); sk.ensure(c)                                                # dvojitý štart služby: nič sa nestratí ani nezdvojí
        self.assertEqual(kp.idy(c, self.helka), ["pravnik"])
        self.assertEqual([r[1] for r in c.execute("PRAGMA table_info(osoby)")], pred)   # stĺpce osôb bez zmeny
        self.assertEqual(km.osoba_get(c, self.helka)["charakter"], "ekonom")            # hlavný profil bez zmeny

    # ── B: zápis akciou osoba_set + karta + záznam zmien ──
    def test_zapis_karta_a_zaznam(self):
        c = self.conn
        self.assertEqual(self._karta()["dalsie_profily"], [])
        r = self._set(f"pravnik,{NOVY}")
        self.assertTrue(r["ok"], r)
        self.assertIn('"zmenene": {"dalsie_profily": ["pravnik", "%s"]}' % NOVY, json.dumps(r, ensure_ascii=False))
        dp = self._karta()["dalsie_profily"]
        self.assertEqual([(p["id"], p["nazov"]) for p in dp], [("pravnik", "Právnik"), (NOVY, "Obchodný poradca – prieskum trhu")])
        self.assertTrue(all(p["popis"] and p["text"].startswith("# Profil: ") for p in dp))
        self.assertEqual(self._audit(), [f"Helka Testová: dalsie_profily: - → pravnik+{NOVY}"])
        self.assertTrue(self._set(f"pravnik,{NOVY}")["ok"]); self.assertEqual(len(self._audit()), 1)     # bez zmeny = bez záznamu
        self.assertTrue(self._set(f"{NOVY}, pravnik")["ok"])                                               # zmena poradia je zmena
        self.assertEqual(kp.idy(c, self.helka), [NOVY, "pravnik"])
        self.assertTrue(self._set("")["ok"])                                                               # prázdne = žiadny ďalší profil
        self.assertEqual(self._karta()["dalsie_profily"], [])
        self.assertEqual(self._audit()[-1], f"Helka Testová: dalsie_profily: {NOVY}+pravnik → -")
        # zoznam id priamo (volanie z kódu) + spolu s iným poľom v jednom zázname
        r = km.nastav_osobu(c, U, self.helka, "chat", dalsie_profily=["kouc"], poznamka="skúška"); c.commit()
        self.assertEqual(r["zmenene"], {"poznamka": "skúška", "dalsie_profily": ["kouc"]})
        self.assertEqual(self._audit()[-1], "Helka Testová: poznamka: - → skúška, dalsie_profily: - → kouc")
        self.assertEqual(km.zmeny_osoby(c, U, self.helka)[0]["action"], "osoba_set")

    # ── B: kontroly ──
    def test_kontroly(self):
        c = self.conn
        for hodnota, chyba in (("neexistuje", "neznámy profil 'neexistuje'"),
                               ("ekonom", "je hlavný profil osoby"),
                               ("pravnik,pravnik", "viackrát"),
                               (f"pravnik,{NOVY},kouc", "najviac 2"),
                               ("spamer", "zakazuje odpovede"),
                               ("pravnik,atacker", "zakazuje odpovede")):
            r = self._set(hodnota)
            self.assertFalse(r["ok"], hodnota); self.assertIn(chyba, r["error"], hodnota)
        r = self._set("pravnik", oid=self.bez)
        self.assertFalse(r["ok"]); self.assertIn("nemá hlavný profil", r["error"])
        self.assertEqual(c.execute("SELECT COUNT(*) FROM osoba_profily").fetchone()[0], 0)
        self.assertEqual(self._audit(), [])
        # chyba v ďalších profiloch nezapíše ani ostatné polia toho istého volania
        r = self._set("spamer", poznamka="nemá sa uložiť")
        self.assertFalse(r["ok"]); self.assertIsNone(km.osoba_get(c, self.helka)["poznamka"])
        # režim AUTO a bežný používateľ osoby nemenia
        self.assertFalse(self._act({"osoba_id": self.helka, "dalsie_profily": "pravnik"}, actor="claude-auto")["ok"])
        self.assertFalse(self._act({"osoba_id": self.helka, "dalsie_profily": "pravnik"}, uid=T)["ok"])
        self.assertEqual(kp.idy(c, self.helka), [])

    def test_hlavny_profil_proti_dalsim(self):
        c = self.conn
        self.assertTrue(self._set("pravnik,kouc")["ok"])
        r = self._act({"osoba_id": self.helka, "charakter": "pravnik"})           # hlavný by bol rovnaký ako ďalší
        self.assertFalse(r["ok"]); self.assertIn("medzi ďalšími profilmi", r["error"])
        self.assertEqual(km.osoba_get(c, self.helka)["charakter"], "ekonom")
        r = self._act({"osoba_id": self.helka, "charakter": "pravnik", "dalsie_profily": "ekonom,kouc"})   # výmena v jednom kroku
        self.assertTrue(r["ok"], r)
        self.assertEqual((km.osoba_get(c, self.helka)["charakter"], kp.idy(c, self.helka)), ("pravnik", ["ekonom", "kouc"]))
        self.assertEqual(self._audit()[-1], "Helka Testová: charakter: ekonom → pravnik, dalsie_profily: pravnik+kouc → ekonom+kouc")
        self.assertTrue(self._act({"osoba_id": self.helka, "charakter": "asistent"})["ok"])               # iný hlavný profil ďalšie nemení
        self.assertEqual(kp.idy(c, self.helka), ["ekonom", "kouc"])

    # ── B: zadanie pre AI ──
    def test_text_pre_ai_bez_dalsich_bez_zmeny(self):
        k = self._karta()
        t = k["text_profilu_pre_ai"]
        self.assertNotIn(kp.NADPIS, t); self.assertNotIn("ďalšie profily", t)
        self.assertEqual(t.splitlines()[0], "# Osoba: Helka Testová · registrovaný · profil ekonom (Ekonóm)")
        stara = {x: v for x, v in k.items() if x not in ("dalsie_profily", "text_profilu_pre_ai")}      # karta, ako ju dávala služba doteraz
        self.assertEqual(km.text_profilu_pre_ai(stara), t)
        self.assertEqual(km.text_profilu_pre_ai({**stara, "dalsie_profily": []}), t)
        self.assertEqual((kp.blok_pre_ai([], "ekonom"), kp.blok_pre_ai(None, None), kp.hlavicka([]), kp.hlavicka(None)), ([], [], "", ""))
        # po pridelení a zrušení ďalších profilov je text znova rovnaký
        self.assertTrue(self._set("pravnik")["ok"]); self.assertNotEqual(self._karta()["text_profilu_pre_ai"], t)
        self.assertTrue(self._set("")["ok"]); self.assertEqual(self._karta()["text_profilu_pre_ai"], t)

    def test_text_pre_ai_s_jednym_a_dvoma(self):
        zaklad = self._karta()["text_profilu_pre_ai"]
        self.assertTrue(self._set("pravnik")["ok"])
        t1 = self._karta()["text_profilu_pre_ai"]
        self.assertEqual(t1.splitlines()[0], "# Osoba: Helka Testová · registrovaný · profil ekonom (Ekonóm) · ďalšie profily: pravnik")
        self.assertEqual(t1.count(kp.NADPIS), 1)
        self.assertIn("### Ďalší profil 1: pravnik (Právnik)\n# Profil: Právnik", t1); self.assertNotIn("### Ďalší profil 2", t1)
        for pravidlo in ("sa sčíta", "zo VŠETKÝCH profilov", "určuje hlavný profil", "nemení žiadny profil", "hlavného profilu (ekonom)"):
            self.assertIn(pravidlo, t1)
        # poradie: hlavný profil → ďalšie oblasti → prístup k modulom; zvyšok bloku bez zmeny
        self.assertLess(t1.index("# Profil: Ekonóm"), t1.index(kp.NADPIS))
        self.assertLess(t1.index(kp.NADPIS), t1.index("## Prístup k modulom"))
        self.assertEqual(t1[t1.index("## Prístup k modulom"):], zaklad[zaklad.index("## Prístup k modulom"):])
        self.assertIn("Vždy zakázané pre každého okrem správcu", t1)
        self.assertTrue(self._set(f"pravnik,{NOVY}")["ok"])
        t2 = self._karta()["text_profilu_pre_ai"]
        self.assertTrue(t2.splitlines()[0].endswith(f"· ďalšie profily: pravnik, {NOVY}"))
        self.assertIn(f"### Ďalší profil 2: {NOVY} (Obchodný poradca – prieskum trhu)\n# Profil: Obchodný poradca", t2)
        self.assertLess(t2.index("### Ďalší profil 1"), t2.index("### Ďalší profil 2"))
        self.assertEqual(t2.count("# Profil: "), 3)
        # cieľ rozhovoru ostáva za profilmi
        self.assertTrue(self._act({"osoba_id": self.helka, "ciel": "Zistiť záujem."})["ok"])
        t3 = self._karta()["text_profilu_pre_ai"]
        self.assertLess(t3.index("### Ďalší profil 2"), t3.index("## Cieľ rozhovoru"))

    # ── B: signál, zoznam osôb, čítacie API ──
    def test_signal_zoznam_api(self):
        c = self.conn
        pred = km.signal_riadok(c, U, HELKA)
        self.assertIn("· profil ekonom · prístup:", pred)
        self.assertTrue(self._set(f"pravnik,{NOVY}")["ok"])
        self.assertEqual(km.signal_riadok(c, U, HELKA), pred.replace("· profil ekonom ·", f"· profil ekonom + pravnik, {NOVY} ·"))
        o = {x["id"]: x for x in km.zoznam_osob(c, U)}
        self.assertEqual(o[self.helka]["dalsie_profily"], [{"id": "pravnik", "nazov": "Právnik"}, {"id": NOVY, "nazov": "Obchodný poradca – prieskum trhu"}])
        self.assertEqual((o[self.helka]["profil"], o[self.bez]["dalsie_profily"]), ("ekonom", []))
        admin = {"id": U, "role": "admin"}
        h = _H(admin, "/api/comm/osoba?id=" + self.helka); routes_comm.handle_get(h, "/api/comm/osoba")
        k = h.sent[1]["osoba"]
        self.assertEqual([sorted(p) for p in k["dalsie_profily"]], [["id", "nazov", "popis"]] * 2)      # bez textov profilov
        self.assertNotIn("text_profilu_pre_ai", k)
        self.assertIn("dalsie_profily: - → pravnik+", h.sent[1]["zmeny"][0]["detail"])
        h = _H(admin, "/api/comm/osoby"); routes_comm.handle_get(h, "/api/comm/osoby")
        prof = {p["id"]: p for p in h.sent[1]["profily"]}
        self.assertEqual((prof["spamer"]["bez_odpovede"], prof["pravnik"]["bez_odpovede"], NOVY in prof), (1, 0, True))
        h = _H(admin, "/api/comm/profily"); routes_comm.handle_get(h, "/api/comm/profily")
        plne = {p["id"]: p for p in h.sent[1]["profily"]}
        self.assertEqual((plne["pravnik"]["osoby"], plne["pravnik"]["osoby_dalsie"], plne["ekonom"]["osoby"], plne["ekonom"]["osoby_dalsie"]), (0, 1, 1, 0))
        # karta pre centrálu (čítacia akcia osoba_karta) nesie ďalšie profily aj s textom
        r = v6.run_action(c, U, "osoba_karta", {"kanal": "email", "hodnota": HELKA})
        self.assertEqual([p["id"] for p in r["result"]["dalsie_profily"]], ["pravnik", NOVY])
        self.assertIn(kp.NADPIS, r["result"]["text_profilu_pre_ai"])

    # ── B: databáza bez tabuľky (služba pred reštartom) ──
    def test_bez_tabulky(self):
        c = self.conn
        t = self._karta()["text_profilu_pre_ai"]
        c.execute("DROP TABLE osoba_profily"); c.commit()
        k = self._karta()
        self.assertEqual((k["dalsie_profily"], k["text_profilu_pre_ai"]), ([], t))
        self.assertIn("· profil ekonom · prístup:", km.signal_riadok(c, U, HELKA))
        self.assertEqual((kp.pocty(c), kp.skratka(c, self.helka)), ({}, ""))
        r = self._set("pravnik")
        self.assertFalse(r["ok"]); self.assertIn("reštart služby", r["error"])
        self.assertTrue(self._set("")["ok"])                                       # zrušenie nad databázou bez tabuľky nič nerobí
        self.assertTrue(self._act({"osoba_id": self.helka, "charakter": "pravnik"})["ok"])   # ostatné polia sa menia ako doteraz

    # ── B: profil, ktorý zo zoznamu profilov zmizol, sa vynechá ──
    def test_zmiznuty_profil(self):
        c = self.conn
        self.assertTrue(self._set("pravnik,kouc")["ok"])
        c.execute("DELETE FROM charaktery WHERE id='pravnik'"); c.commit()
        self.assertEqual([p["id"] for p in self._karta()["dalsie_profily"]], ["kouc"])

    # ── schéma akcie ──
    def test_schema_akcie(self):
        self.assertEqual(orch.ALLOWED_ACTIONS["osoba_set"]["schema"]["dalsie_profily"]["type"], "str")
        self.assertIn("dalsie_profily", json.dumps([t for t in v6.registry() if t["name"] == "osoba_set"], ensure_ascii=False))
        self.assertIn("dalsie_profily", km.POLIA_OSOBY)
        r = v6.run_action(self.conn, U, "osoba_set", {"osoba_id": self.helka, "dalsie_profily": "x" * 101})
        self.assertFalse(r["ok"])

    # ── obrazovka: riadok „Ďalšie profily“ ──
    def test_ui_riadok(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        for f in ("komunikacia.js", "komunikacia_osoba.js"):
            p = subprocess.run([node, "--check", os.path.join(ROOT, "ui", f)], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, f + ": " + p.stderr)
        stub = """
          const document = { addEventListener(){}, querySelector(){ return null; }, querySelectorAll(){ return []; }, getElementById(){ return null; } };
          const window = globalThis; globalThis.document = document;
          globalThis.esc = s => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;'); globalThis.toast = () => {};
          __JS__
          const P = [{id:'ekonom', nazov:'Ekonóm', bez_odpovede:0}, {id:'pravnik', nazov:'Právnik', bez_odpovede:0}, {id:'kouc', nazov:'Kouč', bez_odpovede:0},
                     {id:'spamer', nazov:'Spamer', bez_odpovede:1}];
          const D = globalThis.KomOsoba.dalsie;
          const stara = D({id:'u3', charakter:{id:'ekonom'}}, P);                                  // služba pred reštartom: pole chýba
          const bezHlavneho = D({id:'u3', charakter:null, dalsie_profily:[]}, P);
          const prazdna = D({id:'u3', charakter:{id:'ekonom'}, dalsie_profily:[]}, P);
          const jedna = D({id:'u3', charakter:{id:'ekonom'}, dalsie_profily:[{id:'pravnik', nazov:'Právnik', popis:'Právny asistent'}]}, P);
          const vyber = h => h.split('<select').slice(1).map(s => (s.match(/value="([^"]*)"/g) || []).map(v => v.slice(7, -1)));
          const zvolene = h => h.split('<select').slice(1).map(s => (s.match(/value="([^"]*)" selected/) || [])[1] || '');
          console.log(JSON.stringify({stara, bezHlavneho, pocet: vyber(prazdna).length, moznosti: vyber(prazdna)[0], jednaMoznosti: vyber(jedna),
                                      jednaZvolene: zvolene(jedna), popis: jedna.includes('Právny asistent'), nazov: prazdna.includes('Ďalšie profily'),
                                      nazvy: [globalThis.KomOsoba.nazvy.dalsie_profily, globalThis.KomOsoba.prazdne.dalsie_profily]}));
        """
        with open(os.path.join(ROOT, "ui", "komunikacia_osoba.js"), encoding="utf-8") as f:
            js = f.read()
        from tests.i18n_obrazovka_node import s_vrstvou   # prevedený súbor volá Tx() – jazyková vrstva bez slovníka = slovenčina (krok 2b, 22. 11. 2026)
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + stub.replace("__JS__", js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertEqual((out["stara"], out["bezHlavneho"]), ("", ""))                # bez poľa sa karta správa ako doteraz
        self.assertEqual((out["pocet"], out["nazov"], out["popis"]), (2, True, True))
        self.assertEqual(out["moznosti"], ["", "pravnik", "kouc"])                    # bez hlavného profilu a bez profilu so zákazom odpovede
        self.assertEqual(out["jednaMoznosti"], [["", "pravnik", "kouc"], ["", "kouc"]])   # druhý výber neponúka profil zvolený v prvom
        self.assertEqual(out["jednaZvolene"], ["pravnik", ""])
        self.assertEqual(out["nazvy"], ["Ďalšie profily", "žiadne"])
        with open(os.path.join(ROOT, "ui", "komunikacia.js"), encoding="utf-8") as f:
            hlavny = f.read()
        self.assertIn("KomOsoba.dalsie(o, K.profily)", hlavny); self.assertIn("o.dalsie_profily", hlavny)


if __name__ == "__main__":
    unittest.main()
