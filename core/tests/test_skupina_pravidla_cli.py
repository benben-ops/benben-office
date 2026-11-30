"""Komunikácia v2 – krok 10b (16. 11. 2026, plans/plan-komunikacia-v2-krok10b-2026-11-16.md): príkazový riadok scripts/skupina_pravidla.py
pre bota EXAMPLE-ORG. Nastavenia bota sú UKÁŽKOVÉ súbory z tests/test_kanaly.py (fiktívne čísla chatov); skutočný projekt bota ani živá DB sa nečítajú.
Overuje: tvar výstupu (skupina / osoba / správca), žiadne mená ani texty, DB otvorená len na čítanie (nič sa nezapíše), chyba = kód 2."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from tests.test_kanaly import BOT_DIR, G_HOLA, G_KVIZ, _ukazka   # noqa: E402
from src.store import db   # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.modules import kanaly, komunikacia as km, komunikacia_migracia as mig, skupiny   # noqa: E402

U = 1
TG_SPRAVCA, TG_ZIAK, TG_CUDZI = "7000001", "7000031", "7000099"
SKRIPT = os.path.join(helpers.BASE_DIR, "scripts", "skupina_pravidla.py")
KLUCE = {"typ", "povolene", "odpovede", "limit_den", "limit_hod", "prilohy", "media_odoslanie", "media_prijem"}
TYPY = {"obrazok", "dokument", "video", "zvuk", "ostatne"}


class TSkupinaPravidlaCli(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db("skupina_cli")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@example.test', name='Správca' WHERE id=1")
        c.commit()
        mig.run(c, U); c.commit()
        self.ziak = km.nova_osoba(c, "Žiak Tajný", "neregistrovany", "neregistrovany", charakter="ziak-9")
        km.pridaj_kanal(c, self.ziak, "tg", TG_ZIAK)
        _ukazka()
        db.set_settings(c, {kanaly.ROOT_KEY: BOT_DIR, "notify.telegram_chat_id": TG_SPRAVCA}, U); c.commit()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(BOT_DIR, ignore_errors=True)

    def _act(self, name, args):
        r = v6.run_action(self.conn, U, name, args, actor="chat")
        self.conn.commit()
        self.assertTrue(r.get("ok"), r)
        helpers.potvrd_ako_clovek(U, r["proposal"]["token"], actor="chat")
        self.conn.commit()

    def _cli(self, *args):
        """skupina_pravidla.main v tomto procese → (kód, JSON, surový výstup)."""
        spec = importlib.util.spec_from_file_location("skupina_pravidla_test", SKRIPT)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        cwd = os.getcwd()
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                kod = mod.main(list(args))
        finally:
            os.chdir(cwd)
        riadky = out.getvalue().strip().splitlines()
        self.assertEqual(len(riadky), 1)
        return kod, json.loads(riadky[0]), riadky[0]

    def _odtlacok(self):
        with open(self.db_path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def test_01_predvolena_skupina_tvar(self):
        kod, j, _ = self._cli("--bot", "bat_bot", "--chat", G_HOLA, "--user", TG_CUDZI)
        self.assertEqual(kod, 0)
        self.assertEqual(set(j), KLUCE)
        self.assertEqual((j["typ"], j["povolene"], j["odpovede"], j["limit_den"], j["limit_hod"], j["media_odoslanie"], j["media_prijem"]),
                         ("skupina", 1, 1, None, None, 0, 1))                                    # predvolené: bez limitov, posielanie príloh vypnuté
        self.assertEqual((set(j["prilohy"]), set(j["prilohy"]["von"]), set(j["prilohy"]["dnu"])), ({"von", "dnu"}, TYPY, TYPY))
        self.assertEqual(j["prilohy"]["von"]["video"], {"povolene": 0, "max_mb": 20})
        self.assertEqual(j["prilohy"]["dnu"]["video"]["povolene"], 1)
        kod, bez_usera, _ = self._cli("--bot", "bat_bot", "--chat", G_HOLA)                       # nástroj bez odosielateľa
        self.assertEqual((kod, bez_usera), (0, j))

    def test_02_nastavena_skupina_a_sukromny_chat(self):
        self._act("skupina_set", {"chat_id": G_KVIZ, "limit_hod": 5, "limit_den": 40, "media_odoslanie": True, "sukromne": True,
                                  "profil": "ziak-9", "ciel": "Tajný cieľ rozhovoru"})
        self._act("skupina_priloha_set", {"chat_id": G_KVIZ, "typ": "video", "smer": "von", "povolene": True, "max_mb": 50})
        self._act("skupina_priloha_set", {"chat_id": G_KVIZ, "typ": "zvuk", "smer": "dnu", "povolene": False})
        self._act("skupina_clen_add", {"chat_id": G_KVIZ, "osoba_id": self.ziak})
        kod, j, raw = self._cli("--bot", "bat_bot", "--chat", G_KVIZ, "--user", TG_CUDZI)
        self.assertEqual((kod, j["typ"], j["limit_hod"], j["limit_den"], j["media_odoslanie"]), (0, "skupina", 5, 40, 1))
        self.assertEqual(j["prilohy"]["von"]["video"], {"povolene": 1, "max_mb": 50})
        self.assertEqual(j["prilohy"]["dnu"]["zvuk"]["povolene"], 0)
        for tajne in ("Žiak", "Tajný", "ziak-9", "Školenie", "cieľ", "profil", "nazov", "osoba_id", "text"):   # žiadne mená, profily ani texty
            self.assertNotIn(tajne, raw)
        kod, s, raw = self._cli("--bot", "bat_bot", "--chat", TG_ZIAK, "--user", TG_ZIAK)          # súkromný chat člena → pravidlá skupiny
        self.assertEqual((kod, s), (0, j)); self.assertNotIn("Žiak", raw)
        self._act("skupina_set", {"chat_id": G_KVIZ, "povolene": False})
        kod, j, _ = self._cli("--bot", "bat_bot", "--chat", G_KVIZ, "--user", TG_CUDZI)
        self.assertEqual((kod, j["povolene"], j["odpovede"]), (0, 0, 0))                           # vypnutá skupina = ani odpovede

    def test_03_osoba_a_spravca(self):
        nic = {k: None for k in KLUCE - {"typ"}}
        kod, j, _ = self._cli("--bot", "bat_bot", "--chat", TG_CUDZI, "--user", TG_CUDZI)          # súkromný chat nečlena
        self.assertEqual((kod, j), (0, {"typ": "osoba", **nic}))
        kod, j, _ = self._cli("--bot", "bat_bot", "--chat", TG_ZIAK, "--user", TG_ZIAK)            # člen žiadnej skupiny so súkromnými chatmi
        self.assertEqual((kod, j), (0, {"typ": "osoba", **nic}))
        kod, j, _ = self._cli("--bot", "bat_bot", "--chat", G_KVIZ, "--user", TG_SPRAVCA)          # správca aj v skupine
        self.assertEqual((kod, j), (0, {"typ": "spravca", **nic}))

    def test_04_len_citanie(self):
        self.conn.commit()
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        pred, audit = self._odtlacok(), self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        pripojenia, povodne = [], sqlite3.connect

        def connect(*a, **kw):
            pripojenia.append((a, kw))
            return povodne(*a, **kw)
        with mock.patch.object(sqlite3, "connect", side_effect=connect):
            kod, _, _ = self._cli("--bot", "bat_bot", "--chat", G_KVIZ, "--user", TG_ZIAK)
        self.assertEqual(kod, 0)
        self.assertEqual(len(pripojenia), 1)                                                      # jediné spojenie, len na čítanie
        self.assertTrue(pripojenia[0][0][0].startswith("file:") and pripojenia[0][0][0].endswith("?mode=ro"))
        self.assertTrue(pripojenia[0][1].get("uri"))
        self.assertEqual(self._odtlacok(), pred)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], audit)
        with open(SKRIPT, encoding="utf-8") as f:
            src = f.read()
        for zakazane in ("get_conn", "init_db", "INSERT", "UPDATE", "DELETE", "commit(", "audit."):
            self.assertNotIn(zakazane, src)
        with mock.patch.object(skupiny, "pravidla_skupiny", side_effect=lambda conn, *a, **kw: conn.execute("DELETE FROM audit_log")):
            kod, j, _ = self._cli("--bot", "bat_bot", "--chat", G_KVIZ, "--user", TG_CUDZI)        # pokus o zápis cez spojenie skriptu zlyhá
        self.assertEqual((kod, j), (2, {"chyba": "kontrola zlyhala (OperationalError)"}))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], audit)

    def test_05_chyby_kod_2(self):
        kod, j, _ = self._cli("--bot", "bat_bot")                                                  # chýba --chat
        self.assertEqual((kod, j), (2, {"chyba": "chybné parametre"}))
        with mock.patch.object(skupiny, "kontext", side_effect=RuntimeError("bum")):
            kod, j, _ = self._cli("--bot", "bat_bot", "--chat", G_KVIZ)
        self.assertEqual((kod, j), (2, {"chyba": "kontrola zlyhala (RuntimeError)"}))
        db.set_settings(self.conn, {kanaly.ROOT_KEY: os.path.join(helpers.TMP_DIR, "nie_je")}, U); self.conn.commit()
        kod, j, _ = self._cli("--bot", "bat_bot", "--chat", G_KVIZ)                                # nastavenia bota nedostupné → chyba, nie „osoba“
        self.assertEqual((kod, j), (2, {"chyba": "kontrola zlyhala (RuntimeError)"}))
        nie_je = os.path.join(helpers.TMP_DIR, "skupina_cli_nie_je.db")                            # skutočný proces: DB neexistuje a nezaloží sa
        if os.path.exists(nie_je):
            os.remove(nie_je)
        r = subprocess.run([sys.executable, SKRIPT, "--bot", "bat_bot", "--chat", G_KVIZ], capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, V6_DB_PATH=nie_je, OFFICE_AI_NOTIFY="0"))
        self.assertEqual((r.returncode, json.loads(r.stdout.strip().splitlines()[-1])), (2, {"chyba": "kontrola zlyhala (FileNotFoundError)"}))
        self.assertFalse(os.path.exists(nie_je))


if __name__ == "__main__":
    unittest.main()
