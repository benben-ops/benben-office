"""Ochrana dôležitých správ a Kôš (25. 11. 2026): hromadné „Kôš“ presunulo do Koša správy zo školy s hviezdičkou, prípadom
a otvorenými akciami, lebo všetky roly dali relevanciu „noise“. Dočasná DB (tests/_tmp/ochrana.db), náhrada IMAP (FolderFakeIMAP),
žiadna sieť, žiadny AI engine, OFFICE_AI_NOTIFY=0.
O1 kategória: triage (relevancia rolí noise) → info pri hviezdičke / prípade / policy watch / otvorenej akcii / úlohe / ai_kind do|wait;
   bez dôvodu ostáva noise; policy noise bez AI → info pri chránenej; režim auto chránenú nepresunie.
O2 dodatočné zdvihnutie: hviezdička (on_star), sledovanie prípadu (watch_case), policy watch (set_policy), úloha (create_task).
O3 prepočet existujúcich správ (scripts/ochrana_prepocet.py): nasucho nič nemení, --zapis zapíše + audit.
O4 hromadné „Kôš“ (actions_bulk.start): chránené sa vynechajú (chranene_n + audit), všetky chránené → len_chranene,
   aj_chranene=True (druhé potvrdenie) → presunie; jednotlivé zmazanie ostáva; ostatné akcie (archive) bez zmeny.
O5 hromadné akcie AI: batch_delete (skupina noise), batch_approve, batch_proposals vynechajú chránené.
O6 detail správy nesie folder (Kôš / Archív → tlačidlo „Obnoviť do Doručených“); node: bulk.js druhé potvrdenie, app_mail.js tlačidlo.
O7 centrála: trash_open (čítanie, owner, filter, limit) a restore_mail (návrh → potvrdenie, IMAP-first obnova, audit s aktérom,
   bez komunikačnej poistky), popisy v oboch jazykoch.
"""
import json
import os
import shutil
import subprocess
import unittest
from unittest import mock

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402
from tests.i18n_obrazovka_node import s_vrstvou  # noqa: E402
from tests.test_f16_bulk import FolderFakeIMAP, _raw  # noqa: E402 – náhrada IMAP s priečinkami (Kôš, Archív)
from src.store import db  # noqa: E402
from src import i18n  # noqa: E402
from src.modules import actions_bulk, actions_flags, actions_tasks, cases as cases_mod, ochrana, policy  # noqa: E402
from src.pipeline import triage  # noqa: E402
from src.api import serialize  # noqa: E402
from src.ai import actions_kos, orchestrator as orch, orchestrator_v6 as v6  # noqa: E402

ACC = "acc-test"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROLY = ("obchodnik", "spravca_shopu", "admin")
SUM = {rid: {"level": "noise", "reason": "netýka sa ma"} for rid in ROLY}


class TOchrana(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("ochrana")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)
        helpers.seed_account(self.conn, "acc-other", user_id=2, email="other@example.test")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'd@x.test', '', 'user')")
        self.conn.commit()
        actions_bulk.SYNC_FOR_TESTS = True
        self.adr = {41: "ucitelka@skola.test", 42: "riaditel@skola.test", 43: "info@reklama.test", 44: "news@reklama.test",
                    45: "jan@firma.test", 46: "eva@firma.test"}
        self.r = {u: helpers.seed_mail(self.conn, ACC, u, flags="\\Seen", from_addr=a, subject=f"Správa {u}", body="text")
                  for u, a in self.adr.items()}
        self.r9 = helpers.seed_mail(self.conn, "acc-other", 9, user_id=2, flags="", from_addr="x@skola.test", subject="Cudzia", body="t")
        self.mid = {u: helpers.mail_row(self.conn, self.r[u])["id"] for u in self.r}

    def tearDown(self):
        actions_bulk.SYNC_FOR_TESTS = False
        self.conn.close()

    # ── pomocné ──
    def _fake(self):
        meta = {u: {"raw": _raw(u, self.mid[u], self.adr[u])} for u in self.r}
        return FolderFakeIMAP({u: {"\\Seen"} for u in self.r}, meta=meta)

    def _kat(self, u):
        return helpers.mail_row(self.conn, self.r[u])["ai_category"]

    def _noise(self, *uids, conf=0.95):
        for u in uids:
            self.conn.execute("UPDATE emails SET ai_category='noise', ai_kind='info', ai_confidence=?, ai_done=1 WHERE rowid=?", (conf, self.r[u]))
        self.conn.commit()

    def _triage(self, u, kind="info", priority="act"):
        row = self.conn.execute(f"SELECT {triage.ROW_COLS} FROM emails WHERE rowid=?", (self.r[u],)).fetchone()
        triage.apply_results(self.conn, [row], [{"ref": 0, "priority": priority, "kind": kind, "verdict": "súkromné",
                                                 "confidence": 0.9, "relevance": SUM}], ROLY)
        return self._kat(u)

    def _pripad_akcia(self, u, status="pending", kind="reply"):
        self.conn.execute("INSERT INTO case_actions(user_id, case_id, email_id, kind, proposed_at, status) VALUES (1,'skola.test',?,?,'',?)",
                          (self.mid[u], kind, status))
        self.conn.commit()

    # ── O1 ──
    def test_o1_kategoria_v_triage(self):
        self.assertEqual(self._triage(43), "noise")                                   # bez dôvodu: najsilnejšia rola = noise (pôvodné správanie)
        self.assertEqual(self._triage(44, kind="do"), "info")                          # AI: treba konať
        self.assertEqual(self._triage(44, kind="wait"), "info")                        # AI: čaká sa
        self.conn.execute("UPDATE emails SET starred=1 WHERE rowid=?", (self.r[41],)); self.conn.commit()
        self.assertEqual(self._triage(41), "info")                                     # hviezdička
        self.conn.execute("UPDATE emails SET starred=0 WHERE rowid=?", (self.r[41],))
        db.upsert_case(self.conn, "skola.test", {"watched": 1, "blocked": 0, "kind": "domain"}, user_id=1)
        self.assertEqual(self._triage(42), "info")                                     # doména je prípad
        db.upsert_case(self.conn, "skola.test", {"watched": 0}, user_id=1)
        self.assertEqual(self._triage(42), "noise")                                    # prestal sledovať → šum smie
        self._pripad_akcia(42)
        self.assertEqual(self._triage(42), "info")                                     # otvorená akcia prípadu
        self.conn.execute("UPDATE case_actions SET status='done'"); self.conn.commit()
        self.assertEqual(self._triage(42), "noise")                                    # vybavená akcia nechráni
        policy.set_policy(self.conn, 1, "domain:firma.test", "watch", source="user"); self.conn.commit()
        self.assertEqual(self._triage(45), "info")                                     # policy watch (doména)

    def test_o1b_uloha_a_policy_noise(self):
        tid = actions_tasks.create_task_manual(1, "x")["task_id"]
        self.conn.execute("UPDATE tasks SET linked_email_id=? WHERE id=?", (self.mid[44], tid)); self.conn.commit()
        self.assertEqual(self._triage(44), "info")                                     # otvorená úloha
        actions_tasks.set_task_status(tid, 1, "done")
        self.assertEqual(self._triage(44), "noise")
        # policy noise bez AI: chránená (hviezdička) dostane info a režim auto ju nearchivuje
        self.conn.execute("UPDATE emails SET starred=1 WHERE rowid=?", (self.r[43],)); self.conn.commit()
        db.set_settings(self.conn, {"policy.mode.noise": "auto"}, 1)
        r = helpers.mail_row(self.conn, self.r[43])
        with mock.patch.object(actions_flags, "archive", side_effect=AssertionError("chránená sa nesmie archivovať")):
            res = triage.apply_policy_skip(self.conn, r, "noise", "user", "domain:reklama.test")
        self.assertEqual((self._kat(43), res.get("did"), res.get("chranena")), ("info", None, ["hviezdicka"]))
        r = helpers.mail_row(self.conn, self.r[44])
        with mock.patch.object(actions_flags, "archive", return_value={"ok": True}) as arch:
            res = triage.apply_policy_skip(self.conn, r, "noise", "user", "domain:reklama.test")
        self.assertEqual((self._kat(44), res.get("did"), arch.call_count), ("noise", "archive", 1))   # nechránená ako doteraz

    # ── O2 ──
    def test_o2_dodatocne_zdvihnutie(self):
        self._noise(41, 42, 43, 45)
        with helpers.patched_imap(self._fake()):
            self.assertTrue(actions_flags.flag(self.r[41], 1)["ok"])                   # hviezdička → policy watch + prípad skola.test
        self.assertEqual((self._kat(41), self._kat(42), self._kat(43)), ("info", "info", "noise"))   # celá doména prípadu
        cases_mod.watch_case("reklama.test", 1)
        self.assertEqual(self._kat(43), "info")
        self.assertEqual(helpers.mail_row(self.conn, self.r9)["ai_category"], None)    # cudzí mail nedotknutý
        self._noise(43)
        cases_mod.unwatch_case("reklama.test", 1)
        actions_tasks.create_task(self.r[43], 1)
        self.assertEqual(self._kat(43), "info")                                        # úloha k správe
        policy.set_policy(self.conn, 1, "email:jan@firma.test", "watch", source="user"); self.conn.commit()
        self.assertEqual(self._kat(45), "info")

    # ── O3 ──
    def test_o3_prepocet_skript(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ochrana_prepocet", os.path.join(ROOT, "scripts", "ochrana_prepocet.py"))
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        self._noise(41, 42, 43, 44)
        self.conn.execute("UPDATE emails SET starred=1 WHERE rowid=?", (self.r[41],))
        self.conn.execute("UPDATE emails SET ai_kind='do' WHERE rowid=?", (self.r[44],))
        self.conn.execute("INSERT INTO cases(id, user_id, kind, title, watched, blocked) VALUES ('ucitelka@skola.test',1,'email','x',1,0)")
        self.conn.commit()
        riadky = []
        out = mod.prepocet(self.conn, [1, 2], zapis=False, vypis=riadky.append)
        self.assertEqual(sorted(r for r, _ in out[1]), sorted([self.r[41], self.r[44]]))
        self.assertEqual(dict(out[1])[self.r[41]], ["hviezdicka", "pripad"])
        self.assertEqual(dict(out[1])[self.r[44]], ["konanie"])
        self.assertEqual((self._kat(41), self._kat(44)), ("noise", "noise"))          # nasucho nič
        self.assertIn("Používateľ 1", riadky[0])
        mod.prepocet(self.conn, [1, 2], zapis=True, vypis=lambda *_: None)
        self.assertEqual((self._kat(41), self._kat(42), self._kat(43), self._kat(44)), ("info", "noise", "noise", "info"))
        a = helpers.audit_rows(self.conn, action="ochrana_prepocet")
        self.assertEqual((len(a), a[0]["actor"], a[0]["detail"]), (1, "skript", "šum → info, počet správ: 2"))
        with mock.patch.dict(db.APP_DEFAULTS, {i18n.KLUC_NASTAVENIA: "en"}):
            self.assertEqual(i18n.Txi("šum → info, počet správ: {n}", n=2), "noise → info, number of messages: 2")

    # ── O4 ──
    def test_o4_hromadny_kos(self):
        self.conn.execute("UPDATE emails SET starred=1 WHERE rowid=?", (self.r[41],))
        self._pripad_akcia(42)
        self.conn.commit()
        ids = [self.r[u] for u in (41, 42, 43, 44)]
        fake = self._fake()
        with helpers.patched_imap(fake):
            res = actions_bulk.start(1, "delete", ids)
        self.assertTrue(res["ok"]); self.assertEqual((res["chranene_n"], sorted(res["chranene"])), (2, sorted([self.r[41], self.r[42]])))
        b = actions_bulk.get(self.conn, 1, res["bulk_id"])
        self.assertEqual(sorted(b["applied"]), sorted([self.r[43], self.r[44]]))
        self.assertEqual([helpers.mail_row(self.conn, self.r[u])["folder"] for u in (41, 42, 43, 44)], ["INBOX", "INBOX", "trash", "trash"])
        det = self.conn.execute("SELECT detail FROM audit_log WHERE id=?", (res["audit_id"],)).fetchone()[0]
        self.assertIn("bulk n=2/2", det); self.assertIn("chranene=2", det)            # značka prežije prepis v _finish
        # všetky vybrané chránené → nič sa nespustí, obrazovka sa môže spýtať
        with helpers.patched_imap(fake):
            res = actions_bulk.start(1, "delete", [self.r[41], self.r[42]])
        self.assertEqual((res["ok"], res.get("len_chranene"), res["chranene_n"], res.get("bulk_id")), (False, True, 2, None))
        self.assertIn("chránené", res["error"])
        with i18n.v_jazyku("en"), helpers.patched_imap(fake):
            self.assertIn("protected", actions_bulk.start(1, "delete", [self.r[41]])["error"])
        # druhé potvrdenie: aj_chranene → presunie
        with helpers.patched_imap(fake):
            res = actions_bulk.start(1, "delete", [self.r[41]], aj_chranene=True)
        self.assertTrue(res["ok"]); self.assertEqual(res["chranene_n"], 0)
        self.assertEqual(helpers.mail_row(self.conn, self.r[41])["folder"], "trash")
        self.assertIn("aj_chranene=1", self.conn.execute("SELECT detail FROM audit_log WHERE id=?", (res["audit_id"],)).fetchone()[0])
        # jednotlivé zmazanie chránenej ostáva možné; archív hromadne bez zmeny pravidla
        with helpers.patched_imap(fake):
            self.assertTrue(actions_flags.delete_mail(self.r[42], 1)["ok"])
        self.conn.execute("UPDATE emails SET starred=1 WHERE rowid=?", (self.r[45],)); self.conn.commit()
        with helpers.patched_imap(fake):
            res = actions_bulk.start(1, "archive", [self.r[45]])
        self.assertTrue(res["ok"]); self.assertEqual(res["chranene_n"], 0)

    def test_o4b_routes_bulk_aj_chranene(self):
        from src.api import routes_bulk

        class H:
            def __init__(s):
                s.out = None
            def _auth_user(s):
                return {"id": 1, "role": "user"}
            def _send(s, body, ctype="", code=200, extra_headers=None):
                s.out = (code, json.loads(body))
        self.conn.execute("UPDATE emails SET starred=1 WHERE rowid=?", (self.r[41],)); self.conn.commit()
        h = H()
        with helpers.patched_imap(self._fake()):
            routes_bulk.handle_post(h, "/api/batch", {"action": "delete", "ids": [self.r[41]]})
        self.assertEqual((h.out[0], h.out[1]["ok"], h.out[1]["len_chranene"]), (200, False, True))
        with helpers.patched_imap(self._fake()):
            routes_bulk.handle_post(h, "/api/batch", {"action": "delete", "ids": [self.r[41]], "aj_chranene": "1"})   # len True (bool) platí
        self.assertFalse(h.out[1]["ok"])
        with helpers.patched_imap(self._fake()):
            routes_bulk.handle_post(h, "/api/batch", {"action": "delete", "ids": [self.r[41]], "aj_chranene": True})
        self.assertTrue(h.out[1]["ok"])

    # ── O5 ──
    def test_o5_hromadne_akcie_ai(self):
        self._noise(41, 42, 43, 44)
        self.conn.execute("UPDATE emails SET starred=1 WHERE rowid=?", (self.r[41],))
        self.conn.execute("INSERT INTO cases(id, user_id, kind, title, watched, blocked) VALUES ('skola.test',1,'domain','x',1,0)")
        self.conn.commit()
        with helpers.patched_imap(self._fake()):
            res = actions_flags.batch_delete(1, "noise")
        self.assertEqual((res["deleted"], res["chranene"]), (2, 2))
        self.assertEqual([helpers.mail_row(self.conn, self.r[u])["folder"] for u in (41, 42, 43, 44)], ["INBOX", "INBOX", "trash", "trash"])
        # batch_approve: šum → Archív, chránené ostávajú
        self.conn.execute("UPDATE emails SET folder='INBOX' WHERE rowid IN (?,?)", (self.r[43], self.r[44])); self.conn.commit()
        with helpers.patched_imap(self._fake()):
            res = actions_flags.batch_approve(1)
        self.assertEqual((res["archived"], res["chranene"]), (2, 2))
        self.assertEqual(helpers.mail_row(self.conn, self.r[41])["folder"], "INBOX")
        # podľa návrhu AI (delete) – chránená ostáva
        for u in (41, 45):
            self.conn.execute("INSERT INTO mail_proposals(user_id, email_id, action, params, confidence, reason, status, created_ts, kind) "
                              "VALUES (1, ?, 'delete', '{}', 0.9, '', 'pending', 0, 'action')", (self.mid[u],))
        self.conn.commit()
        with helpers.patched_imap(self._fake()):
            res = actions_flags.batch_proposals(1, [self.r[41], self.r[45]])
        self.assertEqual((res["affected"], res["chranene"]), (1, 1))
        self.assertEqual((helpers.mail_row(self.conn, self.r[41])["folder"], helpers.mail_row(self.conn, self.r[45])["folder"]), ("INBOX", "trash"))

    # ── O6 ──
    def test_o6_detail_priecinok_a_obrazovka(self):
        self.conn.execute("UPDATE emails SET folder='trash' WHERE rowid=?", (self.r[43],)); self.conn.commit()
        self.assertEqual(serialize.mail_detail(self.conn, self.r[43], 1)["folder"], "trash")
        self.assertEqual(serialize.mail_detail(self.conn, self.r[44], 1)["folder"], "inbox")
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        for f in ("bulk.js", "app_mail.js", "app_start.js", "app_asistent.js", "m/m_posta.js"):
            p = subprocess.run([node, "--check", os.path.join(ROOT, "ui", f)], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, f + ": " + p.stderr)
        stub = """
          const document = { addEventListener(){}, querySelector(){ return null; }, querySelectorAll(){ return []; }, getElementById(){ return null; }, createElement(){ return {style:{}, classList:{add(){},remove(){}}, appendChild(){}, remove(){}}; }, body:{appendChild(){}}, head:{appendChild(){}} };
          globalThis.document = document; const window = globalThis;
          const MAILS = [{id:'1'}, {id:'2'}]; const state = {view:'triage'}; const toasts = [];
          Object.assign(globalThis, {MAILS, state, esc: s => String(s==null?'':s), toast: t => toasts.push(t), renderRail(){}, renderCenter(){}, _removeMail(){}});
          const posts = [];
          globalThis.fetch = (path, opt) => { const b = opt && opt.body ? JSON.parse(opt.body) : null; if (b) posts.push(b);
            const r = path === '/api/batch' ? (b.aj_chranene ? {ok:true, done:false, bulk_id:5, chranene:[], chranene_n:0} : {ok:false, len_chranene:true, chranene:b.ids, chranene_n:b.ids.length, error:'x'})
                    : path === '/api/run_status' ? {running:null} : path === '/api/bulk/5' ? {ok:true, bulk:{applied:['1','2'], failed:[], status:'done'}} : {ok:true};
            return Promise.resolve({json: () => Promise.resolve(r)}); };
          globalThis.setTimeout = (f) => { f(); return 0; };
          __JS__
          (async () => {
            const B = globalThis.Bulk; B.bar(MAILS);
            B.toggle('1'); B.toggle('2');                         // ručný výber, oba chránené
            await B.exec('delete', B.selected());
            const otazka = /chránené/.test(B.bar(MAILS));
            B.clear(); B.selectAll(MAILS);                          // „Vybrať všetko“ → bez otázky, len hlásenie
            await B.exec('delete', B.selected());
            const bezOtazky = !/Presunúť do Koša aj chránené/.test(B.bar(MAILS));
            await B.exec('delete', ['1', '2'], true);               // druhé potvrdenie
            console.log(JSON.stringify({otazka, bezOtazky, posledny: posts.filter(p => p.action).slice(-1)[0], toasts}));
          })();
        """
        with open(os.path.join(ROOT, "ui", "bulk.js"), encoding="utf-8") as f:
            js = f.read()
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + stub.replace("__JS__", js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertTrue(out["otazka"]); self.assertTrue(out["bezOtazky"])
        self.assertEqual((out["posledny"]["action"], out["posledny"]["aj_chranene"]), ("delete", True))
        self.assertTrue(any("chránené ostali na mieste: 2" in t for t in out["toasts"]), out["toasts"])
        with open(os.path.join(ROOT, "ui", "app_mail.js"), encoding="utf-8") as f:
            am = f.read()
        self.assertIn("data-act=\"restore\"", am); self.assertIn("Bulk.runBatch('restore'", am)

    # ── O7 ──
    def test_o7_centrala_trash_open_restore_mail(self):
        self.conn.execute("UPDATE emails SET starred=1, ai_category='info' WHERE rowid=?", (self.r[41],)); self.conn.commit()
        fake = self._fake()
        with helpers.patched_imap(fake):
            self.assertEqual(actions_bulk.run_action(1, "delete", [self.r[41], self.r[42], self.r[45]])["affected"], 3)
        self.conn.execute("UPDATE emails SET folder='trash' WHERE rowid=?", (self.r9,)); self.conn.commit()   # cudzí Kôš
        self.assertIn("trash_open", orch.ALLOWED_ACTIONS); self.assertIn("restore_mail", orch.ALLOWED_ACTIONS)
        r = v6.run_action(self.conn, 1, "trash_open", {}, actor="claude")
        self.assertTrue(r["ok"]); self.assertEqual(r["result"]["pocet"], 3)
        s = {x["id"]: x for x in r["result"]["spravy"]}
        self.assertNotIn(self.r9, s)
        self.assertEqual((s[self.r[41]]["adresa"], s[self.r[41]]["hviezdicka"], s[self.r[41]]["kategoria"]), ("ucitelka@skola.test", True, "info"))
        self.assertEqual(set(s[self.r[41]]), {"id", "od", "adresa", "predmet", "datum", "kategoria", "hviezdicka"})
        r = v6.run_action(self.conn, 1, "trash_open", {"odosielatel": "skola.test", "limit": 1}, actor="claude")
        self.assertEqual(r["result"]["pocet"], 1)
        self.assertEqual(v6.run_action(self.conn, 1, "trash_open", {"odosielatel": "jan@firma.test"}, actor="claude")["result"]["pocet"], 1)
        self.assertEqual(v6.run_action(self.conn, 1, "trash_open", {"priecinok": "archived"}, actor="claude")["result"]["pocet"], 0)
        self.assertFalse(v6.run_action(self.conn, 1, "trash_open", {"priecinok": "inbox"}, actor="claude")["ok"])
        # zápis: najprv návrh; chybné vstupy odmietnuté
        self.assertFalse(v6.run_action(self.conn, 1, "restore_mail", {}, actor="claude")["ok"])
        self.assertFalse(v6.run_action(self.conn, 1, "restore_mail", {"ids": "1,x"}, actor="claude")["ok"])
        self.assertFalse(v6.run_action(self.conn, 1, "restore_mail", {"ids": str(self.r9)}, actor="claude")["ok"])   # cudzia správa
        self.assertFalse(v6.run_action(self.conn, 1, "restore_mail", {"ids": str(self.r[43])}, actor="claude")["ok"])   # nie je v Koši
        p = v6.run_action(self.conn, 1, "restore_mail", {"odosielatel": "skola.test"}, actor="claude"); self.conn.commit()
        self.assertEqual(p["kind"], "write"); self.assertIn("počet správ: 2", p["proposal"]["label"])
        with helpers.patched_imap(fake):
            res = orch.confirm_action(1, p["proposal"]["token"], actor="claude")
        self.assertTrue(res["ok"], res); self.assertEqual(res["result"]["obnovene"], 2)
        self.assertEqual([helpers.mail_row(self.conn, self.r[u])["folder"] for u in (41, 42, 45)], ["INBOX", "INBOX", "trash"])
        self.assertIn(helpers.mail_row(self.conn, self.r[41])["raw_uid"], fake.msgs)
        a = self.conn.execute("SELECT actor, action, ok FROM audit_log WHERE id=?", (res["result"]["audit_id"],)).fetchone()
        self.assertEqual(tuple(a), ("claude", "bulk_restore", 1))
        self.assertEqual(sorted(x["actor"] for x in helpers.audit_rows(self.conn, action="restore")), ["claude", "claude"])
        p = v6.run_action(self.conn, 1, "restore_mail", {"ids": str(self.r[45])}, actor="claude-auto"); self.conn.commit()
        with helpers.patched_imap(fake):
            self.assertEqual(orch.confirm_action(1, p["proposal"]["token"], actor="claude-auto")["result"]["obnovene"], 1)
        # nič sa neposiela: akcie nemajú komunikačnú poistku a nie sú medzi akciami odoslania
        from src.modules import centrala_znamenia
        for k in ("trash_open", "restore_mail"):
            self.assertNotIn("firewall", orch.ALLOWED_ACTIONS[k]); self.assertNotIn(k, centrala_znamenia.AKCIE_ODOSLANIA)
        # popisy v oboch jazykoch
        with i18n.v_jazyku("en"):
            self.assertEqual(orch.popis_akcie(orch.ALLOWED_ACTIONS["restore_mail"]), "Restore messages from Trash or Archive to Inbox")
            self.assertIn("number of messages: 0", actions_kos._label_restore(self.conn, 1, {"ids": "999"}))
            self.assertEqual(v6.run_action(self.conn, 1, "restore_mail", {}, actor="claude")["error"],
                             "give ids (rowid from trash_open) or odosielatel (address or domain)")
        self.assertEqual(orch.popis_akcie(orch.ALLOWED_ACTIONS["restore_mail"]), "Obnoviť správy z Koša alebo Archívu do Doručených")


if __name__ == "__main__":
    unittest.main()
