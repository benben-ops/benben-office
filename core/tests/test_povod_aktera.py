"""Overený pôvod aktéra (23. 11. 2026, docs/plans/plan-poistka-overeny-povod-aktera-v1-2026-11-23.md, časť 5): ľudské meno aktéra platí len
so značkou pôvodu (src/modules/povod.py). Dočasná databáza (tests/_tmp/povod*.db), žiadna sieť, žiadny Telegram ani SMTP. Adresy len
testovacie (example.test). Skúšobný server beží v procese testu na voľnom porte tohto počítača."""
import http.client
import importlib.util
import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from tests import helpers
from tests.tg_kanal_pomoc import CHAT, CID, TOKEN, Zaklad
from src.store import db
from src.modules import actions_bulk, api_tokens, auth, case_context, comm_firewall as fw, komunikacia, messages_tg, povod, telegram_in
from src.modules import tg_kanal, tg_kanal_von
from src.api import routes_comm
from src.ai import orchestrator as orch, orchestrator_v6 as v6
from src.pipeline import run

U, H = 1, 3
CUDZI = "cudzi@example.test"
ACC_MAIL = "me@example.test"          # schránka účtu správcu → INTERNE
NEZNAMY_CHAT = "7009999"
ADMIN_CHAT = "7001234"
SKRIPT = os.path.join(helpers.BASE_DIR, "scripts", "claude_case.py")
HOOK_NAVRH = os.path.join(helpers.BASE_DIR, "docs", "navrhy", "hook-comm-firewall-NAVRH-2026-11-23.py")


def _v_inom_vlakne(fn):
    """Spustí fn v novom vlákne a vráti jej výsledok."""
    von = []
    t = threading.Thread(target=lambda: von.append(fn()))
    t.start(); t.join(10)
    return von[0]


class TPovodPoistka(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("povod")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka", "helka@example.test", "x"))
        helpers.seed_account(c, acc_id="acc-pv", user_id=U, email=ACC_MAIL)
        db.set_settings(c, {"notify.telegram_chat_id": ADMIN_CHAT}, U)
        case_context.set_party(c, U, CUDZI, "Cudzí", addresses=[CUDZI, "tg:" + NEZNAMY_CHAT], role="x", actor="test")
        self.rowid = helpers.seed_mail(c, "acc-pv", 11, from_addr=CUDZI, body="ahoj")
        c.commit()
        povod.zrus()
        self.addCleanup(povod.zrus)

    def tearDown(self):
        self.conn.close()

    def _audit(self, action):
        return self.conn.execute("SELECT user_id, actor, target, ok, detail FROM audit_log WHERE action=? ORDER BY id", (action,)).fetchall()

    def _rezim(self, rezim):
        db.set_settings(self.conn, {fw.POVOD_REZIM_KEY: rezim}, U)

    # ── režim ──
    def test_01_predvoleny_rezim_je_zapisuj(self):
        self.assertEqual(db.APP_DEFAULTS[fw.POVOD_REZIM_KEY], "zapisuj")
        self.assertEqual(fw.povod_rezim(self.conn), "zapisuj")
        self._rezim("nezmysel")
        self.assertEqual(fw.povod_rezim(self.conn), "zapisuj")              # neplatná hodnota nič nezastaví
        self.assertEqual(fw.HUMAN_ACTORS, ("ui", "chat", "telegram", "owner"))

    # ── check: ľudské meno bez značky ──
    def test_02_zapisuj_bez_znacky_povolene_a_zaznam(self):
        for akter in fw.HUMAN_ACTORS:
            r = fw.check(self.conn, akter, "email", CUDZI, action="send_reply")
            self.assertEqual((r["allowed"], r["group"], r["reason"]), (True, "ADMIN", "ľudský používateľ (UI)"))   # rozhodnutie ako pred zmenou
        z = self._audit(fw.AUDIT_POVOD)
        self.assertEqual(len(z), 4); self.assertEqual([x["actor"] for x in z], list(fw.HUMAN_ACTORS))
        self.assertEqual(z[0]["target"], "c…@example.test"); self.assertEqual(z[0]["ok"], 0)
        self.assertIn("akter=ui akcia=send_reply kanal=email adresat=c…@example.test stage=vykonanie vysledok=bolo_by_zamietnute rezim=zapisuj dovod=", z[0]["detail"])
        self.assertNotIn(CUDZI, " ".join(x["detail"] for x in z))            # adresát len skrátene
        a = self._audit(fw.ALLOW)
        self.assertEqual(len(a), 4); self.assertIn("skupina=ADMIN", a[0]["detail"]); self.assertEqual(self._audit(fw.DENY), [])
        r = fw.check(self.conn, "ui", "email", ACC_MAIL)                     # adresát, ktorého by pravidlá pustili
        self.assertEqual(r["group"], "ADMIN")
        self.assertIn("vysledok=povolene_pravidlami", self._audit(fw.AUDIT_POVOD)[-1]["detail"])
        self.assertEqual(self._audit(fw.AUDIT_POVOD)[-1]["ok"], 1)

    def test_03_zapisuj_chyba_posudenia_nic_nezastavi(self):
        with mock.patch.object(fw, "_decide", side_effect=RuntimeError("x")):
            r = fw.check(self.conn, "chat", "email", CUDZI)
        self.assertTrue(r["allowed"]); self.assertEqual(r["group"], "ADMIN")
        self.assertIn("vysledok=chyba", self._audit(fw.AUDIT_POVOD)[-1]["detail"])
        r = fw.check(self.conn, "ui", "fax", CUDZI)                          # neznámy kanál: človek bol povolený aj doteraz
        self.assertTrue(r["allowed"])
        self.assertIn("vysledok=bolo_by_zamietnute", self._audit(fw.AUDIT_POVOD)[-1]["detail"])

    def test_04_vynucuj_bez_znacky_zamietnute_neznamemu(self):
        self._rezim("vynucuj")
        for akter in fw.HUMAN_ACTORS:
            r = fw.check(self.conn, akter, "email", CUDZI, action="send_reply")
            self.assertFalse(r["allowed"], akter); self.assertIsNone(r["group"])
            self.assertIn(f"neoverený pôvod aktéra {akter}", r["reason"]); self.assertIn("nie je v žiadnej povolenej skupine", r["reason"])
        self.assertEqual(len(self._audit(fw.DENY)), 4)
        z = self._audit(fw.AUDIT_POVOD)
        self.assertEqual(len(z), 4); self.assertIn("vysledok=zamietnute rezim=vynucuj", z[0]["detail"])
        r = fw.check(self.conn, "ui", "email", ACC_MAIL)                     # pravidlá platia ako pri AI: interný adresát prejde
        self.assertEqual((r["allowed"], r["group"]), (True, "INTERNE"))
        r = fw.check(self.conn, "ui", "tg", NEZNAMY_CHAT, action="tg_send")
        self.assertFalse(r["allowed"])
        self.assertFalse(fw.check(self.conn, "ui", "email", "")["allowed"])   # bez adresáta
        with mock.patch.object(fw, "groups", side_effect=ValueError("neplatná konfigurácia")):
            self.assertFalse(fw.check(self.conn, "ui", "email", CUDZI)["allowed"])

    def test_05_so_znackou_povolene_ako_doteraz(self):
        for rezim in ("zapisuj", "vynucuj"):
            self._rezim(rezim)
            for akter in fw.HUMAN_ACTORS:
                with povod.s_povodom("relacia", U):
                    r = fw.check(self.conn, akter, "email", CUDZI, action="send_reply")
                self.assertEqual((r["allowed"], r["group"], r["reason"]), (True, "ADMIN", "ľudský používateľ (UI)"), (rezim, akter))
        self.assertEqual(self._audit(fw.AUDIT_POVOD), [])
        self.assertFalse(povod.overeny())                                    # po bloku značka neostala
        with povod.s_povodom("relacia", U):                                  # značka nerobí človeka z AI
            self.assertFalse(fw.check(self.conn, "claude", "email", CUDZI)["allowed"])
            self.assertFalse(fw.check(self.conn, "mcp", "email", CUDZI)["allowed"])

    def test_06_orchestrator_navrh_aj_vykonanie(self):
        self._rezim("vynucuj")
        args = {"rowid": self.rowid, "body": "odpoveď"}
        r = v6.run_action(self.conn, U, "send_reply", dict(args), actor="chat")
        self.assertFalse(r["ok"]); self.assertIn("firewall: neoverený pôvod aktéra chat", r["error"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM chat_proposals").fetchone()[0], 0)
        with povod.s_povodom("relacia", U):
            r = v6.run_action(self.conn, U, "send_reply", dict(args), actor="chat")
        self.assertTrue(r["ok"], r); self.conn.commit()
        res = orch.confirm_action(U, r["proposal"]["token"], actor="chat")   # potvrdenie mimo overenej požiadavky
        self.assertFalse(res["ok"]); self.assertIn("neoverený pôvod aktéra chat", res["error"])

    # ── vlákna ──
    def test_07_znacka_sa_neprenasa_medzi_vlaknami(self):
        stav = {}

        def prve():
            povod.ludsky_povod("relacia", U)
            stav["prve"] = povod.text()
            stav["dieta"] = _v_inom_vlakne(povod.text)                       # vlákno spustené z vlákna so značkou
            stav["obalene"] = _v_inom_vlakne(povod.vlakno(povod.text))       # hromadný úkon: značka výslovne
            stav["bez"] = _v_inom_vlakne(povod.bez(povod.text))
        t = threading.Thread(target=prve); t.start(); t.join(10)
        stav["druhe"] = _v_inom_vlakne(povod.text)                           # ďalšie vlákno po skončení prvého
        self.assertEqual(stav, {"prve": "relacia:1", "dieta": None, "obalene": "relacia:1", "bez": None, "druhe": None})
        self.assertIsNone(povod.aktualny())                                  # ani hlavné vlákno testu
        self.assertIsNone(_v_inom_vlakne(povod.vlakno(povod.text)))          # obal bez značky ju nevyrobí
        self.assertRaises(ValueError, povod.ludsky_povod, "vymysleny", U)
        self.assertRaises(ValueError, povod.ludsky_povod, "relacia", "abc")

    def test_08_poziadavka_zacina_a_konci_bez_znacky(self):
        from src.api import app as app_mod
        h = app_mod.Handler.__new__(app_mod.Handler)
        videne = []
        povod.ludsky_povod("relacia", U)                                     # zvyšok po predošlej požiadavke toho istého vlákna

        def obsluha(self_):
            videne.append(povod.text())
            povod.ludsky_povod("relacia", 7)                                 # požiadavka si značku nastavila
        with mock.patch.object(BaseHTTPRequestHandler, "handle_one_request", obsluha):
            h.handle_one_request()
        self.assertEqual(videne, [None]); self.assertIsNone(povod.aktualny())

    # ── doručenie z fronty ──
    def test_09_over_dorucenie(self):
        ok, d = fw.over_dorucenie(self.conn, U, NEZNAMY_CHAT, "ui")
        self.assertEqual((ok, d), (True, ""))                                # zapisuj: ako doteraz
        z = self._audit(fw.AUDIT_POVOD)
        self.assertEqual(len(z), 1); self.assertIn("stage=dorucenie vysledok=bolo_by_zamietnute rezim=zapisuj dovod=chat nepatrí osobe ani správcovi", z[0]["detail"])
        self.assertEqual(z[0]["target"], "…9999"); self.assertEqual(self._audit(fw.DENY), [])
        self._rezim("vynucuj")
        ok, d = fw.over_dorucenie(self.conn, U, NEZNAMY_CHAT, "ui")
        self.assertFalse(ok); self.assertEqual(d, "neoverený pôvod aktéra ui: chat nepatrí osobe ani správcovi")
        self.assertEqual(len(self._audit(fw.DENY)), 1); self.assertIn("stage=dorucenie", self._audit(fw.DENY)[0]["detail"])
        self.assertEqual(fw.over_dorucenie(self.conn, U, ADMIN_CHAT, "ui"), (True, ""))                  # chat správcu pustia pravidlá
        n = len(self._audit(fw.AUDIT_POVOD))
        self.assertEqual(fw.over_dorucenie(self.conn, U, NEZNAMY_CHAT, "ui", povod_polozky="relacia:1"), (True, ""))   # značka uložená pri zaradení
        with povod.s_povodom("relacia", U):
            self.assertEqual(fw.over_dorucenie(self.conn, U, NEZNAMY_CHAT, "ui"), (True, ""))            # oznam z obrazovky v tej istej požiadavke
        self.assertEqual(len(self._audit(fw.AUDIT_POVOD)), n)
        self.assertFalse(fw.over_dorucenie(self.conn, U, NEZNAMY_CHAT, "claude", povod_polozky="relacia:1")[0])   # AI značka nepomôže

    # ── ručný zápis ──
    def test_10_zapis_human(self):
        with povod.s_povodom("relacia", U):
            fw.zapis_human(self.conn, U, "email", CUDZI, 0, "send_reply")
        self.assertEqual(len(self._audit(fw.AUDIT_HUMAN)), 1); self.assertEqual(self._audit(fw.AUDIT_POVOD), [])
        fw.zapis_human(self.conn, U, "email", CUDZI, 0, "send_reply")        # mimo overenej požiadavky: zápis ostáva + upozornenie
        self.assertEqual(len(self._audit(fw.AUDIT_HUMAN)), 2)
        z = self._audit(fw.AUDIT_POVOD)
        self.assertEqual(len(z), 1); self.assertIn("stage=zapis vysledok=bez_znacky", z[0]["detail"]); self.assertNotIn(CUDZI, z[0]["detail"])

    # ── prepínač ──
    def test_11_prepnutie_rezimu(self):
        with self.assertRaises(ValueError) as cm:
            fw.povod_rezim_set(self.conn, U, "vynucuj", "claude")
        self.assertIn("len správca z obrazovky", str(cm.exception)); self.assertEqual(fw.povod_rezim(self.conn), "zapisuj")
        self.assertRaises(ValueError, fw.povod_rezim_set, self.conn, U, "hocico", "ui")
        with povod.s_povodom("relacia", U):
            self.assertEqual(fw.povod_rezim_set(self.conn, U, "vynucuj", "chat"), {"rezim": "vynucuj", "predtym": "zapisuj", "zmenene": True})
        self.assertEqual(fw.povod_rezim(self.conn), "vynucuj")
        a = self._audit(fw.AUDIT_POVOD_REZIM)
        self.assertEqual(len(a), 1); self.assertEqual((a[0]["actor"], a[0]["detail"]), ("chat", "zapisuj → vynucuj"))
        self.assertEqual(fw.povod_rezim_set(self.conn, U, "zapisuj", "claude")["zmenene"], True)   # návrat nepotrebuje značku (okamžitý návrat)
        self.assertEqual(fw.povod_rezim_set(self.conn, U, "zapisuj", "claude")["zmenene"], False)
        self.assertEqual(len(self._audit(fw.AUDIT_POVOD_REZIM)), 2)

    def test_12_akcia_spravcu(self):
        self.assertIn("comm_povod_rezim_set", orch.ALLOWED_ACTIONS)
        # O6 (30. 11. 2026): akciu meniacu hranice poistky bez overeného pôvodu nevykoná žiadny aktér (kontrola v confirm_action, pred akciou samou)
        for akter, chyba in (("claude", "overeným pôvodom"), ("claude-auto", "overeným pôvodom")):
            p = v6.run_action(self.conn, U, "comm_povod_rezim_set", {"rezim": "vynucuj"}, actor=akter); self.conn.commit()
            self.assertTrue(p["ok"], p)
            res = orch.confirm_action(U, p["proposal"]["token"], actor=akter)
            self.assertFalse(res["ok"]); self.assertIn(chyba, res["error"])
        self.assertFalse(v6.run_action(self.conn, H, "comm_povod_rezim_set", {"rezim": "vynucuj"}, actor="chat")["ok"])   # nesprávca
        self.assertFalse(v6.run_action(self.conn, U, "comm_povod_rezim_set", {"rezim": "inak"}, actor="chat")["ok"])
        self.assertEqual(fw.povod_rezim(self.conn), "zapisuj")
        with povod.s_povodom("relacia", U):
            p = v6.run_action(self.conn, U, "comm_povod_rezim_set", {"rezim": "vynucuj"}, actor="chat"); self.conn.commit()
            res = orch.confirm_action(U, p["proposal"]["token"], actor="chat")
        self.assertTrue(res["ok"], res); self.assertEqual(fw.povod_rezim(self.conn), "vynucuj")

    # ── Telegram príkazy ──
    def test_13_prikaz_telegramu_nesie_znacku(self):
        videne = []
        sprava = lambda chat: {"message": {"chat": {"id": chat}, "from": {"id": chat}, "text": "pomoc"}}   # noqa: E731
        with mock.patch.object(telegram_in, "handle_text", lambda conn, uid, text: videne.append((uid, povod.text())) or "ok"):
            self.assertEqual(telegram_in.process_update(self.conn, sprava(ADMIN_CHAT)), (ADMIN_CHAT, "ok"))
            self.assertIsNone(telegram_in.process_update(self.conn, sprava("1000000077")))    # cudzí chat: bez spracovania
        self.assertEqual(videne, [(U, "telegram:1")]); self.assertIsNone(povod.aktualny())
        self._rezim("vynucuj")                                                                 # príkaz z overeného chatu prejde poistkou ako človek
        with mock.patch.object(telegram_in, "handle_text", lambda conn, uid, text: fw.check(conn, telegram_in.ACTOR, "email", CUDZI)["group"]):
            self.assertEqual(telegram_in.process_update(self.conn, sprava(ADMIN_CHAT)), (ADMIN_CHAT, "ADMIN"))

    # ── prehľad pre obrazovku ──
    def test_14_prehlad_v_stave_poistky(self):
        fw.check(self.conn, "ui", "email", CUDZI, action="forward", stage="navrh")
        s = routes_comm.stav(self.conn, U)
        self.assertEqual(s["povod"]["rezim"], "zapisuj")
        z = s["povod"]["zaznamy"]
        self.assertEqual(len(z), 1)
        self.assertEqual({k: z[0][k] for k in ("akter", "akcia", "kanal", "adresat", "stage", "vysledok")},
                         {"akter": "ui", "akcia": "forward", "kanal": "email", "adresat": "c…@example.test", "stage": "navrh", "vysledok": "bolo_by_zamietnute"})
        self.assertIn("nie je v žiadnej povolenej skupine", z[0]["dovod"]); self.assertNotIn(CUDZI, json.dumps(s["povod"], ensure_ascii=False))
        js = open(os.path.join(helpers.BASE_DIR, "ui", "policy.js"), encoding="utf-8").read()
        self.assertIn("data-comm-povod", js); self.assertIn("comm_povod_rezim_set", js); self.assertIn("COMM.povod", js)


class TPovodFronta(Zaklad):
    """Správa z obrazovky do Telegramu: značka sa uloží pri zaradení, doručuje iné vlákno."""
    DB = "povod_fronta"

    def setUp(self):
        super().setUp()
        povod.zrus()
        self.addCleanup(povod.zrus)
        komunikacia.nastav_opravnenie(self.conn, U, self.osoba, "test", "odoslanie", 0)    # pravidlá by AI nepustili
        db.set_settings(self.conn, {fw.POVOD_REZIM_KEY: "vynucuj"}, U)
        self.conn.commit()
        self.zapni()
        tg_kanal._token = TOKEN; tg_kanal._state["stav"] = "bezi"

    def _meta(self, oid):
        r = self.conn.execute("SELECT m.meta FROM tg_outbox o JOIN msg_messages m ON m.id=o.msg_id WHERE o.id=?", (oid,)).fetchone()
        return json.loads(r["meta"])

    def test_znacka_pri_zaradeni_a_dorucenie(self):
        with povod.s_povodom("relacia", U):
            clovek = messages_tg.send(self.conn, U, CID, "od človeka", actor="ui")["outbox_id"]
            ai = messages_tg.send(self.conn, U, CID, "od AI", actor="claude")["outbox_id"]      # značka požiadavky sa k AI neuloží
        podvrh = messages_tg.send(self.conn, U, CID, "meno bez pôvodu", actor="ui")["outbox_id"]
        self.conn.commit()
        self.assertEqual(self._meta(clovek)["povod"], "relacia:1"); self.assertNotIn("povod", self._meta(ai)); self.assertNotIn("povod", self._meta(podvrh))
        self.assertEqual((tg_kanal_von._povod(self.conn, clovek), tg_kanal_von._povod(self.conn, podvrh)), ("relacia:1", None))
        self.assertEqual(_v_inom_vlakne(lambda: self._krok()), 1)            # doručuje vlákno bez značky
        self.assertEqual([p["text"] for m, p in self.tg.calls if m.startswith("send")], ["od človeka"])
        chyby = {r["id"]: r["error"] for r in self.conn.execute("SELECT id, error FROM tg_outbox WHERE sent_at IS NULL")}
        self.assertIn("neoverený pôvod aktéra ui", chyby[podvrh]); self.assertIn("vypnuté odoslanie", chyby[ai])

    def _krok(self):
        c = db.get_conn()
        try:
            return tg_kanal_von.krok(c, TOKEN)
        finally:
            c.close()

    def test_zapisuj_dorucenie_ako_doteraz(self):
        db.set_settings(self.conn, {fw.POVOD_REZIM_KEY: "zapisuj"}, U)
        messages_tg.send(self.conn, U, CID, "meno bez pôvodu", actor="ui"); self.conn.commit()
        self.assertEqual(tg_kanal_von.krok(self.conn, TOKEN), 1)
        z = self.conn.execute("SELECT detail FROM audit_log WHERE action=?", (fw.AUDIT_POVOD,)).fetchall()
        self.assertEqual(len(z), 1); self.assertIn("vysledok=bolo_by_zamietnute rezim=zapisuj", z[0]["detail"])


class TPovodHttp(unittest.TestCase):
    """Skutočná obsluha HTTP v procese testu: značku dostane len relácia prehliadača, hromadný úkon ju nesie do vlákna na pozadí."""

    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("povod_http")
        self.conn = helpers.init_db_isolated()
        c = self.conn
        c.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (U, "msg"))
        db.set_settings(c, {"notify.telegram_chat_id": ADMIN_CHAT, fw.POVOD_REZIM_KEY: "vynucuj"}, U)
        case_context.set_party(c, U, CUDZI, "Cudzí", addresses=[CUDZI, "tg:" + NEZNAMY_CHAT], role="x", actor="test")
        db.upsert_case(c, CUDZI, {"kind": "email", "title": "Cudzí", "watched": 1}, user_id=U)
        self.sid = auth.create_session(c, U)
        self.token = api_tokens.create(c, U, "povod-test", ["read", "write"])["token"]
        c.commit()
        from src.api import app as app_mod
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        povod.zrus()

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        self.conn.close()

    def req(self, method, path, body=None, sid=None, token=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdr = {"Origin": "http://127.0.0.1:%d" % self.port, "Content-Type": "application/json"}
        if sid:
            hdr["Cookie"] = "sid=" + sid
        if token:
            hdr["Authorization"] = "Bearer " + token
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdr)
        r = c.getresponse(); data = r.read(); c.close()
        return r.status, json.loads(data)

    def test_01_znacka_len_z_relacie(self):
        with mock.patch.object(routes_comm, "stav", lambda conn, uid: {"ok": True, "videne": povod.text()}):
            self.assertEqual(self.req("GET", "/api/comm/stav", sid=self.sid), (200, {"ok": True, "videne": "relacia:1"}))
            self.assertEqual(self.req("GET", "/api/comm/stav", token=self.token), (200, {"ok": True, "videne": None}))   # API token nie je človek
            self.assertEqual(self.req("GET", "/api/comm/stav", sid="neplatny-kluc")[0], 401)
            self.assertEqual(self.req("GET", "/api/comm/stav", sid=self.sid)[1]["videne"], "relacia:1")
        self.assertIsNone(povod.aktualny())

    def test_02_obrazovka_vo_vynucuj_prejde_token_nie(self):
        args = {"case_id": CUDZI, "text": "ahoj"}
        kod, r = self.req("POST", "/api/chat/action", {"name": "tg_send", "args": args}, sid=self.sid)
        self.assertEqual((kod, r["ok"]), (200, True), r)                     # človek z obrazovky: poistka ho neobmedzuje ani po vynútení
        kod, r = self.req("POST", "/api/chat/action", {"name": "tg_send", "args": args}, token=self.token)
        self.assertEqual(kod, 400); self.assertIn("firewall", r["error"])     # token = aktér mcp, pravidlá ako doteraz
        z = self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action=?", (fw.AUDIT_POVOD,)).fetchone()[0]
        self.assertEqual(z, 0)                                               # žiadna ľudská cesta bez značky

    def test_03_prepinac_z_obrazovky(self):
        db.set_settings(self.conn, {fw.POVOD_REZIM_KEY: "zapisuj"}, U)
        for rezim in ("vynucuj", "zapisuj"):
            kod, r = self.req("POST", "/api/chat/action", {"name": "comm_povod_rezim_set", "args": {"rezim": rezim}}, sid=self.sid)
            self.assertEqual((kod, r["ok"]), (200, True), r)
            kod, c = self.req("POST", "/api/chat/confirm", {"token": r["proposal"]["token"]}, sid=self.sid)
            self.assertEqual((kod, c["ok"]), (200, True), c)
            kod, s = self.req("GET", "/api/comm/stav", sid=self.sid)
            self.assertEqual(s["povod"]["rezim"], rezim)
        kod, r = self.req("POST", "/api/chat/action", {"name": "comm_povod_rezim_set", "args": {"rezim": "vynucuj"}}, token=self.token)
        kod, c = self.req("POST", "/api/chat/confirm", {"token": r["proposal"]["token"]}, token=self.token)
        self.assertFalse(c["ok"]); self.assertIn("overeným pôvodom", c["error"])       # cez token sa vynútenie zapnúť nedá (O6: kontrola pri potvrdení)

    def test_04_hromadna_akcia_nesie_znacku_stiahnutie_nie(self):
        videne, hotovo = {}, threading.Event()

        def zachyt(meno, posledny=False):
            def fn(*a, **kw):
                videne[meno] = povod.text()
                if posledny:
                    hotovo.set()
                return {"ok": True, "affected": 0, "applied": [], "failed": []}
            return fn
        with mock.patch.object(run, "run_empty_trash", zachyt("kos")), mock.patch.object(run, "run_batch_approve", zachyt("schvalit")), \
                mock.patch.object(run, "run_fetch", zachyt("stiahnutie")), mock.patch.object(actions_bulk, "run_action", zachyt("hromadne", True)):
            for cesta, telo in (("/api/empty_trash", {}), ("/api/batch_approve", {}), ("/api/fetch", {}), ("/api/batch", {"action": "archive", "ids": [1]})):
                kod, r = self.req("POST", cesta, telo, sid=self.sid)
                self.assertEqual((kod, r.get("ok")), (200, True), (cesta, r))
            self.assertTrue(hotovo.wait(10))
            for _ in range(100):
                if len(videne) == 4:
                    break
                threading.Event().wait(0.05)
        self.assertEqual(videne, {"kos": "relacia:1", "schvalit": "relacia:1", "stiahnutie": None, "hromadne": "relacia:1"})

    def test_05_sprava_z_obrazovky_do_telegramu_uklada_znacku(self):
        tid = self.conn.execute("SELECT id FROM msg_threads WHERE case_id=?", (CUDZI,)).fetchone()
        if not tid:
            from src.modules import messages_mail
            tid = messages_mail.case_thread(self.conn, U, CUDZI, "email"); self.conn.commit()
        else:
            tid = tid["id"]
        kod, r = self.req("POST", "/api/msg/send", {"thread_id": tid, "body": "z obrazovky", "channel": "telegram", "force": True}, sid=self.sid)
        self.assertEqual((kod, r.get("ok")), (200, True), r)
        self.assertEqual(tg_kanal_von._povod(self.conn, r["outbox_id"]), "relacia:1")
        self.assertEqual(fw.over_dorucenie(self.conn, U, NEZNAMY_CHAT, "ui", povod_polozky=tg_kanal_von._povod(self.conn, r["outbox_id"])), (True, ""))
        z = self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action=?", (fw.AUDIT_POVOD,)).fetchone()[0]
        self.assertEqual(z, 0)                                               # ani zápis ručného odoslania nie je „bez značky“


class TSkriptCentraly(unittest.TestCase):
    """scripts/claude_case.py prijme len mená aktéra claude a claude-auto (aj z prostredia)."""

    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db("povod_skript")
        self.conn = helpers.init_db_isolated()
        self.conn.execute("UPDATE users SET role='admin' WHERE id=1")
        case_context.set_party(self.conn, U, CUDZI, "Cudzí", addresses=[CUDZI, "tg:" + NEZNAMY_CHAT], role="x", actor="test")
        self.conn.commit()
        self.env = {k: v for k, v in os.environ.items() if k != "V6_ACTOR"}
        self.env.update(V6_DB_PATH=self.db_path, OFFICE_AI_NOTIFY="0")

    def tearDown(self):
        self.conn.close()

    def _skript(self, *prikaz, env=None):
        return subprocess.run([sys.executable, SKRIPT, *prikaz], capture_output=True, text=True, timeout=60, env=env or self.env, cwd=helpers.BASE_DIR)

    def test_cudzie_meno_konci_chybou_a_nic_sa_nenavrhne(self):
        args = json.dumps({"case_id": CUDZI, "text": "ahoj"})
        for meno in ("ui", "chat", "telegram", "owner", "hocikto", "UI", "claude ", "claude-mcp", "mcp", "system", ""):
            for von in (self._skript("--actor", meno, "act", "tg_send", args), self._skript("act", "tg_send", args, env=dict(self.env, V6_ACTOR=meno)),
                        self._skript("--actor", meno, "actions"), self._skript("--actor", meno, "confirm", "x")):
                self.assertEqual(von.returncode, 2, (meno, von.stdout, von.stderr)); self.assertIn("nie je povolený", von.stdout)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM chat_proposals").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action IN (?,?)", (fw.ALLOW, fw.DENY)).fetchone()[0], 0)

    def test_povolene_mena_idu_cez_pravidla(self):
        args = json.dumps({"case_id": CUDZI, "text": "ahoj"})
        for prikaz, env in ((["--actor", "claude"], self.env), (["--actor", "claude-auto"], self.env), ([], self.env), ([], dict(self.env, V6_ACTOR="claude-auto"))):
            von = self._skript(*prikaz, "act", "tg_send", args, env=env)
            self.assertEqual(von.returncode, 1, von.stdout + von.stderr); self.assertIn("firewall", von.stdout)   # cudzí adresát: zamietne poistka, nie meno
            self.assertEqual(self._skript(*prikaz, "actions", env=env).returncode, 0)
        a = self.conn.execute("SELECT actor FROM audit_log WHERE action=? ORDER BY id", (fw.DENY,)).fetchall()
        self.assertEqual([r["actor"] for r in a], ["claude", "claude-auto", "claude", "claude-auto"])
        von = self._skript("--actor", "sluzba-auto", "actions")
        self.assertEqual(von.returncode, 2); self.assertIn("vyhradený pre službu", von.stdout)               # pôvodná veta ostáva


@unittest.skipUnless(os.path.exists(HOOK_NAVRH), "návrh hooku je len v zdroji (v produkte ide hotový hook cez časť poistka)")
class THookNavrh(unittest.TestCase):
    """Návrh novej verzie hooku centrály (docs/navrhy; ostrý hook mení len správca): príkaz s cudzím menom aktéra sa zamietne."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("hook_navrh", HOOK_NAVRH)
        cls.hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.hook)

    def test_cudzie_meno_sa_zamietne(self):
        h, cc = self.hook, "python3 -I /opt/aplikacia/scripts/claude_case.py"
        for prikaz in (f"{cc} --actor ui act send_reply '{{\"rowid\": 1}}'", f"V6_ACTOR=ui {cc} act send_reply '{{\"rowid\": 1}}'",
                       f"{cc} --actor ui confirm abc", f"{cc} --actor chat read helka", f"V6_ACTOR=owner {cc} actions",
                       f"export V6_ACTOR=ui && {cc} act tg_send '{{\"case_id\": \"x\", \"text\": \"y\"}}'", f"env V6_ACTOR=telegram {cc} confirm abc",
                       f"cd /tmp; {cc} --actor hocikto act msg_send '{{\"thread_id\": 1, \"body\": \"x\"}}'", f"V6_ACTOR= {cc} actions",
                       f"V6_ACTOR=$MENO {cc} confirm abc"):
            with self.assertRaises(h.HookError, msg=prikaz) as cm:
                h.parse_bash(prikaz)
            self.assertIn("nie je povolený", str(cm.exception))

    def test_povolene_mena_bez_zmeny(self):
        h, cc = self.hook, "python3 -I /opt/aplikacia/scripts/claude_case.py"
        self.assertIsNone(h.parse_bash("ls -la /tmp"))                                              # príkaz bez skriptu hook nezaujíma
        self.assertEqual(h.parse_bash(f"{cc} --actor claude-auto confirm abc"), [])
        self.assertEqual(h.parse_bash(f"V6_ACTOR=claude-auto {cc} read helka"), [])
        r = h.parse_bash(f"{cc} --actor claude-auto act send_reply '{{\"rowid\": 5, \"to_addr\": \"a@example.test\"}}'")
        self.assertEqual([(x["actor"], x["action"], x["to"]) for x in r], [("claude-auto", "send_reply", ["a@example.test"])])
        r = h.parse_bash(f"{cc} act tg_send '{{\"case_id\": \"x\", \"text\": \"y\"}}'")
        self.assertEqual([(x["actor"], x["channel"]) for x in r], [("claude", "tg")])


if __name__ == "__main__":
    unittest.main()
