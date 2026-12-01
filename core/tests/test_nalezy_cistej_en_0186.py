"""Nálezy skúšky čistej anglickej inštalácie 0.18.6 (24. 11. 2026) opravené v zdroji služby.

  S1  claude_case.py actions – popisy akcií v jazyku inštalácie (slovenčina bez zmeny)
  N1  claude_case.py confirm s neplatným tokenom → kód 1 (read neexistujúceho prípadu už kód 1 mal – v skúške bol kód príkazu head)
  N2  claude_case.py bez príkazu – pomoc v jazyku inštalácie (slovenská pomoc znak po znaku ako predtým)
  N4  karta Zapnutie centrály: riadok doplnku bez programu Claude neradí tlačidlo, ktoré nie je dostupné; riadok programov podľa INSTALL.md C5
  N5  „Jadro áno.“ – zrozumiteľný anglický preklad
  N8  štartové riadky služby v jazyku inštalácie; poznámky vo vzore nastavení aj po anglicky
  +   mobil Správy: čip otvorených akcií a značky prepisu v náhľade v jazyku obrazovky
Bez siete; skript centrály beží nad dočasnou databázou (OFFICE_AI_NOTIFY=0). N3 stráži tests/test_centrala_doplnenie.py (test_d1), N6 test_i18n_sluzba_4c.py (test_09)."""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from tests import helpers
from src import i18n
from src.store import db
from src.ai import orchestrator as orch

ROOT = helpers.BASE_DIR
SKRIPT = os.path.join(ROOT, "scripts", "claude_case.py")
DIAKRITIKA = re.compile(r"[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ]")
POMOC_SK_ZACIATOK = "claude_case.py — prístup Claude k prípadu priamo cez moduly služby (rovnaký stroj, bez HTTP tokenu). 2026-09-23, docs/CLAUDE-SIGNAL.md\n"


class SkriptCentraly(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        self.db_path = helpers.tmp_db("nalezy_en_0186")
        helpers.init_db_isolated().close()
        self.en_nastavenia = os.path.join(helpers.TMP_DIR, "nalezy_en_0186-local-defaults.json")
        with open(self.en_nastavenia, "w", encoding="utf-8") as f:
            json.dump({"ui.language": "en"}, f)
        self.addCleanup(os.remove, self.en_nastavenia)
        self.env = {k: v for k, v in os.environ.items() if k not in ("V6_ACTOR", "OFFICE_LOCAL_DEFAULTS")}
        self.env.update(V6_DB_PATH=self.db_path, OFFICE_AI_NOTIFY="0")

    def skript(self, *prikaz, en=False):
        env = dict(self.env, OFFICE_LOCAL_DEFAULTS=self.en_nastavenia) if en else self.env
        return subprocess.run([sys.executable, SKRIPT, *prikaz], capture_output=True, text=True, timeout=60, env=env, cwd=ROOT)

    def test_s1_popisy_akcii_v_jazyku_instalacie(self):
        sk, en = self.skript("actions"), self.skript("actions", en=True)
        self.assertEqual((sk.returncode, en.returncode), (0, 0), sk.stderr + en.stderr)
        sk, en = json.loads(sk.stdout), json.loads(en.stdout)
        citanie = self.popisy_citania()
        self.assertEqual(sk, {k: {"kind": v["kind"], "label": v.get("label") or citanie.get(k, ""), "destructive": v.get("destructive", False)}
                              for k, v in orch.ALLOWED_ACTIONS.items()})                      # slovenčina: zápisy ako pred opravou, čítania z POPIS_CITANIA (R8 0.18.7)
        self.assertEqual(set(en), set(sk)); self.assertEqual({k: v["kind"] for k, v in en.items()}, {k: v["kind"] for k, v in sk.items()})
        popisy = [v["label"] for v in en.values() if v["label"]]
        self.assertGreater(len(popisy), 40)
        self.assertEqual([p for p in popisy if p.startswith("[") or DIAKRITIKA.search(p)], [])
        self.assertEqual(en["create_event_manual"]["label"], i18n._preloz("en", orch.ALLOWED_ACTIONS["create_event_manual"]["label"]))
        self.assertEqual([k for k, v in en.items() if not v["label"] or not sk[k]["label"]], [])   # R8 (0.18.7): žiadna akcia bez popisu
        self.assertEqual(en["tasks_open"]["label"], i18n._preloz("en", citanie["tasks_open"]))

    def popisy_citania(self):
        """Tabuľka POPIS_CITANIA zo skriptu centrály bez jeho spustenia (skript pri načítaní kontroluje aktéra a mení priečinok)."""
        import ast
        with open(SKRIPT, encoding="utf-8") as f:
            strom = ast.parse(f.read())
        uzol = next(n for n in strom.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "POPIS_CITANIA")
        return {k.value: v.args[0].value for k, v in zip(uzol.value.keys, uzol.value.values)}

    def test_n1_kody_pri_neuspechu(self):
        for en in (False, True):
            von = self.skript("confirm", "neplatny-token", en=en)
            self.assertEqual(von.returncode, 1, von.stdout + von.stderr); self.assertFalse(json.loads(von.stdout)["ok"])
            von = self.skript("read", "neexistuje@example.test", en=en)
            self.assertEqual(von.returncode, 1, von.stdout + von.stderr); self.assertIn("error", json.loads(von.stdout))
        self.assertEqual(json.loads(self.skript("confirm", "neplatny-token", en=True).stdout)["error"], "suggestion expired or does not exist")

    def test_n2_pomoc_v_jazyku_instalacie(self):
        sk, en = self.skript(), self.skript(en=True)
        self.assertEqual((sk.returncode, en.returncode), (2, 2))
        import ast
        with open(SKRIPT, encoding="utf-8") as f:
            strom = ast.parse(f.read())
        pomoc = next(n.value.args[0].value for n in strom.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "POMOC")
        self.assertEqual(sk.stdout, pomoc + "\n")                                                    # slovenčina: presne pôvodný docstring
        self.assertTrue(sk.stdout.startswith(POMOC_SK_ZACIATOK)); self.assertIn("  confirm <token>               → vykoná navrhnutú WRITE akciu", sk.stdout)
        self.assertTrue(en.stdout.startswith("claude_case.py — Claude’s access to a case"), en.stdout[:200])
        self.assertIsNone(DIAKRITIKA.search(en.stdout), en.stdout)
        for prikaz in ("read <case> [n=5]", "context <case> [md]", "act <action> '<json args>'", "confirm <token>", "actions", "--actor <name>"):
            self.assertIn("\n  " + prikaz, en.stdout)


class Texty(unittest.TestCase):
    def test_n4_riadok_doplnku_bez_programu_claude(self):
        from src.modules import centrala_parovanie as cp
        dp, pr = {"nainstalovany": False, "projekt": True, "ucet": False}, {"stav": "ok", "povoleni": 1}
        self.assertEqual(cp.riadok(dp, pr), (False, "doplnok nie je nainštalovaný – tlačidlo „Nainštalovať doplnok Telegram“ nižšie"))   # s programom ako doteraz
        ok, text = cp.riadok(dp, pr, program=False)
        self.assertFalse(ok); self.assertIn("keď je na počítači program Claude", text); self.assertNotIn("nižšie", text)
        with i18n.v_jazyku("en"):
            self.assertIn("once the Claude program is on this computer", cp.riadok(dp, pr, program=False)[1])
        with open(os.path.join(ROOT, "src", "modules", "centrala_zapnutie.py"), encoding="utf-8") as f:
            zdroj = f.read()
        self.assertIn("centrala_parovanie.riadok(dp, pristup, program=bool(ai_motor.binary()))", zdroj)
        self.assertNotIn("programy inštaluje správca systému", zdroj)
        self.assertIn("balíky systému pridá správca systému, programy Claude a bun \"\n", zdroj); self.assertNotIn("program tmux pridá", zdroj)   # karta neukazuje názov programu okien (test_centrala_stav_text)

    def test_n5_jadro_ano(self):
        with i18n.v_jazyku("en"):
            self.assertEqual(i18n.Tx(" Jadro áno."), " The core can still be installed.")
            self.assertTrue(i18n.Tx("Chýba %s – centrála sa nedá zapnúť, kým %s správca systému nedoplní; jadro áno.").endswith("; the core can still be installed."))

    def test_n8_startove_riadky_a_vzor_nastaveni(self):
        from src.api import app
        R = app.STARTOVE_RIADKY
        sk = [i18n.Txi(R["bezi"], host="127.0.0.1", port=8770, db="/x/emailtasks.db"), i18n.Txi(R["lan"]), i18n.Txi(R["lan_adresa"], port=8770), i18n.Txi(R["koniec"])]
        self.assertEqual(sk, ["▸ V6 server beží na http://127.0.0.1:8770/  (DB: /x/emailtasks.db)", "LAN prístup: ", "http://<adresa tohto počítača>:8770/", "Ctrl+C na ukončenie."])
        with mock.patch.dict(db.APP_DEFAULTS, {"ui.language": "en"}):
            en = [i18n.Txi(R["bezi"], host="127.0.0.1", port=8770, db="/x/emailtasks.db"), i18n.Txi(R["lan"]), i18n.Txi(R["lan_adresa"], port=8770), i18n.Txi(R["koniec"])]
        self.assertEqual(en, ["▸ V6 server running at http://127.0.0.1:8770/  (DB: /x/emailtasks.db)", "LAN access: ", "http://<address of this computer>:8770/", "Ctrl+C to stop."])
        with open(os.path.join(ROOT, "config", "settings.example.json"), encoding="utf-8") as f:
            vzor = json.load(f)
        poznamky = [(sekcia, k) for sekcia, d in vzor.items() if isinstance(d, dict) for k in d if k.startswith("_") and not k.endswith("_en")]
        self.assertEqual(sorted(poznamky), [("ai", "_engine_note"), ("ai", "_ohrada_note"), ("server", "_host_note"), ("sync", "_note")])
        for sekcia, k in poznamky:
            self.assertIsNone(DIAKRITIKA.search(vzor[sekcia][k + "_en"]), k)
        self.assertIn("install/sys01-system.sh", vzor["server"]["_host_note_en"]); self.assertIn("do not change it", vzor["server"]["_host_note_en"])


@unittest.skipUnless(shutil.which("node"), "chýba program node (kontrola JavaScriptu)")
class MobilSpravy(unittest.TestCase):
    def test_cip_a_znacky_prepisu_v_nahlade(self):
        from tests.i18n_obrazovka_node import s_vrstvou
        UI = os.path.join(ROOT, "ui")
        skript = r"""
const fs = require('fs'), path = require('path'), ui = process.env.UI_DIR, src = f => fs.readFileSync(path.join(ui, 'm', f), 'utf8');
const vysledok = {};
for (const jazyk of ['sk', 'en']) {
  if (jazyk === 'en') I18N.slovnik('en', JSON.parse(process.env.SLOVNIK));
  const M = new Function(src('m.js') + '\n;return M;')();
  new Function('M', src('m_spravy.js'))(M);
  const H = '📱 Telegram (prijatá) · 2026-11-24T18:01:00\nOd: Jana Vzorová (Telegram 7000031)\n\n';
  vysledok[jazyk] = {nahlad: M.spravy.nahlad({last_preview: H + '🎤 [hlasová správa – prepis] Dobrý deň'}), cip: Tx('${n} otv.', {n: 2})};
}
console.log(JSON.stringify(vysledok));
"""
        slovnik = json.dumps(i18n.pre_obrazovku("en", ["ui_mobil_*"]), ensure_ascii=False)
        r = subprocess.run(["node", "-e", s_vrstvou(UI) + skript], capture_output=True, text=True, cwd=ROOT, timeout=60, env=dict(os.environ, UI_DIR=UI, SLOVNIK=slovnik))
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        o = json.loads(r.stdout)
        self.assertEqual(o["sk"], {"nahlad": "🎤 [hlasová správa – prepis] Dobrý deň", "cip": "2 otv."})          # slovenčina bez zmeny
        self.assertEqual(o["en"]["cip"], "2 open")
        self.assertTrue(o["en"]["nahlad"].endswith("] Dobrý deň") and not o["en"]["nahlad"].startswith("🎤 [hlasová"), o["en"]["nahlad"])   # značka preložená, text správy (údaj) nie
        with open(os.path.join(UI, "m", "m_spravy.js"), encoding="utf-8") as f:
            zdroj = f.read()
        self.assertIn("Tx('${n} otv.', {n: t.open_actions})", zdroj); self.assertIn("tgTelo(tgCasti(t.last_preview).body)", zdroj)


class DoplnokDruhehoBehu(unittest.TestCase):
    """N11 preskumat_clear.py: „vymazané:“ len keď niečo čakalo. S4: výsledok z logu zálohy / čistenia schránok v registri Automatizácie
    v jazyku inštalácie – log sám ostáva slovenský (číta ho aj miestna kontrola záloh: „hotovo“, „záloha=“, „ponechané=“)."""

    def test_n11_vymazane_len_ked_nieco_cakalo(self):
        helpers.redirect_audit_log()
        dbp = helpers.tmp_db("nalezy_en_0186_n11")
        c = helpers.init_db_isolated()
        db.set_settings(c, {"cases.preskumat_pending.caka@example.test": "2026-11-24T10:00:00"}, 1); c.commit(); c.close()
        en_nast = os.path.join(helpers.TMP_DIR, "nalezy_en_0186_n11.json")
        with open(en_nast, "w", encoding="utf-8") as f:
            json.dump({"ui.language": "en"}, f)
        self.addCleanup(os.remove, en_nast)
        env = {k: v for k, v in os.environ.items() if k != "OFFICE_LOCAL_DEFAULTS"}
        env.update(V6_DB_PATH=dbp, OFFICE_AI_NOTIFY="0")
        skript = os.path.join(ROOT, "scripts", "preskumat_clear.py")
        beh = lambda *a, **e: subprocess.run([sys.executable, skript, *a], capture_output=True, text=True, timeout=60, cwd=ROOT, env=dict(env, **e))
        r = beh("caka@example.test", "nic@example.test")
        self.assertEqual((r.returncode, r.stdout), (0, "vymazané: caka@example.test\nnič nečakalo: nic@example.test\n"), r.stderr)
        r = beh("caka@example.test", OFFICE_LOCAL_DEFAULTS=en_nast)                                     # už vymazané → nič nečakalo
        self.assertEqual(r.stdout, "nothing was waiting: caka@example.test\n")
        c = db.get_conn()
        self.assertEqual(c.execute("SELECT value FROM settings WHERE key='cases.preskumat_pending.caka@example.test'").fetchone()[0], ""); c.close()

    def test_s4_vysledok_z_logu_v_jazyku_instalacie(self):
        from src.modules import automatizacia as A, automatizacia_logy as L
        H = "2026-11-19 10:40:38,425 INFO "
        riadky = [H + "hotovo: záloha=emailtasks-20261119-1040.db, zmazané=0, ponechané=1, retencia=14 d",
                  H + "hotovo (dry-run): záloha=emailtasks-20261119-1040.db, zmazané=2, ponechané=3, retencia=14 d",
                  "2026-11-19 10:40:38,425 ERROR záloha ZLYHALA: unable to open database file",
                  H + "a@example.test: zmazané 12 správ (3.4 MB) staršie ako 2026-08-21 → INBOX 340 správ · záloha /x/y.mbox (noise=12)",
                  H + "[DRY-RUN] a@example.test INBOX 340 správ: kandidáti staršie ako 2026-08-21: 12 (3.4 MB) (nothing)",
                  "2026-11-19 10:40:38,425 WARNING žiadny účet s mailbox_maintenance.enabled=1 (filter x)", H + "iný riadok, ktorý program nepozná"]
        self.assertEqual([L.vysledok(r) for r in riadky], riadky)                                     # slovenská inštalácia: bez zmeny
        with mock.patch.dict(db.APP_DEFAULTS, {"ui.language": "en"}):
            en = [L.vysledok(r) for r in riadky]
        self.assertEqual(en[:6], [H + "done: backup=emailtasks-20261119-1040.db, deleted=0, kept=1, retention=14 d",
                                  H + "done (dry-run): backup=emailtasks-20261119-1040.db, deleted=2, kept=3, retention=14 d",
                                  "2026-11-19 10:40:38,425 ERROR backup FAILED: unable to open database file",
                                  H + "a@example.test: deleted 12 emails (3.4 MB) older than 2026-08-21 → INBOX 340 emails · backup /x/y.mbox (noise=12)",
                                  H + "[DRY-RUN] a@example.test INBOX 340 emails: candidates older than 2026-08-21: 12 (3.4 MB) (nothing)",
                                  "2026-11-19 10:40:38,425 WARNING no account with mailbox_maintenance.enabled=1 (filter x)"])
        self.assertEqual(en[6], riadky[6])                                                             # neznámy riadok ostáva
        self.assertEqual([v for v in L.VETY if i18n._preloz("en", v) in (v, "[" + v + "]")], [])   # každá veta má preklad (aj tá, čo sa začína „[DRY-RUN]“)
        # skutočný log zo skriptu zálohy: posledný riadok sa do registra uloží po anglicky, súbor logu ostáva slovenský
        import importlib.util, tempfile
        spec = importlib.util.spec_from_file_location("db_backup_n_s4", os.path.join(ROOT, "scripts", "db_backup.py"))
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        d = tempfile.mkdtemp(prefix="s4-logy-"); self.addCleanup(shutil.rmtree, d, True)
        import sqlite3
        zdroj = os.path.join(d, "src.db"); sqlite3.connect(zdroj).close()
        logp = os.path.join(d, "db_backup.log")
        self.assertEqual(mod.main(["--db", zdroj, "--dest", os.path.join(d, "b"), "--log", logp]), 0)
        for h in list(mod.logging.getLogger("db_backup").handlers):
            h.close()
        with open(logp, encoding="utf-8") as f:
            posledny = f.read().strip().splitlines()[-1]
        self.assertRegex(posledny, r"INFO hotovo: záloha=emailtasks-\d{8}-\d{4}\.db, zmazané=0, ponechané=1, retencia=14 d$")   # log bez zmeny
        helpers.redirect_audit_log(); helpers.tmp_db("nalezy_en_0186_s4"); c = helpers.init_db_isolated()
        try:
            with mock.patch.dict(db.APP_DEFAULTS, {"ui.language": "en"}):
                self.assertEqual(A.adapter_logy(c, logy={"test-zaloha": (logp, 86400, "Záloha")}), 1)
            v = A.posledny_beh(c, "test-zaloha")["vysledok"]
            self.assertRegex(v, r"INFO done: backup=emailtasks-\d{8}-\d{4}\.db, deleted=0, kept=1, retention=14 d$")
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
