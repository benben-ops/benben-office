"""Správy – značka stavu doručenia v náhľade poslednej správy (24. 11. 2026, oprava pre verziu 0.18.6).

Príčina: náhľad v zozname vlákien bol prvých 120 znakov záznamu (src/modules/messages.py list_threads) – záznam Telegramu má dvojriadkovú
hlavičku, takže značka na konci („⏳ čaká na doručenie mostom“) prišla orezaná („⏳ čaká na doručenie“, v anglickej obrazovke potom ostala
slovenská) a v zozname ju ešte orezal okraj riadku (jednoriadkový náhľad s „…“) – v plnej verzii, na mobile aj v plávajúcom okne.
Oprava: služba značku na konci náhľadu neskracuje (messages.nahlad); obrazovky ju v zozname ukazujú na vlastnom riadku, bez dôvodu
(dôvod je vo vlákne), v jazyku obrazovky. Vlákno samotné (stavový riadok pod bublinou) sa nemení."""
import json
import os
import re
import shutil
import subprocess
import unittest

from tests.i18n_obrazovka_node import s_vrstvou
from src.modules import messages

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "ui")
HLAVA = "📱 Telegram (odoslaná) · 2026-11-24T18:01:00\nKomu: Jana Vzorová (Telegram 7000031)\n\n"


def zdroj(cesta):
    with open(os.path.join(ROOT, cesta), encoding="utf-8") as f:
        return f.read()


class Nahlad(unittest.TestCase):
    def test_01_sluzba_znacku_neskracuje(self):
        for znacka in ("⏳ čaká na doručenie mostom", "⚠️ nedoručené – kontakt do rozhovoru 24 hodín nenapísal", "🚫 zrušené", "✖ nedoručené"):
            for text in ("Ešte jedna správa.", "Dlhý text správy " * 12):
                telo = HLAVA + text + "\n\n" + znacka
                n = messages.nahlad(telo)
                self.assertTrue(n.endswith("\n\n" + znacka), n)
                self.assertTrue(n.startswith(HLAVA), n)                                   # hlavička záznamu ostáva (obrazovka podľa nej pozná Telegram)
                self.assertEqual(n, telo if len(telo) <= messages.NAHLAD_MAX else telo[:min(len(HLAVA + text), messages.NAHLAD_MAX)] + "\n\n" + znacka)
        for telo in ("krátka správa", "a" * 300, HLAVA + "x" * 200, "chat\n\nodsek " * 30, None):    # bez značky ako doteraz: prvých 120 znakov
            self.assertEqual(messages.nahlad(telo), (telo or "")[:120])

    def test_02_mobil_znacka_na_vlastnom_riadku_v_jazyku_obrazovky(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        skript = r"""
const fs = require('fs'), path = require('path'), ui = process.env.UI_DIR, src = f => fs.readFileSync(path.join(ui, 'm', f), 'utf8');
const M = new Function(src('m.js') + '\n;return M;')();
for (const f of ['m_spravy.js']) new Function('M', src(f))(M);
const H = JSON.parse(process.env.HLAVA), S = M.spravy;
console.log(JSON.stringify([S.znackaDorucenia({last_preview: H + 'Text\n\n⏳ čaká na doručenie mostom'}),
  S.znackaDorucenia({last_preview: H + 'Text\n\n⚠️ nedoručené – kontakt robota zablokoval'}), S.znackaDorucenia({last_preview: H + 'Text\n\n🚫 zrušené'}),
  S.znackaDorucenia({last_preview: H + 'Doručená'}), S.znackaDorucenia({last_preview: 'chat\n\n⏳ text'}), S.znackaDorucenia({})]));
"""
        r = subprocess.run(["node", "-e", s_vrstvou(UI) + skript], capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, UI_DIR=UI, HLAVA=json.dumps(HLAVA)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["⏳ čaká na doručenie mostom", "⚠️ nedoručené", "🚫 zrušené", "", "", ""])
        m = zdroj("ui/m/m_spravy.js")
        self.assertIn("if (z) b.append(el('div', 'm-sub', z));", m)
        self.assertEqual(len(re.findall(r"\n  function znacka\w*\(", m)), 2)                # dve rôzne funkcie (počítadlo a značka doručenia), nie jedno meno dvakrát

    def test_03_plna_verzia_a_plavajuce_okno(self):
        js = zdroj("ui/messages.js")
        self.assertIn("function previewParts(t)", js)
        self.assertIn('${pv.z?`<div class="p z">${esc2(pv.z)}</div>`:\'\'}', js)
        self.assertIn(".msg2-row .p.z { white-space:normal; }", zdroj("ui/styles.css"))
        w = zdroj("ui/msgwidget.js")
        self.assertIn("startsWith('📱') ? tgTelo(t.last_preview).replace(ZNACKA, '')", w)
        self.assertIn('<div class="msgw-muted msgw-small">${esc(znacka(t))}</div>', w)
        if not shutil.which("node"):
            return
        # funkcie náhľadu plnej verzie vyňaté zo súboru a spustené v node (súbor sám je jeden blok, ktorý pri načítaní siaha na stránku)
        casti = [re.search(r"\n  function %s\(.*?\n  }\n" % f, js, re.S).group(0) for f in ("preview", "previewParts", "tgParts")]
        casti += [re.search(r"\n  const %s = .*?\n" % c, js).group(0) for c in ("tgSys", "tgTelo")]
        skript = "".join(casti) + r"""
const H = JSON.parse(process.env.HLAVA), sk = [previewParts({last_preview: H + 'Ešte jedna správa.\n\n⏳ čaká na doručenie mostom'}),
  previewParts({last_preview: H + 'Text\n\n⚠️ nedoručené – kontakt robota zablokoval'}), previewParts({last_preview: H + 'Doručená\n\ns odsekom'}), previewParts({last_preview: 'chat'})];
console.log(JSON.stringify(sk));
"""
        r = subprocess.run(["node", "-e", s_vrstvou(UI) + skript], capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, HLAVA=json.dumps(HLAVA)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [{"text": "Ešte jedna správa.", "z": "⏳ čaká na doručenie mostom"}, {"text": "Text", "z": "⚠️ nedoručené"},
                                                {"text": "Doručená s odsekom", "z": ""}, {"text": "chat", "z": ""}])


if __name__ == "__main__":
    unittest.main()
