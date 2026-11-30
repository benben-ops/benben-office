"""Kalendár – viacdňová udalosť v každom dni, cez ktorý trvá (24. 11. 2026, oprava pre verziu 0.18.6).

Plná obrazovka (ui/app_pohlady.js, mesačná mriežka viewCalendar) aj mobil (ui/m/m_kalendar.js, agenda /m?o=kalendar):
  - udalosť 2027-03-04 09:00 – 2027-03-07 18:00 je v dňoch 4., 5., 6. a 7. 3.; čas začiatku len v prvom dni;
  - cez hranicu týždňa (4. 3. 2027 je štvrtok – udalosť pokračuje do nedele a ďalšia do pondelka) aj mesiaca (koniec februára → marec);
  - koniec presne o polnoci patrí ešte predošlému dňu; bez konca = len deň začiatku; jednodňová udalosť sa ukáže ako doteraz.
Plná verzia nemá týždenný ani denný pohľad (len mesiac a zoznam pod ním); dennú agendu má mobil."""
import json
import os
import shutil
import subprocess
import unittest

from tests.i18n_obrazovka_node import s_vrstvou

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "ui")

SKRIPT = r"""
const fs = require('fs'), path = require('path'), vm = require('vm');
const out = {};
const E = (id, start, end, summary) => ({id, start, end, summary: summary || id, when: '', location: '', notes: ''});
const VIAC = E('viac', '2027-03-04T09:00:00', '2027-03-07T18:00:00', 'Veľtrh');
const UDALOSTI = [E('feb', '2027-02-26T14:00:00', '2027-03-02T10:00:00'), VIAC, E('jeden', '2027-03-05T08:30:00', '2027-03-05T09:30:00'),
                  E('polnoc', '2027-03-07T20:00:00', '2027-03-09T00:00:00'), E('bez-konca', '2027-03-10T10:00:00', ''), E('zly', '', '')];

// plná obrazovka: súbor app_pohlady.js v samostatnom kontexte, len to, čo mriežka mesiaca potrebuje
const g = { Tx, Txn, I18N, window: {}, document: {}, EVENTS: UDALOSTI, esc: s => String(s), emptyState: () => '' };
vm.runInNewContext(fs.readFileSync(path.join(process.env.UI_DIR, 'app_pohlady.js'), 'utf8') + '\n;this.calDniUdalosti = calDniUdalosti; this.viewCalendar = viewCalendar; this.nastav = r => { calRef = r; };', g);
out.dni_plna = UDALOSTI.map(e => [e.id, g.calDniUdalosti(e, '2027-03-01', '2027-03-31')]);
out.dni_feb = g.calDniUdalosti(UDALOSTI[0], '2027-02-01', '2027-02-28');
const bunky = mesiac => {
  g.nastav(mesiac);
  const h = g.viewCalendar(), grid = h.slice(h.indexOf('<div class="cal-grid">'), h.indexOf('<div id="eventForm">')), von = {};
  for (const c of grid.split('<div class="cal-cell').slice(1)) {
    const n = (c.match(/<div class="cal-num">(\d+)<\/div>/) || [])[1];
    if (n) von[n] = [...c.matchAll(/<div class="cal-ev"[^>]*>([^<]*)<\/div>/g)].map(m => m[1]);
  }
  return von;
};
out.marec = bunky({y: 2027, m: 2});
out.februar = bunky({y: 2027, m: 1});

// mobil: agenda od 2027-03-03 na 14 dní
const M = new Function(fs.readFileSync(path.join(process.env.UI_DIR, 'm', 'm.js'), 'utf8') + '\n;return M;')();
for (const f of ['m_ulohy.js', 'm_kalendar.js']) new Function('M', fs.readFileSync(path.join(process.env.UI_DIR, 'm', f), 'utf8'))(M);
const ag = M.kalendar.agenda(UDALOSTI, [], '2027-03-01', 14);
out.agenda = ag.map(d => [d.den, d.items.map(x => x.e.id + (x.prvy ? '' : '+') + (x.cas ? ' ' + x.cas : ''))]);
out.riadok = [M.kalendar.casRiadku(VIAC, true), M.kalendar.casRiadku(VIAC, false), M.kalendar.casRiadku(UDALOSTI[2], true), M.kalendar.casRiadku(UDALOSTI[3], true)];
out.dni_mobil = M.kalendar.dniUdalosti(VIAC, '2027-03-05', '2027-03-06');
console.log(JSON.stringify(out));
"""


class KalendarViacdnove(unittest.TestCase):
    def test_mriezka_a_agenda(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        r = subprocess.run(["node", "-e", s_vrstvou(UI) + SKRIPT], capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, UI_DIR=UI))
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout)
        self.assertEqual(dict(o["dni_plna"]), {"feb": ["2027-03-01", "2027-03-02"], "viac": ["2027-03-04", "2027-03-05", "2027-03-06", "2027-03-07"],
                                               "jeden": ["2027-03-05"], "polnoc": ["2027-03-07", "2027-03-08"], "bez-konca": ["2027-03-10"], "zly": []})
        self.assertEqual(o["dni_feb"], ["2027-02-26", "2027-02-27", "2027-02-28"])                         # hranica mesiaca
        m = o["marec"]
        self.assertEqual((m["1"], m["2"], m["3"]), (["feb"], ["feb"], []))                                # pokračovanie z februára bez času
        self.assertEqual((m["4"], m["5"], m["6"], m["7"]), (["09:00 Veľtrh"], ["Veľtrh", "08:30 jeden"], ["Veľtrh"], ["Veľtrh", "20:00 polnoc"]))
        self.assertEqual((m["8"], m["9"], m["10"]), (["polnoc"], [], ["10:00 bez-konca"]))               # 7. 3. je nedeľa → 8. 3. pondelok (nový týždeň)
        self.assertEqual(o["februar"]["26"], ["14:00 feb"]); self.assertEqual((o["februar"]["27"], o["februar"]["28"]), (["feb"], ["feb"]))
        self.assertEqual(o["agenda"][:10], [["2027-03-01", ["feb+"]], ["2027-03-02", ["feb+"]], ["2027-03-04", ["viac 09:00"]], ["2027-03-05", ["viac+", "jeden 08:30"]],
                                            ["2027-03-06", ["viac+"]], ["2027-03-07", ["viac+", "polnoc 20:00"]], ["2027-03-08", ["polnoc+"]], ["2027-03-10", ["bez-konca 10:00"]]][:10])
        self.assertEqual(o["riadok"], ["09:00 (do 7. 3. 2027 18:00)", "(do 7. 3. 2027 18:00)", "08:30 – 09:30", "20:00 (do 8. 3. 2027)"])
        self.assertEqual(o["dni_mobil"], ["2027-03-05", "2027-03-06"])


if __name__ == "__main__":
    unittest.main()
