"""Jazyková vrstva, krok 4c (23. 11. 2026): prevod služby – oblasti sluzba_moduly, sluzba_manifesty, sluzba_centrala, sluzba_hlasenia.

Nad SKUTOČNÝM slovníkom src/i18n/en:
  (a) odpoveď rozhrania je v jazyku požiadavky, v slovenčine znak po znaku ako pred prevodom;
  (b) hlásenia (ranný súhrn, denné kontroly), texty do registra automatizácií a do stavových súborov idú v jazyku INŠTALÁCIE,
      aj keď ich zostavenie spustí požiadavka v inom jazyku;
  (c) vety prepísané z úlomkov, formáty dátumu a náhrady v hotovom texte (centrála – zhrnutie, recenzie) dávajú v slovenčine to isté
      ako pôvodné skladanie – pôvodný postup je tu zapísaný ako porovnávací vzor;
  (d) názvy modulov a položiek menu z manifestov sa prekladajú až pri výstupe; kľúče a údaje inštalácie sa neprekladajú;
  (e) každá hodnota tabuliek názvov, ktorá sa prekladá cez premennú, má preklad."""
import datetime
import itertools
import json
import os
import re
import shutil
import time
import unittest
from unittest import mock

from tests import helpers
from src import i18n, mods
from src.api import routes_i18n, routes_reports
from src.modules import (ai_motor_platba, centrala, centrala_instalacia, centrala_instrukcie, centrala_zapnutie as cz, centrala_zhrnutie,
                         denne_kontroly, dokumenty, hlas_hlasy, hlas_odpoved, podklad_spravca, projekty, projekty_zapis, reports, reviews)
from src.mods.recenzie import manifest as recenzie
from src.store import db

DIA = re.compile("[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ]")
PONDELOK = time.mktime((2026, 11, 23, 8, 0, 0, 0, 0, -1))          # pondelok 23. 11. 2026 08:00 miestneho času
EN_INSTALACIA = {i18n.KLUC_NASTAVENIA: "en"}


class H:
    """Náhrada obsluhy požiadavky: cookie zariadenia, prihlásený používateľ, zachytená odpoveď."""
    def __init__(self, cookies=None):
        self.cookies, self.sent, self.path, self.headers = cookies or {}, None, "/", {}

    def _cookie(self, name):
        return self.cookies.get(name)

    def _auth_user(self):
        return {"id": 1, "role": "admin"}

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


def poziadavka(cookies, fn, cesta):
    h = H(cookies)
    h.path = cesta
    routes_i18n.nastav(h)
    fn(h, cesta)
    i18n.nastav_jazyk(None)
    return h.sent


def stara_hlavicka(secs, now, weekly=False):
    """Hlavička ranného súhrnu tak, ako ju skladal program pred krokom 4c (porovnávací vzor)."""
    lt = time.localtime(now)
    chk = [s for s in secs if not s.get("unchecked")]
    n_bez = len(secs) - len(chk)
    n_ok = sum(1 for s in chk if s["status"] == "ok")
    n_warn = sum(1 for s in chk if s["status"] == "warn")
    n_alarm = sum(1 for s in chk if s["status"] == "alarm")
    kind = "Ranný súhrn (týždenný)" if weekly else "Ranný súhrn"
    pocty = (f"🟢 {n_ok}/{len(chk)} kontrolovaných v poriadku" if n_bez else f"🟢 {n_ok}/{len(secs)} modulov OK")
    return (f"🌅 {kind} · {reports.DAYS[lt.tm_wday]} {lt.tm_mday}. {lt.tm_mon}. {lt.tm_year} · "
            f"{pocty} | 🟠 {n_warn} upozornení | 🔴 {n_alarm} alarmov" + (f" | ⚪ {n_bez} bez kontroly" if n_bez else ""))


def stary_mail_recenzie(parsed, reply, source, cc, z):
    """E-mail modulu recenzie tak, ako vznikal pred krokom 4c: text pre Google + náhrady kusov hotového textu (porovnávací vzor)."""
    stars = parsed.get("stars")
    subj = f"Recenzia Google: {parsed.get('name') or 'neznámy'} ({stars if stars is not None else '?'}★) – návrh odpovede"
    lines = ["Dobrý deň,", "",
             f"na Google prišla nová recenzia od {parsed.get('name') or 'neznámeho používateľa'}"
             + (f" ({stars} hviezdičiek)" if stars is not None else "") + ".",
             "Text recenzie: " + (parsed.get("text") or "(len hodnotenie, bez textu)"), "",
             "NAVRHOVANÁ ODPOVEĎ (skopírujte do Firemného profilu → Odpovedať na recenziu):", "", reply, ""]
    if parsed.get("url"):
        lines += ["Odkaz na odpoveď: " + parsed["url"], ""]
    lines += [f"Návrh vytvoril automat služby pošty ({'AI' if source == 'ai' else 'šablóna'}); kópia pre kontrolu: {cc or '—'}."]
    google = subj, "\n".join(lines)
    if z is None:
        return google
    subj, body = google
    nazov = {"heureka": "Heureka", "shoptet": "Shoptet", "ine": "recenzia"}.get(z, "recenzia")
    subj = subj.replace("Recenzia Google:", f"Recenzia {nazov}:")
    if not parsed.get("name"):
        subj = subj.replace(": neznámy (", ": zákazník (")
        body = body.replace("od neznámeho používateľa", f"od zákazníka ({nazov})")
    body = body.replace("na Google prišla nová recenzia", f"na {nazov} prišla nová recenzia (hodnotenie)")
    body = body.replace("skopírujte do Firemného profilu → Odpovedať na recenziu", f"skopírujte do administrácie {nazov} → reakcia na hodnotenie")
    if parsed.get("order_id"):
        body = body.replace("Text recenzie:", f"Objednávka: {parsed['order_id']}\nText recenzie:")
    return subj, body


STARE_SPOLOCNE = {"Prihlásenie majú spoločné.": ai_motor_platba.CENTRALA_VETA, " (používa ho aj AI motor)": "",
                  " (to isté prihlásenie používa aj AI motor)": ""}       # náhrady, ktoré zhrnutie centrály robilo v hotovej vete pred krokom 4c


class TSluzba4c(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("i18n_4c")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.addCleanup(i18n.nastav_jazyk, None)
        self.hl = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_tmp", "hlasenia_i18n_4c")
        shutil.rmtree(self.hl, ignore_errors=True)
        os.makedirs(self.hl)
        stare = os.environ.get("HLASENIA_DIR")
        os.environ["HLASENIA_DIR"] = self.hl
        self.addCleanup(lambda: os.environ.pop("HLASENIA_DIR", None) if stare is None else os.environ.__setitem__("HLASENIA_DIR", stare))
        self.addCleanup(shutil.rmtree, self.hl, True)

        p = mock.patch.dict(db.LOCAL_DEFAULTS, {reports.SEKCIE_KEY: []})                  # testy nezávisia od sekcií v nastaveniach inštalácie
        p.start()
        self.addCleanup(p.stop)

    def _uloha(self, nazov, due, priorita="high"):
        self.conn.execute("INSERT INTO tasks(id, user_id, title, due, priority, status, created_at) VALUES (?,?,?,?,?,?,?)",
                          ("t-" + nazov, 1, nazov, due, priorita, "open", "2026-11-01T00:00:00"))
        self.conn.commit()

    # ── (a) odpoveď rozhrania v jazyku požiadavky ────────────────────────────
    def test_01_odpoved_rozhrania_v_jazyku_poziadavky(self):
        self.assertEqual(poziadavka({}, routes_reports.handle_get, "/api/reports/nic"), (404, {"ok": False, "error": "neznáma cesta"}))
        self.assertEqual(poziadavka({"lang": "en"}, routes_reports.handle_get, "/api/reports/nic"), (404, {"ok": False, "error": "unknown path"}))
        with mock.patch.dict(db.LOCAL_DEFAULTS, {reports.SEKCIE_KEY: []}):               # bez sekcií a názvov z nastavení inštalácie
            sk = poziadavka({}, routes_reports.handle_get, "/api/reports/overview")[1]
            en = poziadavka({"lang": "en"}, routes_reports.handle_get, "/api/reports/overview")[1]
        mena = lambda d: [next(m["name"] for m in d["modules"] if m["modul"] == k) for k in ("posta", "zalohy", "infra")]   # noqa: E731
        self.assertEqual(mena(sk), ["Pošta a prípady", "Zálohy", "Stav počítača"])                                   # znenia pred prevodom
        self.assertEqual(mena(en), ["Mail and cases", "Backups", "Computer status"])
        self.assertEqual((sk["days"], en["days"][0], en["days"][6]), (list(reports.DAYS), "Monday", "Sunday"))
        self.assertEqual([m["modul"] for m in sk["modules"]], [m["modul"] for m in en["modules"]])                   # kľúče sekcií sa neprekladajú
        with i18n.v_jazyku("en"):
            self.assertEqual(centrala_instrukcie.over({"nazov": "", "oslovenie": "x", "jazyk": "y"})[1], "field “installation name” is required")
            self.assertEqual(centrala_instrukcie.over({"nazov": "a", "oslovenie": "x", "jazyk": ""})[1], "field “language” is required")
            with self.assertRaises(ValueError) as e:
                projekty_zapis._cisty(5, "stav")
            self.assertEqual(str(e.exception), "status: expected text")
        self.assertEqual(centrala_instrukcie.over({"nazov": "a", "oslovenie": "x", "jazyk": ""})[1], "pole „jazyk“ je povinné")

    def test_02_nazov_sekcie_z_nastaveni_instalacie_je_udaj(self):
        with mock.patch.dict(db.LOCAL_DEFAULTS, {reports.SEKCIE_KEY: [{"kluc": "sklad", "nazov": "Sklad", "rezim": "daily"},
                                                                     {"kluc": "infra", "nazov": "Servery"}, {"kluc": "zle kluc"}]}):
            with i18n.v_jazyku("en"):
                o = reports.overview(self.conn, 1, PONDELOK)
            self.assertEqual({m["modul"]: m["name"] for m in o["modules"]}, {"posta": "Mail and cases", "zalohy": "Backups", "infra": "Servery", "sklad": "Sklad"})
            self.assertEqual(len(o["errors"]), 1)
            self.assertFalse(DIA.search(o["errors"][0]), o["errors"][0])                 # chyba nastavenia je veta programu → po anglicky
            self.assertIn("zle kluc", o["errors"][0])
            self.assertTrue(DIA.search(reports.overview(self.conn, 1, PONDELOK)["errors"][0]))

    # ── (b) hlásenia v jazyku inštalácie ─────────────────────────────────────
    def test_03_ranny_suhrn_ide_v_jazyku_instalacie(self):
        sk = reports.compose(self.conn, 1, PONDELOK)
        self.assertTrue(sk.startswith("<b>🌅 Ranný súhrn · pondelok 23. 11. 2026 · 🟢 0/3 modulov OK | 🟠 3 upozornení | 🔴 0 alarmov</b>"), sk)
        self.assertIn("<b>📬 Pošta a prípady</b> 🟠\n⚠️ posta: bez hlásenia od nikdy", sk)
        with i18n.v_jazyku("en"):                                                        # náhľad otvorený po anglicky: správa ostáva slovenská
            self.assertEqual(reports.compose(self.conn, 1, PONDELOK), sk)
        with mock.patch.dict(db.APP_DEFAULTS, EN_INSTALACIA):
            en = reports.compose(self.conn, 1, PONDELOK)
            with i18n.v_jazyku("sk"):
                self.assertEqual(reports.compose(self.conn, 1, PONDELOK), en)
        self.assertTrue(en.startswith("<b>🌅 Morning summary · Monday 23 Nov 2026 · 🟢 0/3 modules OK | 🟠 3 warnings | 🔴 0 alarms</b>"), en)
        self.assertIn("<b>📬 Mail and cases</b> 🟠\n⚠️ posta: no report since never", en)
        self.assertNotIn("[", en.replace("[all]", ""))
        self.assertFalse(DIA.search(en), en)

    def test_04_stavovy_subor_sekcie_v_jazyku_instalacie(self):
        with i18n.v_jazyku("en"):
            reports.produce_posta(self.conn, 1, PONDELOK)
            reports._bez_kontroly("zalohy", PONDELOK)
        o = reports.read_status("posta")
        self.assertEqual(o["title"], "Pošta a prípady")
        self.assertEqual(o["lines"][:3], ["Nové prípady za 24 h: 0 · otvorené akcie: 0", "AUTO odpovede včera: 0/%d" % o["meta"]["limit"],
                                          "Úlohy po termíne: 0 · 🤖 AI-auto dnes: 0"])
        self.assertEqual(o["lines"][3], "Úlohy: 0 dnes · 0 po termíne")
        self.assertEqual((reports.read_status("zalohy")["title"], reports.read_status("zalohy")["lines"]), ("Zálohy", [reports.NEKONTROLUJE]))
        with mock.patch.dict(db.APP_DEFAULTS, EN_INSTALACIA):
            reports.produce_posta(self.conn, 1, PONDELOK)
            reports._bez_kontroly("zalohy", PONDELOK)
        o = reports.read_status("posta")
        self.assertEqual((o["title"], o["lines"][0], o["lines"][3]), ("Mail and cases", "New cases in 24 h: 0 · open actions: 0", "Tasks: 0 today · 0 overdue"))
        self.assertEqual((reports.read_status("zalohy")["title"], reports.read_status("zalohy")["lines"]), ("Backups", ["not checked in this installation yet"]))
        self.assertTrue(reports.read_status("zalohy")["meta"][reports.META_NEKONTROLUJE])       # príznak, podľa ktorého program rozpoznáva, sa nemení

    def test_05_denna_kontrola_text_register_a_tlacidla(self):
        self._uloha("Zavolať", "2026-11-23")
        self._uloha("Faktúra", "2026-11-20", "crit")
        self._uloha("Poznámka", "2026-11-22", "info")
        sk = denne_kontroly.zostav(self.conn, 1, "rano", PONDELOK)["text"]
        self.assertEqual(sk, "🗓 Ranná kontrola · pondelok 23. 11. 2026\n📌 Úlohy dnes (1)\n• Zavolať (vysoká)\n⏰ Po termíne (2)\n"
                             "• Faktúra (20. 11., 3 dni po termíne, kritická)\n• Poznámka (22. 11., 1 deň po termíne, info)")
        with i18n.v_jazyku("en"):
            self.assertEqual(denne_kontroly.zostav(self.conn, 1, "rano", PONDELOK)["text"], sk)
            self.assertEqual(denne_kontroly.vysledok_text({"dnes": 1, "po_termine": 2, "udalosti": 0}, "rano"), "1 úloh dnes, 2 po termíne")
            self.assertEqual(denne_kontroly.due(self.conn, 1, "rano", PONDELOK - 7200)[1], "before 07:00")       # dôvod pre obrazovku: jazyk požiadavky
        with mock.patch.dict(db.APP_DEFAULTS, EN_INSTALACIA):
            en = denne_kontroly.zostav(self.conn, 1, "rano", PONDELOK)["text"]
            poobede = denne_kontroly.zostav(self.conn, 1, "poobede", PONDELOK)["text"]
            a = denne_kontroly.zaregistruj(self.conn, 1, "rano")
            kl = denne_kontroly.klavesnica([{"title": "Zavolať"}])
        self.assertEqual(en, "🗓 Morning check · Monday 23 Nov 2026\n📌 Tasks today (1)\n• Zavolať (high)\n⏰ Overdue (2)\n"
                             "• Faktúra (20 Nov, 3 days overdue, critical)\n• Poznámka (22 Nov, 1 day overdue, info)")
        self.assertEqual(poobede, "🗓 Afternoon check · tomorrow Tuesday 24 Nov\nNo tasks for tomorrow. 👍")
        from src.modules import automatizacia
        r = automatizacia.get_automation(self.conn, denne_kontroly.KEY_RANO)
        self.assertEqual((r["nazov"], r["kroky"], r["spustac"]), ("Morning daily check – tasks today and overdue", ["load tasks", "compose message", "send to TG"], "07:00 daily"))
        self.assertTrue(a)
        r = denne_kontroly.zaregistruj(self.conn, 1, "rano") and automatizacia.get_automation(self.conn, denne_kontroly.KEY_RANO)
        self.assertEqual((r["nazov"], r["kroky"], r["spustac"]), (denne_kontroly.REGISTER["rano"]["nazov"], denne_kontroly.KROKY, "07:00 denne"))
        # krok 4e (23. 11. 2026): tlačidlá klávesnice Telegramu idú v jazyku inštalácie; predponu rozpoznáva hotovo_sluzba.prefixy() v oboch zneniach
        self.assertEqual([x[0]["text"] for x in kl["keyboard"][-2:]], ["✅ Done: Zavolať", "📋 All open cases"])
        self.assertEqual(kl["input_field_placeholder"], "✅ Done: <task> or message…")

    # ── (c) prepísané vety, formáty a náhrady dávajú po slovensky pôvodné znenie ──
    def test_06_hlavicka_suhrnu_a_riadok_ulohy_ako_pred_prevodom(self):
        sady = [[], [{"status": "ok"}], [{"status": "ok"}, {"status": "warn"}, {"status": "alarm"}],
                [{"status": "warn", "unchecked": True}, {"status": "ok"}], [{"status": "warn", "unchecked": True}] * 2]
        for secs, posun, weekly in itertools.product(sady, (0, 86400 * 3, 86400 * 40, -86400 * 330), (False, True)):
            self.assertEqual(reports.header(secs, PONDELOK + posun, weekly), stara_hlavicka(secs, PONDELOK + posun, weekly))
        for ts in (PONDELOK, PONDELOK + 86400 * 45 + 3600 * 9 + 300):
            lt = time.localtime(ts)
            self.assertEqual(reports.fmt_ts(ts), f"{lt.tm_mday}. {lt.tm_mon}. {lt.tm_hour:02d}:{lt.tm_min:02d}")
        self.assertEqual(reports.fmt_ts(None), "nikdy")
        den = datetime.date(2026, 11, 23)
        for n, p in itertools.product((0, 1, 2, 4, 5, 30, 400), ("crit", "high", "act", "info", "noise", "", None)):
            d = den - datetime.timedelta(days=n)
            casti = ([f"{d.day}. {d.month}., {n} {'deň' if n == 1 else ('dni' if n < 5 else 'dní')} po termíne"] if n else []) \
                + ([denne_kontroly.PRIORITA[p]] if p in denne_kontroly.PRIORITA else [])
            vzor = "• Úloha" + (f" ({', '.join(casti)})" if casti else "")
            self.assertEqual(denne_kontroly._riadok_ulohy({"title": "Úloha", "due": d.isoformat(), "priority": p}, den), vzor)
        self.assertEqual(denne_kontroly._riadok_ulohy({"title": "", "due": "2026-11-25"}, den), "• (bez názvu) (25. 11.)")
        self.assertEqual((denne_kontroly._fmt_den(den), denne_kontroly._fmt_den(den, True)), ("pondelok 23. 11.", "pondelok 23. 11. 2026"))

    def test_07_zhrnutie_centraly_vyber_vety_pred_prekladom(self):
        def riadky(program, robot, subory, doplnok, zotrvanie):
            return [{"id": i, "splnene": s} for i, s in (("program", program), ("robot", robot), ("subory", subory), ("doplnok", doplnok), ("zotrvanie", zotrvanie))]
        zapnutia = [{"rezim": cz.MIMO}, {"rezim": cz.CHYBA, "veta": "balík zapnutia nie je v tejto inštalácii"},
                    {"rezim": cz.CHYBA, "veta": "balík zapnutia nepatrí k tejto inštalácii (priečinok inštalácie nemá časti „core“ a „controller“)"}, {}, None]
        zapnutia += [{"rezim": cz.BALIK, "riadky": riadky(*k), "sparovanie": {"hotove": sp}}
                     for k in itertools.product((True, False), repeat=5) for sp in (True, False)]
        n = 0
        for zap, ma, okno, prihl in itertools.product(zapnutia, ({"ma": True}, {"ma": False}, None), ("bezi", "nebezi", "nezname"), (True, False, None)):
            bez = centrala_zhrnutie.zhrnutie(ma, zap, {"stav": okno}, prihl, motor_na_kluci=False)
            s = centrala_zhrnutie.zhrnutie(ma, zap, {"stav": okno}, prihl, motor_na_kluci=True)
            vzor = dict(bez)
            for kluc in ("veta", "vysvetlenie"):
                for stare, nove in STARE_SPOLOCNE.items():
                    vzor[kluc] = vzor[kluc].replace(stare, nove)
            self.assertEqual(s, vzor)
            n += 1
        self.assertGreater(n, 1500)
        z = centrala_zhrnutie.zhrnutie({"ma": False}, {"rezim": cz.BALIK, "riadky": riadky(False, False, True, True, True)}, {"stav": "nebezi"}, False)
        self.assertEqual(z["veta"], "Centrála ešte nie je zapnutá. Prihlásenie ešte chýba (to isté prihlásenie používa aj AI motor). "
                                    "Zostávajú 2 kroky: prihlásenie a programy, robot.")
        self.assertEqual((z["stit"], z["vysvetlenie"]), ("nezapnutá", centrala_zhrnutie.VYSVETLENIE))
        with i18n.v_jazyku("en"):
            e = centrala_zhrnutie.zhrnutie({"ma": False}, {"rezim": cz.BALIK, "riadky": riadky(False, False, True, True, True)}, {"stav": "nebezi"}, False, True)
            self.assertEqual(e["veta"], "The Controller is not turned on yet. Sign-in is still missing. 2 steps left: sign-in and programs, robot.")
            self.assertEqual(e["vysvetlenie"].count("."), 2)
            self.assertFalse(DIA.search(e["vysvetlenie"] + e["dalej"] + e["stit"]), e)
            jeden = centrala_zhrnutie.zhrnutie({"ma": False}, {"rezim": cz.BALIK, "riadky": riadky(True, True, True, False, True)}, {"stav": "nebezi"}, True)
            self.assertIn("1 step left: Telegram plugin.", jeden["veta"])
            # príčina „balík tu nie je“ sa rozpozná aj z anglickej vety stavu zapnutia (predtým len podľa slovenského „nie je“)
            _, dovod = cz.balik({"setup": "/neexistuje", "ctrl": "/x", "koren": "/x", "jadro": "/x", "nastavenia": "/x"})
            self.assertFalse(DIA.search(dovod), dovod)
            self.assertEqual(centrala_zhrnutie.zhrnutie({"ma": False}, {"rezim": cz.CHYBA, "veta": dovod}, {"stav": "nezname"})["poloha"], "bez_balika")
        self.assertEqual(centrala_zhrnutie.zhrnutie({"ma": False}, {"rezim": cz.CHYBA, "veta": cz.BEZ_BALIKA}, {"stav": "nezname"})["poloha"], "bez_balika")

    def test_08_mail_recenzie_zdroj_parametrom(self):
        mriezka = itertools.product(("Jana", "", None), (None, 1, 5), ("Super obchod.", "", None), (None, "https://example.test/r/1"),
                                    (None, "20260001"), ("ai", "template"), ("kontrola@example.test", ""), (None, "heureka", "shoptet", "ine", "nezname"))
        n = 0
        for name, stars, text, url, order, source, cc, z in mriezka:
            p = {"name": name, "stars": stars, "text": text, "url": url, "order_id": order}
            novy = reviews.build_mail(p, "Ďakujeme!", source, cc) if z is None else recenzie.build_mail(p, "Ďakujeme!", source, cc, z)
            self.assertEqual(novy, stary_mail_recenzie(p, "Ďakujeme!", source, cc, z))
            n += 1
        self.assertEqual(n, 3 * 3 * 3 * 2 * 2 * 2 * 2 * 5)
        p = {"name": "", "stars": 4, "text": None, "url": None, "order_id": "77"}
        with i18n.v_jazyku("en"):                                                        # e-mail odchádza → jazyk inštalácie, nie jazyk požiadavky
            self.assertEqual(recenzie.build_mail(p, "Thanks", "ai", "", "heureka"), stary_mail_recenzie(p, "Thanks", "ai", "", "heureka"))
        with mock.patch.dict(db.APP_DEFAULTS, EN_INSTALACIA):
            subj, body = recenzie.build_mail(p, "Thanks", "ai", "", "heureka")
            self.assertEqual(reviews.compose({"name": "Jana", "stars": 5, "text": None})[0][:44], "Thank you for the five-star rating, Jana! We")
        self.assertEqual(subj, "Heureka review: customer (4★) – reply draft")
        self.assertEqual(body.split("\n")[:4], ["Hello,", "", "there is a new review (rating) on Heureka from a customer (Heureka) (4 stars).",
                                                "Order: 77"])
        self.assertIn("SUGGESTED REPLY (copy into the Heureka administration → reply to the rating):", body)
        self.assertFalse(DIA.search(subj + body), body)
        self.assertNotIn("[", subj + body)
        self.assertEqual(reviews.compose({"name": "Jana", "stars": 5, "text": None})[0][:39], "Ďakujeme za päť hviezdičiek, Jana! Váži")

    # ── (d) manifesty: názvy pri výstupe ─────────────────────────────────────
    def test_09_nazvy_modulov_z_manifestov_pri_vystupe(self):
        man = mods.all_manifests()
        self.assertGreaterEqual(len(man), 8)
        for key, m in man.items():                                                      # slovenčina: presne to, čo posielalo /api/modules pred prevodom
            self.assertEqual(mods.pre_obrazovku(key, m), {"key": key, "name": m.get("name", key), "nav": m.get("nav"), "mail_actions": m.get("mail_actions", [])})
        with i18n.v_jazyku("en"):
            en = {key: mods.pre_obrazovku(key, m) for key, m in man.items()}
        self.assertEqual((en["automatizacia"]["name"], en["automatizacia"]["nav"]), ("Automation", {"ic": "🤖", "label": "Automation"}))   # nález N6 (0.18.6): dlaždica ako ostatné, nie veľkými písmenami
        self.assertEqual((en["dokumenty"]["key"], en["dokumenty"]["name"], en["msg"]["nav"]), ("dokumenty", "Documents", None))
        self.assertEqual(man["automatizacia"]["nav"]["label"], "AUTOMATIZÁCIA")          # manifest sa prekladom nemení (kľúč pre register aj pre testy)
        texty = [t for m in man.values() for t in (m.get("name"), m.get("description"), (m.get("nav") or {}).get("label")) if t]
        self.assertEqual([t for t in texty if i18n._preloz("en", t).startswith("[")], [])
        mods.sync_registry(self.conn)
        riadky = {r["key"]: dict(r) for r in self.conn.execute("SELECT key, name, description FROM modules")}
        self.assertEqual(riadky["projekty"]["name"], "Projekty")                         # do tabuľky ide slovenský text manifestu aj pri anglickej požiadavke
        self.assertEqual(mods.pre_spravu(dict(riadky["projekty"])), riadky["projekty"])
        with i18n.v_jazyku("en"):
            self.assertEqual(mods.pre_spravu(dict(riadky["projekty"]))["name"], "Projects")
            self.assertFalse(DIA.search(mods.pre_spravu(dict(riadky["vysledky"]))["description"]))
            self.assertEqual(mods.pre_spravu({"key": "projekty", "name": "Vlastný názov", "description": ""})["name"], "Vlastný názov")
            self.assertEqual(mods.pre_spravu({"key": "bez-manifestu", "name": "Jadro", "description": "Popis"}), {"key": "bez-manifestu", "name": "Jadro", "description": "Popis"})

    def test_10_tabulky_modulov_pri_vystupe(self):
        self.assertEqual(dokumenty._nazov_typu("Hlavná kniha"), "Hlavná kniha")
        self.assertEqual(projekty.BEZ_ZOZNAMU_SPRAVCA, "Pre správcu: hotový zoznam projektov zo súboru sa dá pripojiť v nastaveniach inštalácie "
                                                       "(config/local-defaults.json, kľúč projekty.register).")
        self.assertEqual(i18n.Tx(projekty.BEZ_ZOZNAMU_VETA, REGISTER_KEY=projekty.REGISTER_KEY), projekty.BEZ_ZOZNAMU_SPRAVCA)
        self.assertEqual(i18n.Tx(projekty_zapis.KLUC_VETA_TVAR, MAX_KLUC=projekty_zapis.MAX_KLUC), projekty_zapis.KLUC_VETA)
        self.assertIn("najviac %d znakov" % projekty_zapis.MAX_KLUC, projekty_zapis.KLUC_VETA)
        self.assertEqual(hlas_odpoved.text_na_citanie("Prvá veta je tu. " * 40, 120)[0][-len(hlas_odpoved.ZAVER):], hlas_odpoved.ZAVER)
        with i18n.v_jazyku("en"):
            self.assertEqual((dokumenty._nazov_typu("Hlavná kniha"), dokumenty._nazov_typu("Vlastný typ inštalácie")), ("General ledger", "Vlastný typ inštalácie"))
            self.assertEqual(projekty._stav("aktivny")[1], "aktívny")                     # tabuľka ostáva slovenská
            self.assertFalse(DIA.search(i18n.Tx(projekty.BEZ_ZOZNAMU_VETA, REGISTER_KEY=projekty.REGISTER_KEY)))
            self.assertEqual(centrala_instalacia.KTO["sluzba"], "služba")
            self.assertEqual(hlas_odpoved.text_na_citanie("Prvá veta je tu. " * 40, 120)[0][-len(hlas_odpoved.ZAVER):], hlas_odpoved.ZAVER)   # hlas osobe: jazyk inštalácie
            self.assertEqual(podklad_spravca.riadok_suhrnu({"typ": "zapis"}), "\n📌 Osobe odišlo potvrdenie; práca (zapis) čaká na vás – Nastavenia › Centrála.")

    # ── (e) každá hodnota tabuliek má preklad ────────────────────────────────
    def test_11_kazda_hodnota_tabuliek_ma_preklad(self):
        """Tabuľky sa prekladajú cez premennú (Tx(TAB[k])) – kontrola prevodu také volanie nevidí, preto ich hodnoty overuje tento test."""
        tabulky = [denne_kontroly.DAYS, [v for k, v in denne_kontroly.PRIORITA.items() if k != "info"], denne_kontroly.KROKY,
                   [x for r in denne_kontroly.REGISTER.values() for x in (r["nazov"], r["vystup"])], reports.DAYS, [m[2] for m in reports.CORE],
                   [reports.NEKONTROLUJE], centrala.POPIS, centrala_instalacia.POPIS_BEZ, centrala_instalacia.KTO.values(),
                   [p[2] for p in centrala_instrukcie.POLIA], [v for k, v in centrala_zhrnutie.KROK.items() if k != "robot"], centrala_zhrnutie.STIT.values(),
                   [centrala_zhrnutie.VYSVETLENIE, centrala_zhrnutie.VYSVETLENIE_NA_KLUCI, centrala_zhrnutie.SPARUJ, centrala_zhrnutie.MIMO_VETA,
                    centrala_zhrnutie.MIMO_ZAKAZY, cz.BEZ_BALIKA, ai_motor_platba.CENTRALA_VETA],
                   [v[1] for v in dokumenty.TYPY.values()], [dokumenty.BEZ_FIRIEM], [x for s in projekty.STAVY + (projekty.INE,) for x in s[1:]],
                   [projekty.BEZ_PROJEKTOV, projekty.BEZ_ZOZNAMU_VETA, projekty.BEZ_CENTRALY, projekty.CENTRALA_NEZISTENA],
                   projekty_zapis.MENA.values(), [projekty_zapis.KLUC_VETA_TVAR, projekty_zapis.LEN_SPRAVCA, projekty_zapis.Z_REGISTRA],
                   podklad_spravca.PRACA.values(), [hlas_hlasy.PREDVOLENY, hlas_hlasy.SKUSKA_VETA, hlas_hlasy.POPIS_OSOBE],
                   [hlas_odpoved.ZAVER, hlas_odpoved.POPIS_TG, hlas_odpoved.TEXT_EMAIL], [recenzie.ZDROJE["ine"]]]
        hodnoty = [t for tab in tabulky for t in tab]
        self.assertGreater(len(hodnoty), 90)
        self.assertEqual([t for t in hodnoty if i18n._preloz("en", t).startswith("[")], [])
        self.assertEqual([t for t in hodnoty if i18n._preloz("sk", t) != t], [])


if __name__ == "__main__":
    unittest.main()
