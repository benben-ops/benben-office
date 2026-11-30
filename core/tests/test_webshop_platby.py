"""P1 Shoptet Pay (10. 11. 2026, plán plans/plan-automatizacia-platby-shoptetpay-v1-2026-11-10.md §2, v2 §2.1) — akcie webshop.platba a
webshop.vypis + čisté funkcie src/mods/webshop/shoptetpay.py. Dočasná DB (helpers.tmp_db → V6_DB_PATH), dočasný projekt webshopu
(data/obchody.json + predbezne-z-mailov.json) a dočasný platby_dir cez config modulu; žiadna sieť (IMAP fetch_full_with_heal monkeypatch),
pdftotext nahradený textom z tests/fixtures (PDF text s odstránenými číslami účtu/IBAN/párovacieho čísla/karty, nie binárne PDF)."""
import json
import os
import shutil
import tempfile
import time
import unittest

from tests import helpers
from src.store import db
from src import mods
from src.modules import mail_rules as MR, automatizacia as A, actions
from src.mods.webshop import manifest as webshop, shoptetpay as sp

FIX = os.path.join(helpers.BASE_DIR, "tests", "fixtures")
PDF_0311 = b"%PDF-FAKE statement 2026-11-03"
PDF_0611 = b"%PDF-FAKE statement 2026-11-06"
PDF_ZLY = b"%PDF-FAKE zly sucet"
SHOPTETPAY = "info@shoptetpay.com"
PLATBA_TELO = "Prijali sme požiadavku na platbu za objednávku {cislo} z obchodu {web} vo výške {suma} EUR.\n\nDetaily o platbe môžete nájsť v detaile objednávky."


def _fix(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


class TWebshopPlatby(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("ta_platby")
        self.conn = helpers.init_db_isolated()            # init_db → seed_default_rules (7 pravidiel)
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        helpers.seed_account(self.conn, acc_id="b.sablon", user_id=1, email="me@example.test")
        helpers.seed_account(self.conn, acc_id="example-org-gmail", user_id=1, email="me2@example.test")
        self.tmp = tempfile.mkdtemp(prefix="ta-platby-")
        self.projekt = os.path.join(self.tmp, "webshop")
        os.makedirs(os.path.join(self.projekt, "data", "objednavky"))
        obchody = {"predvoleny": "example-shop", "obchody": {
            "example-shop": {"id": "example-shop", "data_dir": "data", "objednavky": {"export_dir": "data/objednavky"}},
            "example-store": {"id": "example-store", "data_dir": "data/obchody/example-store", "objednavky": {"export_dir": "data/obchody/example-store/objednavky"}},
            "example-company": {"id": "example-company", "data_dir": "data/obchody/example-company", "objednavky": {}}}}
        with open(os.path.join(self.projekt, "data", "obchody.json"), "w", encoding="utf-8") as f:
            json.dump(obchody, f, ensure_ascii=False)
        self.aku = os.path.join(self.projekt, "data", "objednavky", "predbezne-z-mailov.json")
        self.bp = os.path.join(self.projekt, "data", "obchody", "example-store", "objednavky", "predbezne-z-mailov.json")
        with open(self.aku, "w", encoding="utf-8") as f:   # existujúci JSON z pravidla 3 (objednavky_maily): 2 objednávky
            json.dump({"vygenerovane": "2026-11-10T07:15", "od": "2026-09-11", "zdroj": "potvrdenia objednávok (test)",
                       "objednavky": [{"cislo": "2026000140", "den": "2026-11-01", "suma": 80.1, "ucet": "b.sablon"},
                                      {"cislo": "2026000147", "den": "2026-11-09", "suma": 65.5, "ucet": "b.sablon"}]}, f, ensure_ascii=False)
        self.platby = os.path.join(self.tmp, "platby")
        cfg = {"projekt_dir": self.projekt, "platby_dir": self.platby, "register": os.path.join(self.tmp, "projekty.json")}
        self.conn.execute("INSERT OR REPLACE INTO modules(key, name, enabled, config, version, created_at, updated_at) VALUES ('webshop','Webshop',1,?,'1','','')", (json.dumps(cfg),))
        self.conn.commit()
        self._fetch, self._pdf = actions.fetch_full_with_heal, webshop._pdf_text
        self.fetched = []
        self._imap_res = None
        actions.fetch_full_with_heal = lambda conn, uid, r, settings=None: (self.fetched.append(r["id"]) or self._imap_res)
        texty = {PDF_0311: _fix("shoptetpay-vypis-2026-11-03.txt"), PDF_0611: _fix("shoptetpay-vypis-2026-11-06.txt"),
                 PDF_ZLY: _fix("shoptetpay-vypis-2026-11-06.txt").replace("57,00 €", "58,00 €", 1)}   # súhrn ≠ riadky
        self.pdf_calls = []
        webshop._pdf_text = lambda cfg, payload: (self.pdf_calls.append(payload) or texty[payload])
        mods.discover()

    def tearDown(self):
        actions.fetch_full_with_heal, webshop._pdf_text = self._fetch, self._pdf
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ── pomocné ──────────────────────────────────────────────────────────────
    def _mail(self, uid, subject, body="", acc="b.sablon", date="Wed, 04 Nov 2026 19:58:47 +0100", attachments=None):
        rowid = helpers.seed_mail(self.conn, acc, uid, user_id=1, from_addr=SHOPTETPAY, subject=subject, body=body, ts=int(time.time()) - 60)
        self.conn.execute("UPDATE emails SET date=? WHERE rowid=?", (date, rowid))
        if attachments is not None:
            msg_id = self.conn.execute("SELECT id FROM emails WHERE rowid=?", (rowid,)).fetchone()[0]
            d = os.path.join(self.tmp, "att", str(uid)); os.makedirs(d, exist_ok=True)
            for i, (fn, data) in enumerate(attachments):
                p = os.path.join(d, f"{i}_{fn}")
                with open(p, "wb") as f:
                    f.write(data)
                self.conn.execute("INSERT INTO attachments(email_id, user_id, filename, mime_type, size_bytes, content_id, is_inline, file_path, created_at) VALUES (?,1,?,?,?,NULL,0,?,'')",
                                  (msg_id, fn, "application/octet-stream", len(data), p))
            self.conn.execute("UPDATE emails SET attachments_fetched=1, attachment_count=? WHERE rowid=?", (len(attachments), rowid))
        self.conn.commit()
        return rowid

    def _run(self, key):
        return [r for r in MR.run_user(1) if r["key"] == key]

    def _json(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def _runs(self, key):
        return self.conn.execute("SELECT * FROM automation_runs WHERE key=? ORDER BY id", (key,)).fetchall()

    # ── čisté funkcie ────────────────────────────────────────────────────────
    def test_parse_platba_mail(self):
        p = sp.parse_platba_mail("Úspešná platba za objednávku č. 2026000147 v obchode example-shop.example", PLATBA_TELO.format(cislo="2026000147", web="example-shop.example", suma="65.5"))
        self.assertEqual(p, {"cislo": "2026000147", "web": "example-shop.example", "suma": 65.5})
        p = sp.parse_platba_mail("Úspešná platba za objednávku č. 2026900107 v obchode example-store.example", "vo výške 1 234,50 EUR")   # čiarka + medzera tisícov (B6)
        self.assertEqual((p["cislo"], p["web"], p["suma"]), ("2026900107", "example-store.example", 1234.5))
        self.assertIsNone(sp.parse_platba_mail("Úspešná platba za objednávku č. 2026000147 v obchode example-shop.example", "bez sumy")["suma"])
        self.assertIsNone(sp.parse_platba_mail("Výpis kartových transakcií v EUR zo dňa 6.11.2026", "x"))
        self.assertIsNone(sp.parse_platba_mail("Plánovaná údržba Shoptet Pay", "vo výške 5 EUR"))
        self.assertEqual(sp.den_z_predmetu_vypisu("Výpis kartových transakcií v EUR zo dňa 6.11.2026"), "2026-11-06")
        self.assertEqual(sp.den_z_predmetu_vypisu("Výpis kartových transakcií v EUR zo dňa 13.10.2026"), "2026-10-13")
        self.assertIsNone(sp.den_z_predmetu_vypisu("x"))

    def test_obchod_podla_webu_a_cisla(self):
        cfg = webshop.MANIFEST["default_config"]
        self.assertEqual(sp.obchod_podla_webu(cfg, "example-shop.example"), "example-shop"); self.assertEqual(sp.obchod_podla_webu(cfg, "WWW.Example-store.example"), "example-store")
        self.assertIsNone(sp.obchod_podla_webu(cfg, "example-company.example")); self.assertIsNone(sp.obchod_podla_webu(cfg, None))
        self.assertEqual(sp.obchod_podla_cisla(cfg, "2026000140"), "example-shop"); self.assertEqual(sp.obchod_podla_cisla(cfg, "2026900107"), "example-store")
        self.assertEqual(sp.obchod_podla_cisla(cfg, "2027900001"), "example-store")                    # RRRR = ľubovoľný rok
        self.assertIsNone(sp.obchod_podla_cisla(cfg, "2026500001")); self.assertIsNone(sp.obchod_podla_cisla(cfg, "000185")); self.assertIsNone(sp.obchod_podla_cisla(cfg, ""))
        self.assertEqual(sp.obchod_podla_cisla({"rady_objednavok": {"2026": "x", "20269": "y"}}, "2026900107"), "y")   # doslovný prefix, najdlhšia zhoda
        self.assertEqual(sp.cesta_objednavok({"projekt_dir": self.projekt}, "example-shop"), self.aku)
        self.assertEqual(sp.cesta_objednavok({"projekt_dir": self.projekt}, "example-store"), self.bp)
        self.assertTrue(sp.cesta_objednavok({"projekt_dir": self.projekt}, "example-company").endswith("data/obchody/example-company/objednavky/predbezne-z-mailov.json"))   # bez export_dir → data_dir/objednavky
        with self.assertRaises(ValueError):
            sp.cesta_objednavok({"projekt_dir": self.projekt}, "neexistuje")

    def test_parse_vypis_pdf_text_fixtures(self):
        p = sp.parse_vypis_pdf_text(_fix("shoptetpay-vypis-2026-11-03.txt"))
        self.assertEqual((p["cislo_vypisu"], p["den"], p["datum_vypisu"]), ("100000000001", "2026-11-03", "2026-11-04"))
        self.assertEqual((p["prichadzajuce"], p["poplatky_zmluvne"], p["poplatky_shoptetpay"], p["vyplatene"]), (80.1, -2.71, -0.52, 77.39))
        self.assertEqual(p["transakcie"], [{"den": "2026-11-01", "den_vyuctovania": "2026-11-03", "kategoria": "Credit", "typ": "Platba", "hruba": 80.1, "poplatok": 2.19, "netto": 77.91, "cislo_objednavky": "2026000140"}])
        self.assertEqual([(r["typ"], r["hruba"]) for r in p["poplatky_riadky"]], [("Shoptet Pay poplatky", -0.52)])
        p6 = sp.parse_vypis_pdf_text(_fix("shoptetpay-vypis-2026-11-06.txt"))
        self.assertEqual((p6["cislo_vypisu"], p6["den"], p6["prichadzajuce"], p6["poplatky_zmluvne"], p6["vyplatene"]), ("100000000002", "2026-11-06", 57.0, -2.61, 54.39))
        self.assertEqual((p6["transakcie"][0]["cislo_objednavky"], p6["transakcie"][0]["hruba"], p6["transakcie"][0]["poplatok"], p6["transakcie"][0]["netto"]), ("2026900107", 57.0, 1.81, 55.19))
        dump = json.dumps(p, ensure_ascii=False) + json.dumps(p6, ensure_ascii=False)
        self.assertNotIn("******", dump); self.assertNotIn("SK00", dump); self.assertNotIn("Párovacie", dump); self.assertNotIn("XXXX", dump)   # karta/IBAN/párovacie číslo nikdy
        z = sp.zluc_vypis(p, None, "2026-11-03")
        self.assertEqual((z["cislo_vypisu"], z["den"], z["kontrola"], z["zdroj_parsovania"], z["pocet_transakcii"]), ("100000000001", "2026-11-03", "ok", "pdf", 1))
        # prázdny/cudzí text → bez čísla, kontrola hlási
        z0 = sp.zluc_vypis(sp.parse_vypis_pdf_text("nič"), None)
        self.assertIsNone(z0["cislo_vypisu"]); self.assertIn("chýba", z0["kontrola"])
        with self.assertRaises(ValueError):
            sp.zluc_vypis(None, None)

    def test_parse_vypis_xml_and_merge(self):
        with open(os.path.join(FIX, "shoptetpay-vypis-2026-11-03.xml"), "rb") as f:
            x = sp.parse_vypis_xml(f.read())
        self.assertEqual((x["statement_date"], x["statement_order"], x["mena"], x["obchodnici"]), ("2026-11-04", "51", "EUR", ["Example-shop.example"]))
        self.assertEqual((x["prichadzajuce"], x["poplatky_transakcii"], x["poplatky_shoptetpay"], x["vyplatene"], x["poplatky_zmluvne"]), (80.1, 2.19, -0.52, 77.39, -2.71))
        self.assertEqual(x["transakcie"], [{"cislo_objednavky": "2026000140", "den": "2026-11-01", "obchodnik": "Example-shop.example", "typ": "Payment", "kategoria": "Credit", "hruba": 80.1, "poplatok": 2.19, "netto": 77.91}])
        pdf = sp.parse_vypis_pdf_text(_fix("shoptetpay-vypis-2026-11-03.txt"))
        z = sp.zluc_vypis(pdf, x, "2026-11-03")
        self.assertEqual((z["cislo_vypisu"], z["den"], z["datum_vypisu"], z["zdroj_parsovania"], z["kontrola"]), ("100000000001", "2026-11-03", "2026-11-04", "pdf+xml", "ok"))
        self.assertEqual(z["transakcie"][0]["typ"], "Payment")                                         # transakcie z XML, ak je
        zx = sp.zluc_vypis(None, x)                                                                   # len XML: identita bez čísla výpisu z PDF
        self.assertEqual((zx["cislo_vypisu"], zx["den"], zx["kontrola"]), ("xml-2026-11-04-51", "2026-11-04", "ok"))
        self.assertNotIn("payout", json.dumps(zx))
        zz = sp.zluc_vypis(dict(pdf, prichadzajuce=90.0), x, "2026-11-03")                             # nesúlad súčtov → kontrola
        self.assertIn("80.10 ≠ prichádzajúce 90.00", zz["kontrola"]); self.assertIn("PDF prichadzajuce 90.00 ≠ XML 80.10", zz["kontrola"])

    def test_doplnit_zaznam_bez_prepisu(self):
        p = os.path.join(self.tmp, "x", "predbezne-z-mailov.json")
        stav, rec = sp.doplnit_zaznam(p, "1", "platba", {"den": "d", "suma": 1.0}, {"cislo": "1", "den": "d", "suma": None, "ucet": "u"})
        self.assertEqual(stav, "nove"); self.assertEqual(self._json(p)["objednavky"], [rec]); self.assertIn("zdroj", self._json(p))
        stav, _ = sp.doplnit_zaznam(p, "1", "platba", {"den": "d", "suma": 1.0}, {}, uz=lambda v: v["suma"] == 1.0)
        self.assertEqual(stav, "uz")
        stav, _ = sp.doplnit_zaznam(p, "1", "platba", {"den": "e", "suma": 2.0}, {}, uz=lambda v: v["suma"] == 2.0)
        self.assertEqual(stav, "ine"); self.assertEqual(self._json(p)["objednavky"][0]["platba"]["suma"], 1.0)   # nikdy prepis
        stav, _ = sp.doplnit_zaznam(p, "1", "vyuctovanie", {"den": "f"}, {})
        self.assertEqual(stav, "doplnene"); self.assertEqual(self._json(p)["objednavky"][0]["vyuctovanie"], {"den": "f"})
        self.assertEqual(set(self._json(p)["objednavky"][0]), {"cislo", "den", "suma", "ucet", "platba", "vyuctovanie"})
        self.assertEqual([f for f in os.listdir(os.path.dirname(p)) if f.startswith(".tmp-")], [])   # atomický zápis bez zvyškov

    # ── akcia platba (pravidlo 6) ────────────────────────────────────────────
    def test_platba_merge_dedup_novy_zaznam(self):
        subj = "Úspešná platba za objednávku č. 2026000140 v obchode example-shop.example"
        rid = self._mail(1, subj, PLATBA_TELO.format(cislo="2026000140", web="example-shop.example", suma="80.1"), date="Sun, 01 Nov 2026 12:35:36 +0100")
        res = self._run("shoptetpay-platba")
        self.assertEqual(res[0]["status"], "ok", res[0]); self.assertIn("2026000140 zaplatená kartou 2026-11-01 80.1 €", res[0]["vysledok"])
        j = self._json(self.aku)
        o = {x["cislo"]: x for x in j["objednavky"]}
        self.assertEqual(o["2026000140"], {"cislo": "2026000140", "den": "2026-11-01", "suma": 80.1, "ucet": "b.sablon",
                                           "platba": {"den": "2026-11-01", "suma": 80.1, "sposob": "karta-shoptetpay", "mail": f"#mail/{rid}"}})
        self.assertNotIn("platba", o["2026000147"]); self.assertEqual((j["od"], j["zdroj"]), ("2026-09-11", "potvrdenia objednávok (test)"))   # ostatné nedotknuté
        self.assertEqual([k["nazov"] for k in json.loads(self._runs("shoptetpay-platba")[0]["kroky"])], ["rozpoznať obchod", "suma z tela", "zápis JSON"])
        # ten istý mail v 2. schránke → skipped „už zapísaná“, JSON bez zmeny
        self._mail(1, subj, PLATBA_TELO.format(cislo="2026000140", web="example-shop.example", suma="80.1"), acc="example-org-gmail", date="Sun, 01 Nov 2026 12:35:36 +0100")
        res = self._run("shoptetpay-platba")
        self.assertEqual(res[0]["status"], "skipped"); self.assertIn("už zapísaná", res[0]["vysledok"])
        self.assertEqual(self._json(self.aku)["objednavky"], j["objednavky"])
        # example-store bez JSON → nový súbor + záznam so suma None; suma z IMAP (telo v DB prázdne)
        self._imap_res = {"body": PLATBA_TELO.format(cislo="2026900107", web="example-store.example", suma="57"), "snippet": "", "attachments": []}
        rid3 = self._mail(3, "Úspešná platba za objednávku č. 2026900107 v obchode example-store.example", "", date="Wed, 04 Nov 2026 19:58:47 +0100")
        res = self._run("shoptetpay-platba")
        self.assertEqual(res[0]["status"], "ok", res[0]); self.assertIn("záznam objednávky vytvorený", res[0]["vysledok"])
        self.assertEqual(self.fetched, ["<test-b.sablon-3@example.test>"])
        self.assertEqual(self._json(self.bp)["objednavky"], [{"cislo": "2026900107", "den": "2026-11-04", "suma": None, "ucet": "b.sablon",
                                                              "platba": {"den": "2026-11-04", "suma": 57.0, "sposob": "karta-shoptetpay", "mail": f"#mail/{rid3}"}}])
        # suma nikde → warn; neznámy web → skipped; iná platba k tej istej objednávke → warn bez prepisu
        self._imap_res = None
        self._mail(4, "Úspešná platba za objednávku č. 2026000147 v obchode example-shop.example", "bez sumy")
        self._mail(5, "Úspešná platba za objednávku č. 2026000001 v obchode cudzi-web.sk", "vo výške 5 EUR")
        self._mail(6, "Úspešná platba za objednávku č. 2026000140 v obchode example-shop.example", "vo výške 99 EUR", date="Mon, 02 Nov 2026 10:00:00 +0100")
        res = {r["rowid"]: r for r in self._run("shoptetpay-platba")}
        st = sorted((r["status"], r["vysledok"]) for r in res.values())
        self.assertEqual([s for s, _ in st], ["skipped", "warn", "warn"])
        self.assertTrue(any("bez obchodu" in v for _, v in st)); self.assertTrue(any("inú platbu" in v for _, v in st)); self.assertTrue(any("? €" in v for _, v in st))
        o = {x["cislo"]: x for x in self._json(self.aku)["objednavky"]}
        self.assertEqual(o["2026000140"]["platba"]["suma"], 80.1); self.assertIsNone(o["2026000147"]["platba"]["suma"])
        self.assertEqual(len(self._runs("shoptetpay-platba")), 6)

    # ── akcia vypis (pravidlo 7) ─────────────────────────────────────────────
    def test_vypis_pdf_xml_archiv_vypisy_json_parovanie(self):
        with open(os.path.join(FIX, "shoptetpay-vypis-2026-11-03.xml"), "rb") as f:
            xml = f.read()
        att = [("Shoptet_Pay_EUR_statement_2026-11-03.pdf", PDF_0311), ("Shoptet_Pay_EUR_statement_2026-11-03.xlsx", b"PK-xlsx"), ("Shoptet_Pay_EUR_statement_2026-11-03.xml", xml)]
        rid = self._mail(10, "Výpis kartových transakcií v EUR zo dňa 3.11.2026", "", date="Wed, 04 Nov 2026 02:29:01 +0100", attachments=att)
        res = self._run("shoptetpay-vypis")
        self.assertEqual(res[0]["status"], "ok", res[0]); self.assertEqual(self.fetched, []); self.assertEqual(self.pdf_calls, [PDF_0311])
        self.assertIn("výpis 100000000001 (2026-11-03): 1 transakcií, prichádzajúce 80.1 €, poplatky -2.71 €, vyplatené 77.39 €", res[0]["vysledok"])
        folder = os.path.join(self.platby, "2026-11")
        self.assertEqual(sorted(os.listdir(folder)), ["2026-11-03-100000000001.pdf", "2026-11-03-100000000001.xlsx", "2026-11-03-100000000001.xml"])
        with open(os.path.join(folder, "2026-11-03-100000000001.xml"), "rb") as f:
            self.assertEqual(f.read(), xml)
        self.assertEqual(res[0]["vysledok"] and json.loads(self._runs("shoptetpay-vypis")[0]["kroky"])[-1]["nazov"], "vypisy.json")
        v = self._json(os.path.join(self.platby, "vypisy.json"))
        self.assertEqual(len(v), 1)
        z = v[0]
        self.assertEqual((z["cislo_vypisu"], z["den"], z["datum_vypisu"], z["vyplatene"], z["poplatky_zmluvne"], z["poplatky_shoptetpay"], z["prichadzajuce"], z["pocet_transakcii"]),
                         ("100000000001", "2026-11-03", "2026-11-04", 77.39, -2.71, -0.52, 80.1, 1))
        self.assertEqual(z["transakcie"], [{"cislo_objednavky": "2026000140", "obchod": "example-shop", "den": "2026-11-01", "hruba": 80.1, "poplatok": 2.19, "netto": 77.91}])
        self.assertEqual((z["zdroj_parsovania"], z["kontrola"], z["mail"], z["ucet"], len(z["subory"])), ("pdf+xml", "ok", f"#mail/{rid}", "b.sablon", 3))
        dump = json.dumps(v, ensure_ascii=False)
        self.assertNotIn("******", dump); self.assertNotIn("SK00", dump); self.assertNotIn("payout", dump); self.assertNotIn("000000000", dump)
        o = {x["cislo"]: x for x in self._json(self.aku)["objednavky"]}
        self.assertEqual(o["2026000140"]["vyuctovanie"], {"den": "2026-11-03", "poplatok": 2.19, "netto": 77.91, "cislo_vypisu": "100000000001"})
        self.assertEqual(o["2026000140"]["suma"], 80.1); self.assertNotIn("vyuctovanie", o["2026000147"])
        # ten istý výpis v 2. schránke → skipped, nič nové
        self._mail(11, "Výpis kartových transakcií v EUR zo dňa 3.11.2026", "", acc="example-org-gmail", date="Wed, 04 Nov 2026 02:29:01 +0100", attachments=att)
        res = self._run("shoptetpay-vypis")
        self.assertEqual(res[0]["status"], "skipped"); self.assertIn("už spracovaný", res[0]["vysledok"])
        self.assertEqual(len(self._json(os.path.join(self.platby, "vypisy.json"))), 1); self.assertEqual(len(os.listdir(folder)), 3)
        # výpis 6. 11. len PDF → example-store záznam vytvorený (suma None) + vyuctovanie; platba z pravidla 6 sa zachová
        sp.doplnit_zaznam(self.bp, "2026900107", "platba", {"den": "2026-11-04", "suma": 57.0, "sposob": "karta-shoptetpay", "mail": "#mail/9"},
                          {"cislo": "2026900107", "den": "2026-11-04", "suma": None, "ucet": "b.sablon"})
        self._mail(12, "Výpis kartových transakcií v EUR zo dňa 6.11.2026", "", date="Sat, 07 Nov 2026 02:24:22 +0100", attachments=[("Shoptet_Pay_EUR_statement_2026-11-06.pdf", PDF_0611)])
        res = self._run("shoptetpay-vypis")
        self.assertEqual(res[0]["status"], "ok", res[0])
        v = self._json(os.path.join(self.platby, "vypisy.json"))
        self.assertEqual([x["cislo_vypisu"] for x in v], ["100000000001", "100000000002"]); self.assertEqual(v[1]["zdroj_parsovania"], "pdf")
        self.assertEqual(v[1]["transakcie"][0]["obchod"], "example-store")
        self.assertEqual(self._json(self.bp)["objednavky"], [{"cislo": "2026900107", "den": "2026-11-04", "suma": None, "ucet": "b.sablon",
                                                              "platba": {"den": "2026-11-04", "suma": 57.0, "sposob": "karta-shoptetpay", "mail": "#mail/9"},
                                                              "vyuctovanie": {"den": "2026-11-06", "poplatok": 1.81, "netto": 55.19, "cislo_vypisu": "100000000002"}}])
        self.assertTrue(os.path.isfile(os.path.join(folder, "2026-11-06-100000000002.pdf")))

    def test_vypis_kontrola_warn_bez_obchodu_bez_prilohy(self):
        # súhrn ≠ riadky → warn s detailom; rad čísla bez obchodu → warn, transakcia vo vypisy.json s obchod None, JSON obchodov nedotknutý
        self.conn.execute("UPDATE modules SET config=? WHERE key='webshop'", (json.dumps({"projekt_dir": self.projekt, "platby_dir": self.platby, "rady_objednavok": {"RRRR000": "example-shop"}}),)); self.conn.commit()
        self._mail(20, "Výpis kartových transakcií v EUR zo dňa 6.11.2026", "", attachments=[("Shoptet_Pay_EUR_statement_2026-11-06.pdf", PDF_ZLY)])
        res = self._run("shoptetpay-vypis")
        self.assertEqual(res[0]["status"], "warn", res[0])
        self.assertIn("súčet Credit riadkov 57.00 ≠ prichádzajúce 58.00", res[0]["chyba"]); self.assertIn("1 transakcií bez obchodu", res[0]["chyba"])
        v = self._json(os.path.join(self.platby, "vypisy.json"))
        self.assertEqual(v[0]["kontrola"], res[0]["chyba"].split("; 1 transakcií")[0]); self.assertIsNone(v[0]["transakcie"][0]["obchod"])
        self.assertFalse(os.path.exists(self.bp))
        kroky = {k["nazov"]: k["stav"] for k in json.loads(self._runs("shoptetpay-vypis")[0]["kroky"])}
        self.assertEqual((kroky["parsovanie"], kroky["párovanie objednávok"]), ("warn", "warn"))
        # bez PDF/XML prílohy → error (beh viditeľný v dlaždici), nič nezapísané
        self._mail(21, "Výpis kartových transakcií v EUR zo dňa 7.11.2026", "", attachments=[("x.xlsx", b"PK")])
        res = self._run("shoptetpay-vypis")
        self.assertEqual(res[0]["status"], "error"); self.assertIn("bez PDF/XML", res[0]["chyba"])
        self.assertEqual(len(self._json(os.path.join(self.platby, "vypisy.json"))), 1)
        # handle: neznáma akcia / chýba rowid
        self.assertFalse(webshop.handle("platba", {}, {})["ok"]); self.assertIn("nemá akciu", webshop.handle("x", {"rowid": 1}, {})["error"])

    def test_pdf_text_chybajuci_binar(self):
        with self.assertRaises(RuntimeError):
            self._pdf({"pdftotext": os.path.join(self.tmp, "neexistuje-pdftotext")}, b"%PDF")


if __name__ == "__main__":
    unittest.main()
