"""Mobilné zobrazenie – Správy, Skupiny, Nastavenia (18. 11. 2026, plans/plan-mobilne-zobrazenie-krok-spravy-skupiny-nastavenia-v1-2026-11-18.md).
Bez databázy a bez siete: zapojenie súborov (mapa STATIC, stránka ui/m/index.html, dlaždice Správy a Nastavenia na Portáli) a čistá
logika obrazoviek v programe node nad jadrom ui/m/m.js (bez prehliadača):
  M.spravy.tgCasti    záznam Telegramu → text správy + stavový riadok (čaká / nedoručené / zrušené)
  M.spravy.mailCasti  záznam e-mailu → od, komu, predmet, text (z údajov správy alebo z hlavičky v texte)
  M.spravy.zorad      neprečítané vlákna navrchu, potom podľa poslednej aktivity
  M.spravy.kanal / nahlad   značka kanála a jednoriadkový náhľad poslednej správy
  M.spravy.vetaCesty  veta o ceste Telegramu: otvorený / zamknutý rozhovor, oznam robota s pätičkou – znenie ako plná verzia
  M.spravy.moje / stopa / cas / denNazov
  M.skupiny.zorad     bez skrytých; skupiny s neprečítanými navrchu, potom podľa posledného mailu
  M.nastavenia.vek    minúty → „5 min“ / „2 h 5 min“ / „3 d“
"""
import json
import os
import shutil
import subprocess
import unittest

from src.api import routes_static
from src.modules import portal, tg_cesty

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOVE = ("m_spravy.js", "m_spravy_vlakno.js", "m_skupiny.js", "m_nastavenia.js")

from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402 – jazyková vrstva (22. 11. 2026): súbory mobilu volajú Tx(), Txn() a I18N

STUB = VRSTVA + r"""
const fs = require('fs'), path = require('path'), ui = process.env.UI_DIR;
const src = f => fs.readFileSync(path.join(ui, 'm', f), 'utf8');
Object.assign(globalThis, i18nVrstva(ui));
const M = new Function(src('m.js') + '\n;return M;')();          // jadro pri načítaní nesiaha na stránku
for (const f of ['m_spravy.js', 'm_spravy_vlakno.js', 'm_skupiny.js', 'm_nastavenia.js']) new Function('M', src(f))(M);
const S = M.spravy, out = {}, Z = JSON.parse(process.env.ZNACKY);
const hl = '📱 Telegram → kontakt\n👤 rozhovor\n\n';
out.tg = [S.tgCasti(hl + 'Dobrý deň,\n\nposielam podklady.' + Z.caka), S.tgCasti(hl + 'Text' + Z.nedorucene + 'kontakt robota zablokoval'),
          S.tgCasti(hl + 'Text' + Z.zrusene), S.tgCasti(hl + 'Doručená správa\n\ns odsekom'), S.tgCasti('bez hlavičky'), S.tgCasti(null)];
out.mail = [S.mailCasti({body: '✉️ e-mail\nOd: Aneta <a@x.sk>\nKomu: b@y.sk\nPredmet: Faktúra 12\n\nDobrý deň,\ntext.', meta: {}}),
            S.mailCasti({body: '✉️ e-mail\nOd: stará\nPredmet: starý\n\nTelo', meta: {from: 'nova@x.sk', to: 'ja@y.sk', subject: 'Nový'}}),
            S.mailCasti({body: '✉️ e-mail\n\nlen text'})];
const T = (id, unread, at, extra) => Object.assign({id, unread, last_msg_at: at, created_at: '2026-01-01T00:00:00'}, extra || {});
const vstup = [T(1, 0, '2026-11-18T10:00:00'), T(2, 3, '2026-11-10T10:00:00'), T(3, 0, null), T(4, 1, '2026-11-17T10:00:00'), T(5, 0, '2026-11-18T12:00:00')];
out.zorad = S.zorad(vstup).map(t => t.id);
out.zorad_vstup = vstup[0].id;
out.kanal = [S.kanal({last_preview: '✉️ e-mail\nOd: a\nPredmet: Ponuka\n\ntext'}), S.kanal({last_preview: '📱 Telegram\nkto\n\nAhoj  svet'}), S.kanal({last_preview: 'Ahoj'}), S.kanal({})];
out.nahlad = [S.nahlad({last_preview: '✉️ e-mail\nOd: a\nPredmet: Ponuka\n\ntext'}), S.nahlad({last_preview: '✉️ e-mail'}), S.nahlad({last_preview: '📱 Telegram\nkto\n\nAhoj  svet\nznova'}),
              S.nahlad({last_preview: '📱 Telegram'}), S.nahlad({last_preview: 'Ahoj\n  všetci'}), S.nahlad({})];
const tg = {rozhovor: {stav: 'zamknute', dovod: 'kontakt v rozhovore nepísal posledných 24 hodín (pravidlo Telegramu)'}, oznam: {stav: 'neoverene', paticka: 'Odpíšte prosím správcovi.'}};
out.veta = {
  chat: S.vetaCesty(tg, 'chat'), bez: S.vetaCesty(null, 'telegram'),
  zamknute: S.vetaCesty(tg, 'telegram'),
  otvorene: S.vetaCesty({rozhovor: {stav: 'otvorene', do: 'x'}, oznam: {}}, 'telegram', '19. 11. 2026 10:00'),
  oznam: S.vetaCesty(tg, 'tg_oznam'),
  oznam_funguje: S.vetaCesty({rozhovor: {}, oznam: {stav: 'funguje', paticka: 'P'}}, 'tg_oznam').length,
  oznam_neda: S.vetaCesty({rozhovor: {}, oznam: {stav: 'neda_sa', dovod: 'kontakt robota zablokoval', paticka: 'P'}}, 'tg_oznam')[2],
};
out.moje = [S.moje({direction: 'out', kind: 'telegram'}, 1), S.moje({direction: 'in', kind: 'telegram', sender_id: 1}, 1), S.moje({kind: 'claude'}, 1),
            S.moje({kind: 'text', sender_id: 1}, 1), S.moje({kind: 'text', sender_id: 2}, 1), S.moje({kind: 'email', direction: 'in', sender_id: 1}, 1)];
const V = (msgs, tgs, status) => ({status: status || 'open', tg: tgs, messages: msgs});
const m1 = {id: 1, body: 'abc', meta: {tg_stav: 'caka'}}, m1b = {id: 1, body: 'abc', meta: {tg_stav: 'zrusene'}};
out.stopa = [S.stopa(V([m1], tg)) === S.stopa(V([m1], tg)), S.stopa(V([m1], tg)) !== S.stopa(V([m1b], tg)), S.stopa(V([m1], tg)) !== S.stopa(V([m1, {id: 2, body: ''}], tg)),
             S.stopa(V([m1], tg)) !== S.stopa(V([m1], {rozhovor: {stav: 'otvorene'}, oznam: {stav: 'neoverene'}})), S.stopa(V([m1], tg)) !== S.stopa(V([m1], tg, 'closed')), typeof S.stopa(null)];
const teraz = new Date(2026, 10, 18, 15, 0);
const iso = (y, mo, d, h, mi) => new Date(y, mo - 1, d, h, mi).toISOString();
out.cas = [S.cas(iso(2026, 11, 18, 9, 5), false, teraz), S.cas(iso(2026, 11, 17, 9, 5), false, teraz), S.cas(iso(2025, 12, 31, 9, 5), false, teraz), S.cas(iso(2026, 11, 19, 10, 0), true, teraz), S.cas('', false, teraz), S.cas('nie', false, teraz)];
out.den = [S.denNazov(iso(2026, 11, 18, 1, 0), teraz), S.denNazov(iso(2026, 11, 17, 23, 0), teraz), S.denNazov(iso(2026, 11, 14, 12, 0), teraz), S.denNazov(iso(2025, 11, 18, 12, 0), teraz)];
out.kb = [S.kb(10), S.kb(20480), S.kb(3 * 1048576)];
out.kratko = [S.kratko('Aneta Nová <a@x.sk>, b@y.sk'), S.kratko('<a@x.sk>'), S.kratko('')];
const G = (id, unread, last_ts, hidden) => ({id, unread, last_ts, hidden});
const gv = [G('a', 0, 50), G('b', 2, 10), G('skryta', 9, 99, 1), G('c', 7, 5), G('d', 0, 80), G('e', 2, 20)];
out.skupiny = M.skupiny.zorad(gv).map(g => g.id);
out.skupiny_vstup = gv[0].id;
out.vek = [M.nastavenia.vek(null), M.nastavenia.vek(5), M.nastavenia.vek(125), M.nastavenia.vek(4320)];
out.ma = [M.ma('spravy'), M.ma('skupiny'), M.ma('nastavenia')];
console.log(JSON.stringify(out));
"""


class MobilSpravySkupinyNastavenia(unittest.TestCase):
    def test_zapojenie(self):
        for f in NOVE:
            self.assertEqual(routes_static.STATIC.get("/m/" + f), ("m/" + f, "application/javascript; charset=utf-8"))
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "ui", "m", f)), f)
        with open(os.path.join(ROOT, "ui", "m", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        poradie = [html.index(f'<script src="/m/{f}"></script>') for f in ("m.js", "m_posta.js", "m_pripady.js") + NOVE + ("m_viac.js", "m_start.js")]
        self.assertEqual(poradie, sorted(poradie))          # Správy pred vláknom (spoločná logika), všetko pred „Viac“ a štartom
        self.assertEqual(portal.MOBIL.get("messages"), "spravy")
        self.assertEqual(portal.MOBIL.get("settings"), "nastavenia")
        for f in NOVE + ("m_viac.js", "m_pripady.js"):       # pravidlá stránky: text len cez textContent, žiadne okná s otázkou, žiadne štýly v kóde
            with open(os.path.join(ROOT, "ui", "m", f), encoding="utf-8") as fh:
                kod = fh.read()
            for zakazane in ("innerHTML", "insertAdjacentHTML", "alert(", "confirm(", "prompt(", ".style.", "pripravuje sa", "/api/msg/upload"):
                self.assertNotIn(zakazane, kod, f)
            self.assertLessEqual(kod.count("\n"), 250, f)    # plán: súbor obrazovky najviac 250 riadkov

    def test_logika_node(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        ui = os.path.join(ROOT, "ui")
        for f in ("m.js",) + NOVE + ("m_viac.js", "m_pripady.js"):
            r = subprocess.run(["node", "--check", os.path.join(ui, "m", f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        znacky = json.dumps({"caka": tg_cesty.CAKA, "nedorucene": tg_cesty.NEDORUCENE, "zrusene": tg_cesty.ZRUSENE})   # značky stavu zo služby – obrazovka ich musí rozoznať
        r = subprocess.run(["node", "-e", STUB], capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, UI_DIR=ui, ZNACKY=znacky, TZ="Europe/Bratislava"))
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout)
        self.assertEqual(o["tg"], [{"body": "Dobrý deň,\n\nposielam podklady.", "sys": "⏳ čaká na doručenie mostom"},
                                   {"body": "Text", "sys": "⚠️ nedoručené – kontakt robota zablokoval"},
                                   {"body": "Text", "sys": "🚫 zrušené"},
                                   {"body": "Doručená správa\n\ns odsekom", "sys": ""}, {"body": "bez hlavičky", "sys": ""}, {"body": "", "sys": ""}])
        self.assertEqual(o["mail"], [{"from": "Aneta <a@x.sk>", "to": "b@y.sk", "subj": "Faktúra 12", "text": "Dobrý deň,\ntext."},
                                     {"from": "nova@x.sk", "to": "ja@y.sk", "subj": "Nový", "text": "Telo"},
                                     {"from": "", "to": "", "subj": "(bez predmetu)", "text": "len text"}])
        self.assertEqual(o["zorad"], [4, 2, 5, 1, 3])       # neprečítané (podľa aktivity), potom ostatné podľa aktivity; bez správy = čas vzniku
        self.assertEqual(o["zorad_vstup"], 1)
        self.assertEqual(o["kanal"], ["✉️", "📱", "💬", "💬"])
        self.assertEqual(o["nahlad"], ["Ponuka", "e-mail", "Ahoj svet znova", "Telegram", "Ahoj všetci", ""])
        v = o["veta"]
        self.assertEqual(v["chat"], [])
        self.assertEqual(v["bez"], [])
        self.assertEqual(v["zamknute"], [{"t": "zamok", "s": "🔒 Rozhovor je zamknutý – " + tg_cesty.DOVOD_OKNO + "."},
                                         {"t": "text", "s": " Odomkne ho správa kontaktu vo vašom rozhovore; dovtedy 📣 oznam robota alebo ✉️ e-mail."}])
        self.assertEqual(v["otvorene"], [{"t": "text", "s": "👤 Príde do vášho súkromného rozhovoru (robot v tvojom profile). Rozhovor je otvorený do 19. 11. 2026 10:00."}])
        self.assertEqual(v["oznam"], [{"t": "text", "s": "📣 Pošle robot centrály pod svojím menom; kontakt naň nemôže odpovedať. Na koniec sa pridá: "},
                                      {"t": "paticka", "s": "„Odpíšte prosím správcovi.“"},
                                      {"t": "text", "s": " Robot tomuto kontaktu ešte nepísal – ak si ho kontakt nespustil, Telegram oznam odmietne."}])
        self.assertEqual(v["oznam_funguje"], 2)
        self.assertEqual(v["oznam_neda"], {"t": "zamok", "s": " 🔒 Oznam robota zatiaľ nejde – kontakt robota zablokoval."})
        self.assertEqual(o["moje"], [True, False, True, True, False, False])
        self.assertEqual(o["stopa"], [True, True, True, True, True, "string"])
        self.assertEqual(o["cas"], ["09:05", "17. 11.", "31. 12. 2025", "19. 11. 2026 10:00", "", ""])
        self.assertEqual(o["den"], ["Dnes", "Včera", "sobota 14. 11.", "utorok 18. 11. 2025"])
        self.assertEqual(o["kb"], ["1 kB", "20 kB", "3.0 MB"])
        self.assertEqual(o["kratko"], ["Aneta Nová", "<a@x.sk>", ""])
        self.assertEqual(o["skupiny"], ["c", "e", "b", "d", "a"])
        self.assertEqual(o["skupiny_vstup"], "a")
        self.assertEqual(o["vek"], ["vek neznámy", "5 min", "2 h 5 min", "3 d"])
        self.assertEqual(o["ma"], [True, True, True])


if __name__ == "__main__":
    unittest.main()
