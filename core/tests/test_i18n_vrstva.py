"""Jazyková vrstva (krok 0, 22. 11. 2026): src/i18n (Tx, Txn, Tx_, Txi, jazyk požiadavky), src/api/routes_i18n (stránka, slovník, jazyk účtu),
ui/assets/i18n.js (v programe node). Slovník vrstvy je v týchto testoch vlastný (dočasný priečinok); texty prihlásenia a Portálu
nad skutočným slovníkom overuje tests/test_i18n_prihlasenie_portal.py."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests import helpers
from src import i18n
from src.api import routes_i18n
from src.store import db

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLOVNIK = {"ui_a": {"oblast": "ui_a", "texty": {"Uložiť": "Save", "Zmazať ${n} správ?": "Delete ${n} emails?"}, "kontext": {"Názov": "Title"},
                    "pocet": {"mail": ["email", "emails"], "maily": ["email", "emails"], "mailov": ["email", "emails"]}},
           "ui_b": {"oblast": "ui_b", "texty": {"Zrušiť": "Cancel"}, "kontext": {"Názov": "Name"}, "pocet": {}},
           "sluzba_x": {"oblast": "sluzba_x", "texty": {"neplatný e-mail": "invalid email", "Prípad {cid}: {n} správ": "Case {cid}: {n} messages",
                                  "⏳ čaká na doručenie mostom": "⏳ waiting for delivery by the bridge"},
                        "kontext": {"zapísané": "written"}, "pocet": {"vec": ["item", "items"], "veci": ["item", "items"], "vecí": ["item", "items"]}},
           "sluzba_y": {"oblast": "sluzba_y", "texty": {}, "kontext": {"zapísané": "registered"}, "pocet": {}}}


class SVlastnymSlovnikom(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="i18n-vrstva-")
        os.makedirs(os.path.join(self.tmp, "en"))
        for obl, d in SLOVNIK.items():
            with open(os.path.join(self.tmp, "en", obl + ".json"), "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
        p = mock.patch.object(i18n, "_DIR", self.tmp)
        p.start()
        i18n._slovniky.clear()
        i18n.nastav_jazyk(None)
        for uprac in ((p.stop,), (i18n._slovniky.clear,), (shutil.rmtree, self.tmp, True), (i18n.nastav_jazyk, None)):
            self.addCleanup(*uprac)


class TVrstva(SVlastnymSlovnikom):
    def test_01_slovencina_vracia_vstup_nezmeneny(self):
        for text in ("neplatný e-mail", "  text s medzerami ", "text, ktorý v slovníku nie je", "", "{nie} je zástupné miesto"):
            self.assertIs(i18n.Tx(text), text)
            self.assertIs(i18n.Txi(text), text)
            self.assertIs(i18n.Tx_(text), text)
        self.assertIsNone(i18n.Tx(None))
        self.assertEqual(i18n.Tx("Prípad {cid}: {n} správ", cid="c1", n=5), "Prípad c1: 5 správ")
        self.assertEqual([i18n.Txn(n, ("vec", "veci", "vecí")) for n in (0, 1, 2, 4, 5, 21)], ["vecí", "vec", "veci", "veci", "vecí", "vecí"])
        self.assertEqual([i18n.Txn(n, ("deň", "dni")) for n in (0, 1, 3)], ["dni", "deň", "dni"])
        self.assertEqual(i18n.Txn(0, "veci"), "veci")                      # tvar, ktorý vybral kód, sa v slovenčine nemení (ani pri nule)

    def test_02_anglictina_preklad_medzery_a_zastupne_miesta(self):
        with i18n.v_jazyku("en"):
            self.assertEqual(i18n.Tx("neplatný e-mail"), "invalid email")
            self.assertEqual(i18n.Tx("  neplatný e-mail \n"), "  invalid email \n")
            self.assertEqual(i18n.Tx("Prípad {cid}: {n} správ", cid="c1", n=5), "Case c1: 5 messages")
            self.assertEqual(i18n.Tx("neplatný e-mail", "sluzba_y"), "invalid email")        # kontext navyše nevadí
            self.assertEqual([i18n.Txn(n, ("vec", "veci", "vecí")) for n in (0, 1, 2, 5)], ["items", "item", "items", "items"])
            self.assertEqual(i18n.Txn(1, "vec"), "item")
            self.assertEqual("%d %s" % (3, i18n.Txn(3, "veci")), "3 items")
            self.assertIs(i18n.Tx_("neplatný e-mail"), "neplatný e-mail")                    # označenie neprekladá
            self.assertEqual(i18n.Txi("neplatný e-mail"), "neplatný e-mail")                 # jazyk inštalácie je slovenčina
        self.assertEqual(i18n.Tx("neplatný e-mail"), "neplatný e-mail")                      # po bloku späť jazyk inštalácie

    def test_03_chybajuci_preklad_je_viditelny(self):
        with i18n.v_jazyku("en"), mock.patch("builtins.print") as vypis:
            self.assertEqual(i18n.Tx("text bez prekladu"), "[text bez prekladu]")
            self.assertEqual(i18n.Tx(" text bez prekladu "), " [text bez prekladu] ")
            self.assertEqual(i18n.Txn(2, "kusy"), "[kusy]")
            self.assertEqual(i18n.Tx("zapísané"), "[zapísané]")                              # rôzne znenia v oblastiach: bez mena oblasti nie
            self.assertEqual(i18n.Tx("zapísané", "sluzba_y"), "registered")
            self.assertEqual(i18n.Tx("zapísané", _kontext="sluzba_x"), "written")
            self.assertEqual(i18n.Tx("Uložiť"), "[Uložiť]")                                  # texty obrazovky služba nepozná
        self.assertEqual(sum("text bez prekladu" in str(c) for c in vypis.call_args_list), 1)   # do záznamu len raz

    def test_04_jazyk_poziadavky_poradie(self):
        self.assertEqual(i18n.z_poziadavky("en", lambda: "sk")(), "en")                      # cookie zariadenia má prednosť
        self.assertEqual(i18n.z_poziadavky(None, lambda: "en")(), "en")                      # potom účet
        self.assertEqual(i18n.z_poziadavky("xx", lambda: None)(), "sk")                      # potom inštalácia (predvolene sk)
        with mock.patch.dict(db.APP_DEFAULTS, {"ui.language": "en"}):
            self.assertEqual(i18n.z_poziadavky(None, None)(), "en")
            self.assertEqual(i18n.Tx("neplatný e-mail"), "invalid email")                    # mimo požiadavky platí jazyk inštalácie
            self.assertEqual(i18n.Txi("neplatný e-mail"), "invalid email")
            self.assertEqual(i18n.z_poziadavky("sk", None)(), "sk")
        with mock.patch.dict(db.APP_DEFAULTS, {"ui.language": "de"}):
            self.assertEqual(i18n.jazyk_instalacie(), "sk")
        volani = []
        i18n.nastav_jazyk(lambda: volani.append(1) or "en")
        self.assertEqual((i18n.jazyk(), i18n.jazyk(), len(volani)), ("en", "en", 1))         # funkcia sa vyhodnotí raz, až pri prvom preklade
        i18n.nastav_jazyk(lambda: 1 / 0)
        self.assertEqual(i18n.jazyk(), "sk")                                                 # chyba pri zisťovaní = jazyk inštalácie

    def test_05_znacka_v_datach_sa_preklada_len_pri_vypise(self):
        caka = "⏳ čaká na doručenie mostom"                                                   # tak ju služba zapisuje do tela správy (doplnok R2b)
        ulozene = "Dobrý deň, posielam podklady.\n" + caka
        self.assertIs(i18n.znacky(ulozene, [caka]), ulozene)
        with i18n.v_jazyku("en"):
            self.assertEqual(i18n.znacky(ulozene, [caka, "🚫 zrušené"]), "Dobrý deň, posielam podklady.\n⏳ waiting for delivery by the bridge")
            self.assertTrue(ulozene.endswith(caka))                                           # program značku ďalej hľadá v slovenskom znení
            self.assertEqual(i18n.Tx(caka), "⏳ waiting for delivery by the bridge")

    def test_06_slovnik_obrazovky_a_odtlacok(self):
        d = i18n.pre_obrazovku("en", ["ui_a"])
        self.assertEqual((d["t"]["Uložiť"], d["k"], d["p"]["mailov"]), ("Save", {"ui_a": {"Názov": "Title"}}, ["email", "emails"]))
        self.assertNotIn("Zrušiť", d["t"])
        vsetky = i18n.pre_obrazovku("en", ["ui_*", "sluzba_x"])
        self.assertEqual((vsetky["t"]["Zrušiť"], sorted(vsetky["k"])), ("Cancel", ["ui_a", "ui_b"]))
        self.assertNotIn("neplatný e-mail", vsetky["t"])                                      # texty služby sa obrazovke neposielajú
        stary = i18n.odtlacok("en")
        with open(os.path.join(self.tmp, "en", "ui_b.json"), "w", encoding="utf-8") as f:
            json.dump(dict(SLOVNIK["ui_b"], texty={"Zrušiť": "Abort"}), f, ensure_ascii=False)
        i18n._slovniky["en"]["overene"] = 0                                                   # ďalšie čítanie skontroluje súbory
        self.assertNotEqual(i18n.odtlacok("en"), stary)
        self.assertEqual(i18n.pre_obrazovku("en", ["ui_b"])["t"]["Zrušiť"], "Abort")


class FalosnaPoziadavka:
    def __init__(self, cookies=None, path="/", hlavicky=None, user=None):
        self.cookies, self.path, self.headers, self.user = cookies or {}, path, hlavicky or {}, user
        self.kod, self.hlavicky, self.telo, self.wfile = None, [], b"", self
        self._cookie, self._auth_user, self._sec_headers, self.end_headers = self.cookies.get, lambda: self.user, lambda: [], lambda: None
        self.send_header = lambda k, v: self.hlavicky.append((k, v))

    def send_response(self, kod): self.kod = kod
    def write(self, data): self.telo += data
    def _send(self, body, ctype="text/plain", code=200, extra_headers=None): self.kod, self.telo = code, body if isinstance(body, bytes) else body.encode()


STRANKA = b'<!DOCTYPE html>\n<html lang="sk">\n<body><h1 data-i18n>Ulo\xc5\xbei\xc5\xa5</h1>\n<script src="/assets/i18n.js" data-oblasti="ui_a"></script>\n<script src="/x.js"></script></body></html>'


class TRozhranie(SVlastnymSlovnikom):
    def setUp(self):
        super().setUp()
        helpers.redirect_audit_log()
        helpers.tmp_db("i18n_vrstva")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)

    def test_01_stranka_v_slovencine_len_oznami_jazyky(self):
        h = FalosnaPoziadavka()
        routes_i18n.nastav(h)
        von = routes_i18n.html(h, STRANKA)
        self.assertIn(b'<script src="/assets/i18n.js" data-oblasti="ui_a" data-lang="sk" data-jazyky="sk,en"></script>\n<script src="/x.js">', von)
        self.assertNotIn(b"/i18n/", von)
        self.assertIn(b'<html lang="sk">', von)
        self.assertEqual(routes_i18n.html(h, b"<html><body>bez vrstvy</body></html>"), b"<html><body>bez vrstvy</body></html>")

    def test_02_stranka_v_anglictine_dostane_slovnik(self):
        h = FalosnaPoziadavka({"lang": "en"})
        routes_i18n.nastav(h)
        von = routes_i18n.html(h, STRANKA).decode()
        adresa = "/i18n/en.%s.js" % i18n.odtlacok("en")
        self.assertIn('data-lang="en" data-jazyky="sk,en"></script><script src="%s?o=ui_a"></script>\n<script src="/x.js">' % adresa, von)
        self.assertIn('<html lang="en">', von)
        s = FalosnaPoziadavka(path=adresa + "?o=ui_a")
        self.assertTrue(routes_i18n.handle_get(s, adresa))
        self.assertEqual(s.kod, 200)
        self.assertIn(("Cache-Control", "public, max-age=31536000, immutable"), s.hlavicky)
        self.assertTrue(s.telo.decode().startswith('I18N.slovnik("en",{"t":{"Uložiť":"Save"'))
        stara = FalosnaPoziadavka(path="/i18n/en.000000.js?o=ui_a")                          # adresa so starým odtlačkom: obsah áno, pamätať nie
        routes_i18n.handle_get(stara, "/i18n/en.000000.js")
        self.assertIn(("Cache-Control", "no-store"), stara.hlavicky)
        for zla in ("/i18n/sk.abcdef0.js?o=ui_a", "/i18n/de.abcdef0.js?o=ui_a", adresa + "?o=../x", adresa):
            z = FalosnaPoziadavka(path=zla)
            self.assertTrue(routes_i18n.handle_get(z, zla.split("?")[0]))
            self.assertEqual(z.kod, 404, zla)
        self.assertFalse(routes_i18n.handle_get(FalosnaPoziadavka(), "/i18n/hocico"))

    def test_03_jazyk_uctu(self):
        u = {"id": 7}
        h = FalosnaPoziadavka({"sid": "x"}, user=u)
        self.assertTrue(routes_i18n.handle_post(h, "/api/i18n/jazyk", {"lang": "en"}))
        self.assertEqual((h.kod, json.loads(h.telo)), (200, {"ok": True, "lang": "en"}))
        self.assertEqual(db.get_setting(self.conn, "ui.language", 7), "en")
        self.assertEqual(db.get_setting(self.conn, "ui.language", 8), "sk")                   # iný účet má jazyk inštalácie
        routes_i18n.nastav(h)
        self.assertEqual(i18n.jazyk(), "en")                                                  # bez cookie lang platí jazyk účtu
        routes_i18n.nastav(FalosnaPoziadavka({"sid": "x", "lang": "sk"}, user=u))
        self.assertEqual(i18n.jazyk(), "sk")                                                  # voľba zariadenia má prednosť
        routes_i18n.nastav(FalosnaPoziadavka({"sid": "x"}, hlavicky={"Authorization": "Bearer abc"}, user=u))
        self.assertEqual(i18n.jazyk(), "sk")                                                  # požiadavka s API kľúčom jazyk účtu nepreberá
        routes_i18n.nastav(FalosnaPoziadavka())
        self.assertEqual(i18n.jazyk(), "sk")
        zla = FalosnaPoziadavka(user=u)
        routes_i18n.handle_post(zla, "/api/i18n/jazyk", {"lang": "de"})
        self.assertEqual(zla.kod, 400)
        self.assertFalse(routes_i18n.handle_post(zla, "/api/ine", {}))


@unittest.skipUnless(shutil.which("node"), "program node nie je nainštalovaný")
class TObrazovka(unittest.TestCase):
    def test_01_i18n_js(self):
        from tests.i18n_obrazovka_node import SKRIPT
        v = subprocess.run(["node", "-e", SKRIPT], env=dict(os.environ, UI=os.path.join(BASE, "ui")), capture_output=True, text=True, timeout=60)
        self.assertEqual(v.returncode, 0, v.stdout[-3000:] + v.stderr[-3000:])
        self.assertIn("OK", v.stdout)


if __name__ == "__main__":
    unittest.main()
