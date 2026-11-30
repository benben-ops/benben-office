"""Správy › Telegram: dve cesty odoslania (18. 11. 2026, plans/plan-telegram-vyber-cesty-odoslania-v2-2026-11-18.md) – stav ciest (zámok
24 h), okamžité „nedoručené" pri trvalom odmietnutí, zrušenie čakajúcej položky, oznam robota centrály s pätičkou. Telegram sa nevolá
(tests/tg_kanal_pomoc.py – FakeTelegram)."""
import datetime
import json
import os
from unittest import mock

from tests.tg_kanal_pomoc import BC, CHAT, CID, TMP, TOKEN, U, Zaklad
from src.store import db
from src.modules import messages, messages_mail, messages_tg, spravca, tg_cesty, tg_kanal, tg_kanal_von

UTC = datetime.timezone.utc


class TTgCesty(Zaklad):
    DB = "tgcesty"

    def setUp(self):
        super().setUp()
        with open(os.path.join(TMP, "centrala.env"), "w", encoding="utf-8") as f:     # robot centrály: vymyslený token (ten istý, aby prešla kontrola FakeTelegram)
            f.write(f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
        self.zapni(); self.conn.commit()
        tg_kanal._token = TOKEN

    def prijata(self, pred_h=0, mid=1):
        ts = (datetime.datetime.now(UTC) - datetime.timedelta(hours=pred_h)).isoformat()
        messages_tg.record_in(self.conn, U, CHAT, mid, "ahoj", ts=ts, sender_name="Damius"); self.conn.commit()

    def posli(self, text="správa"):
        r = messages_tg.send(self.conn, U, CID, text, actor="ui"); self.conn.commit()
        return r

    def telo(self, msg_id):
        r = self.conn.execute("SELECT * FROM msg_messages WHERE id=?", (msg_id,)).fetchone()
        return r["body"], tg_cesty.meta_pre_ui(r)

    def test_01_zamok_24_hodin(self):
        self.assertEqual(tg_cesty.stav(self.conn, U, CID)["rozhovor"]["stav"], "zamknute")          # kontakt ešte nepísal
        self.prijata(pred_h=25, mid=1)
        s = tg_cesty.stav(self.conn, U, CID)
        self.assertEqual((s["rozhovor"]["stav"], s["rozhovor"]["dovod"]), ("zamknute", tg_cesty.DOVOD_OKNO))
        self.prijata(pred_h=1, mid=2)
        s = tg_cesty.stav(self.conn, U, CID)
        self.assertEqual(s["rozhovor"]["stav"], "otvorene"); self.assertTrue(s["rozhovor"]["do"])
        self.assertEqual((s["chat_id"], s["oznam"]["stav"], s["cakajuce"]), (CHAT, "neoverene", []))
        db.set_settings(self.conn, {"tg_kanal.bc": ""}, U)
        self.conn.execute("DELETE FROM settings WHERE key='tg_kanal.bc'")
        self.assertEqual(tg_cesty.stav(self.conn, U, CID)["rozhovor"]["stav"], "bez_spojenia")
        self.assertIsNone(tg_cesty.stav(self.conn, U, "nikto@firma.test"))                           # prípad bez Telegram kontaktu

    def test_02_trvale_odmietnutie_je_hned_nedorucene(self):
        self.prijata(pred_h=1)
        r = self.posli("objednávka")
        self.assertEqual(self.telo(r["msg_id"])[1], {"cesta": "rozhovor", "tg_stav": "caka", "outbox_id": r["outbox_id"]})
        self.assertEqual([c["outbox_id"] for c in tg_cesty.stav(self.conn, U, CID)["cakajuce"]], [r["outbox_id"]])
        self.tg.chyba_send = "Bad Request: BUSINESS_PEER_USAGE_MISSING"
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 0)
        p = dict(self.conn.execute("SELECT * FROM tg_outbox WHERE id=?", (r["outbox_id"],)).fetchone())
        self.assertTrue(p["sent_at"]); self.assertIsNone(p["message_id"]); self.assertTrue(p["error"].startswith("NEDORUČENÉ: "))
        body, meta = self.telo(r["msg_id"])
        self.assertIn("⚠️ nedoručené – " + tg_cesty.DOVOD_OKNO, body); self.assertNotIn("⏳", body); self.assertEqual(meta["tg_stav"], "nedorucene")
        n = len(self.tg.calls)
        tg_kanal_von.krok(self.conn, TOKEN); self.assertEqual(len(self.tg.calls), n)                 # už sa neskúša
        self.assertEqual(messages_tg.outbox_pull(self.conn, U)["items"], [])
        s = tg_cesty.stav(self.conn, U, CID)
        self.assertEqual((s["rozhovor"]["stav"], s["cakajuce"]), ("zamknute", []))                   # odmietnutie po poslednej prijatej správe = zámok
        self.assertEqual(len(self.audit("tg_outbox_nedorucene")), 1)
        self.prijata(pred_h=0, mid=2)                                                                # kontakt napísal → odomknuté
        self.assertEqual(tg_cesty.stav(self.conn, U, CID)["rozhovor"]["stav"], "otvorene")
        self.tg.chyba_send = "Bad Request: business connection not found"                            # dočasná chyba sa ďalej skúša
        r2 = self.posli("druhá")
        tg_kanal_von.krok(self.conn, TOKEN)
        self.assertIn("⏳", self.telo(r2["msg_id"])[0])
        self.assertEqual(tg_cesty.stav(self.conn, U, CID)["cakajuce"][0]["outbox_id"], r2["outbox_id"])

    def test_03_zrusenie_cakajucej_polozky(self):
        r = self.posli("zruš ma")
        with self.assertRaises(ValueError):
            tg_cesty.zrus(self.conn, U, "iny-pripad", r["outbox_id"])
        v = tg_cesty.zrus(self.conn, U, CID, r["outbox_id"]); self.conn.commit()
        self.assertEqual(v["stav"], "zrusene")
        body, meta = self.telo(r["msg_id"])
        self.assertIn("🚫 zrušené", body); self.assertNotIn("⏳", body); self.assertEqual(meta["tg_stav"], "zrusene")
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 0); self.assertEqual(self.tg.calls, [])  # zrušená položka neodíde
        with self.assertRaises(ValueError):
            tg_cesty.zrus(self.conn, U, CID, r["outbox_id"])
        self.assertEqual(len(self.audit("tg_outbox_zrusene")), 1)
        self.assertEqual(tg_cesty.stav(self.conn, U, CID)["rozhovor"]["stav"], "zamknute")           # zrušenie nie je odmietnutie Telegramom

    def test_04_oznam_robota_centraly(self):
        pat = tg_cesty.paticka(self.conn)
        self.assertIn(spravca.DAT, pat); self.assertNotIn("{", pat)
        with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"}):
            with self.assertRaises(ValueError):
                tg_cesty.oznam(self.conn, U, CID, "skúška")
        self.assertEqual(self.tg.calls, [])                                                          # skúšobná inštancia nič neposiela
        with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "1"}):
            r = tg_cesty.oznam(self.conn, U, CID, "Zajtra je zatvorené."); self.conn.commit()
            metoda, p = self.tg.calls[-1]
            self.assertEqual((metoda, p["chat_id"], p["text"]), ("sendMessage", str(CHAT), "Zajtra je zatvorené.\n\n" + pat))
            self.assertNotIn("business_connection_id", p)                                            # píše robot centrály, nie robot v profile
            body, meta = self.telo(r["msg_id"])
            self.assertIn("📣 oznam robota", body); self.assertIn(pat, body); self.assertEqual((meta["cesta"], meta["tg_stav"]), ("oznam", None))
            self.assertEqual(tg_cesty.stav(self.conn, U, CID)["oznam"]["stav"], "funguje")
            self.assertEqual(messages_tg.outbox_pull(self.conn, U)["items"], [])                     # oznam nejde cez frontu
            with self.assertRaises(ValueError):
                tg_cesty.oznam(self.conn, U, CID, "   ")
            self.tg.chyba_send = "Forbidden: bot was blocked by the user"
            n = len(self.spravy("out"))
            with self.assertRaises(ValueError) as e:
                tg_cesty.oznam(self.conn, U, CID, "druhý oznam")
            self.assertIn("kontakt robota zablokoval", str(e.exception)); self.assertEqual(len(self.spravy("out")), n)
            s = tg_cesty.stav(self.conn, U, CID)["oznam"]
            self.assertEqual((s["stav"], s["dovod"]), ("neda_sa", "kontakt robota zablokoval"))
            self.assertEqual(s["rada"], tg_cesty.BEZ_VPLYVU)                                   # iný dôvod než nespustený robot: len veta, že bežných správ sa to netýka
            self.assertIn("stlačí Štart", tg_cesty.rada_oznamu(self.conn, U, tg_cesty.DOVOD_NESPUSTIL))
            self.assertEqual(tg_cesty.rada_oznamu(self.conn, U, ""), "")
            self.tg.chyba_send = None
            tg_cesty.oznam(self.conn, U, CID, "tretí oznam"); self.conn.commit()
            self.assertEqual(tg_cesty.stav(self.conn, U, CID)["oznam"]["stav"], "funguje")
            db.set_settings(self.conn, {tg_cesty.PATICKA_KEY: " "}, U)
            with mock.patch.dict(db.APP_DEFAULTS, {tg_cesty.PATICKA_KEY: ""}):
                with self.assertRaises(ValueError):                                                  # bez pätičky sa oznam neposiela
                    tg_cesty.oznam(self.conn, U, CID, "bez pätičky")
        self.assertEqual([a["ok"] for a in self.audit("tg_oznam")], [1, 0, 1])
        self.bez_tokenu(*[a["detail"] for a in self.audit("tg_oznam")])

    def test_05_vlakno_pre_obrazovku(self):
        self.prijata(pred_h=2)
        r = self.posli("do rozhovoru")
        tid = messages_mail.case_thread(self.conn, U, CID, "domain")
        if not messages.is_member(self.conn, U, tid):
            self.skipTest("správca nie je členom vlákna prípadu")
        t = messages.get_thread(self.conn, U, tid)
        self.assertEqual((t["tg_chat_id"], t["tg"]["rozhovor"]["stav"]), (CHAT, "otvorene"))
        m = {x["id"]: x for x in t["messages"]}
        self.assertEqual(m[r["msg_id"]]["meta"], {"cesta": "rozhovor", "tg_stav": "caka", "outbox_id": r["outbox_id"]})
        prijate = [x for x in t["messages"] if x["direction"] == "in"]
        self.assertEqual(prijate[0]["meta"], {})
        json.dumps(t, ensure_ascii=False)                                                            # odpoveď služby musí ísť zapísať ako JSON
