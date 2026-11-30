"""Krok 3 centrály (18. 11. 2026) – nastavenie auto.odosiela (src/modules/auto_rezim.py), prepínač na karte Nastavenia › Centrála
(POST /api/centrala {action: auto_odosiela}) a aktér služby `sluzba-auto`: nedá sa použiť zvonka a posudzuje sa ako claude-auto.
Bez siete: motor, SMTP a upozornenia nahrádza príprava z tests/test_auto_odpoved.py; skript claude_case.py beží nad dočasnou databázou."""
import json
import os
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers, test_auto_odpoved as tao, test_auto_sluzba as tas   # noqa: E402
from src.store import db   # noqa: E402
from src.ai import actions_comm, actions_kanaly, actions_osoby, actions_tg_kanal, orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.api import routes_centrala   # noqa: E402
from src.modules import audit, auto_odpoved as ao, auto_rezim, auto_sluzba, case_auto, centrala, komunikacia as km, messages_tg   # noqa: E402

U, CID, AUTO, SL = tas.U, tas.CID, tas.AUTO, tas.SL


class _H:
    def __init__(self, role):
        self._u, self.out = {"id": 1, "name": "t", "email": "t@x", "role": role}, None

    def _auth_user(self):
        return self._u

    def post(self, payload):
        assert routes_centrala.handle_post(self, "/api/centrala", payload)
        return self.out

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, json.loads(body) if body else None)


class TPrepinac(tas.Zaklad):
    def test_nespravca_neplatna_hodnota_zmena_audit(self):
        self.rezim("")
        kod, d = _H("user").post({"action": "auto_odosiela", "hodnota": "sluzba"})
        self.assertEqual((kod, d["ok"]), (403, False)); self.assertEqual(auto_rezim.rezim(self.conn)[0], "centrala")
        for zle in ("hocico", "", None, "SLUZBA "):
            kod, d = _H("admin").post({"action": "auto_odosiela", "hodnota": zle})
            self.assertEqual((kod, d["ok"]), (200, True) if zle == "SLUZBA " else (400, False), zle)
        self.assertEqual(auto_rezim.rezim(self.conn), ("sluzba", None))        # „SLUZBA “ = platná hodnota po úprave zápisu
        kod, d = _H("admin").post({"action": "auto_odosiela", "hodnota": "nasucho"})
        self.assertEqual((kod, d["zmenene"], d["auto"]["rezim"], d["auto"]["chyba"]), (200, {"stara": "sluzba", "nova": "nasucho"}, "nasucho", None))
        self.assertEqual([r["id"] for r in d["auto"]["rezimy"]], list(auto_rezim.REZIMY))
        z = self._audit(auto_rezim.AUDIT_ZMENA)
        self.assertEqual([(a["actor"], a["target"], a["detail"]) for a in z], [("ui", auto_rezim.KEY, "centrala → sluzba"), ("ui", auto_rezim.KEY, "sluzba → nasucho")])
        self.assertEqual(self.conn.execute("SELECT value FROM settings WHERE user_id=1 AND key=?", (auto_rezim.KEY,)).fetchone()["value"], "nasucho")
        self.assertEqual(_H("admin").post({"action": "ine"})[0], 400)

    def test_karta_chyba_hodnoty_a_posledne_odoslania(self):
        self.signal(tao._j("odpoved", "Uzávierka bude v piatok."))
        auto_sluzba.spracuj(CID, U)
        km.nastav_osobu(self.conn, U, self.helka, "test", auto=0); self.conn.commit()
        self.signal(); auto_sluzba.spracuj(CID, U)
        a = centrala.prehlad()["auto"]
        self.assertEqual((a["rezim"], a["chyba"]), ("sluzba", None))
        self.assertEqual([(p["vysledok"], p["typ"], p["kanal"], p["osoba"]) for p in a["posledne"]],
                         [("zamietnuté", "nepovolene", "-", "helka"), ("odoslané", "odpoved", "email", "helka")])
        self.assertEqual([p["vysledok_ok"] for p in a["posledne"]], [False, True])   # 22. 11. 2026: obrazovka farbí riadok podľa príznaku, nie podľa textu
        self.assertIn("príznak auto", a["posledne"][0]["dovod"])
        von = json.dumps(a, ensure_ascii=False)
        self.assertNotIn(CID, von); self.assertNotIn("Uzávierka", von); self.assertNotIn(tao.TAJNE, von)   # bez adries a textov
        self.rezim("zle-nastavene")
        a = centrala.prehlad()["auto"]
        self.assertEqual(a["rezim"], "centrala"); self.assertIn("neznámu hodnotu", a["chyba"])              # chybu ukáže karta
        ui = lambda f: pathlib.Path(db.BASE_DIR, "ui", f).read_text(encoding="utf-8")   # noqa: E731
        js = ui("centrala.js")
        self.assertIn("auto_odosiela", js); self.assertIn("Automatické odpovede", js); self.assertNotIn("style=", js)
        self.assertIn(".cen-rezimy", ui("styles.css"))


class TAkterSluzby(tas.Zaklad):
    def test_zvonka_sa_neda_pouzit(self):
        self.signal()
        r = ao.navrh(self.conn, U, CID)
        for akter in (SL, "Sluzba-Auto", " sluzba-auto "):
            for meno, args in (("auto_send", {"navrh": r["token_navrhu"]}), ("auto_draft", {"case_id": CID}), ("tg_send", {"case_id": tao.ZIAK, "text": "x"})):
                res = v6.run_action(self.conn, U, meno, args, actor=akter)
                self.assertFalse(res["ok"]); self.assertIn("vyhradený pre službu", res["error"])
        p = v6.run_action(self.conn, U, "auto_send", {"navrh": r["token_navrhu"]}, actor=AUTO)
        self.conn.commit()
        res = orch.confirm_action(U, p["proposal"]["token"], actor=SL)
        self.assertFalse(res["ok"]); self.assertIn("vyhradený pre službu", res["error"]); self.assertEqual(self.sent, [])
        self.assertTrue(orch.confirm_action(U, p["proposal"]["token"], actor=AUTO)["ok"])                  # pokus cudzieho aktéra návrh nespálil
        env = dict(os.environ, V6_DB_PATH=os.path.join(helpers.TMP_DIR, "autorezim-skript.db"), OFFICE_AI_NOTIFY="0")   # skript skončí pred prácou s databázou
        skript = os.path.join(db.BASE_DIR, "scripts", "claude_case.py")
        for prikaz, e in ((["--actor", SL, "actions"], env), (["actions"], dict(env, V6_ACTOR=SL))):
            out = subprocess.run([sys.executable, skript, *prikaz], capture_output=True, text=True, timeout=60, env=e, cwd=db.BASE_DIR)
            self.assertEqual(out.returncode, 2, out.stderr); self.assertIn("vyhradený pre službu", out.stdout)

    def test_posudzuje_sa_ako_claude_auto(self):
        self.assertEqual(case_auto.ACTORS, (AUTO, SL)); self.assertEqual(orch.VYHRADENI_AKTERI, (SL,))
        for modul in (actions_comm, actions_kanaly, actions_osoby, actions_tg_kanal):                      # zmeny nastavení: zakázané rovnako
            self.assertEqual(modul.AI_AUTO_ACTORS, (AUTO, SL))
        audit.log(self.conn, U, SL, "auto_reply", CID, None, ok=True, detail="email x")
        audit.log(self.conn, U, AUTO, "auto_reply", CID, None, ok=True, detail="email y")
        audit.log(self.conn, U, "claude", "auto_reply", CID, None, ok=True, detail="email z"); self.conn.commit()
        self.assertEqual(case_auto.count_today(self.conn, CID, U), 2)
        self.assertEqual(km.count_today(self.conn, U, self.helka), 2); self.assertEqual(case_auto.count_hour(self.conn, self.helka, U), 2)
        self.assertEqual(centrala._posledna_odpoved(self.conn, 0)["pripad"], "helka")
        self.assertRaises(ValueError, case_auto.log_reply, self.conn, U, CID, "email", "x", "", "claude")
        messages_tg.record_in(self.conn, U, tao.TG_ZIAK, 601, "Koľko je 7 krát 8?", sender_name="Žiak"); self.conn.commit()
        self.outputs = [tao._j("odpoved", "7 · 8 = 56.")]
        with mock.patch.object(case_auto, "PREDPRIPRAVA", True), mock.patch.object(case_auto, "_predpriprav", lambda *a: None):
            case_auto.mark_pending(self.conn, tao.ZIAK, U)
        self.assertEqual(auto_sluzba.spracuj(tao.ZIAK, U)["vysledok"], "odoslane")                         # Telegram: fronta + skupina AUTO poistky
        o = self.conn.execute("SELECT chat_id, text FROM tg_outbox").fetchall()
        self.assertEqual([(x["chat_id"], x["text"]) for x in o], [(tao.TG_ZIAK, "7 · 8 = 56.")])
        self.assertEqual(self._audit("tg_send")[-1]["actor"], SL); self.assertEqual(case_auto.count_effective(self.conn, tao.ZIAK, U), 1)
        m = self.conn.execute("SELECT sender_label, meta FROM msg_messages WHERE kind='telegram' AND direction='out'").fetchone()
        self.assertIn("(asistent)", m["sender_label"]); self.assertFalse(case_auto.human_replied(self.conn, tao.ZIAK, U))
        self.assertIn("📱", self.suhrny[0][0])


if __name__ == "__main__":
    unittest.main()
