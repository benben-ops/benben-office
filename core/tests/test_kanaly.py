"""Komunikácia v2 – krok 8 (16. 11. 2026, plans/plan-komunikacia-v2-krok08-2026-11-16.md): záložka Kanály — boty, Telegram skupiny, členovia.
Nastavenia bota sú UKÁŽKOVÉ súbory v dočasnom priečinku tests/_tmp/kanaly_bot (fiktívne čísla chatov, fiktívne hodnoty); skutočný projekt bota,
skutočné povolenia centrály ani služba sa nečítajú — dotaz na stav služby je nahradený. Žiadne volanie AI, žiadna sieť, žiadne správy. Dočasná DB.
Overuje: čítanie botov a skupín (žiadna hodnota kľúča v odpovedi, ani keď je v súbore; modul číta len tri vymenované súbory; číslo chatu
v zozname skrátené), chýbajúci projekt / súbor → „nedostupný" / „neznámy" bez pádu, DB bez nových tabuliek, skupina_set len pre existujúcu
skupinu, neznámy typ prílohy odmietnutý, členovia pridať / upraviť / odobrať + audit, API len správca (403), režim AUTO a bežný používateľ."""
import json
import os
import shutil
import sqlite3
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers   # noqa: E402
from src.store import db, db_schema_komunikacia as sk   # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.api import routes_comm, routes_static   # noqa: E402
from src.modules import kanaly, komunikacia as km, komunikacia_migracia as mig   # noqa: E402

U, H = 1, 3
BOT_DIR = os.path.join(helpers.TMP_DIR, "kanaly_bot")
CFG = os.path.join(BOT_DIR, "configs")
G_KVIZ, G_API, G_HOLA = "-1000000000001", "-1000000000002", "-1000000000003"
SKRYTE = ("UKAZKA-HODNOTA-BOT-111", "UKAZKA-HODNOTA-SKUPINA-222", "k9z7", "UKAZKA-UVITACI-TEXT")   # hodnoty, ktoré sa nesmú objaviť v odpovedi
CHATY_CENTRALY = ("7770001", "7770002")


def _zapis(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False))


def _ukazka():
    shutil.rmtree(BOT_DIR, ignore_errors=True)
    _zapis(os.path.join(CFG, "bot.json"), {
        "bots": {"bat_bot": {"display_name": "Ukážkový bot", "telegram": {"bot_id": 111, "bot_username": "ukazka_bot", "operator_ids": [1, 2]},
                             "claude_model": {"model": "model-ukazka", "default_permission_mode": "default", "default_allowed_tools": ""},
                             "persona": {"default_system_prompt": "Si ukážkový bot."}}},
        "api_integrations": {"obchod": {"supabase_anon_key": SKRYTE[0], "api_key": SKRYTE[0]}}})
    _zapis(os.path.join(CFG, "groups.json"), {
        G_KVIZ: {"name": "Školenie", "trigger": ["bot", "pomoc"], "system": "kviz", "context_file": None, "permission_mode": "default", "allowed_tools": "",
                 "kviz": {"enabled": True, "verzia": "v2", "join_requests": "auto", "welcome": SKRYTE[3]}},
        G_API: {"name": "Partneri", "trigger": None, "system": "partner", "context_file": "partner", "permission_mode": "default", "allowed_tools": "Read",
                "topics_mode": True, "api_integrations": {"obchod": {"enabled": True, "api_key": SKRYTE[1], "key_last4": SKRYTE[2], "set_by_user_id": 5}}},
        G_HOLA: {"name": "Bez nastavení"}})
    _zapis(os.path.join(BOT_DIR, "access.json"), {"dmPolicy": "allowlist", "allowFrom": list(CHATY_CENTRALY), "groups": {"-100999": {}}, "pending": {}})


class _H:
    """Náhrada HTTP handlera pre routes_comm.handle_get."""
    def __init__(self, user, path):
        self.user, self.path, self.sent = user, path, None

    def _auth_user(self):
        return self.user

    def _send(self, body, ctype, code=200):
        self.sent = (code, json.loads(body), body)


class TKanaly(unittest.TestCase):
    def setUp(self):
        helpers.redirect_audit_log()
        helpers.tmp_db("kanaly")
        self.conn = c = helpers.init_db_isolated()
        c.execute("UPDATE users SET role='admin', email='ja@example.test', name='Správca' WHERE id=1")
        c.execute("INSERT OR IGNORE INTO users(id, name, email, pw_hash, created_at, role) VALUES (?,?,?,?,'','user')", (H, "Helka Testová", "helka@example.test", "x"))
        helpers.seed_account(c, acc_id="acc-admin", user_id=U, email="ja-schranka@example.test")
        helpers.seed_account(c, acc_id="acc-admin2", user_id=U, email="druha-schranka@example.test")
        helpers.seed_account(c, acc_id="acc-user", user_id=H, email="helka-schranka@example.test")
        c.commit()
        mig.run(c, U); c.commit()
        self.ziak = km.nova_osoba(c, "Žiak", "neregistrovany", "neregistrovany", charakter="ziak-9")
        km.pridaj_kanal(c, self.ziak, "tg", 7000031)
        self.helka = km.osoba_by_ucet(c, H)["id"]
        _ukazka()
        db.set_settings(c, {kanaly.ROOT_KEY: BOT_DIR}, U); c.commit()
        self._access, self._sluzba, self.sluzba_volana = kanaly.ACCESS_JSON, kanaly._sluzba_stav, 0
        kanaly.ACCESS_JSON = os.path.join(BOT_DIR, "access.json")
        kanaly._sluzba_stav = lambda: (setattr(self, "sluzba_volana", self.sluzba_volana + 1) or ("bezi", ""))

    def tearDown(self):
        kanaly.ACCESS_JSON, kanaly._sluzba_stav = self._access, self._sluzba
        self.conn.close()
        shutil.rmtree(BOT_DIR, ignore_errors=True)

    def _act(self, name, args, actor="chat", uid=U):
        r = v6.run_action(self.conn, uid, name, args, actor=actor)
        self.conn.commit()
        if not r.get("ok"):
            return r
        c = helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor)   # O6 (30. 11. 2026): pravidlá skupín a kanála mení len potvrdenie človeka
        return c["result"] if isinstance(c.get("result"), dict) and "ok" in c["result"] else c   # výsledok vykonania akcie {ok, result | error}

    def _api(self, role="admin", uid=U):
        h = _H({"id": uid, "role": role}, "/api/comm/kanaly")
        self.assertTrue(routes_comm.handle_get(h, "/api/comm/kanaly"))
        return h.sent

    def _audit(self, action):
        return [dict(r) for r in self.conn.execute("SELECT user_id, actor, target, detail FROM audit_log WHERE action=? ORDER BY id", (action,))]

    def _skupina(self, chat_id):
        return next(s for s in kanaly.skupiny(self.conn)[0] if s["chat_id"] == chat_id)

    # ── čítanie botov a skupín, bezpečnosť ──
    def test_boty_a_skupiny(self):
        citane, povodne = [], kanaly._json_subor
        with mock.patch.object(kanaly, "_json_subor", lambda p: (citane.append(os.path.relpath(os.path.realpath(p), os.path.realpath(BOT_DIR))) or povodne(p))):
            code, d, raw = self._api()
        self.assertEqual(code, 200); self.assertTrue(d["ok"]); self.assertIsNone(d["skupiny_dovod"])
        self.assertEqual(sorted(d), ["boty", "ok", "schranky", "skupiny", "skupiny_dovod"])
        # bezpečnosť: žiadna hodnota kľúča ani názov poľa s kľúčom v odpovedi; čísla chatov centrály sa nevracajú
        for t in SKRYTE + CHATY_CENTRALY + ("api_key", "supabase_anon_key", "key_last4", "set_by_user_id", "-100999"):
            self.assertNotIn(t, raw, t)
        # modul číta súbory jedinou funkciou a len tri vymenované súbory
        self.assertEqual(sorted(set(citane)), ["access.json", os.path.join("configs", "bot.json"), os.path.join("configs", "groups.json")])
        with open(kanaly.__file__, encoding="utf-8") as f:
            zdroj = f.read()
        self.assertEqual(zdroj.count("open("), 1)
        b = {x["id"]: x for x in d["boty"]}
        self.assertEqual(list(b), ["centrala", "osobny", "bat_bot"])
        self.assertEqual(b["centrala"]["udaje"], {"politika": "len povolené chaty", "chaty": 2, "skupiny": 1})
        self.assertEqual(b["centrala"]["stav"], "neznamy"); self.assertTrue(b["centrala"]["dovod"])
        self.assertEqual((b["osobny"]["kde"], b["osobny"]["stav"]), ("most na druhom stroji", "neznamy"))
        osob_tg = self.conn.execute("SELECT COUNT(DISTINCT osoba_id) FROM osoba_kanaly WHERE kanal='tg'").fetchone()[0]
        self.assertGreaterEqual(osob_tg, 1)
        self.assertEqual((b["osobny"]["udaje"]["osoby"], b["osobny"]["udaje"]["vo_fronte"], b["osobny"]["udaje"]["posledna_prijata"]), (osob_tg, 0, None))
        self.assertEqual((b["bat_bot"]["nazov"], b["bat_bot"]["model"], b["bat_bot"]["stav"], b["bat_bot"]["dovod"]), ("Ukážkový bot", "model-ukazka", "bezi", ""))
        self.assertEqual(b["bat_bot"]["udaje"], {"meno_bota": "ukazka_bot", "rezim_povoleni": "default", "nastroje": "", "operatori": 2, "skupiny": 3})
        self.assertEqual(self.sluzba_volana, 1)
        s = {x["chat_id"]: x for x in d["skupiny"]}
        self.assertEqual([x["nazov"] for x in d["skupiny"]], ["Bez nastavení", "Partneri", "Školenie"])
        self.assertEqual([x["chat_kratke"] for x in d["skupiny"]], ["…0003", "…0002", "…0001"])              # v zozname len posledné 4 číslice
        k = s[G_KVIZ]
        self.assertEqual((k["bot"], k["osobnost"], k["spustac"], k["rezim_povoleni"], k["nastroje"], k["kontext"], k["temy"]),
                         ("bat_bot", "kviz", ["bot", "pomoc"], "default", "", False, False))
        self.assertEqual(k["kviz"], {"zapnuty": True, "verzia": "v2", "ziadosti": "auto"})
        self.assertEqual(s[G_API]["integracie"], [{"nazov": "obchod", "zapnuta": True}])                     # len názov a zapnuté / vypnuté
        self.assertEqual((s[G_API]["kontext"], s[G_API]["temy"], s[G_API]["nastroje"], s[G_API]["kviz"]), (True, True, "Read", None))
        hola = s[G_HOLA]                                                                                      # chýbajúce nastavenia = nezadané, nič vymyslené
        self.assertEqual((hola["osobnost"], hola["spustac"], hola["rezim_povoleni"], hola["nastroje"], hola["kviz"], hola["integracie"]), ("", [], None, None, None, []))
        self.assertEqual(hola["komunikacia"], {"povolene": 1, "prilohy_von": ["obrazok", "dokument"], "prilohy_predvolene": True, "poznamka": "", "ulozene": False})
        self.assertEqual(hola["clenovia"], [])
        self.assertEqual(d["schranky"], {"spolu": 3, "ucty": [{"meno": "Helka Testová", "pocet": 1, "spravca": False}, {"meno": "Správca", "pocet": 2, "spravca": True}]})
        self.assertNotIn("schranka@example.test", raw)                                                        # schránky bez adries

    def test_api_len_spravca(self):
        code, d, _raw = self._api(role="user", uid=H)
        self.assertEqual((code, d["ok"]), (403, False))
        self.assertEqual(self.sluzba_volana, 0)
        self.assertIn("/api/comm/kanaly", routes_comm.PATHS)

    def test_chybajuci_projekt_a_subory(self):
        c = self.conn
        db.set_settings(c, {kanaly.ROOT_KEY: os.path.join(BOT_DIR, "neexistuje")}, U); c.commit()
        kanaly.ACCESS_JSON = os.path.join(BOT_DIR, "neexistuje", "access.json")
        code, d, _raw = self._api()
        b = {x["id"]: x for x in d["boty"]}
        self.assertEqual((code, d["skupiny"]), (200, []))
        self.assertIn("projekt bota nie je dostupný", d["skupiny_dovod"]); self.assertIn(kanaly.ROOT_KEY, d["skupiny_dovod"])
        self.assertEqual((b["bat_bot"]["stav"], b["bat_bot"]["model"], b["bat_bot"]["udaje"]), ("nedostupny", None, {}))
        self.assertIn("projekt bota nie je dostupný", b["bat_bot"]["dovod"])
        self.assertEqual((b["centrala"]["stav"], b["centrala"]["udaje"]), ("neznamy", {})); self.assertIn("chýba", b["centrala"]["dovod"])
        self.assertEqual(self.sluzba_volana, 0)                                                               # bez nastavení bota sa služba nezisťuje
        r = self._act("skupina_set", {"chat_id": G_KVIZ, "povolene": False})
        self.assertFalse(r["ok"]); self.assertIn("nedajú načítať", r["error"])
        # poškodený súbor skupín a súbor bota bez časti bat_bot → dôvod, žiadny pád, obsah súboru sa necituje
        db.set_settings(c, {kanaly.ROOT_KEY: BOT_DIR}, U); c.commit()
        _zapis(os.path.join(CFG, "groups.json"), "{ poškodené " + SKRYTE[1])
        _zapis(os.path.join(CFG, "bot.json"), {"bots": {}})
        sk_, dovod = kanaly.skupiny(c)
        self.assertEqual(sk_, []); self.assertIn("groups.json sa nedá prečítať", dovod); self.assertNotIn(SKRYTE[1], dovod)
        bb = kanaly.boty(c)[2]
        self.assertEqual((bb["stav"], bb["udaje"]), ("nedostupny", {})); self.assertIn("bat_bot", bb["dovod"])
        # nenastavený koreň = susedný projekt (vzor archívu); ak chýba, dôvod ho pomenuje
        db.set_settings(c, {kanaly.ROOT_KEY: ""}, U); c.commit()
        with mock.patch.object(kanaly.os.path, "isdir", lambda p: False):
            self.assertIn("projekt " + kanaly.PROJEKT, kanaly.koren(c)[1])

    def test_stav_sluzby(self):
        kanaly._sluzba_stav = self._sluzba                                                                    # skutočná funkcia, dotaz na systém nahradený
        for out, stav in (("active\n", "bezi"), ("inactive\n", "nebezi"), ("failed\n", "nebezi"), ("activating\n", "neznamy"), ("", "neznamy")):
            with mock.patch.object(kanaly.subprocess, "run", return_value=mock.Mock(stdout=out)) as run:
                self.assertEqual(kanaly._sluzba_stav()[0], stav, out)
            self.assertEqual(run.call_args[0][0], ["systemctl", "--user", "is-active", kanaly.SLUZBA])       # len dotaz na stav
            self.assertEqual(run.call_args[1]["timeout"], kanaly.SLUZBA_LIMIT_S)
        with mock.patch.object(kanaly.subprocess, "run", side_effect=kanaly.subprocess.TimeoutExpired("systemctl", 3)):
            stav, dovod = kanaly._sluzba_stav()
        self.assertEqual(stav, "neznamy"); self.assertTrue(dovod)

    def test_db_bez_tabuliek(self):
        m = sqlite3.connect(":memory:")                                                                       # stav pred reštartom služby: nové tabuľky ešte nie sú
        m.row_factory = sqlite3.Row
        m.execute("CREATE TABLE settings (user_id INTEGER, key TEXT, value TEXT)")
        m.execute("INSERT INTO settings VALUES (1, ?, ?)", (kanaly.ROOT_KEY, BOT_DIR))
        try:
            skup, dovod = kanaly.skupiny(m)
            self.assertIsNone(dovod); self.assertEqual(len(skup), 3)
            self.assertTrue(all(s["komunikacia"]["prilohy_predvolene"] and not s["komunikacia"]["ulozene"] and s["clenovia"] == [] for s in skup))
            self.assertEqual(kanaly.boty(m)[1]["udaje"], {"osoby": None, "posledna_prijata": None, "vo_fronte": None})   # chýbajúca tabuľka = nezistené, nie nula
            for fn, args in ((kanaly.skupina_set, (U, G_KVIZ, "test", False)), (kanaly.clen_pridaj, (U, G_KVIZ, self.ziak, "test")),
                             (kanaly.clen_odober, (U, G_KVIZ, self.ziak, "test"))):
                with self.assertRaises(ValueError) as e:
                    fn(m, *args)
                self.assertIn("vznikne pri štarte služby", str(e.exception))
        finally:
            m.close()
        r = sk.ensure(self.conn); r = sk.ensure(self.conn)                                                    # dvojitý štart služby: nič sa nezdvojí
        self.assertEqual(r["charaktery"], 0)
        for t in ("kanal_skupiny", "skupina_clenovia"):
            self.assertTrue(kanaly._tabulka(self.conn, t), t)

    # ── zápisy správcu ──
    def test_skupina_set(self):
        r = self._act("skupina_set", {"chat_id": "-100555", "povolene": False})                               # skupina nie je v nastaveniach bota
        self.assertFalse(r["ok"]); self.assertIn("nie je v nastaveniach bota", r["error"])
        for zle in ("obrazok,program", "pdf"):                                                                # neznámy typ prílohy odmietnutý už pri návrhu
            r = v6.run_action(self.conn, U, "skupina_set", {"chat_id": G_KVIZ, "prilohy_von": zle})
            self.assertFalse(r["ok"]); self.assertIn("neznámy typ prílohy", r["error"])
        with self.assertRaises(ValueError):
            kanaly.skupina_set(self.conn, U, G_KVIZ, "test", prilohy_von="obrazok,program")
        self.assertFalse(self._act("skupina_set", {"chat_id": G_KVIZ, "povolene": False}, uid=H)["ok"])       # bežný používateľ
        r = self._act("skupina_set", {"chat_id": G_KVIZ, "povolene": False}, actor="claude-auto")             # režim AUTO
        self.assertFalse(r["ok"]); self.assertIn("AUTO", r["error"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM kanal_skupiny").fetchone()[0], 0)
        self.assertEqual(self._audit("skupina_set"), [])
        r = self._act("skupina_set", {"chat_id": G_KVIZ})                                                     # bez zmeny = bez zápisu a bez auditu
        self.assertTrue(r["ok"]); self.assertFalse(r["result"]["zmenene"]); self.assertEqual(self._audit("skupina_set"), [])
        r = self._act("skupina_set", {"chat_id": G_KVIZ, "povolene": False, "prilohy_von": "video, obrazok", "poznamka": "len skúška"}, actor="claude")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["result"], {"chat_id": G_KVIZ, "nazov": "Školenie", "povolene": 0, "prilohy_von": ["obrazok", "video"],
                                       "prilohy_predvolene": False, "poznamka": "len skúška", "zmenene": True})
        row = dict(self.conn.execute("SELECT * FROM kanal_skupiny WHERE chat_id=?", (G_KVIZ,)).fetchone())
        self.assertEqual((row["bot"], row["nazov"], row["povolene"], row["prilohy_von"], row["poznamka"]), ("bat_bot", "Školenie", 0, None, "len skúška"))
        # krok 8b: stĺpec prilohy_von sa nepoužíva — typy smeru von sú v tabuľke skupina_prilohy (všetkých päť typov, povolené len uvedené)
        self.assertEqual([r["typ"] for r in self.conn.execute("SELECT typ FROM skupina_prilohy WHERE chat_id=? AND smer='von' AND povolene=1 ORDER BY typ", (G_KVIZ,))],
                         ["obrazok", "video"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM skupina_prilohy WHERE chat_id=? AND smer='von'", (G_KVIZ,)).fetchone()[0], len(sk.TYPY_PRILOH))
        a = self._audit("skupina_set")
        self.assertEqual(len(a), 1)
        self.assertEqual((a[0]["user_id"], a[0]["actor"], a[0]["target"]), (U, "claude", G_KVIZ))
        self.assertEqual(a[0]["detail"], "Školenie: povolene: 1 → 0, prilohy_von: obrazok+dokument → obrazok+video, poznamka: zmenená")
        self._act("skupina_set", {"chat_id": G_KVIZ, "povolene": False, "poznamka": "len skúška"})            # rovnaké hodnoty = bez auditu
        self.assertEqual(len(self._audit("skupina_set")), 1)
        r = self._act("skupina_set", {"chat_id": G_KVIZ, "prilohy_von": ""})                                  # prázdne = žiadny typ; ostatné polia ostali
        self.assertEqual((r["result"]["prilohy_von"], r["result"]["prilohy_predvolene"], r["result"]["povolene"], r["result"]["poznamka"]), ([], False, 0, "len skúška"))
        self.assertEqual(self._skupina(G_KVIZ)["komunikacia"], {"povolene": 0, "prilohy_von": [], "prilohy_predvolene": False, "poznamka": "len skúška", "ulozene": True})
        self.assertEqual(self._skupina(G_API)["komunikacia"]["ulozene"], False)                               # iná skupina bez zmeny
        self.assertFalse(self._act("skupina_set", {"chat_id": G_KVIZ, "poznamka": "x" * 301})["ok"])
        with open(os.path.join(CFG, "groups.json"), encoding="utf-8") as f:                                   # nastavenia bota sa nezmenili
            self.assertEqual(sorted(json.load(f)), sorted([G_KVIZ, G_API, G_HOLA]))

    def test_clenovia(self):
        r = self._act("skupina_clen_add", {"chat_id": "-100555", "osoba_id": self.ziak})
        self.assertFalse(r["ok"]); self.assertIn("nie je v nastaveniach bota", r["error"])
        r = self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": "neexistuje"})
        self.assertFalse(r["ok"]); self.assertIn("osoba neexistuje", r["error"])
        self.assertFalse(self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": self.ziak}, uid=H)["ok"])
        self.assertFalse(self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": self.ziak}, actor="claude-auto")["ok"])
        self.assertFalse(self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": self.ziak, "rola": "r" * 81})["ok"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM skupina_clenovia").fetchone()[0], 0)
        r = self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": self.ziak, "rola": "žiak", "poznamka": "nový"})
        self.assertEqual(r["result"], {"chat_id": G_API, "osoba_id": self.ziak, "meno": "Žiak", "rola": "žiak", "poznamka": "nový", "zmenene": True})
        self.assertTrue(self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": self.helka})["ok"])
        self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": self.ziak})                              # druhýkrát bez zmeny = bez auditu
        r = self._act("skupina_clen_add", {"chat_id": G_API, "osoba_id": self.ziak, "rola": "správca skupiny"})   # už priradenej osobe sa upraví rola
        self.assertEqual((r["result"]["rola"], r["result"]["poznamka"]), ("správca skupiny", "nový"))
        a = self._audit("skupina_clen_add")
        self.assertEqual([x["detail"] for x in a], ["Partneri: Žiak pridaný, rola žiak", "Partneri: Helka Testová pridaný, rola -", "Partneri: Žiak upravený, rola správca skupiny"])
        self.assertEqual({(x["user_id"], x["actor"], x["target"]) for x in a}, {(U, "chat", G_API)})
        self.assertEqual(self._skupina(G_API)["clenovia"], [{"osoba_id": self.helka, "meno": "Helka Testová", "rola": "", "poznamka": ""},
                                                           {"osoba_id": self.ziak, "meno": "Žiak", "rola": "správca skupiny", "poznamka": "nový"}])
        self.assertEqual(self._skupina(G_KVIZ)["clenovia"], [])
        _code, d, _raw = self._api()
        self.assertEqual(len(next(s for s in d["skupiny"] if s["chat_id"] == G_API)["clenovia"]), 2)
        r = self._act("skupina_clen_del", {"chat_id": G_KVIZ, "osoba_id": self.ziak})                         # nie je priradená k tejto skupine
        self.assertFalse(r["ok"]); self.assertIn("nie je k tejto skupine priradená", r["error"])
        self.assertFalse(self._act("skupina_clen_del", {"chat_id": G_API, "osoba_id": self.ziak}, uid=H)["ok"])
        self.assertFalse(self._act("skupina_clen_del", {"chat_id": G_API, "osoba_id": self.ziak}, actor="claude-auto")["ok"])
        self.assertFalse(self._act("skupina_clen_del", {"chat_id": "-100555", "osoba_id": self.ziak})["ok"])
        self.assertTrue(self._act("skupina_clen_del", {"chat_id": G_API, "osoba_id": self.ziak})["ok"])
        self.assertEqual([c["osoba_id"] for c in self._skupina(G_API)["clenovia"]], [self.helka])
        d = self._audit("skupina_clen_del")
        self.assertEqual([(x["actor"], x["target"], x["detail"]) for x in d], [("chat", G_API, "Partneri: Žiak odobraný")])
        self.assertIsNotNone(km.osoba_get(self.conn, self.ziak))                                              # osoba ostáva, ruší sa len priradenie

    def test_registracia(self):
        for name in ("skupina_set", "skupina_clen_add", "skupina_clen_del"):
            self.assertIn(name, orch.ALLOWED_ACTIONS); self.assertEqual(orch.ALLOWED_ACTIONS[name]["kind"], "write")
        self.assertEqual(routes_static.STATIC["/komunikacia_kanaly.js"][0], "komunikacia_kanaly.js")
        with open(os.path.join(routes_static.UI_DIR, "index.html"), encoding="utf-8") as f:
            self.assertIn('<script src="komunikacia_kanaly.js"></script>', f.read())
        with open(os.path.join(routes_static.UI_DIR, "komunikacia_kanaly.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn('data-kom-open="skupiny"', js)                                                          # krok 8b: zoznam skupín je v záložke Skupiny
        with open(os.path.join(routes_static.UI_DIR, "komunikacia_skupiny.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("Bot skupín dodržiava: povolenie skupiny, limity, prílohy podľa typu.", js); self.assertIn("mení sa v TG bot paneli", js)


if __name__ == "__main__":
    unittest.main()
