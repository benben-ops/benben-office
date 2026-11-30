"""Mobilné zobrazenie – Úlohy, Kalendár, Prípady (18. 11. 2026, plans/plan-mobilne-zobrazenie-krok-ulohy-kalendar-pripady-v1-2026-11-18.md).
Bez databázy a bez siete: zapojenie súborov (mapa STATIC, stránka ui/m/index.html, dlaždica Kalendár na Portáli) a čistá logika
obrazoviek v programe node nad jadrom ui/m/m.js (bez prehliadača):
  M.ulohy.skupiny     otvorené úlohy → po termíne / dnes / tento týždeň (do 7 dní) / neskôr / bez termínu, v skupine podľa termínu
  M.kalendar.agenda   dni od dnes na N dní, udalosti podľa času pred úlohami, dnešok vždy, minulosť a neskoršie dni mimo
  M.kalendar.denNazov Dnes / Zajtra / deň v týždni
  M.pripady.zorad     akcia → úloha aktívna → čaká odpoveď → info, pri zhode viac nových správ vyššie
  M.dataParse         zoznamy z textu /data.js (riadok „const NÁZOV = <JSON>;“); chýbajúci názov alebo poškodený riadok → null
"""
import json
import os
import shutil
import subprocess
import unittest

from src.api import routes_static
from src.modules import portal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOVE = ("m_ulohy.js", "m_kalendar.js", "m_pripady.js")

from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402 – jazyková vrstva (22. 11. 2026): súbory mobilu volajú Tx(), Txn() a I18N

STUB = VRSTVA + r"""
const fs = require('fs'), path = require('path'), ui = process.env.UI_DIR;
const src = f => fs.readFileSync(path.join(ui, 'm', f), 'utf8');
Object.assign(globalThis, i18nVrstva(ui));
const M = new Function(src('m.js') + '\n;return M;')();          // jadro pri načítaní nesiaha na stránku
for (const f of ['m_ulohy.js', 'm_kalendar.js', 'm_pripady.js']) new Function('M', src(f))(M);
const out = {};
const T = (id, due) => ({id, due, title: id});
const sk = M.ulohy.skupiny([T('bez', ''), T('neskor', '2026-12-24'), T('tyz2', '2026-11-25'), T('dnes', '2026-11-18T10:00'), T('po2', '2026-11-17'),
                            T('po1', '2026-10-01'), T('tyz1', '2026-11-19'), T('hranica', '2026-11-26'), T('zly', 'zajtra')], '2026-11-18');
out.skupiny = sk.map(g => [g.k, g.nazov, g.items.map(t => t.id)]);
out.skupiny_prazdne = M.ulohy.skupiny([], '2026-11-18');
out.plus = [M.ulohy.plus('2026-11-28', 7), M.ulohy.plus('2026-12-31', 1), M.ulohy.plus('2028-02-28', 1)];
const E = (id, start) => ({id, start, summary: id});
const ag = M.kalendar.agenda([E('e-neskor', '2026-12-02T08:00:00'), E('e-vcera', '2026-11-17T08:00:00'), E('e-zajtra-b', '2026-11-19T15:00:00'),
                              E('e-zajtra-a', '2026-11-19T09:30:00'), E('e-cely', '2026-11-19'), E('e-posledny', '2026-12-01T23:00:00'), E('e-zly', '')],
                             [T('u-zajtra', '2026-11-19'), T('u-po', '2026-11-10'), T('u-bez', ''), T('u-20', '2026-11-20')], '2026-11-18', 14);
out.agenda = ag.map(g => [g.den, g.items.map(x => (x.e || x.t).id)]);
out.agenda_typy = ag[1].items.map(x => x.typ);
out.dni = [M.kalendar.denNazov('2026-11-18', '2026-11-18'), M.kalendar.denNazov('2026-11-19', '2026-11-18'), M.kalendar.denNazov('2026-11-22', '2026-11-18')];
const C = (id, state, n, akcie) => ({id, state, new_since: n, actions: {items: Array.from({length: akcie || 0}, () => ({open: true}))}});
const vstup = [C('info', 'info', 9), C('caka', 'awaiting_reply', 0), C('akcia-1', 'action_pending', 1), C('uloha', 'task_active', 0), C('akcia-5', 'action_pending', 5), C('neznamy', 'cosi', 0), C('akcia-1b', 'action_pending', 1, 3)];
out.zorad = M.pripady.zorad(vstup).map(c => c.id);
out.zorad_vstup_bez_zmeny = vstup[0].id;
const js = '/* x */\nconst MAILS = [{"subj":"a; const EVENTS = 1"}];\nconst EVENTS = [{"id":"1","summary":"Porada; streda"}];\nconst CASES = [];';
out.data = M.dataParse(js, ['EVENTS', 'CASES']);
out.data_chyba = M.dataParse(js, ['TASKS']);
out.data_zle = M.dataParse('const EVENTS = [{;', ['EVENTS']);
out.ma = [M.ma('ulohy'), M.ma('kalendar'), M.ma('pripady'), M.ma('nie')];
console.log(JSON.stringify(out));
"""


class MobilUlohyKalendarPripady(unittest.TestCase):
    def test_zapojenie(self):
        for f in NOVE:
            self.assertEqual(routes_static.STATIC.get("/m/" + f), ("m/" + f, "application/javascript; charset=utf-8"))
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "ui", "m", f)), f)
        with open(os.path.join(ROOT, "ui", "m", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        poradie = [html.index(f'<script src="/m/{f}"></script>') for f in ("m.js", "m_posta.js") + NOVE + ("m_viac.js", "m_start.js")]
        self.assertEqual(poradie, sorted(poradie))          # Úlohy pred Kalendárom (spoločné úlohy), všetko pred štartom
        self.assertEqual({k: portal.MOBIL.get(k) for k in ("triage", "tasks", "calendar", "cases")},   # ďalšie obrazovky pribudli neskôr (test_mobil_spravy_skupiny.py)
                         {"triage": "posta", "tasks": "ulohy", "calendar": "kalendar", "cases": "pripady"})
        for f in NOVE + ("m_viac.js",):                      # pravidlá stránky: text len cez textContent, žiadne okná s otázkou, žiadne štýly v kóde
            with open(os.path.join(ROOT, "ui", "m", f), encoding="utf-8") as fh:
                kod = fh.read()
            for zakazane in ("innerHTML", "alert(", "confirm(", "prompt(", ".style.", "pripravuje sa"):
                self.assertNotIn(zakazane, kod, f)

    def test_logika_node(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        ui = os.path.join(ROOT, "ui")
        for f in ("m.js",) + NOVE + ("m_viac.js",):
            r = subprocess.run(["node", "--check", os.path.join(ui, "m", f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(["node", "-e", STUB], capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, UI_DIR=ui))
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout)
        self.assertEqual(o["skupiny"], [["late", "Po termíne", ["po1", "po2"]], ["today", "Dnes", ["dnes"]],
                                        ["week", "Tento týždeň", ["tyz1", "tyz2"]], ["later", "Neskôr", ["hranica", "neskor"]],
                                        ["none", "Bez termínu", ["bez", "zly"]]])
        self.assertEqual(o["skupiny_prazdne"], [])
        self.assertEqual(o["plus"], ["2026-12-05", "2027-01-01", "2028-02-29"])
        self.assertEqual(o["agenda"], [["2026-11-18", []], ["2026-11-19", ["e-cely", "e-zajtra-a", "e-zajtra-b", "u-zajtra"]],
                                       ["2026-11-20", ["u-20"]], ["2026-12-01", ["e-posledny"]]])
        self.assertEqual(o["agenda_typy"], ["udalost", "udalost", "udalost", "uloha"])
        self.assertEqual(o["dni"], ["Dnes · streda 18. 11.", "Zajtra · štvrtok 19. 11.", "nedeľa 22. 11."])
        self.assertEqual(o["zorad"], ["akcia-5", "akcia-1b", "akcia-1", "uloha", "caka", "info", "neznamy"])
        self.assertEqual(o["zorad_vstup_bez_zmeny"], "info")
        self.assertEqual(o["data"], {"EVENTS": [{"id": "1", "summary": "Porada; streda"}], "CASES": []})
        self.assertIsNone(o["data_chyba"])
        self.assertIsNone(o["data_zle"])
        self.assertEqual(o["ma"], [True, True, True, False])


if __name__ == "__main__":
    unittest.main()
