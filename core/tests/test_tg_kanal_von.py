"""Komunikácia v2 – krok 7 (16. 11. 2026): kanál osobného bota vo v6 – ODOSIELANIE z fronty tg_outbox, posledná kontrola poistky pri
doručení, rozhranie pre most bez zmeny, denný súhrn bez AI. Telegram sa nevolá (tests/tg_kanal_pomoc.py)."""
import base64
import datetime
import os
import time
import urllib.error
from unittest import mock

from tests.tg_kanal_pomoc import BC, CHAT, CID, TMP, TOKEN, U, Zaklad
from src.store import db
from src.modules import comm_firewall, komunikacia, messages_tg, prilohy_typy, tg_kanal, tg_kanal_prijem, tg_kanal_von, tg_suhrn
from src.ai import actions_tg_kanal

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
PDF = b"%PDF-1.4\n" + b"x" * 64
MP4 = b"\0\0\0\x18ftypmp42" + b"\0" * 64
OGG = b"OggS" + b"\0" * 64
MP3 = b"ID3" + b"\0" * 64
MEDIA = os.path.relpath(os.path.join(TMP, "media"), db.BASE_DIR)
CAKA = "\n\n⏳ čaká na doručenie mostom"


class TTgKanalVon(Zaklad):
    DB = "tgkanal_von"

    def setUp(self):
        super().setUp()
        self._dirs = messages_tg.MEDIA_DIRS
        messages_tg.MEDIA_DIRS = (MEDIA,)
        os.makedirs(os.path.join(TMP, "media"))
        for kluc in ("odoslanie", "media_odoslanie"):
            komunikacia.nastav_opravnenie(self.conn, U, self.osoba, "test", kluc, 1)
        for typ in ("video", "zvuk"):
            prilohy_typy.nastav(self.conn, U, self.osoba, typ, "von", 1, None, "test")
        self.conn.commit()

    def tearDown(self):
        messages_tg.MEDIA_DIRS = self._dirs
        super().tearDown()

    def subor(self, nazov, obsah):
        p = os.path.join(TMP, "media", nazov)
        with open(p, "wb") as f:
            f.write(obsah)
        return os.path.join(MEDIA, nazov)

    def posli(self, text, actor="claude-auto", media=None):
        r = messages_tg.send(self.conn, U, CID, text, actor=actor, media_path=media); self.conn.commit()
        return r["outbox_id"]

    def polozka(self, oid):
        return dict(self.conn.execute("SELECT * FROM tg_outbox WHERE id=?", (oid,)).fetchone())

    def odoslania(self):
        return [(m, p) for m, p in self.tg.calls if m.startswith("send")]

    # ── vypnutý kanál: všetko ako pred krokom 7 ──
    def test_01_vypnuty_kanal_fronta_pre_most_bez_zmeny(self):
        self.assertIsNone(tg_kanal.aktivny_token())                       # vlákno odosielania pri vypnutom kanáli nič nerobí
        for nazov, obsah, chyba in (("a.pdf", PDF, "povolené sú len png/jpg/webp"), ("b.mp4", MP4, "povolené sú len png/jpg/webp")):
            with self.assertRaises(ValueError) as cm:
                self.posli("dokument", media=self.subor(nazov, obsah))
            self.assertEqual(str(cm.exception), chyba)                    # pôvodná chyba, nič vo fronte
        o1 = self.posli("text"); o2 = self.posli("obrázok", media=self.subor("o.png", PNG))
        it = messages_tg.outbox_pull(self.conn, U)["items"]
        self.assertEqual([sorted(i) for i in it], [["case_id", "chat_id", "created_at", "error", "id", "text"],
                                                   ["case_id", "chat_id", "created_at", "error", "id", "media_b64", "media_name", "text"]])
        self.assertEqual([i["id"] for i in it], [o1, o2]); self.assertEqual(base64.b64decode(it[1]["media_b64"]), PNG)
        self.assertIsNone(self.polozka(o2)["media_path"])
        self.assertEqual(self.tg.calls, [])

    # ── odoslanie ──
    def _bezi(self, bc=True):
        self.zapni(bc=bc)
        tg_kanal._token = TOKEN; tg_kanal._state["stav"] = "bezi"
        self.assertEqual(tg_kanal.aktivny_token(), TOKEN)

    def test_02_text_a_obrazok_z_povodnej_fronty(self):
        o1 = self.posli("Ahoj Damius"); o2 = self.posli("pozri obrázok", media=self.subor("o.png", PNG))     # zaradené ešte pred zapnutím
        self._bezi()
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 2)
        (m1, p1), (m2, p2) = self.odoslania()
        self.assertEqual((m1, p1["chat_id"], p1["business_connection_id"], p1["text"]), ("sendMessage", str(CHAT), BC, "Ahoj Damius"))
        self.assertEqual(m2, "sendPhoto"); self.assertIn(PNG, p2["_telo"]); self.assertIn(BC.encode(), p2["_telo"]); self.assertIn("pozri obrázok".encode(), p2["_telo"])
        self.assertEqual(len(p2["_telo"]), p2["_dlzka"])
        a, b = self.polozka(o1), self.polozka(o2)
        self.assertTrue(a["sent_at"] and b["sent_at"]); self.assertEqual((a["message_id"], b["message_id"], a["error"]), (7001, 7002, None))
        von = self.spravy("out")
        self.assertEqual(len(von), 2); self.assertTrue(all(CAKA not in m["body"] for m in von))             # záznam bez „⏳"
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 0); self.assertEqual(len(self.odoslania()), 2)   # nič sa neposiela dvakrát
        self.assertEqual(self.audit("comm_deny"), [])

    def test_03_pat_typov_spravna_metoda(self):
        self._bezi()
        prilohy_typy.nastav(self.conn, U, self.osoba, "ostatne", "von", 1, None, "test"); self.conn.commit()
        ids = [self.posli("popis", media=self.subor(n, o)) for n, o in
               (("a.pdf", PDF), ("b.mp4", MP4), ("c.ogg", OGG), ("d.mp3", MP3), ("e.png", PNG), ("f.bin", b"\x01\x02neznamy"))]
        self.assertEqual([self.polozka(i)["media_typ"] for i in ids], ["dokument", "video", "zvuk", "zvuk", None, "ostatne"])   # malý obrázok ide pôvodnou cestou (base64) – vie ho aj most
        self.assertEqual(self.polozka(ids[0])["media_b64"], None)
        self.assertIn("📎 (príloha a.pdf)", self.spravy("out")[0]["body"])
        self.assertEqual([i["id"] for i in messages_tg.outbox_pull(self.conn, U)["items"]], [ids[4]])      # most dostane len obrázok s base64
        self.assertEqual(len(messages_tg.outbox_pull(self.conn, U, kanal=True)["items"]), 6)
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 6)
        self.assertEqual([m for m, _p in self.odoslania()], ["sendDocument", "sendVideo", "sendVoice", "sendAudio", "sendPhoto", "sendDocument"])
        self.assertIn(b'name="video"; filename="b.mp4"', self.odoslania()[1][1]["_telo"])
        with mock.patch.object(tg_kanal_von, "FOTO_MAX", 10):                                               # veľký obrázok ide ako dokument
            self.posli("veľký", media=self.subor("g.png", PNG + b"\0" * 6 * 1024 * 1024))
            tg_kanal_von.krok(self.conn, TOKEN)
        self.assertEqual(self.odoslania()[-1][0], "sendDocument")

    def test_04_velkost_a_typ_podla_obsahu(self):
        self._bezi()
        with mock.patch.object(messages_tg, "SUBOR_MAX", 50):
            with self.assertRaises(ValueError) as cm:
                self.posli("nad limit", media=self.subor("v.mp4", MP4))
            self.assertIn("50 MB", str(cm.exception))
        with self.assertRaises(ValueError):
            self.posli("mimo priečinka", media="/etc/hostname")
        klam = self.subor("klam.png", MP4)                                   # video s príponou obrázka = typ ostatné
        opis = prilohy_typy.opis([{"path": os.path.join(db.BASE_DIR, klam)}])
        self.assertEqual(opis[0]["typ"], "ostatne")
        fw = comm_firewall.check(self.conn, "claude-auto", "tg", CHAT, case_id=CID, action="tg_send", attachments=opis)
        self.assertFalse(fw["allowed"]); self.assertIn("ostatné", fw["reason"])                              # poistka pri návrhu / vykonaní
        oid = self.posli("klam", media=klam)                                 # aj keby sa do fronty dostalo, zastaví ho kontrola pri doručení
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 0)
        self.assertIn("poistka pri doručení", self.polozka(oid)["error"]); self.assertEqual(self.odoslania(), [])
        o2 = self.posli("zväčšené po zaradení", media=self.subor("h.pdf", PDF))
        with mock.patch.object(messages_tg, "SUBOR_MAX", 50):                # súbor je pri doručení väčší než limit
            tg_kanal_von.krok(self.conn, TOKEN)
        self.assertIn("50 MB", self.polozka(o2)["error"]); self.assertEqual(self.odoslania(), [])

    def test_05_posledna_kontrola_poistky_pri_doruceni(self):
        self._bezi()
        ai = self.posli("od AI"); clovek = self.posli("od človeka", actor="ui")
        pdf = self.posli("s prílohou", media=self.subor("a.pdf", PDF))
        komunikacia.nastav_opravnenie(self.conn, U, self.osoba, "test", "odoslanie", 0); self.conn.commit()   # správca medzitým vypol odoslanie
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 1)
        self.assertEqual([p["text"] for _m, p in self.odoslania()], ["od človeka"])                           # človek prejde
        self.assertIn("vypnuté odoslanie", self.polozka(ai)["error"]); self.assertIsNone(self.polozka(ai)["sent_at"])
        d = self.audit("comm_deny")
        self.assertEqual(len(d), 2); self.assertTrue(all(x["detail"].startswith("stage=dorucenie ") and x["actor"] == "claude-auto" for x in d))
        self.assertEqual(self.audit("comm_allow"), [])                        # doručenie limity nepočíta (žiadny ďalší comm_allow)
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 0); self.assertEqual(len(self.audit("comm_deny")), 2)   # zamietnuté sa neskúša dookola
        komunikacia.nastav_opravnenie(self.conn, U, self.osoba, "test", "odoslanie", 1)
        komunikacia.nastav_opravnenie(self.conn, U, self.osoba, "test", "media_odoslanie", 0); self.conn.commit()
        self._reset(); self._bezi()
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 1)              # text od AI už prejde, príloha nie
        self.assertIn("posielanie príloh", self.polozka(pdf)["error"])
        ok, dovod = comm_firewall.over_dorucenie(self.conn, U, 999888, "claude-auto")                         # chat bez osoby
        self.assertEqual((ok, dovod), (False, "chat nepatrí osobe ani správcovi"))
        self.assertEqual(comm_firewall.over_dorucenie(self.conn, U, 999888, "ui"), (True, ""))
        self.assertEqual(comm_firewall.over_dorucenie(self.conn, U, 1, "system", [{"typ": "video", "size_bytes": 5}]), (True, ""))   # chat správcu
        comm_firewall.ticket_set(self.conn, U, "999888", "test", "claude")
        self.assertEqual(comm_firewall.over_dorucenie(self.conn, U, 999888, "claude-auto"), (True, ""))       # platný jednorazový lístok
        self.assertFalse(comm_firewall.over_dorucenie(self.conn, U, 999888, "claude-auto", [{"typ": "obrazok", "size_bytes": 5}])[0])
        with mock.patch.object(komunikacia, "osoba_by_kanal", side_effect=RuntimeError("x")):
            self.assertFalse(comm_firewall.over_dorucenie(self.conn, U, CHAT, "claude-auto")[0])              # chyba kontroly = nedoručiť

    def test_06_chyba_telegramu_ostane_v_polozke_a_skusi_sa_znova(self):
        self._bezi()
        oid = self.posli("skús znova")
        self.tg.chyba_send = "Bad Request: business connection not found"
        t0 = time.time()
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN, t0), 0)
        self.assertIn("business connection not found", self.polozka(oid)["error"]); self.assertEqual(len(self.audit("tg_outbox_error")), 1)
        tg_kanal_von.krok(self.conn, TOKEN, t0 + 30); self.assertEqual(len(self.odoslania()), 1)             # pred uplynutím 1 min sa neskúša
        tg_kanal_von.krok(self.conn, TOKEN, t0 + 61); self.assertEqual(len(self.odoslania()), 2)
        self.assertEqual(len(self.audit("tg_outbox_error")), 1)              # rovnaká chyba sa do auditu nezapisuje dookola
        self.tg.chyba_send = None
        self.tg.vynimka = urllib.error.URLError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")
        tg_kanal_von.krok(self.conn, TOKEN, t0 + 400)
        self.assertIn("***", self.polozka(oid)["error"])
        self.bez_tokenu(self.polozka(oid)["error"], tg_kanal_von.status(), actions_tg_kanal.stav(self.conn))
        self.tg.vynimka = None
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN, t0 + 5000), 1)
        p = self.polozka(oid)
        self.assertTrue(p["sent_at"]); self.assertIsNone(p["error"]); self.assertEqual(tg_kanal_von.status()["odoslane"], 1)

    def test_07_bez_spojenia_caka_a_stara_polozka_neodide(self):
        stara = self.posli("zabudnutá správa spred týždňa")
        self.conn.execute("UPDATE tg_outbox SET created_at=? WHERE id=?",
                          ((datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=25)).isoformat(), stara))
        self.conn.commit()
        self._bezi(bc=False)
        nova = self.posli("čaká na spojenie")
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 0)
        self.assertEqual(self.tg.calls, [])                                   # bez spojenia sa Telegram nevolá
        self.assertEqual(self.polozka(nova)["error"], tg_kanal_von.CAKA_SPOJENIE); self.assertEqual(self.polozka(stara)["error"], tg_kanal_von.STARA)
        tg_kanal_von.krok(self.conn, TOKEN); self.assertEqual(len(self.audit("tg_outbox_error")), 2)
        db.set_settings(self.conn, {"tg_kanal.bc": BC}, U)
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 1)
        self.assertEqual([p["text"] for _m, p in self.odoslania()], ["čaká na spojenie"])
        self.assertIsNone(self.polozka(stara)["sent_at"])                     # stará položka neodišla
        st = actions_tg_kanal.stav(self.conn)
        self.assertEqual((st["vo_fronte"], st["vo_fronte_s_chybou"], tg_kanal_von.status()["zamietnute"]), (1, 1, 1))

    def test_08_db_bez_stlpcov_kroku_7(self):
        self.conn.execute("ALTER TABLE tg_outbox DROP COLUMN media_path"); self.conn.execute("ALTER TABLE tg_outbox DROP COLUMN media_typ")
        self.conn.execute("DROP TABLE tg_neznami"); self.conn.commit()
        self._bezi()
        with self.assertRaises(ValueError):
            self.posli("pdf", media=self.subor("a.pdf", PDF))                 # bez stĺpcov platí pôvodné obmedzenie
        oid = self.posli("text")
        self.assertEqual(len(messages_tg.outbox_pull(self.conn, U)["items"]), 1)
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 1); self.assertTrue(self.polozka(oid)["sent_at"])
        m = {"message_id": 5, "chat": {"id": 31337, "type": "private"}, "from": {"id": 31337, "first_name": "X"}, "text": "t"}
        self.assertEqual(tg_kanal_prijem.sprava(self.conn, TOKEN, m), "nezname")
        self.assertEqual(tg_kanal_prijem.sprava(self.conn, TOKEN, dict(m, message_id=6)), "nezname")
        self.assertEqual(len(self.upozornenia), 1)                            # aj bez tabuľky len jedno upozornenie

    # ── denný súhrn bez AI ──
    def test_09_denny_suhrn(self):
        teraz = datetime.datetime.now().astimezone().replace(hour=19, minute=30)
        with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "1"}):
            self.assertFalse(tg_suhrn.tick(self.conn, teraz))                 # osoba nemá zapnutý denný súhrn → nič
            self.conn.execute("DELETE FROM settings WHERE key='tg_kanal.suhrn_den'")
            komunikacia.nastav_opravnenie(self.conn, U, self.osoba, "test", "digest", 1); self.conn.commit()
            messages_tg.record_in(self.conn, U, CHAT, 1, "TAJNY-TEXT-SPRAVY"); messages_tg.record_in(self.conn, U, CHAT, 2, "druhá")
            self.posli("odpoveď"); self.conn.commit()
            self.assertFalse(tg_suhrn.tick(self.conn, teraz.replace(hour=18, minute=59)))     # pred časom súhrnu
            self.assertTrue(tg_suhrn.tick(self.conn, teraz))
            self.assertIn("Damius: prijaté 2, odoslané 1", self.upozornenia[-1]); self.assertNotIn("TAJNY-TEXT", self.upozornenia[-1])
            n = len(self.upozornenia)
            self.assertFalse(tg_suhrn.tick(self.conn, teraz)); self.assertEqual(len(self.upozornenia), n)   # raz denne
            self.conn.execute("DELETE FROM settings WHERE key='tg_kanal.suhrn_den'"); self.conn.commit()
        with mock.patch.dict(os.environ, {"OFFICE_AI_NOTIFY": "0"}):
            self.assertFalse(tg_suhrn.tick(self.conn, teraz)); self.assertEqual(len(self.upozornenia), n)
