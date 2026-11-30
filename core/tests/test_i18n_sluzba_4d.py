"""Jazyková vrstva, krok 4d (23. 11. 2026): služba – oblasti sluzba_skupiny_pravidla, sluzba_komunikacia, sluzba_komunikacia_profily.

Nad SKUTOČNÝM slovníkom src/i18n/en:
  (a) odpoveď rozhrania je v jazyku požiadavky, bez cookie slovenská – zhodná so znením pred prevodom;
  (b) text, ktorý sa ukladá (návrh automatiky skupiny, dôvod pravidla odosielateľa, detail auditu, prvotné profily, register pravidiel pošty)
      alebo odchádza (riadok signálu), je v jazyku INŠTALÁCIE, aj keď požiadavka prišla po anglicky;
  (c) rozpoznávacie texty štítu a pokyny pre AI sa prekladom nemenia;
  (d) tabuľky názvov ostávajú slovenské (kľúč), každá ich hodnota má preklad pri výstupe;
  (e) vety prepísané z úlomkov a formát percent dávajú v slovenčine znak po znaku to isté ako pôvodné skladanie."""
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

from tests import helpers
from src import i18n
from src.api import routes_group_auto, routes_groups, routes_i18n
from src.modules import (groups, groups_auto, groups_process, groups_suggest, kanaly, komunikacia, komunikacia_profily, mail_rules, policy,
                         sablony_opravneni, skupiny, stit)
from src.store import db, db_schema_komunikacia

DIA = re.compile("[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ]")
KOREN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EN_INST = {i18n.KLUC_NASTAVENIA: "en"}


class H:
    """Náhrada obsluhy požiadavky: cookie zariadenia, prihlásený používateľ, zachytená odpoveď."""
    def __init__(self, cookies=None):
        self.cookies, self.user, self.sent, self.headers = cookies or {}, {"id": 1, "role": "admin"}, None, {}

    def _cookie(self, name):
        return self.cookies.get(name)

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype="application/json", code=200, extra_headers=None):
        self.sent = (code, json.loads(body))


def en(text, **kw):
    with i18n.v_jazyku("en"):
        return i18n.Tx(text, **kw)


STATS = {"window_days": 90, "n": 40, "decided": 40, "read": 38, "archive": 0, "delete": 0, "done": 0, "reply": 0, "open_case": 0, "open": 0,
         "attachment": 0, "starred": 0, "do_wait": 0, "age_days": 2, "senders": 1, "unread_manual": 0, "mails_case": 0, "mails_watch": 0,
         "policy": {}, "hours_to_read": None, "last_ts": 0, "inbox": 5}


class TSluzba4d(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("i18n_4d")
        self.conn = helpers.init_db_isolated()
        self.addCleanup(self.conn.close)
        self.addCleanup(i18n.nastav_jazyk, None)

    # ── (a) odpoveď rozhrania v jazyku požiadavky ────────────────────────────
    def test_01_ta_ista_poziadavka_s_cookie_en_a_bez_cookie(self):
        def get(cookies, cesta, fn=routes_groups.handle_get):
            h = H(cookies)
            h.path = cesta
            routes_i18n.nastav(h)
            fn(h, cesta.split("?")[0])
            i18n.nastav_jazyk(None)
            return h.sent
        bez, anglicky = get({}, "/api/groups/x/mails?state=zle"), get({"lang": "en"}, "/api/groups/x/mails?state=zle")
        self.assertEqual(bez, (400, {"ok": False, "error": "state musí byť all|unread|read|open"}))        # znenie pred prevodom
        self.assertEqual(anglicky[0], 400)
        self.assertNotIn("[", anglicky[1]["error"])
        self.assertIn("all|unread|read|open", anglicky[1]["error"])
        self.assertNotEqual(anglicky[1]["error"], bez[1]["error"])
        with mock.patch.object(groups_auto, "today", return_value=[], create=True):   # iný test sady funkciu today z modulu maže (poradie spustenia)
            sk = get({}, "/api/groups/automation/runs", routes_group_auto.handle_get)[1]
            an = get({"lang": "en"}, "/api/groups/automation/runs", routes_group_auto.handle_get)[1]
        self.assertEqual((sk["labels"], sk["skip_labels"]), (groups_auto.LABEL, groups_auto.SKIP_LABEL))   # slovenčina = tabuľky ako pred prevodom
        self.assertEqual((an["labels"]["archive"], an["labels"]["delete"]), (en("archív"), en("kôš")))
        self.assertEqual(set(an["skip_labels"]), set(groups_auto.SKIP_LABEL))

    def test_02_chyby_modulov_po_anglicky_bez_chybajuceho_prekladu(self):
        def chyby():
            von = [groups_process.process_group(1, "x", "nezmysel")["error"], groups.set_op(1, {"op": "nezmysel"})["error"]]
            for fn, a in ((policy.norm_key, ("",)), (komunikacia.nastav_osobu, (self.conn, 1, "nikto", "ui")),
                          (sablony_opravneni._sablona, ("nie-je",)), (groups_auto.validate, ({"mode": "zle"},))):
                try:
                    fn(*a)
                    von.append(None)
                except ValueError as e:
                    von.append(str(e))
            return von
        sk = chyby()
        self.assertEqual(sk[:4], ["nepovolená akcia: nezmysel", "neznáma operácia: nezmysel", "prázdny kľúč", "osoba neexistuje"])
        self.assertTrue(sk[4].startswith("neznáma šablóna 'nie-je' (povolené: ziak"), sk[4])
        with i18n.v_jazyku("en"):
            an = chyby()
        for s, a in zip(sk, an):
            self.assertNotEqual(s, a)
            self.assertNotIn("[", a)
            self.assertIsNone(DIA.search(a), a)

    # ── (b) ukladané a odchádzajúce texty v jazyku inštalácie ────────────────
    def test_03_navrh_automatiky_skupiny_sa_uklada_v_jazyku_instalacie(self):
        sk = groups_suggest.decide(dict(STATS))
        self.assertEqual(sk["sentence"], "Odporúčam: prečítané, aj existujúce maily (istota 95 %).")
        self.assertIn("Prečítané 95 % ≥ 60 % → označiť ako prečítané.", sk["reasons"])
        with i18n.v_jazyku("en"):                                                      # požiadavka po anglicky, inštalácia slovenská → uložený text slovenský
            self.assertEqual(groups_suggest.decide(dict(STATS)), sk)
            veta = groups_suggest.sentence_of(sk)                                      # popis akcie pri výstupe (routes_navrhy) je v jazyku požiadavky
            self.assertEqual(veta, en("prečítané") + en(", aj existujúce maily"))
        self.assertEqual(groups_suggest.sentence_of(sk), "prečítané, aj existujúce maily")
        with mock.patch.dict(db.APP_DEFAULTS, EN_INST), i18n.v_jazyku("sk"):          # anglická inštalácia: ukladá sa po anglicky, aj keď požiadavka je slovenská
            an = groups_suggest.decide(dict(STATS))
        self.assertIn("95%", an["sentence"])
        for t in [an["sentence"]] + an["reasons"]:
            self.assertNotIn("[", t)
            self.assertIsNone(DIA.search(t), t)
            self.assertNotIn(" %", t)

    def test_04_dovod_pravidla_audit_a_signal(self):
        helpers.seed_account(self.conn)
        rid = helpers.seed_mail(self.conn, "acc-test", 21, subject="Ponuka", from_addr="jan@example.test")
        with i18n.v_jazyku("en"), mock.patch("src.modules.cases_v6.ensure_case_from_star", return_value=None):
            policy.on_star(self.conn, 1, dict(helpers.mail_row(self.conn, rid)))
            riadok = komunikacia.signal_riadok(self.conn, 1, "nikto@example.test")
        self.assertEqual(self.conn.execute("SELECT reason FROM sender_policy WHERE key='email:jan@example.test'").fetchone()[0], "hviezdička (\\Flagged)")
        self.assertEqual(riadok, komunikacia.NEZNAMA_RIADOK)                           # signál ide na Telegram centrále – nie v jazyku požiadavky
        self.assertEqual(komunikacia.NEZNAMA_RIADOK, "osoba: neznáma → bez AI odpovede, Pridať osobu")
        self.assertEqual(komunikacia._do_auditu("ciel", "x"), "zadaný")
        with mock.patch.dict(db.APP_DEFAULTS, EN_INST):
            self.assertEqual(komunikacia.signal_riadok(self.conn, 1, "nikto@example.test"), en(komunikacia.NEZNAMA_RIADOK))
            self.assertEqual(komunikacia._do_auditu("ciel", "x", "stare"), en("zmenený"))
            self.assertEqual(groups._display_name("", ""), en("Skupina"))
        self.assertEqual(groups._display_name("", ""), "Skupina")
        self.assertEqual(groups.ORDER_NAME, "Objednávky")                              # názov sa ukladá a porovnáva – neprekladá sa nikde

    def test_05_prvotne_profily_a_register_pravidiel_posty(self):
        self.assertEqual(self.conn.execute("SELECT nazov FROM charaktery WHERE id='pravnik'").fetchone()[0], "Právnik")
        self.assertEqual([c[1] for c in db_schema_komunikacia.CHARAKTERY_SEED if c[0] == "pravnik"], ["Právnik"])     # tabuľka ostáva slovenská
        self.conn.execute("DELETE FROM osoba_profily") if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='osoba_profily'").fetchone() else None
        self.conn.execute("UPDATE osoby SET charakter=NULL")
        self.conn.execute("DELETE FROM charaktery")
        with mock.patch.dict(db.APP_DEFAULTS, EN_INST):
            db_schema_komunikacia.seed_charaktery(self.conn)
        r = self.conn.execute("SELECT nazov, popis_kratky FROM charaktery WHERE id='pravnik'").fetchone()
        self.assertEqual(r["nazov"], en("Právnik"))
        self.assertIsNone(DIA.search(r["popis_kratky"]), r["popis_kratky"])
        zle = [x["nazov"] for x in self.conn.execute("SELECT nazov, popis_kratky FROM charaktery") if "[" in x["nazov"] + x["popis_kratky"]]
        self.assertEqual(zle, [])
        # register pravidiel z kódu: v jazyku inštalácie; pravidlo inštalácie (vlastné texty) sa neprekladá
        vlastne = {"nazov": "moje-pravidlo", "poradie": 90, "rezim": "navrh", "handler": "recenzie.navrh", "podmienky": {"domain": ["example.test"]},
                   "register": {"nazov": "Môj názov", "kroky": ["môj krok"], "vlastnik": "ja"}}
        zapisane = []
        with mock.patch.dict(db.APP_DEFAULTS, EN_INST), mock.patch.object(mail_rules.automatizacia, "get_automation", return_value=None), \
                mock.patch.object(mail_rules.automatizacia, "register_upsert", side_effect=lambda c, d: zapisane.append(d)):
            mail_rules.seed_default_rules(self.conn, 1, rules=[mail_rules.DEFAULT_RULES[0], vlastne])
        self.assertEqual(zapisane[0]["nazov"], en("Google recenzie → návrh odpovede"))
        self.assertEqual(zapisane[0]["kroky"][0], en("rozpoznať recenziu"))
        self.assertEqual(zapisane[0]["vlastnik"], "v6/reviews")
        self.assertEqual((zapisane[1]["nazov"], zapisane[1]["kroky"], zapisane[1]["vlastnik"]), ("Môj názov", ["môj krok"], "ja"))
        self.assertEqual(mail_rules.DEFAULT_RULES[0]["register"]["nazov"], "Google recenzie → návrh odpovede")
        self.assertEqual([r["nazov"] for r in mail_rules.DEFAULT_RULES[:2]], list(mail_rules.NAZVY_VSEOBECNYCH))

    # ── (c) rozpoznávanie a pokyny pre AI ────────────────────────────────────
    def test_06_stit_rozpoznava_po_slovensky_a_vypisuje_v_jazyku_poziadavky(self):
        self.assertEqual([v[0] for v in stit.DRUHY.values()],
                         ["inštrukčný vzor", "neviditeľné", "typ prílohy nie je pre osobu povolený", "osobného bota používa iný klient"])
        with i18n.v_jazyku("en"), mock.patch.dict(db.APP_DEFAULTS, EN_INST):          # ani anglická požiadavka a inštalácia rozpoznávanie nemení
            self.assertEqual(stit._druhy(["inštrukčný vzor: ignore previous", "neviditeľné znaky"]), ["vzor", "skryte"])
            self.assertEqual(stit.zaznamenaj(self.conn, 1, "tg", "x@example.test", [stit.DRUHY["iny-klient"][0]], "kanal:1"), ["iny-klient"])
        r = self.conn.execute("SELECT id, ts, action, target, detail FROM audit_log WHERE action=?", (stit.NALEZ,)).fetchone()
        self.assertEqual(r["detail"], "kanal=tg zdroj=kanal:1 druh=iny-klient")
        sk = stit._zasah(r)
        self.assertEqual((sk["kanal"], sk["zachytene"], sk["vysledok"]),
                         ("Telegram", "osobného bota používa iný klient (409 Conflict)", "kanál osobného bota pozastavený, správca upozornený"))
        with i18n.v_jazyku("en"):
            an = stit._zasah(r)
            zak, nastroje = stit.zakazane(), stit._nastroje(["Bash", "Neznamy"])
            self.assertEqual(stit._kanal_txt("chat"), en("Správy"))
            self.assertEqual((stit._kanal_txt("email"), stit._kanal_txt("nieco"), stit._kanal_txt("")), ("e-mail", "nieco", "—"))
        self.assertEqual(an["kanal"], "Telegram")
        for t in [an["zachytene"], an["vysledok"]] + [z["nazov"] + z["popis"] for z in zak] + nastroje:
            self.assertNotIn("[", t)
            self.assertIsNone(DIA.search(t), t)
        self.assertEqual(nastroje[1], "Neznamy")                                       # neznámy názov ostáva tak, ako je
        self.assertEqual(stit.zakazane(), stit.ZAKAZANE_VZDY)                          # slovenčina = tabuľka ako pred prevodom
        self.assertEqual(stit.ZNACKA, "⚠️ Štít: v správe je vzor podvrhnutého pokynu")

    def test_07_pokyny_pre_ai_ostavaju_slovenske(self):
        dalsie = [{"id": "pravnik"}, {"id": "kouc"}]
        with i18n.v_jazyku("en"), mock.patch.dict(db.APP_DEFAULTS, EN_INST):
            self.assertEqual(komunikacia_profily.hlavicka(dalsie), " · ďalšie profily: pravnik, kouc")
            self.assertEqual(skupiny.ZASADA, "Pravidlá skupiny platia pre všetkých členov rovnako; údaje z modulov a z účtov členov sa v skupine neposkytujú.")
            self.assertTrue(sablony_opravneni.SABLONY["ziak"]["polia"]["ciel"].startswith("Zisti, ktoré učivo"))
            self.assertEqual(sablony_opravneni.zoznam()[0]["polia"]["ciel"], en("zadaný v šablóne"))
        s = i18n._nacitaj("en")["sluzba"]["texty"]
        for t in (skupiny.ZASADA, "· ďalšie profily:", sablony_opravneni.SABLONY["ziak"]["polia"]["ciel"]):
            self.assertNotIn(t, s)

    # ── (d) tabuľky názvov ───────────────────────────────────────────────────
    def test_08_kazda_hodnota_tabuliek_ma_preklad(self):
        tab = {"LABEL": groups_auto.LABEL.values(), "SKIP_LABEL": groups_auto.SKIP_LABEL.values(), "POLITIKY": kanaly.POLITIKY.values(),
               "STAV_TEXT": komunikacia.STAV_TEXT.values(), "CISLA_K06": [v[2] for v in komunikacia.CISLA_K06.values()],
               "CHYBA_STLPEC": [skupiny.CHYBA_STLPEC], "STUPNE_NAZVY": db_schema_komunikacia.STUPNE_NAZVY.values(),
               "SEED": [t for c in db_schema_komunikacia.CHARAKTERY_SEED for t in c[1:3]],
               "SABLONY": [t for s in sablony_opravneni.SABLONY.values() for t in (s["nazov"], s["popis"])],
               "NAZVY_OPR": sablony_opravneni.NAZVY_OPR.values(), "NAZVY_POLI": sablony_opravneni.NAZVY_POLI.values(),
               "NAZVY_NASTR": sablony_opravneni.NAZVY_NASTR.values(), "SMER_TXT": sablony_opravneni.SMER_TXT.values(), "_ZAP": sablony_opravneni._ZAP.values(),
               "NASTROJE": stit.NASTROJE.values(), "DRUHY": [v[1] for v in stit.DRUHY.values()], "KANALY": [stit.KANALY["chat"], stit.KANALY["priloha"]],
               "ZAKAZANE": [t for z in stit.ZAKAZANE_VZDY for t in z.values()], "ZNACKA": [stit.ZNACKA], "NEZNAMA": [komunikacia.NEZNAMA_RIADOK],
               "REGISTER": [t for r in mail_rules.DEFAULT_RULES[:2] for k, v in r["register"].items() if k != "vlastnik" for t in (v if isinstance(v, list) else [v])]}
        zle = [(meno, t) for meno, hodnoty in tab.items() for t in hodnoty if en(t).startswith("[") or not en(t).strip()]
        self.assertEqual(zle, [])
        with i18n.v_jazyku("en"):
            self.assertEqual(groups_auto.nazvy({"x": "kôš"}), {"x": en("kôš")})
            self.assertEqual([sablony_opravneni._typ_prilohy(t) for t in ("video", "ostatne", "obrazok")], ["video", "other", "image"])
        self.assertEqual([sablony_opravneni._typ_prilohy(t) for t in ("video", "ostatne", "obrazok")], ["video", "ostatné", "obrázok"])
        self.assertEqual(groups_auto.nazvy(groups_auto.LABEL), groups_auto.LABEL)

    # ── (e) prepísané vety a formáty ─────────────────────────────────────────
    def test_09_prepisane_vety_davaju_po_slovensky_povodne_znenie(self):
        def povodne_koren(raw):
            return f"projekt bota nie je dostupný ({'nastavenie ' + kanaly.ROOT_KEY if raw else 'projekt ' + kanaly.PROJEKT} — chýba zložka configs)"
        with mock.patch.object(kanaly.db, "get_setting", return_value="/neexistuje/4d"):
            self.assertEqual(kanaly.koren(self.conn), (None, povodne_koren(True)))
            with i18n.v_jazyku("en"):
                self.assertEqual(kanaly.koren(self.conn)[1], "bot project is not available (setting kanaly.batbot_dir — configs folder is missing)")
        with mock.patch.object(kanaly.db, "get_setting", return_value=""), mock.patch.object(kanaly.os.path, "isdir", return_value=False):
            self.assertEqual(kanaly.koren(self.conn), (None, povodne_koren(False)))
        vyp = {"opravnenia": {"media_odoslanie": 0, "media_prijem": 0}, "prilohy": {}}
        with mock.patch.object(skupiny, "pravidla_skupiny", return_value=vyp):
            for smer, slovo in (("von", "posielanie"), ("dnu", "prijímanie")):
                self.assertEqual(skupiny.posud_prilohy(self.conn, "1", smer, [{"typ": "obrazok"}]), (False, f"skupina má vypnuté {slovo} príloh (karta skupiny)"))
            with i18n.v_jazyku("en"):                                                  # dôvod preberá poistka a ukladá ho → jazyk inštalácie
                self.assertEqual(skupiny.posud_prilohy(self.conn, "1", "von", [{"typ": "obrazok"}])[1], "skupina má vypnuté posielanie príloh (karta skupiny)")
            with mock.patch.dict(db.APP_DEFAULTS, EN_INST):
                self.assertEqual(skupiny.posud_prilohy(self.conn, "1", "dnu", [{"typ": "obrazok"}])[1], "receiving attachments is turned off for the group (group card)")
        self.assertEqual([groups_suggest._fmt_pct(x) for x in (0, 0.854, 1)], ["0 %", "85 %", "100 %"])
        with i18n.v_jazyku("en"):
            self.assertEqual(groups_suggest._fmt_pct(0.854), "85 %")                   # formát uloženého textu = jazyk inštalácie
        with mock.patch.dict(db.APP_DEFAULTS, EN_INST):
            self.assertEqual(groups_suggest._fmt_pct(0.854), "85%")
        with self.assertRaises(ValueError) as e:
            skupiny._hodnota(self.conn, "kontext_n", "999")
        self.assertEqual(str(e.exception), komunikacia.CISLA_K06["kontext_n"][2])
        with i18n.v_jazyku("en"), self.assertRaises(ValueError) as e:
            skupiny._hodnota(self.conn, "kontext_n", "999")
        self.assertEqual(str(e.exception), en(komunikacia.CISLA_K06["kontext_n"][2]))

    def test_10_skript_pravidiel_skupiny_bezi_z_ineho_priecinka(self):
        """Skript spúšťa bot z vlastného projektu: jazyková vrstva sa musí načítať aj mimo koreňa služby a nápoveda ostáva slovenská."""
        r = subprocess.run([sys.executable, os.path.join(KOREN, "scripts", "skupina_pravidla.py"), "--help"], capture_output=True, text=True, cwd="/", timeout=60)
        self.assertEqual(r.returncode, 2, r.stderr)                                     # skript každé ukončenie argparse hlási ako chybné parametre
        self.assertIn("Pravidlá skupiny pre bota EXAMPLE-ORG (krok 10b) — len čítanie.", r.stdout)
        self.assertIn("kľúč bota (skupiny obsluhuje bat_bot)", r.stdout)
        r = subprocess.run([sys.executable, os.path.join(KOREN, "scripts", "skupina_pravidla.py")], capture_output=True, text=True, cwd="/", timeout=60)
        self.assertEqual((r.returncode, json.loads(r.stdout.strip().splitlines()[-1])), (2, {"chyba": "chybné parametre"}))


if __name__ == "__main__":
    unittest.main()
