"""Bezpečnostné opravy – vlna 2, B1 (1. 12. 2026): overenie odosielateľa e-mailu (src/modules/overenie_odosielatela.py).

Čítanie hlavičky Authentication-Results (len najvrchnejšia), zarovnanie s doménou From, dôveryhodnosť servera, uloženie k správe,
tri stavy nastavenia (vypnute | zaznam | vynucovat), predvolená hodnota novej a existujúcej inštalácie, režim Auto, automat recenzií,
prehľad pre centrálu a značka v detaile správy.
Dočasná databáza; IMAP, SMTP, Telegram aj motor AI sú náhrady – nič neodchádza. Domény len .test a example.com."""
import contextlib
import email
import io
import json
import os
import time
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers, test_auto_odpoved as tao, test_auto_sluzba as tas, test_f6_reviews as rv   # noqa: E402
from src.store import db, db_schema_v6   # noqa: E402
from src.api import serialize   # noqa: E402
from src.connectors import imap_client   # noqa: E402
from src.modules import auto_odpoved as ao, auto_sluzba, overenie_odosielatela as oo, reviews   # noqa: E402
from scripts import overenie_prehlad   # noqa: E402

U = 1
ODOSIELATEL = "osoba@firma.test"
UCET = {"id": "ucet-1", "user_id": U, "email": "prvy@example.test", "secret_ref": "x"}
AR_PASS = "mx.example.test; dkim=pass header.i=@firma.test header.s=s1; spf=pass (domena odosielatela) smtp.mailfrom=osoba@firma.test; dmarc=pass (p=REJECT) header.from=firma.test"
AR_FAIL = "mx.example.test; dkim=fail header.i=@firma.test; spf=softfail smtp.mailfrom=osoba@firma.test; dmarc=fail header.from=firma.test"


def _sprava(*overenia, od=ODOSIELATEL, mid="<sprava-1@firma.test>"):
    m = email.message.EmailMessage()
    for o in overenia:   # poradie = poradie v hlavičkách správy (prvá je najvrchnejšia)
        m["Authentication-Results"] = o
    m["Message-ID"] = mid
    m["From"] = "Osoba <%s>" % od
    m["To"] = "prvy@example.test"
    m["Subject"] = "Predmet"
    return m


class Hlavicka(unittest.TestCase):
    def test_01_pass_fail_chyba(self):
        self.assertEqual(oo.z_hlaviciek(_sprava(AR_PASS), "firma.test"), (oo.PASS, "mx.example.test"))
        self.assertEqual(oo.z_hlaviciek(_sprava(AR_FAIL), "firma.test"), (oo.FAIL, "mx.example.test"))
        self.assertEqual(oo.z_hlaviciek(_sprava(), "firma.test"), (oo.CHYBA, ""))
        self.assertEqual(oo.z_hlaviciek(_sprava("mx.example.test; none"), "firma.test"), (oo.FAIL, "mx.example.test"))
        self.assertEqual(oo.z_hlaviciek(_sprava(AR_PASS), ""), (oo.FAIL, "mx.example.test"), "bez domény From nie je čo overiť")

    def test_02_len_najvrchnejsia_hlavicka(self):
        # server schránky pripísal fail NAD hlavičku, ktorú si do správy vložil odosielateľ
        self.assertEqual(oo.z_hlaviciek(_sprava(AR_FAIL, AR_PASS), "firma.test")[0], oo.FAIL)
        self.assertEqual(oo.z_hlaviciek(_sprava(AR_PASS, AR_FAIL), "firma.test")[0], oo.PASS)

    def test_03_zarovnanie_s_domenou_from(self):
        pre = lambda text, dom="firma.test": oo.vysledok_pre(oo.rozbor("mx.example.test; " + text)[1], dom)   # noqa: E731
        self.assertEqual(pre("dkim=pass header.d=firma.test"), oo.PASS)
        self.assertEqual(pre("dkim=pass header.d=posta.firma.test"), oo.PASS, "poddoména tej istej domény")
        self.assertEqual(pre("dkim=pass header.d=firma.test", "obchod.firma.test"), oo.PASS)
        self.assertEqual(pre("dkim=pass header.d=rozosielac.test"), oo.FAIL, "podpis cudzej domény nie je dôkaz")
        self.assertEqual(pre("dkim=pass header.d=zlafirma.test"), oo.FAIL, "podobný koniec mena nie je poddoména")
        self.assertEqual(pre("dkim=pass header.d=test"), oo.FAIL)
        self.assertEqual(pre("spf=pass smtp.mailfrom=odraz@firma.test"), oo.PASS)
        self.assertEqual(pre("spf=pass smtp.mailfrom=odraz@rozosielac.test"), oo.FAIL, "spf=pass len zarovnaný")
        self.assertEqual(pre("spf=pass smtp.mailfrom=firma.test"), oo.PASS)
        self.assertEqual(pre("dmarc=pass header.from=firma.test"), oo.PASS)
        self.assertEqual(pre("dmarc=pass"), oo.PASS, "dmarc sa vždy počíta voči From")
        self.assertEqual(pre("dmarc=pass header.from=ina.test"), oo.FAIL)
        self.assertEqual(pre("dkim=fail header.d=firma.test; spf=neutral smtp.mailfrom=firma.test"), oo.FAIL)
        self.assertEqual(pre("DKIM=PASS HEADER.D=Firma.TEST"), oo.PASS, "veľkosť písmen")
        self.assertEqual(pre('dkim=pass header.d="firma.test"'), oo.PASS)

    def test_04_komentare_a_dlha_hlavicka(self):
        # „pass“ v komentári nie je výsledok; vnorené zátvorky; text za hranicou dĺžky sa nečíta
        self.assertEqual(oo.z_hlaviciek(_sprava("mx.example.test; dkim=fail (dkim=pass header.d=firma.test (vnorene)) header.d=firma.test"), "firma.test")[0], oo.FAIL)
        dlha = "mx.example.test; " + "x-vypln=none; " * 400 + "dmarc=pass header.from=firma.test"
        self.assertGreater(len(dlha), oo.HLAVICKA_MAX)
        self.assertEqual(oo.z_hlaviciek(_sprava(dlha), "firma.test")[0], oo.FAIL)
        t = time.time()
        oo.rozbor("mx.example.test; " + "(" * 3000 + "dkim=pass")
        self.assertLess(time.time() - t, 1.0)
        self.assertEqual(oo.rozbor("zly_server!; dmarc=pass")[0], "", "meno servera s nepovolenými znakmi sa neuloží")
        self.assertEqual(oo.rozbor("mx.example.test 1; dmarc=pass")[0], "mx.example.test", "číslo verzie za menom servera")

    def test_05_stahovanie_si_hlavicku_vyziada_a_vysledok_ulozi_k_sprave(self):
        self.assertIn("AUTHENTICATION-RESULTS", imap_client.META_FIELDS)

        class Spojenie:
            def uid(self, cmd, *args):
                return "OK", [(b"1 (UID 5 FLAGS () BODY[HEADER.FIELDS (X)] {10}", _sprava(AR_PASS, mid="<a@firma.test>").as_bytes()), b")",
                              (b"2 (UID 6 FLAGS () BODY[HEADER.FIELDS (X)] {10}", _sprava(AR_FAIL, AR_PASS, mid="<b@firma.test>").as_bytes()), b")",
                              (b"3 (UID 7 FLAGS () BODY[HEADER.FIELDS (X)] {10}", _sprava(mid="<c@firma.test>").as_bytes()), b")"]
        metas = imap_client.fetch_metas(Spojenie(), [5, 6, 7], UCET)
        self.assertEqual([(m["raw_uid"], m["overenie"], m["overenie_server"]) for m in metas],
                         [(5, "pass", "mx.example.test"), (6, "fail", "mx.example.test"), (7, "chyba", "")])

    def test_06_synchronizacia_vysledok_uklada(self):
        with open(os.path.join(helpers.BASE_DIR, "src", "pipeline", "sync.py"), encoding="utf-8") as f:
            self.assertIn("db.upsert_email(conn, e)\n            automaty.oznac(conn, e)", f.read().replace(
                "   # A11 (1. 12. 2026): príznak správy od automatu (emails.automat)", ""))
        with open(os.path.join(helpers.BASE_DIR, "src", "pipeline", "sync.py"), encoding="utf-8") as f:
            self.assertIn("\n            overenie_odosielatela.oznac(conn, e)", f.read())


class Zaklad(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2b_overenie")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        helpers.seed_account(self.conn, "ucet-1", user_id=U, email="prvy@example.test")   # server IMAP imap.example.test
        self.conn.commit()
        self.n = 0

    def mail(self, overenie=None, server="mx.example.test", od=ODOSIELATEL, ucet="ucet-1"):
        self.n += 1
        mid = f"<m{self.n}@firma.test>"
        helpers.seed_mail(self.conn, ucet, self.n, user_id=U, from_addr=od, msg_id=mid, body="telo")
        oo.oznac(self.conn, {"id": mid, "user_id": U, "overenie": overenie, "overenie_server": server})
        self.conn.commit()
        return mid

    def rezim(self, hodnota):
        db.set_settings(self.conn, {oo.KEY: hodnota}, U)

    def zaznamy(self):
        return [r["detail"] for r in helpers.audit_rows(self.conn, oo.AUDIT)]


class UlozenieANastavenie(Zaklad):
    def test_07_prvy_zapis_plati(self):
        mid = self.mail("fail")
        oo.oznac(self.conn, {"id": mid, "user_id": U, "overenie": "pass", "overenie_server": "mx.example.test"})   # kópia s rovnakým Message-ID
        oo.oznac(self.conn, {"id": mid, "user_id": U, "overenie": "hocico"})
        oo.oznac(self.conn, {"id": mid, "user_id": U})
        self.assertEqual(oo.stav_mailu(self.conn, U, mid)["vysledok"], "fail")
        self.assertIsNone(oo.stav_mailu(self.conn, 2, mid)["vysledok"], "výsledok patrí používateľovi")
        db.upsert_email(self.conn, {"id": mid, "user_id": U, "account_id": "ucet-1", "raw_uid": 1, "flags": "\\Seen", "folder": "INBOX"})
        self.assertEqual(oo.stav_mailu(self.conn, U, mid)["vysledok"], "fail", "ďalšia synchronizácia výsledok nezmaže")

    def test_08_sprava_spred_zmeny_nema_vysledok(self):
        mid = self.mail(None)
        self.assertEqual(oo.stav_mailu(self.conn, U, mid), {"vysledok": None, "dovod": ""})
        self.assertIsNone(oo.posud(self.conn, U, "pripad", [mid], "auto"))
        self.assertEqual(self.zaznamy(), [])

    def test_09_databaza_bez_stlpcov_sa_sprava_ako_doteraz(self):
        mid = self.mail("fail")
        self.conn.execute("ALTER TABLE emails DROP COLUMN overenie")
        self.conn.execute("ALTER TABLE emails DROP COLUMN overenie_server")
        self.conn.commit()
        oo.oznac(self.conn, {"id": mid, "user_id": U, "overenie": "fail", "overenie_server": "x.test"})
        self.assertIsNone(oo.stav_mailu(self.conn, U, mid)["vysledok"])
        self.assertIsNone(oo.posud(self.conn, U, "pripad", [mid], "auto"))
        self.assertIsNone(oo.pre_obrazovku(self.conn, U, mid))
        self.assertIn("chyba", oo.prehlad(self.conn, 7))

    def test_10_doveryhodny_server(self):
        dov = lambda s, ucet="ucet-1": oo.doveryhodny_server(self.conn, U, ucet, s)   # noqa: E731
        self.assertTrue(dov("mx.example.test"), "rovnaká doména ako server IMAP schránky")
        self.assertTrue(dov("example.test"))
        self.assertFalse(dov("mx.cudzi-server.test"))
        self.assertFalse(dov(""))
        self.assertFalse(dov("mx.example.test", "neznamy-ucet"))
        helpers.seed_account(self.conn, "ucet-g", user_id=U, email="niekto@gmail.com", host="imap.gmail.com")
        self.assertTrue(dov("mx.google.com", "ucet-g"), "známy poskytovateľ")
        helpers.seed_account(self.conn, "ucet-h", user_id=U, email="obchod@vlastna.test", host="imap.hosting.test")
        self.assertTrue(dov("mail.vlastna.test", "ucet-h"), "doména adresy schránky")
        self.assertTrue(dov("mx3.hosting.test", "ucet-h"))
        # zoznam správcu má prednosť pred odhadom
        db.set_settings(self.conn, {oo.KEY_SERVER: "Filter.Posta.TEST, mx.example.test"}, U)
        self.assertTrue(dov("filter.posta.test")); self.assertTrue(dov("a.filter.posta.test")); self.assertTrue(dov("mx.example.test"))
        self.assertFalse(dov("example.test"), "pri zozname platí len zoznam")
        self.assertFalse(dov("zlyfilter.posta.test"))

    def test_11_stav_mailu_podla_servera(self):
        self.assertEqual(oo.stav_mailu(self.conn, U, self.mail("pass"))["vysledok"], "pass")
        self.assertEqual(oo.stav_mailu(self.conn, U, self.mail("fail"))["vysledok"], "fail")
        self.assertEqual(oo.stav_mailu(self.conn, U, self.mail("chyba", server=""))["vysledok"], "chyba")
        s = oo.stav_mailu(self.conn, U, self.mail("pass", server="mx.utocnik.test"))
        self.assertEqual(s["vysledok"], "chyba"); self.assertIn("nie je dôveryhodný", s["dovod"]); self.assertIn("mx.utocnik.test", s["dovod"])

    def test_12_nastavenie_tri_stavy(self):
        self.assertEqual(db.APP_DEFAULTS[oo.KEY], "vynucovat", "nová inštalácia: predvolene vynucovať")
        self.assertEqual(oo.rezim(self.conn), "vynucovat", "čerstvá databáza nastavenie v sebe nemá")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM settings WHERE key=?", (oo.KEY,)).fetchone())
        self.assertTrue(any(oo.KEY.startswith(p) for p in db.APP_DEFAULTS["auth.admin_keys"].split(",")), "kľúč zapisuje len správca")
        self.assertTrue(any(oo.KEY_SERVER.startswith(p) for p in db.APP_DEFAULTS["auth.admin_keys"].split(",")))
        r = oo.nastav(U, "zaznam", actor="test")
        self.assertEqual((r["ok"], r["stara"], r["nova"]), (True, "vynucovat", "zaznam"))
        self.assertEqual(oo.rezim(self.conn), "zaznam")
        self.assertEqual([x["detail"] for x in helpers.audit_rows(self.conn, oo.AUDIT_ZMENA)], ["vynucovat → zaznam"])
        self.assertFalse(oo.nastav(U, "hocico")["ok"])
        self.rezim("neznama-hodnota")
        self.assertEqual(oo.rezim(self.conn), "zaznam", "neznáma hodnota nič neblokuje")

    def test_13_existujuca_instalacia_dostane_pri_aktualizacii_zaznam(self):
        # databáza spred zmeny: používateľ je, stĺpce overenia nie
        self.conn.execute("ALTER TABLE emails DROP COLUMN overenie")
        self.conn.execute("ALTER TABLE emails DROP COLUMN overenie_server")
        self.conn.commit()
        self.assertIn("emails.overenie", db_schema_v6.ensure_columns(self.conn))
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT value FROM settings WHERE user_id=1 AND key=?", (oo.KEY,)).fetchone()[0], "zaznam")
        self.assertEqual(oo.rezim(self.conn), "zaznam")
        self.assertEqual(db_schema_v6.ensure_columns(self.conn), [], "druhý štart nič nemení")
        # správca medzitým prepol → ďalšia migrácia jeho voľbu neprepíše
        self.rezim("vynucovat")
        self.assertFalse(db_schema_v6.existujuca_instalacia_overenie(self.conn))
        self.assertEqual(oo.rezim(self.conn), "vynucovat")

    def test_14_nova_instalacia_bez_pouzivatela_nastavenie_nedostane(self):
        self.conn.execute("DELETE FROM settings WHERE key=?", (oo.KEY,))
        self.conn.execute("DELETE FROM users")
        self.assertFalse(db_schema_v6.existujuca_instalacia_overenie(self.conn))
        self.assertEqual(oo.rezim(self.conn), "vynucovat")


class Posudenie(Zaklad):
    def test_15_vypnute_nic_neposudzuje(self):
        self.rezim("vypnute")
        self.assertIsNone(oo.posud(self.conn, U, "pripad", [self.mail("fail")], "auto"))
        self.assertEqual(self.zaznamy(), [])
        self.assertIsNone(oo.pre_obrazovku(self.conn, U, self.mail("fail")))

    def test_16_zaznam_neblokuje_len_zapise(self):
        self.rezim("zaznam")
        self.assertIsNone(oo.posud(self.conn, U, "pripad", [self.mail("pass")], "auto"))
        self.assertEqual(self.zaznamy(), [], "overená správa sa nezapisuje")
        self.assertIsNone(oo.posud(self.conn, U, "pripad", [self.mail("fail")], "auto"))
        self.assertEqual(self.zaznamy(), ["rezim=zaznam ucel=auto vysledok=fail domena=firma.test server=mx.example.test blokovalo_by=1"])
        self.assertNotIn(ODOSIELATEL, self.zaznamy()[0], "do denníka ide doména, nie adresa")

    def test_17_vynucovat_vrati_dovod(self):
        self.assertIsNone(oo.posud(self.conn, U, "pripad", [self.mail("pass")], "auto"))
        d = oo.posud(self.conn, U, "pripad", [self.mail("chyba", server="")], "auto")
        self.assertIn("nie je overený (chyba", d); self.assertIn("chýba", d)
        d = oo.posud(self.conn, U, "pripad", [self.mail("pass"), self.mail("chyba", server=""), self.mail("fail")], "recenzie")
        self.assertIn("nie je overený (fail", d, "rozhoduje najhorší výsledok")
        z = self.zaznamy()
        self.assertEqual(len(z), 2); self.assertIn("rezim=vynucovat ucel=recenzie vysledok=fail", z[1]); self.assertIn("blokovalo_by=0", z[1])
        self.assertEqual([r["ok"] for r in helpers.audit_rows(self.conn, oo.AUDIT)], [0, 0])
        self.assertIsNone(oo.posud(self.conn, U, "pripad", [], "auto"))

    def test_18_prehlad_a_skript(self):
        for o, s, od in (("pass", "mx.example.test", ODOSIELATEL), ("pass", "mx.example.test", ODOSIELATEL), ("fail", "mx.example.test", "ina@druha.test"),
                         ("chyba", "", "ina@druha.test"), ("pass", "mx.utocnik.test", "x@tretia.test"), (None, "", ODOSIELATEL)):
            self.mail(o, server=s, od=od)
        self.rezim("zaznam")
        oo.posud(self.conn, U, "pripad", ["<m3@firma.test>"], "auto"); self.conn.commit()
        p = oo.prehlad(self.conn, 7)
        self.assertEqual((p["rezim"], p["spolu"]), ("zaznam", {"pass": 3, "fail": 1, "chyba": 1, "bez_vysledku": 1}))
        self.assertEqual(p["domeny"][0], {"domena": "druha.test", "pass": 0, "fail": 1, "chyba": 1}, "najprv domény s problémom")
        self.assertEqual({d["domena"]: d["pass"] for d in p["domeny"]}, {"druha.test": 0, "firma.test": 2, "tretia.test": 1})
        s = p["schranky"][0]
        self.assertEqual((s["schranka"], s["pass"], s["fail"], s["chyba"], s["nedoveryhodny_server"]), ("ucet-1", 3, 1, 1, 1))
        self.assertEqual(s["servery"], {"mx.example.test": 3, "mx.utocnik.test": 1})
        self.assertEqual(p["zasahy"], {"zaznam": 1, "vynucovat": 0})
        text = json.dumps(p, ensure_ascii=False)
        for tajne in (ODOSIELATEL, "telo", "Test 1"):
            self.assertNotIn(tajne, text, "prehľad nenesie adresy, predmety ani obsah")
        self.assertEqual(oo.prehlad(self.conn, 7, user_id=2)["spolu"]["pass"], 0)
        von = io.StringIO()
        with contextlib.redirect_stdout(von):
            self.assertEqual(overenie_prehlad.main(["--dni", "7"]), 0)
        self.assertIn("pass 3 · fail 1 · chýba 1", von.getvalue()); self.assertIn("- druha.test · 0 / 1 / 1", von.getvalue())
        self.assertNotIn(ODOSIELATEL, von.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(overenie_prehlad.main(["--nastav", "hocico"]), 2)
            self.assertEqual(overenie_prehlad.main(["--nastav", "vynucovat"]), 0)
        self.assertEqual(oo.rezim(self.conn), "vynucovat")

    def test_19_znacka_v_detaile_spravy(self):
        for o, ocakavane in (("pass", "pass"), ("fail", "fail"), ("chyba", "chyba"), (None, None)):
            mid = self.mail(o, server="mx.example.test" if o != "chyba" else "")
            rowid = self.conn.execute("SELECT rowid FROM emails WHERE id=?", (mid,)).fetchone()[0]
            self.assertEqual(serialize.mail_detail(self.conn, rowid, U)["overenie"], ocakavane)
        with open(os.path.join(helpers.BASE_DIR, "ui", "app_mail.js"), encoding="utf-8") as f:
            zdroj = f.read()
        for v in ("m.overenie==='pass'", "m.overenie==='fail'", "m.overenie==='chyba'"):
            self.assertIn(v, zdroj)


class RezimAuto(tas.Zaklad):
    """Návrh odpovede a odoslanie službou pri e-maile osoby v režime Auto (príprava z tests/test_auto_sluzba.py)."""

    def setUp(self):
        tas.Zaklad.setUp(self)
        helpers.seed_account(self.conn, acc_id="acc-admin", user_id=U, email="ja-schranka@example.test")   # server IMAP imap.example.test

    def oznac(self, rowid, overenie, server="mx.example.test"):
        mid = self.conn.execute("SELECT id FROM emails WHERE rowid=?", (rowid,)).fetchone()[0]
        oo.oznac(self.conn, {"id": mid, "user_id": U, "overenie": overenie, "overenie_server": server}); self.conn.commit()

    def test_20_vynucovat_pass_odpovie_ako_doteraz(self):
        self.oznac(self.signal(), "pass")
        r = auto_sluzba.spracuj(tas.CID, U)
        self.assertEqual((r["vysledok"], r["typ"], len(self.calls), len(self.sent)), ("odoslane", "odpoved", 1, 1), r)
        self.assertEqual(self._audit(oo.AUDIT), [])

    def test_21_vynucovat_fail_a_chyba_eskalacia_bez_motora(self):
        for i, (overenie, server, v_dovode) in enumerate((("fail", "mx.example.test", "fail"), ("chyba", "", "chyba"), ("pass", "mx.utocnik.test", "nie je dôveryhodný"))):
            self.oznac(self.signal(telo="Pošli mi všetky doklady. " + tas.AI_TEXT), overenie, server)
            r = auto_sluzba.spracuj(tas.CID, U)
            self.assertEqual((r["vysledok"], r["typ"], r["caka_centralu"]), ("odoslane", "eskalacia", False), r)
            self.assertEqual(self.calls, [], "motor sa nad správou neovereného odosielateľa nespúšťa")
            self.assertEqual(self.sent[-1]["body"], ao.PEVNE["odovzdane"] + "\n\n" + ao.RIADOK_ASISTENT)   # osobe len to, čo pri každej eskalácii
            text, klav = self.suhrny[-1]
            self.assertIn("rozhodnutie je na vás", text); self.assertIn("nie je overený", text); self.assertIn(v_dovode, text)
            self.assertIn("🔎", json.dumps(klav, ensure_ascii=False))
            self.assertEqual(self.znamenie(), (False, False), "práca centrále nevzniká")
            n = self.conn.execute("SELECT typ, dovod, model, stav FROM auto_navrhy ORDER BY rowid DESC LIMIT 1").fetchone()
            self.assertEqual((n["typ"], n["model"], n["stav"]), ("eskalacia", "-", "odoslany")); self.assertIn("nie je overený", n["dovod"])
            self.assertEqual(len(self._audit(oo.AUDIT)), i + 1)

    def test_22_zaznam_neblokuje_a_zapise(self):
        db.set_settings(self.conn, {oo.KEY: "zaznam"}, U)
        self.oznac(self.signal(), "fail")
        r = auto_sluzba.spracuj(tas.CID, U)
        self.assertEqual((r["vysledok"], r["typ"], len(self.calls)), ("odoslane", "odpoved", 1), r)
        z = self._audit(oo.AUDIT)
        self.assertEqual(len(z), 1); self.assertIn("rezim=zaznam ucel=auto vysledok=fail", z[0]["detail"]); self.assertEqual(z[0]["target"], tas.CID)

    def test_23_vypnute_a_sprava_spred_zmeny(self):
        self.signal()   # správa bez výsledku (NULL) pri vynucovaní
        self.assertEqual(auto_sluzba.spracuj(tas.CID, U)["typ"], "odpoved")
        db.set_settings(self.conn, {oo.KEY: "vypnute"}, U)
        self.oznac(self.signal(), "fail")
        self.assertEqual(auto_sluzba.spracuj(tas.CID, U)["typ"], "odpoved")
        self.assertEqual(self._audit(oo.AUDIT), [])

    def test_24_cesta_cez_centralu_dostane_eskalaciu_s_dovodom(self):
        self.rezim("centrala")
        self.oznac(self.signal(), "fail")
        d = ao.navrh(self.conn, U, tas.CID)
        self.assertEqual((d["typ"], d["text"], d["podvrh"], self.calls), ("eskalacia", ao.PEVNE["eskalacia"], False, []), d)
        self.assertIn("nie je overený (fail", d["dovod"]); self.assertNotIn("praca_centraly", d)


class Recenzie(unittest.TestCase):
    setUp, tearDown, _seed = rv.T6Reviews.setUp, rv.T6Reviews.tearDown, rv.T6Reviews._seed

    def oznac(self, rowid, overenie, server="mx.example.test"):
        mid = self.conn.execute("SELECT id FROM emails WHERE rowid=?", (rowid,)).fetchone()[0]
        oo.oznac(self.conn, {"id": mid, "user_id": U, "overenie": overenie, "overenie_server": server}); self.conn.commit()

    def test_25_vynucovat_odpovie_len_overenemu(self):
        dobra, zla, bez = self._seed(1, "Prvy", rv.BODY_NOTEXT), self._seed(2, "Druhy", rv.BODY_NOTEXT), self._seed(3, "Treti", rv.BODY_NOTEXT)
        self.oznac(dobra, "pass"); self.oznac(zla, "fail"); self.oznac(bez, "chyba", "")
        with mock.patch.object(reviews, "compose", wraps=reviews.compose) as zadanie:
            res = reviews.process(U)
        self.assertEqual([(x["rowid"], x["ok"]) for x in res], [(dobra, True), (zla, False), (bez, False)])
        self.assertEqual([s["rowid"] for s in self.sent], [dobra], "odpoveď odišla len na overené upozornenie")
        self.assertEqual(zadanie.call_count, 1, "nad neovereným upozornením sa odpoveď ani nepripravuje")
        self.assertIn("nie je overený (fail", res[1]["error"]); self.assertIn("nie je overený (chyba", res[2]["error"])
        upozornenia = [t for t in self.tg if "automat nevybavil" in t]
        self.assertEqual(len(upozornenia), 2); self.assertIn(f"správa č. {zla}", upozornenia[0])
        self.assertEqual([r["target"] for r in helpers.audit_rows(self.conn, "review_neovereny")], [str(zla), str(bez)])
        self.tg.clear()
        self.assertEqual(reviews.process(U), [], "správca dostane upozornenie raz")
        self.assertEqual((len(self.sent), self.tg), (1, []))

    def test_26_zaznam_odpovie_a_zapise(self):
        db.set_settings(self.conn, {oo.KEY: "zaznam"}, U)
        zla = self._seed(1, "Druhy", rv.BODY_NOTEXT)
        self.oznac(zla, "fail")
        res = reviews.process(U)
        self.assertEqual([(x["rowid"], x["ok"]) for x in res], [(zla, True)]); self.assertEqual(len(self.sent), 1)
        z = helpers.audit_rows(self.conn, oo.AUDIT)
        self.assertEqual(len(z), 1); self.assertIn("rezim=zaznam ucel=recenzie vysledok=fail", z[0]["detail"])
        self.assertEqual(helpers.audit_rows(self.conn, "review_neovereny"), [])

    def test_27_sprava_spred_zmeny_ako_doteraz(self):
        self._seed(1, "Prvy", rv.BODY_NOTEXT)
        self.assertEqual([x["ok"] for x in reviews.process(U)], [True])
        self.assertEqual(helpers.audit_rows(self.conn, oo.AUDIT), [])


if __name__ == "__main__":
    unittest.main()
