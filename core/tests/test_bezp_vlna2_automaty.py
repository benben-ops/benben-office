"""Bezpečnostné opravy – vlna 2 (1. 12. 2026): A11 automatické správy, príkazy Telegramu, kalendár; A12 náhľad príloh.

A11: odpoveď režimu Auto nesie `Auto-Submitted: auto-replied`; prichádzajúca správa od automatu (Auto-Submitted ≠ no, Precedence bulk |
     auto_reply) sa pri sťahovaní označí a do režimu Auto sa nepustí (znamenie Auto nevznikne, návrh odpovede je „ticho“);
     príkazy Telegramu len zo súkromného rozhovoru; znak CR v kalendári.
A12: náhľad obrázka sa ponúka len pre typy, ktoré služba podá v okne (PNG, JPEG, GIF, WebP) – SVG a iné len na stiahnutie.
Dočasná databáza; SMTP, IMAP, Telegram aj motor AI sú náhrady – nič neodchádza."""
import email
import json
import os
import time
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from src.store import db   # noqa: E402
from src.ai import engine, orchestrator_v6 as v6   # noqa: E402
from src.api import prilohy_hlavicky, serialize   # noqa: E402
from src.connectors import imap_client, smtp_client   # noqa: E402
from src.modules import actions, automaty, case_auto, case_context, cases as cases_mod, ical, notify, notify_matrix, relevance, roles   # noqa: E402
from src.modules import komunikacia as km, komunikacia_migracia as mig, telegram_in   # noqa: E402

U, H = 1, 3
CID = "osoba@cudzia-domena.test"
UCET = {"id": "ucet-1", "user_id": U, "email": "prvy@example.test", "secret_ref": "x", "smtp": {"host": "smtp.example.test", "port": 587}}


def _hlavicky(**navyse):
    m = email.message.EmailMessage()
    m["Message-ID"] = "<sprava-1@cudzia-domena.test>"
    m["From"] = "Osoba <%s>" % CID
    m["To"] = "prvy@example.test"
    m["Subject"] = "Predmet"
    for k, v in navyse.items():
        m[k.replace("_", "-")] = v
    return m


class RozpoznanieAutomatu(unittest.TestCase):
    def test_01_hlavicky(self):
        self.assertFalse(automaty.z_hlaviciek(_hlavicky()))
        self.assertFalse(automaty.z_hlaviciek(_hlavicky(Auto_Submitted="no")))
        self.assertFalse(automaty.z_hlaviciek(_hlavicky(Precedence="first-class")))
        for h in ({"Auto_Submitted": "auto-replied"}, {"Auto_Submitted": "auto-generated"}, {"Auto_Submitted": "AUTO-REPLIED; owner-email=x"},
                  {"Precedence": "bulk"}, {"Precedence": "Auto_Reply"}):
            self.assertTrue(automaty.z_hlaviciek(_hlavicky(**h)), h)

    def test_02_stahovanie_si_hlavicky_vyziada_a_spravu_oznaci(self):
        self.assertIn("AUTO-SUBMITTED", imap_client.META_FIELDS)
        self.assertIn("PRECEDENCE", imap_client.META_FIELDS)

        class Spojenie:
            def __init__(self):
                self.prikazy = []

            def uid(self, cmd, *args):
                self.prikazy.append((cmd,) + args)
                return "OK", [(b"1 (UID 5 FLAGS () BODY[HEADER.FIELDS (X)] {10}", _hlavicky(Auto_Submitted="auto-replied").as_bytes()), b")",
                              (b"2 (UID 6 FLAGS () BODY[HEADER.FIELDS (X)] {10}", _hlavicky().as_bytes()), b")"]
        sp = Spojenie()
        metas = imap_client.fetch_metas(sp, [5, 6], UCET)
        self.assertEqual(sp.prikazy[0][2], imap_client.META_FIELDS)
        self.assertEqual([(m["raw_uid"], m["automat"]) for m in metas], [(5, 1), (6, 0)])

    def test_03_synchronizacia_priznak_uklada(self):
        with open(os.path.join(helpers.BASE_DIR, "src", "pipeline", "sync.py"), encoding="utf-8") as f:
            zdroj = f.read()
        self.assertIn("db.upsert_email(conn, e)\n            automaty.oznac(conn, e)", zdroj)


class UlozenyPriznak(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_automaty")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        helpers.seed_account(self.conn, "ucet-1", user_id=U, email="prvy@example.test")
        self.r1 = helpers.seed_mail(self.conn, "ucet-1", 1, user_id=U, from_addr=CID, msg_id="<clovek@cudzia-domena.test>", body="od človeka")
        self.r2 = helpers.seed_mail(self.conn, "ucet-1", 2, user_id=U, from_addr=CID, msg_id="<automat@cudzia-domena.test>", body="mimo kancelárie")

    def test_04_oznacenie_a_citanie(self):
        automaty.oznac(self.conn, {"id": "<clovek@cudzia-domena.test>", "user_id": U, "automat": 0})
        automaty.oznac(self.conn, {"id": "<automat@cudzia-domena.test>", "user_id": U, "automat": 1})
        self.conn.commit()
        ids = ["<clovek@cudzia-domena.test>", "<automat@cudzia-domena.test>"]
        self.assertEqual(automaty.z_mailov(self.conn, U, ids), {"<automat@cudzia-domena.test>"})
        self.assertEqual(automaty.z_mailov(self.conn, 2, ids), set(), "príznak patrí používateľovi")
        self.assertFalse(automaty.vsetky(self.conn, U, ids))
        self.assertTrue(automaty.vsetky(self.conn, U, ids[1:]))
        self.assertFalse(automaty.vsetky(self.conn, U, []))
        # opätovné uloženie správy (ďalšia synchronizácia) príznak nezmaže
        db.upsert_email(self.conn, {"id": "<automat@cudzia-domena.test>", "user_id": U, "account_id": "ucet-1", "raw_uid": 2, "flags": "\\Seen", "folder": "INBOX"})
        self.assertTrue(automaty.vsetky(self.conn, U, ids[1:]))

    def test_05_databaza_bez_stlpca_sa_sprava_ako_doteraz(self):
        self.conn.execute("ALTER TABLE emails DROP COLUMN automat")
        self.conn.commit()
        automaty.oznac(self.conn, {"id": "<automat@cudzia-domena.test>", "user_id": U, "automat": 1})
        self.assertEqual(automaty.z_mailov(self.conn, U, ["<automat@cudzia-domena.test>"]), set())
        self.assertFalse(automaty.vsetky(self.conn, U, ["<automat@cudzia-domena.test>"]))


class OdchadzajucaHlavicka(unittest.TestCase):
    def _odosli(self, **kw):
        odoslane = []

        class Smtp:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def ehlo(self):
                pass

            def starttls(self, **k):
                pass

            def login(self, *a):
                pass

            def send_message(self, msg):
                odoslane.append(msg)
        from src.pipeline import sent_append
        from src.modules import messages_mail
        with mock.patch.object(smtp_client.smtplib, "SMTP", Smtp), mock.patch.object(smtp_client, "load_secret", lambda ref: ("x", "heslo")), \
                mock.patch.object(sent_append, "append_after_send", lambda *a, **k: None), \
                mock.patch.object(messages_mail, "record_sent_auto", lambda *a, **k: None):
            smtp_client.send_mail(UCET, "komu@cudzia-domena.test", "Re: Predmet", "telo", **kw)
        return odoslane[0]

    def test_06_automaticka_odpoved_nesie_hlavicku(self):
        self.assertEqual(self._odosli(auto=True)["Auto-Submitted"], "auto-replied")

    def test_07_bezne_odoslanie_hlavicku_nema(self):
        self.assertIsNone(self._odosli()["Auto-Submitted"])
        self.assertIsNone(self._odosli(cc="kopia@example.test")["Auto-Submitted"])

    def test_08_akteri_rezimu_auto(self):
        self.assertEqual(actions.AUTO_AKTERI, case_auto.ACTORS + ("automation",))   # režim Auto + automat recenzií

    def test_08b_automat_recenzii_posiela_priznak(self):
        from src.modules import reviews
        videne = []
        with mock.patch.object(actions, "send_reply", lambda *a, **kw: videne.append(kw) or {"ok": True}):
            reviews._send(1, U, "telo", "Predmet", "komu@cudzia-domena.test", None)
        self.assertEqual(videne[0]["actor"], "automation")
        self.assertIn(videne[0]["actor"], actions.AUTO_AKTERI)


class OdpovedPodlaAktera(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_odpoved")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        helpers.seed_account(self.conn, "ucet-1", user_id=U, email="prvy@example.test")
        self.volania = []

        def _send_mail(acc, to, subj, body, **kw):
            self.volania.append(kw)
            return "<odoslane-%d@example.test>" % len(self.volania)
        for z in (mock.patch.object(smtp_client, "send_mail", _send_mail), mock.patch.object(actions, "_sent_po_odoslani", lambda acc: None),
                  mock.patch.object(actions.actions_flags, "seen_after_reply", lambda *a, **kw: None)):
            z.start(); self.addCleanup(z.stop)

    def test_09_len_akteri_rezimu_auto_posielaju_priznak(self):
        for i, (akter, ocakavane) in enumerate((("claude-auto", True), ("sluzba-auto", True), ("automation", True), ("ui", False), ("claude", False), ("mcp", False), (None, False))):
            rowid = helpers.seed_mail(self.conn, "ucet-1", 100 + i, user_id=U, from_addr=CID, body="otázka")
            r = actions.send_reply(rowid, U, "odpoveď", actor=akter)
            self.assertTrue(r.get("ok"), (akter, r))
            self.assertEqual(self.volania[-1].get("auto", False), ocakavane, akter)
            if not ocakavane:
                self.assertNotIn("auto", self.volania[-1], "bežné odoslanie volá SMTP presne ako doteraz")


class RezimAutoAAutomat(unittest.TestCase):
    """Návrh odpovede (auto_draft) a znamenie Auto pri novej pošte osoby v režime Auto."""

    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_auto")
        self.conn = c = helpers.init_db_isolated()
        self.addCleanup(c.close)
        c.execute("UPDATE users SET role='admin', email='spravca@example.test', name='Správca' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Osoba Skúšobná", CID, "x"))
        helpers.seed_account(c, acc_id="ucet-1", user_id=U, email="prvy@example.test")
        roles.assign(c, U, ["obchodnik", "admin"])
        notify_matrix.ensure_defaults(c, U, "obchodnik")
        db.set_settings(c, {"notify.enabled": "1", "notify.telegram_chat_id": "1", "cases.auto": CID}, U)
        case_context.set_party(c, U, CID, "Osoba", addresses=[CID], actor="test")
        c.commit()
        mig.run(c, U); c.commit()
        km.uprav_osobu(c, km.osoba_by_ucet(c, H)["id"], auto=1)
        c.commit()
        self.motor, self.tg = [], []
        for z in (mock.patch.object(engine, "run_claude", lambda prompt, settings, **kw: (self.motor.append(prompt), json.dumps(
                      {"typ": "odpoved", "text": "Odpoveď.", "podpis": "", "dotaz": "", "dovod": "", "podklad": "", "istota": 0.8}))[1]),
                  mock.patch.object(notify, "send_telegram", lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.tg.append(text) or True))):
            z.start(); self.addCleanup(z.stop)
        self.n = 0

    def _mail(self, telo, automat=False):
        self.n += 1
        mid = f"<m{self.n}@cudzia-domena.test>"
        rowid = helpers.seed_mail(self.conn, "ucet-1", self.n, user_id=U, from_addr=CID, msg_id=mid, subject="Otázka", body=telo,
                                  ts=int(time.time()) - 100 + self.n, unread=1)
        relevance.set_many(self.conn, mid, U, {"obchodnik": "act"})
        automaty.oznac(self.conn, {"id": mid, "user_id": U, "automat": 1 if automat else 0})
        self.conn.commit()
        return rowid

    def _navrh(self):
        r = v6.run_action(self.conn, U, "auto_draft", {"case_id": CID}, actor="claude-auto")
        return r.get("result") or r

    def test_10_sprava_od_cloveka_dostane_navrh_ako_doteraz(self):
        rowid = self._mail("Kedy bude uzávierka?")
        d = self._navrh()
        self.assertEqual((d["typ"], d["kanal"], d["ref"]), ("odpoved", "email", str(rowid)), d)
        self.assertEqual(len(self.motor), 1)

    def test_11_sprava_od_automatu_je_ticho_a_motor_sa_nespusti(self):
        self._mail("Som mimo kancelárie do pondelka.", automat=True)
        d = self._navrh()
        self.assertEqual(d["typ"], "ticho", d)
        self.assertIn("automat", d["dovod"])
        self.assertEqual(self.motor, [], "na automatickú správu sa odpoveď ani nepripravuje")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM auto_navrhy").fetchone())

    def test_12_clovek_aj_automat_odpoved_patri_cloveku(self):
        r1 = self._mail("Kedy bude uzávierka?")
        self._mail("Automatické potvrdenie prijatia.", automat=True)
        d = self._navrh()
        self.assertEqual((d["typ"], d["ref"], d["sprav"]), ("odpoved", str(r1), 1), d)
        self.assertEqual(len(self.motor), 1)

    def test_13_znamenie_auto_len_pri_poste_od_cloveka(self):
        cases_mod.watch_case(CID, U)
        self._mail("Som mimo kancelárie.", automat=True)
        pending = notify.pending_cases(self.conn, U)
        self.assertTrue(notify.notify_case(U, CID, pending[CID], None))
        self.assertTrue(self.tg and not self.tg[-1].startswith(case_auto.SIGNAL), self.tg)   # bežné upozornenie správcovi, bez znamenia Auto
        self.assertEqual((db.get_setting(self.conn, case_auto.PENDING_PREFIX + CID, U) or ""), "")
        self._mail("A ešte otázka od človeka.")
        pending = notify.pending_cases(self.conn, U)
        self.assertTrue(notify.notify_case(U, CID, pending[CID], None))
        self.assertTrue(self.tg[-1].startswith(case_auto.SIGNAL), self.tg[-1])
        self.assertNotEqual((db.get_setting(self.conn, case_auto.PENDING_PREFIX + CID, U) or ""), "")


class PrikazyTelegramu(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_tg")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        self.conn.commit()

    def _sprava(self, chat_id, typ=None, text="/pomoc"):
        chat = {"id": chat_id, **({"type": typ} if typ else {})}
        return {"update_id": 1, "message": {"message_id": 1, "chat": chat, "from": {"id": 4242}, "text": text}}

    def test_14_sukromny_rozhovor_spravcu_prikaz_vykona(self):
        db.set_settings(self.conn, {"notify.telegram_chat_id": "7001234"}, U)
        for typ in ("private", None):   # typ posiela Telegram vždy; chýbajúci (staršie náhrady) sa berie ako súkromný
            von = telegram_in.process_update(self.conn, self._sprava(7001234, typ))
            self.assertTrue(von and von[0] == "7001234" and von[1], (typ, von))
        self.assertEqual(helpers.audit_rows(self.conn, "telegram_denied"), [])

    def test_15_skupina_prikaz_nevykona(self):
        """Číslo skupiny v nastavení upozornení: príkaz (aj „ano #kľúč“ s ľudským pôvodom) by smel dať každý člen skupiny."""
        db.set_settings(self.conn, {"notify.telegram_chat_id": "-10070012"}, U)
        with mock.patch.object(telegram_in, "handle_text", side_effect=AssertionError("príkaz zo skupiny sa nesmie vykonať")):
            self.assertIsNone(telegram_in.process_update(self.conn, self._sprava(-10070012, "supergroup", "ano #abc")))
            self.assertIsNone(telegram_in.process_update(self.conn, self._sprava(-10070012, None, "ano #abc")))
        db.set_settings(self.conn, {"notify.telegram_chat_id": "7001234"}, U)
        with mock.patch.object(telegram_in, "handle_text", side_effect=AssertionError("typ group sa nesmie vykonať")):
            self.assertIsNone(telegram_in.process_update(self.conn, self._sprava(7001234, "group", "ano #abc")))
        self.assertEqual(len(helpers.audit_rows(self.conn, "telegram_denied")), 3)


class KalendarAPrilohy(unittest.TestCase):
    def test_16_cr_v_kalendari(self):
        self.assertEqual(ical._esc("Názov\rX-PODVRH:1"), "Názov\\nX-PODVRH:1")
        self.assertEqual(ical._esc("riadok 1\r\nriadok 2\nriadok 3"), "riadok 1\\nriadok 2\\nriadok 3")
        self.assertEqual(ical._esc("a;b,c\\d"), "a\\;b\\,c\\\\d")
        ics = ical.build_ics([{"id": "u1", "summary": "Stretnutie\rATTENDEE:mailto:x@example.com", "start": "2026-12-02T10:00:00", "end": "2026-12-02T11:00:00"}])
        self.assertNotIn("\rATTENDEE", ics)
        self.assertFalse([r for r in ics.replace("\r\n", "\n").split("\n") if r.startswith("ATTENDEE")])

    def test_17_nahlad_len_pre_typy_podavane_v_okne(self):
        for mime in ("image/png", "image/jpeg", "IMAGE/GIF", "image/webp", "image/png; name=x.png"):
            self.assertTrue(prilohy_hlavicky.v_okne(mime), mime)
        for mime in ("image/svg+xml", "image/bmp", "image/tiff", "text/html", "application/pdf", "", None):
            self.assertFalse(prilohy_hlavicky.v_okne(mime), mime)
        for mime in ("image/png", "image/svg+xml", "application/pdf"):   # náhľad sa ponúka práve vtedy, keď služba súbor podá v okne
            typ, hl = prilohy_hlavicky.priloha(mime, "subor")
            self.assertEqual(prilohy_hlavicky.v_okne(mime), dict(hl)["Content-Disposition"].startswith("inline"), mime)

    def test_18_zoznam_priloh_spravy(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_prilohy")
        conn = helpers.init_db_isolated()
        self.addCleanup(conn.close)
        helpers.seed_account(conn, "ucet-1", user_id=U, email="prvy@example.test")
        rowid = helpers.seed_mail(conn, "ucet-1", 1, user_id=U, msg_id="<p@cudzia-domena.test>", body="x")
        for i, (nazov, mime) in enumerate((("obrazok.png", "image/png"), ("kresba.svg", "image/svg+xml"), ("doklad.pdf", "application/pdf"))):
            conn.execute("INSERT INTO attachments(email_id, user_id, filename, mime_type, size_bytes, is_inline, file_path) VALUES (?,?,?,?,?,0,'')",
                         ("<p@cudzia-domena.test>", U, nazov, mime, 10))
        conn.commit()
        prilohy = {a["filename"]: a["is_image"] for a in serialize.mail_detail(conn, rowid, U)["attachments"]}
        self.assertEqual(prilohy, {"obrazok.png": True, "kresba.svg": False, "doklad.pdf": False})


class KlucGeminiVHlavicke(unittest.TestCase):
    """Nález auditu A3 N4: kľúč služby Gemini ide v hlavičke x-goog-api-key, nie v adrese požiadavky. Bez siete – urlopen je náhrada;
    kľúč je vymyslený reťazec, skutočný sa nečíta."""
    KLUC = "vymysleny-kluc-len-pre-test-000"

    def _prepis(self, odpoved=None, chyba=None):
        from src.modules import media_gemini
        poziadavky = []

        class Odpoved:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(odpoved or {"candidates": [{"content": {"parts": [{"text": "prepis"}]}}]}).encode()

        def urlopen(req, timeout=None):
            poziadavky.append(req)
            if chyba:
                raise chyba
            return Odpoved()
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_vlna2_gemini")
        conn = helpers.init_db_isolated()
        self.addCleanup(conn.close)
        with mock.patch.object(media_gemini, "_key", lambda c: self.KLUC), mock.patch.object(media_gemini.urllib.request, "urlopen", urlopen):
            try:
                return media_gemini.transcribe(conn, "voice", "audio/ogg", b"zvuk"), poziadavky
            except RuntimeError as e:
                return e, poziadavky

    def test_19_kluc_je_v_hlavicke_nie_v_adrese(self):
        text, poziadavky = self._prepis()
        self.assertEqual(text, "prepis")
        req = poziadavky[0]
        self.assertNotIn(self.KLUC, req.full_url)
        self.assertNotIn("key=", req.full_url)
        self.assertTrue(req.full_url.startswith("https://generativelanguage.googleapis.com/v1beta/models/"))
        self.assertTrue(req.full_url.endswith(":generateContent"))
        self.assertEqual({k.lower(): v for k, v in req.header_items()}.get("x-goog-api-key"), self.KLUC)
        self.assertEqual(req.get_method(), "POST")
        self.assertNotIn(self.KLUC.encode(), req.data)

    def test_20_chyba_sluzby_kluc_neprezradi(self):
        import io
        import urllib.error
        from src.modules import media_gemini
        chyba = urllib.error.HTTPError("https://generativelanguage.googleapis.com/x", 400, "Bad Request", {}, io.BytesIO(b'{"error": "zly vstup"}'))
        vysledok, poziadavky = self._prepis(chyba=chyba)
        self.assertIsInstance(vysledok, RuntimeError)
        self.assertNotIn(self.KLUC, str(vysledok))
        self.assertNotIn(self.KLUC, poziadavky[0].full_url)
        self.assertTrue(hasattr(media_gemini, "transcribe"))


if __name__ == "__main__":
    unittest.main()
