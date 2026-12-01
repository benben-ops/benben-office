"""Bezpečnostné opravy – vlna 1, O6 (30. 11. 2026): poistku neotvorí ten, kto ju obchádza.

  • akcie meniace hranice komunikačnej poistky (príznak `len_clovek` v registri akcií – zoznam `orchestrator_v6.HRANICE_POISTKY`) sa po
    potvrdení VYKONAJÚ len pri overenom ľudskom pôvode (`povod.overeny()` – relácia prehliadača, príkaz Telegramu); navrhnúť ich AI smie;
  • k návrhu je uložený aktér, ktorý ho vytvoril; potvrdiť smie ten istý aktér alebo človek s overeným pôvodom
    (`claude-auto` nepotvrdí návrh aktéra `claude`); zamietnutý pokus návrh nespáli;
  • nový stĺpec `chat_proposals.actor` pribudne pri štarte aj v databáze so starou schémou;
  • režim AUTO (`auto_send`, `case_auto_log` aktérom `claude-auto`) funguje bez zmeny.
Bez siete, bez AI motora; dočasná databáza."""
import os
import unittest

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers, test_auto_odpoved as tao, test_auto_sluzba as tas   # noqa: E402
from src.store import db   # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.modules import auto_odpoved as ao, comm_firewall, povod   # noqa: E402

U = 1
ADRESA = "novy-adresat@cudzia-domena.test"
OCAKAVANE = {
    "comm_ticket_set", "case_auto_set",
    "osoba_set", "osoba_nova", "osoba_opravnenie_set", "osoba_kanal_add", "osoba_kanal_del", "osoba_nastroj_set", "osoba_priloha_set", "osoba_sablona_pouzi",
    "skupina_set", "skupina_priloha_set", "skupina_clen_add", "skupina_clen_del",
    "tg_kanal_set", "comm_povod_rezim_set", "comm_system_rezim_set",
    "set_role", "case_party_set", "case_tg_mode_set",   # A9 (vlna 2, 1. 12. 2026) – výnimky bežnej práce centrály: tests/test_bezp_vlna2_poistka.py
}
VYNIMKY = {"osoba_hlas_skuska"}   # skúška hlasu hranice poistky nemení (odoslanie posudzuje poistka sama, pravidlo „len z obrazovky“ má vlastné)


class Zaklad(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_poistka")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        self.conn.commit()
        povod.zrus()
        self.addCleanup(povod.zrus)

    def navrh(self, akter, meno="comm_ticket_set", args=None):
        r = v6.run_action(self.conn, U, meno, dict(args if args is not None else {"adresa": ADRESA, "dovod": "skúška"}), actor=akter)
        self.conn.commit()
        self.assertTrue(r.get("ok"), r)
        return r["proposal"]["token"]

    def listky(self):
        return [t.get("adresa") for t in comm_firewall.tickets(self.conn, U)]

    def caka(self, token):
        return bool(self.conn.execute("SELECT 1 FROM chat_proposals WHERE token=?", (token,)).fetchone())


class RegisterAkcii(Zaklad):
    def test_01_zoznam_akcii_hranic_poistky(self):
        oznacene = {n for n, s in orch.ALLOWED_ACTIONS.items() if s.get("len_clovek")}
        self.assertEqual(oznacene, OCAKAVANE)
        self.assertEqual(set(v6.HRANICE_POISTKY), OCAKAVANE)
        for n in oznacene:
            self.assertEqual(orch.ALLOWED_ACTIONS[n]["kind"], "write", n)

    def test_02_nova_akcia_s_rovnakou_predponou_nesmie_ostat_neoznacena(self):
        """Stráž: zápisová akcia osoba_*, skupina_*, comm_* alebo tg_kanal_* bez príznaku = buď ju doplň do zoznamu, alebo výslovne medzi výnimky."""
        for n, s in orch.ALLOWED_ACTIONS.items():
            if s["kind"] == "write" and n.startswith(("osoba_", "skupina_", "comm_", "tg_kanal_")) and n not in VYNIMKY:
                self.assertTrue(s.get("len_clovek"), n)

    def test_03_bezne_akcie_a_rezim_auto_priznak_nemaju(self):
        for n in ("auto_send", "auto_draft", "case_auto_log", "send_reply", "forward", "tg_send", "msg_send", "create_task_manual", "mark_read", "tg_record_sent"):
            self.assertFalse(orch.ALLOWED_ACTIONS[n].get("len_clovek"), n)


class ListokPoistky(Zaklad):
    def test_01_claude_navrhne_claude_auto_potvrdi_zamietnute(self):
        t = self.navrh("claude")
        r = orch.confirm_action(U, t, actor="claude-auto")
        self.assertFalse(r["ok"], r)
        self.assertEqual(self.listky(), [])
        self.assertTrue(self.caka(t), "zamietnutý pokus návrh nespáli – správca ho ešte môže potvrdiť")

    def test_02_ten_isty_ai_akter_bez_ludskeho_povodu_zamietnute(self):
        for akter in ("claude", "mcp", "claude-auto"):
            t = self.navrh(akter)
            r = orch.confirm_action(U, t, actor=akter)
            self.assertFalse(r["ok"], (akter, r))
            self.assertIn("overen", r["error"])
            self.assertEqual(self.listky(), [], akter)
            self.assertTrue(self.caka(t))

    def test_03_ludske_meno_aktera_bez_znacky_povodu_nestaci(self):
        for akter in ("chat", "ui", "telegram", "owner", "hlas"):
            t = self.navrh("claude")
            self.assertFalse(orch.confirm_action(U, t, actor=akter)["ok"], akter)
            t = self.navrh(akter)
            self.assertFalse(orch.confirm_action(U, t, actor=akter)["ok"], akter)
        self.assertEqual(self.listky(), [])

    def test_04_spravca_v_prehliadaci_potvrdi_navrh_ai(self):
        t = self.navrh("claude")
        self.assertFalse(orch.confirm_action(U, t, actor="claude")["ok"])
        with povod.s_povodom("relacia", U):
            r = orch.confirm_action(U, t, actor="chat")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.listky(), [ADRESA])
        self.assertFalse(self.caka(t))
        z = helpers.audit_rows(self.conn, "comm_ticket_set")
        self.assertEqual([(a["actor"], a["target"]) for a in z], [("chat", ADRESA)])

    def test_05_spravca_prikazom_telegramu_potvrdi_navrh_ai(self):
        t = self.navrh("mcp")
        with povod.s_povodom("telegram", U):
            self.assertTrue(orch.confirm_action(U, t, actor="telegram")["ok"])
        self.assertEqual(self.listky(), [ADRESA])

    def test_06_po_zamietnuti_poistka_adresata_stale_nepusti(self):
        """Celý scenár nálezu: AI navrhne lístok, potvrdí ho iným menom, potom skúsi poslať – poistka adresáta zamietne."""
        t = self.navrh("claude")
        orch.confirm_action(U, t, actor="claude-auto")
        fw = comm_firewall.check(self.conn, "claude", "email", ADRESA, action="forward", stage="navrh")
        self.assertFalse(fw["allowed"], fw)

    def test_07_kazda_akcia_hranic_poistky_ziada_ludsky_povod(self):
        """Kontrola je jedna a stojí pred vykonaním: pre každú označenú akciu sa bez človeka nespustí ani jej vlastná obsluha."""
        import json
        from datetime import datetime, timezone
        # A9 (vlna 2, 1. 12. 2026): dve akcie majú podobu, ktorá hranice nemení a ostáva centrále (účastník bez adries, režim service) –
        # tu sa skúša podoba, ktorá hranice mení
        args_hranic = {"case_party_set": {"addresses": "niekto@cudzia-domena.test"}, "case_tg_mode_set": {"mode": "local"}}
        for i, meno in enumerate(sorted(OCAKAVANE)):
            token = f"skuska-{i}"
            self.conn.execute("INSERT INTO chat_proposals(token, user_id, name, args, ts, actor) VALUES (?,?,?,?,?,?)",
                              (token, U, meno, json.dumps(args_hranic.get(meno, {})), datetime.now(timezone.utc).isoformat(), "claude"))
            self.conn.commit()
            r = orch.confirm_action(U, token, actor="claude")
            self.assertFalse(r["ok"], meno)
            self.assertIn("overen", r["error"], meno)
            self.assertTrue(self.caka(token), meno)


class AkterNavrhu(Zaklad):
    """Bežná zápisová akcia (bez príznaku): potvrdí ju ten istý aktér alebo človek."""
    ULOHA = {"title": "Skúšobná úloha"}

    def ulohy(self):
        return self.conn.execute("SELECT COUNT(*) FROM tasks WHERE user_id=?", (U,)).fetchone()[0]

    def test_01_akter_sa_uklada_k_navrhu(self):
        t = self.navrh("claude", "create_task_manual", self.ULOHA)
        self.assertEqual(self.conn.execute("SELECT actor FROM chat_proposals WHERE token=?", (t,)).fetchone()["actor"], "claude")
        t = self.navrh(" MCP ", "create_task_manual", self.ULOHA)
        self.assertEqual(self.conn.execute("SELECT actor FROM chat_proposals WHERE token=?", (t,)).fetchone()["actor"], "mcp")

    def test_02_ten_isty_akter_potvrdi_ako_doteraz(self):
        for akter in ("claude", "mcp", "claude-auto", "telegram", "chat"):
            pred = self.ulohy()
            t = self.navrh(akter, "create_task_manual", self.ULOHA)
            r = orch.confirm_action(U, t, actor=akter)
            self.assertTrue(r["ok"], (akter, r))
            self.assertEqual(self.ulohy(), pred + 1, akter)

    def test_03_iny_akter_nepotvrdi_a_navrh_nespali(self):
        pred = self.ulohy()
        t = self.navrh("claude", "create_task_manual", self.ULOHA)
        for iny in ("claude-auto", "mcp", "chat", "telegram"):
            r = orch.confirm_action(U, t, actor=iny)
            self.assertFalse(r["ok"], (iny, r))
        self.assertEqual(self.ulohy(), pred)
        self.assertTrue(self.caka(t))
        self.assertTrue(orch.confirm_action(U, t, actor="claude")["ok"], "pôvodný aktér návrh stále potvrdí")
        self.assertEqual(self.ulohy(), pred + 1)

    def test_04_claude_auto_potvrdi_len_vlastny_navrh(self):
        t_cudzi = self.navrh("claude", "create_task_manual", self.ULOHA)
        t_vlastny = self.navrh("claude-auto", "create_task_manual", self.ULOHA)
        self.assertFalse(orch.confirm_action(U, t_cudzi, actor="claude-auto")["ok"])
        self.assertTrue(orch.confirm_action(U, t_vlastny, actor="claude-auto")["ok"])

    def test_05_clovek_potvrdi_navrh_kazdeho_aktera(self):
        for akter in ("claude", "mcp", "chat"):
            t = self.navrh(akter, "create_task_manual", self.ULOHA)
            with povod.s_povodom("relacia", U):
                self.assertTrue(orch.confirm_action(U, t, actor="chat")["ok"], akter)

    def test_06_navrh_bez_aktera_zo_starej_schemy_potvrdi_len_clovek(self):
        t = self.navrh("claude", "create_task_manual", self.ULOHA)
        self.conn.execute("UPDATE chat_proposals SET actor=NULL WHERE token=?", (t,)); self.conn.commit()
        self.assertFalse(orch.confirm_action(U, t, actor="claude")["ok"])
        self.assertTrue(self.caka(t))
        with povod.s_povodom("relacia", U):
            self.assertTrue(orch.confirm_action(U, t, actor="chat")["ok"])

    def test_07_cudzi_pouzivatel_a_vyprsany_navrh_ako_doteraz(self):
        t = self.navrh("claude", "create_task_manual", self.ULOHA)
        self.assertIn("inému", orch.confirm_action(2, t, actor="claude")["error"])
        self.assertTrue(self.caka(t))
        self.conn.execute("UPDATE chat_proposals SET ts='2020-01-01T00:00:00+00:00' WHERE token=?", (t,)); self.conn.commit()
        self.assertIn("vypršal", orch.confirm_action(U, t, actor="claude")["error"])
        self.assertIn("vypršal", orch.confirm_action(U, "neexistuje", actor="claude")["error"])


class Migracia(unittest.TestCase):
    STARA = """CREATE TABLE chat_proposals (
        token TEXT PRIMARY KEY, user_id INTEGER, name TEXT, args TEXT, ts TEXT)"""

    def test_01_stara_schema_a_start_stlpec_pribudne(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_poistka_migracia")
        conn = helpers.init_db_isolated()
        try:
            conn.execute("DROP TABLE chat_proposals")
            conn.execute(self.STARA)
            conn.execute("INSERT INTO chat_proposals(token, user_id, name, args, ts) VALUES ('stary', 1, 'mark_read', '{}', '2026-11-30T10:00:00+00:00')")
            conn.commit()
            self.assertNotIn("actor", db._columns(conn, "chat_proposals"))
        finally:
            conn.close()
        conn = helpers.init_db_isolated()          # štart služby volá init_db
        try:
            self.assertIn("actor", db._columns(conn, "chat_proposals"))
            r = conn.execute("SELECT token, name, actor FROM chat_proposals").fetchall()
            self.assertEqual([(x["token"], x["name"], x["actor"]) for x in r], [("stary", "mark_read", None)], "starý návrh ostáva, aktér je prázdny")
        finally:
            conn.close()
        conn = helpers.init_db_isolated()          # druhý štart: nič sa nepokazí (migrácia sa dá opakovať)
        try:
            self.assertEqual([c[1] for c in conn.execute("PRAGMA table_info(chat_proposals)")].count("actor"), 1)
        finally:
            conn.close()

    def test_03_stara_schema_bez_startu_sluzby_navrh_aj_potvrdenie_funguju(self):
        """Skript centrály beží nad databázou bežiacej služby ešte pred jej reštartom: stĺpec chýba → doplní sa pri prvom návrhu
        (rovnakou migráciou) a režim AUTO (návrh aj potvrdenie tým istým aktérom) funguje bez prerušenia."""
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_poistka_bez_startu")
        conn = helpers.init_db_isolated()
        try:
            conn.execute("DROP TABLE chat_proposals")
            conn.execute(self.STARA)
            conn.execute("INSERT INTO chat_proposals(token, user_id, name, args, ts) VALUES ('stary', 1, 'create_task_manual', ?, ?)",
                         ('{"title": "Starý návrh"}', orch._now()))
            conn.commit()
            r = v6.run_action(conn, U, "create_task_manual", {"title": "Úloha pred reštartom"}, actor="claude-auto")
            conn.commit()
            self.assertTrue(r.get("ok"), r)
            self.assertIn("actor", db._columns(conn, "chat_proposals"))
            self.assertTrue(orch.confirm_action(U, r["proposal"]["token"], actor="claude-auto")["ok"])
            self.assertFalse(orch.confirm_action(U, "stary", actor="claude-auto")["ok"], "návrh bez aktéra potvrdí len človek")
            with povod.s_povodom("relacia", U):
                self.assertTrue(orch.confirm_action(U, "stary", actor="chat")["ok"])
        finally:
            conn.close()

    def test_04_stara_schema_potvrdenie_ako_prve(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_poistka_bez_startu2")
        conn = helpers.init_db_isolated()
        try:
            conn.execute("DROP TABLE chat_proposals")
            conn.execute(self.STARA)
            conn.commit()
        finally:
            conn.close()
        self.assertIn("vypršal", orch.confirm_action(U, "neexistuje", actor="claude")["error"])

    def test_02_nova_databaza_ma_stlpec(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("bezp_poistka_nova")
        conn = helpers.init_db_isolated()
        try:
            self.assertIn("actor", db._columns(conn, "chat_proposals"))
        finally:
            conn.close()


class RezimAutoBezZmeny(tas.Zaklad):
    """Centrála v režime AUTO: auto_send a case_auto_log navrhne aj potvrdí aktér `claude-auto` – bez človeka, ako doteraz."""

    def test_01_auto_send_aktera_claude_auto(self):
        self.rezim("")                                    # odosiela centrála (nie služba sama)
        self.signal(tao._j("odpoved", "Uzávierka bude v piatok."))
        r = ao.navrh(self.conn, tas.U, tas.CID)
        p = v6.run_action(self.conn, tas.U, "auto_send", {"navrh": r["token_navrhu"]}, actor=tas.AUTO)
        self.conn.commit()
        self.assertTrue(p.get("ok"), p)
        self.assertFalse(povod.overeny())
        res = orch.confirm_action(tas.U, p["proposal"]["token"], actor=tas.AUTO)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(self.sent), 1)

    def test_02_auto_send_navrh_centraly_nepotvrdi_iny_akter(self):
        self.rezim("")
        self.signal(tao._j("odpoved", "Uzávierka bude v piatok."))
        r = ao.navrh(self.conn, tas.U, tas.CID)
        p = v6.run_action(self.conn, tas.U, "auto_send", {"navrh": r["token_navrhu"]}, actor=tas.AUTO)
        self.conn.commit()
        self.assertFalse(orch.confirm_action(tas.U, p["proposal"]["token"], actor="mcp")["ok"])
        self.assertEqual(self.sent, [])
        self.assertTrue(orch.confirm_action(tas.U, p["proposal"]["token"], actor=tas.AUTO)["ok"])

    def test_04_vypnutie_auto_centrale_ostava_zapnutie_len_clovek(self):
        """Vypínač („vypni auto“) hranice len zužuje – centrála ho navrhne aj potvrdí; zapnutie potvrdí len človek s overeným pôvodom."""
        p = v6.run_action(self.conn, tas.U, "case_auto_set", {"case_id": tas.CID, "on": False}, actor="claude")
        self.conn.commit()
        self.assertTrue(p.get("ok"), p)
        self.assertFalse(povod.overeny())
        self.assertTrue(orch.confirm_action(tas.U, p["proposal"]["token"], actor="claude")["ok"])
        p = v6.run_action(self.conn, tas.U, "case_auto_set", {"case_id": tas.CID, "on": True}, actor="claude")
        self.conn.commit()
        self.assertTrue(p.get("ok"), p)
        r = orch.confirm_action(tas.U, p["proposal"]["token"], actor="claude")
        self.assertFalse(r["ok"], r)
        with povod.s_povodom("relacia", tas.U):
            self.assertTrue(orch.confirm_action(tas.U, p["proposal"]["token"], actor="chat")["ok"])

    def test_03_case_auto_log_aktera_claude_auto(self):
        p = v6.run_action(self.conn, tas.U, "case_auto_log", {"case_id": tas.CID, "channel": "email", "ref": "<x@example.test>", "summary": "skúška"}, actor=tas.AUTO)
        self.conn.commit()
        self.assertTrue(p.get("ok"), p)
        self.assertTrue(orch.confirm_action(tas.U, p["proposal"]["token"], actor=tas.AUTO)["ok"])


if __name__ == "__main__":
    unittest.main()
