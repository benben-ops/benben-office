"""Jazyková vrstva, krok 4a (22. 11. 2026): prvý beh prevodu služby – oblasti sluzba_rozhranie, sluzba_posta, sluzba_pripady_ukony.

Nad SKUTOČNÝM slovníkom src/i18n/en:
  (a) tá istá požiadavka rozhrania vráti s cookie lang=en anglický text, bez cookie slovenský – zhodný so znením pred prevodom;
  (b) text, ktorý sa ukladá do dát alebo auditu, ostáva v jazyku INŠTALÁCIE, aj keď požiadavka prišla po anglicky;
  (c) značky a predpony, podľa ktorých program rozpoznáva, sa prekladom nemenia;
  (d) tabuľky názvov ostávajú slovenské (kľúč), prekladá sa až pri výstupe; neznámy kód ostáva kódom;
  (e) vety prepísané z úlomkov a formáty dávajú v slovenčine znak po znaku to isté ako pôvodné skladanie."""
import datetime
import json
import re
import unittest
from unittest import mock

from tests import helpers
from src import i18n
from src.api import routes_bulk, routes_i18n, routes_navrhy, serialize
from src.modules import actions_bulk, actions_done, actions_tasks, audit_revert, cases_v6, prilohy_typy, roles
from src.pipeline import triage
from src.store import db

DIA = re.compile("[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ]")


class H:
    """Náhrada obsluhy požiadavky: cookie zariadenia, prihlásený používateľ, zachytená odpoveď."""
    def __init__(self, cookies=None, user=None):
        self.cookies, self.user, self.sent, self.headers = cookies or {}, user or {"id": 1, "role": "admin"}, None, {}

    def _cookie(self, name):
        return self.cookies.get(name)

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


def poziadavka(cookies, fn, *a):
    """Tak, ako to robí src/api/app.py: najprv jazyk požiadavky, potom obsluha. → (kód, telo odpovede)"""
    h = H(cookies)
    routes_i18n.nastav(h)
    fn(h, *a)
    i18n.nastav_jazyk(None)
    return h.sent


class TSluzba4a(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("i18n_4a")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.addCleanup(i18n.nastav_jazyk, None)
        helpers.seed_account(self.conn)
        self.rid = helpers.seed_mail(self.conn, "acc-test", 11, subject="Ponuka", from_addr="jan@example.test")

    # ── (a) odpoveď rozhrania v jazyku požiadavky ────────────────────────────
    def test_01_ta_ista_poziadavka_s_cookie_en_a_bez_cookie(self):
        bez = poziadavka({}, routes_bulk.handle_get, "/api/bulk/abc")
        en = poziadavka({"lang": "en"}, routes_bulk.handle_get, "/api/bulk/abc")
        self.assertEqual(bez, (400, {"ok": False, "error": "zlé id"}))                 # znenie pred prevodom
        self.assertEqual(en, (400, {"ok": False, "error": "invalid id"}))
        self.assertEqual(poziadavka({}, routes_bulk.handle_get, "/api/bulk/999999")[1]["error"], "beh nenájdený")
        self.assertEqual(poziadavka({"lang": "en"}, routes_bulk.handle_get, "/api/bulk/999999")[1]["error"], "run not found")
        self.assertEqual(poziadavka({"lang": "xx"}, routes_bulk.handle_get, "/api/bulk/abc")[1]["error"], "zlé id")    # neznámy jazyk = jazyk inštalácie
        telo = {"type": "done", "id": "x"}
        self.assertEqual(poziadavka({}, actions_done.handle_post, "/api/action", telo)[1]["error"], "zlé id")
        self.assertEqual(poziadavka({"lang": "en"}, actions_done.handle_post, "/api/action", telo)[1]["error"], "invalid id")

    def test_02_chyby_modulov_po_anglicky_bez_chybajuceho_prekladu(self):
        sk = [actions_tasks.create_task(999999, 1)["error"], actions_tasks.create_task_manual(1, "")["error"], actions_tasks.set_task_status("x", 1, "done")["error"],
              actions_bulk.start(1, "neexistuje", [1])["error"], actions_bulk.start(1, "archive", [])["error"]]
        self.assertEqual(sk, ["správa nenájdená", "prázdny názov úlohy", "úloha nenájdená", "neznáma akcia: neexistuje", "prázdny zoznam správ"])
        with i18n.v_jazyku("en"):
            en = [actions_tasks.create_task(999999, 1)["error"], actions_tasks.create_task_manual(1, "")["error"], actions_tasks.set_task_status("x", 1, "done")["error"],
                  actions_bulk.start(1, "neexistuje", [1])["error"], actions_bulk.start(1, "archive", [])["error"]]
            with self.assertRaises(ValueError) as e:
                roles.save_role(self.conn, "X", "n", "p")
            en.append(str(e.exception))
        self.assertEqual(en[:3] + en[5:], ["email not found", "empty task name", "task not found", "invalid role id (a-z, 0-9, _; 2–40 characters)"])
        self.assertEqual(en[3], "unknown action: neexistuje")
        self.assertEqual([t for t in en if "[" in t or DIA.search(t)], [])

    # ── (b) ukladané texty v jazyku inštalácie ───────────────────────────────
    def test_03_ulozene_texty_ostavaju_v_jazyku_instalacie(self):
        with i18n.v_jazyku("en"):                                                      # požiadavka po anglicky, inštalácia slovenská
            self.assertTrue(actions_tasks.create_task(self.rid, 1)["ok"])
            self.assertTrue(actions_done.set_done(self.rid, 1)["ok"])
        t = self.conn.execute("SELECT title, notes FROM tasks WHERE user_id=1").fetchone()
        self.assertEqual((t["title"], t["notes"]), ("Vybaviť: Ponuka", "Z e-mailu od: Tester"))
        self.assertEqual(helpers.audit_rows(self.conn, action="done")[-1]["detail"], "db-only (bez IMAP)")
        with mock.patch.dict(db.APP_DEFAULTS, {i18n.KLUC_NASTAVENIA: "en"}):          # anglická inštalácia: ukladá sa po anglicky, aj keď požiadavka je slovenská
            with i18n.v_jazyku("sk"):
                rid2 = helpers.seed_mail(self.conn, "acc-test", 12, subject="Dopyt", from_addr="eva@example.test")
                self.assertTrue(actions_tasks.create_task(rid2, 1)["ok"])
                self.assertEqual(actions_tasks.create_task(999999, 1)["error"], "správa nenájdená")       # odpoveď rozhrania ostáva v jazyku požiadavky
        t = self.conn.execute("SELECT title, notes FROM tasks WHERE user_id=1 AND title LIKE '%Dopyt'").fetchone()
        self.assertEqual((t["title"], t["notes"]), ("Handle: Dopyt", "From an email from: Tester"))

    def test_04_udalost_pripadu_a_prvotne_naplnenie(self):
        riadok = {"id": 7, "kind": "task", "status": "accepted"}
        with mock.patch.object(cases_v6, "emit_event", side_effect=lambda c, u, cid, ev, text: text):
            with i18n.v_jazyku("en"):
                self.assertEqual(cases_v6.on_state_change(self.conn, 1, "x.test", riadok, "open"), "🔁 x.test: akcia #7 (úloha) → prijatá · stav prípadu open")
                self.assertEqual(cases_v6.on_state_change(self.conn, 1, "x.test", {"id": 8, "kind": "none", "status": "iny"}, "open"),
                                 "🔁 x.test: akcia #8 (info) → iny · stav prípadu open")
            with mock.patch.dict(db.APP_DEFAULTS, {i18n.KLUC_NASTAVENIA: "en"}):
                self.assertEqual(cases_v6.on_state_change(self.conn, 1, "x.test", riadok, "open"), "🔁 x.test: action #7 (task) → accepted · case state open")
        self.assertEqual(self.conn.execute("SELECT name FROM mail_roles WHERE id='obchodnik'").fetchone()[0], "Obchodník")
        self.assertEqual(roles.SEED_ROLES[0][1], "Obchodník")                          # konštanta ostáva slovenská (kľúč)
        self.conn.execute("DELETE FROM mail_roles")
        with mock.patch.dict(db.APP_DEFAULTS, {i18n.KLUC_NASTAVENIA: "en"}):
            roles.seed(self.conn)
        self.assertEqual(self.conn.execute("SELECT name FROM mail_roles WHERE id='obchodnik'").fetchone()[0], "Salesperson")

    def test_05_verdikt_pravidla_sa_uklada_v_jazyku_instalacie(self):
        r = dict(helpers.mail_row(self.conn, self.rid))
        with i18n.v_jazyku("en"), mock.patch.object(triage.policy, "apply_verdict", return_value=None, create=True):
            try:
                triage.apply_policy_skip(self.conn, r, "noise", "test", "email:jan@example.test")
            except Exception:                                                          # noqa: BLE001 – po zápise verdiktu nasleduje vykonanie, ktoré tu neskúšame
                pass
        self.assertEqual(helpers.mail_row(self.conn, self.rid)["ai_verdict"], "Šum (policy)")
        self.assertEqual(triage.POLICY_VERDICT_LABEL["noise"], "Šum (policy)")

    # ── (c) rozpoznávané texty ───────────────────────────────────────────────
    def test_06_predpona_permanent_a_detail_auditu_na_vyber(self):
        s = i18n._nacitaj("en")["sluzba"]["texty"]
        s_predponou = {sk: en for sk, en in s.items() if sk.startswith("permanent:")}
        self.assertGreaterEqual(len(s_predponou), 3)
        self.assertEqual([sk for sk, en in s_predponou.items() if not en.startswith("permanent:")], [])     # actions_flags._PERM: podľa predpony sa zápis neopakuje
        self.assertNotIn("bulk z trash (natrvalo)", s)                                 # audit_revert.recent vyberá riadky cez NOT LIKE 'bulk z %' – text sa neprekladá
        with open(actions_bulk.__file__, encoding="utf-8") as f:
            zdroj = f.read()
        self.assertIn('detail="bulk z trash (natrvalo)"', zdroj)
        self.assertIn('detail=f"bulk z {folder} uid=', zdroj)

    # ── (d) tabuľky názvov ───────────────────────────────────────────────────
    def test_07_tabulky_nazvov_sa_prekladaju_az_pri_vystupe(self):
        self.assertEqual((actions_bulk.LABEL["archive"], audit_revert.ACTION_LABEL["reply"], prilohy_typy.NAZVY["obrazok"], serialize.PRIORITY["crit"]["label"]),
                         ("archív", "odpoveď", "obrázok", "Kritické"))
        sk = [audit_revert._label(a) for a in ("bulk_archive", "reply", "bulk_neznama", "neznamy_kod", "task_done", "done")]
        self.assertEqual(sk, ["hromadne: archív", "odpoveď", "hromadne: neznama", "neznamy_kod", "úloha: done", "hotovo"])
        self.assertEqual(serialize._priority(), serialize.PRIORITY)
        with i18n.v_jazyku("en"):
            en = [audit_revert._label(a) for a in ("bulk_archive", "reply", "bulk_neznama", "neznamy_kod", "task_done", "done")]
            pr = serialize._priority()
        self.assertEqual(en, ["bulk: archive", "reply", "bulk: neznama", "neznamy_kod", "task: done", "done"])
        self.assertEqual([pr[k]["label"] for k in ("crit", "info", "noise")], ["Critical", "Info", "Noise"])
        self.assertEqual(pr["crit"]["dot"], serialize.PRIORITY["crit"]["dot"])

    def test_08_posudok_prilohy_je_ukladany_text(self):
        pov = {"von": {t: {"povolene": 0, "max_mb": 20} for t in prilohy_typy.TYPY_PRILOH}}
        with i18n.v_jazyku("en"):
            self.assertEqual(prilohy_typy.posud(self.conn, None, "von", [{"typ": "obrazok", "size_bytes": 1}], povolenia_skupiny=pov),
                             (False, "skupina nemá povolené prílohy typu obrázok (karta skupiny)"))
        with mock.patch.dict(db.APP_DEFAULTS, {i18n.KLUC_NASTAVENIA: "en"}):
            ok, dovod = prilohy_typy.posud(self.conn, None, "von", [{"typ": "video", "size_bytes": 1}], povolenia_skupiny=pov)
        self.assertEqual((ok, bool(DIA.search(dovod)), "[" in dovod, "video" in dovod), (False, False, False, True))

    # ── (e) vety prepísané z úlomkov a formáty ───────────────────────────────
    def test_09_prepisane_vety_davaju_po_slovensky_povodne_znenie(self):
        hits, kluc = 3, "domain:x.test"
        src = "odosielateľa" if kluc.startswith("email:") else f"domény {kluc[7:]}"                        # skladanie pred prevodom (bec89cf)
        self.assertEqual(i18n.Txi("Naučené: {n}× si takto spracoval maily od domény {domena}", n=hits, domena=kluc[7:]), f"Naučené: {hits}× si takto spracoval maily od {src}")
        self.assertEqual(i18n.Txi("Naučené: {n}× si takto spracoval maily od odosielateľa", n=hits), f"Naučené: {hits}× si takto spracoval maily od odosielateľa")
        cid, n, stav, kind, state = "x.test", 2, "hotové", "task", "open"
        self.assertEqual(i18n.Txi("🔁 {cid}: hromadne {n} akcií → {stav} ({kind}) · stav prípadu {state}", cid=cid, n=n, stav=stav, kind=kind, state=state),
                         f"🔁 {cid}: hromadne {n} akcií → {stav}" + f" ({kind})" + f" · stav prípadu {state}")
        self.assertEqual(i18n.Txi("🔁 {cid}: hromadne {n} akcií → {stav} · stav prípadu {state}", cid=cid, n=n, stav=stav, state=state),
                         f"🔁 {cid}: hromadne {n} akcií → {stav}" + f" · stav prípadu {state}")
        meno, app, email, minut, link = "Ján", "BenBen Office", "jan@example.test", 60, "https://example.test/r"
        povodne = ("Dobrý deň, " + str(meno) + ",\n\nniekto (pravdepodobne Vy) požiadal o obnovenie hesla do " + app + " pre účet "
                   + email + ".\n\nNové heslo si nastavíte na tomto odkaze (platí " + str(minut) + " minút, dá sa použiť raz):\n"
                   + link + "\n\nAk ste o obnovenie nežiadali, tento e-mail ignorujte — heslo ostáva nezmenené.\n\nToto je automatická správa systému " + app + ".")
        veta = ("Dobrý deň, {meno},\n\nniekto (pravdepodobne Vy) požiadal o obnovenie hesla do {aplikacia} pre účet {email}.\n\n"
                "Nové heslo si nastavíte na tomto odkaze (platí {minut} minút, dá sa použiť raz):\n{odkaz}\n\n"
                "Ak ste o obnovenie nežiadali, tento e-mail ignorujte — heslo ostáva nezmenené.\n\nToto je automatická správa systému {aplikacia}.")
        self.assertEqual(i18n.Txi(veta, meno=meno, aplikacia=app, email=email, minut=str(minut), odkaz=link), povodne)
        with open(serialize.__file__.replace("serialize.py", "app.py"), encoding="utf-8") as f:
            self.assertIn(json.dumps(veta, ensure_ascii=False)[1:60], f.read().replace('"\n                               "', ""))    # tá istá veta je v programe
        with mock.patch.dict(db.APP_DEFAULTS, {i18n.KLUC_NASTAVENIA: "en"}):
            en = i18n.Txi(veta, meno=meno, aplikacia=app, email=email, minut=str(minut), odkaz=link)
        self.assertTrue(en.startswith("Hello Ján,\n\nSomeone (probably you)") and link in en and "[" not in en and not DIA.search(en.replace("Ján", "")), en)

    def test_10_datum_a_percenta(self):
        d = datetime.datetime(2026, 11, 5, 14, 30)                                     # štvrtok
        self.assertEqual(serialize._when(d.isoformat()), f"štvrtok {d.day}.{d.month}. o {d.strftime('%H:%M')}")       # skladanie pred prevodom
        stary = int((datetime.datetime.now() - datetime.timedelta(days=30)).timestamp())
        self.assertEqual(serialize._short_time(stary), datetime.datetime.fromtimestamp(stary).strftime("%d.%m."))
        self.assertEqual(routes_navrhy._pct(0.854), "85 %")
        with i18n.v_jazyku("en"):
            self.assertEqual(serialize._when(d.isoformat()), "Thursday 5 Nov at 14:30")
            dt = datetime.datetime.fromtimestamp(stary)
            self.assertEqual(serialize._short_time(stary), "%d %s" % (dt.day, dt.strftime("%b")))
            self.assertEqual(routes_navrhy._pct(0.854), "85%")

    def test_11_kazda_hodnota_tabuliek_ma_preklad(self):
        """Tabuľky sa prekladajú cez premennú (Tx(TAB[k])) – kontrola prevodu také volanie nevidí, preto ich hodnoty overuje tento test."""
        from src.api import guards
        from src.modules import actions_flags, case_context, cases_bulk
        O = "sluzba_pripady_ukony"
        tabulky = [(actions_bulk.LABEL.values(), None), (audit_revert.ACTION_LABEL.values(), "sluzba_posta"), (routes_navrhy.ZVYK.values(), None),
                   ([x for v in routes_navrhy.VERDIKT.values() for x in v], O), (routes_navrhy.PO_AUTO.values(), None),
                   (actions_flags._PERMANENT_MSG.values(), None), (case_context.SECTION_TITLES.values(), None), (cases_bulk._STATUS_LABEL.values(), None),
                   (cases_v6._STATUS_LABEL.values(), O), ([v for k, v in cases_v6._KIND_LABEL.items() if k != "none"], None),
                   ([v for k, v in prilohy_typy.NAZVY.items() if k != "video"], None), (triage.POLICY_VERDICT_LABEL.values(), None),
                   ([x for r in roles.SEED_ROLES for x in r[1:]], None), ([v["label"] for k, v in serialize.PRIORITY.items() if k != "info"], None),
                   ([guards.GENERIC_LOGIN_ERROR, guards.THROTTLE_ERROR], None)]
        hodnoty = [(t, ktx) for tab, ktx in tabulky for t in tab]
        self.assertGreater(len(hodnoty), 70)
        self.assertEqual([t for t, ktx in hodnoty if i18n._preloz("en", t, ktx).startswith("[")], [])
        self.assertEqual([t for t, ktx in hodnoty if i18n._preloz("sk", t, ktx) != t], [])

    def test_12_text_pridany_po_prevode_povod_aktera(self):
        """Modul overeného pôvodu aktéra (23. 11. 2026) pribudol do prevedenej oblasti po prevode – jeho výnimka má slovenské znenie bez zmeny a anglický preklad."""
        from src.modules import povod
        for jazyk, text in ((None, "neznámy druh pôvodu: fax"), ("en", "unknown kind of origin: fax")):
            i18n.nastav_jazyk(jazyk)
            with self.assertRaises(ValueError) as c:
                povod.ludsky_povod("fax", 1)
            self.assertEqual(str(c.exception), text)
        self.assertIsNone(povod.aktualny())


if __name__ == "__main__":
    unittest.main()
