"""Modul Výsledky – kroky 2 až 5 (20. 11. 2026): denný súhrn so známymi počtami, opakovaný beh nič nezdvojí, obdobie pred prvým
dňom záznamu udalostí je „bez údajov“, oddelenie používateľov (nikto nedostane čísla iného ani veci bez vlastníka), pohľad Systém
len správcovi, vypínač rozpadu po ľuďoch (vypnutý = žiadne číslo ani meno po človeku; zapnutý = len správcovi v pohľade Systém, v pevnom poradí),
podrobnosti modulov s grafom za 90 dní, odpoveď bez adries, zapojenie modulu. Všetko nad dočasnou databázou s vymyslenými údajmi."""
import json
import os
import shutil
import subprocess
import time
import unittest
from datetime import datetime
from unittest import mock

from tests import helpers
from src import mods
from src.store import db
from src.modules import automatizacia, portal, vysledky as V, vysledky_suhrn as S, vysledky_ukazovatele as U
from src.api import routes_static, routes_vysledky as rv

A, B, C = 1, 2, 3                 # správca, bežný používateľ s údajmi, bežný používateľ bez údajov
D = "2026-11-18"                  # deň so známymi počtami
PRVY = "2026-11-10"               # prvý deň záznamu udalostí
ZNACKA = "TAJNY-OBSAH@example.test"


def ts(den, hodina=12, minuta=0):
    return int(datetime.strptime(f"{den} {hodina:02d}:{minuta:02d}", "%Y-%m-%d %H:%M").timestamp())


TERAZ = ts("2026-11-20", 10)

# očakávané čísla za deň D – ručný prepočet z údajov vložených v _napln
OCAK_A = {"maily_clovek": 2, "maily_automat": 2, "maily_prijate": 3, "posta_precitane_clovek": 2, "posta_zmazane_clovek": 1,
          "posta_zmazane_automat": 1, "posta_archivovane_automat": 1, "posta_vybavene_automat": 1, "navrhy_pouzivatel": 1, "navrhy_auto": 1,
          "navrhy_zahodene": 4, "odoslane_clovek": 2, "odoslane_k_email": 2, "odoslane_k_tg": 1, "odoslane_hlas": 1, "navrhy_prijate": 1,
          "navrhy_upravene": 1, "odpovede_automat": 3, "pripady_clovek": 1, "pripady_automat": 1, "kroky_automat": 2, "pravidla_posty": 2,
          "pravidla_posty_chyby": 1, "tg_chyby": 1, "hlasove": 1, "aktivny": 1, "ulohy_ai": 1, "ulohy_rucne": 2, "skupiny_nove": 1,
          "skupiny_automatika": 5, "spravy_email_dnu": 2, "spravy_email_von": 1, "spravy_tg_von": 1}
OCAK_B = {"maily_clovek": 1, "maily_automat": 1, "maily_prijate": 1, "posta_precitane_clovek": 1, "posta_zmazane_automat": 1,
          "odpovede_automat": 1, "aktivny": 1}
OCAK_0 = {"poistka_povolene": 2, "poistka_zamietnute": 1, "poistka_systemove": 1, "prihlasenia_neuspesne": 1, "rutiny_behy": 3,
          "rutiny_chyby": 1, "ai_dopyty": 3, "ai_chyby": 1, "ai_trvanie_ms": 1600, "ai_ucel_triedenie": 1, "ai_ucel_pripad": 1, "ai_ucel_ine": 1}


# obrazovky v programe node: text plnej verzie (Vysledky.model → HTML bez prehliadača) a mobilu (riadky z toho istého modelu)
from tests.i18n_obrazovka_node import VRSTVA   # noqa: E402 – jazyková vrstva (22. 11. 2026): ui/grafy.js a ui/vysledky.js volajú Tx() a I18N

SKRIPT_UI = VRSTVA + r"""
const fs = require('fs'), path = require('path'), ui = process.env.UI;
global.window = global; global.document = undefined; Object.assign(global, i18nVrstva(ui));
for (const f of ['grafy.js', 'vysledky.js']) eval(fs.readFileSync(path.join(ui, f), 'utf8'));
const e = s => String(s).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
function texty(d){
  const m = Vysledky.model(d), sek = m.sekcie.concat(m.lenSystem), pl = m.poLudoch;
  const casti = [...m.varovania, ...m.karty.flatMap(k => [k.nadpis, ...k.riadky]), ...sek.flatMap(s => [s.nadpis, ...s.riadky, s.kluc ? 'Podrobnosti' : ''])];
  if (pl) casti.push('Po ľuďoch', pl.veta, pl.bezModulu, ...pl.ludia.flatMap(c => [c.meno, ...c.riadky]));
  return { plna: casti.map(e).join('\n'), mobil: casti.join('\n') };
}
const vstup = JSON.parse(fs.readFileSync(0, 'utf8')), out = {};
for (const [stav, o] of Object.entries(vstup)) {
  out[stav] = { plna: {}, mobil: {}, pod: {} };
  for (const k of ['moje', 'spravca_moje', 'system']) { const t = texty(o[k]); out[stav].plna[k] = t.plna; out[stav].mobil[k] = t.mobil; }
  const pod = (d, kluc) => Vysledky.podrobnosti(d, kluc).karty.map(k => ({ nadpis: k.nadpis, hlava: k.hlava, dni: k.graf.rad.length, rad2: !!k.graf.rad2, riadky: k.riadky }));
  out[stav].pod = { system_posta: pod(o.system90, 'posta'), system_rutiny: pod(o.system90, 'rutiny'), moje_rutiny: pod(o.moje90, 'rutiny'), moje_aimotor: pod(o.moje90, 'aimotor'),
    moje_poistka: pod(o.moje90, 'poistka'), nezname: pod(o.system90, 'nieco'),
    svg_90: (Vysledky.grafSVG(Vysledky.podrobnosti(o.system90, 'posta').karty[1].graf, o.system90.dni).match(/class="vg-ciel"/g) || []).length };
}
console.log(JSON.stringify(out));
"""

class H:
    def __init__(self, uid, path):
        self.uid, self.path, self.out = uid, path, []

    def _auth_user(self):
        return {"id": self.uid}

    def _send(self, body, ctype, code=200, extra_headers=None):
        self.out.append((body, code))


class TVysledky(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tz = os.environ.get("TZ")
        os.environ["TZ"] = "Europe/Bratislava"
        time.tzset()

    @classmethod
    def tearDownClass(cls):
        if cls._tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = cls._tz
        time.tzset()

    def setUp(self):
        # 22. 11. 2026: volania cez rozhranie (self.get) berú čas z hodín – testy od 21. 11. zlyhávali, lebo „dnes" už nebol 20. 11.
        # Hodiny modulov Výsledky preto stoja na TERAZ; ostatné funkcie času ostávajú skutočné.
        class _Hodiny:
            def __getattr__(self, meno):
                return getattr(time, meno)

            def time(self):
                return float(TERAZ)
        for modul in (V, S):
            p = mock.patch.object(modul, "time", _Hodiny())
            p.start(); self.addCleanup(p.stop)
        helpers.redirect_audit_log()
        helpers.tmp_db("vysledky")
        self.conn = c = helpers.init_db_isolated()
        V.vymaz_pamat()
        for uid, meno in ((B, "Bežný"), (C, "Tretí")):
            c.execute("INSERT INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (uid, meno, f"u{uid}@example.test", "x"))
        c.execute("UPDATE users SET role='admin' WHERE id=?", (A,))
        for t in ("audit_log", "automation_runs", "tasks", "mail_groups", "group_automation_runs", "msg_messages", "msg_threads", "ai_dopyty",
                  "user_modules", "emails", "cases", "vysledky_den", "vysledky_dni"):
            c.execute(f"DELETE FROM {t}")
        c.commit()
        db.LOCAL_DEFAULTS.pop(V.ROZPAD_KEY, None)
        self._napln()

    def tearDown(self):
        self.conn.close()

    # ── údaje ──
    def ev(self, den, uid, actor, action, target=None, ok=1, detail=None, hodina=12):
        self.conn.execute("INSERT INTO audit_log(ts, user_id, actor, action, target, ok, detail) VALUES (?,?,?,?,?,?,?)",
                          (ts(den, hodina), uid, actor, action, target, ok, detail))

    def _napln(self):
        c, ev = self.conn, self.ev
        ev(PRVY, A, "sync", "resync_flags")                                   # prvý deň záznamu udalostí (žiadny ukazovateľ)
        # pošta používateľa A v deň D: m1, m2 človek; m3, m4 automat; m5 po odpovedi a m6 neúspech sa nepočítajú
        ev(D, A, "ui", "mark_read", "m1@" + ZNACKA); ev(D, A, "ui", "mark_read", "m2"); ev(D, A, "ui", "delete", "m2")
        ev(D, A, "group-auto", "delete", "m3"); ev(D, A, "policy", "archive", "m3"); ev(D, A, "auto_wait", "done", "m4")
        ev(D, A, "reply", "mark_read", "m5"); ev(D, A, "ui", "delete", "m6", ok=0)
        ev(D, A, "ui", "navrh_vznik", "n1", detail="zdroj=button kto=clovek prepis=0")
        ev(D, A, "ui", "navrh_vznik", "n1", detail="zdroj=button kto=clovek prepis=1")
        ev(D, A, "auto-odpoved", "auto_draft", "pripad", detail=ZNACKA)
        ev(D, A, "ui", "draft_dismiss", "bulk", detail="bulk n=3"); ev(D, A, "ui", "draft_dismiss", "n9")
        ev(D, A, "ui", "odoslanie_priznak", "1", detail="kanal=email druh=odpoved text=bez_upravy navrh=n1 hlas=0")
        ev(D, A, "ui", "odoslanie_priznak", "2", detail="kanal=tg druh=nezname text=vlastne navrh=- hlas=0")
        ev(D, A, "sluzba-auto", "odoslanie_priznak", "3", detail="kanal=email druh=odpoved text=upravene navrh=n2 hlas=0")
        ev(D, A, "claude-auto", "odoslanie_priznak", "4", detail="kanal=tg druh=odpoved text=bez_upravy navrh=n3 hlas=1")
        ev(D, A, "claude-auto", "auto_reply", "pripad", detail="email 12 " + ZNACKA); ev(D, A, "claude-auto", "tg_send", "pripad")
        ev(D, A, "claude-auto", "auto_reply", "pripad", detail="telegram 5 " + ZNACKA); ev(D, A, "ui", "msg_send", "pripad")
        ev(D, A, "rule", "review_reply_sent", "7", detail=ZNACKA); ev(D, A, "rule", "review_reply_sent", "8", ok=0)
        ev(D, A, "ui", "case_resolve", "pripad"); ev(D, A, "claude", "case_resolve", "pripad2")
        ev(D, A, "claude-auto", "case_action_done", "1"); ev(D, A, "claude", "case_action_done", "2"); ev(D, A, "ui", "case_action_done", "3")
        ev(D, A, "automation", "mail_rule", "r1"); ev(D, A, "automation", "mail_rule", "r1"); ev(D, A, "automation", "mail_rule", "r2", ok=0)
        ev(D, A, "tg-most", "tg_outbox_error", "pripad", ok=0); ev(D, A, "sluzba-auto", "hlas_odoslany", "pripad")
        ev(D, A, "claude-auto", "comm_allow", "x"); ev(D, B, "sluzba-auto", "comm_allow", "x"); ev(D, A, "claude-auto", "comm_deny", "x", ok=0)
        ev(D, A, "v6", "comm_system", "x"); ev(D, None, "http", "login_failed", ZNACKA, ok=0)
        # používateľ B v deň D
        ev(D, B, "ui", "mark_read", "t1"); ev(D, B, "timer", "delete", "t2"); ev(D, B, "sluzba-auto", "auto_reply", "pripad", detail="email 1")
        # iné dni: včerajšok (19. 11.), dnešok (20. 11.)
        ev("2026-11-19", A, "ui", "mark_read", "v1"); ev("2026-11-19", B, "ui", "mark_read", "v2")
        ev("2026-11-20", A, "ui", "mark_read", "d1", hodina=8); ev("2026-11-20", B, "ui", "mark_read", "d2", hodina=8); ev("2026-11-20", B, "ui", "mark_read", "d3", hodina=9)
        helpers.seed_account(c, "acc-a", A); helpers.seed_account(c, "acc-b", B, email="b@example.test")
        for i in range(3):
            helpers.seed_mail(c, "acc-a", 10 + i, A, ts=ts(D, 9 + i), body=ZNACKA)
        helpers.seed_mail(c, "acc-b", 20, B, ts=ts(D, 9)); helpers.seed_mail(c, "acc-a", 30, A, ts=ts("2026-08-01"))
        uloha = lambda i, uid, zdroj, kedy: c.execute("INSERT INTO tasks(id, user_id, title, status, source, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",   # noqa: E731
                                                      (f"t{i}", uid, ZNACKA, "open", zdroj, kedy, kedy))
        uloha(1, A, "ai", "2026-11-18T10:00:00.123456+00:00"); uloha(2, A, "manual", "2026-11-18T08:00:00+01:00")
        uloha(3, A, "manual", "2026-11-17T23:30:00.000000+00:00")     # 00:30 miestneho času dňa D
        uloha(4, A, "manual", "2026-11-18T23:30:00.000000+00:00")     # už ďalší miestny deň
        uloha(5, A, "manual", "2026-08-01T10:00:00+00:00")            # pred prvým dňom záznamu udalostí
        c.execute("INSERT INTO mail_groups(id, user_id, name, rules, created_at) VALUES ('g1', ?, ?, '{}', '2026-11-18T11:44:49+01:00')", (A, ZNACKA))
        beh = lambda rezim, n, undo=None: c.execute("INSERT INTO group_automation_runs(automation_id, user_id, group_id, ts, mode, action, matched, applied, undo_of) "   # noqa: E731
                                                    "VALUES ('a1', ?, 'g1', ?, ?, 'delete', ?, ?, ?)", (A, ts(D), rezim, n, n, undo))
        beh("on", 5); beh("preview", 7); beh("on", 2, undo=1)
        c.execute("INSERT INTO msg_threads(id, created_by, created_at, case_owner_user_id) VALUES (1, ?, '2026-11-01T00:00:00+00:00', ?)", (B, A))
        sprava = lambda druh, smer, kto=A: c.execute("INSERT INTO msg_messages(thread_id, sender_user_id, body, kind, direction, created_at) VALUES (1,?,?,?,?,?)",   # noqa: E731
                                                     (kto, ZNACKA, druh, smer, "2026-11-18T12:00:00.000000+00:00"))
        sprava("email", "in"); sprava("email", "in"); sprava("email", "out"); sprava("telegram", "out", B); sprava("text", None)
        automatizacia._ensure_key(c, "skuska-rutina", "Skúšobná rutina", "cas")
        for stav in ("ok", "ok", "error"):
            c.execute("INSERT INTO automation_runs(key, user_id, started, status) VALUES ('skuska-rutina', 1, '2026-11-18T05:00:00+01:00', ?)", (stav,))
        for ucel, vysl, ms, uid in (("triedenie", "ok", 1000, A), ("pripad", "chyba", 500, None), ("nieco_nove", "ok", 100, B)):
            c.execute("INSERT INTO ai_dopyty(ts, ucel, trvanie_ms, vysledok, user_id) VALUES (?,?,?,?,?)", (ts(D), ucel, ms, vysl, uid))
        c.commit()

    def pridel(self, *uids):
        self.conn.execute("UPDATE modules SET enabled=1 WHERE key='vysledky'")
        for u in uids:
            self.conn.execute("INSERT OR REPLACE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,'vysledky',1,'')", (u,))
        self.conn.commit()

    def dopln(self):
        return S.dopln(self.conn, teraz=TERAZ)

    def get(self, uid, dotaz=""):
        h = H(uid, "/api/vysledky" + dotaz)
        self.assertTrue(rv.handle_get(h, "/api/vysledky"))
        return h.out[-1][1], json.loads(h.out[-1][0]), h.out[-1][0]

    def den(self, uid):
        return {k: n for k, n in self.conn.execute("SELECT ukazovatel, hodnota FROM vysledky_den WHERE den=? AND user_id=? AND ukazovatel NOT LIKE 'stav_%'", (D, uid))}

    # ── krok 2: denný súhrn ──
    def test_01_suhrn_sedi_so_znamymi_poctami(self):
        r = self.dopln()
        self.assertEqual((r["od"], r["do"], r["uzavrete"], r["preskocene"]), (PRVY, "2026-11-19", 10, 0))
        self.assertEqual(self.den(A), OCAK_A)
        self.assertEqual(self.den(B), OCAK_B)
        self.assertEqual(self.den(0), OCAK_0)
        self.assertEqual(self.den(C), {})

    def test_02_opakovany_beh_nic_nezdvoji(self):
        self.dopln()
        pred = self.conn.execute("SELECT den, user_id, ukazovatel, hodnota FROM vysledky_den ORDER BY 1,2,3").fetchall()
        dni = self.conn.execute("SELECT den, uzavrete FROM vysledky_dni ORDER BY 1").fetchall()
        self.ev(D, A, "ui", "mark_read", "neskoro"); self.conn.commit()          # udalosť dopísaná po uzavretí dňa sa už nezapočíta
        r = S.dopln(self.conn, teraz=TERAZ + 60)
        self.assertEqual((r["uzavrete"], r["preskocene"]), (0, 10))
        self.assertFalse(S.uzavri(self.conn, D, TERAZ))
        self.assertEqual([tuple(x) for x in pred], [tuple(x) for x in self.conn.execute("SELECT den, user_id, ukazovatel, hodnota FROM vysledky_den ORDER BY 1,2,3")])
        self.assertEqual([tuple(x) for x in dni], [tuple(x) for x in self.conn.execute("SELECT den, uzavrete FROM vysledky_dni ORDER BY 1")])

    def test_03_dnesok_sa_neuzatvara_a_zly_vstup(self):
        with self.assertRaises(ValueError):
            S.uzavri(self.conn, "2026-11-20", TERAZ)
        with self.assertRaises(ValueError):
            S.uzavri(self.conn, "18. 11. 2026", TERAZ)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM vysledky_dni").fetchone()[0], 0)
        for zle in (0, None, True, -1, "1"):
            with self.assertRaises(ValueError):
                S.riadky(self.conn, zle, D)
            with self.assertRaises(ValueError):
                S.celkom(self.conn, zle)

    def test_04_pred_prvym_dnom_bez_udajov(self):
        self.dopln()
        self.assertEqual(self.conn.execute("SELECT MIN(den) FROM vysledky_dni").fetchone()[0], PRVY)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM vysledky_den WHERE den < ?", (PRVY,)).fetchone()[0], 0)
        r = V.prehlad(self.conn, A, "moje", 90, teraz=TERAZ)
        i = r["dni"].index(PRVY)
        for k in ("maily_clovek", "ulohy_rucne", "maily_prijate"):
            self.assertEqual(r["u"][k]["rad"][:i], [None] * i, k)             # staršie dni: bez údajov, nie nula
            self.assertEqual(r["u"][k]["rad"][i], 0, k)                       # uzavretý deň bez výskytu: nula
            self.assertEqual(r["u"][k]["od"], PRVY)
        self.assertEqual(r["u"]["ulohy_rucne"]["celkom"], 3)                  # 2 v deň D + 1 o deň neskôr; úloha z augusta sa nepočíta
        self.assertEqual(r["suhrn"], {"prvy_den": PRVY, "udaje_k": TERAZ, "chybajuce_dni": 0})

    def test_05_bez_suhrnu_len_dnesok_a_chybajuce_dni(self):
        r = V.prehlad(self.conn, A, "moje", 7, teraz=TERAZ)
        self.assertEqual(r["u"]["maily_clovek"]["rad"], [None] * 6 + [1])
        self.assertEqual((r["u"]["maily_clovek"]["d7"], r["suhrn"]["prvy_den"]), (1, None))
        self.assertNotIn("ai_dopyty", r["u"])
        self.assertEqual(r["u"]["navrhy_pouzivatel"], {"dnes": None, "d7": None, "d30": None, "d90": None, "celkom": None, "od": None, "rad": [None] * 7})
        S.uzavri(self.conn, PRVY, TERAZ); V.vymaz_pamat()
        r = V.prehlad(self.conn, A, "moje", 30, teraz=TERAZ)
        self.assertEqual(r["suhrn"]["chybajuce_dni"], 9)
        self.assertEqual(r["u"]["maily_clovek"]["rad"][-11:], [0] + [None] * 9 + [1])

    def test_06_zdroj_pocitany_od_prveho_vyskytu(self):
        self.dopln()
        r = V.prehlad(self.conn, A, "moje", 30, teraz=TERAZ)
        self.assertEqual((r["u"]["navrhy_pouzivatel"]["od"], r["u"]["odoslane_hlas"]["od"]), (D, D))
        i = r["dni"].index(D)
        self.assertEqual(r["u"]["navrhy_pouzivatel"]["rad"][i - 1:i + 1], [None, 1])
        self.assertEqual(r["u"]["navrhy_pouzivatel"]["rad"][-2:], [0, 0])

    def test_07_odtlacok_stavu_len_pri_vcerajsku(self):
        self.dopln()
        dni = {r[0] for r in self.conn.execute("SELECT DISTINCT den FROM vysledky_den WHERE ukazovatel LIKE 'stav_%'")}
        self.assertEqual(dni, {"2026-11-19"})
        self.assertEqual(self.conn.execute("SELECT hodnota FROM vysledky_den WHERE den='2026-11-19' AND user_id=? AND ukazovatel='stav_ulohy_otvorene'", (A,)).fetchone()[0], 5)

    def test_08_skript_nasucho_a_naostro(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("vysledky_den", os.path.join(helpers.BASE_DIR, "scripts", "vysledky_den.py"))
        skript = importlib.util.module_from_spec(spec); spec.loader.exec_module(skript)
        with mock.patch.object(S, "dnes", lambda teraz=None: "2026-11-20"), mock.patch("builtins.print"):
            self.assertEqual(skript.sucho(None)[0], 10)
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM vysledky_dni").fetchone()[0], 0)      # nasucho nič nezapísalo
            self.assertEqual(skript.main(["--ticho"]), 0)
            self.assertEqual(skript.main(["--od", "zle"]), 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM vysledky_dni").fetchone()[0], 10)
        self.assertEqual(self.conn.execute("SELECT status, actor FROM automation_runs WHERE key=?", (skript.KEY_RUTINA,)).fetchall()[0][:], ("ok", "timer"))

    # ── kroky 3 a 4: pohľady a oddelenie používateľov ──
    def test_10_moje_len_vlastne_cisla(self):
        self.dopln(); self.pridel(A, B, C)
        ra, rb, rc = (self.get(u, "?obdobie=7")[1] for u in (A, B, C))
        self.assertEqual((ra["u"]["maily_clovek"]["d7"], rb["u"]["maily_clovek"]["d7"], rc["u"]["maily_clovek"]["d7"]), (4, 4, 0))   # A: 2+1+1 · B: 1+1+2
        self.assertEqual((ra["u"]["maily_clovek"]["dnes"], rb["u"]["maily_clovek"]["dnes"]), (1, 2))
        self.assertEqual((ra["u"]["odpovede_automat"]["d7"], rb["u"]["odpovede_automat"]["d7"], rc["u"]["odpovede_automat"]["d7"]), (3, 1, 0))
        for k, v in rc["u"].items():                                           # účet bez údajov nedostane ani jedno číslo iného
            self.assertIn(v["celkom"], (0, None), k)
            self.assertFalse([x for x in v["rad"] if x], k)
        self.assertFalse(any(rc["stav"].values()))
        i = ra["dni"].index(D)
        for k, n in OCAK_A.items():
            if k != "aktivny" and not k.startswith("spravy_"):
                self.assertEqual(ra["u"][k]["rad"][i], n, k)
        for k in ra["u"]:
            self.assertEqual(rb["u"][k]["rad"][i], OCAK_B.get(k, 0 if rb["u"][k]["od"] else None), k)

    def test_11_moje_nema_veci_bez_vlastnika(self):
        self.dopln(); self.pridel(A, B)
        for uid in (A, B):
            kod, r, _ = self.get(uid)
            self.assertEqual(kod, 200)
            self.assertEqual(set(r["u"]) & set(U.SYSTEMOVE), set())
            self.assertFalse([k for k in r["u"] if k.startswith(("ai_", "poistka_", "rutiny_", "prihlasenia_")) or k == "aktivny"])
            self.assertNotIn("ludia", r)
            self.assertEqual(set(r["stav"]) & set(U.STAV_SYSTEM), set())
            self.assertFalse([k for k in r["u"] if k.startswith("spravy_")])   # modul Správy nemá pridelený
            self.assertEqual(r["moduly"], {"msg": False})
        self.conn.execute("UPDATE modules SET enabled=1 WHERE key='msg'")
        self.conn.execute("INSERT OR REPLACE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,'msg',1,'')", (A,)); self.conn.commit()
        r = self.get(A)[1]
        self.assertEqual((r["u"]["spravy_email_dnu"]["d7"], r["u"]["spravy_tg_von"]["d7"]), (2, 1))     # správa patrí vlastníkovi vlákna
        self.assertFalse([k for k in self.get(B)[1]["u"] if k.startswith("spravy_")])

    def test_12_system_len_spravca(self):
        self.dopln(); self.pridel(A, B, C)
        for uid in (B, C):
            kod, r, _ = self.get(uid, "?pohlad=system")
            self.assertEqual((kod, r["ok"]), (403, False))
            self.assertEqual(set(r), {"ok", "error"})
            self.assertFalse(self.get(uid)[1]["smie_system"])
        kod, r, _ = self.get(A, "?pohlad=system&obdobie=30")
        self.assertEqual((kod, r["pohlad"], r["smie_system"]), (200, "system", True))
        i = r["dni"].index(D)
        for k in U.OSOBNE:                                                     # súčet „Moje“ všetkých = „Systém“ bez vecí bez vlastníka
            self.assertEqual(r["u"][k]["rad"][i], OCAK_A.get(k, 0) + OCAK_B.get(k, 0) if r["u"][k]["od"] else None, k)
        for k, n in OCAK_0.items():
            self.assertEqual(r["u"][k]["rad"][i], n, k)
        self.assertEqual(r["ludia"], {"dnes": 2, "d7": 2, "d30": 2, "d90": 2})
        self.assertEqual((r["stav"]["pouzivatelia"], r["stav"]["ulohy_otvorene"]), (3, 5))
        with self.assertRaises(V.BezOpravnenia):
            V.prehlad(self.conn, B, "system", 7, teraz=TERAZ)

    def test_13_bez_modulu_403_a_zly_vstup_400(self):
        self.dopln()
        self.assertEqual(self.get(A)[0], 403)                                  # ani správca nemá modul bez pridelenia
        self.pridel(A)
        self.assertEqual(self.get(B)[0], 403)
        for dotaz in ("?pohlad=vsetci", "?obdobie=8", "?obdobie=x"):
            self.assertEqual(self.get(A, dotaz)[0], 400, dotaz)
        self.assertEqual(self.get(A, "?user_id=2&uid=2&pouzivatel=2")[1]["u"]["maily_clovek"]["dnes"], 1)   # číslo používateľa z požiadavky sa neberie

    def rozpad(self, hodnota):
        """Vypínač rozpadu po ľuďoch nastaví test sám (None = kľúč v nastaveniach chýba); po teste sa vráti pôvodný stav."""
        V.vymaz_pamat()
        p = mock.patch.dict(db.LOCAL_DEFAULTS, {} if hodnota is None else {V.ROZPAD_KEY: hodnota})
        p.start(); self.addCleanup(p.stop)
        if hodnota is None:
            db.LOCAL_DEFAULTS.pop(V.ROZPAD_KEY, None)

    def test_14_rozpad_vypnuty_ziadne_cislo_ani_meno(self):
        self.dopln(); self.pridel(A, B, C)
        self.conn.execute("UPDATE users SET name=? WHERE id=?", ("Používateľ A", A)); self.conn.commit()
        mena = {r[0] for r in self.conn.execute("SELECT name FROM users")}
        self.assertEqual(len(mena), 3)
        for hodnota, stav in ((None, "nenastaveny"), (False, "vypnuty"), ("true", "neplatny"), (1, "neplatny"), (0, "neplatny"), ([True], "neplatny")):
            self.rozpad(hodnota)
            for uid, dotaz in ((A, "?pohlad=system"), (A, "?pohlad=system&obdobie=90"), (A, ""), (B, ""), (C, "?obdobie=30")):
                kod, r, telo = self.get(uid, dotaz)
                self.assertEqual((kod, r["rozpad_po_ludoch"]), (200, stav))
                self.assertEqual(set(r) - {"ludia"}, {"ok", "pohlad", "obdobie", "smie_system", "dni", "u", "stav", "moduly", "suhrn", "rozpad_po_ludoch"})
                self.assertTrue(all(isinstance(v, int) for v in r.get("ludia", {}).values()))      # len počty aktívnych, žiadne čísla účtov
                for zakazane in ('"po_ludoch"', '"meno"', "bez_modulu", "účet č.", *mena):             # surová odpoveď: žiadne meno ani rozpad
                    self.assertFalse(zakazane in telo, (stav, dotaz, zakazane))
            self.assertEqual(self.get(B, "?pohlad=system")[0], 403)

    def test_15_odpoved_bez_adries_a_obsahu(self):
        self.dopln(); self.pridel(A, B)
        for uid, dotaz in ((A, "?pohlad=system&obdobie=90"), (A, "?obdobie=90"), (B, "")):
            telo = self.get(uid, dotaz)[2]
            self.assertNotIn("@", telo)
            self.assertNotIn("TAJNY", telo)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM vysledky_den WHERE ukazovatel LIKE '%@%' OR ukazovatel LIKE '%TAJNY%'").fetchone()[0], 0)
        self.assertEqual({r[0] for r in self.conn.execute("SELECT DISTINCT ukazovatel FROM vysledky_den WHERE ukazovatel NOT LIKE 'stav_%'")} - set(U.UKAZOVATELE), set())

    def test_16_dnesok_sa_drzi_pat_minut(self):
        self.dopln(); self.pridel(A)
        self.assertEqual(V.prehlad(self.conn, A, "moje", 7, teraz=TERAZ)["u"]["maily_clovek"]["dnes"], 1)
        self.ev("2026-11-20", A, "ui", "mark_read", "d9", hodina=9); self.conn.commit()
        self.assertEqual(V.prehlad(self.conn, A, "moje", 7, teraz=TERAZ + 299)["u"]["maily_clovek"]["dnes"], 1)
        self.assertEqual(V.prehlad(self.conn, A, "moje", 7, teraz=TERAZ + 301)["u"]["maily_clovek"]["dnes"], 2)

    # ── krok 5: rozpad po ľuďoch a podrobnosti modulov ──
    def test_17_rozpad_zapnuty_len_spravca_v_systeme(self):
        self.dopln(); self.pridel(A, B)                                        # C modul nemá → vetu by nevidel → v rozpade nie je
        self.conn.execute("UPDATE users SET name=? WHERE id=?", ("Používateľ A", A))
        self.conn.execute("UPDATE users SET name=? WHERE id=?", ("Používateľ B", B)); self.conn.commit()
        self.rozpad(True)
        kod, r, telo = self.get(A, "?pohlad=system&obdobie=30")
        self.assertEqual((kod, r["rozpad_po_ludoch"]), (200, "zapnuty"))
        pl = r["po_ludoch"]
        self.assertEqual(set(pl), {"ludia", "bez_modulu"})
        self.assertEqual(([c["meno"] for c in pl["ludia"]], pl["bez_modulu"]), (["Používateľ A", "Používateľ B"], 1))
        for c in pl["ludia"]:                                                  # len meno a súčty výstupov – žiadne číslo účtu, žiadny rad po dňoch
            self.assertEqual(set(c), {"meno", "u"})
            self.assertEqual(set(c["u"]), set(V.ROZPAD_KLUCE))
            for v in c["u"].values():
                self.assertEqual(set(v), {"dnes", "d7", "d30", "d90", "celkom"})
        ca, cb = (c["u"] for c in pl["ludia"])
        self.assertEqual((ca["maily_clovek"]["d7"], cb["maily_clovek"]["d7"], ca["maily_clovek"]["dnes"], cb["maily_clovek"]["dnes"]), (4, 4, 1, 2))
        self.assertEqual((ca["odpovede_automat"]["d30"], cb["odpovede_automat"]["d30"], ca["kroky_automat"]["celkom"], cb["kroky_automat"]["celkom"]), (3, 1, 2, 0))
        for k in V.ROZPAD_KLUCE:                                               # čísla človeka = jeho „Moje“; súčet ľudí = „Systém“ (C nemá nič)
            self.assertIn(k, U.OSOBNE)
            for okno in ("dnes", "d7", "d30", "d90", "celkom"):
                self.assertEqual(cb[k][okno], self.get(B)[1]["u"][k][okno], (k, okno))
                if r["u"][k][okno] is not None:
                    self.assertEqual((ca[k][okno] or 0) + (cb[k][okno] or 0), r["u"][k][okno], (k, okno))
        self.assertNotIn("@", telo)
        self.assertNotIn("TAJNY", telo)
        # ten istý správca v „Moje“, bežný používateľ a účet bez modulu rozpad nedostanú; vypínač vidia
        for uid, dotaz in ((A, ""), (A, "?obdobie=90"), (B, ""), (B, "?obdobie=30")):
            kod, r2, telo2 = self.get(uid, dotaz)
            self.assertEqual((kod, r2["rozpad_po_ludoch"]), (200, "zapnuty"))
            for zakazane in ('"po_ludoch"', '"meno"', "bez_modulu", "Používateľ"):
                self.assertFalse(zakazane in telo2, (uid, dotaz, zakazane))
        kod, r3, telo3 = self.get(B, "?pohlad=system")
        self.assertEqual((kod, set(r3)), (403, {"ok", "error"}))
        self.assertNotIn("Používateľ", telo3)
        self.assertEqual(self.get(C, "?pohlad=system")[0], 403)
        m = mods.get("vysledky")                                               # spoločná cesta modulov: to isté pravidlo
        self.assertEqual(set(m.handle("prehlad", {"pohlad": "system"}, {"conn": self.conn, "user_id": B})), {"ok", "error"})
        self.assertNotIn("po_ludoch", m.handle("prehlad", {}, {"conn": self.conn, "user_id": B}))
        self.assertIn("po_ludoch", m.handle("prehlad", {"pohlad": "system"}, {"conn": self.conn, "user_id": A}))

    def test_18_rozpad_poradie_nezavisi_od_vykonu_a_meno_bez_adresy(self):
        self.dopln(); self.pridel(A, B, C)
        self.rozpad(True)
        mena = lambda: [c["meno"] for c in self.get(A, "?pohlad=system")[1]["po_ludoch"]["ludia"]]   # noqa: E731
        maily = lambda: [c["u"]["maily_clovek"]["dnes"] for c in self.get(A, "?pohlad=system")[1]["po_ludoch"]["ludia"]]   # noqa: E731
        for uid, meno in ((A, "Zeta"), (B, "Alfa"), (C, "Mí")):               # abecedne aj podľa výkonu by poradie vyšlo inak
            self.conn.execute("UPDATE users SET name=? WHERE id=?", (meno, uid))
        self.conn.commit()
        self.assertEqual((mena(), maily()), (["Zeta", "Alfa", "Mí"], [1, 2, 0]))
        for i in range(7):                                                     # tretí účet zrazu vedie – poradie sa nepohne
            self.ev("2026-11-20", C, "ui", "mark_read", f"c{i}", hodina=9)
        self.conn.commit(); V.vymaz_pamat()
        self.assertEqual((mena(), maily()), (["Zeta", "Alfa", "Mí"], [1, 2, 7]))
        r = self.get(A, "?pohlad=system")[1]
        self.assertFalse([k for c in r["po_ludoch"]["ludia"] for k in c if k not in ("meno", "u")])   # žiadne poradie, podiel ani percento
        # meno v tvare adresy alebo prázdne von nejde – nahradí ho číslo účtu
        self.conn.execute("UPDATE users SET name=? WHERE id=?", ("meno" + chr(64) + "priklad", B))
        self.conn.execute("UPDATE users SET name=? WHERE id=?", ("  ", C)); self.conn.commit()
        kod, r, telo = self.get(A, "?pohlad=system")
        self.assertEqual([c["meno"] for c in r["po_ludoch"]["ludia"]], ["Zeta", f"účet č. {B}", f"účet č. {C}"])
        self.assertNotIn("@", telo)
        self.assertNotIn("priklad", telo)

    @unittest.skipUnless(shutil.which("node"), "program node nie je nainštalovaný")
    def test_19_obrazovky_veta_rozpad_a_podrobnosti(self):
        self.dopln(); self.pridel(A, B)
        self.conn.execute("UPDATE users SET name=? WHERE id=?", ("Používateľ <b>A</b>", A))
        self.conn.execute("UPDATE users SET name=? WHERE id=?", ("Používateľ B", B)); self.conn.commit()
        vstup = {}
        for nazov, hodnota in (("vyp", False), ("zap", True)):
            self.rozpad(hodnota)
            vstup[nazov] = {"moje": self.get(B, "?obdobie=7")[1], "spravca_moje": self.get(A)[1], "system": self.get(A, "?pohlad=system&obdobie=7")[1],
                            "system90": self.get(A, "?pohlad=system&obdobie=90")[1], "moje90": self.get(B, "?obdobie=90")[1]}
        p = subprocess.run([shutil.which("node"), "-e", SKRIPT_UI], input=json.dumps(vstup), capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, UI=os.path.join(helpers.BASE_DIR, "ui")))
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout.strip().splitlines()[-1])
        veta = "Správca tejto inštalácie má zapnutý rozpad výsledkov po ľuďoch"
        for obrazovka in ("plna", "mobil"):
            vyp, zap = o["vyp"][obrazovka], o["zap"][obrazovka]
            # používateľ (aj správca v „Moje“) vidí vetu len pri zapnutom vypínači
            self.assertIn(veta, zap["moje"]); self.assertIn(veta, zap["spravca_moje"])
            self.assertNotIn(veta, vyp["moje"]); self.assertNotIn(veta, vyp["spravca_moje"]); self.assertNotIn(veta, zap["system"])
            # rozpad vidí len správca v pohľade Systém pri zapnutom vypínači; mená sú vypísané ako text
            self.assertIn("Po ľuďoch", zap["system"]); self.assertIn("Používateľ B", zap["system"]); self.assertIn("nie podľa výsledkov", zap["system"])
            self.assertLess(zap["system"].index("&lt;b&gt;A" if obrazovka == "plna" else "Používateľ <b>A</b>"), zap["system"].index("Používateľ B"))
            self.assertNotIn("<b>A</b>", zap["system"] if obrazovka == "plna" else "")
            self.assertIn("spracované e-maily: človek 4 | automat 1", zap["system"])                # Používateľ B za 7 dní
            for text in (vyp["system"], vyp["moje"], zap["moje"], zap["spravca_moje"]):
                self.assertNotIn("Po ľuďoch", text); self.assertNotIn("Používateľ", text)
            self.assertIn("rozpad po ľuďoch: vypnutý", vyp["system"]); self.assertIn("rozpad po ľuďoch: zapnutý", zap["system"])
            self.assertNotIn("%", zap["system"].split("Po ľuďoch")[1])                               # žiadne percentá porovnania medzi ľuďmi
            self.assertIn("Podrobnosti", zap["moje"]); self.assertIn("Podrobnosti", zap["system"])
        # podrobnosti modulov: každý ukazovateľ zvlášť s grafom za 90 dní; „Moje“ nemá moduly bez vlastníka
        pod = o["zap"]["pod"]
        self.assertEqual([k["nadpis"] for k in pod["system_posta"]], ["Prijaté e-maily (približne)", "Prečítané", "Vybavené", "Archivované", "Zmazané", "Pravidlá pošty", "Chyby pravidiel pošty"])
        precitane = pod["system_posta"][1]
        self.assertEqual((precitane["hlava"], precitane["dni"], precitane["rad2"]), ([["dnes", 3], ["7 dní", 8], ["30 dní", 8], ["90 dní", 8], ["celkom", 8]], 90, True))
        self.assertEqual(precitane["riadky"], ["za 90 dní: človek 8 · automat 0"])
        self.assertEqual([k["nadpis"] for k in pod["system_rutiny"]], ["Behy", "Behy s chybou"])
        self.assertEqual((pod["moje_rutiny"], pod["moje_aimotor"], pod["moje_poistka"], pod["nezname"]), ([], [], [], []))
        self.assertEqual(pod["svg_90"], 90)                                                          # graf má stĺpček na každý z 90 dní


    # ── zapojenie modulu ──
    def test_20_modul_a_dlazdica(self):
        self.assertIn("vysledky", mods.all_manifests())
        r = self.conn.execute("SELECT enabled FROM modules WHERE key='vysledky'").fetchone()
        self.assertEqual(r[0], 0)                                              # pri vydaní vypnutý
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM user_modules WHERE module_key='vysledky'").fetchone()[0], 0)   # nikomu samočinne
        self.assertNotIn("mod:vysledky", [t.get("id") for t in portal.dlazdice(self.conn, A)])
        self.pridel(B)
        dl = {t.get("id"): t for t in portal.dlazdice(self.conn, B)}
        self.assertEqual((dl["mod:vysledky"]["nazov"], dl["mod:vysledky"]["ikona"], dl["mod:vysledky"]["m"]), ("Výsledky", "📊", "vysledky"))
        self.assertNotIn("mod:vysledky", [t.get("id") for t in portal.dlazdice(self.conn, A)])
        m = mods.get("vysledky")
        self.assertEqual(m.handle("prehlad", {"pohlad": "system"}, {"conn": self.conn, "user_id": B})["ok"], False)
        self.assertTrue(m.handle("prehlad", {}, {"conn": self.conn, "user_id": B})["ok"])
        m.init_schema(self.conn); m.init_schema(self.conn)                     # opakovane nič nemení
        ui = os.path.join(helpers.BASE_DIR, "ui")
        for cesta in ("/vysledky.js", "/grafy.js", "/vysledky.css", "/m/m_vysledky.js"):
            self.assertTrue(os.path.isfile(os.path.join(ui, routes_static.STATIC[cesta][0])), cesta)
        for subor, text in (("index.html", '<script src="vysledky.js">'), ("index.html", '<script src="grafy.js">'), (os.path.join("m", "index.html"), '<script src="/m/m_vysledky.js">')):
            with open(os.path.join(ui, subor), encoding="utf-8") as f:
                self.assertIn(text, f.read())


if __name__ == "__main__":
    unittest.main()
