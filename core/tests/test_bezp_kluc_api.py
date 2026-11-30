"""Bezpečnostné opravy – vlna 1, O5 (30. 11. 2026): kľúč API a odosielanie.

  • POST /api/action (send_reply, forward) a /api/draft_action (send, bulk_send) kľúčom API prejdú komunikačnou poistkou ako aktér `mcp`
    (rovnaká kontrola ako pri potvrdení návrhu z /api/chat/action) a do denníka ide aktér `mcp`, nie „ui“;
  • prihlásený človek v prehliadači – bez zmeny (aktér ui, zápis ručného odoslania comm_human, poistka ho nezastaví);
  • PUT cesty: kľúč bez rozsahu `write` → 403; výnimka /api/tg/media pre rozsah `telegram` (most Telegramu) ostáva.
Server beží v procese testu na 127.0.0.1:0 nad dočasnou databázou; SMTP aj IMAP sú náhrady – nič neodchádza."""
import http.client
import json
import threading
import types
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from tests import helpers
from src.store import db
from src.modules import actions, api_tokens, auth
from src.connectors import smtp_client

CUDZI = "utocnik@cudzia-domena.test"
VLASTNY = "prvy@example.test"


class KlucApiOdosielanie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_kluc_api")
        cls.conn = helpers.init_db_isolated()
        cls.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        helpers.seed_account(cls.conn, "ucet-1", user_id=1, email=VLASTNY)
        cls.kluc_zapis = api_tokens.create(cls.conn, 1, "skuska zapis", ["read", "write"])["token"]
        cls.kluc_citanie = api_tokens.create(cls.conn, 1, "skuska citanie", ["read"])["token"]
        cls.kluc_most = api_tokens.create(cls.conn, 1, "skuska most", ["read", "telegram"])["token"]
        cls.sid = auth.create_session(cls.conn, 1)
        cls.conn.commit()
        from src.api import app as app_mod
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()
        cls.conn.close()

    def setUp(self):
        self.odoslane = []

        def _send_mail(acc, to, subj, body, **kw):
            self.odoslane.append({"to": to, "cc": kw.get("cc"), "subj": subj})
            return "<odoslane-%d@example.test>" % len(self.odoslane)
        for z in (mock.patch.object(smtp_client, "send_mail", _send_mail), mock.patch.object(actions, "_sent_po_odoslani", lambda acc: None),
                  mock.patch.object(actions.actions_flags, "seen_after_reply", lambda *a, **kw: None)):
            z.start(); self.addCleanup(z.stop)
        self.n = getattr(type(self), "_n", 100) + 1
        type(self)._n = self.n
        self.rowid = helpers.seed_mail(self.conn, "ucet-1", self.n, user_id=1, from_addr="niekto@cudzia-domena.test", body="telo správy")
        self.audit_od = self.conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM audit_log").fetchone()[0]

    # ── pomôcky ──
    def _req(self, metoda, cesta, telo=None, kluc=None, sid=None, surove=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        hl = {"Content-Type": "application/json"}
        if kluc:
            hl["Authorization"] = "Bearer " + kluc
        if sid:
            hl["Cookie"] = "sid=" + sid
            hl["Origin"] = "http://127.0.0.1:%d" % self.port
        try:
            c.request(metoda, cesta, body=surove if surove is not None else (json.dumps(telo) if telo is not None else None), headers=hl)
            r = c.getresponse(); data = r.read()
            try:
                return r.status, json.loads(data)
            except ValueError:
                return r.status, data.decode("utf-8", "replace")
        finally:
            c.close()

    def _audit(self, akcia=None):
        q = "SELECT actor, action, target, ok, detail FROM audit_log WHERE rowid>?" + (" AND action=?" if akcia else "") + " ORDER BY rowid"
        return [dict(r) for r in self.conn.execute(q, (self.audit_od,) + ((akcia,) if akcia else ()))]

    def _koncept(self, to_addr=None):
        res = actions.save_reply_draft(1, self.rowid, "Dobrý deň, posielam odpoveď.", to_addr=to_addr, source="assistant", actor="chat")
        self.assertTrue(res.get("ok"), res)
        return res["draft_id"]

    def _stav_konceptu(self, did):
        return self.conn.execute("SELECT status FROM reply_drafts WHERE id=?", (did,)).fetchone()["status"]

    # ── /api/action kľúčom ──
    def test_01_kluc_preposlanie_cudziemu_zastavi_poistka(self):
        kod, d = self._req("POST", "/api/action", {"type": "forward", "id": self.rowid, "to_addr": CUDZI}, kluc=self.kluc_zapis)
        self.assertFalse(d.get("ok"), d)
        self.assertIn("firewall", str(d.get("error")))
        self.assertEqual(self.odoslane, [], "kľúčom API nesmie odísť nič mimo skupín poistky")
        zamietnute = self._audit("comm_deny")
        self.assertEqual([z["actor"] for z in zamietnute], ["mcp"], zamietnute)
        self.assertEqual(self._audit("comm_human"), [], "odoslanie kľúčom sa nesmie zapísať ako ručné odoslanie človeka")

    def test_02_kluc_odpoved_cudziemu_odosielatelovi_zastavi_poistka(self):
        kod, d = self._req("POST", "/api/action", {"type": "send_reply", "id": self.rowid, "body": "odpoveď"}, kluc=self.kluc_zapis)
        self.assertFalse(d.get("ok"), d)
        self.assertIn("firewall", str(d.get("error")))
        self.assertEqual(self.odoslane, [])
        self.assertEqual([z["actor"] for z in self._audit("comm_deny")], ["mcp"])

    def test_03_kluc_internemu_adresatovi_prejde_a_zapise_sa_ako_mcp(self):
        kod, d = self._req("POST", "/api/action", {"type": "forward", "id": self.rowid, "to_addr": VLASTNY}, kluc=self.kluc_zapis)
        self.assertTrue(d.get("ok"), d)
        self.assertEqual([o["to"] for o in self.odoslane], [VLASTNY])
        povolene = self._audit("comm_allow")
        self.assertEqual([(z["actor"], "INTERNE" in (z["detail"] or "")) for z in povolene], [("mcp", True)], povolene)
        self.assertEqual(self._audit("comm_human"), [])
        akteri = {z["actor"] for z in self._audit()}
        self.assertNotIn("ui", akteri, "v denníku nesmie byť pri prístupe kľúčom aktér „ui“")

    def test_04_kluc_len_na_citanie_ostava_403(self):
        kod, d = self._req("POST", "/api/action", {"type": "forward", "id": self.rowid, "to_addr": VLASTNY}, kluc=self.kluc_citanie)
        self.assertEqual(kod, 403)
        self.assertEqual(self.odoslane, [])

    # ── prihlásený človek: bez zmeny ──
    def test_05_clovek_v_prehliadaci_bez_zmeny(self):
        kod, d = self._req("POST", "/api/action", {"type": "forward", "id": self.rowid, "to_addr": CUDZI}, sid=self.sid)
        self.assertTrue(d.get("ok"), d)
        kod, d = self._req("POST", "/api/action", {"type": "send_reply", "id": self.rowid, "body": "odpoveď človeka"}, sid=self.sid)
        self.assertTrue(d.get("ok"), d)
        self.assertEqual([o["to"] for o in self.odoslane], [CUDZI, "niekto@cudzia-domena.test"])
        self.assertEqual(self._audit("comm_deny"), [])
        self.assertEqual([z["actor"] for z in self._audit("comm_human")], ["ui", "ui"])
        self.assertEqual({z["actor"] for z in self._audit("odoslanie_priznak")}, {"ui"})

    # ── /api/draft_action ──
    def test_06_kluc_odoslanie_konceptu_cudziemu_zastavi_poistka(self):
        did = self._koncept()
        kod, d = self._req("POST", "/api/draft_action", {"id": did, "action": "send"}, kluc=self.kluc_zapis)
        self.assertFalse(d.get("ok"), d)
        self.assertIn("firewall", str(d.get("error")))
        self.assertEqual(self.odoslane, [])
        self.assertEqual(self._stav_konceptu(did), "draft", "zamietnutý koncept ostáva neodoslaný")
        self.assertEqual([z["actor"] for z in self._audit("comm_deny")], ["mcp"])
        self.assertEqual(self._audit("comm_human"), [])

    def test_07_kluc_odoslanie_konceptu_internemu_prejde_ako_mcp(self):
        did = self._koncept(to_addr=VLASTNY)
        kod, d = self._req("POST", "/api/draft_action", {"id": did, "action": "send"}, kluc=self.kluc_zapis)
        self.assertTrue(d.get("ok"), d)
        self.assertEqual([o["to"] for o in self.odoslane], [VLASTNY])
        self.assertEqual(self._stav_konceptu(did), "sent")
        self.assertEqual(self._audit("comm_human"), [])
        self.assertEqual({z["actor"] for z in self._audit("odoslanie_priznak")}, {"mcp"})

    def test_08_kluc_hromadne_odoslanie_konceptov_nejde(self):
        did = self._koncept()
        kod, d = self._req("POST", "/api/draft_action", {"action": "bulk_send", "ids": [did]}, kluc=self.kluc_zapis)
        self.assertEqual(kod, 403, d)
        self.assertEqual(self.odoslane, [])
        self.assertEqual(self._stav_konceptu(did), "draft")

    def test_09_clovek_odoslanie_konceptu_bez_zmeny(self):
        did = self._koncept()
        kod, d = self._req("POST", "/api/draft_action", {"id": did, "action": "send"}, sid=self.sid)
        self.assertTrue(d.get("ok"), d)
        self.assertEqual([o["to"] for o in self.odoslane], ["niekto@cudzia-domena.test"])
        self.assertEqual(self._stav_konceptu(did), "sent")
        self.assertEqual([z["actor"] for z in self._audit("comm_human")], ["ui"])
        self.assertEqual(self._audit("comm_deny"), [])
        did2 = self._koncept()
        kod, d = self._req("POST", "/api/draft_action", {"action": "bulk_send", "ids": [did2]}, sid=self.sid)
        self.assertEqual(kod, 200, d)
        self.assertEqual(self._stav_konceptu(did2), "sent")

    # ── PUT ──
    def test_10_put_kluc_bez_zapisu_403(self):
        for cesta in ("/api/draft/upload?id=nic&filename=a.txt", "/api/dokumenty/upload?id=nic&filename=a.txt", "/api/msg/upload?thread_id=1&filename=a.txt",
                      "/msgw/api/upload?thread_id=1&filename=a.txt", "/api/nieco-ine"):
            for kluc in (self.kluc_citanie, self.kluc_most):
                kod, d = self._req("PUT", cesta, kluc=kluc, surove=b"obsah")
                self.assertEqual(kod, 403, (cesta, d))

    def test_11_put_kluc_so_zapisom_prejde_ku_kontrole_cesty(self):
        kod, d = self._req("PUT", "/api/draft/upload?id=nic&filename=a.txt", kluc=self.kluc_zapis, surove=b"obsah")
        self.assertNotEqual(kod, 403, d)
        self.assertEqual(d.get("ok"), False)          # návrh neexistuje – požiadavka prešla kontrolou rozsahu až k zápisovej funkcii

    def test_12_put_most_telegramu_ostava_funkcny(self):
        """Kľúč s rozsahom read,telegram (jediný kľúč ostrej prevádzky): /api/tg/media prejde kontrolou rozsahu."""
        from src.modules import media_gemini
        ulozene = []
        with mock.patch.object(media_gemini, "save", lambda *a, **kw: ulozene.append(a) or types.SimpleNamespace(name="1.bin")), \
                mock.patch.object(media_gemini, "cleanup", lambda *a, **kw: None), \
                mock.patch.object(media_gemini, "transcribe", lambda *a, **kw: "prepis"):          # nič sa neukladá ani neposiela von
            kod, d = self._req("PUT", "/api/tg/media?chat_id=1&message_id=1&kind=file", kluc=self.kluc_most, surove=b"")
            self.assertEqual(kod, 413, d)             # prázdne telo odmietne až obsluha cesty (súbor chýba), nie kontrola rozsahu
            kod, d = self._req("PUT", "/api/tg/media?chat_id=1&message_id=1&kind=file", kluc=self.kluc_most, surove=b"x")
            self.assertEqual((kod, d.get("text"), len(ulozene)), (200, "prepis", 1), d)
            kod, d = self._req("PUT", "/api/tg/media?chat_id=1&message_id=1&kind=file", kluc=self.kluc_citanie, surove=b"x")
            self.assertEqual(kod, 403, d)             # rozsah len na čítanie médiá mosta nahrávať nesmie
            self.assertEqual(len(ulozene), 1)

    def test_13_put_clovek_v_prehliadaci_bez_zmeny(self):
        kod, d = self._req("PUT", "/api/draft/upload?id=nic&filename=a.txt", sid=self.sid, surove=b"obsah")
        self.assertNotEqual(kod, 403, d)

    def test_14_most_telegramu_post_akcie_bez_zmeny(self):
        """Dnešné použitie kľúča mosta: POST /api/chat/action s akciou tg_* neskončí na kontrole rozsahu."""
        kod, d = self._req("POST", "/api/chat/action", {"name": "tg_outbox_pull", "args": {}}, kluc=self.kluc_most)
        self.assertNotEqual(kod, 403, d)
        kod, d = self._req("POST", "/api/chat/action", {"name": "tg_record_sent", "args": {}}, kluc=self.kluc_most)
        self.assertNotEqual(kod, 403, d)              # chýbajúce argumenty = 400 z kontroly schémy, nie zákaz rozsahu
        kod, d = self._req("POST", "/api/action", {"type": "forward", "id": self.rowid, "to_addr": VLASTNY}, kluc=self.kluc_most)
        self.assertEqual(kod, 403, d)
        self.assertEqual(self.odoslane, [])


if __name__ == "__main__":
    unittest.main()
