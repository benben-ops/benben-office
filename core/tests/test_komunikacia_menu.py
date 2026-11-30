"""Menu Komunikácia v1 (16. 11. 2026, plans/plan-menu-komunikacia-v1-2026-11-16.md): M1 čítacie API (len správca) + zápisové akcie osôb
(povolené polia, audit, režim AUTO nesmie, bežný používateľ nesmie), M3 prílohy vs. oprávnenie media_odoslanie (AI áno, človek nie,
interný adresát nie), M4 príloha z archívu ({"dok"}: aktívny doklad, cesta v koreni archívu, len správca), M5 INTERNE len schránky správcu.
Dočasná DB tests/_tmp/kmenu.db + dočasný archív tests/_tmp/kmenu_archiv; žiadna sieť (smtp_client.send_mail nahradený), žiadny claude.
PII: len example.test a fiktívne chat_id."""
import json
import os
import shutil
import sqlite3
import unittest

from tests import helpers
from src.store import db
from src.modules import actions, archiv_prilohy, case_auto, case_context, comm_firewall as fw, komunikacia as km, komunikacia_migracia as mig
from src.api import routes_comm
from src.ai import orchestrator as orch, orchestrator_v6 as v6

U, H, T = 1, 3, 5
HELKA, TESTU = "helka@example.test", "tester@example.test"
ADMIN_ACC, USER_ACC = "ja-schranka@example.test", "tester-schranka@example.test"
TG_ZIAK = 7000011
ARCH = os.path.join(helpers.TMP_DIR, "kmenu_archiv")


class _H:
    """Náhrada HTTP handlera pre routes_comm.handle_get."""
    def __init__(self, user, path):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype, code=200):
        self.sent = (code, json.loads(body))


def _archiv(dok_stav="aktivny"):
    shutil.rmtree(ARCH, ignore_errors=True)
    os.makedirs(os.path.join(ARCH, "data")); os.makedirs(os.path.join(ARCH, "archiv", "firma", "2026"))
    with open(os.path.join(ARCH, "archiv", "firma", "2026", "doklad.pdf"), "wb") as f:
        f.write(b"%PDF-1.4 test")
    with open(os.path.join(ARCH, "tajne.txt"), "w") as f:
        f.write("mimo archivu")
    a = sqlite3.connect(os.path.join(ARCH, "data", "archiv.db"))
    a.executescript("CREATE TABLE dokumenty (id TEXT PRIMARY KEY, stav TEXT, nazov TEXT);"
                    "CREATE TABLE dokumenty_subory (dok_id TEXT, poradie INTEGER, nazov TEXT, cesta TEXT, mime TEXT, velkost INTEGER);")
    a.execute("INSERT INTO dokumenty VALUES ('d1', ?, 'Doklad')", (dok_stav,))
    a.execute("INSERT INTO dokumenty VALUES ('d2', 'aktivny', 'Únik')")
    a.execute("INSERT INTO dokumenty_subory VALUES ('d1', 1, 'doklad.pdf', 'firma/2026/doklad.pdf', 'application/pdf', 13)")
    a.execute("INSERT INTO dokumenty_subory VALUES ('d2', 1, 'tajne.txt', '../tajne.txt', 'text/plain', 12)")
    a.commit(); a.close()


class TKomunikaciaMenu(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("kmenu")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@example.test', name='Správca' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka Testová", HELKA, "x"))
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (T, "Test User", TESTU, "x"))
        c.execute("UPDATE modules SET enabled=1")
        for uid in (U, H):
            c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (uid, "msg"))
        helpers.seed_account(c, acc_id="acc-admin", user_id=U, email=ADMIN_ACC)
        helpers.seed_account(c, acc_id="acc-user", user_id=T, email=USER_ACC)
        db.set_settings(c, {"notify.telegram_chat_id": "1", "cases.auto": HELKA}, U)
        case_context.set_party(c, U, HELKA, "Helka", addresses=[HELKA], actor="test")
        c.commit()
        mig.run(c, U); c.commit()
        self.helka = km.osoba_by_ucet(c, H)["id"]
        self.ziak = km.nova_osoba(c, "Žiak", "neregistrovany", "neregistrovany", charakter="ziak-9")
        km.pridaj_kanal(c, self.ziak, "tg", TG_ZIAK); c.commit()
        _archiv()
        db.set_settings(c, {archiv_prilohy.ROOT_KEY: ARCH}, U); c.commit()
        self._send, self.sent = actions.smtp_client.send_mail, []
        actions.smtp_client.send_mail = lambda acc, to, subj, body, **kw: (self.sent.append({"to": to, "kw": kw}) or "<test@local>")

    def tearDown(self):
        actions.smtp_client.send_mail = self._send
        self.conn.close()
        shutil.rmtree(ARCH, ignore_errors=True)

    def _act(self, name, args, actor="chat", uid=U):
        r = v6.run_action(self.conn, uid, name, args, actor=actor)
        if not r.get("ok"):
            return r
        return helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor)   # O6 (30. 11. 2026): akcie osôb vykoná len potvrdenie človeka

    def _audit(self, action):
        return self.conn.execute("SELECT actor, target, detail FROM audit_log WHERE action=? ORDER BY id", (action,)).fetchall()

    # ── M1a: čítanie ──
    def test_api_len_spravca(self):
        admin, user = {"id": U, "role": "admin"}, {"id": T, "role": "user"}
        h = _H(user, "/api/comm/osoby"); self.assertTrue(routes_comm.handle_get(h, "/api/comm/osoby")); self.assertEqual(h.sent[0], 403)
        h = _H(admin, "/api/comm/osoby"); routes_comm.handle_get(h, "/api/comm/osoby")
        self.assertEqual(h.sent[0], 200)
        osoby = {o["id"]: o for o in h.sent[1]["osoby"]}
        self.assertIn(self.helka, osoby); self.assertIn(self.ziak, osoby)
        o = osoby[self.helka]
        self.assertEqual((o["stav"], o["auto"], o["media_odoslanie"], o["spravca"]), ("registrovany", 1, 0, False))
        self.assertEqual(osoby[self.ziak]["stav"], "neregistrovany")
        self.assertTrue(any(p["id"] == "ekonom" for p in h.sent[1]["profily"])); self.assertEqual(h.sent[1]["modely"], list(km.MODELY))
        h = _H(admin, "/api/comm/osoba?id=" + self.helka); routes_comm.handle_get(h, "/api/comm/osoba")
        k = h.sent[1]["osoba"]
        self.assertEqual(k["meno"], "Helka Testová"); self.assertNotIn("text_profilu_pre_ai", k); self.assertNotIn("text", k["charakter"] or {})
        self.assertIsNone(k["limit_vlastny"]); self.assertEqual(h.sent[1]["zmeny"], [])
        h = _H(admin, "/api/comm/osoba?id=nie"); routes_comm.handle_get(h, "/api/comm/osoba"); self.assertEqual(h.sent[0], 404)
        h = _H(admin, "/api/comm/profily"); routes_comm.handle_get(h, "/api/comm/profily")
        self.assertTrue(all("text" in p for p in h.sent[1]["profily"]))
        self.assertFalse(routes_comm.handle_get(_H(admin, "/api/ine"), "/api/ine"))

    # ── M1b: zápisy ──
    def test_osoba_set_polia_a_audit(self):
        r = self._act("osoba_set", {"osoba_id": self.helka, "model": "sonnet", "limit_den": 12, "charakter": "asistent"})
        self.assertTrue(r["ok"], r)
        self.conn.commit()
        o = km.osoba_get(self.conn, self.helka)
        self.assertEqual((o["model"], o["limit_den"], o["charakter"]), ("sonnet", 12, "asistent"))
        a = self._audit("osoba_set")
        self.assertEqual(len(a), 1); self.assertEqual((a[0]["actor"], a[0]["target"]), ("chat", self.helka)); self.assertIn("model", a[0]["detail"])
        self.assertTrue(self._act("osoba_set", {"osoba_id": self.helka, "model": "", "limit_den": 0})["ok"])   # prázdne = predvolené
        o = km.osoba_get(self.conn, self.helka)
        self.assertIsNone(o["model"]); self.assertIsNone(o["limit_den"])
        self.assertEqual(len(km.zmeny_osoby(self.conn, U, self.helka)), 2)
        self.assertTrue(self._act("osoba_set", {"osoba_id": self.helka, "model": ""})["ok"])                 # bez zmeny = bez auditu
        self.assertEqual(len(self._audit("osoba_set")), 2)

    def test_osoba_set_odmietnutia(self):
        self.assertIn("model musí", self._act("osoba_set", {"osoba_id": self.helka, "model": "gpt"})["error"])
        self.assertIn("neznámy profil", self._act("osoba_set", {"osoba_id": self.helka, "charakter": "nie-je"})["error"])
        self.assertIn("neznáme argumenty", self._act("osoba_set", {"osoba_id": self.helka, "rola": "admin"})["error"])   # rola/účet sa odtiaľto nemení
        self.assertIn("osoba neexistuje", self._act("osoba_set", {"osoba_id": "x1", "auto": True})["error"])
        self.assertEqual(self._act("osoba_set", {"osoba_id": self.helka, "auto": False}, uid=T)["error"], "len admin")     # bežný používateľ
        r = self._act("osoba_set", {"osoba_id": self.helka, "auto": False}, actor="claude-auto")                          # režim AUTO nesmie
        self.assertFalse(r["ok"]); self.assertIn("AUTO", r["error"])
        self.assertEqual(km.osoba_get(self.conn, self.helka)["auto"], 1)
        self.assertTrue(self._act("osoba_set", {"osoba_id": self.helka, "auto": False}, actor="claude")["ok"])            # centrála na pokyn správcu smie
        self.assertEqual(km.osoba_get(self.conn, self.helka)["auto"], 0)
        self.assertFalse(case_auto.is_auto(self.conn, HELKA, U))                                                          # jeden zdroj: osoba

    def test_auto_neregistrovany_zapne_odoslanie(self):
        self.assertEqual(km.opravnenia(self.conn, km.osoba_get(self.conn, self.ziak))["odoslanie"], 0)
        self.assertTrue(self._act("osoba_set", {"osoba_id": self.ziak, "auto": True})["ok"])
        self.assertEqual(km.opravnenia(self.conn, km.osoba_get(self.conn, self.ziak))["odoslanie"], 1)

    def test_opravnenie_set(self):
        self.assertTrue(self._act("osoba_opravnenie_set", {"osoba_id": self.helka, "kluc": "media_odoslanie", "hodnota": "1"})["ok"])
        self.assertEqual(km.opravnenia(self.conn, km.osoba_get(self.conn, self.helka))["media_odoslanie"], 1)
        self.assertTrue(self._act("osoba_opravnenie_set", {"osoba_id": self.helka, "kluc": "ticho_od", "hodnota": "22:00"})["ok"])
        self.assertEqual(km.opravnenia(self.conn, km.osoba_get(self.conn, self.helka))["ticho_od"], "22:00")
        self.assertIn("HH:MM", self._act("osoba_opravnenie_set", {"osoba_id": self.helka, "kluc": "ticho_od", "hodnota": "25:99"})["error"])
        self.assertIn("jedno z", self._act("osoba_opravnenie_set", {"osoba_id": self.helka, "kluc": "admin", "hodnota": "1"})["error"])
        self.assertIn("0 alebo 1", self._act("osoba_opravnenie_set", {"osoba_id": self.helka, "kluc": "odoslanie", "hodnota": "x"})["error"])
        self.assertEqual(len(self._audit("osoba_opravnenie_set")), 2)
        self.assertFalse(self._act("osoba_opravnenie_set", {"osoba_id": self.helka, "kluc": "odoslanie", "hodnota": "0"}, actor="claude-auto")["ok"])

    def test_kanaly(self):
        self.assertTrue(self._act("osoba_kanal_add", {"osoba_id": self.helka, "kanal": "email", "hodnota": "Helka2@Example.test"})["ok"])
        self.assertEqual(km.osoba_by_kanal(self.conn, "email", "helka2@example.test")["id"], self.helka)
        self.assertIn("inej osobe", self._act("osoba_kanal_add", {"osoba_id": self.ziak, "kanal": "email", "hodnota": "helka2@example.test"})["error"])
        self.assertIn("neplatná", self._act("osoba_kanal_add", {"osoba_id": self.helka, "kanal": "email", "hodnota": "bez-zavinaca"})["error"])
        self.assertIn("schránky účtu", self._act("osoba_kanal_del", {"osoba_id": self.helka, "kanal": "email", "hodnota": HELKA})["error"])   # zdroj ucet
        self.assertTrue(self._act("osoba_kanal_del", {"osoba_id": self.helka, "kanal": "email", "hodnota": "helka2@example.test"})["ok"])
        self.assertIsNone(km.osoba_by_kanal(self.conn, "email", "helka2@example.test"))
        self.assertIn("nemá", self._act("osoba_kanal_del", {"osoba_id": self.helka, "kanal": "email", "hodnota": "helka2@example.test"})["error"])
        self.assertEqual((len(self._audit("osoba_kanal_add")), len(self._audit("osoba_kanal_del"))), (1, 1))

    # ── M3: prílohy vs. oprávnenie ──
    def test_firewall_prilohy(self):
        c = self.conn
        self.assertTrue(fw.check(c, "claude-auto", "email", HELKA)["allowed"])                         # bez príloh ako doteraz
        r = fw.check(c, "claude-auto", "email", HELKA, attachments=2)
        self.assertFalse(r["allowed"]); self.assertIn("vypnuté posielanie príloh (karta osoby)", r["reason"])
        self.assertFalse(fw.check(c, "claude", "email", HELKA, attachments=1)["allowed"])              # centrála = tiež AI
        r = fw.check(c, "chat", "email", HELKA, attachments=2)
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "ADMIN")                           # človek v UI sa neobmedzuje (Q1)
        km.nastav_opravnenie(c, U, self.helka, "test", "media_odoslanie", 1); c.commit()
        r = fw.check(c, "claude-auto", "email", HELKA, attachments=2)
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "AUTO")
        # interný adresát (schránka správcu) dostane prílohu, aj keď osoba správcu má posielanie príloh vypnuté
        sprava = km.osoba_by_ucet(c, U)
        km.pridaj_kanal(c, sprava["id"], "email", ADMIN_ACC); c.commit()
        self.assertEqual(km.opravnenia(c, sprava)["media_odoslanie"], 0)
        self.assertEqual(fw.check(c, "claude", "email", ADMIN_ACC, attachments=3)["group"], "INTERNE")
        # Telegram: obrázok = príloha
        km.uprav_osobu(c, self.ziak, auto=1); c.execute("UPDATE osoba_opravnenia SET odoslanie=1 WHERE osoba_id=?", (self.ziak,)); c.commit()
        self.assertTrue(fw.check(c, "claude-auto", "tg", TG_ZIAK)["allowed"])
        self.assertIn("príloh", fw.check(c, "claude-auto", "tg", TG_ZIAK, attachments=1)["reason"])

    # ── M5: INTERNE len schránky správcu ──
    def test_interne_len_schranky_spravcu(self):
        c = self.conn
        self.assertEqual(fw.check(c, "claude", "email", ADMIN_ACC)["group"], "INTERNE")
        r = fw.check(c, "claude", "email", USER_ACC)
        self.assertFalse(r["allowed"]); self.assertIn("žiadnej povolenej skupine", r["reason"])
        self.assertEqual(routes_comm.stav(c, U)["interne"]["ucty"], [ADMIN_ACC])

    # ── M4: príloha z archívu ──
    def test_archiv_subor(self):
        c = self.conn
        f = archiv_prilohy.subor(c, U, "d1", 1)
        self.assertEqual((f["filename"], f["mime_type"]), ("doklad.pdf", "application/pdf")); self.assertTrue(os.path.isfile(f["path"]))
        for args, text in ((("d1", 2), "nemá súbor"), (("nie", 1), "neexistuje"), (("d2", 1), "nie je na disku"), (("../x", 1), "neplatné id")):
            with self.assertRaises(ValueError) as e:
                archiv_prilohy.subor(c, U, *args)
            self.assertIn(text, str(e.exception))
        with self.assertRaises(ValueError) as e:
            archiv_prilohy.subor(c, T, "d1", 1)
        self.assertIn("len správca", str(e.exception))
        _archiv(dok_stav="archivovany")
        with self.assertRaises(ValueError) as e:
            archiv_prilohy.subor(c, U, "d1", 1)
        self.assertIn("nie je aktívny", str(e.exception))
        db.set_settings(c, {archiv_prilohy.ROOT_KEY: os.path.join(ARCH, "nie-je")}, U); c.commit()
        with self.assertRaises(ValueError) as e:
            archiv_prilohy.subor(c, U, "d1", 1)
        self.assertIn("nie je dostupný", str(e.exception))

    def test_send_reply_s_dokladom(self):
        c = self.conn
        rowid = helpers.seed_mail(c, "acc-admin", 11, user_id=U, from_addr=HELKA, body="prosím doklad")
        args = {"rowid": rowid, "body": "v prílohe", "attach": [{"dok": "d1"}]}
        ok, err = orch._validate_write_args("send_reply", dict(args), c, U, actor="claude-auto")
        self.assertFalse(ok); self.assertIn("vypnuté posielanie príloh", err)                                  # M3 pri návrhu
        ok, err = orch._validate_write_args("send_reply", {**args, "attach": [{"dok": "nie"}]}, c, U, actor="chat")
        self.assertFalse(ok); self.assertIn("neexistuje", err)                                               # jasná chyba už pri návrhu
        ok, err = orch._validate_write_args("save_draft", dict(args), c, U, actor="chat")
        self.assertFalse(ok); self.assertIn("len send_reply", err)
        km.nastav_opravnenie(c, U, self.helka, "test", "media_odoslanie", 1); c.commit()
        a = dict(args)
        ok, err = orch._validate_write_args("send_reply", a, c, U, actor="claude-auto")
        self.assertTrue(ok, err); self.assertIn("user_c5fea@gmail.com", a.get("cc", ""))                       # povinná kópia AUTO sa dopĺňa ako doteraz
        res = actions.send_reply(rowid, U, "v prílohe", attach=[{"dok": "d1"}, {"dok": "d1"}, {"dok": "nie"}])
        self.assertTrue(res["ok"], res); self.assertEqual((res["attached"], res["files"]), (1, ["doklad.pdf"]))
        self.assertIn("neexistuje", res["warning"])
        self.assertEqual(len(self.sent), 1); self.assertEqual(self.sent[0]["to"], HELKA)
        self.assertEqual([f["filename"] for f in self.sent[0]["kw"]["attachments"]], ["doklad.pdf"])
        res = actions.send_reply(rowid, U, "x", attach=[{"dok": "nie"}])
        self.assertFalse(res["ok"]); self.assertIn("neexistuje", res["error"]); self.assertEqual(len(self.sent), 1)
        res = actions.send_reply(rowid, T, "x", attach=[{"dok": "d1"}])                                       # cudzí mail / nie správca
        self.assertFalse(res["ok"]); self.assertEqual(len(self.sent), 1)


if __name__ == "__main__":
    unittest.main()
