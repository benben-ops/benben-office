"""Hľadanie vo všetkých priečinkoch (25. 11. 2026) – src/modules/hladanie.py, GET /api/hladaj, ui/hladanie.js, „Otvoriť“ v Prípadoch.
H1 sekcie v pevnom poradí, jedna správa len v jednej sekcii (čaká sa → Čaká sa na odpoveď; s ✔ Hotovo → Doručené), Archív a Kôš zahrnuté
H2 „@doména“: odosielateľ aj adresát, nie podobná doména (…sk.evil.com); Navrhnuté, Odoslaná (Komu/Kópia), Správy (vlákno prípadu, bez e-mailových záznamov)
H3 celá adresa: odosielateľ alebo adresát; v Odoslanej podľa príjemcu (nie odosielateľa)
H4 viditeľnosť: iný používateľ nevidí cudzie maily, odoslané, návrhy ani vlákna; bez modulu Správy sekcia Správy prázdna
H5 text bez ohľadu na veľkosť písmen aj s diakritikou; prázdny dopyt; limit + „zobraziť ďalšie“ (sekcia + od)
H6 routa: odpoveď, neznáma sekcia 400; zoznam prípadov nesie timeline_mails (rowid) a search_q
H7 node: ui/hladanie.js skladá sekcie v poradí, prázdne vynechá, prázdny výsledok = „Nič sa nenašlo v žiadnom priečinku“; syntax súborov
"""
import json
import os
import shutil
import subprocess
import time
import unittest

from tests import helpers
from src.store import db
from src.modules import hladanie
from src.api import routes_hladanie, serialize
from tests.i18n_obrazovka_node import s_vrstvou

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACC, ACC2 = "acc-test", "acc-other"
NOW = int(time.time())


class _H:
    def __init__(self, uid, path):
        self.path, self._u, self.out = path, {"id": uid, "name": "t", "email": "t@x", "role": "user"}, None

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, body)


class THladanie(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("hladanie")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@firma.test' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (2,'Druhy','druhy@firma.test','x','','user')")
        c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (1,'msg',1,'')")
        helpers.seed_account(c, ACC, user_id=1)
        helpers.seed_account(c, ACC2, user_id=2, email="other@example.test")
        m = lambda uid, **k: helpers.seed_mail(c, ACC, uid, **k)   # noqa: E731
        self.r = {
            "inbox": m(1, from_addr="jana@skola.test", subject="Informácie pre rodičov", ts=NOW - 100),
            "wait": m(2, from_addr="riaditel@skola.test", subject="Erasmus+ Cyprus", ts=NOW - 50),
            "wait_done": m(3, from_addr="riaditel@skola.test", subject="Vybavené čakanie", ts=NOW - 60),
            "arch": m(4, from_addr="jana@skola.test", subject="Starý archív", folder="archived", ts=NOW - 900),
            "trash": m(5, from_addr="x@skola.test", subject="Zmazané rozhodnutie", folder="trash", ts=NOW - 800),
            "to": m(6, from_addr="kolega@firma.test", subject="Kópia pre školu", ts=NOW - 70),
            "evil": m(7, from_addr="spam@skola.test.evil.test", subject="Podvod", ts=NOW - 10),
            "text": m(8, from_addr="simon@iny.test", subject="ŽIADOSŤ o ponuku", ts=NOW - 20),
        }
        c.execute("UPDATE emails SET ai_kind='wait' WHERE rowid IN (?,?)", (self.r["wait"], self.r["wait_done"]))
        c.execute("UPDATE emails SET to_addr='Kolega <kolega@firma.test>, jana@skola.test' WHERE rowid=?", (self.r["to"],))
        wd = c.execute("SELECT id FROM emails WHERE rowid=?", (self.r["wait_done"],)).fetchone()[0]
        c.execute("INSERT INTO decisions(id, user_id, email_id, type, recorded_at) VALUES ('d1', 1, ?, 'done', '2026-11-25T10:00:00')", (wd,))
        helpers.seed_mail(c, ACC2, 1, user_id=2, from_addr="jana@skola.test", subject="Cudzí mail", msg_id="<cudzi@x>")
        c.execute("INSERT INTO reply_drafts(id, user_id, email_id, to_addr, subject, body, status, created_ts) VALUES "
                  "('dr1', 1, 'x', 'jana@skola.test', 'Re: Informácie', 'Dobrý deň', 'draft', ?), "
                  "('dr2', 2, 'x', 'jana@skola.test', 'Cudzí návrh', 'x', 'draft', ?)", (NOW - 30, NOW - 30))
        ins = ("INSERT INTO sent_emails(user_id, account_id, message_id, source, origin, from_addr, to_addr, cc_addr, subject, ts, snippet) "
               "VALUES (?,?,?,'imap','client',?,?,?,?,?,?)")
        c.execute(ins, (1, ACC, "<s1@x>", "tester@example.test", "jana@skola.test", "", "Odpoveď škole", NOW - 40, "text"))
        c.execute(ins, (1, ACC, "<s2@x>", "jana@skola.test", "iny@iny.test", "", "Odoslané z jej adresy", NOW - 45, ""))
        c.execute(ins, (1, ACC, "<s3@x>", "tester@example.test", "iny@iny.test", "riaditel@skola.test", "Kópia riaditeľovi", NOW - 46, ""))
        c.execute(ins, (2, ACC2, "<s4@x>", "other@example.test", "jana@skola.test", "", "Cudzie odoslané", NOW - 40, ""))
        c.execute("INSERT INTO msg_threads(id, subject, created_by, created_at, last_msg_at, status, case_owner_user_id, case_id, case_kind, kind) "
                  "VALUES (10, NULL, 1, '2026-11-25T08:00:00', '2026-11-25T09:00:00', 'open', 1, 'skola.test', 'domain', 'case'), "
                  "(11, 'Iná téma', 1, '2026-11-25T08:00:00', '2026-11-25T09:00:00', 'open', NULL, NULL, NULL, 'topic')")
        c.execute("INSERT INTO msg_members(thread_id, user_id, joined_at) VALUES (10, 1, ''), (11, 2, '')")
        c.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, created_at) VALUES "
                  "(10, 1, 'Pripomienka k prihláške', 'text', '2026-11-25T09:00:00'), "
                  "(10, 1, 'kópia mailu', 'email', '2026-11-25T09:30:00'), "
                  "(11, 2, 'Pripomienka iného používateľa', 'text', '2026-11-25T09:10:00')")
        c.commit()

    def tearDown(self):
        self.conn.close()

    def _sek(self, res):
        return {s["key"]: s for s in res["sekcie"]}

    def _ids(self, res, key):
        return [it["id"] for it in self._sek(res)[key]["items"]]

    def test_h1_sekcie_poradie_a_umiestnenie(self):
        res = hladanie.hladaj(self.conn, 1, "@skola.test")
        self.assertEqual([s["key"] for s in res["sekcie"]], list(hladanie.SEKCIE))
        self.assertEqual(hladanie.SEKCIE, ("inbox", "waiting", "drafts", "sent", "messages", "archive", "trash"))
        r = {k: str(v) for k, v in self.r.items()}
        self.assertEqual(self._ids(res, "waiting"), [r["wait"]])                          # čaká sa, bez ✔ Hotovo
        self.assertEqual(self._ids(res, "inbox"), [r["wait_done"], r["to"], r["inbox"]])  # najnovšie hore; s ✔ Hotovo patrí do Doručených
        self.assertEqual(self._ids(res, "archive"), [r["arch"]])
        self.assertEqual(self._ids(res, "trash"), [r["trash"]])
        vsetky = [i for s in res["sekcie"] if s["key"] in ("inbox", "waiting", "archive", "trash") for i in self._ids(res, s["key"])]
        self.assertEqual(len(vsetky), len(set(vsetky)))                                   # jedna správa = jedna sekcia
        self.assertEqual(self._sek(res)["trash"]["items"][0]["folder"], "trash")

    def test_h2_domena(self):
        res = hladanie.hladaj(self.conn, 1, "@Skola.TEST")
        self.assertEqual(res["rezim"], "domena")
        ids = [i for k in ("inbox", "waiting", "archive", "trash") for i in self._ids(res, k)]
        self.assertNotIn(str(self.r["evil"]), ids)                                        # podobná doména nie
        self.assertIn(str(self.r["to"]), ids)                                             # adresát z domény áno
        self.assertEqual(self._ids(res, "drafts"), ["dr1"])
        self.assertEqual(sorted(it["subj"] for it in self._sek(res)["sent"]["items"]), ["Kópia riaditeľovi", "Odpoveď škole"])  # Komu aj Kópia
        th = self._sek(res)["messages"]
        self.assertEqual((th["total"], th["items"][0]["id"], th["items"][0]["n"]), (1, 10, 1))   # e-mailový záznam vlákna vynechaný
        self.assertEqual(th["items"][0]["title"], "skola.test")

    def test_h3_cela_adresa(self):
        res = hladanie.hladaj(self.conn, 1, "jana@skola.test")
        self.assertEqual(res["rezim"], "adresa")
        self.assertEqual(sorted(self._ids(res, "inbox")), sorted([str(self.r["inbox"]), str(self.r["to"])]))
        self.assertEqual(self._ids(res, "archive"), [str(self.r["arch"])])
        self.assertEqual(self._sek(res)["waiting"]["total"], 0)
        self.assertEqual([it["subj"] for it in self._sek(res)["sent"]["items"]], ["Odpoveď škole"])   # podľa príjemcu, nie odosielateľa
        self.assertEqual(self._sek(res)["messages"]["total"], 0)                               # vlákno domény nie je vlákno adresy
        res2 = hladanie.hladaj(self.conn, 1, "ana@skola.test")                             # časť adresy nesedí
        self.assertEqual(sum(s["total"] for s in res2["sekcie"]), 0)

    def test_h4_viditelnost(self):
        res = hladanie.hladaj(self.conn, 2, "@skola.test")
        s = self._sek(res)
        self.assertEqual([it["subj"] for it in s["inbox"]["items"]], ["Cudzí mail"])
        self.assertEqual(self._ids(res, "drafts"), ["dr2"])
        self.assertEqual([it["subj"] for it in s["sent"]["items"]], ["Cudzie odoslané"])
        self.assertEqual(s["messages"]["total"], 0)                                           # bez modulu Správy
        self.conn.execute("INSERT INTO user_modules(user_id, module_key, granted, granted_at) VALUES (2,'msg',1,'')"); self.conn.commit()
        res = hladanie.hladaj(self.conn, 2, "pripomienka")
        self.assertEqual([it["id"] for it in self._sek(res)["messages"]["items"]], [11])      # len vlákno, ktorého je členom
        res1 = hladanie.hladaj(self.conn, 1, "cudz")
        self.assertEqual(sum(x["total"] for x in res1["sekcie"]), 0)

    def test_h5_text_diakritika_prazdne_a_strankovanie(self):
        res = hladanie.hladaj(self.conn, 1, "žiadosť")
        self.assertEqual(res["rezim"], "text")
        self.assertEqual(self._ids(res, "inbox"), [str(self.r["text"])])
        self.assertEqual(hladanie.hladaj(self.conn, 1, "  ")["sekcie"], [])
        res = hladanie.hladaj(self.conn, 1, "@skola.test", limit=2)
        s = self._sek(res)["inbox"]
        self.assertEqual((s["total"], len(s["items"]), s["more"]), (3, 2, True))
        dalsie = hladanie.hladaj(self.conn, 1, "@skola.test", sekcia="inbox", od=2, limit=2)
        self.assertEqual([x["key"] for x in dalsie["sekcie"]], ["inbox"])
        self.assertEqual((dalsie["sekcie"][0]["items"][0]["id"], dalsie["sekcie"][0]["more"]), (str(self.r["inbox"]), False))

    def test_h6_routa_a_pripady(self):
        h = _H(1, "/api/hladaj?q=%40skola.test")
        self.assertTrue(routes_hladanie.handle_get(h, "/api/hladaj"))
        code, body = h.out; d = json.loads(body)
        self.assertEqual((code, d["ok"], d["rezim"]), (200, True, "domena"))
        h = _H(1, "/api/hladaj?q=x&sekcia=zle")
        routes_hladanie.handle_get(h, "/api/hladaj"); self.assertEqual(h.out[0], 400)
        self.assertFalse(routes_hladanie.handle_get(_H(1, "/api/ine"), "/api/ine"))
        db.upsert_case(self.conn, "skola.test", {"watched": 1, "kind": "domain"}, user_id=1)
        db.upsert_case(self.conn, "jana@gmail.test", {"watched": 1, "kind": "email"}, user_id=1)
        self.conn.commit()
        cs = {x["id"]: x for x in serialize.cases(self.conn, 1)}
        c = cs["skola.test"]
        self.assertEqual((c["search_q"], cs["jana@gmail.test"]["search_q"]), ("@skola.test", "jana@gmail.test"))
        self.assertEqual([t["subj"] for t in c["timeline_mails"]], c["timeline"])               # tie isté riadky ako doteraz + rowid
        self.assertEqual(c["timeline_mails"][0]["id"], str(self.r["wait"]))                   # najnovší (archív sa v karte nepočíta)
        self.conn.execute("UPDATE emails SET ts=? WHERE rowid=?", (NOW, self.r["trash"])); self.conn.commit()
        t0 = [x for x in serialize.cases(self.conn, 1) if x["id"] == "skola.test"][0]["timeline_mails"][0]
        self.assertEqual((t0["id"], t0["folder"]), (str(self.r["trash"]), "trash"))           # správa v Koši sa dá otvoriť z karty


NODE = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const g = { state: { view: 'search', search: '' }, document: { addEventListener() {} }, window: {},
  esc: s => String(s == null ? '' : s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])),
  $: () => null, toast() {}, renderCenter() {}, renderRail() {}, renderCopilot() {},
  emptyState: (a, b) => '<div class="empty">' + a + '|' + b + '</div>', PRIORITY: {}, Tx, Txn, I18N, console, setTimeout, clearTimeout };
g.window = g; vm.createContext(g);
vm.runInContext(fs.readFileSync(process.env.UI + '/hladanie.js', 'utf8'), g);
const H = g.Hladanie;
const res = { ok: true, q: '@x.test', rezim: 'domena', sekcie: [
  { key: 'trash', total: 1, items: [{ typ: 'mail', id: '5', subj: 'K', from: 'a', from_addr: 'a@x.test', time: '' }] },
  { key: 'inbox', total: 2, more: true, items: [{ typ: 'mail', id: '1', subj: 'A', from: 'a', from_addr: 'a@x.test' }] },
  { key: 'sent', total: 0, items: [] },
  { key: 'messages', total: 1, items: [{ typ: 'thread', id: 10, title: 'x.test', n: 3, snip: 'ahoj' }] } ] };
assert.strictEqual(H.zloz(res).map(s => s.key).join(), 'inbox,messages,trash');
assert.strictEqual(H.spolu(res), 4);
assert.strictEqual(H.PORADIE.join(), 'inbox,waiting,drafts,sent,messages,archive,trash');
// vykreslenie: poradie nadpisov a počty, „Zobraziť ďalšie“, bez hromadného výberu (žiadne zaškrtávacie políčko ani data-mail)
g.fetch = () => new Promise(() => {});   // load() sa nedokončí – výsledok vložíme sami
H.hladaj('@x.test');
assert.strictEqual(g.state.view, 'search');
assert.ok(H.view().includes('Načítavam…'));
H._nastav(res);
let html = H.view();
const i1 = html.indexOf('📥 Doručené'), i2 = html.indexOf('💬 Správy'), i3 = html.indexOf('🗑️ Kôš');
assert.ok(i1 > 0 && i1 < i2 && i2 < i3, html);
assert.ok(html.indexOf('📤 Odoslaná pošta') < 0, 'prázdna sekcia sa nezobrazí');
assert.ok(html.includes('data-hl-more="inbox"') && html.includes('Zobraziť ďalšie (1)'));
assert.ok(html.includes('data-hl-open="thread:10"') && html.includes('3 zhody'));
assert.ok(!/type="checkbox"|data-mail=/.test(html));
H._nastav({ ok: true, q: 'nic', rezim: 'text', sekcie: [{ key: 'inbox', total: 0, items: [] }] });
html = H.view();
assert.ok(html.includes('Nič sa nenašlo v žiadnom priečinku'), html);
console.log('OK');
"""


class THladanieObrazovka(unittest.TestCase):
    def test_h7_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        for f in ("hladanie.js", "app.js", "app_start.js", "app_mail.js", "app_pripady.js", "m/m_pripady.js"):
            p = subprocess.run([node, "--check", os.path.join(ROOT, "ui", f)], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, f + p.stderr)
        env = dict(os.environ, UI=os.path.join(ROOT, "ui"))
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + NODE], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("OK", p.stdout)



VYDAVANE_INAK = ("data.js",)   # vydáva sa vlastnou cestou služby (údaje stránky)


class TZapojenieSuborov(unittest.TestCase):
    """25. 11. 2026: nový súbor obrazovky musí služba aj vydávať – hladanie.js chýbal v mape STATIC a obrazovka ho dostala ako 404."""

    def test_z1_kazdy_skript_stranky_sluzba_vydava(self):
        import re
        from src.api import routes_static
        koren = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
        html = open(os.path.join(koren, "index.html"), encoding="utf-8").read()
        skripty = [s for s in re.findall(r'<script src="([^"]+\.js)"', html) if not s.startswith(("/", "http"))]
        self.assertIn("hladanie.js", skripty)
        chyba = [s for s in skripty if "/" + s not in routes_static.STATIC and s not in VYDAVANE_INAK]
        self.assertEqual(chyba, [], "skripty stránky, ktoré služba nevydáva: %s" % chyba)
        for s in skripty:
            if "/" + s in routes_static.STATIC:
                self.assertTrue(os.path.isfile(os.path.join(koren, routes_static.STATIC["/" + s][0])), s)

if __name__ == "__main__":
    unittest.main()
