"""Návrhy automatiky – spojený zoznam a karty (19. 11. 2026, plans/plan-mobil-navrhy-automatiky-v1-2026-11-19.md, kroky A, B, C).
Dočasná databáza tests/_tmp/navrhy.db, žiadny AI motor, OFFICE_AI_NOTIFY=0, žiadna sieť mimo 127.0.0.1 (vlastný server testu).
  N1 spojený zoznam: oba druhy, poradie (skupiny pred odosielateľmi, v druhu podľa istoty), limit, prázdny stav, texty otázky a potvrdenia
  N2 cudzí používateľ nič nevidí; neprihlásený 401; prihlásený 200 (skutočný server testu)
  N3 potvrdenie návrhu skupiny nezapne automatiku naostro: prijatie návrhu nič nezapne, „Áno“ z karty uloží len skúšobný režim,
     beh automatík v skúšobnom režime s mailmi nič nespraví
  N4 zamietnutý / prijatý návrh sa nevráti (skupina aj odosielateľ); skupina so zapnutou automatikou sa nenavrhuje
  N5 cesta nič nevykoná s mailmi: maily, rozhodnutia, pravidlá, označenia odosielateľov ani záznam úkonov sa čítaním nezmenia;
     v odpovedi nie je telo ani predmet mailu; najviac MAX_PREPOCTOV nových výpočtov na jedno volanie
  N6 zapojenie súborov obrazovky (mapa STATIC, stránky) a ich pravidlá; kontrola zápisu a čistá logika v programe node
"""
import http.client
import json
import os
import shutil
import subprocess
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

os.environ.setdefault("OFFICE_AI_NOTIFY", "0")

from tests import helpers  # noqa: E402
from src.modules import actions_bulk, auth, groups, groups_auto, groups_suggest, policy  # noqa: E402
from src.api import routes_group_auto, routes_groups, routes_navrhy, routes_policy, routes_static  # noqa: E402

ACC = "acc-test"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = 86400
TAJNE_TELO = "TELO-KTORE-SA-NESMIE-VRATIT"
TAJNY_PREDMET = "PREDMET-KTORY-SA-NESMIE-VRATIT"
MOBIL = ("m_skupiny_auto.js", "m_navrhy.js")

from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402 – jazyková vrstva (22. 11. 2026): súbory mobilu volajú Tx(), Txn() a I18N

STUB = VRSTVA + r"""
const fs = require('fs'), path = require('path'), ui = process.env.UI_DIR;
const src = f => fs.readFileSync(path.join(ui, f), 'utf8');
Object.assign(globalThis, i18nVrstva(ui));
const M = new Function(src('m/m.js') + '\n;return M;')();
const prvok = () => ({ hidden: false, setAttribute() {}, append() {}, classList: { add() {} } });
M.el = prvok; M.btn = prvok;
const pamat = {}, sessionStorage = { getItem: k => pamat[k] || null, setItem: (k, v) => { pamat[k] = v; } };
for (const f of ['m/m_skupiny_auto.js', 'm/m_navrhy.js']) new Function('M', 'sessionStorage', src(f))(M, sessionStorage);
const document = { addEventListener() {}, getElementById: () => ({}), createElement: prvok, head: { appendChild() {} } }, window = {};
const fetch = async () => ({ json: async () => ({ ok: false }) });   // služba v tejto skúške neodpovedá – karta sa nesmie vykresliť
new Function('window', 'document', 'sessionStorage', 'fetch', src('navrhy_karta.js'))(window, document, sessionStorage, fetch);
const A = M.skupinyAuto, N = M.navrhy, K = window.NavrhyKarta, out = {};
const sug = { action: 'mark_read', action2: 'archive', after_days: 3, scope: 'all', exceptions: { starred: 1, attachment: 1, keywords: [] } };
out.stav = [A.stav(sug, null), A.stav(sug, { mode: 'off' }), A.stav(sug, { mode: 'preview' }), A.stav(sug, { mode: 'on' }),
            A.stav(Object.assign({ dismissed: true }, sug), { mode: 'off' }), A.stav({ action: null }, null), A.stav(Object.assign({ dismissed: true }, sug), { mode: 'on' })];
out.pravidlo_navrh = A.pravidlo(sug, { mode: 'off', exceptions: { starred: 0, policy_watch: 1 } }, 'preview');
out.pravidlo_ulozene = A.pravidlo(sug, { mode: 'preview', scope: 'new', action: 'done', action2: null, action2_after_days: 0, exceptions: { starred: 1 } }, 'on');
out.pravidlo_nic = A.pravidlo({ action: null }, null, 'on');
out.veta = [A.vetaAkcie(out.pravidlo_navrh), A.vetaAkcie(out.pravidlo_ulozene), A.vetaAkcie(null)];
out.vynimky = [A.vetaVynimiek({ starred: 1, attachment: 1, keywords: ['a', 'b'] }), A.vetaVynimiek({}), A.vetaVynimiek({ keywords: ['a'] })];
out.nahlad = [A.vetaNahladu({ would_apply: 4, would_apply2: 1, skipped: { starred: 2, attachment: 1 } }), A.vetaNahladu({ would_apply: 1, skipped: {} }),
              A.vetaNahladu({ would_apply: 0, skipped: {}, enabled_global: false }), A.vetaNahladu(null)];
out.beh = [A.vetaBehu(null), A.vetaBehu({ ts: 0, mode: 'on', applied: 7 }), A.vetaBehu({ ts: 0, mode: 'preview', matched: 9, skipped: { starred: 2 } })];
const items = [{ id: 'skupina:a', druh: 'skupina', group_id: 'a b', pravidlo: { mode: 'preview', action: 'mark_read' } }, { id: 'odosielatel:m1', druh: 'odosielatel', email_id: 'm1' },
               { id: 'odosielatel:m2', druh: 'odosielatel', email_id: 'm2' }, { id: 'odosielatel:m3', druh: 'odosielatel', email_id: 'm3' }, { id: 'x', druh: 'ine' }];
const data = { ok: true, total: 9, items }, skryte = new Set(['odosielatel:m1', 'nie-je-v-zozname']);
for (const [k, X] of [['mobil', N], ['plna', K]]) out[k] = {
  viditelne: X.viditelne(items, skryte, 3).map(x => x.id), vsetky: X.viditelne(items, new Set(), 3).map(x => x.id), prazdne: X.viditelne(null, skryte, 3),
  pocet: [X.pocet(data, skryte), X.pocet(data, new Set()), X.pocet(null, skryte), X.pocet({ ok: false, total: 5 }, skryte), X.pocet({ ok: true, total: 0, items: [] }, skryte)],
  volania: [X.volania(items[0], true), X.volania(items[0], false), X.volania(items[1], true), X.volania(items[1], false), X.volania(items[4], true)],
};
out.karta_bez_udajov = K.card();
console.log(JSON.stringify(out));
"""


class _H:
    def __init__(self, uid, path="/api/navrhy"):
        self._u, self.out, self.path = {"id": uid, "name": "t", "email": "t@example.com", "role": "user"}, None, path

    def _auth_user(self):
        return self._u

    def _send(self, body, ctype="text/plain", code=200, extra_headers=None):
        self.out = (code, json.loads(body) if body else None)


class NavrhyAutomatiky(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        self.path = helpers.tmp_db("navrhy")
        self.conn = helpers.init_db_isolated()
        helpers.seed_account(self.conn, ACC, user_id=1, email="ja@example.com")
        helpers.seed_account(self.conn, "acc-druhy", user_id=2, email="druhy@example.com")
        self.conn.execute("INSERT OR IGNORE INTO users(id, name, email, created_at, role) VALUES (2, 'Druhy', 'druhy@example.com', '', 'user')")
        self.conn.commit()
        actions_bulk.SYNC_FOR_TESTS = True
        self.now = int(time.time())
        self.uid = 2000

    def tearDown(self):
        actions_bulk.SYNC_FOR_TESTS = False
        self.conn.close()

    # ── pomocné ──
    def _mail(self, from_addr, ts, user_id=1, acc=ACC, unread=False):
        self.uid += 1
        return helpers.seed_mail(self.conn, acc, self.uid, user_id=user_id, flags="" if unread else "\\Seen", from_addr=from_addr,
                                 subject=f"{TAJNY_PREDMET} {self.uid}", body=TAJNE_TELO, ts=ts)

    def _dec(self, rid, dtype, user_id=1):
        eid = helpers.mail_row(self.conn, rid)["id"]
        rec = groups_auto._utc_iso(self.now - 3 * DAY)
        self.conn.execute("INSERT INTO decisions(id, user_id, email_id, type, state, payload, recorded_at, executed_at) VALUES (?,?,?,?,'executed',NULL,?,?)",
                          (f"d-{dtype}-{rid}", user_id, eid, dtype, rec, rec))
        self.conn.commit()

    def _skupina(self, name, sender, n=20, reads=0, deletes=0, user_id=1, acc=ACC):
        """Skupina s históriou: n mailov, prvých `reads` rozhodnutie „prečítané“, ďalších `deletes` „kôš“."""
        g = groups.create(self.conn, user_id, name, {"senders": [sender]}, source="user")
        self.conn.commit()
        for i in range(n):
            rid = self._mail(sender, self.now - (i + 1) * 3600, user_id=user_id, acc=acc)
            if i < reads:
                self._dec(rid, "mark_read", user_id)
            elif i < reads + deletes:
                self._dec(rid, "delete", user_id)
        return g

    def _navrh_odosielatela(self, sender, verdict, conf, user_id=1, acc=ACC, reason="opakované oznámenia"):
        rid = self._mail(sender, self.now - 7200, user_id=user_id, acc=acc, unread=True)
        eid = helpers.mail_row(self.conn, rid)["id"]
        r = policy.propose_policy(self.conn, user_id, eid, "email:" + sender, verdict, reason=reason, confidence=conf)
        self.conn.commit()
        self.assertTrue(r["ok"] and not r["existing"], r)
        return eid

    def _get(self, uid=1, query=""):
        h = _H(uid, "/api/navrhy" + query)
        self.assertTrue(routes_policy.handle_get(h, "/api/navrhy"))       # zapojenie: cesta visí na routes_policy.handle_get
        self.assertEqual(h.out[0], 200, h.out)
        return h.out[1]

    def _stav_dat(self):
        c = self.conn
        t = lambda sql: tuple(tuple(r) for r in c.execute(sql).fetchall())   # noqa: E731
        return (t("SELECT rowid, unread, folder, starred, flags FROM emails ORDER BY rowid"), t("SELECT id, type FROM decisions ORDER BY id"),
                t("SELECT group_id, mode, action FROM group_automations ORDER BY group_id") if c.execute("SELECT 1 FROM sqlite_master WHERE name='group_automations'").fetchone() else (),
                t("SELECT key, verdict, source FROM sender_policy ORDER BY key"), t("SELECT email_id, status FROM mail_proposals ORDER BY email_id"),
                t("SELECT COUNT(*) FROM audit_log"), t("SELECT COUNT(*) FROM bulk_log") if c.execute("SELECT 1 FROM sqlite_master WHERE name='bulk_log'").fetchone() else ())

    # ── N1 ──
    def test_n1_spojeny_zoznam(self):
        prazdne = self._get()
        self.assertEqual((prazdne["ok"], prazdne["total"], prazdne["items"], prazdne["skupiny"], prazdne["zobrazit"], prazdne["limit"]), (True, 0, [], [], 3, 20))
        self.assertEqual(prazdne["pocty"], {"skupina": 0, "odosielatel": 0})
        slaba = self._skupina("Oznamy", "oznamy@example.com", n=20, reads=14)          # istota 0,70 × 14/20 = 0,49
        silna = self._skupina("Banka", "banka@example.com", n=20, reads=19)            # istota 0,95 × 19/20 = 0,90
        self._skupina("Bez histórie", "nic@example.com", n=3, reads=1)                 # málo histórie → žiadny návrh
        e_nizka = self._navrh_odosielatela("letak@example.com", "noise", 0.6)
        e_vysoka = self._navrh_odosielatela("partner@example.com", "watch", 0.97)
        r = self._get()
        self.assertEqual(r["total"], 4)
        self.assertEqual(r["pocty"], {"skupina": 2, "odosielatel": 2})
        self.assertEqual([x["id"] for x in r["items"]], ["skupina:" + silna["id"], "skupina:" + slaba["id"], "odosielatel:" + e_vysoka, "odosielatel:" + e_nizka])
        self.assertEqual(r["skupiny"], [silna["id"], slaba["id"]])
        s, o = r["items"][0], r["items"][2]
        self.assertEqual((s["druh"], s["group_id"], s["nazov"], s["istota"]), ("skupina", silna["id"], "Banka", 0.9))
        self.assertEqual(s["otazka"], "Maily skupiny „Banka“ zvyčajne len prečítaš – mám to robiť sám?")
        self.assertIn("skúšobný režim", s["ano"]); self.assertIn("Nič sa nevykoná", s["ano"])
        self.assertEqual(s["veta"], "Navrhovaná automatika: prečítané, aj existujúce maily.")
        self.assertEqual((s["pravidlo"]["mode"], s["pravidlo"]["action"], s["pravidlo"]["scope"]), ("preview", "mark_read", "all"))
        self.assertTrue(s["dovody"] and all(any(ch.isdigit() for ch in d) for d in s["dovody"]), s["dovody"])    # dôvody s číslami
        self.assertEqual((o["druh"], o["email_id"], o["kluc"], o["verdikt"], o["istota"]), ("odosielatel", e_vysoka, "email:partner@example.com", "watch", 0.97))
        self.assertEqual(o["otazka"], "Maily od odosielateľa partner@example.com vyzerajú dôležité – sledovať?")
        self.assertIn("S doterajšími mailmi sa nič nestane.", o["ano"])
        self.assertEqual(o["dovody"], ["opakované oznámenia", "Istota návrhu: 97 %."])
        # limit: počet položiek, celkový počet ostáva; zlý a príliš veľký limit
        r2 = self._get(query="?limit=3")
        self.assertEqual((len(r2["items"]), r2["total"], r2["limit"]), (3, 4, 3))
        self.assertEqual([x["id"] for x in r2["items"]], [x["id"] for x in r["items"][:3]])
        self.assertEqual(self._get(query="?limit=abc")["limit"], routes_navrhy.LIMIT_DEFAULT)
        self.assertEqual(self._get(query="?limit=999")["limit"], routes_navrhy.LIMIT_MAX)
        self.assertEqual(self._get(query="?limit=0")["limit"], 1)
        self.assertFalse(routes_navrhy.handle_get(_H(1), "/api/navrhy/ine"))
        # režim „vykonať samo“ pre šum sa v potvrdení povie
        self.assertIn("nič sa s nimi samo nevykoná", r["items"][3]["ano"])
        from src.store import db
        db.set_settings(self.conn, {"policy.mode.noise": "auto"}, 1); self.conn.commit()
        self.assertIn("pôjdu samy do archívu", self._get()["items"][3]["ano"])

    # ── N2 ──
    def test_n2_cudzi_nic_nevidi_a_neprihlaseny_401(self):
        g = self._skupina("Banka", "banka@example.com", n=20, reads=19)
        eid = self._navrh_odosielatela("letak@example.com", "noise", 0.9)
        r2 = self._get(uid=2)
        self.assertEqual((r2["total"], r2["items"], r2["skupiny"]), (0, [], []))
        g2 = self._skupina("Cudzia", "cudzi@example.com", n=20, reads=19, user_id=2, acc="acc-druhy")
        e2 = self._navrh_odosielatela("ine@example.com", "block", 0.8, user_id=2, acc="acc-druhy")
        self.assertEqual([x["id"] for x in self._get(uid=1)["items"]], ["skupina:" + g["id"], "odosielatel:" + eid])
        self.assertEqual([x["id"] for x in self._get(uid=2)["items"]], ["skupina:" + g2["id"], "odosielatel:" + e2])
        sid = auth.create_session(self.conn, 1); self.conn.commit()
        from src.api import app as app_mod
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), app_mod.Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            def req(path, cookie=None):
                cn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                cn.request("GET", path, headers=dict({"Origin": f"http://127.0.0.1:{port}"}, **({"Cookie": f"sid={cookie}"} if cookie else {})))
                r = cn.getresponse(); data = r.read(); cn.close()
                return r.status, data
            self.assertEqual(req("/api/navrhy")[0], 401)
            self.assertEqual(req("/api/navrhy", "neplatny-kluc-relacie")[0], 401)
            st, data = req("/api/navrhy?limit=1", sid)
            js = json.loads(data)
            self.assertEqual((st, js["ok"], js["total"], len(js["items"]), js["items"][0]["id"]), (200, True, 2, 1, "skupina:" + g["id"]))
            for f in ("/navrhy_karta.js", "/m/m_navrhy.js", "/m/m_skupiny_auto.js"):
                self.assertEqual(req(f, sid)[0], 200, f)
        finally:
            httpd.shutdown(); httpd.server_close()

    # ── N3 ──
    def test_n3_potvrdenie_nezapne_naostro(self):
        g = self._skupina("Banka", "banka@example.com", n=20, reads=19)
        gid = g["id"]
        x = self._get()["items"][0]
        self.assertIsNone(groups_auto.get(self.conn, 1, gid))                     # čítanie zoznamu žiadne pravidlo nezaložilo
        maily = self._stav_dat()[0]
        # samotné prijatie návrhu (záznam) automatiku nezapne
        h = _H(1); self.assertTrue(routes_groups.handle_post(h, f"/api/groups/{gid}/suggest", {"op": "accept"}))
        self.assertEqual(h.out[0], 200)
        self.assertIsNone(groups_auto.get(self.conn, 1, gid))
        groups_suggest.set_state(self.conn, 1, gid, "refresh"); self.conn.execute("UPDATE group_suggestions SET state=NULL"); self.conn.commit()
        # „Áno“ z karty = presne tieto dve volania (pravidlo z odpovede služby, potom záznam o prijatí)
        h = _H(1); self.assertTrue(routes_group_auto.handle_post(h, f"/api/groups/{gid}/automation", x["pravidlo"]))
        self.assertEqual((h.out[0], h.out[1]["automation"]["mode"]), (200, "preview"))
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{gid}/suggest", {"op": "accept"})
        a = groups_auto.get(self.conn, 1, gid)
        self.assertEqual((a["mode"], a["action"], a["scope"]), ("preview", "mark_read", "all"))
        self.assertEqual(groups_auto.list_all(self.conn, 1, modes=("on",)), [])   # naostro nie je zapnuté nič
        # beh automatík v skúšobnom režime: len záznam behu, s mailmi sa nestane nič
        for i in range(3):
            self._mail("banka@example.com", self.now - 60 * (i + 1), unread=True)
        pred = self._stav_dat()
        groups_auto.run_all(user_id=1)
        po = self._stav_dat()
        self.assertEqual((po[0], po[1], po[6]), (pred[0], pred[1], pred[6]))      # maily, rozhodnutia a hromadné úkony bez zmeny
        self.assertEqual(len(po[0]), len(maily) + 3)
        behy = groups_auto.recent_runs(self.conn, 1, 10)
        self.assertTrue(behy and all(b["mode"] == "preview" and not b["applied"] for b in behy), behy)
        self.assertEqual(self._get()["pocty"]["skupina"], 0)                      # skupina v skúšobnom režime sa už nenavrhuje

    # ── N4 ──
    def test_n4_zamietnute_sa_nevratia(self):
        g1 = self._skupina("Banka", "banka@example.com", n=20, reads=19)
        g2 = self._skupina("Oznamy", "oznamy@example.com", n=20, reads=18)
        g3 = self._skupina("Hlásenia", "hlasenia@example.com", n=20, deletes=16)
        g4 = self._skupina("Výpisy", "vypisy@example.com", n=20, reads=17)
        e1 = self._navrh_odosielatela("letak@example.com", "noise", 0.9)
        e2 = self._navrh_odosielatela("partner@example.com", "watch", 0.8)
        e3 = self._navrh_odosielatela("akcie@example.com", "block", 0.7)
        self.assertEqual(self._get()["pocty"], {"skupina": 4, "odosielatel": 3})
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{g1['id']}/suggest", {"op": "dismiss"}); self.assertEqual(h.out[0], 200)   # Nie
        h = _H(1); routes_groups.handle_post(h, f"/api/groups/{g2['id']}/suggest", {"op": "accept"}); self.assertEqual(h.out[0], 200)    # prijatý
        groups_auto.set_automation(self.conn, 1, g3["id"], {"mode": "on", "action": "mark_read"}); self.conn.commit()                # už zapnutá
        h = _H(1); self.assertTrue(routes_policy.handle_post(h, "/api/policy/reject", {"email_id": e1})); self.assertEqual(h.out[0], 200)
        h = _H(1); routes_policy.handle_post(h, "/api/policy/confirm", {"email_id": e2}); self.assertEqual(h.out[0], 200)
        r = self._get()
        self.assertEqual([x["id"] for x in r["items"]], ["skupina:" + g4["id"], "odosielatel:" + e3])
        self.assertEqual((r["total"], r["skupiny"]), (2, [g4["id"]]))
        self.assertEqual(policy.get_policy(self.conn, 1, "email:partner@example.com")["verdict"], "watch")     # potvrdený návrh = pravidlo používateľa
        self.assertIsNone(policy.get_policy(self.conn, 1, "email:letak@example.com"))                          # zamietnutý nič nenastavil
        r = self._get()                                                                                          # opakované čítanie nič nevráti späť
        self.assertEqual(r["total"], 2)
        # zamietnutie platí aj po uplynutí pamäte odporúčaní (24 h), ale nie dlhšie než 30 dní
        neskor = routes_navrhy.zoznam(self.conn, 1, now=self.now + 2 * DAY); self.conn.rollback()
        self.assertNotIn(g1["id"], neskor["skupiny"])

    # ── N5 ──
    def test_n5_cesta_nic_nevykona(self):
        for i in range(routes_navrhy.MAX_PREPOCTOV + 3):
            self._skupina(f"Skupina {i:02d}", f"s{i:02d}@example.com", n=10, reads=10)   # istota 1,0 × 10/20 = 0,50 (nad prahom karty)
        self._navrh_odosielatela("letak@example.com", "noise", 0.9)
        pred = self._stav_dat()
        h = _H(1); routes_policy.handle_get(h, "/api/navrhy")
        r = h.out[1]
        self.assertEqual(self._stav_dat(), pred)                               # maily, rozhodnutia, pravidlá, označenia, návrhy, záznam úkonov bez zmeny
        self.assertEqual((r["pocty"]["skupina"], r["pocita_sa"]), (routes_navrhy.MAX_PREPOCTOV, 3))   # obmedzený počet nových výpočtov
        r = self._get()
        self.assertEqual((r["pocty"]["skupina"], r["pocita_sa"]), (routes_navrhy.MAX_PREPOCTOV + 3, 0))   # zvyšok pri ďalšom volaní
        self.assertEqual(self._stav_dat(), pred)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM group_suggestions").fetchone()[0], routes_navrhy.MAX_PREPOCTOV + 3)   # jediný zápis = pamäť odporúčaní
        text = json.dumps(self._get(query="?limit=50"), ensure_ascii=False)
        self.assertNotIn(TAJNE_TELO, text); self.assertNotIn(TAJNY_PREDMET, text)
        for x in self._get(query="?limit=50")["items"]:
            self.assertFalse({"body", "subject", "snippet", "telo", "predmet"} & set(x), x)

    # ── N6 ──
    def test_n6_subory_obrazovky(self):
        for f in MOBIL:
            self.assertEqual(routes_static.STATIC.get("/m/" + f), ("m/" + f, "application/javascript; charset=utf-8"))
        self.assertEqual(routes_static.STATIC.get("/navrhy_karta.js"), ("navrhy_karta.js", "application/javascript; charset=utf-8"))
        with open(os.path.join(ROOT, "ui", "m", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        poradie = [html.index(f'<script src="/m/{f}"></script>') for f in ("m.js", "m_posta.js", "m_skupiny.js") + MOBIL + ("m_viac.js", "m_start.js")]
        self.assertEqual(poradie, sorted(poradie))
        with open(os.path.join(ROOT, "ui", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        self.assertLess(html.index('<script src="app_start.js"></script>'), html.index('<script src="navrhy_karta.js"></script>'))
        with open(os.path.join(ROOT, "ui", "app_pohlady.js"), encoding="utf-8") as fh:
            self.assertIn("window.NavrhyKarta?NavrhyKarta.card():''", fh.read())
        for f in MOBIL:                                       # pravidlá mobilnej stránky: text len cez textContent, žiadne okná s otázkou, žiadne štýly v kóde
            with open(os.path.join(ROOT, "ui", "m", f), encoding="utf-8") as fh:
                kod = fh.read()
            for zakazane in ("innerHTML", "insertAdjacentHTML", "alert(", "confirm(", "prompt(", ".style."):
                self.assertNotIn(zakazane, kod, f)
            self.assertLessEqual(kod.count("\n"), 250, f)
        for f in ("navrhy_karta.js",):
            with open(os.path.join(ROOT, "ui", f), encoding="utf-8") as fh:
                kod = fh.read()
            for zakazane in ("alert(", "confirm(", "prompt("):
                self.assertNotIn(zakazane, kod, f)
            self.assertLessEqual(kod.count("\n"), 250, f)
        with open(os.path.join(ROOT, "src", "api", "routes_navrhy.py"), encoding="utf-8") as fh:
            self.assertLessEqual(fh.read().count("\n"), 250)

    def test_n6_logika_node(self):
        if not shutil.which("node"):
            self.skipTest("chýba program node (kontrola JavaScriptu)")
        ui = os.path.join(ROOT, "ui")
        for f in ("m/m_skupiny_auto.js", "m/m_navrhy.js", "m/m_skupiny.js", "m/m_posta.js", "navrhy_karta.js", "app_pohlady.js"):
            r = subprocess.run(["node", "--check", os.path.join(ui, f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(["node", "-e", STUB], capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, UI_DIR=ui, TZ="Europe/Bratislava"))
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout)
        self.assertEqual(o["stav"], ["navrh", "navrh", "nanecisto", "zapnute", "skryte", "nic", "zapnute"])
        self.assertEqual(o["pravidlo_navrh"], {"mode": "preview", "scope": "all", "action": "mark_read", "action2": "archive", "action2_after_days": 3,
                                               "exceptions": {"starred": 1, "policy_watch": 1, "attachment": 1, "keywords": []}})
        self.assertEqual(o["pravidlo_ulozene"], {"mode": "on", "scope": "new", "action": "done", "action2": None, "action2_after_days": 0, "exceptions": {"starred": 1}})
        self.assertIsNone(o["pravidlo_nic"])
        self.assertEqual(o["veta"], ["označiť ako prečítané a po 3 dňoch bez reakcie presunúť do archívu – aj maily, ktoré už v skupine sú",
                                     "označiť ako vybavené – len nové maily", ""])
        self.assertEqual(o["vynimky"], ["Vynechajú sa maily: s hviezdičkou, s prílohou, s vybranými slovami (2).", "Bez výnimiek.", "Vynechajú sa maily: s vybranými slovami (1)."])
        self.assertEqual(o["nahlad"][0], "Počet mailov, ktoré by sa spracovali pri najbližšom stiahnutí pošty: 5. Vynechaných pre výnimky a poistky: 3.")
        self.assertEqual(o["nahlad"][1], "Počet mailov, ktoré by sa spracovali pri najbližšom stiahnutí pošty: 1.")
        self.assertIn("pozastavené", o["nahlad"][2]); self.assertEqual(o["nahlad"][3], "")
        self.assertEqual(o["beh"][0], "Zatiaľ žiadny beh.")
        self.assertTrue(o["beh"][1].endswith("spracovaných 7.") and o["beh"][2].endswith("nanečisto – spracovalo by sa 7."), o["beh"])
        self.assertEqual(o["mobil"], o["plna"])               # mobil a plná verzia: tá istá logika karty
        k = o["mobil"]
        self.assertEqual(k["viditelne"], ["skupina:a", "odosielatel:m2", "odosielatel:m3"])      # odložený sa preskočí, najviac 3
        self.assertEqual(k["vsetky"], ["skupina:a", "odosielatel:m1", "odosielatel:m2"])
        self.assertEqual(k["prazdne"], [])
        self.assertEqual(k["pocet"], [8, 9, 0, 0, 0])
        self.assertEqual(k["volania"], [[["/api/groups/a%20b/automation", {"mode": "preview", "action": "mark_read"}], ["/api/groups/a%20b/suggest", {"op": "accept"}]],
                                        [["/api/groups/a%20b/suggest", {"op": "dismiss"}]],
                                        [["/api/policy/confirm", {"email_id": "m1"}]], [["/api/policy/reject", {"email_id": "m1"}]], []])
        self.assertEqual(o["karta_bez_udajov"], "")           # plná verzia: bez návrhov sa karta nevykreslí


if __name__ == "__main__":
    unittest.main()


class PrahIstotySkupiny(NavrhyAutomatiky):
    """19. 11. 2026 (kontrola centrály): odporúčanie skupiny so slabou istotou sa do karty ani do značky „návrh“ nedostane."""

    def test_slabe_odporucanie_nie_je_v_karte(self):
        slaba = self._skupina("Málo histórie", "malo@example.com", n=5, reads=5)      # istota 1,0 × 5/20 = 0,25
        r = self._get()
        self.assertNotIn(slaba["id"], r["skupiny"])
        self.assertEqual(r["pocty"]["skupina"], 0)
