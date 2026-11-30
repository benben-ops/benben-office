"""Drobné opravy pre verziu 0.18.12 (25. 11. 2026) – nálezy opakovanej skúšky 0.18.11 a otvorené body ochrany správ.

D2 akcia centrály watch_sender: nepovinný title = názov prípadu (ako „＋ Založiť prípad“), aj existujúcemu; bez title sa nemení.
D3 ochrana chránených správ aj pri trvalom mazaní: hromadné „Natrvalo vymazať“ (purge) a vyprázdnenie Koša (empty_trash – obrazovka
   aj akcia AI/centrály) chránené vynechajú a povedia koľko; všetky chránené → druhé potvrdenie (aj_chranene); automatické čistenie
   schránok (maintenance.cleanup) chránené natrvalo nemaže.
D4 kategória sa nevráti na šum: import stavu správ (sync._import_email_state) a pravidlo podvodu (triage_examples.apply_impersonation).
D5 nález N3: testy so serverom nad kópiou ostrej databázy sú v tests/bez-instalacie.txt; test s programom node sa bez neho preskočí.
(N1 stráži tests/test_nalezy_0187.py, N4 tests/test_testy_cistota.py.) Dočasná DB, náhrada IMAP, bez siete, OFFICE_AI_NOTIFY=0.
"""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers, run_tests  # noqa: E402
from tests.test_f16_bulk import FolderFakeIMAP, _raw  # noqa: E402
from src.store import db  # noqa: E402
from src import i18n  # noqa: E402
from src.modules import actions_bulk, actions_flags, actions_tasks, maintenance, ochrana, policy, sync, triage_examples  # noqa: E402
from src.pipeline import run  # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6  # noqa: E402

ACC = "acc-test"
ROOT = helpers.BASE_DIR
OLD = datetime.now(timezone.utc) - timedelta(days=40)


class KosFakeIMAP(FolderFakeIMAP):
    """FolderFakeIMAP + SEARCH ALL v inom priečinku (imap_client.empty_trash)."""

    def uid(self, cmd, *args):
        if cmd.upper() == "SEARCH" and self._box() is not self.msgs and [a for a in args if a] == ["ALL"]:
            self.calls.append(("SEARCH", "ALL"))
            return "OK", [" ".join(str(u) for u in sorted(self._box())).encode()]
        return super().uid(cmd, *args)


class _Zaklad(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("drobnosti_01812")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1)
        self.conn.commit()
        actions_bulk.SYNC_FOR_TESTS = True

    def tearDown(self):
        actions_bulk.SYNC_FOR_TESTS = False
        self.conn.close()


class D2WatchSenderTitle(_Zaklad):
    def _go(self, args):
        res = v6.run_action(self.conn, 1, "watch_sender", args, "claude")
        self.assertTrue(res["ok"], res)
        out = orch.confirm_action(1, res["proposal"]["token"], actor="claude")
        self.assertTrue(out["ok"], out)
        return out["result"]

    def test_d2_nazov_pripadu(self):
        r = self._go({"key": "novy@firma.test", "title": "  Skúška   prípadu "})
        self.assertEqual((r["case"]["id"], r["case"]["title"]), ("novy@firma.test", "Skúška prípadu"))
        self.assertEqual(db.get_case(self.conn, "novy@firma.test", 1)["title"], "Skúška prípadu")
        self.assertEqual(policy.get_policy(self.conn, 1, "email:novy@firma.test")["verdict"], "watch")
        db.upsert_case(self.conn, "stary.test", {"watched": 0, "kind": "domain", "title": "Pôvodný"}, user_id=1); self.conn.commit()
        r = self._go({"key": "stary.test"})                                              # bez title sa názov nemení
        self.assertNotIn("title", r["case"])
        self.assertEqual((db.get_case(self.conn, "stary.test", 1)["title"], db.get_case(self.conn, "stary.test", 1)["watched"]), ("Pôvodný", 1))
        self._go({"key": "domain:stary.test", "title": "Nový názov"})                     # existujúci prípad dostane názov
        self.assertEqual(db.get_case(self.conn, "stary.test", 1)["title"], "Nový názov")
        self.assertEqual(len(helpers.audit_rows(self.conn, action="watch_sender")), 3)
        dlhy = v6.run_action(self.conn, 1, "watch_sender", {"key": "x@firma.test", "title": "a" * 121}, "claude")
        self.assertFalse(dlhy["ok"]); self.assertIn("title", dlhy["error"])
        self.assertIn("Názov je pridlhý", v6._exec_watch(1, {"key": "email:x@firma.test", "title": "a" * 121}, "claude")["error"])
        self.assertIsNone(db.get_case(self.conn, "x@firma.test", 1))

    def test_d2_popis_akcie(self):
        sch = {r["name"]: r for r in v6.registry()}["watch_sender"]["inputSchema"]
        self.assertEqual(sch["properties"]["title"]["type"], "string")
        self.assertNotIn("title", sch.get("required", []))
        self.assertIn("watch_sender {key, title?}", orch._TOOL_CATALOG)
        with i18n.v_jazyku("en"):
            self.assertEqual(orch.popis_akcie(orch.ALLOWED_ACTIONS["watch_sender"]), "Watch sender (policy watch + case)")
            self.assertEqual(v6._exec_watch(1, {"key": "email:x@firma.test", "title": "a" * 121}, "claude")["error"],
                             "Name is too long (at most 120 characters)")


class D3TrvaleMazanie(_Zaklad):
    def setUp(self):
        super().setUp()
        self.adr = {41: "ucitelka@skola.test", 42: "riaditel@skola.test", 43: "info@reklama.test", 44: "news@reklama.test"}
        self.r = {u: helpers.seed_mail(self.conn, ACC, u, flags="\\Seen", from_addr=a, folder="trash", subject=f"Správa {u}", body="t")
                  for u, a in self.adr.items()}
        self.mid = {u: helpers.mail_row(self.conn, self.r[u])["id"] for u in self.r}
        self.conn.execute("UPDATE emails SET starred=1 WHERE rowid=?", (self.r[41],))
        self.conn.execute("INSERT INTO case_actions(user_id, case_id, email_id, kind, proposed_at, status) VALUES (1,'skola.test',?,'reply','','pending')",
                          (self.mid[42],))
        self.conn.commit()
        self.fake = KosFakeIMAP({}, meta={u: {"raw": _raw(u, self.mid[u], self.adr[u])} for u in self.r})
        self.fake.folders["Trash"] = {u: {"\\Seen"} for u in self.r}

    def _v_kosi(self):
        return sorted(self.fake.folders["Trash"])

    def _db(self, u):
        return helpers.mail_row(self.conn, self.r[u])

    def test_d3_hromadne_natrvalo(self):
        with helpers.patched_imap(self.fake):
            res = actions_bulk.start(1, "purge", [self.r[u] for u in (41, 42, 43)])
        self.assertTrue(res["ok"]); self.assertEqual((res["chranene_n"], sorted(res["chranene"])), (2, sorted([self.r[41], self.r[42]])))
        self.assertEqual(res["sprava_chranene"], "V Koši ostali chránené správy: 2 – majú hviezdičku, prípad alebo otvorenú úlohu; "
                                                 "obnov ich alebo ich vymaž jednotlivo.")
        self.assertEqual(self._v_kosi(), [41, 42, 44]); self.assertIsNone(self._db(43))
        self.assertEqual((self._db(41)["folder"], self._db(42)["folder"]), ("trash", "trash"))
        self.assertIn("chranene=2", self.conn.execute("SELECT detail FROM audit_log WHERE id=?", (res["audit_id"],)).fetchone()[0])
        with helpers.patched_imap(self.fake):
            res = actions_bulk.start(1, "purge", [self.r[41], self.r[42]])                 # všetky chránené → nič, otázka
        self.assertEqual((res["ok"], res.get("len_chranene"), res["chranene_n"]), (False, True, 2))
        self.assertIn("Nič sa natrvalo nevymazalo", res["error"])
        with i18n.v_jazyku("en"), helpers.patched_imap(self.fake):
            self.assertEqual(actions_bulk.start(1, "purge", [self.r[41]])["error"],
                             "All selected messages are protected – they have a star, a case or an open task. Nothing was permanently deleted.")
            self.assertEqual(ochrana.veta_kos(3), "Protected messages left in Trash: 3 – they have a star, a case or an open task; "
                                                  "restore them or delete them one by one.")
        with helpers.patched_imap(self.fake):
            res = actions_bulk.start(1, "purge", [self.r[41]], aj_chranene=True)          # druhé potvrdenie
        self.assertTrue(res["ok"]); self.assertNotIn("sprava_chranene", res)
        self.assertEqual(self._v_kosi(), [42, 44]); self.assertIsNone(self._db(41))

    def test_d3_vyprazdnenie_kosa(self):
        with helpers.patched_imap(self.fake):
            res = run.run_empty_trash(1)
        self.assertEqual((res["purged"], res["chranene"], res["by_account"]), (2, 2, {ACC: 2}))
        self.assertIn("V Koši ostali chránené správy: 2", res["sprava"])
        self.assertEqual(run.status()["last_protected"], 2)
        self.assertEqual(self._v_kosi(), [41, 42])
        self.assertEqual([self._db(u) is not None for u in (41, 42, 43, 44)], [True, True, False, False])
        a = helpers.audit_rows(self.conn, action="empty_trash")[-1]
        self.assertEqual((a["detail"], a["ok"]), ("purged=2 chranene=2", 1))
        self.assertNotIn(("SEARCH", "ALL"), self.fake.calls)                                # účet s chránenými sa nevyprázdni celý
        # akcia AI/centrály: ten istý výsledok s vetou
        with helpers.patched_imap(self.fake):
            r = orch.ALLOWED_ACTIONS["empty_trash"]["exec"](1, {})
        self.assertEqual((r["purged"], r["chranene"]), (0, 2)); self.assertIn("sprava", r)
        # bez chránených: celý Kôš ako doteraz (SEARCH ALL + EXPUNGE)
        self.conn.execute("UPDATE emails SET starred=0 WHERE rowid=?", (self.r[41],))
        self.conn.execute("UPDATE case_actions SET status='done'"); self.conn.commit()
        with helpers.patched_imap(self.fake):
            res = actions_flags.empty_trash(1)
        self.assertEqual((res["purged"], res["chranene"], "sprava" in res), (2, 0, False))
        self.assertIn(("SEARCH", "ALL"), self.fake.calls); self.assertEqual(self._v_kosi(), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM emails WHERE folder='trash'").fetchone()[0], 0)

    def test_d3_obrazovka(self):
        with open(os.path.join(ROOT, "ui", "bulk.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("purge_chranene", js); self.assertIn("exec('purge', p.ids, true)", js)
        self.assertIn("V Koši ostali chránené správy: ${n}", js)
        with open(os.path.join(ROOT, "ui", "app_mail.js"), encoding="utf-8") as f:
            am = f.read()
        self.assertIn("_pollRunDone(true, true)", am); self.assertIn("Chránené správy (hviezdička, prípad, otvorená úloha) ostanú v Koši.", am)
        slovnik = {}
        for meno in os.listdir(os.path.join(ROOT, "src", "i18n", "en")):
            if meno.startswith("ui_"):
                with open(os.path.join(ROOT, "src", "i18n", "en", meno), encoding="utf-8") as f:
                    slovnik.update(json.load(f).get("texty", {}))
        for sk in ("Všetky vybrané správy (${n}) sú chránené – majú hviezdičku, prípad alebo otvorenú úlohu. NATRVALO vymazať aj chránené? Toto sa NEDÁ vrátiť.",
                   "· V Koši ostali chránené správy: ${n} – majú hviezdičku, prípad alebo otvorenú úlohu; obnov ich alebo ich vymaž jednotlivo.",
                   "Nič sa natrvalo nevymazalo"):
            self.assertIn(sk, slovnik)
            self.assertNotIn("[", slovnik[sk])
        node = shutil.which("node")
        if not node:
            self.skipTest("program node nie je nainštalovaný – priebeh obrazovky (ui/bulk.js) sa bez neho nedá spustiť")
        import subprocess
        from tests.i18n_obrazovka_node import s_vrstvou
        stub = """
          const document = { addEventListener(){}, querySelector(){ return null; }, querySelectorAll(){ return []; }, getElementById(){ return null; }, createElement(){ return {style:{}, classList:{add(){},remove(){}}, appendChild(){}, remove(){}}; }, body:{appendChild(){}}, head:{appendChild(){}} };
          globalThis.document = document; const window = globalThis;
          const MAILS = [{id:'1'}, {id:'2'}, {id:'3'}]; const state = {view:'trash'}; const toasts = [];
          Object.assign(globalThis, {MAILS, state, esc: s => String(s==null?'':s), toast: t => toasts.push(t), renderRail(){}, renderCenter(){}, _removeMail(){}});
          const posts = [];
          globalThis.fetch = (path, opt) => { const b = opt && opt.body ? JSON.parse(opt.body) : null; if (b) posts.push(b);
            const vsetky = b && b.ids && b.ids.length === 2 && !b.aj_chranene;
            const r = path === '/api/batch' ? (vsetky ? {ok:false, len_chranene:true, chranene:b.ids, chranene_n:2, error:'x'}
                                                       : {ok:true, done:false, bulk_id:5, chranene: b.aj_chranene ? [] : ['1','2'], chranene_n: b.aj_chranene ? 0 : 2})
                    : path === '/api/run_status' ? {running:null} : path === '/api/bulk/5' ? {ok:true, bulk:{applied: posts.slice(-1)[0] && posts.slice(-1)[0].aj_chranene ? ['1','2'] : ['3'], failed:[], status:'done'}} : {ok:true};
            return Promise.resolve({json: () => Promise.resolve(r)}); };
          globalThis.setTimeout = (f) => { f(); return 0; };
          __JS__
          (async () => {
            const B = globalThis.Bulk; B.bar(MAILS);
            await B.exec('purge', ['1', '2', '3']);                 // dve chránené ostanú v Koši, tretia natrvalo
            const vysledok = toasts.slice(-1)[0];
            B.toggle('1'); B.toggle('2');
            await B.exec('purge', B.selected());                    // všetky ručne vybrané chránené → druhé potvrdenie
            const otazka = /NATRVALO vymazať aj chránené/.test(B.bar(MAILS));
            await B.exec('purge', ['1', '2'], true);
            console.log(JSON.stringify({vysledok, otazka, posledny: posts.filter(p => p.action).slice(-1)[0]}));
          })();
        """
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + stub.replace("__JS__", js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertIn("V Koši ostali chránené správy: 2", out["vysledok"]); self.assertTrue(out["otazka"])
        self.assertEqual((out["posledny"]["action"], out["posledny"]["aj_chranene"]), ("purge", True))


class D3AutomatickeCistenie(_Zaklad):
    def test_d3_cistenie_schranok_chranene_nemaze(self):
        policy.set_policy(self.conn, 1, "domain:reklama.test", "noise", source="user")
        r = {u: helpers.seed_mail(self.conn, ACC, u, from_addr=f"n{u}@reklama.test", subject=f"N {u}", body="t") for u in (1, 2, 3, 4)}
        db.upsert_case(self.conn, "n1@reklama.test", {"watched": 1, "blocked": 0, "kind": "email"}, user_id=1)   # prípad
        tid = actions_tasks.create_task_manual(1, "x")["task_id"]
        self.conn.execute("UPDATE tasks SET linked_email_id=? WHERE id=?", (helpers.mail_row(self.conn, r[2])["id"], tid))   # otvorená úloha
        self.conn.execute("UPDATE emails SET raw_uid=99 WHERE rowid=?", (r[2],))           # UID v DB neplatí – zhoda podľa Message-ID
        self.conn.execute("DELETE FROM email_locations WHERE email_id=?", (helpers.mail_row(self.conn, r[2])["id"],))
        self.conn.commit()
        mid = {u: helpers.mail_row(self.conn, r[u])["id"] for u in r}
        meta = {u: {"size": 1000, "from": f"n{u}@reklama.test", "date": OLD, "raw": _raw(u, mid[u], f"n{u}@reklama.test")} for u in r}
        meta[5] = {"size": 1000, "from": "n5@reklama.test", "date": OLD}                   # správa, ktorú DB nepozná
        fake = helpers.FakeIMAP(flags={u: [] for u in (1, 2, 3, 4, 5)}, meta=meta)
        zalohy = tempfile.mkdtemp(dir=helpers.TMP_DIR); self.addCleanup(shutil.rmtree, zalohy, True)
        with helpers.patched_imap(fake), mock.patch("src.modules.notify.send_telegram", return_value=False):
            dry = maintenance.cleanup(self.conn, 1, ACC, dry_run=True)
            self.assertEqual((dry["candidates"], dry["chranene"], dry["per_sender"][0]["count"]), (3, 2, 3))
            res = maintenance.cleanup(self.conn, 1, ACC, dry_run=False, backup_dir=zalohy)
        self.assertTrue(res["ok"], res)
        self.assertEqual((res["deleted"], res["chranene"]), (3, 2))
        self.assertEqual(sorted(fake.msgs), [1, 2])                                         # chránené ostali v schránke
        with open(os.path.join(ROOT, "scripts", "mailbox_autoclean.py"), encoding="utf-8") as f:
            self.assertIn('res.get("chranene")', f.read())                                  # skript zapíše počet do logu


class D4KategoriaNieSum(_Zaklad):
    def setUp(self):
        super().setUp()
        self.r = {u: helpers.seed_mail(self.conn, ACC, u, from_addr=f"a{u}@reklama.test", subject=f"S {u}", body="t") for u in (1, 2, 3, 4)}
        self.conn.execute("UPDATE emails SET synced_at='2026-11-01', starred=CASE WHEN rowid=? THEN 1 ELSE 0 END", (self.r[1],))
        self.conn.execute("UPDATE emails SET ai_kind='wait' WHERE rowid=?", (self.r[4],))
        self.conn.commit()

    def _kat(self, u):
        return helpers.mail_row(self.conn, self.r[u])["ai_category"]

    def test_d4_import_stavu(self):
        d = tempfile.mkdtemp(dir=helpers.TMP_DIR); self.addCleanup(shutil.rmtree, d, True)
        riadky = []
        for u, kind in ((1, "info"), (2, "info"), (3, "do"), (4, "info")):
            riadky.append({"id": helpers.mail_row(self.conn, self.r[u])["id"], "ai_category": "noise", "ai_verdict": "v", "ai_kind": kind,
                           "ai_confidence": 0.9, "ai_analysis": "", "ai_done": 1, "unread": 0, "folder": "INBOX", "synced_at": "2026-11-25"})
        with open(os.path.join(d, "email_state.json"), "w", encoding="utf-8") as f:
            json.dump(riadky, f)
        self.assertEqual(sync._import_email_state(self.conn, d, 1), 4)
        self.assertEqual([self._kat(u) for u in (1, 2, 3, 4)], ["info", "noise", "info", "info"])   # hviezdička, bez dôvodu, do, miestne wait

    def test_d4_podvod(self):
        for u in (1, 2):
            row = self.conn.execute("SELECT rowid, * FROM emails WHERE rowid=?", (self.r[u],)).fetchone()
            triage_examples.apply_impersonation(self.conn, row)
        self.assertEqual((self._kat(1), self._kat(2)), ("info", "noise"))
        self.assertIn("Podvod", helpers.mail_row(self.conn, self.r[1])["ai_verdict"])

    def test_d4_ziadny_iny_zapis_sumu(self):
        """Grep: 'noise' sa do ai_category zapisuje len na miestach, ktoré prechádzajú ochranou (ochrana.kategoria* / NAJMENEJ)."""
        import re
        povolene = {"src/modules/ochrana.py"}
        for koren, _, subory in os.walk(os.path.join(ROOT, "src")):
            for s in subory:
                if not s.endswith(".py"):
                    continue
                cesta = os.path.join(koren, s); rel = os.path.relpath(cesta, ROOT)
                with open(cesta, encoding="utf-8") as f:
                    text = f.read()
                if rel not in povolene:
                    self.assertNotRegex(text, r"SET[^\"']*ai_category\s*=\s*'noise'", rel)
                if re.search(r"UPDATE emails SET[^\"]*ai_category\s*=\s*\?", text):
                    self.assertIn("ochrana", text, rel)


class D5TestyVCistejKopii(unittest.TestCase):
    def test_d5_zoznam_bez_instalacie(self):
        zoznam = dict(run_tests.nacitaj_zoznam())
        nove = ("test_f1_policy.T2Server.test_t2_8_server_policy_endpoint", "test_f2_roles.T3Server.test_t3_6_server_roles_endpoint",
                "test_f3_cases.T4Server.test_t4_6_server_case_endpoints", "test_f4_chat_mcp.T5Server.test_t5_3_4_mcp_and_bearer",
                "test_f5b_guards.T5bServer")
        for n in nove:
            self.assertIn(n, zoznam); self.assertTrue(zoznam[n])
            suite = unittest.defaultTestLoader.loadTestsFromName("tests." + n)
            self.assertGreater(suite.countTestCases(), 0, n)

    def test_d5_node_chyba_preskoci(self):
        from tests import test_i18n_krok9
        t = test_i18n_krok9.TOknoSprav("test_01_slovencina_bez_zmeny")
        vysl = unittest.TestResult()
        with mock.patch.object(test_i18n_krok9.shutil, "which", return_value=None):
            t.run(vysl)
        self.assertEqual((len(vysl.skipped), vysl.errors, vysl.failures), (1, [], []))
        self.assertIn("node", vysl.skipped[0][1])


if __name__ == "__main__":
    unittest.main()
