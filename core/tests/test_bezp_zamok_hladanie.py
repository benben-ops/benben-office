"""Bezpečnostné opravy – vlna 1 (30. 11. 2026): O3 zámok obnovy hesla a pozvánok, O4 hľadanie správy v schránke.

O3: kľúče `__reset__` a `__invite__` majú len okno pokusov podľa adresy klienta – nikdy spoločný zámok „účtu“ pre všetkých.
    Bežné prihlásenie (okno + zámok účtu) ostáva bez zmeny.
O4: Message-ID s úvodzovkou, spätnou lomkou, CR alebo LF sa do príkazu IMAP SEARCH nedostane (hľadanie sa nespustí), ostatné ide
    v úvodzovkách; samooprava hľadá len v účtoch volajúceho; úkony nad polohami preskočia účet, ktorý volajúcemu nepatrí.
Bez siete: spojenie IMAP je náhrada, server HTTP beží v procese testu na 127.0.0.1:0."""
import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from tests import helpers
from src.store import db
from src.api import guards
from src.connectors import imap_client
from src.modules import actions, actions_flags

A, B = "198.51.100.10", "198.51.100.20"


# ══ O3 ═══════════════════════════════════════════════════════════════════════
class ZamokObnovy(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_zamok")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        guards.reset_login_state()
        self.addCleanup(guards.reset_login_state)
        self.cas = [1_000_000.0]
        z = mock.patch.object(guards, "_clock", lambda: self.cas[0])
        z.start(); self.addCleanup(z.stop)

    def test_01_piat_ziadosti_z_adresy_a_nezamkne_adresu_b(self):
        for kluc in ("__reset__", "__invite__"):
            for _ in range(guards.LOGIN_MAX):
                self.assertTrue(guards.login_allowed(A, kluc))
                guards.login_failed(A, kluc)
            self.assertFalse(guards.login_allowed(A, kluc), "okno adresy A je vyčerpané")
            self.assertTrue(guards.login_allowed(B, kluc), "adresa B nesmie byť zamknutá pokusmi adresy A")
            self.assertEqual(guards.lockout_state(kluc), (False, 0), "spoločný zámok pre kľúč obnovy / pozvánky nesmie vzniknúť")

    def test_02_ani_stovky_pokusov_z_roznych_adries_nezamknu_ostatnych(self):
        for i in range(200):
            guards.login_failed(f"203.0.113.{i}", "__reset__")
            guards.login_failed(f"203.0.113.{i}", "__invite__")
        self.assertTrue(guards.login_allowed(B, "__reset__"))
        self.assertTrue(guards.login_allowed(B, "__invite__"))
        self.assertNotIn("__reset__", guards._lockouts)
        self.assertNotIn("__invite__", guards._lockouts)

    def test_03_okno_adresy_sa_po_case_uvolni_a_uspech_ho_vynuluje(self):
        for _ in range(guards.LOGIN_MAX):
            guards.login_failed(A, "__reset__")
        self.assertFalse(guards.login_allowed(A, "__reset__"))
        self.cas[0] += guards.LOGIN_WINDOW + 1
        self.assertTrue(guards.login_allowed(A, "__reset__"))
        for _ in range(guards.LOGIN_MAX):
            guards.login_failed(A, "__invite__")
        guards.login_ok(A, "__invite__")
        self.assertTrue(guards.login_allowed(A, "__invite__"))

    def test_04_zapis_o_pokuse_ostava_bez_zapisu_o_zamknuti(self):
        for _ in range(guards.LOGIN_MAX + 3):
            self.assertEqual(guards.login_failed(A, "__reset__"), 0, "kľúč obnovy nikdy nevracia dobu zámku")
        self.assertEqual(len(helpers.audit_rows(self.conn, "login_failed", "__reset__")), guards.LOGIN_MAX + 3)
        self.assertEqual(helpers.audit_rows(self.conn, "login_locked", "__reset__"), [])

    def test_05_bezne_prihlasenie_bez_zmeny_okno_aj_zamok_uctu(self):
        """Stráž správania: 5 zlých hesiel z adresy A zamkne účet, doba sa zdvojnásobuje. A6 (vlna 2, 1. 12. 2026): adresa B, ktorá
        na účte nezlyhala, smie počas zámku skúsiť raz (predtým bol zámok pre každú adresu) – podrobne tests/test_bezp_vlna2_http.py."""
        em = "Niekto@Firma.TEST"
        for i in range(guards.LOCKOUT_THRESHOLD - 1):
            self.assertTrue(guards.login_allowed(A, em))
            self.assertEqual(guards.login_failed(A, em), 0)
        self.assertTrue(guards.login_allowed(B, em))
        self.assertEqual(guards.login_failed(A, em), guards.LOCKOUT_BASE_DEFAULT)
        self.assertEqual(guards.lockout_state(em), (True, guards.LOCKOUT_BASE_DEFAULT + 1))
        self.assertFalse(guards.login_allowed(A, em))
        self.assertTrue(guards.login_allowed(B, em), "A6: adresa, ktorá na účte nezlyhala, smie počas zámku skúsiť raz")
        self.assertFalse(guards.login_allowed(B, "niekto@firma.test"), "druhý pokus tej istej adresy počas zámku už nie; kľúč účtu nerozlišuje veľkosť písmen")
        self.assertEqual(len(helpers.audit_rows(self.conn, "login_locked", "niekto@firma.test")), 1)
        self.cas[0] += guards.LOCKOUT_BASE_DEFAULT + 1
        self.assertTrue(guards.login_allowed(B, em))
        self.assertEqual(guards.login_failed(B, em), guards.LOCKOUT_BASE_DEFAULT * 2)
        guards.login_ok(B, em)
        self.assertEqual(guards.lockout_state(em), (False, 0))
        self.assertTrue(guards.login_allowed(B, em))
        self.assertFalse(guards.login_allowed(A, em), "okno adresy A (5 pokusov za 5 minút) úspech z adresy B nenuluje")

    def test_06_okno_bezneho_prihlasenia_podla_adresy_a_uctu(self):
        """Okno 5 pokusov na adresu a účet platí ďalej aj po uplynutí zámku účtu."""
        em = "okno@firma.test"
        for _ in range(guards.LOGIN_MAX):
            guards.login_failed(A, em)
        self.cas[0] += guards.LOCKOUT_BASE_DEFAULT + 1      # zámok účtu uplynul, okno adresy A (5 minút) ešte nie
        self.assertFalse(guards.login_allowed(A, em))
        self.assertTrue(guards.login_allowed(B, em))


class ZamokObnovyCezHttp(unittest.TestCase):
    """POST /api/auth/reset_request, /reset_set a /invite_set: vyčerpané okno jednej adresy nezastaví inú adresu."""

    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_zamok_http")
        cls.conn = helpers.init_db_isolated()
        from src.api import app as app_mod
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()
        cls.conn.close()
        guards.reset_login_state()

    def setUp(self):
        guards.reset_login_state()

    def _post(self, cesta, telo, ip):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request("POST", cesta, body=json.dumps(telo), headers={
                "Origin": "http://127.0.0.1:%d" % self.port, "Content-Type": "application/json", "X-Forwarded-For": ip})
            r = c.getresponse(); r.read()
            return r.status
        finally:
            c.close()

    def test_01_ziadost_o_obnovu(self):
        telo = {"email": "nikto-taky@example.test"}      # účet neexistuje → nič sa neposiela, odpoveď je vždy rovnaká
        for _ in range(guards.LOGIN_MAX):
            self.assertEqual(self._post("/api/auth/reset_request", telo, A), 200)
        self.assertEqual(self._post("/api/auth/reset_request", telo, A), 429)
        self.assertEqual(self._post("/api/auth/reset_request", telo, B), 200, "žiadosť z inej adresy musí prejsť")
        self.assertEqual(self._post("/api/auth/reset_set", {"token": "x" * 30, "password": "nove-heslo-123"}, B), 400,
                         "nastavenie hesla z inej adresy sa posúdi (neplatný odkaz = 400), nie 429")

    def test_02_pozvanka(self):
        telo = {"token": "neplatny-token-" + "x" * 20, "password": "nove-heslo-123"}
        for _ in range(guards.LOGIN_MAX):
            self.assertEqual(self._post("/api/auth/invite_set", telo, A), 400)
        self.assertEqual(self._post("/api/auth/invite_set", telo, A), 429)
        self.assertEqual(self._post("/api/auth/invite_set", telo, B), 400, "pozvánka z inej adresy sa posúdi, nie 429")


# ══ O4 ═══════════════════════════════════════════════════════════════════════
class _Spojenie:
    """Náhrada spojenia IMAP: zachytí argumenty `uid` a vráti jedno UID."""

    def __init__(self):
        self.volania = []

    def uid(self, *args):
        self.volania.append(args)
        return "OK", [b"41 42"]

    def logout(self):
        pass

    close = logout


class HladaniePodlaMessageId(unittest.TestCase):
    def setUp(self):
        self.spojenie, self.otvorene = _Spojenie(), []

        def _open(account, folder="INBOX"):
            self.otvorene.append(account)
            return self.spojenie
        z = mock.patch.object(imap_client, "open_inbox", _open)
        z.start(); self.addCleanup(z.stop)

    def test_01_bezne_message_id_ide_v_uvodzovkach(self):
        self.assertEqual(imap_client.find_uid_by_message_id({"id": "u1"}, "<abc.123@example.test>"), 42)
        self.assertEqual(self.spojenie.volania, [("SEARCH", None, "HEADER", "Message-ID", '"<abc.123@example.test>"')])

    def test_02_podvrhnute_message_id_hladanie_nespusti(self):
        for mid in ('"" FROM "riaditel@firma.test"', 'a"b', "a\\b", "a\rb", "a\nb", "<a@b>\r\nA1 LOGOUT", "a\x00b", "", None):
            self.assertIsNone(imap_client.find_uid_by_message_id({"id": "u1"}, mid), repr(mid))
        self.assertEqual(self.spojenie.volania, [], "podvrhnutá hodnota sa nesmie dostať do príkazu SEARCH")
        self.assertEqual(self.otvorene, [], "pri odmietnutej hodnote sa spojenie ani neotvorí")

    def test_03_medzera_a_zatvorky_ostavaju_vnutri_uvodzoviek(self):
        imap_client.find_uid_by_message_id({"id": "u1"}, "<a b (c)@x> FROM y")
        self.assertEqual(self.spojenie.volania[0][-1], '"<a b (c)@x> FROM y"')


class SamoopravaLenVlastneUcty(unittest.TestCase):
    """Dvaja používatelia, každý so svojím účtom: úkony používateľa 1 sa účtu používateľa 2 nedotknú."""

    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_hladanie")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at) VALUES (2, 'Druhy', 'druhy@example.test', '2026-01-01')")
        helpers.seed_account(self.conn, "ucet-1", user_id=1, email="prvy@example.test")
        helpers.seed_account(self.conn, "ucet-2", user_id=2, email="druhy@example.test")
        self.rowid = helpers.seed_mail(self.conn, "ucet-1", 10, user_id=1, msg_id="<m1@example.test>")
        self.conn.commit()
        self.r = self.conn.execute("SELECT rowid, * FROM emails WHERE rowid=?", (self.rowid,)).fetchone()

    def test_01_samooprava_hlada_len_v_uctoch_volajuceho(self):
        hladane = []
        with mock.patch.object(imap_client, "fetch_full_one", lambda acc, uid, settings, **kw: None), \
                mock.patch.object(imap_client, "find_uid_by_message_id", lambda acc, mid, folder="INBOX": hladane.append(acc["id"]) or None):
            self.assertIsNone(actions.fetch_full_with_heal(self.conn, 1, self.r, settings={}))
        self.assertEqual(hladane, ["ucet-1"], "samooprava sa nesmie pýtať schránky iného používateľa")

    def test_02_samooprava_nezapise_polohu_v_cudzom_ucte(self):
        def _najdi(acc, mid, folder="INBOX"):
            return 77          # „našlo sa“ v každom účte, ktorého sa samooprava spýta
        def _stiahni(acc, uid, settings, **kw):
            return {"body": "telo z " + acc["id"], "snippet": "", "attachments": []} if uid == 77 else None
        with mock.patch.object(imap_client, "find_uid_by_message_id", _najdi), mock.patch.object(imap_client, "fetch_full_one", _stiahni):
            # poloha vo vlastnom účte neexistuje (raw_uid zmazané) → rozhoduje samooprava
            self.conn.execute("DELETE FROM email_locations WHERE user_id=1"); self.conn.execute("UPDATE emails SET raw_uid=NULL WHERE rowid=?", (self.rowid,))
            self.conn.commit()
            r = self.conn.execute("SELECT rowid, * FROM emails WHERE rowid=?", (self.rowid,)).fetchone()
            res = actions.fetch_full_with_heal(self.conn, 1, r, settings={})
        self.assertEqual(res["body"], "telo z ucet-1")
        polohy = [(x["account_id"], x["raw_uid"]) for x in self.conn.execute("SELECT account_id, raw_uid FROM email_locations WHERE user_id=1")]
        self.assertEqual(polohy, [("ucet-1", 77)])

    def test_03_poloha_v_cudzom_ucte_sa_preskoci(self):
        db.upsert_location(self.conn, 1, self.r["id"], "ucet-2", 555)     # podvrhnutá / stará poloha v účte iného používateľa
        self.conn.commit()
        locs = actions_flags._imap_locations(self.conn, 1, self.r)
        self.assertEqual([(a["id"], u) for a, u in locs], [("ucet-1", 10)])

    def test_04_ukon_sa_cudzej_schranky_nedotkne(self):
        db.upsert_location(self.conn, 1, self.r["id"], "ucet-2", 555)
        self.conn.commit()
        dotknute = []
        nahrada = dict(actions_flags._SINGLE_IMAP, mark_read=lambda acc, uid: dotknute.append((acc["id"], uid)) or True)
        with mock.patch.object(actions_flags, "_SINGLE_IMAP", nahrada):
            self.assertEqual(actions_flags._single(self.rowid, 1, "mark_read", "ui"), {"ok": True})
        self.assertEqual(dotknute, [("ucet-1", 10)])

    def test_05_vlastne_polohy_vo_viacerych_uctoch_ostavaju(self):
        """Stráž pôvodného správania: mail doručený do dvoch vlastných schránok má obe polohy, primárna prvá."""
        helpers.seed_account(self.conn, "ucet-1b", user_id=1, email="prvy-b@example.test")
        db.upsert_location(self.conn, 1, self.r["id"], "ucet-1b", 20)
        self.conn.commit()
        locs = actions_flags._imap_locations(self.conn, 1, self.r)
        self.assertEqual([(a["id"], u) for a, u in locs], [("ucet-1", 10), ("ucet-1b", 20)])


if __name__ == "__main__":
    unittest.main()
