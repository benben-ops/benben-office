"""Bezpečnostné opravy – vlna 1, O1 (30. 11. 2026): prílohy – typ, zobrazenie a názov.

  • v okne (`inline`) len image/png, image/jpeg, image/gif, image/webp; všetko ostatné `attachment` + `application/octet-stream`;
  • odpoveď prílohy nesie CSP služby aj `Content-Security-Policy: sandbox; default-src 'none'`;
  • názov s CR LF nevloží do odpovede hlavičku; názov s diakritikou sa stiahne (predtým spojenie spadlo);
  • pri príjme sa z názvu prílohy odstránia riadiace znaky.
Server beží v procese testu na 127.0.0.1:0 (náhodný voľný port) nad dočasnou databázou; súbory príloh v tests/_tmp."""
import http.client
import os
import shutil
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from tests import helpers
from src.store import db
from src.modules import auth
from src.connectors import imap_client
from src.api import routes_msg, routes_sent, routes_dokumenty

SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
PODVRH = "a.svg\r\nSet-Cookie: zly=1\r\nX-Podvrh: ano"
OKNO = ("image/png", "image/jpeg", "image/gif", "image/webp")


class _H:
    """Náhrada obsluhy požiadavky pre cesty mimo app.py: zachytí volanie `_send` (telo, typ, kód, hlavičky navyše)."""

    def __init__(self, uid=1, path="/"):
        self.uid, self.path, self.odpoved = uid, path, None

    def _auth_user(self):
        return {"id": self.uid, "role": "admin"}

    def _send(self, body, ctype="text/plain; charset=utf-8", code=200, extra_headers=None):
        self.odpoved = {"body": body, "ctype": ctype, "code": code, "hlavicky": list(extra_headers or [])}

    def send_response(self, *a, **kw):   # pôvodná cesta skladala odpoveď ručne (bez CSP) – po oprave sa nesmie použiť
        raise AssertionError("odpoveď prílohy musí ísť cez _send (bezpečnostné hlavičky služby)")

    def hlavicka(self, meno):
        return [v for k, v in self.odpoved["hlavicky"] if k.lower() == meno.lower()]


class PrilohaPosty(unittest.TestCase):
    """GET /api/attachment/<id> – celá cesta cez skutočnú obsluhu HTTP."""

    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_prilohy")
        cls.conn = helpers.init_db_isolated()
        cls.koren = os.path.join(helpers.TMP_DIR, "bezp-prilohy-koren")
        shutil.rmtree(cls.koren, ignore_errors=True)
        os.makedirs(os.path.join(cls.koren, "data", "attachments", "1"))
        from src.api import app as app_mod
        cls.zaplata = mock.patch.object(app_mod, "BASE_DIR", cls.koren)   # cesty príloh počíta app.py od svojho koreňa
        cls.zaplata.start()
        cls.sid = auth.create_session(cls.conn, 1)
        cls.conn.commit()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()
        cls.zaplata.stop()
        cls.conn.close()
        shutil.rmtree(cls.koren, ignore_errors=True)

    def _priloha(self, nazov, mime, data=b"obsah"):
        n = self.conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] + 1
        cesta = os.path.join(self.koren, "data", "attachments", "1", f"subor-{n}")
        with open(cesta, "wb") as f:
            f.write(data)
        cur = self.conn.execute("INSERT INTO attachments(email_id, user_id, filename, mime_type, size_bytes, file_path) VALUES (?,?,?,?,?,?)",
                                (f"<m{n}@test>", 1, nazov, mime, len(data), cesta))
        self.conn.commit()
        return cur.lastrowid

    def _get(self, aid):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request("GET", f"/api/attachment/{aid}", headers={"Cookie": "sid=" + self.sid})
            r = c.getresponse()
            return r.status, r.getheaders(), r.read()
        finally:
            c.close()

    @staticmethod
    def _h(hlavicky, meno):
        return [v for k, v in hlavicky if k.lower() == meno.lower()]

    def test_01_svg_sa_stiahne_ako_binarny_subor(self):
        kod, hl, telo = self._get(self._priloha("obrazok.svg", "image/svg+xml", SVG))
        self.assertEqual((kod, telo), (200, SVG))
        self.assertEqual(self._h(hl, "Content-Type"), ["application/octet-stream"])
        disp = self._h(hl, "Content-Disposition")
        self.assertEqual(len(disp), 1)
        self.assertTrue(disp[0].startswith("attachment;"), disp)

    def test_02_odpoved_ma_csp_sluzby_aj_sandbox(self):
        _, hl, _ = self._get(self._priloha("obrazok.svg", "image/svg+xml", SVG))
        csp = self._h(hl, "Content-Security-Policy")
        self.assertIn("sandbox; default-src 'none'", csp)
        self.assertTrue(any("script-src 'self'" in v for v in csp), csp)
        self.assertEqual(self._h(hl, "X-Content-Type-Options"), ["nosniff"])
        self.assertEqual(self._h(hl, "X-Frame-Options"), ["DENY"])

    def test_03_v_okne_len_styri_typy_obrazkov(self):
        for mime in OKNO:
            _, hl, _ = self._get(self._priloha("o.bin", mime))
            self.assertEqual(self._h(hl, "Content-Type"), [mime])
            self.assertTrue(self._h(hl, "Content-Disposition")[0].startswith("inline;"), mime)
            self.assertIn("sandbox; default-src 'none'", self._h(hl, "Content-Security-Policy"))
        for mime in ("image/svg+xml", "image/bmp", "text/html", "application/pdf", "application/xhtml+xml", "text/xml", "", None, "IMAGE/SVG+XML"):
            _, hl, _ = self._get(self._priloha("o.bin", mime))
            self.assertEqual(self._h(hl, "Content-Type"), ["application/octet-stream"], mime)
            self.assertTrue(self._h(hl, "Content-Disposition")[0].startswith("attachment;"), mime)

    def test_04_nazov_s_cr_lf_neprida_hlavicku(self):
        kod, hl, _ = self._get(self._priloha(PODVRH, "image/svg+xml", SVG))
        self.assertEqual(kod, 200)
        mena = [k.lower() for k, _ in hl]
        self.assertNotIn("set-cookie", mena)
        self.assertNotIn("x-podvrh", mena)
        self.assertEqual(len(self._h(hl, "Content-Disposition")), 1)
        self.assertNotIn("\r", self._h(hl, "Content-Disposition")[0]); self.assertNotIn("\n", self._h(hl, "Content-Disposition")[0])

    def test_05_nazov_s_diakritikou_sa_stiahne(self):
        kod, hl, telo = self._get(self._priloha("faktúra č. 5.pdf", "application/pdf", b"%PDF-1.4"))
        self.assertEqual((kod, telo), (200, b"%PDF-1.4"))
        disp = self._h(hl, "Content-Disposition")[0]
        self.assertIn("filename*=UTF-8''fakt%C3%BAra%20%C4%8D.%205.pdf", disp)
        self.assertIn('filename="fakt_ra _. 5.pdf"', disp)

    def test_06_cudzia_priloha_ostava_404(self):
        aid = self._priloha("moja.png", "image/png")
        self.conn.execute("UPDATE attachments SET user_id=2 WHERE id=?", (aid,)); self.conn.commit()
        self.assertEqual(self._get(aid)[0], 404)


class PrilohaSpravAOdoslanej(unittest.TestCase):
    """Rovnaké pravidlo v /api/msg/attachment/<id> a /api/sent/<id>/attachment/<n> (obsluha zachytená náhradou `_H`)."""

    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_prilohy2")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.koren = helpers.prilohy_do_docasneho(self)
        self.priecinok = os.path.join(self.koren, "data", "attachments", "1")
        os.makedirs(self.priecinok)

    def _spravy(self, nazov, mime, data=SVG):
        cesta = os.path.join(self.priecinok, "subor")
        with open(cesta, "wb") as f:
            f.write(data)
        h = _H(path="/api/msg/attachment/7")
        riadok = {"message_id": 1, "file_path": cesta, "mime_type": mime, "filename": nazov}
        with mock.patch.object(routes_msg.messages, "has_module", lambda conn, uid: True), \
                mock.patch.object(routes_msg.messages, "get_attachment", lambda conn, uid, aid: riadok):
            self.assertTrue(routes_msg.handle_get(h, "/api/msg/attachment/7"))
        return h

    def _odoslana(self, nazov, mime, data=SVG):
        h = _H(path="/api/sent/3/attachment/0")
        with mock.patch.object(routes_sent.sent_db, "get_sent", lambda conn, uid, sid: {"id": sid}), \
                mock.patch.object(routes_sent, "_fetch_full", lambda conn, uid, r: {"attachments": [{"filename": nazov, "mime_type": mime, "payload": data}]}):
            self.assertTrue(routes_sent._attachment(h, self.conn, 1, 3, 0))
        return h

    def _over(self, ziskaj):
        h = ziskaj("obrazok.svg", "image/svg+xml")
        self.assertEqual((h.odpoved["code"], h.odpoved["ctype"], h.odpoved["body"]), (200, "application/octet-stream", SVG))
        self.assertTrue(h.hlavicka("Content-Disposition")[0].startswith("attachment;"))
        self.assertEqual(h.hlavicka("Content-Security-Policy"), ["sandbox; default-src 'none'"])
        for mime in OKNO:
            h = ziskaj("o.bin", mime)
            self.assertEqual(h.odpoved["ctype"], mime)
            self.assertTrue(h.hlavicka("Content-Disposition")[0].startswith("inline;"), mime)
        h = ziskaj(PODVRH, "text/html")
        hodnoty = [v for _, v in h.odpoved["hlavicky"]]
        self.assertFalse([v for v in hodnoty if "\r" in v or "\n" in v], hodnoty)
        self.assertEqual(h.odpoved["ctype"], "application/octet-stream")
        h = ziskaj("faktúra č. 5.pdf", "application/pdf")
        disp = h.hlavicka("Content-Disposition")[0]
        disp.encode("latin-1")   # hlavička sa dá poslať (predtým UnicodeEncodeError)
        self.assertIn("filename*=UTF-8''fakt%C3%BAra%20%C4%8D.%205.pdf", disp)

    def test_01_spravy(self):
        self._over(self._spravy)

    def test_02_odoslana_posta(self):
        self._over(self._odoslana)


class SpolocnaHlavicka(unittest.TestCase):
    """Jedna funkcia na Content-Disposition; archív dokladov ju používa bez zmeny svojho správania."""

    def test_01_funkcia(self):
        from src.api import prilohy_hlavicky as ph
        self.assertEqual(ph.content_disposition("zmluva (2).pdf"), "attachment; filename=\"zmluva (2).pdf\"; filename*=UTF-8''zmluva%20%282%29.pdf")
        self.assertEqual(ph.content_disposition("o.png", True), "inline; filename=\"o.png\"; filename*=UTF-8''o.png")
        self.assertEqual(ph.content_disposition('a"b.txt'), "attachment; filename=\"a_b.txt\"; filename*=UTF-8''a%22b.txt")
        self.assertEqual(ph.content_disposition(""), "attachment; filename=\"subor\"; filename*=UTF-8''subor")
        self.assertEqual(ph.content_disposition("\r\n", predvoleny="priloha"), "attachment; filename=\"priloha\"; filename*=UTF-8''priloha")
        for nazov in (PODVRH, "x\x00y\x7f\x85z\u2028w", "ž" * 300):
            v = ph.content_disposition(nazov)
            v.encode("ascii")
            self.assertFalse(set(v) & set("\r\n\x00"), v)

    def test_02_archiv_dokladov_pouziva_spolocnu_funkciu(self):
        with open(os.path.join(helpers.TMP_DIR, "bezp-doklad.pdf"), "wb") as f:
            f.write(b"%PDF")
        self.addCleanup(os.remove, f.name)
        for nazov, mime, ocakavane in (
                ("faktúra č. 5.pdf", "application/pdf", "inline; filename=\"fakt_ra _. 5.pdf\"; filename*=UTF-8''fakt%C3%BAra%20%C4%8D.%205.pdf"),
                ("vypis.csv", "text/csv", "attachment; filename=\"vypis.csv\"; filename*=UTF-8''vypis.csv")):
            h = _H(path="/api/dok/D-1/1")
            with mock.patch.object(routes_dokumenty.dokumenty, "file_path", lambda k, i, n: {"path": f.name, "mime": mime, "filename": nazov}):
                routes_dokumenty._subor(h, None, "/api/dok/D-2026-0001/1")
            if h.odpoved["code"] == 404:   # tvar čísla dokladu v teste nesedí so vzorom archívu – skúška by nič neoverila
                self.fail("číslo dokladu v teste neprešlo vzorom archívu: " + str(h.odpoved["body"]))
            self.assertEqual(h.odpoved["ctype"], mime)
            self.assertEqual(h.hlavicka("Content-Disposition"), [ocakavane])


class NazovPriPrijme(unittest.TestCase):
    """`_extract_attachments`: názov prílohy z e-mailu bez riadiacich znakov."""

    def _sprava(self, nazov):
        """Správa s jednou prílohou; názov je zapísaný podľa RFC 2231 (`filename*=UTF-8''…`) presne tak, ako ho pošle odosielateľ."""
        import email
        surova = ("From: a@example.test\r\nTo: b@example.test\r\nSubject: x\r\nMIME-Version: 1.0\r\n"
                  "Content-Type: multipart/mixed; boundary=\"HR\"\r\n\r\n"
                  "--HR\r\nContent-Type: text/plain; charset=utf-8\r\n\r\ntelo\r\n"
                  "--HR\r\nContent-Type: image/svg+xml\r\nContent-Transfer-Encoding: 8bit\r\n"
                  "Content-Disposition: attachment; filename*=UTF-8''" + nazov + "\r\n\r\n").encode() + SVG + b"\r\n--HR--\r\n"
        return email.message_from_bytes(surova)

    def test_01_cr_lf_a_riadiace_znaky_sa_odstrania(self):
        atts = imap_client._extract_attachments(self._sprava("a.svg%0D%0ASet-Cookie:%20zly=1%00%1B%7F"))
        self.assertEqual(len(atts), 1)
        self.assertEqual(atts[0]["filename"], "a.svgSet-Cookie: zly=1")
        self.assertEqual(atts[0]["mime_type"], "image/svg+xml")   # typ sa ukladá, ako prišiel – o podaní rozhoduje až odpoveď

    def test_02_bezny_nazov_s_diakritikou_ostava(self):
        atts = imap_client._extract_attachments(self._sprava("fakt%C3%BAra%20%C4%8D.%205.pdf"))
        self.assertEqual(atts[0]["filename"], "faktúra č. 5.pdf")

    def test_03_nazov_len_z_riadiacich_znakov_dostane_nahradny(self):
        atts = imap_client._extract_attachments(self._sprava("%0D%0A"))
        self.assertTrue(atts[0]["filename"])
        self.assertFalse(set(atts[0]["filename"]) & set("\r\n"))


if __name__ == "__main__":
    unittest.main()
