"""Komunikácia v2 – krok 7: spoločný základ testov kanála osobného bota (tests/test_tg_kanal.py, tests/test_tg_kanal_von.py).

Telegram sa NIKDY nevolá: jediné sieťové miesto modulu (tg_kanal_api._http) nahrádza FakeTelegram. Token je vymyslená hodnota
v dočasnom súbore (tests/_tmp). Upozornenia správcovi sa zbierajú (notify.send_telegram a tg_kanal_prijem.upozorni sú nahradené)."""
import json
import os
import shutil
import unittest
import urllib.parse
from pathlib import Path

from tests import helpers
from src.store import db
from src.modules import (case_context, komunikacia, media_gemini, messages_tg, notify, notify_matrix, roles, tg_kanal, tg_kanal_api,
                         tg_kanal_prijem, tg_kanal_von)

U = 1
CID = "damius"
CHAT = 424242
VLASTNIK = 777001
BOT = "osobny_test_bot"
TOKEN = "1234567890:" + "TajnyVymyslenyTokenPreTesty_0123456"       # vymyslená hodnota – nie je to skutočný token
BC = "bc_TESTspojenie1234"
TMP = os.path.join(helpers.TMP_DIR, "tgkanal")


class FakeTelegram:
    """Náhrada tg_kanal_api._http: (požiadavka, limit) → (stav, telo). Zaznamenáva volania; token v adrese kontroluje test masky."""

    def __init__(self):
        self.calls, self.updates, self.files = [], [], {}
        self.me, self.konflikt, self.chyba_send, self.vynimka, self.mid = BOT, False, None, None, 7000

    def metody(self):
        return [m for m, _p in self.calls]

    def __call__(self, req, timeout):
        url = req.full_url
        assert TOKEN in url, "volanie bez tokenu kanála"
        if self.vynimka:
            raise self.vynimka
        if "/file/bot" in url:
            self.calls.append(("stiahnutie", {}))
            return 200, self.files[url.rsplit("/", 1)[1]]
        metoda = url.rsplit("/", 1)[1]
        data = req.data
        if isinstance(data, bytes):
            p = {k: v[0] for k, v in urllib.parse.parse_qs(data.decode()).items()}
        else:
            telo = b"".join(data)
            p = {"_telo": telo, "_dlzka": int(req.get_header("Content-length"))}
        self.calls.append((metoda, p))
        ok = lambda r: (200, json.dumps({"ok": True, "result": r}).encode())   # noqa: E731
        if metoda == "getMe":
            return ok({"id": 999, "username": self.me})
        if metoda == "getBusinessConnection":
            return ok({"id": p.get("business_connection_id"), "user": {"id": VLASTNIK}, "is_enabled": True, "rights": {"can_reply": True}})
        if metoda == "getUpdates":
            if self.konflikt:
                return 409, json.dumps({"ok": False, "error_code": 409, "description": "Conflict: terminated by other getUpdates request"}).encode()
            ups, self.updates = self.updates, []
            return ok(ups)
        if metoda == "getFile":
            return ok({"file_id": p["file_id"], "file_size": len(self.files.get(p["file_id"], b"")), "file_path": p["file_id"]})
        if metoda.startswith("send"):
            if self.chyba_send:
                return 400, json.dumps({"ok": False, "error_code": 400, "description": self.chyba_send}).encode()
            self.mid += 1
            return ok({"message_id": self.mid})
        return 404, b"{}"


def sprava(update_id, mid, text=None, chat=CHAT, od=None, meno="Damius", **polia):
    """business_message od kontaktu (od = chat) alebo od niekoho iného (od=VLASTNIK = správca v chate)."""
    m = {"message_id": mid, "date": 1794000000 + mid, "business_connection_id": BC, "chat": {"id": chat, "type": "private"},
         "from": {"id": od or chat, "first_name": meno}, **polia}
    if text is not None:
        m["text"] = text
    return {"update_id": update_id, "business_message": m}


class Zaklad(unittest.TestCase):
    DB = "tgkanal"

    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db(self.DB)
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (U, "msg"))
        roles.assign(c, U, ["obchodnik", "admin"])
        notify_matrix.ensure_defaults(c, U, "obchodnik")
        shutil.rmtree(TMP, ignore_errors=True)
        os.makedirs(TMP, mode=0o700)
        self.token_file = os.path.join(TMP, "osobny-bot.token")
        with open(self.token_file, "w", encoding="utf-8") as f:
            f.write(TOKEN + "\n")
        os.chmod(self.token_file, 0o600)
        db.set_settings(c, {"notify.enabled": "1", "notify.telegram_chat_id": "1", "notify.telegram_token_file": os.path.join(TMP, "centrala.env"),
                            "tg_kanal.token_file": self.token_file, "tg_kanal.bot_username": BOT}, U)
        db.upsert_case(c, CID, {"kind": "domain", "title": "Damius – žiak", "watched": 1}, user_id=U)
        case_context.set_party(c, U, CID, "Damius", addresses=[f"tg:{CHAT}"], role="žiak", actor="test")
        profil = c.execute("SELECT id FROM charaktery ORDER BY id LIMIT 1").fetchone()[0]
        self.osoba = komunikacia.zaloz_osobu(c, U, "Damius", "tg", str(CHAT), profil, "test")["id"]
        c.commit()
        self.tg = FakeTelegram()
        self.upozornenia, self.udalosti = [], []
        self._orig = (tg_kanal_api._http, notify.send_telegram, tg_kanal_prijem.upozorni, media_gemini.INBOX_DIR, media_gemini.transcribe)
        tg_kanal_api._http = self.tg
        notify.send_telegram = lambda text, user_id=1, conn=None, chat_id=None, **kw: (self.udalosti.append(text) or True)
        tg_kanal_prijem.upozorni = lambda text: (self.upozornenia.append(text) or True)
        media_gemini.INBOX_DIR = Path(TMP) / "inbox"
        media_gemini.transcribe = lambda conn, kind, mime, data: f"PREPIS-{kind}"
        self._reset()

    def _reset(self):
        tg_kanal._token = tg_kanal._vlastnik_id = None
        tg_kanal._pauza_do = tg_kanal._konflikt_upozornenie = 0.0
        tg_kanal._pokusy.clear()
        tg_kanal._stoji, tg_kanal._zapisane = (None, 0.0), (None, 0.0)
        tg_kanal._state.update(stav="vypnuty", dovod=tg_kanal.VYPNUTY, bot=None, spojenie=None, posledny_prijem=None, konflikt_od=None,
                               posledna_chyba=None, prijate=0, vlastnik=0, nezname=0, duplikat=0, ine=0)
        tg_kanal_prijem._pamat.clear()
        tg_kanal_von._dalsi.clear(); tg_kanal_von._pokusy.clear()
        tg_kanal_von._state.update(odoslane=0, zamietnute=0, chyby=0, posledne_odoslanie=None, posledna_chyba=None)

    def tearDown(self):
        (tg_kanal_api._http, notify.send_telegram, tg_kanal_prijem.upozorni, media_gemini.INBOX_DIR, media_gemini.transcribe) = self._orig
        self._reset()
        self.conn.close()
        shutil.rmtree(TMP, ignore_errors=True)

    def zapni(self, bc=True):
        db.set_settings(self.conn, {"tg_kanal.enabled": "1", **({"tg_kanal.bc": BC} if bc else {})}, U)

    def spravy(self, smer=None):
        q = "SELECT body, direction, ext_ref, meta FROM msg_messages WHERE kind='telegram'" + (" AND direction=?" if smer else "") + " ORDER BY id"
        return [dict(r) for r in self.conn.execute(q, (smer,) if smer else ())]

    def audit(self, action):
        return [dict(r) for r in self.conn.execute("SELECT actor, target, detail, ok FROM audit_log WHERE action=? ORDER BY id", (action,))]

    def bez_tokenu(self, *texty):
        """Token (ani jeho tajná časť) nesmie byť v žiadnom z textov ani v audite a nastaveniach."""
        tajne = TOKEN.split(":", 1)[1]
        for t in texty:
            self.assertNotIn(tajne, str(t))
        for r in self.conn.execute("SELECT detail, target FROM audit_log"):
            self.assertNotIn(tajne, f"{r['detail']} {r['target']}")
        for r in self.conn.execute("SELECT value FROM settings"):
            self.assertNotIn(tajne, str(r["value"]))
