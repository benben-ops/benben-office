"""Komunikácia v2 – krok 8b (16. 11. 2026, plans/plan-komunikacia-v2-krok08b-2026-11-16.md): skupiny s vlastnými pravidlami.
Nastavenia bota sú UKÁŽKOVÉ súbory z tests/test_kanaly.py (dočasný priečinok tests/_tmp/kanaly_bot, fiktívne čísla chatov); skutočný projekt bota
ani služba sa nečítajú. Žiadne volanie AI, žiadna sieť, žiadne správy. Dočasná DB tests/_tmp/skupiny.db.
Overuje: predvolené pravidlá, nastavenie a kontroly, prílohy skupiny (video povolené skupine prejde pre registrovaného aj neregistrovaného člena
ROVNAKO a pravidlá osôb sa tým nemenia), kontext správy (skupina / súkromný chat člena / správca / nečlen / iný bot), text pre AI skupiny bez
modulov osoby, akcie len správca + audit, API, idempotentné stĺpce, DB bez nových stĺpcov, prenos stĺpca prilohy_von."""
import os
import shutil
import sqlite3
import unittest

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from tests.test_kanaly import BOT_DIR, G_API, G_HOLA, G_KVIZ, _H, _ukazka   # noqa: E402
from src.store import db, db_schema_komunikacia as sk   # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.api import routes_comm, routes_static   # noqa: E402
from src.modules import kanaly, komunikacia as km, komunikacia_migracia as mig, prilohy_typy as pt, skupiny   # noqa: E402

U, H = 1, 3
TG_SPRAVCA, TG_HELKA, TG_ZIAK, TG_CUDZI = "7000001", "7000032", "7000031", "7000099"
MB = 1024 * 1024
VIDEO = [{"typ": "video", "size_bytes": 3 * MB}]


class TSkupiny(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("skupiny")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@example.test', name='Správca' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka Testová", "helka@example.test", "x"))
        c.execute("UPDATE modules SET enabled=1")
        c.execute("INSERT OR IGNORE INTO user_modules(user_id, module_key, granted, granted_at) VALUES (?,?,1,'')", (H, "msg"))
        c.commit()
        mig.run(c, U); c.commit()
        self.helka = km.osoba_by_ucet(c, H)["id"]                                                             # registrovaná osoba s modulom
        km.pridaj_kanal(c, self.helka, "tg", TG_HELKA)
        self.ziak = km.nova_osoba(c, "Žiak", "neregistrovany", "neregistrovany", charakter="ziak-9")           # neregistrovaná osoba
        km.pridaj_kanal(c, self.ziak, "tg", TG_ZIAK)
        _ukazka()
        db.set_settings(c, {kanaly.ROOT_KEY: BOT_DIR, "notify.telegram_chat_id": TG_SPRAVCA}, U); c.commit()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(BOT_DIR, ignore_errors=True)

    def _act(self, name, args, actor="chat", uid=U):
        r = v6.run_action(self.conn, uid, name, args, actor=actor)
        self.conn.commit()
        if not r.get("ok") or r.get("kind") == "read":
            return r
        c = helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor)
        return c["result"] if isinstance(c.get("result"), dict) and "ok" in c["result"] else c

    def _api(self, path, role="admin", uid=U):
        h = _H({"id": uid, "role": role}, path)
        self.assertTrue(routes_comm.handle_get(h, path.split("?")[0]))
        return h.sent

    def _audit(self, action):
        return [dict(r) for r in self.conn.execute("SELECT user_id, actor, target, detail FROM audit_log WHERE action=? ORDER BY id", (action,))]

    def _clenovia(self, chat_id=G_KVIZ):
        for oid, rola in ((self.helka, "účastníčka"), (self.ziak, "")):
            self.assertTrue(self._act("skupina_clen_add", {"chat_id": chat_id, "osoba_id": oid, **({"rola": rola} if rola else {})})["ok"])

    # ── predvolené pravidlá + API ──
    def test_predvolene_a_api(self):
        p = skupiny.pravidla_skupiny(self.conn, G_HOLA, "Bez nastavení")
        self.assertEqual((p["povolene"], p["ulozene"], p["profil"], p["profil_chyba"], p["model"], p["stupen"], p["stupen_nazov"], p["sukromne"], p["ciel"]),
                         (1, False, None, None, None, 1, "Len rozhovor", 0, None))
        self.assertEqual({k: p[k] for k in skupiny.CISLA}, {"limit_den": None, "limit_hod": None, "oneskorenie_s": None, "kontext_n": None})   # nezadané, nič vymyslené
        self.assertEqual(p["opravnenia"], {"prijem": 1, "odoslanie": 1, "media_prijem": 1, "media_odoslanie": 0})   # ako osoba bez účtu
        self.assertEqual(p["prilohy"], pt.predvolene())
        self.assertIn(skupiny.ZASADA, p["text_profilu_pre_ai"]); self.assertIn("stupeň 1 z 3", p["text_profilu_pre_ai"])
        code, d, _raw = self._api("/api/comm/skupiny")
        self.assertEqual(code, 200); self.assertEqual(sorted(d), ["modely", "ok", "profily", "skupiny", "skupiny_dovod"])
        self.assertEqual([s["nazov"] for s in d["skupiny"]], ["Bez nastavení", "Partneri", "Školenie"])
        s = d["skupiny"][0]
        self.assertNotIn("text_profilu_pre_ai", s["pravidla"])                                                # obrazovka text pre AI nedostáva
        self.assertEqual({k: v for k, v in p.items() if k != "text_profilu_pre_ai"}, s["pravidla"])
        self.assertEqual((d["modely"], any(x["id"] == "skolenie-ai-video" for x in d["profily"])), (list(km.MODELY), True))
        self.assertEqual(self._api("/api/comm/skupiny", role="user", uid=H)[0], 403)                          # len správca
        _c, k, _r = self._api("/api/comm/kanaly")                                                             # záložka Kanály ostáva pre boty a schránky
        self.assertEqual(sorted(k), ["boty", "ok", "schranky", "skupiny", "skupiny_dovod"])

    # ── nastavenie a kontroly ──
    def test_nastavenie_a_validacie(self):
        zle = ({"profil": "neexistuje"}, {"model": "gpt"}, {"stupen": 4}, {"stupen": 0}, {"limit_den": 1001}, {"limit_hod": 101}, {"oneskorenie_s": 3601},
               {"kontext_n": 0}, {"ciel": "x" * 601}, {"poznamka": "x" * 301}, {"neznamepole": 1})
        for a in zle:
            self.assertFalse(self._act("skupina_set", {"chat_id": G_KVIZ, **a})["ok"], a)
        self.assertFalse(self._act("skupina_set", {"chat_id": "-100555", "stupen": 2})["ok"])                 # skupina nie je v nastaveniach bota
        self.assertFalse(self._act("skupina_set", {"chat_id": G_KVIZ, "stupen": 2}, uid=H)["ok"])             # bežný používateľ
        r = self._act("skupina_set", {"chat_id": G_KVIZ, "stupen": 2}, actor="claude-auto")                   # režim AUTO
        self.assertFalse(r["ok"]); self.assertIn("AUTO", r["error"])
        with self.assertRaises(ValueError):
            skupiny.skupina_nastav(self.conn, U, G_KVIZ, "test", stupen=True)
        self.assertEqual((self.conn.execute("SELECT COUNT(*) FROM kanal_skupiny").fetchone()[0], self._audit("skupina_set")), (0, []))
        r = self._act("skupina_set", {"chat_id": G_KVIZ, "profil": "skolenie-ai-video", "model": "Opus", "stupen": 2, "limit_den": 50, "limit_hod": 10,
                                      "oneskorenie_s": 20, "kontext_n": 8, "ciel": "Dokončiť vstupný kvíz.", "sukromne": True, "media_odoslanie": True}, actor="claude")
        self.assertTrue(r["ok"], r); self.assertTrue(r["result"]["zmenene"])
        p = skupiny.pravidla_skupiny(self.conn, G_KVIZ)
        self.assertEqual((p["ulozene"], p["profil"]["id"], p["model"], p["stupen"], p["limit_den"], p["limit_hod"], p["oneskorenie_s"], p["kontext_n"], p["ciel"], p["sukromne"]),
                         (True, "skolenie-ai-video", "opus", 2, 50, 10, 20, 8, "Dokončiť vstupný kvíz.", 1))
        self.assertEqual(p["opravnenia"], {"prijem": 1, "odoslanie": 1, "media_prijem": 1, "media_odoslanie": 1})
        self.assertIn("Dokončiť vstupný kvíz.", p["text_profilu_pre_ai"]); self.assertIn("stupeň 2 z 3", p["text_profilu_pre_ai"])
        a = self._audit("skupina_set")
        self.assertEqual(len(a), 1); self.assertEqual((a[0]["user_id"], a[0]["actor"], a[0]["target"]), (U, "claude", G_KVIZ))
        self.assertEqual(a[0]["detail"], "Školenie: profil: - → skolenie-ai-video, model: - → opus, stupen: - → 2, limit_den: - → 50, limit_hod: - → 10, "
                                         "oneskorenie_s: - → 20, kontext_n: - → 8, ciel: - → zadaný, sukromne: 0 → 1, media_odoslanie: - → 1")   # text cieľa v histórii nie je
        self._act("skupina_set", {"chat_id": G_KVIZ, "stupen": 2, "model": "opus", "sukromne": True})         # rovnaké hodnoty = bez auditu
        self.assertEqual(len(self._audit("skupina_set")), 1)
        r = self._act("skupina_set", {"chat_id": G_KVIZ, "profil": "", "model": "", "limit_den": 0, "limit_hod": 0, "ciel": "", "povolene": False})   # zrušenie hodnôt
        self.assertTrue(r["ok"], r)
        p = skupiny.pravidla_skupiny(self.conn, G_KVIZ)
        self.assertEqual((p["profil"], p["model"], p["limit_den"], p["limit_hod"], p["ciel"], p["povolene"], p["stupen"]), (None, None, None, None, None, 0, 2))
        self.assertEqual(p["opravnenia"]["odoslanie"], 0)                                                     # nezadané „odpovede“ nasledujú prepínač „povolená“
        self.assertIn("NEODPOVEDAŤ", p["text_profilu_pre_ai"])
        self._act("skupina_set", {"chat_id": G_API, "profil": "spamer", "odoslanie": True})                   # profil bez odpovede platí natvrdo
        self.assertEqual(skupiny.pravidla_skupiny(self.conn, G_API)["opravnenia"]["odoslanie"], 0)
        self.assertEqual(skupiny.pravidla_skupiny(self.conn, G_HOLA)["ulozene"], False)                       # iná skupina bez zmeny

    # ── zásada skupiny: rovnako pre registrovaného aj neregistrovaného člena; pravidlá osôb sa nemenia ──
    def test_prilohy_rovnako_pre_clenov(self):
        c = self.conn
        self._clenovia()
        self.assertEqual(skupiny.posud_prilohy(c, G_KVIZ, "von", VIDEO), (False, "skupina má vypnuté posielanie príloh (karta skupiny)"))
        self.assertTrue(self._act("skupina_set", {"chat_id": G_KVIZ, "media_odoslanie": True, "profil": "skolenie-ai-video"})["ok"])
        ok, dovod = skupiny.posud_prilohy(c, G_KVIZ, "von", VIDEO)                                            # video nie je medzi predvolenými typmi
        self.assertEqual((ok, dovod), (False, "skupina nemá povolené prílohy typu video (karta skupiny)"))
        for zle in ({"typ": "pdf", "smer": "von", "povolene": True}, {"typ": "video", "smer": "hore", "povolene": True},
                    {"typ": "video", "smer": "dnu", "povolene": True, "max_mb": 5}, {"typ": "video", "smer": "von", "povolene": True, "max_mb": 101}):
            self.assertFalse(self._act("skupina_priloha_set", {"chat_id": G_KVIZ, **zle})["ok"], zle)
        self.assertFalse(self._act("skupina_priloha_set", {"chat_id": G_KVIZ, "typ": "video", "smer": "von", "povolene": True}, uid=H)["ok"])
        self.assertFalse(self._act("skupina_priloha_set", {"chat_id": G_KVIZ, "typ": "video", "smer": "von", "povolene": True}, actor="claude-auto")["ok"])
        self.assertEqual(self._audit("skupina_priloha_set"), [])
        r = self._act("skupina_priloha_set", {"chat_id": G_KVIZ, "typ": "video", "smer": "von", "povolene": True, "max_mb": 50}, actor="claude")
        self.assertEqual(r["result"], {"chat_id": G_KVIZ, "nazov": "Školenie", "typ": "video", "smer": "von", "povolene": 1, "max_mb": 50, "zmenene": True})
        a = self._audit("skupina_priloha_set")
        self.assertEqual([(x["actor"], x["target"], x["detail"]) for x in a], [("claude", G_KVIZ, "Školenie: priloha_von_video: 0 → 1, velkost_video: 20 → 50")])
        self._act("skupina_priloha_set", {"chat_id": G_KVIZ, "typ": "video", "smer": "von", "povolene": True, "max_mb": 50})   # bez zmeny = bez auditu
        self.assertEqual(len(self._audit("skupina_priloha_set")), 1)
        # tá istá správa zo skupiny od registrovaného (s modulom) a neregistrovaného člena → ROVNAKÝ kontext, rovnaké pravidlá, rovnaký výsledok
        k_reg = skupiny.kontext(c, kanaly.BOT, G_KVIZ, TG_HELKA)
        k_nereg = skupiny.kontext(c, kanaly.BOT, G_KVIZ, TG_ZIAK)
        self.assertEqual((k_reg["typ"], k_nereg["typ"], k_reg["osoba_id"], k_nereg["osoba_id"]), ("skupina", "skupina", self.helka, self.ziak))
        self.assertEqual(k_reg["skupina"], k_nereg["skupina"])
        self.assertEqual(k_reg["skupina"], skupiny.kontext(c, kanaly.BOT, G_KVIZ, TG_CUDZI)["skupina"])       # aj pre nepriradeného odosielateľa v skupine
        for k in (k_reg, k_nereg):
            self.assertEqual(pt.posud(c, None, "von", VIDEO, povolenia_skupiny=k["skupina"]["prilohy"]), (True, ""))
        self.assertEqual(skupiny.posud_prilohy(c, G_KVIZ, "von", VIDEO), (True, ""))
        self.assertEqual(skupiny.posud_prilohy(c, G_KVIZ, "von", [{"typ": "video", "size_bytes": 51 * MB}]), (False, "príloha je väčšia než povolených 50 MB (karta skupiny)"))
        self.assertEqual(skupiny.posud_prilohy(c, G_KVIZ, "von", [{"typ": "zvuk", "size_bytes": 1}])[0], False)
        self.assertEqual(skupiny.posud_prilohy(c, G_API, "von", VIDEO)[0], False)                             # iná skupina bez zmeny
        # nastavenia osoby pravidlá skupiny nemenia (stupeň, prílohy a moduly osoby sa do skupiny nemiešajú)
        km.nastav_osobu(c, U, self.helka, "test", stupen=3); pt.nastav(c, U, self.ziak, "obrazok", "von", False, None, "test"); c.commit()
        self.assertEqual(skupiny.kontext(c, kanaly.BOT, G_KVIZ, TG_HELKA)["skupina"], k_reg["skupina"])
        self.assertEqual(skupiny.kontext(c, kanaly.BOT, G_KVIZ, TG_ZIAK)["skupina"], k_reg["skupina"])
        text = k_reg["skupina"]["text_profilu_pre_ai"]
        moduly = km.moduly_osoby(c, km.osoba_get(c, self.helka))
        self.assertTrue(moduly); self.assertIn("Prístup k modulom", km.karta_osoby(c, U, km.osoba_get(c, self.helka))["text_profilu_pre_ai"])
        self.assertIn(skupiny.ZASADA, text); self.assertNotIn("Prístup k modulom", text); self.assertNotIn("Helka", text); self.assertNotIn("Žiak", text)
        for m in moduly:
            self.assertNotIn(f"{m['key']} ({m['name']})", text)
        # pravidlá OSÔB ostali ako pred krokom 8b: video osobe nepovolené, text dôvodu nezmenený
        for oid in (self.helka, self.ziak):
            self.assertEqual(pt.posud(c, km.osoba_get(c, oid), "von", VIDEO), (False, "osoba nemá povolené prílohy typu video (karta osoby)"))
        self.assertEqual(pt.posud(c, km.osoba_get(c, self.helka), "von", [{"typ": "dokument", "size_bytes": 21 * MB}]),
                         (False, "príloha je väčšia než povolených 20 MB (karta osoby)"))
        self.assertEqual(pt.povolenia(c, self.helka), pt.predvolene())

    # ── kontext správy ──
    def test_kontext(self):
        c = self.conn
        self._clenovia()
        k = skupiny.kontext(c, kanaly.BOT, G_KVIZ)                                                            # skupinový chat → skupina
        self.assertEqual((k["typ"], k["skupina"]["chat_id"], k["skupina"]["nazov"], k["osoba_id"]), ("skupina", G_KVIZ, "Školenie", None))
        for tg, oid in ((TG_HELKA, self.helka), (TG_ZIAK, self.ziak)):                                        # súkromný chat člena, „súkromné chaty“ vypnuté → osoba
            self.assertEqual(skupiny.kontext(c, kanaly.BOT, tg, tg), {"typ": "osoba", "skupina": None, "osoba_id": oid})
        self._act("skupina_set", {"chat_id": G_KVIZ, "sukromne": True})
        for tg, oid in ((TG_HELKA, self.helka), (TG_ZIAK, self.ziak)):                                        # zapnuté → pravidlá skupiny, pre oboch rovnaké
            k = skupiny.kontext(c, kanaly.BOT, tg, tg)
            self.assertEqual((k["typ"], k["skupina"]["chat_id"], k["osoba_id"], k["viac_skupin"]), ("skupina", G_KVIZ, oid, False))
        self.assertEqual(skupiny.kontext(c, kanaly.BOT, TG_ZIAK)["typ"], "skupina")                           # súkromný chat bez uvedeného odosielateľa
        self.assertEqual(skupiny.kontext(c, kanaly.BOT, TG_CUDZI, TG_CUDZI), {"typ": "osoba", "skupina": None, "osoba_id": None})   # nečlen
        self.assertEqual(skupiny.kontext(c, "osobny", TG_ZIAK, TG_ZIAK)["typ"], "osoba")                      # bot, ktorý skupiny neobsluhuje
        self.assertEqual(skupiny.kontext(c, "osobny", G_KVIZ, TG_ZIAK)["typ"], "osoba")
        for chat in (TG_SPRAVCA, G_KVIZ):                                                                     # správca: súkromne aj v skupine bez obmedzení skupiny
            self.assertEqual(skupiny.kontext(c, kanaly.BOT, chat, TG_SPRAVCA), {"typ": "spravca", "skupina": None, "osoba_id": None})
        km.pridaj_kanal(c, km.osoba_by_ucet(c, U)["id"], "tg", "7000002"); c.commit()                         # Telegram kanál osoby s účtom správcu
        self.assertEqual(skupiny.kontext(c, kanaly.BOT, G_KVIZ, "7000002")["typ"], "spravca")
        self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": self.ziak}); self._act("skupina_set", {"chat_id": G_API, "sukromne": True})
        k = skupiny.kontext(c, kanaly.BOT, TG_ZIAK, TG_ZIAK)                                                  # dve skupiny → tá s najnovším členstvom
        self.assertEqual((k["typ"], k["skupina"]["chat_id"], k["viac_skupin"]), ("skupina", G_API, True))
        db.set_settings(c, {kanaly.ROOT_KEY: os.path.join(BOT_DIR, "neexistuje")}, U); c.commit()             # nastavenia bota nedostupné → osoba + dôvod
        k = skupiny.kontext(c, kanaly.BOT, G_KVIZ, TG_ZIAK)
        self.assertEqual((k["typ"], k["skupina"]), ("osoba", None)); self.assertIn("projekt bota nie je dostupný", k["skupiny_dovod"])
        db.set_settings(c, {kanaly.ROOT_KEY: BOT_DIR}, U); c.commit()
        # akcia kontext_get: čítacia, len správca
        r = self._act("kontext_get", {"bot": kanaly.BOT, "chat_id": G_KVIZ, "tg_user_id": TG_HELKA}, actor="claude")
        self.assertEqual((r["ok"], r["kind"], r["result"]["typ"], r["result"]["osoba_id"]), (True, "read", "skupina", self.helka))
        self.assertEqual(sorted(r["result"]), ["osoba_id", "skupina", "typ"]); self.assertIn("text_profilu_pre_ai", r["result"]["skupina"])
        r = self._act("kontext_get", {"bot": kanaly.BOT, "chat_id": G_KVIZ}, uid=H)
        self.assertFalse(r["ok"]); self.assertIn("len admin", r["error"])
        self.assertFalse(self._act("kontext_get", {"chat_id": G_KVIZ})["ok"])                                 # chýba bot
        code, d, _raw = self._api("/api/comm/osoba?id=" + self.ziak)                                          # karta osoby: v ktorých skupinách je členom
        self.assertEqual(d["osoba"]["skupiny"], [{"chat_id": G_KVIZ, "nazov": "Školenie", "rola": ""}, {"chat_id": G_API, "nazov": "Partneri", "rola": ""}])
        _c, d, _r = self._api("/api/comm/skupiny")
        self.assertEqual(next(s for s in d["skupiny"] if s["chat_id"] == G_KVIZ)["clenovia"],
                         [{"osoba_id": self.helka, "meno": "Helka Testová", "rola": "účastníčka", "poznamka": "", "stav": "registrovany"},
                          {"osoba_id": self.ziak, "meno": "Žiak", "rola": "", "poznamka": "", "stav": "neregistrovany"}])

    # ── schéma: idempotentné stĺpce, DB bez nových stĺpcov, prenos prilohy_von ──
    def test_schema_a_prenos(self):
        m = sqlite3.connect(":memory:")                                                                       # DB v stave po kroku 8 (pred reštartom služby s krokom 8b)
        m.row_factory = sqlite3.Row
        m.execute("CREATE TABLE settings (user_id INTEGER, key TEXT, value TEXT)")
        m.execute("INSERT INTO settings VALUES (1, ?, ?)", (kanaly.ROOT_KEY, BOT_DIR))
        m.execute("CREATE TABLE kanal_skupiny (chat_id TEXT PRIMARY KEY, bot TEXT NOT NULL, nazov TEXT, povolene INTEGER NOT NULL DEFAULT 1, "
                  "prilohy_von TEXT, poznamka TEXT, updated_at TEXT)")
        m.executemany("INSERT INTO kanal_skupiny(chat_id, bot, nazov, povolene, prilohy_von) VALUES (?,?,?,?,?)",
                      [(G_KVIZ, "bat_bot", "Školenie", 0, "obrazok,video"), (G_API, "bat_bot", "Partneri", 1, ""), (G_HOLA, "bat_bot", "Bez nastavení", 1, None)])
        try:
            p = skupiny.pravidla_skupiny(m, G_KVIZ)                                                           # čítanie nad DB bez nových stĺpcov a tabuľky: bez pádu
            self.assertEqual((p["povolene"], p["stupen"], p["sukromne"], p["profil"], p["opravnenia"]["odoslanie"], p["prilohy"]), (0, 1, 0, None, 0, pt.predvolene()))
            self.assertEqual(len(kanaly.skupiny(m)[0]), 3)
            with self.assertRaises(ValueError) as e:
                skupiny.skupina_nastav(m, U, G_KVIZ, "test", stupen=2)
            self.assertIn("vznikne pri štarte služby", str(e.exception))
            with self.assertRaises(ValueError) as e:
                skupiny.skupina_priloha_nastav(m, U, G_KVIZ, "video", "von", True, None, "test")
            self.assertIn("vznikne pri štarte služby", str(e.exception))
            sk.ensure(m); sk.ensure(m)                                                                        # dvojitý štart služby
            stlpce = [r[1] for r in m.execute("PRAGMA table_info(kanal_skupiny)")]
            self.assertEqual(len(stlpce), len(set(stlpce))); self.assertTrue({s for s, _t in sk.STLPCE_K08B} <= set(stlpce))
            von = lambda cid: {r["typ"]: r["povolene"] for r in m.execute("SELECT typ, povolene FROM skupina_prilohy WHERE chat_id=? AND smer='von'", (cid,))}   # noqa: E731
            self.assertEqual(von(G_KVIZ), {"obrazok": 1, "dokument": 0, "video": 1, "zvuk": 0, "ostatne": 0})   # prenesené
            self.assertEqual(von(G_API), {t: 0 for t in sk.TYPY_PRILOH})                                      # '' = žiadny typ
            self.assertEqual(von(G_HOLA), {})                                                                 # NULL = predvolené, nič sa neprenáša
            self.assertEqual(kanaly._komunikacia_skupiny(m, G_KVIZ)["prilohy_von"], ["obrazok", "video"])
            self.assertEqual(m.execute("SELECT sukromne, stupen FROM kanal_skupiny WHERE chat_id=?", (G_KVIZ,)).fetchone()[:], (0, None))
            m.execute("UPDATE skupina_prilohy SET povolene=0 WHERE chat_id=? AND typ='video'", (G_KVIZ,))    # neskoršia zmena správcu sa ďalším štartom neprepíše
            sk.ensure(m)
            self.assertEqual(von(G_KVIZ)["video"], 0)
        finally:
            m.close()
        r = sk.ensure(self.conn); r = sk.ensure(self.conn)
        self.assertEqual(r["charaktery"], 0)
        self.assertTrue(kanaly._tabulka(self.conn, "skupina_prilohy"))

    def test_registracia(self):
        for name, kind in (("skupina_set", "write"), ("skupina_priloha_set", "write"), ("kontext_get", "read")):
            self.assertIn(name, orch.ALLOWED_ACTIONS); self.assertEqual(orch.ALLOWED_ACTIONS[name]["kind"], kind)
        self.assertEqual(routes_static.STATIC["/komunikacia_skupiny.js"][0], "komunikacia_skupiny.js")
        self.assertIn("/api/comm/skupiny", routes_comm.PATHS)
        ui = {}
        for f in ("index.html", "komunikacia.js", "komunikacia_skupiny.js"):
            with open(os.path.join(routes_static.UI_DIR, f), encoding="utf-8") as fh:
                ui[f] = fh.read()
        self.assertIn('<script src="komunikacia_skupiny.js"></script>', ui["index.html"])
        self.assertIn("tab('skupiny', Tx('👥 Skupiny'))", ui["komunikacia.js"]); self.assertIn("KomSkupiny.osoba(o)", ui["komunikacia.js"])
        for t in ("Pravidlá skupiny platia pre všetkých členov rovnako, bez ohľadu na ich účet a rolu. Výnimkou je správca.",
                  "Bot skupín dodržiava: povolenie skupiny, limity, prílohy podľa typu. Zatiaľ informatívne: profil, model, stupeň, cieľ, oneskorenie, dĺžka kontextu (určuje bot v TG bot paneli).", "Moduly a oprávnenia členov sa v skupine neuplatňujú",
                  "Súkromné chaty členov s botom skupiny", "Skupiny osoby"):
            self.assertIn(t, ui["komunikacia_skupiny.js"], t)


if __name__ == "__main__":
    unittest.main()
