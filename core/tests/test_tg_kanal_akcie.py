"""Komunikácia v2 – krok 7 (16. 11. 2026): kanál osobného bota vo v6 – AKCIE správcu (tg_kanal_set, tg_kanal_stav), karta bota,
odoslanie súboru po častiach a vlákna (štart s vypnutým kanálom, zapnutie bez reštartu). Telegram sa nevolá (tests/tg_kanal_pomoc.py)."""
import contextlib
import io
import json
import os
import time
from unittest import mock

from tests import helpers
from tests.tg_kanal_pomoc import BC, BOT, CID, TMP, TOKEN, U, VLASTNIK, Zaklad
from src.store import db
from src.modules import kanaly, messages_tg, spravca, tg_kanal, tg_kanal_api
from src.ai import orchestrator as orch, orchestrator_v6 as v6


class TTgKanalAkcie(Zaklad):
    DB = "tgkanal_akcie"

    # ── akcie správcu ──
    def _akcia(self, args, actor="claude", uid=U):
        r = v6.run_action(self.conn, uid, "tg_kanal_set", args, actor=actor)
        if not r.get("ok"):
            return r
        return helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor)   # O6 (30. 11. 2026)

    def test_13_akcia_tg_kanal_set_a_stav(self):
        self.conn.execute("DELETE FROM settings WHERE key='tg_kanal.bot_username'"); self.conn.commit()
        self.assertIn("meno bota", self._akcia({"enabled": True})["error"])                      # bez mena bota sa nezapne
        self.assertIn("nie je čo zmeniť", self._akcia({})["error"])
        self.assertIn("neplatný tvar", self._akcia({"bot_username": "zlé meno!"})["error"])
        self.assertIn("~/.claude/channels", self._akcia({"token_file": os.path.expanduser("~/.claude/channels/telegram/.env")})["error"])
        os.rename(self.token_file, self.token_file + ".x")
        self.assertIn("neexistuje", self._akcia({"enabled": True, "bot_username": BOT})["error"])   # chýbajúci súbor = jasná chyba
        os.rename(self.token_file + ".x", self.token_file)
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (77, 'Bežný', 'b@firma.test', 'x', '', 'user')")
        self.conn.commit()
        self.assertEqual(self._akcia({"enabled": True, "bot_username": BOT}, uid=77).get("error"), "len admin")
        r = v6.run_action(self.conn, U, "tg_kanal_set", {"enabled": True, "bot_username": "@" + BOT}, actor="claude-auto")
        self.assertIn("overeným pôvodom", orch.confirm_action(U, r["proposal"]["token"], actor="claude-auto")["error"])   # O6 (30. 11. 2026): bez človeka sa nevykoná
        self.assertIn("AUTO", helpers.potvrd_ako_clovek(U, r["proposal"]["token"], actor="claude-auto")["error"])   # režim AUTO kanál nezapne
        self.assertFalse(tg_kanal.zapnuty(self.conn))
        with mock.patch("builtins.open", side_effect=AssertionError("akcia súbor tokenu nečíta")), mock.patch.object(tg_kanal, "prebud") as prebud:
            c = self._akcia({"enabled": True, "bot_username": "@" + BOT, "bc": BC})
        self.assertTrue(c.get("ok"), c); prebud.assert_called_once()
        self.conn.commit()
        self.assertTrue(tg_kanal.zapnuty(self.conn)); self.assertEqual(db.get_setting(self.conn, "tg_kanal.bot_username", U), BOT)
        a = self.audit("tg_kanal_set")[-1]
        self.assertEqual(a["actor"], "claude"); self.assertIn("enabled=1", a["detail"]); self.assertIn("bc=…" + BC[-4:], a["detail"]); self.assertNotIn(BC, a["detail"])
        st = v6.run_action(self.conn, U, "tg_kanal_stav", {}, actor="claude")["result"]
        self.assertEqual((st["zapnuty"], st["bot_username"], st["vo_fronte"]), (True, BOT, 0))
        self.assertEqual(v6.run_action(self.conn, 77, "tg_kanal_stav", {}, actor="mcp")["result"], {"error": "len admin"})
        self.assertTrue(self._akcia({"enabled": False}).get("ok")); self.conn.commit()
        self.assertFalse(tg_kanal.zapnuty(self.conn))
        tg_kanal._token = TOKEN; tg_kanal._state["stav"] = "bezi"
        tg_kanal.cyklus(self.conn)                                                               # vypnutie: token z pamäte preč
        self.assertIsNone(tg_kanal._token); self.assertEqual(tg_kanal.status()["stav"], "vypnuty")
        self.bez_tokenu(json.dumps(st, ensure_ascii=False))

    def test_14_karta_bota_pri_zapnutom_kanali_a_spojenie(self):
        self.zapni()
        self.tg.updates = [{"update_id": 1, "business_connection": {"id": "bc_NOVEspojenie9876", "user": {"id": VLASTNIK}, "is_enabled": True, "can_reply": False}}]
        tg_kanal.cyklus(self.conn)
        self.assertEqual(db.get_setting(self.conn, "tg_kanal.bc", U), "bc_NOVEspojenie9876")
        self.assertEqual(tg_kanal.status()["spojenie"], "zapnuté, BEZ práva odpovedať")
        tg_kanal._thread = mock.Mock(is_alive=lambda: True)
        try:
            b = {x["id"]: x for x in kanaly.boty(self.conn)}["osobny"]
        finally:
            tg_kanal._thread = None
        self.assertEqual((b["kde"], b["stav"], b["udaje"]["meno_bota"], b["udaje"]["neznami"]), (f"tento počítač – služba {spravca.NAZOV}", "bezi", "@" + BOT, 0))

    def test_14b_stav_sluzby_pre_iny_proces(self):
        self.assertIsNone(tg_kanal.stav_sluzby(self.conn))
        st = v6.run_action(self.conn, U, "tg_kanal_stav", {}, actor="claude")["result"]
        self.assertEqual((st["prijem"]["stav"], st["odosielanie"]["bezi"], st["odosielanie"]["vo_fronte"]), ("neznamy", None, 0))   # služba ešte nič nezapísala (krok 12a: pole je vyplnené)
        self.assertTrue(tg_kanal._zapis_stav(self.conn, 1000.0)); self.assertFalse(tg_kanal._zapis_stav(self.conn, 5000.0))   # vypnutý: len pri zmene
        self.zapni(); tg_kanal.cyklus(self.conn)
        self.assertTrue(tg_kanal._zapis_stav(self.conn, 6000.0)); self.assertFalse(tg_kanal._zapis_stav(self.conn, 6030.0))
        self.assertTrue(tg_kanal._zapis_stav(self.conn, 6061.0))                                 # beží: raz za minútu
        d = tg_kanal.stav_sluzby(self.conn, 6100.0)
        self.assertEqual((d["stav"], d["bot"], d["zije"]), ("bezi", "@" + BOT, True))
        self.assertFalse(tg_kanal.stav_sluzby(self.conn, 6061.0 + 181)["zije"])                  # služba dlho nezapísala = vlákno nežije
        self._reset()                                                                            # „iný proces": vlastné vlákno nebeží, stav vypnutý
        st = v6.run_action(self.conn, U, "tg_kanal_stav", {}, actor="claude")["result"]
        self.assertEqual((st["zapnuty"], st["prijem"]["stav"], st["prijem"]["bot"]), (True, "bezi", "@" + BOT))
        b = {x["id"]: x for x in kanaly.boty(self.conn)}["osobny"]
        self.assertEqual((b["stav"], b["udaje"]["meno_bota"]), ("nebezi", "@" + BOT))            # zápis je starý (čas 6061) → nežije
        self.bez_tokenu(json.dumps(st, ensure_ascii=False), db.get_setting(self.conn, "tg_kanal.stav", U))

    def test_14c_stav_odosielania_je_vyplneny(self):
        """Krok 12a (O1): tg_kanal_stav vracia skutočný stav vlákna odosielania – v procese služby aj v inom procese."""
        from src.modules import tg_kanal_von
        akcia = lambda: v6.run_action(self.conn, U, "tg_kanal_stav", {}, actor="claude")["result"]["odosielanie"]   # noqa: E731
        self.assertIn("ešte nezapísala", akcia()["dovod"])
        self.zapni(); tg_kanal.cyklus(self.conn)
        tg_kanal_von._state.update(odoslane=3, posledne_odoslanie="2026-11-16T10:00:00+00:00")
        zive = mock.Mock(is_alive=lambda: True)
        tg_kanal._thread = tg_kanal_von._thread = zive                                           # „proces služby": obe vlákna bežia
        try:
            o = akcia()
            self.assertEqual((o["bezi"], o["dovod"], o["vo_fronte"], o["odoslane"], o["posledne_odoslanie"]), (True, None, 0, 3, "2026-11-16T10:00:00+00:00"))
            self.assertTrue(tg_kanal._zapis_stav(self.conn))                                     # služba zapíše stav aj s odosielaním
            tg_kanal_von._thread = None
            o = akcia()
            self.assertEqual((o["bezi"], o["dovod"]), (False, "vlákno odosielania nebeží"))
        finally:
            tg_kanal._thread = tg_kanal_von._thread = None
        o = akcia()                                                                              # „iný proces": zo zápisu služby (čerstvý)
        self.assertEqual((o["bezi"], o["odoslane"], o["posledne_odoslanie"]), (True, 3, "2026-11-16T10:00:00+00:00"))
        self.conn.execute("INSERT INTO tg_outbox(user_id, case_id, chat_id, text, created_at) VALUES (?,?,?,?,?)", (U, CID, 424242, "čaká", "2026-11-16T10:00:00+00:00"))
        self.assertEqual(akcia()["vo_fronte"], 1)
        with mock.patch.object(time, "time", return_value=time.time() + 600):                    # zápis služby je starý → nebeží
            o = akcia()
        self.assertEqual((o["bezi"], o["dovod"]), (False, "služba stav dlhšie nezapísala"))
        self.assertNotIn("odosielanie", v6.run_action(self.conn, U, "tg_kanal_stav", {}, actor="claude")["result"]["prijem"])
        self.bez_tokenu(json.dumps(o, ensure_ascii=False), db.get_setting(self.conn, "tg_kanal.stav", U))

    def test_15_subor_po_castiach_ma_spravnu_dlzku(self):
        p = os.path.join(TMP, "velky.bin")
        with open(p, "wb") as f:
            f.write(os.urandom(3 * tg_kanal_api.KUS + 17))
        r = tg_kanal_api.posli_subor(TOKEN, "sendDocument", "document", p, {"chat_id": 5, "caption": "popis ľščť", "nic": None}, nazov='zl"y\nnazov.bin')
        self.assertEqual(r["message_id"], 7001)
        m, par = self.tg.calls[-1]
        self.assertEqual(m, "sendDocument"); self.assertEqual(len(par["_telo"]), par["_dlzka"])
        with open(p, "rb") as f:
            self.assertIn(f.read(), par["_telo"])
        self.assertIn('filename="zl_y_nazov.bin"'.encode(), par["_telo"]); self.assertNotIn(b'name="nic"', par["_telo"])

    # ── vlákna: štart s vypnutým kanálom, zapnutie bez reštartu ──
    def test_16_vlakna_start_vypnute_potom_zapnutie_bez_restartu(self):
        from src.modules import tg_kanal_von
        self.conn.commit()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(tg_kanal, "POLL_TIMEOUT", 0), mock.patch.object(tg_kanal_von, "CYKLUS_S", 0.05):
            try:
                t = tg_kanal.start_from_settings()
                time.sleep(0.4)
                self.assertTrue(t.is_alive()); self.assertTrue(tg_kanal_von.status()["vlakno"])
                self.assertEqual(self.tg.calls, []); self.assertEqual(tg_kanal.status()["stav"], "vypnuty")   # vypnutý: žiadne volanie Telegramu
                self.assertIn("vypnutý: tg_kanal.enabled ≠ 1", out.getvalue())
                oid = messages_tg.send(self.conn, U, CID, "čaká vo fronte", actor="ui")["outbox_id"]; self.conn.commit()
                time.sleep(0.3)
                self.assertEqual(self.tg.calls, [])                                                         # ani fronta sa pri vypnutom kanáli nedoručuje
                self.zapni(); tg_kanal.prebud()                                                             # to isté robí akcia tg_kanal_set
                for _ in range(100):
                    if self.conn.execute("SELECT sent_at FROM tg_outbox WHERE id=?", (oid,)).fetchone()[0]:
                        break
                    time.sleep(0.05)
                self.assertEqual(tg_kanal.status()["stav"], "bezi")
                self.assertTrue(self.conn.execute("SELECT sent_at FROM tg_outbox WHERE id=?", (oid,)).fetchone()[0])   # čakajúca položka odišla
                self.assertIn("sendMessage", self.tg.metody())
            finally:
                tg_kanal.stop(); tg_kanal_von.stop()
                tg_kanal._thread.join(3); tg_kanal_von._thread.join(3)
        self.assertFalse(tg_kanal._thread.is_alive()); self.assertFalse(tg_kanal_von._thread.is_alive())
        self.bez_tokenu(out.getvalue())
