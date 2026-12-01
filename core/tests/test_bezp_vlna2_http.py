"""Bezpečnostné opravy – vlna 2 (1. 12. 2026): A1 synchronizácia, A4 Správy kľúčom API, A6 prihlásenie a spojenie, A7 vnútorné kľúče
nastavení, A8 sledovateľ prípadu.

A1: import synchronizácie prijme len stĺpce, ktoré tabuľka má (kľúč s vloženým SQL sa zahodí); cestu synchronizácie zapíše a ľubovoľnú
    cestu skúša len správca; kontrola cesty nevracia adresu vzdialeného repozitára.
A4: POST /api/msg/send kľúčom API ide cez komunikačnú poistku ako aktér `mcp` (akcie tg_send / msg_send), nie ako „človek z obrazovky“.
A6: zámok účtu platí pre adresy, ktoré na účte zlyhali; čistá adresa smie počas zámku skúsiť raz, najviac ZAMOK_CISTE_MAX adries na zámok,
    jej neúspech zámok nepredlžuje; e-mail orezaný na 254 znakov, cieľ v denníku orezaný, záporná dĺžka tela = 413, časový limit spojenia.
A7: reset.*, invite.*, cal.ics_token si cez /api/settings nezapíše nikto.
A8: sledovateľa pridá len vlastník prípadu alebo správca a viaže sa na vlastníka (vlastný prípad s rovnakým id cudzie udalosti nesprístupní).
Server beží v procese testu na 127.0.0.1:0 nad dočasnou databázou; nič sa neodosiela, sieť von sa nepoužíva."""
import http.client
import json
import os
import socket
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from src.store import db   # noqa: E402
from src.api import guards, routes_cases   # noqa: E402
from src.modules import api_tokens, audit, auth, case_context, cases as cases_mod, cases_v6, messages_mail, sync as sync_mod   # noqa: E402
from src.modules import comm_firewall as fw   # noqa: E402

U, U2, U3 = 1, 2, 3
CUDZI = "cudzi@cudzia-domena.test"
CHAT = "7009911"
HESLO = "dlhe-heslo-12345"
A, B = "198.51.100.10", "203.0.113.20"
TAJNE = "TAJNY-KLUC-OBNOVY-SPRAVCU"


def _pouzivatelia(conn):
    conn.execute("UPDATE users SET role='admin', email='spravca@example.test' WHERE id=1")
    for uid, meno in ((U2, "Druhý"), (U3, "Tretí")):
        conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (?,?,?,'','user')", (uid, meno, f"u{uid}@example.test"))
    conn.commit()


# ══ A1: import synchronizácie ════════════════════════════════════════════════
class ImportSynchronizacie(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_sync")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        _pouzivatelia(self.conn)
        db.set_settings(self.conn, {"reset.token": TAJNE, "reset.expires": "2999-01-01T00:00:00Z"}, U)
        self.repo = os.path.join(helpers.TMP_DIR, "bezp_vlna2_sync_repo")
        os.makedirs(os.path.join(self.repo, ".git"), exist_ok=True)

    def _subor(self, meno, riadky):
        with open(os.path.join(self.repo, meno), "w", encoding="utf-8") as f:
            json.dump(riadky, f, ensure_ascii=False)

    def test_01_kluc_s_vlozenym_sql_sa_zahodi(self):
        """Scenár nálezu: kľúč objektu = „stĺpce) SELECT … FROM settings …“ skopíroval cudzie nastavenia do vlastných úloh."""
        zly = "id, user_id, title) SELECT ?1, ?3, (SELECT group_concat(key||'='||value,' | ') FROM settings WHERE user_id=1 AND key LIKE 'reset.%') || ?2 --"
        self._subor("tasks.json", [{zly: "x", "id": "uloha-zla", "updated_at": "2026-12-01T10:00:00"}])
        n = sync_mod._import_lww(self.conn, self.repo, "tasks.json", "tasks", "updated_at", U2)
        self.conn.commit()
        self.assertEqual(n, 1)
        ulohy = [dict(r) for r in self.conn.execute("SELECT * FROM tasks")]
        self.assertEqual(len(ulohy), 1)
        self.assertEqual((ulohy[0]["id"], ulohy[0]["user_id"], ulohy[0]["title"]), ("uloha-zla", U2, None))
        self.assertNotIn(TAJNE, json.dumps(ulohy, ensure_ascii=False))

    def test_02_bezny_riadok_sa_importuje_neznamy_stlpec_sa_vynecha(self):
        self._subor("tasks.json", [{"id": "uloha-1", "user_id": 99, "title": "Zavolať", "status": "open", "updated_at": "2026-12-01T10:00:00",
                                    "stlpec_ktory_neexistuje": "x"}])
        self._subor("decisions.json", [{"id": "rozh-1", "type": "reply", "state": "executed", "nieco_navyse": 1}])
        self.assertEqual(sync_mod._import_lww(self.conn, self.repo, "tasks.json", "tasks", "updated_at", U2), 1)
        self.assertEqual(sync_mod._import_union(self.conn, self.repo, "decisions.json", "decisions", U2), 1)
        t = self.conn.execute("SELECT user_id, title, status FROM tasks WHERE id='uloha-1'").fetchone()
        self.assertEqual((t["user_id"], t["title"], t["status"]), (U2, "Zavolať", "open"))   # vlastník sa vynúti ako doteraz
        self.assertEqual(self.conn.execute("SELECT user_id, type FROM decisions WHERE id='rozh-1'").fetchone()[:], (U2, "reply"))

    def test_03_kontrola_cesty_nevracia_adresu_repozitara(self):
        with mock.patch.object(sync_mod, "_git", lambda cesta, args, timeout=90: (0, "https://meno:tajny-kluc@example.com/data.git\n")):
            r = sync_mod.validate_core(self.repo)
        self.assertEqual(r, {"valid": True})
        self.assertNotIn("tajny-kluc", json.dumps(r))

    def test_04_cestu_synchronizacie_zapise_len_spravca(self):
        povolene, vynechane = guards.filter_settings({"id": U2, "role": "user"}, {"sync.core_path": "/kamkolvek", "wait.days": "3"})
        self.assertEqual((povolene, vynechane), ({"wait.days": "3"}, ["sync.core_path"]))
        povolene, vynechane = guards.filter_settings({"id": U, "role": "admin"}, {"sync.core_path": "/kamkolvek"})
        self.assertEqual((povolene, vynechane), ({"sync.core_path": "/kamkolvek"}, []))


# ══ spoločný server ══════════════════════════════════════════════════════════
class _Server(unittest.TestCase):
    DB = "bezp_vlna2_http"

    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        helpers.tmp_db(cls.DB)
        cls.conn = c = helpers.init_db_isolated()
        _pouzivatelia(c)
        for uid in (U, U2):
            c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, "msg"))
        c.execute("UPDATE modules SET enabled=1")
        db.set_settings(c, {"notify.telegram_chat_id": "7001234"}, U)
        case_context.set_party(c, U, CUDZI, "Cudzí", addresses=[CUDZI, "tg:" + CHAT], role="x", actor="test")
        db.upsert_case(c, CUDZI, {"kind": "email", "title": "Cudzí", "watched": 1}, user_id=U)
        cls.vlakno = messages_mail.case_thread(c, U, CUDZI, "email")
        cls.sid, cls.sid2 = auth.create_session(c, U), auth.create_session(c, U2)
        cls.kluc = api_tokens.create(c, U, "skuska zapis", ["read", "write"])["token"]
        c.commit()
        r = auth.register("Zamykaný", "zamok@example.test", HESLO, by_admin_user_id=U)
        assert r.get("ok"), r
        from src.api import app as app_mod
        cls.app_mod = app_mod
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()
        cls.conn.close()

    def setUp(self):
        guards.reset_login_state()
        self.addCleanup(guards.reset_login_state)
        self.audit_od = self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]

    def req(self, cesta, telo=None, sid=None, kluc=None, hlavicky=None, metoda="POST"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        hl = {"Origin": "http://127.0.0.1:%d" % self.port, "Content-Type": "application/json", **(hlavicky or {})}
        if sid:
            hl["Cookie"] = "sid=" + sid
        if kluc:
            hl["Authorization"] = "Bearer " + kluc
        try:
            c.request(metoda, cesta, body=json.dumps(telo) if telo is not None else None, headers=hl)
            r = c.getresponse(); data = r.read()
            try:
                return r.status, json.loads(data)
            except ValueError:
                return r.status, data.decode("utf-8", "replace")
        finally:
            c.close()

    def zaznamy(self, akcia=None):
        q = "SELECT actor, action, target, ok, detail FROM audit_log WHERE id>?" + (" AND action=?" if akcia else "") + " ORDER BY id"
        return [dict(r) for r in self.conn.execute(q, (self.audit_od,) + ((akcia,) if akcia else ()))]


class KontrolaCestyCezHttp(_Server):
    DB = "bezp_vlna2_http_a1"

    def setUp(self):
        super().setUp()
        self.repo = os.path.join(helpers.TMP_DIR, "bezp_vlna2_http_repo")
        os.makedirs(os.path.join(self.repo, ".git"), exist_ok=True)
        z = mock.patch.object(sync_mod, "_git", lambda cesta, args, timeout=90: (0, "https://meno:tajny-kluc@example.com/data.git\n"))
        z.start(); self.addCleanup(z.stop)

    def test_05_lubovolnu_cestu_skusa_len_spravca(self):
        kod, r = self.req("/api/validate_core", {"core_path": self.repo}, sid=self.sid2)
        self.assertEqual((kod, r["valid"]), (403, False), r)
        kod, r = self.req("/api/validate_core", {"core_path": self.repo}, sid=self.sid)
        self.assertEqual((kod, r), (200, {"valid": True}))

    def test_06_bez_cesty_sa_overuje_vlastne_nastavenie_nie_spravcovo(self):
        db.set_settings(self.conn, {"sync.core_path": self.repo}, U)
        self.addCleanup(lambda: db.set_settings(self.conn, {"sync.core_path": ""}, U))
        kod, r = self.req("/api/validate_core", {"core_path": ""}, sid=self.sid2)
        self.assertEqual((kod, r["valid"]), (200, False), r)   # používateľ 2 cestu nemá; predtým sa mu overila cesta používateľa 1
        kod, r = self.req("/api/validate_core", {}, sid=self.sid)
        self.assertEqual((kod, r), (200, {"valid": True}))

    def test_07_cestu_synchronizacie_cez_nastavenia_zapise_len_spravca(self):
        kod, r = self.req("/api/settings", {"updates": {"sync.core_path": "/kamkolvek"}}, sid=self.sid2)
        self.assertEqual((kod, r.get("skipped")), (403, ["sync.core_path"]), r)
        self.assertEqual(db.get_settings(self.conn, U2).get("sync.core_path", ""), "")


# ══ A4: Správy kľúčom API ════════════════════════════════════════════════════
class SpravyKlucomApi(_Server):
    DB = "bezp_vlna2_http_a4"

    def _fronta(self):
        return self.conn.execute("SELECT COUNT(*) FROM tg_outbox").fetchone()[0]

    def test_08_telegram_klucom_ide_cez_poistku(self):
        pred = self._fronta()
        kod, r = self.req("/api/msg/send", {"thread_id": self.vlakno, "body": "ahoj", "channel": "telegram", "force": True}, kluc=self.kluc)
        self.assertEqual((kod, r["ok"]), (403, False), r)
        self.assertIn("firewall", r["error"])
        self.assertEqual(self._fronta(), pred, "do fronty Telegramu sa nič nezaradilo")
        self.assertEqual(self.zaznamy(fw.AUDIT_HUMAN), [], "kľúč API sa nezapisuje ako ručné odoslanie človeka")
        zamietnute = self.zaznamy(fw.DENY)
        self.assertTrue(zamietnute and "actor=mcp" in zamietnute[-1]["detail"], zamietnute)

    def test_09_clovek_v_prehliadaci_bez_zmeny(self):
        pred = self._fronta()
        kod, r = self.req("/api/msg/send", {"thread_id": self.vlakno, "body": "z obrazovky", "channel": "telegram", "force": True}, sid=self.sid)
        self.assertEqual((kod, r.get("ok"), r.get("channel")), (200, True, "telegram"), r)
        self.assertEqual(self._fronta(), pred + 1)
        self.assertEqual(len(self.zaznamy(fw.AUDIT_HUMAN)), 1)

    def test_10_oznam_a_prilohy_klucom_len_z_relacie(self):
        for telo in ({"thread_id": self.vlakno, "body": "oznam", "channel": "tg_oznam"}, {"thread_id": self.vlakno, "body": "x", "attachments": [1]}):
            kod, r = self.req("/api/msg/send", telo, kluc=self.kluc)
            self.assertEqual((kod, r["ok"]), (403, False), (telo, r))
        self.assertEqual(self.zaznamy(fw.AUDIT_HUMAN), [])

    def test_11_sprava_do_vlakna_klucom_ide_cez_poistku(self):
        pred = self.conn.execute("SELECT COUNT(*) FROM msg_messages WHERE thread_id=?", (self.vlakno,)).fetchone()[0]
        kod, r = self.req("/api/msg/send", {"thread_id": self.vlakno, "body": "do vlákna cudzieho prípadu"}, kluc=self.kluc)
        self.assertEqual((kod, r["ok"]), (403, False), r)
        self.assertIn("firewall", r["error"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM msg_messages WHERE thread_id=?", (self.vlakno,)).fetchone()[0], pred)
        kod, r = self.req("/api/msg/send", {"thread_id": self.vlakno, "body": "človek píše"}, sid=self.sid)
        self.assertEqual((kod, r.get("ok")), (200, True), r)


# ══ A6: prihlásenie a spojenie ═══════════════════════════════════════════════
class ZamokUctu(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_zamok")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.cas = [1_000_000.0]
        guards._clock = lambda: self.cas[0]
        guards.reset_login_state()
        self.addCleanup(lambda: (setattr(guards, "_clock", time.time), guards.reset_login_state()))
        self.em = "obet@example.test"

    def _zamkni(self, ip=A):
        for _ in range(guards.LOCKOUT_THRESHOLD):
            vysledok = guards.login_failed(ip, self.em)
        self.assertEqual(vysledok, guards.LOCKOUT_BASE_DEFAULT)
        return vysledok

    def test_12_zamok_plati_pre_adresu_ktora_zlyhala(self):
        self._zamkni()
        self.assertEqual(guards.lockout_state(self.em)[0], True)
        self.assertFalse(guards.login_allowed(A, self.em))
        self.assertFalse(guards.login_allowed(A, self.em.upper()))

    def test_13_cista_adresa_smie_pocas_zamku_skusit_raz_a_uspech_zamok_rusi(self):
        self._zamkni()
        self.assertTrue(guards.login_allowed(B, self.em), "držiteľ účtu z adresy, ktorá nezlyhala, sa smie prihlásiť")
        self.assertFalse(guards.login_allowed(B, self.em), "jedna adresa = jeden pokus počas zámku")
        guards.login_ok(B, self.em)
        self.assertEqual(guards.lockout_state(self.em), (False, 0))

    def test_14_neuspech_z_cistej_adresy_zamok_nepredlzuje(self):
        self._zamkni()
        self.cas[0] += 10
        zostava = guards.lockout_state(self.em)[1]
        self.assertTrue(guards.login_allowed(B, self.em))
        self.assertEqual(guards.login_failed(B, self.em), 0, "neúspech čistej adresy nevracia nový zámok")
        self.assertEqual(guards.lockout_state(self.em), (True, zostava), "koniec zámku sa neposunul")
        self.assertEqual(len(helpers.audit_rows(self.conn, "login_locked", self.em)), 1)
        self.assertEqual(len(helpers.audit_rows(self.conn, "login_failed", self.em)), guards.LOCKOUT_THRESHOLD + 1)
        self.assertFalse(guards.login_allowed(B, self.em), "adresa, ktorá zlyhala, je už zamknutá ako ostatné")
        # neúspech sa počíta: ďalší zámok po uplynutí je o stupeň dlhší (5 + 1 zlyhaní → 7. zlyhanie = základ × 4)
        self.cas[0] += guards.LOCKOUT_BASE_DEFAULT
        self.assertEqual(guards.lockout_state(self.em), (False, 0))
        self.assertEqual(guards.login_failed("192.0.2.77", self.em), guards.LOCKOUT_BASE_DEFAULT * 4)

    def test_15_striedanie_adries_ma_strop(self):
        """Hádanie hesla striedaním adries: počas jedného zámku prejde najviac ZAMOK_CISTE_MAX pokusov, ďalšie adresy sú odmietnuté."""
        self._zamkni()
        prepustene = 0
        for i in range(50):
            ip = f"192.0.2.{i + 1}"
            if guards.login_allowed(ip, self.em):
                prepustene += 1
                guards.login_failed(ip, self.em)
        self.assertEqual(prepustene, guards.ZAMOK_CISTE_MAX)
        self.assertEqual(guards.ZAMOK_CISTE_MAX, 3)
        self.assertEqual(guards.lockout_state(self.em)[0], True)
        # nový zámok (po uplynutí a ďalšom zlyhaní) má nový počet – nie viac
        self.cas[0] += guards.LOCKOUT_BASE_DEFAULT + 1
        self.assertGreater(guards.login_failed("192.0.2.200", self.em), 0)
        prepustene = sum(1 for i in range(50) if guards.login_allowed(f"198.51.100.{i + 100}", self.em))
        self.assertEqual(prepustene, guards.ZAMOK_CISTE_MAX)

    def test_16_plny_zoznam_adries_zamyka_vsetkych(self):
        self._zamkni()
        with mock.patch.object(guards, "ZAMOK_ADRIES_MAX", 1):
            self.assertFalse(guards.login_allowed(B, self.em))

    def test_17_zlyhanie_bez_povoleneho_pokusu_pocas_zamku_zamok_predlzuje_ako_doteraz(self):
        """Súbeh: zlyhanie, ktoré prišlo počas zámku bez povoleného pokusu čistej adresy, sa správa ako pred zmenou."""
        self._zamkni()
        self.assertEqual(guards.login_failed("192.0.2.9", self.em), guards.LOCKOUT_BASE_DEFAULT * 2)

    def test_18_ciel_v_denniku_je_orezany(self):
        audit.log(self.conn, None, "http", "skuska", "x" * 5000, None, ok=False, detail="d", commit=True)
        r = self.conn.execute("SELECT target FROM audit_log WHERE action='skuska'").fetchone()
        self.assertEqual(len(r["target"]), audit.TARGET_MAX)
        audit.log(self.conn, None, "http", "skuska2", None, None, ok=True, commit=True)
        self.assertIsNone(self.conn.execute("SELECT target FROM audit_log WHERE action='skuska2'").fetchone()["target"])


class PrihlasenieCezHttp(_Server):
    DB = "bezp_vlna2_http_a6"

    def test_19_spravne_heslo_z_cistej_adresy_pocas_zamku_prejde(self):
        for _ in range(guards.LOCKOUT_THRESHOLD):
            kod, r = self.req("/api/auth/login", {"email": "zamok@example.test", "password": "zle-heslo"}, hlavicky={"X-Forwarded-For": A})
            self.assertEqual(kod, 401, r)
        self.assertEqual(guards.lockout_state("zamok@example.test")[0], True)
        kod, r = self.req("/api/auth/login", {"email": "zamok@example.test", "password": HESLO}, hlavicky={"X-Forwarded-For": A})
        self.assertEqual(kod, 429, "adresa, ktorá zlyhala, ostáva zamknutá aj so správnym heslom")
        kod, r = self.req("/api/auth/login", {"email": "zamok@example.test", "password": HESLO}, hlavicky={"X-Forwarded-For": B})
        self.assertEqual((kod, r.get("ok")), (200, True), r)
        self.assertEqual(guards.lockout_state("zamok@example.test"), (False, 0))

    def test_20_dlhy_email_sa_oreze(self):
        kod, r = self.req("/api/auth/login", {"email": "a" * 6000 + "@example.test", "password": "x"})
        self.assertEqual(kod, 401, r)
        ciele = [z["target"] for z in self.zaznamy("login_failed")]
        self.assertEqual([len(c) for c in ciele], [254])
        with guards._lock:
            self.assertTrue(all(len(k) <= 254 for k in guards._lockouts))
            self.assertTrue(all(len(k) <= 254 + 1 + 45 for k in guards._attempts))

    def test_21_zaporna_dlzka_tela_sa_odmietne(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        try:
            s.sendall(b"POST /api/auth/login HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: -1\r\n\r\n" + b"x" * 1000)
            t = time.monotonic()
            odpoved = s.recv(4096)
            self.assertLess(time.monotonic() - t, 5, "odpoveď má prísť hneď, nie až po zavretí spojenia")
        finally:
            s.close()
        self.assertTrue(odpoved.startswith(b"HTTP/1.0 413") or odpoved.startswith(b"HTTP/1.1 413"), odpoved[:60])

    def test_22_spojenie_ma_casovy_limit(self):
        self.assertEqual(self.app_mod.Handler.timeout, 30)

        class Kratky(self.app_mod.Handler):
            timeout = 1

            def log_message(self, *a, **kw):
                pass
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Kratky)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            s = socket.create_connection(("127.0.0.1", httpd.server_address[1]), timeout=10)
            try:
                s.sendall(b"POST /api/auth/login HTTP/1.1\r\nHost: 127.0.0.1\r\n")   # nedokončená požiadavka
                t = time.monotonic()
                self.assertEqual(s.recv(4096), b"", "server spojenie po limite zavrie")
                self.assertLess(time.monotonic() - t, 8)
            finally:
                s.close()
        finally:
            httpd.shutdown(); httpd.server_close()


# ══ A7: vnútorné kľúče nastavení ═════════════════════════════════════════════
class VnutorneKluceNastaveni(_Server):
    DB = "bezp_vlna2_http_a7"
    ZLE = {"reset.token": "znamy-kluc-utocnika-abcdef", "reset.expires": "2999-01-01T00:00:00Z", "invite.token": "x", "invite.expires": "y",
           "cal.ics_token": "kratky"}

    def test_23_nikto_ich_cez_nastavenia_nezapise(self):
        for sid, uid in ((self.sid2, U2), (self.sid, U)):
            kod, r = self.req("/api/settings", {"updates": dict(self.ZLE)}, sid=sid)
            self.assertEqual((kod, r["ok"]), (403, False), r)
            self.assertEqual(sorted(r["skipped"]), sorted(self.ZLE))
            ulozene = db.get_settings(self.conn, uid)
            for k in self.ZLE:
                self.assertNotEqual(ulozene.get(k), self.ZLE[k], (uid, k))
            self.assertIsNone(self.conn.execute("SELECT 1 FROM settings WHERE user_id=? AND key='reset.token'", (uid,)).fetchone())

    def test_24_ostatne_kluce_sa_ulozia_a_podvrhnuty_kluc_obnovy_neplati(self):
        kod, r = self.req("/api/settings", {"updates": {**self.ZLE, "wait.days": "4"}}, sid=self.sid2)
        self.assertEqual((kod, r["ok"]), (200, True), r)
        self.assertEqual(sorted(r["skipped"]), sorted(self.ZLE))
        self.assertEqual(db.get_settings(self.conn, U2).get("wait.days"), "4")
        self.assertFalse(auth.reset_lookup(self.conn, self.ZLE["reset.token"]).get("ok"))

    def test_25_vlastna_cesta_sluzby_ich_zapisuje_dalej(self):
        povolene, vynechane = guards.filter_settings({"id": U, "role": "admin"}, {"reset.token": "x", "auto.fetch_interval_min": "5"})
        self.assertEqual((povolene, vynechane), ({"auto.fetch_interval_min": "5"}, ["reset.token"]))
        db.set_settings(self.conn, {"cal.ics_token": "token-zo-sluzby"}, U2)   # priamy zápis služby (auth.py, /api/ics_token) filtrom nejde
        self.assertEqual(db.get_settings(self.conn, U2).get("cal.ics_token"), "token-zo-sluzby")


# ══ A8: sledovateľ prípadu ═══════════════════════════════════════════════════
class _Obsluha:
    def __init__(self, user, path):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


def _post(user, path, payload):
    h = _Obsluha(user, path)
    assert routes_cases.handle_post(h, path, payload)
    return h.sent


class SledovatelPripadu(unittest.TestCase):
    CID = "partner.test"

    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_sledovatel")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        _pouzivatelia(self.conn)
        self.spravca, self.druhy, self.treti = {"id": U, "role": "admin"}, {"id": U2, "role": "user"}, {"id": U3, "role": "user"}
        cases_mod.watch_case(self.CID, U)

    def test_26_samoprihlasenie_k_cudziemu_pripadu_je_zrusene(self):
        kod, r = _post(self.druhy, "/api/case/follow", {"case_id": self.CID})
        self.assertEqual(kod, 404, r)
        self.assertEqual(_post(self.druhy, "/api/case/follow", {"case_id": "neexistuje.test"})[0], 404, "rovnaká odpoveď – existencia prípadu sa neprezradí")
        self.assertEqual(_post(self.druhy, "/api/case/follow", {"case_id": self.CID, "user_id": U2})[0], 404)
        self.assertEqual(cases_v6.followers(self.conn, self.CID), [])
        self.assertEqual(cases_v6.notify_user_ids(self.conn, self.CID, U), [U])

    def test_27_vlastnik_prida_a_odoberie_sledovatela(self):
        kod, r = _post(self.spravca, "/api/case/follow", {"case_id": self.CID, "user_id": U2})
        self.assertEqual((kod, r["changed"], r["followers"]), (200, True, [U2]), r)
        self.assertEqual(cases_v6.notify_user_ids(self.conn, self.CID, U), [U, U2])
        self.assertEqual([z["action"] for z in cases_v6.events(self.conn, U2, self.CID)], ["case_follow"], "pridaný to vidí vo svojich udalostiach")
        self.assertEqual(_post(self.spravca, "/api/case/follow", {"case_id": self.CID, "user_id": 999})[0], 400)
        self.assertEqual(_post(self.treti, "/api/case/unfollow", {"case_id": self.CID, "user_id": U2})[0], 404, "cudzí sledovateľa neodoberie")
        kod, r = _post(self.spravca, "/api/case/unfollow", {"case_id": self.CID, "user_id": U2})
        self.assertEqual((kod, r["changed"], r["followers"]), (200, True, []), r)

    def test_28_sledovatel_odoberie_sam_seba(self):
        _post(self.spravca, "/api/case/follow", {"case_id": self.CID, "user_id": U2})
        kod, r = _post(self.druhy, "/api/case/unfollow", {"case_id": self.CID})
        self.assertEqual((kod, r["changed"], r["is_follower"]), (200, True, False), r)
        self.assertEqual(_post(self.druhy, "/api/case/unfollow", {"case_id": self.CID})[0], 404)

    def test_29_vlastny_pripad_s_rovnakym_id_cudzie_udalosti_nespristupni(self):
        """Obídenie, ktoré by ostalo bez väzby na vlastníka: založím si prípad s rovnakým id, pridám sa k nemu a dostávam udalosti cudzieho."""
        cases_mod.watch_case(self.CID, U2)
        kod, r = _post(self.druhy, "/api/case/follow", {"case_id": self.CID})
        self.assertEqual((kod, r["changed"]), (200, True), r)   # vlastný prípad sledovať smie (ako doteraz tlačidlo „Sledovať“)
        self.assertEqual(cases_v6.notify_user_ids(self.conn, self.CID, U), [U], "udalosti prípadu správcu sledovateľ cudzieho prípadu nedostane")
        self.assertEqual(cases_v6.notify_user_ids(self.conn, self.CID, U2), [U2])
        kod, r = _post(self.druhy, "/api/case/follow", {"case_id": self.CID, "user_id": U3})   # ani tretieho k cudziemu prípadu nepridá
        self.assertEqual(kod, 200)
        self.assertEqual(cases_v6.notify_user_ids(self.conn, self.CID, U), [U])
        self.assertEqual(cases_v6.notify_user_ids(self.conn, self.CID, U2), [U2, U3])
        self.assertEqual(cases_v6.case_meta(self.conn, U, self.CID)["followers"], [], "vlastník vidí len sledovateľov svojho prípadu")

    def test_30_spravca_prida_sledovatela_k_pripadu_ineho_vlastnika(self):
        cid = "iny-partner.test"
        cases_mod.watch_case(cid, U3)
        kod, r = _post(self.spravca, "/api/case/follow", {"case_id": cid, "user_id": U2})
        self.assertEqual((kod, r["changed"]), (200, True), r)
        self.assertEqual(cases_v6.notify_user_ids(self.conn, cid, U3), [U3, U2])
        self.assertEqual(self.conn.execute("SELECT owner_user_id FROM case_followers WHERE case_id=? AND user_id=?", (cid, U2)).fetchone()[0], U3)

    def test_31_zaznam_spred_zmeny_plati_ako_doteraz(self):
        self.assertTrue(cases_v6.follow(self.conn, self.CID, U3))   # bez vlastníka = riadok ako pred zmenou
        self.assertEqual(cases_v6.notify_user_ids(self.conn, self.CID, U), [U, U3])
        self.assertEqual(cases_v6.followers(self.conn, self.CID), [U3])

    def test_32_databaza_bez_noveho_stlpca_funguje_po_starom(self):
        """Skript centrály beží nad databázou aj pred reštartom služby (stĺpec ešte nie je) – čítanie ani zápis nesmú spadnúť."""
        self.conn.execute("ALTER TABLE case_followers DROP COLUMN owner_user_id")
        self.conn.commit()
        self.assertTrue(cases_v6.follow(self.conn, self.CID, U2, U))
        self.assertEqual(cases_v6.followers(self.conn, self.CID, U), [U2])
        self.assertEqual(cases_v6.notify_user_ids(self.conn, self.CID, U), [U, U2])
        self.assertEqual(cases_v6.followers_detail(self.conn, self.CID, U)[0]["user_id"], U2)
        self.assertTrue(cases_v6.unfollow(self.conn, self.CID, U2, U))


if __name__ == "__main__":
    unittest.main()
