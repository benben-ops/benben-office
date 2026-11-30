"""Hlásenia len pre správcu (25. 11. 2026) – src/api/routes_reports.py, ui/reports.js, ui/app.js, ui/app_nastavenia.js.
S1 služba: nesprávca dostane 403 na každej adrese /api/reports/* (GET aj POST, aj neznáma cesta); správca 200 (send pri OFFICE_AI_NOTIFY=0 → 409)
S2 zdroje obrazovky: položka menu a pohľad Hlásení sú podmienené správcom; správcovské sekcie Nastavení sa nesprávcovi nenačítajú
S3 node: ui/reports.js pre nesprávcu nedá položku menu, pohľad ani blok v Nastaveniach a /api/reports/* nevolá; pre správcu áno
"""
import json
import os
import shutil
import subprocess
import time
import unittest

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HDIR = os.path.join(ROOT, "tests", "_tmp", "hlasenia-len-spravca")   # env HLASENIA_DIR len na čas triedy (vzor tests/test_automatizacia.py)

from src.store import db  # noqa: E402
from src.modules import reports, notify  # noqa: E402
from src.api import routes_reports  # noqa: E402
from tests.i18n_obrazovka_node import s_vrstvou  # noqa: E402

GET_CESTY = ["/api/reports/overview", "/api/reports/preview", "/api/reports/history", "/api/reports/nic"]
POST_CESTY = ["/api/reports/send", "/api/reports/nic"]


class _H:
    def __init__(self, role, path):
        self.path, self._u, self.out, self.code = path, {"id": 1, "name": "t", "email": "t@example.test", "role": role}, None, None

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="", code=200, extra_headers=None):
        self.out, self.code = json.loads(body), code


class TSluzba(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.redirect_audit_log()
        cls.db_cesta = helpers.tmp_db("hlasenia_len_spravca")
        helpers.init_db_isolated()
        cls.orig = (reports.produce_posta, reports.produce_zalohy, reports.produce_infra, notify.send_telegram)
        cls.hl_prev, cls.notify_prev = os.environ.get("HLASENIA_DIR"), os.environ.get("OFFICE_AI_NOTIFY")
        os.environ["HLASENIA_DIR"], os.environ["OFFICE_AI_NOTIFY"] = HDIR, "0"
        notify.send_telegram = lambda *a, **k: (_ for _ in ()).throw(AssertionError("test nesmie nič posielať"))
        # interní producenti bez ssh/systemctl – zapíšu pevné JSON (vzor tests/test_f21_reports.py)
        reports.produce_posta = lambda conn, uid, now=None: reports.write_status("posta", "ok", "Pošta a prípady", ["P1"], ts=reports.now_iso(now))
        reports.produce_zalohy = lambda now=None: reports.write_status("zalohy", "ok", "Zálohy", ["Z1"], ts=reports.now_iso(now))
        reports.produce_infra = lambda now=None: reports.write_status("infra", "ok", "Infra", ["I1"], ts=reports.now_iso(now))
        shutil.rmtree(HDIR, ignore_errors=True)
        os.makedirs(HDIR, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        reports.produce_posta, reports.produce_zalohy, reports.produce_infra, notify.send_telegram = cls.orig
        for k, v in (("HLASENIA_DIR", cls.hl_prev), ("OFFICE_AI_NOTIFY", cls.notify_prev)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(HDIR, ignore_errors=True)
        for koncovka in ("", "-wal", "-shm", "-journal"):   # dočasná databáza testu
            if os.path.exists(cls.db_cesta + koncovka):
                os.remove(cls.db_cesta + koncovka)

    def test_s1_nespravca_403_na_kazdej_adrese(self):
        for rola in ("user", None, ""):
            for cesta in GET_CESTY:
                h = _H(rola, cesta)
                self.assertTrue(routes_reports.handle_get(h, cesta), cesta)
                self.assertEqual((h.code, h.out), (403, {"ok": False, "error": "forbidden"}), (rola, cesta))
            for cesta in POST_CESTY:
                h = _H(rola, cesta)
                self.assertTrue(routes_reports.handle_post(h, cesta, {}), cesta)
                self.assertEqual((h.code, h.out), (403, {"ok": False, "error": "forbidden"}), (rola, cesta))

    def test_s1_spravca_dostane_udaje(self):
        for cesta, q in (("/api/reports/overview", ""), ("/api/reports/preview", "?weekly=0"), ("/api/reports/history", "?days=30")):
            h = _H("admin", cesta + q)
            self.assertTrue(routes_reports.handle_get(h, cesta), cesta)
            self.assertEqual(h.code, 200, cesta)
            self.assertTrue(h.out["ok"], cesta)
        h = _H("admin", "/api/reports/send")
        self.assertTrue(routes_reports.handle_post(h, "/api/reports/send", {}))
        self.assertEqual(h.code, 409)                                        # správca prejde; OFFICE_AI_NOTIFY=0 → nič neodíde
        self.assertEqual(h.out["reason"], "OFFICE_AI_NOTIFY=0")
        self.assertFalse(routes_reports.handle_post(_H("admin", "/api/reports/nic"), "/api/reports/nic", {}))   # neznámu cestu správcovi rieši app.py (404)
        self.assertFalse(routes_reports.handle_get(_H("user", "/api/groups"), "/api/groups"))                   # cudzie cesty sa netýka
        self.assertFalse(routes_reports.handle_post(_H("user", "/api/settings"), "/api/settings", {}))


def _citaj(*cesta):
    with open(os.path.join(ROOT, *cesta), encoding="utf-8") as f:
        return f.read()


class TZdrojeObrazovky(unittest.TestCase):
    def test_s2_menu_pohlad_a_nastavenia_podmienene_spravcom(self):
        app = _citaj("ui", "app.js")
        self.assertIn("if (window.Reports && Reports.navItem()) views.push(Reports.navItem());", app)   # položku menu dá len správcovi
        self.assertNotIn("if (window.Reports) views.push(Reports.navItem());", app)
        rep = _citaj("ui", "reports.js")
        self.assertIn("function navItem(){ return R.admin ?", rep)
        mount = rep[rep.index("async function mount(){"):]
        self.assertLess(mount.index("if (!R.admin)"), mount.index("await load(true)"))                     # pohľad (aj priamy odkaz #hlasenia) overí správcu pred volaním služby
        ms = rep[rep.index("function mountSettings(){"):]
        self.assertLess(ms.index("if (!R.admin) return;"), ms.index("load().then(renderSettings)"))
        self.assertIn("'/api/auth/me'", rep)
        nast = app[app.index("if (state.view==='settings')"):]
        nast = nast[:nast.index("\n")]
        blok = nast[nast.index("jaSpravca().then("):]
        blok = blok[:blok.index("});")]
        for volanie in ("loadAdminModules()", "Users.mount()", "AiMotor.mount()"):                          # správcovské sekcie Nastavení
            self.assertIn(volanie, blok, volanie)
            self.assertEqual(nast.count(volanie), 1, volanie)
        for volanie in ("loadAccounts()", "Policy.mount()", "Roles.mount()", "Tokens.mount()", "Audit.mount()"):   # tie, ktoré nesprávca používa, ostávajú
            self.assertIn(volanie, nast, volanie)
            self.assertNotIn(volanie, blok, volanie)
        self.assertIn("function jaSpravca()", _citaj("ui", "app_nastavenia.js"))

    def test_s2_mobil_hlasenia_neponuka(self):
        for f in sorted(os.listdir(os.path.join(ROOT, "ui", "m"))):
            if f.endswith(".js"):
                zdroj = _citaj("ui", "m", f)
                self.assertNotIn("/api/reports", zdroj, f)
                self.assertNotIn("Reports.", zdroj, f)


NODE = r"""
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(process.env.UI + '/reports.js', 'utf8');
async function beh(rola) {
  const volane = [], vlozene = [], root = { innerHTML: '' };
  const karta = { insertAdjacentHTML: (kam, h) => vlozene.push(h) };
  const odpoved = p => p === '/api/auth/me' ? { user: { id: 1, role: rola } } : { ok: true, settings: {}, modules: [], rows: [] };
  const g = { console, Tx, Txn, I18N, esc: x => x, toast() {}, renderRail() {},
    fetch: p => { volane.push(p); return Promise.resolve({ status: 200, json: () => Promise.resolve(odpoved(p)) }); } };
  g.window = g;
  g.document = { addEventListener() {}, getElementById: id => (id === 'reportsRoot' ? root : null), querySelector: () => null,
    querySelectorAll: s => (s === '.c-title' ? [{ textContent: '🔔 Upozornenia', closest: () => karta }] : []) };
  vm.runInNewContext(src, g);
  await new Promise(r => setTimeout(r, 20));
  const menu = g.Reports.navItem();
  await g.Reports.mount();
  g.Reports.mountSettings();
  await new Promise(r => setTimeout(r, 20));
  return { menu: menu ? menu.id : null, pohlad: root.innerHTML, nastavenia: vlozene.length, sluzba: volane.filter(p => p.indexOf('/api/reports/') === 0) };
}
(async () => { process.stdout.write(JSON.stringify({ user: await beh('user'), admin: await beh('admin') })); })();
"""


class TNode(unittest.TestCase):
    def test_s3_reports_js_pre_nespravcu_a_spravcu(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + NODE], capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, UI=os.path.join(ROOT, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout)
        self.assertIsNone(o["user"]["menu"])
        self.assertIn("Túto časť vidí len správca.", o["user"]["pohlad"])
        self.assertEqual(o["user"]["nastavenia"], 0)
        self.assertEqual(o["user"]["sluzba"], [])                                                          # nesprávca službu Hlásení nevolá vôbec
        self.assertEqual(o["admin"]["menu"], "hlasenia")
        self.assertEqual(o["admin"]["nastavenia"], 1)
        self.assertIn("/api/reports/overview", o["admin"]["sluzba"])
        self.assertIn("/api/reports/history?days=30", o["admin"]["sluzba"])


if __name__ == "__main__":
    unittest.main()
