"""Komunikácia v2 – krok 10a (16. 11. 2026, plans/plan-komunikacia-v2-krok10a-2026-11-16.md): systémové a ručné odosielanie cez poistku.
Dočasná DB (tests/_tmp/commsys.db), žiadna sieť, žiadny Telegram ani SMTP (odoslanie nahradené). Adresy len testovacie (example.test)."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from tests import helpers
from src.store import db
from src.modules import actions, comm_firewall as fw, drafts_bulk, komunikacia, messages
from src.api import routes_comm, routes_msg
from src.ai import orchestrator as orch, orchestrator_v6 as v6

U, H = 1, 3
ADMIN_CHAT = "7001234"
OSOBA_CHAT = "7005678"
NEZNAMY_CHAT = "7009999"
ACC_MAIL = "me@example.test"            # schránka účtu správcu
USER_MAIL = "helka@example.test"        # e-mail účtu bežného používateľa
CUDZI = "cudzi@example.test"
TAJNE = "TAJNY-TEXT-SPRAVY"
SKRIPT = os.path.join(helpers.BASE_DIR, "scripts", "comm_check.py")


class TCommSystem(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db("commsys")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka", USER_MAIL, "x"))
        helpers.seed_account(c, acc_id="acc-cs", user_id=U, email=ACC_MAIL)
        db.set_settings(c, {"notify.telegram_chat_id": ADMIN_CHAT}, U)
        profil = c.execute("SELECT id FROM charaktery ORDER BY id LIMIT 1").fetchone()[0]
        self.osoba = komunikacia.zaloz_osobu(c, U, "Lidka", "tg", OSOBA_CHAT, profil, "test")["id"]
        c.commit()

    def tearDown(self):
        self.conn.close()

    def _audit(self, action):
        return self.conn.execute("SELECT user_id, actor, target, ok, detail FROM audit_log WHERE action=? ORDER BY id", (action,)).fetchall()

    def _rezim(self, rezim):
        db.set_settings(self.conn, {fw.SYSTEM_REZIM_KEY: rezim}, U)

    # ── posúdenie ──
    def test_01_predvoleny_rezim_a_spravca(self):
        self.assertEqual(db.APP_DEFAULTS[fw.SYSTEM_REZIM_KEY], "zapisuj")
        self.assertEqual(fw.system_rezim(self.conn), "zapisuj")
        r = fw.posud_system(self.conn, "report-backup", "tg", ADMIN_CHAT, "report_zalohy")
        self.assertEqual(r, {"allowed": True, "would_deny": False, "rezim": "zapisuj", "reason": "chat správcu"})
        r = fw.posud_system(self.conn, "v6", "email", ACC_MAIL, "ranny_suhrn")
        self.assertTrue(r["allowed"]); self.assertFalse(r["would_deny"]); self.assertEqual(r["reason"], "schránka správcu")
        self.assertFalse(fw.posud_system(self.conn, "v6", "email", "user_c5fea@gmail.com", "x")["would_deny"])   # vlastná adresa z INTERNE
        a = self._audit(fw.AUDIT_SYSTEM)
        self.assertEqual(len(a), 3); self.assertEqual(a[0]["actor"], "report-backup"); self.assertEqual(a[0]["target"], "…1234")
        self.assertIn("vysledok=povolene rezim=zapisuj", a[0]["detail"]); self.assertEqual(a[1]["target"], "m…@example.test")

    def test_02_osoba_s_prijmom(self):
        r = fw.posud_system(self.conn, "ekonomika", "tg", OSOBA_CHAT, "ranny_suhrn")
        self.assertTrue(r["allowed"]); self.assertFalse(r["would_deny"]); self.assertEqual(r["reason"], "osoba v Komunikácii")
        komunikacia.nastav_opravnenie(self.conn, U, self.osoba, "test", "prijem", False); self.conn.commit()
        r = fw.posud_system(self.conn, "ekonomika", "tg", OSOBA_CHAT, "ranny_suhrn")
        self.assertTrue(r["allowed"]); self.assertTrue(r["would_deny"]); self.assertIn("vypnutý príjem správ", r["reason"])
        komunikacia.nastav_opravnenie(self.conn, U, self.osoba, "test", "prijem", True)
        komunikacia.nastav_osobu(self.conn, U, self.osoba, "test", aktivny=False); self.conn.commit()
        r = fw.posud_system(self.conn, "ekonomika", "tg", OSOBA_CHAT, "ranny_suhrn")
        self.assertTrue(r["would_deny"]); self.assertIn("nie je aktívna", r["reason"])

    def test_03_neznamy_zapisuj_vs_vynucuj(self):
        r = fw.posud_system(self.conn, "projekt_4d1bf", "tg", NEZNAMY_CHAT, "droplet_monitor")
        self.assertTrue(r["allowed"]); self.assertTrue(r["would_deny"]); self.assertEqual(r["rezim"], "zapisuj")
        self.assertEqual(r["reason"], "bolo by zamietnuté: adresát nie je osobou v Komunikácii")
        self.assertTrue(fw.posud_system(self.conn, "v6", "email", CUDZI, "ranny_suhrn")["would_deny"])
        self._rezim("vynucuj")
        r = fw.posud_system(self.conn, "projekt_4d1bf", "tg", NEZNAMY_CHAT, "droplet_monitor")
        self.assertFalse(r["allowed"]); self.assertTrue(r["would_deny"]); self.assertEqual(r["rezim"], "vynucuj")
        self.assertEqual(r["reason"], "adresát nie je osobou v Komunikácii")
        self.assertTrue(fw.posud_system(self.conn, "report-backup", "tg", ADMIN_CHAT, "report_zalohy")["allowed"])   # správca aj vo vynucuj
        self.assertFalse(fw.posud_system(self.conn, "x", "sms", "123", "x")["allowed"])                                  # neznámy kanál
        self.assertFalse(fw.posud_system(self.conn, "x", "tg", "", "x")["allowed"])                                      # chýba adresát
        v = [a["detail"] for a in self._audit(fw.AUDIT_SYSTEM)]
        self.assertIn("vysledok=bolo_by_zamietnute rezim=zapisuj", v[0]); self.assertIn("vysledok=zamietnute rezim=vynucuj", v[2])
        self._rezim("nezmysel")   # neplatné nastavenie = len zapisuje (nič sa nezastaví)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            r = fw.posud_system(self.conn, "x", "tg", NEZNAMY_CHAT, "x")
        self.assertTrue(r["allowed"]); self.assertEqual(r["rezim"], "zapisuj"); self.assertIn("neplatné nastavenie", out.getvalue())

    def test_04_ucet_pouzivatela_len_systemove_akcie(self):
        self._rezim("vynucuj")
        self.assertTrue(fw.posud_system(self.conn, "v6", "email", USER_MAIL, "reset_hesla")["allowed"])
        self.assertTrue(fw.posud_system(self.conn, "v6", "email", USER_MAIL, "mail_unread_tick")["allowed"])
        self.assertFalse(fw.posud_system(self.conn, "ekonomika", "email", USER_MAIL, "ranny_suhrn")["allowed"])   # iná akcia = nie

    def test_05_chyba_kontroly_neodmieta(self):
        self._rezim("vynucuj")
        with mock.patch.object(fw, "_system_povoleny", side_effect=RuntimeError("bum")), contextlib.redirect_stdout(io.StringIO()):
            r = fw.posud_system(self.conn, "ekonomika", "tg", NEZNAMY_CHAT, "ranny_suhrn")
        self.assertTrue(r["allowed"]); self.assertTrue(r["chyba"]); self.assertFalse(r["would_deny"])
        self.assertIn("vysledok=chyba", self._audit(fw.AUDIT_SYSTEM)[-1]["detail"])
        with mock.patch.object(fw.audit, "log", side_effect=RuntimeError("audit")), contextlib.redirect_stdout(io.StringIO()):   # zlyhanie zápisu nemení výsledok
            self.assertTrue(fw.posud_system(self.conn, "x", "tg", ADMIN_CHAT, "x")["allowed"])
            self.assertFalse(fw.posud_system(self.conn, "x", "tg", NEZNAMY_CHAT, "x")["allowed"])
            fw.zapis_human(self.conn, U, "email", CUDZI, 1, "send_reply")   # nevyhodí

    def test_06_audit_bez_obsahu_a_skratenie(self):
        self.assertEqual(fw.skrat_adresata("100000001"), "…0001"); self.assertEqual(fw.skrat_adresata("-1001234567890"), "…7890")
        self.assertEqual(fw.skrat_adresata("Helka.Nova@Gmail.com"), "h…@gmail.com"); self.assertEqual(fw.skrat_adresata(""), "-")
        fw.posud_system(self.conn, "zdroj s medzerou " + TAJNE, "tg", NEZNAMY_CHAT, "akcia x")
        fw.posud_system(self.conn, "v6", "email", CUDZI, "ranny_suhrn")
        fw.zapis_human(self.conn, H, "email", CUDZI, 2, "forward")
        for a in self._audit(fw.AUDIT_SYSTEM) + self._audit(fw.AUDIT_HUMAN):
            riadok = f"{a['actor']} {a['target']} {a['detail']}"
            self.assertNotIn(NEZNAMY_CHAT, riadok); self.assertNotIn(CUDZI, riadok)
        h = self._audit(fw.AUDIT_HUMAN)[0]
        self.assertEqual((h["user_id"], h["actor"], h["target"]), (H, "ui", "c…@example.test"))
        self.assertEqual(h["detail"], "zdroj=ui akcia=forward kanal=email adresat=c…@example.test prilohy=2 vysledok=odoslane")
        self.assertEqual(len(self._audit(fw.ALLOW)) + len(self._audit(fw.DENY)), 0)   # rozhodnutia poistky AI ostávajú oddelené

    # ── zapojenie v službe ──
    def test_07_mail_unread_tick(self):
        poslane = []
        self.conn.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,''), (?,?,1,'')", (U, "msg", H, "msg"))
        tid = messages.create_thread(self.conn, U, [H], "Test")
        messages.send(self.conn, U, tid, TAJNE)
        self.conn.execute("UPDATE msg_messages SET created_at='2020-01-01T00:00:00+00:00'"); self.conn.commit()
        with mock.patch("src.connectors.smtp_client.send_mail", side_effect=lambda acct, to, *a, **k: poslane.append(to)):
            self.assertEqual(routes_msg.mail_unread_tick(), 1)
        self.assertEqual(poslane, [USER_MAIL])
        a = self._audit(fw.AUDIT_SYSTEM)
        self.assertEqual(len(a), 1); self.assertIn("akcia=mail_unread_tick", a[0]["detail"]); self.assertNotIn(TAJNE, a[0]["detail"])
        # chyba kontroly = odoslať ako doteraz
        self.conn.execute("UPDATE msg_messages SET mailed_at=NULL"); self.conn.commit()
        with mock.patch("src.connectors.smtp_client.send_mail", side_effect=lambda acct, to, *a, **k: poslane.append(to)), \
                mock.patch.object(fw, "_system_povoleny", side_effect=RuntimeError("bum")), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(routes_msg.mail_unread_tick(), 1)
        self.assertEqual(len(poslane), 2)
        # režim vynucuj + adresát mimo pravidiel = neodošle sa (zápis msg_mail_error), ostatné beží ďalej
        self.conn.execute("UPDATE msg_messages SET mailed_at=NULL"); self._rezim("vynucuj")
        with mock.patch("src.connectors.smtp_client.send_mail", side_effect=lambda acct, to, *a, **k: poslane.append(to)), \
                mock.patch.object(fw, "_system_povoleny", return_value=(False, "skúška")):
            self.assertEqual(routes_msg.mail_unread_tick(), 0)
        self.assertEqual(len(poslane), 2)
        self.assertIn("poistka: skúška", self._audit("msg_mail_error")[-1]["detail"])

    def test_08_rucne_odoslania_len_zapis(self):
        self._rezim("vynucuj")   # človek sa neobmedzuje ani vo vynucuj
        fw.zapis_human_vysledok(U, "email", {"ok": True, "to": CUDZI, "attached": 3, "message_id": "<x>"}, "send_reply")
        fw.zapis_human_vysledok(U, "email", {"ok": False, "error": "smtp"}, "send_reply")   # neúspech sa nezapisuje
        fw.zapis_human_vysledok(U, "email", None, "forward")
        h = self._audit(fw.AUDIT_HUMAN)
        self.assertEqual(len(h), 1); self.assertIn("prilohy=3", h[0]["detail"]); self.assertIn("akcia=send_reply", h[0]["detail"])
        self.conn.execute("INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, status, recipient_changed, created_ts) "
                          "VALUES ('d1', ?, 'm1', ?, 's', 'b', 'draft', 0, 0)", (U, CUDZI)); self.conn.commit()
        with mock.patch.object(actions, "send_reply_draft", return_value={"ok": True, "to": CUDZI, "attached": 0}) as m:
            r = drafts_bulk.bulk_send(U, ["d1"])
        self.assertEqual(r["applied"], ["d1"]); m.assert_called_once()
        self.assertEqual(len(self._audit(fw.AUDIT_HUMAN)), 2); self.assertIn("akcia=draft_send", self._audit(fw.AUDIT_HUMAN)[-1]["detail"])
        with mock.patch.object(actions, "send_reply_draft", side_effect=RuntimeError("smtp")):   # zlyhanie odoslania = bez zápisu, bez pádu
            self.conn.execute("UPDATE reply_drafts SET status='draft'"); self.conn.commit()
            self.assertEqual(len(drafts_bulk.bulk_send(U, ["d1"])["failed"]), 1)
        self.assertEqual(len(self._audit(fw.AUDIT_HUMAN)), 2)

    # ── prehľad a akcia správcu ──
    def test_09_prehlad_v_stave_poistky(self):
        fw.posud_system(self.conn, "ekonomika", "tg", NEZNAMY_CHAT, "ranny_suhrn")
        fw.posud_system(self.conn, "report-backup", "tg", ADMIN_CHAT, "report_zalohy")
        fw.zapis_human(self.conn, H, "email", CUDZI, 1, "send_reply")
        s = routes_comm.stav(self.conn, U)["odosielanie"]
        self.assertEqual(s["rezim"], "zapisuj"); z = s["zaznamy"]
        self.assertEqual([x["typ"] for x in z], ["human", "system", "system"])
        self.assertEqual(z[0], {"id": z[0]["id"], "ts": z[0]["ts"], "typ": "human", "zdroj": "Helka", "akcia": "send_reply", "kanal": "email",
                                "adresat": "c…@example.test", "prilohy": 1, "vysledok": "odoslane", "dovod": ""})
        self.assertEqual((z[1]["zdroj"], z[1]["vysledok"], z[1]["dovod"]), ("report-backup", "povolene", "chat správcu"))
        self.assertEqual((z[2]["vysledok"], z[2]["adresat"], z[2]["dovod"]), ("bolo_by_zamietnute", "…9999", "adresát nie je osobou v Komunikácii"))
        self.assertNotIn(NEZNAMY_CHAT, json.dumps(s, ensure_ascii=False)); self.assertNotIn(CUDZI, json.dumps(s, ensure_ascii=False))
        for i in range(35):
            fw.zapis_human(self.conn, U, "tg", OSOBA_CHAT, 0, "tg_send")
        self.assertEqual(len(routes_comm.odosielanie(self.conn)["zaznamy"]), routes_comm.ODOSIELANIE_LIMIT)
        with open(os.path.join(helpers.BASE_DIR, "ui", "policy.js"), encoding="utf-8") as f:
            ui = f.read()
        for text in ("Systémové a ručné odosielanie", "len zapisuje", "vynucuje", "bolo by zamietnuté"):
            self.assertIn(text, ui)

    def _akcia(self, args, actor="claude", uid=U):
        r = v6.run_action(self.conn, uid, "comm_system_rezim_set", args, actor=actor)
        if not r.get("ok"):
            return r
        self.conn.commit()
        return helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor)   # O6 (30. 11. 2026): režim poistky mení len potvrdenie človeka

    def test_10_akcia_rezim(self):
        self.assertIn("comm_system_rezim_set", orch.ALLOWED_ACTIONS)
        self.assertFalse(self._akcia({"rezim": "hocico"})["ok"]); self.assertFalse(self._akcia({})["ok"])
        self.assertEqual(self._akcia({"rezim": "vynucuj"}, uid=H).get("error"), "len admin")
        r = v6.run_action(self.conn, U, "comm_system_rezim_set", {"rezim": "vynucuj"}, actor="claude-auto"); self.conn.commit()
        self.assertIn("overeným pôvodom", orch.confirm_action(U, r["proposal"]["token"], actor="claude-auto")["error"])   # O6: bez človeka sa akcia nevykoná
        self.assertIn("AUTO", helpers.potvrd_ako_clovek(U, r["proposal"]["token"], actor="claude-auto")["error"])        # vlastné pravidlo akcie ostáva
        self.assertEqual(fw.system_rezim(self.conn), "zapisuj")
        c = self._akcia({"rezim": "vynucuj"})
        self.assertTrue(c["ok"], c); self.assertEqual(c["result"]["result"], {"rezim": "vynucuj", "predtym": "zapisuj", "zmenene": True})
        self.assertEqual(fw.system_rezim(self.conn), "vynucuj")
        self.assertFalse(self._akcia({"rezim": "vynucuj"})["result"]["result"]["zmenene"])
        a = self._audit(fw.AUDIT_REZIM)
        self.assertEqual(len(a), 1); self.assertEqual((a[0]["actor"], a[0]["detail"]), ("claude", "zapisuj → vynucuj"))
        self.assertTrue(self._akcia({"rezim": "zapisuj"})["ok"]); self.assertEqual(fw.system_rezim(self.conn), "zapisuj")

    # ── príkazový riadok pre ostatné projekty ──
    def _cli(self, *args):
        """comm_check.main v tomto procese (zápis do súboru auditu ostáva presmerovaný do tests/_tmp) → (kód, JSON)."""
        spec = importlib.util.spec_from_file_location("comm_check_test", SKRIPT)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        cwd = os.getcwd()
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                kod = mod.main(list(args))
        finally:
            os.chdir(cwd)
        return kod, json.loads(out.getvalue().strip().splitlines()[-1])

    def _proces(self, *args, db_path):
        """Skutočný proces — len prípady, ktoré nič nezapisujú (chyba kontroly)."""
        r = subprocess.run([sys.executable, SKRIPT, *args], capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, V6_DB_PATH=db_path, OFFICE_AI_NOTIFY="0"))
        return r.returncode, json.loads(r.stdout.strip().splitlines()[-1])

    def test_11_cli_kody(self):
        self.conn.commit()
        kod, j = self._cli("--zdroj", "report-backup", "--kanal", "tg", "--adresat", ADMIN_CHAT, "--akcia", "report_zalohy")
        self.assertEqual(kod, 0); self.assertEqual(j, {"allowed": True, "would_deny": False, "rezim": "zapisuj", "reason": "chat správcu"})
        kod, j = self._cli("--zdroj", "ekonomika", "--kanal", "tg", "--adresat", NEZNAMY_CHAT, "--akcia", "ranny_suhrn")
        self.assertEqual(kod, 0); self.assertTrue(j["would_deny"]); self.assertTrue(j["allowed"])       # zapisuj: odoslať
        self._rezim("vynucuj")
        kod, j = self._cli("--zdroj", "ekonomika", "--kanal", "tg", "--adresat", NEZNAMY_CHAT, "--akcia", "ranny_suhrn")
        self.assertEqual(kod, 3); self.assertFalse(j["allowed"])                                         # vynucuj: neodoslať
        kod, j = self._cli("--zdroj", "ekonomika", "--kanal", "tg", "--adresat", OSOBA_CHAT, "--akcia", "ranny_suhrn")
        self.assertEqual(kod, 0)
        with mock.patch.object(fw, "_system_povoleny", side_effect=RuntimeError("bum")):                 # chyba kontroly = kód 2 aj vo vynucuj
            kod, j = self._cli("--zdroj", "ekonomika", "--kanal", "tg", "--adresat", NEZNAMY_CHAT, "--akcia", "ranny_suhrn")
        self.assertEqual(kod, 2); self.assertTrue(j["chyba"]); self.assertTrue(j["allowed"])
        d = [a["detail"] for a in self._audit(fw.AUDIT_SYSTEM)]
        self.assertEqual(len(d), 5); self.assertIn("zdroj=report-backup akcia=report_zalohy kanal=tg adresat=…1234 vysledok=povolene", d[0])
        # skutočný proces: zlé parametre a nedostupná DB = kód 2 (volajúci odošle), nič sa nezapíše a DB sa nezaloží
        kod, j = self._proces("--zdroj", "ekonomika", "--kanal", "fax", "--adresat", "1", "--akcia", "x", db_path=self.db_path)
        self.assertEqual(kod, 2); self.assertTrue(j["chyba"]); self.assertTrue(j["allowed"])
        chyba_db = os.path.join(helpers.TMP_DIR, "neexistuje-commsys.db")
        kod, j = self._proces("--zdroj", "ekonomika", "--kanal", "tg", "--adresat", NEZNAMY_CHAT, "--akcia", "x", db_path=chyba_db)
        self.assertEqual(kod, 2); self.assertTrue(j["chyba"]); self.assertFalse(os.path.exists(chyba_db))
        self.assertEqual(len(self._audit(fw.AUDIT_SYSTEM)), 5)

if __name__ == "__main__":
    unittest.main()
