"""„＋ Založiť prípad“ (25. 11. 2026) – src/modules/cases_create.py, POST /api/case_action {type: create}, ui/app_pripady.js, ui/m/m_pripady.js.
Z1 adresa → prípad odosielateľa (kind email) + pravidlo watch; malé písmená; vlastný názov na karte, podnadpis s adresou
Z2 doména aj „@doména“ → prípad domény; existujúce správy vo všetkých priečinkoch patria k prípadu, šum → info (ochrana)
Z3 neplatný vstup, prázdny vstup, pridlhý názov, verejná doména ako doména (adresa na verejnej doméne áno)
Z4 existujúci prípad: nezdvojí sa, zapne sa sledovanie, správa „Prípad už existuje – sledovanie zapnuté“, pravidlo case sa neoslabí
Z5 cudzí používateľ prípad nevidí; routa (200 / 400), audit s aktérom ui; „✓ Vyriešené“ a sledovanie z mailu názov neprepíšu
Z6 node: tlačidlo a formulár v Prípadoch (aj bez prípadov), karta prázdneho prípadu s „🔎 Otvoriť všetky“, mobil ＋
"""
import json
import os
import shutil
import subprocess
import time
import unittest

from tests import helpers
from src.store import db
from src.modules import cases, cases_create, policy
from src.api import routes_cases, serialize
from tests.i18n_obrazovka_node import s_vrstvou

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACC = "acc-test"
NOW = int(time.time())


class _H:
    def __init__(self, uid):
        self.path, self._u, self.out = "/api/case_action", {"id": uid, "name": "t", "email": "t@x", "role": "user"}, None

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, json.loads(body))


class TZalozenie(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("pripad_zalozenie")
        self.conn = c = helpers.init_db_isolated()
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (2,'Druhy','druhy@firma.test','x','','user')")
        helpers.seed_account(c, ACC, user_id=1)
        m = lambda uid, **k: helpers.seed_mail(c, ACC, uid, **k)   # noqa: E731
        self.r = {
            "a1": m(1, from_addr="jan@skusobna.test", subject="Ponuka", ts=NOW - 100),
            "a2": m(2, from_addr="jan@skusobna.test", subject="Archív", folder="archived", ts=NOW - 200),
            "a3": m(3, from_addr="eva@skusobna.test", subject="Kôš", folder="trash", ts=NOW - 300),
            "iny": m(4, from_addr="iny@ina.test", subject="Iné", ts=NOW - 50),
        }
        c.execute("UPDATE emails SET ai_category='noise'")
        c.commit()

    def tearDown(self):
        self.conn.close()

    def _cat(self, k):
        return self.conn.execute("SELECT ai_category FROM emails WHERE rowid=?", (self.r[k],)).fetchone()[0]

    def _cases(self, uid=1):
        return {x["id"]: x for x in serialize.cases(self.conn, uid)}

    def test_z1_adresa(self):
        res = cases_create.zaloz(1, "  Jan@Skusobna.TEST ", "Ján Skúšobný")
        self.assertTrue(res["ok"], res)
        self.assertEqual((res["id"], res["kind"], res["existed"], res["mails"]), ("jan@skusobna.test", "email", False, 2))
        self.assertEqual(res["sprava"], "Prípad jan@skusobna.test založený · správ: 2")
        p = policy.get_policy(self.conn, 1, "email:jan@skusobna.test")
        self.assertEqual((p["verdict"], p["scope"]), ("watch", "me"))
        c = self._cases()["jan@skusobna.test"]
        self.assertEqual((c["title"], c["kind"], c["watched"]), ("Ján Skúšobný", "email", True))
        self.assertTrue(c["sub"].endswith(" · jan@skusobna.test"), c["sub"])
        self.assertEqual(c["search_q"], "jan@skusobna.test")
        self.assertEqual((self._cat("a1"), self._cat("a2"), self._cat("a3"), self._cat("iny")), ("info", "info", "noise", "noise"))

    def test_z2_domena_a_zavinac(self):
        for vstup in ("@skusobna.test", "skusobna.test", "SKUSOBNA.test"):
            res = cases_create.zaloz(1, vstup)
            self.assertTrue(res["ok"], res)
            self.assertEqual((res["id"], res["kind"], res["mails"]), ("skusobna.test", "domain", 3))
        self.assertTrue(cases_create.zaloz(1, "@skusobna.test")["existed"])
        self.assertEqual(policy.get_policy(self.conn, 1, "domain:skusobna.test")["verdict"], "watch")
        c = self._cases()["skusobna.test"]
        self.assertEqual((c["title"], c["search_q"], c["mails"]), ("skusobna.test", "@skusobna.test", 2))   # karta: bez archívu (ako doteraz)
        self.assertNotIn(" · skusobna.test", c["sub"])                                                 # bez vlastného názvu podnadpis po starom
        self.assertEqual((self._cat("a1"), self._cat("a2"), self._cat("a3"), self._cat("iny")), ("info", "info", "info", "noise"))

    def test_z3_neplatny_vstup(self):
        for vstup in ("", "   ", "abc", "a@@b.test", "jan@", "@", "meno priezvisko@x.test", "x@-zle.test", "a..b@x.test", "x@y", "domena_s_podciarkou.test"):
            res = cases_create.zaloz(1, vstup)
            self.assertFalse(res["ok"], vstup)
            self.assertTrue(res["error"], vstup)
        self.assertEqual(cases_create.zaloz(1, "")["error"], "Zadaj adresu alebo doménu")
        self.assertIn("Neplatná adresa alebo doména", cases_create.zaloz(1, "abc")["error"])
        self.assertIn("Názov je pridlhý", cases_create.zaloz(1, "x@skusobna.test", "n" * 121)["error"])
        for vstup in ("gmail.com", "@Gmail.com", "seznam.cz"):
            res = cases_create.zaloz(1, vstup)
            self.assertFalse(res["ok"], vstup)
            self.assertIn("Verejná doména", res["error"])
        db.set_settings(self.conn, {"cases.freemail_domains": "posta.test"}, 1); self.conn.commit()
        self.assertFalse(cases_create.zaloz(1, "posta.test")["ok"])                     # zoznam rozšírený nastavením
        res = cases_create.zaloz(1, "niekto@gmail.com")                                   # adresa na verejnej doméne áno
        self.assertEqual((res["ok"], res["kind"]), (True, "email"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM cases WHERE user_id=1 AND id IN ('gmail.com','posta.test','abc')").fetchone()[0], 0)

    def test_z4_existujuci_pripad(self):
        cases.watch_case("jan@skusobna.test", 1, "email")
        cases.unwatch_case("jan@skusobna.test", 1)
        policy.set_policy(self.conn, 1, "email:jan@skusobna.test", "case", source="user"); self.conn.commit()
        res = cases_create.zaloz(1, "jan@skusobna.test", "Ján")
        self.assertEqual((res["ok"], res["existed"], res["sprava"]), (True, True, "Prípad už existuje – sledovanie zapnuté"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM cases WHERE user_id=1 AND id='jan@skusobna.test'").fetchone()[0], 1)
        row = db.get_case(self.conn, "jan@skusobna.test", 1)
        self.assertEqual((row["watched"], row["title"]), (1, "Ján"))
        self.assertEqual(policy.get_policy(self.conn, 1, "email:jan@skusobna.test")["verdict"], "case")   # silnejšie pravidlo ostáva
        res = cases_create.zaloz(1, "jan@skusobna.test")                                     # bez názvu → názov ostáva
        self.assertEqual(db.get_case(self.conn, "jan@skusobna.test", 1)["title"], "Ján")

    def test_z5_cudzi_routa_audit_nazov(self):
        h = _H(1)
        self.assertTrue(routes_cases.handle_post(h, "/api/case_action", {"type": "create", "value": "@skusobna.test", "title": "Skúšobná firma"}))
        code, d = h.out
        self.assertEqual((code, d["ok"], d["id"], d["title"]), (200, True, "skusobna.test", "Skúšobná firma"))
        h = _H(1)
        routes_cases.handle_post(h, "/api/case_action", {"type": "create", "value": "zle"})
        self.assertEqual((h.out[0], h.out[1]["ok"]), (400, False))
        self.assertNotIn("skusobna.test", self._cases(2))                                      # cudzí používateľ nevidí
        self.assertIsNone(db.get_case(self.conn, "skusobna.test", 2))
        self.assertIsNone(policy.get_policy(self.conn, 2, "domain:skusobna.test"))
        a = helpers.audit_rows(self.conn, "case_create", "skusobna.test")
        self.assertEqual((len(a), a[0]["actor"], a[0]["user_id"]), (1, "ui", 1))
        cases.resolve_case("skusobna.test", 1); cases.reopen_case("skusobna.test", 1)           # názov sa neprepíše na id
        cases.watch_from_mail("jan@skusobna.test", "skusobna.test", 1)
        self.assertEqual(self._cases()["skusobna.test"]["title"], "Skúšobná firma")
        self.assertFalse(routes_cases.handle_post(_H(1), "/api/case_action", {"type": "watch", "id": "x.test"}))   # iné typy ďalej v app.py


NODE = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const boxes = {};
const g = { state: { view: 'cases' }, CASES: [], window: {}, console, setTimeout, clearTimeout, Tx, Txn, I18N,
  esc: s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])),
  renderMD: s => String(s || ''), toast() {}, renderCenter() {}, renderRail() {}, renderCopilot() {}, $: () => null,
  document: { readyState: 'complete', addEventListener() {}, getElementById: id => boxes[id] || null, querySelector: () => null } };
g.window = g; vm.createContext(g);
vm.runInContext(fs.readFileSync(process.env.UI + '/app_pripady.js', 'utf8'), g);
// bez prípadov: tlačidlo aj miesto formulára
let html = g.viewCases();
assert.ok(html.includes('id="caseNewBtn"') && html.includes('data-act="casenew"') && html.includes('＋ Založiť prípad'), html);
assert.ok(html.includes('id="caseForm"') && html.includes('Žiadne sledované prípady'));
// formulár
boxes.caseForm = { innerHTML: '' };
g.caseFormShow();
const f = boxes.caseForm.innerHTML;
for (const x of ['data-caseform="1"', 'id="cfValue"', 'id="cfTitle"', 'id="cfCreate"', 'data-act="casecreate"', 'id="cfCancel"', 'data-act="casecancel"', 'Adresa alebo doména', 'Založiť', 'Zrušiť'])
  assert.ok(f.includes(x), x);
g.caseFormHide(); assert.strictEqual(boxes.caseForm.innerHTML, '');
// karta prázdneho prípadu (0 mailov) – vykreslí sa bez chyby a ponúkne „Otvoriť všetky“
const c = { id: 'jan@skusobna.test', title: 'Ján Skúšobný', sub: '0 mailov · 📧 odosielateľ · jan@skusobna.test', kind: 'email', ico: '◆', color: '#000',
  watched: true, analyzing: false, new_since: null, state: 'resolved', ai: '✦ 0 mailov · jan@skusobna.test', ai_summary: null, ai_recommendation: null,
  actions: { pending: 0, open: 0, items: [] }, mails: 0, tasks: 0, days: 1, timeline: [], timeline_mails: [], search_q: 'jan@skusobna.test' };
g.CASES.push(c);
html = g.viewCases();
assert.ok(html.includes('data-case="jan@skusobna.test"') && html.includes('Ján Skúšobný') && html.includes('id="caseNewBtn"'), html);
assert.ok(html.includes('data-hl-all="jan@skusobna.test"') && html.includes('🔎 Otvoriť všetky'), html);
assert.ok(html.includes('<b>0</b> mailov'));
console.log('OK');
"""

NODE_M = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
let scr = null, detail = null;
const mk = (tag, cls, txt) => ({ tag, className: cls || '', textContent: txt || '', kids: [], attrs: {}, append(...x) { this.kids.push(...x); }, setAttribute(k, v) { this.attrs[k] = v; }, focus() {} });
const M = { el: mk, btn: (cls, txt, fn) => Object.assign(mk('button', cls, txt), { fn }), api: async () => ({ ok: true }), toast() {}, dvakrat: b => b,
  data: async () => ({ CASES: [] }), st: { cur: 'pripady' }, screen: (k, o) => { scr = o; }, detail: fn => { detail = { body: mk('div'), foot: mk('div') }; fn(detail.body, detail.foot, () => {}); } };
vm.runInNewContext(fs.readFileSync(process.env.UI + '/m/m_pripady.js', 'utf8'), { M, Tx, Txn, I18N, document: { getElementById: () => mk('div') }, console });
assert.ok(scr && typeof scr.top === 'function');
const top = mk('div'); scr.top(top);
const plus = top.kids[0];
assert.strictEqual(plus.attrs['aria-label'], '＋ Založiť prípad');
plus.fn();
const ids = detail.body.kids.map(k => k.id).filter(Boolean);
assert.deepStrictEqual(ids, ['mCfValue', 'mCfTitle']);
assert.ok(detail.foot.kids.some(k => k.id === 'mCfCreate' && k.textContent === 'Založiť'));
console.log('OK');
"""


class TZalozenieObrazovka(unittest.TestCase):
    def _node(self, skript):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        env = dict(os.environ, UI=os.path.join(ROOT, "ui"))
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + skript], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("OK", p.stdout)

    def test_z6_formular_a_prazdna_karta(self):
        self._node(NODE)

    def test_z7_mobil(self):
        self._node(NODE_M)

    def test_z8_obsluha_klikov(self):
        with open(os.path.join(ROOT, "ui", "app_start.js"), encoding="utf-8") as fh:
            src = fh.read()
        for a in ("casenew", "casecreate", "casecancel"):
            self.assertIn("a==='%s'" % a, src)


if __name__ == "__main__":
    unittest.main()
