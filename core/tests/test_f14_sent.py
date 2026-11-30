"""T14 — Odoslaná pošta (23. 10. 2026). Fake IMAP (Sent priečinok), dočasná DB, žiadna sieť, žiadny AI engine.
T14.1 sync Sent → sent_emails (origin app/klient podľa Message-ID), idempotentný, `emails` nedotknuté (ZERO CHANGE Triage).
T14.2 záznam aplikácie (msg_messages direction=out) → source='app'; neskorší IMAP nález ten istý Message-ID → povýšenie na 'imap' (1 riadok).
T14.3 owner-scoping: list_sent/endpoint user 2 nevidí user 1; filter účtu; hľadanie.
T14.4 UIDVALIDITY zmena → plný resync bez duplicít; zmazanie na serveri → riadok zmizne.
T14.5 endpointy: /api/sent zoznam + počty, /api/sent/<id> detail s lazy telom, cudzí účet → 403.
T14.6 (23. 10. 2026 APPEND) send_mail ne-Gmail → IMAP APPEND do Sent (\\Seen, Date), audit sent_append + uid, nastavenie
      sent.folder.<id>; následný sync Sent → riadok source='imap' origin='app' (povýšenie, 1 riadok).
T14.7 fail-open: APPEND zlyhá / IMAP spojenie zlyhá / Sent nenájdený → mail odoslaný, Message-ID vrátené, audit sent_append_failed.
T14.8 Gmail účet (host) → žiadny APPEND, audit sent_append_skipped_gmail.
T14.9 backfill: app záznam s prijatou kópiou (emails) → dry-run bez APPEND; ostrý beh APPEND bez transportných hlavičiek,
      audit sent_append_backfill, idempotentné (už v Sent); záznam bez kópie → len dôvod.
"""
import json
import socket
import unittest
from email.utils import formatdate, make_msgid

from tests import helpers
from src.store import db
from src.store import db_schema_sent as sent_db
from src.pipeline import sync_sent
from src.api import routes_sent, serialize
from src.connectors import smtp_client
from src.pipeline import sent_append

ACC = "acc-test"
HOST = socket.gethostname()


def _hdr(mid, to="kunde@example.test", subject="Ponuka", cc="", body="telo odoslaneho mailu"):
    h = (f"Message-ID: {mid}\r\nFrom: tester@example.test\r\nTo: {to}\r\n" + (f"Cc: {cc}\r\n" if cc else "")
         + f"Subject: {subject}\r\nDate: Thu, 23 Oct 2026 08:00:00 +0200\r\n\r\n{body}\r\n")
    return h.encode()


class _H:
    """Stub HTTP handlera pre routes_sent (len _auth_user/_send/path)."""
    def __init__(self, uid, path):
        self.path, self._u, self.out = path, {"id": uid, "name": "t", "email": "t@x", "role": "user"}, None

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, body)


class T14Sent(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t14")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)
        helpers.seed_account(self.conn, "acc-other", user_id=2, email="other@example.test")
        self.acc = db.get_account(self.conn, ACC)
        self.fake = helpers.FakeIMAP({}, sent={
            101: _hdr(f"<app-1@{HOST}>", subject="Od Clauda"),
            102: _hdr("<client-1@mail.example.test>", to="partner@firma.test", cc="kopia@firma.test", subject="Z klienta"),
        })

    def tearDown(self):
        self.conn.close()

    def _sync(self):
        with helpers.patched_imap(self.fake):
            return sync_sent.sync_account_sent(self.conn, self.acc, days=90)

    def test_t14_1_sync_and_zero_change(self):
        before = (self.conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0], serialize.mails_json(self.conn, 1))
        r = self._sync()
        self.assertTrue(r["ok"], r); self.assertEqual((r["folder"], r["new"], r["window"]), ("Sent", 2, 2))
        rows = {x["raw_uid"]: x for x in self.conn.execute("SELECT * FROM sent_emails")}
        self.assertEqual(set(rows), {101, 102})
        self.assertEqual((rows[101]["origin"], rows[102]["origin"]), ("app", "client"))
        self.assertEqual((rows[102]["to_addr"], rows[102]["cc_addr"]), ("partner@firma.test", "kopia@firma.test"))
        self.assertEqual(rows[101]["source"], "imap"); self.assertEqual(rows[101]["body_fetched"], 0)
        st = sent_db.get_state(self.conn, ACC); self.assertEqual((st["folder"], st["uidvalidity"], st["last_count"]), ("Sent", 1, 2))
        # ZERO CHANGE: tabuľka emails a výstup Triage sú nedotknuté; žiadna location/pending/triage fronta
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0], before[0])
        self.assertEqual(serialize.mails_json(self.conn, 1), before[1])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM email_locations").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM emails WHERE ai_done=0").fetchone()[0], 0)
        self.assertTrue(self.fake.readonly)   # Sent otvorený len na čítanie
        self.assertFalse(any(c[0] in ("STORE", "COPY", "MOVE", "APPEND") for c in self.fake.calls))
        r2 = self._sync()   # idempotentné
        self.assertEqual((r2["new"], r2["deleted"]), (0, 0))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sent_emails").fetchone()[0], 2)
        self.assertEqual(len(helpers.audit_rows(self.conn, action="sync_sent")), 1)   # len pri zmene

    def test_t14_2_app_record_then_imap_merge(self):
        from src.modules import messages_mail
        tid = messages_mail.case_thread(self.conn, 1, "firma.test", "domain")
        mid = f"<app-2@{HOST}>"
        meta = {"from": "tester@example.test", "to": "partner@firma.test", "subject": "Len z aplikácie", "snippet": "ahoj"}
        self.conn.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, created_at, ext_ref, direction, meta) "
                          "VALUES (?,1,'x','email','2026-10-23T06:00:00+00:00',?, 'out', ?)", (tid, mid + "#firma.test", json.dumps(meta)))
        self.conn.commit()
        self.assertEqual(sync_sent.import_app_sent(self.conn, 1), 1)
        self.assertEqual(sync_sent.import_app_sent(self.conn, 1), 0)   # idempotentné
        row = self.conn.execute("SELECT * FROM sent_emails WHERE message_id=?", (mid,)).fetchone()
        self.assertEqual((row["source"], row["origin"], row["raw_uid"], row["to_addr"], row["snippet"]), ("app", "app", None, "partner@firma.test", "ahoj"))
        self.assertGreater(row["ts"], 0)
        # ten istý Message-ID sa neskôr objaví v IMAP Sent → povýšenie, stále 1 riadok
        self.fake.sent[103] = _hdr(mid, to="partner@firma.test", subject="Len z aplikácie")
        self._sync()
        rows = self.conn.execute("SELECT * FROM sent_emails WHERE message_id=?", (mid,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["source"], rows[0]["raw_uid"], rows[0]["origin"], rows[0]["snippet"]), ("imap", 103, "app", "ahoj"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sent_emails").fetchone()[0], 3)

    def test_t14_3_owner_scope_filter_search(self):
        self._sync()
        self.assertEqual(len(sent_db.list_sent(self.conn, 1)), 2)
        self.assertEqual(len(sent_db.list_sent(self.conn, 2)), 0)
        self.assertEqual(len(sent_db.list_sent(self.conn, 1, account_id="acc-other")), 0)
        self.assertEqual([r["raw_uid"] for r in sent_db.list_sent(self.conn, 1, q="partner")], [102])
        self.assertEqual([r["raw_uid"] for r in sent_db.list_sent(self.conn, 1, q="od clauda")], [101])
        self.assertEqual(sent_db.count_sent(self.conn, 1)["by_account"], {ACC: 2})
        self.assertEqual(sent_db.count_sent(self.conn, 2)["total"], 0)

    def test_t14_4_uidvalidity_and_deleted(self):
        self._sync()
        del self.fake.sent[102]
        r = self._sync()
        self.assertEqual((r["new"], r["deleted"]), (0, 1))
        self.assertEqual({x[0] for x in self.conn.execute("SELECT raw_uid FROM sent_emails")}, {101})
        self.fake.untagged_responses["UIDVALIDITY"] = [b"2"]
        self.fake.sent[102] = _hdr("<client-1@mail.example.test>", to="partner@firma.test")
        r = self._sync()
        self.assertEqual((r["reset"], r["new"]), (1, 2))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sent_emails").fetchone()[0], 2)
        self.assertEqual(sent_db.get_state(self.conn, ACC)["uidvalidity"], 2)

    def test_t14_5_endpoints(self):
        self._sync()
        h = _H(1, "/api/sent?account=acc-test")
        self.assertTrue(routes_sent.handle_get(h, "/api/sent"))
        code, body = h.out; d = json.loads(body)
        self.assertEqual(code, 200); self.assertEqual(d["counts"]["total"], 2); self.assertEqual(d["window_days"], 90)
        self.assertEqual([i["origin"] for i in d["items"]], ["app", "client"] if d["items"][0]["msg_id"].startswith("<app") else ["client", "app"])
        self.assertEqual(d["states"][ACC]["folder"], "Sent")
        h = _H(2, "/api/sent?account=acc-test")   # cudzí účet
        routes_sent.handle_get(h, "/api/sent"); self.assertEqual(h.out[0], 403)
        h = _H(2, "/api/sent"); routes_sent.handle_get(h, "/api/sent"); self.assertEqual(json.loads(h.out[1])["counts"]["total"], 0)
        sid = d["items"][0]["id"]
        h = _H(2, f"/api/sent/{sid}"); routes_sent.handle_get(h, f"/api/sent/{sid}"); self.assertEqual(h.out[0], 404)
        h = _H(1, f"/api/sent/{sid}")
        with helpers.patched_imap(self.fake):
            routes_sent.handle_get(h, f"/api/sent/{sid}")
        code, body = h.out; det = json.loads(body)
        self.assertEqual(code, 200); self.assertEqual(det["id"], sid); self.assertIn("telo odoslaneho mailu", det["body"])
        self.assertEqual(self.conn.execute("SELECT body_fetched FROM sent_emails WHERE id=?", (int(sid),)).fetchone()[0], 1)
        self.assertEqual(det["attachments"], []); self.assertIsNone(det["inbox_rowid"])
        self.assertFalse(routes_sent.handle_get(_H(1, "/api/mails"), "/api/mails"))   # existujúce cesty nechytá


class _FakeSMTP:
    """Stub smtplib.SMTP: nič neodošle, len zaznamená správu (T14.6–T14.8)."""
    sent = []

    def __init__(self, host, port, timeout=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self):
        pass

    def starttls(self, context=None):
        pass

    def login(self, user, pw):
        pass

    def send_message(self, msg):
        _FakeSMTP.sent.append(msg)


class T14Append(unittest.TestCase):
    """IMAP APPEND do Sent po odoslaní + spätné doplnenie (sent_append)."""

    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("t14b")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)
        helpers.seed_account(self.conn, "acc-gmail", user_id=1, email="g@example.test", host="imap.gmail.com")
        self.acc = db.get_account(self.conn, ACC)
        self.gmail = db.get_account(self.conn, "acc-gmail")
        self.fake = helpers.FakeIMAP({}, sent={101: _hdr("<client-1@mail.example.test>", subject="Z klienta")})
        _FakeSMTP.sent = []
        self._orig = (smtp_client.smtplib.SMTP, smtp_client.load_secret)
        smtp_client.smtplib.SMTP = _FakeSMTP
        smtp_client.load_secret = lambda ref: ("tester@example.test", "fake-password")

    def tearDown(self):
        smtp_client.smtplib.SMTP, smtp_client.load_secret = self._orig
        self.conn.close()

    def _send(self, fake=None, connect_error=None, account=None, **kw):
        with helpers.patched_imap(fake or self.fake, connect_error=connect_error):
            return smtp_client.send_mail(account or self.acc, "kunde@example.test", "Ponuka APPEND", "telo odoslaneho mailu", **kw)

    def test_t14_6_append_after_send(self):
        mid = self._send(cc="kopia@example.test")
        self.assertEqual(len(_FakeSMTP.sent), 1)
        self.assertEqual(len(self.fake.appended), 1)
        name, flags, ts, raw = self.fake.appended[0]
        self.assertEqual((name, flags), ("Sent", "\\Seen"))
        self.assertIsInstance(ts, float)                                   # INTERNALDATE = hlavička Date
        self.assertIn(mid.encode(), raw); self.assertIn(b"telo odoslaneho mailu", raw); self.assertIn(b"Cc: kopia@example.test", raw)
        self.assertFalse(any(c[0] in ("STORE", "COPY", "MOVE") for c in self.fake.calls))   # jediný zápis = APPEND
        a = helpers.audit_rows(self.conn, action="sent_append")
        self.assertEqual(len(a), 1); self.assertEqual(a[0]["ok"], 1); self.assertIn("uid=201", a[0]["detail"]); self.assertIn(mid, a[0]["detail"])
        self.assertEqual(db.get_setting(self.conn, "sent.folder.acc-test", 1), "Sent")      # názov priečinka uložený
        self._send()                                                       # 2. mail: priečinok z nastavenia, bez LIST
        self.assertEqual(len(self.fake.appended), 2)
        self.assertIn("folder_src=setting", helpers.audit_rows(self.conn, action="sent_append")[-1]["detail"])
        with helpers.patched_imap(self.fake):                              # sync Sent nájde APPEND-nutý mail → imap/app
            r = sync_sent.sync_account_sent(self.conn, self.acc, days=90)
        self.assertEqual(r["new"], 3)
        row = self.conn.execute("SELECT * FROM sent_emails WHERE message_id=?", (mid,)).fetchone()
        self.assertEqual((row["source"], row["origin"], row["raw_uid"], row["cc_addr"]), ("imap", "app", 201, "kopia@example.test"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sent_emails WHERE message_id=?", (mid,)).fetchone()[0], 1)

    def test_t14_7_fail_open(self):
        bad = helpers.FakeIMAP({}, sent={101: _hdr("<c@x.test>")}, fail_append=True)
        mid = self._send(fake=bad)                                         # APPEND vyhodí → mail aj tak odoslaný
        self.assertTrue(mid.startswith("<")); self.assertEqual(len(_FakeSMTP.sent), 1); self.assertEqual(bad.appended, [])
        f = helpers.audit_rows(self.conn, action="sent_append_failed")
        self.assertEqual(len(f), 1); self.assertEqual(f[0]["ok"], 0); self.assertIn("APPEND failed", f[0]["detail"])
        mid2 = self._send(connect_error=OSError("imap down"))              # IMAP spojenie zlyhá
        self.assertTrue(mid2.startswith("<")); self.assertEqual(len(_FakeSMTP.sent), 2)
        self.assertIn("imap down", helpers.audit_rows(self.conn, action="sent_append_failed")[-1]["detail"])
        self.conn.execute("DELETE FROM settings WHERE key='sent.folder.acc-test'"); self.conn.commit()   # názov z 1. LIST-u zabudnúť
        nosent = helpers.FakeIMAP({})                                       # LIST bez \\Sent a bez kandidáta → bez tichého fallbacku
        self._send(fake=nosent)
        self.assertEqual(nosent.appended, []); self.assertFalse(any(c[0] == "APPEND" for c in nosent.calls))
        self.assertIn("nenájdený", helpers.audit_rows(self.conn, action="sent_append_failed")[-1]["detail"])
        self.assertIsNone(db.get_setting(self.conn, "sent.folder.acc-test", 1))
        self.assertEqual(helpers.audit_rows(self.conn, action="sent_append"), [])

    def test_t14_8_gmail_skip(self):
        self.assertTrue(sent_append.is_gmail(self.gmail)); self.assertFalse(sent_append.is_gmail(self.acc))
        mid = self._send(account=self.gmail)
        self.assertTrue(mid.startswith("<")); self.assertEqual(self.fake.appended, [])
        self.assertFalse(any(c[0] == "APPEND" for c in self.fake.calls))
        a = helpers.audit_rows(self.conn, action="sent_append_skipped_gmail")
        self.assertEqual(len(a), 1); self.assertEqual(a[0]["account_id"], "acc-gmail")
        self.assertEqual(helpers.audit_rows(self.conn, action="sent_append"), [])

    def test_t14_9_backfill(self):
        mid_ok, mid_none = f"<app-bf-1@{HOST}>", f"<app-bf-2@{HOST}>"
        for mid, subj in ((mid_ok, "S kópiou"), (mid_none, "Bez kópie")):
            sent_db.insert_app(self.conn, {"user_id": 1, "account_id": ACC, "message_id": mid, "from_addr": "tester@example.test",
                                           "to_addr": "kunde@example.test", "subject": subj, "date": "2026-10-05T07:00:00+00:00", "ts": 1791183600, "snippet": "x"})
        # prijatá kópia (Cc) v Gmail účte usera: emails riadok + plný raw v INBOXe fake IMAP (uid 7) s transportnými hlavičkami
        raw = (b"Delivered-To: g@example.test\r\nReceived: from mail.example.test by mx.gmail.test\r\nReturn-Path: <tester@example.test>\r\n"
               + _hdr(mid_ok, cc="g@example.test", subject="S kopiou", body="plne telo odoslaneho mailu"))
        helpers.seed_mail(self.conn, "acc-gmail", 7, msg_id=mid_ok, subject="S kópiou", from_addr="tester@example.test", body="plne telo")
        self.fake.msgs[7] = set(); self.fake.meta[7] = {"raw": raw, "from": "tester@example.test"}
        self.conn.commit()
        accounts = db.list_accounts(self.conn, 1)
        with helpers.patched_imap(self.fake):
            dry = sent_append.backfill(self.conn, accounts, dry_run=True, log=lambda *a: None)
        self.assertEqual([x["message_id"] for x in dry["appended"]], [mid_ok]); self.assertTrue(dry["appended"][0]["dry_run"])
        self.assertEqual([x["message_id"] for x in dry["skipped"]], [mid_none]); self.assertIn("bez plného obsahu", dry["skipped"][0]["reason"])
        self.assertEqual(self.fake.appended, []); self.assertEqual(helpers.audit_rows(self.conn, action="sent_append_backfill"), [])
        self.assertIsNone(db.get_setting(self.conn, "sent.folder.acc-test", 1))   # dry-run nič neukladá
        with helpers.patched_imap(self.fake):
            res = sent_append.backfill(self.conn, accounts, dry_run=False, log=lambda *a: None)
        self.assertEqual((len(res["appended"]), len(res["skipped"]), res["errors"]), (1, 1, []))
        self.assertEqual(res["appended"][0]["uid"], 201)
        name, flags, ts, body = self.fake.appended[0]
        self.assertEqual((name, flags), ("Sent", "\\Seen")); self.assertAlmostEqual(ts, 1792735200.0)   # Date z hlavičky kópie
        self.assertIn(mid_ok.encode(), body); self.assertIn(b"plne telo odoslaneho mailu", body); self.assertIn(b"Cc: g@example.test", body)
        for h in (b"Received:", b"Delivered-To:", b"Return-Path:"):
            self.assertNotIn(h, body)
        self.assertFalse(any(c[0] in ("STORE", "COPY", "MOVE") for c in self.fake.calls))   # len SEARCH/FETCH + APPEND
        a = helpers.audit_rows(self.conn, action="sent_append_backfill")
        self.assertEqual(len(a), 1); self.assertIn("uid=201", a[0]["detail"])
        self.assertEqual(db.get_setting(self.conn, "sent.folder.acc-test", 1), "Sent")
        with helpers.patched_imap(self.fake):                              # opakovanie: už v Sent → nič, žiadny 2. APPEND
            again = sent_append.backfill(self.conn, accounts, dry_run=False, log=lambda *a: None)
        self.assertEqual(again["appended"], []); self.assertEqual(len(self.fake.appended), 1)
        self.assertIn("už je v Sent", [x["reason"] for x in again["skipped"]][0])
        with helpers.patched_imap(self.fake):                              # sync Sent → povýšenie app → imap, 1 riadok
            sync_sent.sync_account_sent(self.conn, self.acc, days=90)
        row = self.conn.execute("SELECT source, origin, raw_uid FROM sent_emails WHERE message_id=?", (mid_ok,)).fetchone()
        self.assertEqual(tuple(row), ("imap", "app", 201))
        self.assertEqual(self.conn.execute("SELECT source FROM sent_emails WHERE message_id=?", (mid_none,)).fetchone()[0], "app")


if __name__ == "__main__":
    unittest.main()
