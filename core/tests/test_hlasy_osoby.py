"""Hlas odpovedí podľa osoby (19. 11. 2026) – src/modules/hlas_hlasy.py, src/modules/centrala_zamietnutia.py, ui/komunikacia_prilohy.js.
Nástroj na výrobu hlasu je NAPODOBENÝ (žiadny proces, žiadny zvuk), Telegram, upozornenia aj AI sú nahradené (príprava z
tests/test_hlas_odpoved.py) – žiadna sieť, žiadna správa nikomu. Hlasy, dodávatelia, čísla aj texty sú vymyslené.
Overuje: zoznam hlasov (chýba / zlý tvar / dobrý), výber pri osobe (len správca, záznam), výrobu s `--hlas` podľa osoby (služba aj
centrála), neznámy hlas = len text + záznam (žiadna zámena hlasu), skúšku správcovi a osobe (poistka, limit, obmedzenie opakovania,
len človek z obrazovky), vetu o texte mimo počítača, záznam zamietnutia ochrannej kontroly k prípadu a obrazovku v programe node."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

os.environ["OFFICE_AI_NOTIFY"] = "0"

from tests import helpers, test_auto_odpoved as tao, test_hlas_odpoved as tho   # noqa: E402
from src.store import db   # noqa: E402
from src.ai import orchestrator as orch, orchestrator_v6 as v6   # noqa: E402
from src.modules import auto_sluzba, case_auto, centrala_instalacia, centrala_zamietnutia as cz   # noqa: E402
from src.modules import hlas_hlasy as hh, hlas_odpoved as ho, komunikacia as km   # noqa: E402

U, H, CID, AUTO = tho.U, tho.H, tho.CID, tho.AUTO
ROOT = db.BASE_DIR
NA_POCITACI, MIMO = "piper:skusobny-hlas", "sluzba-x:hlas-a"
HLASY = [
    {"kluc": NA_POCITACI, "meno": "Prvý hlas", "oznacenie": "zadarmo, na počítači", "text_odchadza": False},
    {"kluc": MIMO, "meno": "Druhý hlas", "oznacenie": "Vymyslený dodávateľ, zadarmo", "text_odchadza": True, "dodavatel": "Vymyslený dodávateľ"},
]
ODPOVED = "Uzávierka bude v piatok."


def nastav(hlasy):
    """Nastavenie hlas.hlasy len v pamäti testu; None = kľúč v nastaveniach nie je."""
    p = mock.patch.dict(db.LOCAL_DEFAULTS, {} if hlasy is None else {hh.KEY: hlasy})
    p.start()
    if hlasy is None:
        db.LOCAL_DEFAULTS.pop(hh.KEY, None)
    return p


# ── zoznam hlasov ────────────────────────────────────────────────────────────
class TZoznam(unittest.TestCase):
    def _zoznam(self, hlasy):
        p = nastav(hlasy)
        try:
            return hh.zoznam()
        finally:
            p.stop()

    def test_chyba_zoznam(self):
        for hodnota in (None, []):
            hlasy, dovod = self._zoznam(hodnota)
            self.assertEqual(hlasy, []); self.assertIn("nie je v nastaveniach tejto inštalácie", dovod)

    def test_zly_tvar_sa_nepouzije_ani_ciastocne(self):
        dobry = HLASY[0]
        zle = [("text", "zlý tvar"), ({"a": 1}, "zlý tvar"), ([dobry, "x"], "položka 2: čaká sa objekt"),
               ([{**dobry, "kluc": "--von"}], "položka 1: pole kluc"), ([{**dobry, "kluc": "a b"}], "pole kluc"), ([dobry, dict(dobry)], "položka 2: ten istý kluc"),
               ([{**dobry, "meno": " "}], "pole meno"), ([{**dobry, "oznacenie": ""}], "pole oznacenie"), ([{**dobry, "text_odchadza": "nie"}], "true alebo false"),
               ([{**dobry, "text_odchadza": True}], "povinné pole dodavatel"), ([dobry, {"kluc": "x"}], "položka 2")]
        for hodnota, cast in zle:
            hlasy, dovod = self._zoznam(hodnota)
            self.assertEqual(hlasy, [], hodnota); self.assertIn(cast, dovod)

    def test_dobry_zoznam_a_veta_o_texte_mimo_pocitaca(self):
        hlasy, dovod = self._zoznam(HLASY)
        self.assertIsNone(dovod)
        self.assertEqual([(h["kluc"], h["nazov"], h["text_odchadza"]) for h in hlasy],
                         [(NA_POCITACI, "Prvý hlas (zadarmo, na počítači)", False), (MIMO, "Druhý hlas (Vymyslený dodávateľ, zadarmo)", True)])
        veta = hh.veta_odchadza(hlasy[1])
        self.assertEqual(veta, "Text odpovede sa pri výrobe hlasu posiela dodávateľovi Vymyslený dodávateľ mimo tento počítač. O použití rozhoduje správca.")

    def test_produkt_ma_zoznam_prazdny(self):
        with open(os.path.join(ROOT, "config", "local-defaults.example.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)[hh.KEY], [])


class Zaklad(tho.Zaklad):
    """Osoba z prípravy hlasovej odpovede (Telegram kontakt, povolený zvuk) + zoznam dvoch vymyslených hlasov."""

    def setUp(self):
        tho.Zaklad.setUp(self)
        self._hlasy = nastav(HLASY)
        self.spravcovi, self._fn_s = [], hh.ODOSLI_SPRAVCOVI_FN
        hh.ODOSLI_SPRAVCOVI_FN = lambda subor, popis: (self.spravcovi.append((os.path.isfile(subor), popis)) or True, None)
        hh._posledna.clear()

    def tearDown(self):
        hh.ODOSLI_SPRAVCOVI_FN = self._fn_s
        hh._posledna.clear()
        self._hlasy.stop()
        tho.Zaklad.tearDown(self)

    def act(self, name, args, actor="ui", uid=U):
        r = v6.run_action(self.conn, uid, name, dict(args), actor=actor)
        self.conn.commit()
        return helpers.potvrd_ako_clovek(uid, r["proposal"]["token"], actor=actor) if r.get("ok") and r.get("proposal") else r   # O6 (30. 11. 2026)

    def vyber(self, kluc):
        r = self.act("osoba_set", {"osoba_id": self.helka, "hlas": kluc})
        self.assertTrue(r["ok"], r)

    def meno(self):
        return km.osoba_get(self.conn, self.helka)["meno"]

    def hlas_v_db(self):
        return self.conn.execute("SELECT hlas FROM osoby WHERE id=?", (self.helka,)).fetchone()["hlas"]

    def odpoved_sluzby(self):
        """Osoba pošle hlasovú správu, služba odpovie textom aj hlasom."""
        self.tg_dnu(); self.znamenie_auto()
        self.outputs = [tao._j("odpoved", ODPOVED)]
        return auto_sluzba.spracuj(CID, U)

    def prepinac(self, i=-1):
        cmd = self.nastroj.volania[i]["cmd"]
        return cmd[cmd.index("--hlas") + 1] if "--hlas" in cmd else None

    def skusky(self):
        return [(r["actor"], r["ok"], r["detail"]) for r in self.conn.execute(
            "SELECT actor, ok, detail FROM audit_log WHERE action=? AND target=? ORDER BY id", (hh.AUDIT_SKUSKA, self.helka))]


# ── výber pri osobe ──────────────────────────────────────────────────────────
class TVyber(Zaklad):
    def test_spravca_ulozi_hlas_a_zmena_je_v_zazname(self):
        self.assertIsNone(self.hlas_v_db())
        self.vyber(MIMO)
        self.assertEqual(self.hlas_v_db(), MIMO)
        z = self.conn.execute("SELECT actor, detail FROM audit_log WHERE action='osoba_set' AND target=? ORDER BY id DESC LIMIT 1", (self.helka,)).fetchone()
        self.assertEqual(z["actor"], "ui"); self.assertIn(f"hlas: - → {MIMO}", z["detail"])
        self.vyber("")                                              # prázdne = späť na predvolený hlas inštalácie
        self.assertIsNone(self.hlas_v_db())
        z = self.conn.execute("SELECT detail FROM audit_log WHERE action='osoba_set' AND target=? ORDER BY id DESC LIMIT 1", (self.helka,)).fetchone()
        self.assertIn(f"hlas: {MIMO} → -", z["detail"])
        self.assertTrue(any(x["action"] == "osoba_set" for x in km.zmeny_osoby(self.conn, U, self.helka)))   # zmena je v histórii karty

    def test_neznamy_hlas_rezim_auto_a_bezny_pouzivatel_nie(self):
        r = self.act("osoba_set", {"osoba_id": self.helka, "hlas": "piper:nie-je-v-zozname"})
        self.assertFalse(r["ok"]); self.assertIn("nie je v zozname hlasov", r["error"])
        r = self.act("osoba_set", {"osoba_id": self.helka, "hlas": NA_POCITACI}, actor=AUTO)
        self.assertFalse(r["ok"]); self.assertIn("len správca", r["error"])
        r = self.act("osoba_set", {"osoba_id": self.helka, "hlas": NA_POCITACI}, uid=H)   # účet osoby nie je správca
        self.assertFalse(r["ok"]); self.assertIn("len admin", str(r))
        self.assertIsNone(self.hlas_v_db())

    def test_bez_zoznamu_sa_hlas_vybrat_neda(self):
        self._hlasy.stop(); p = nastav(None)
        try:
            r = self.act("osoba_set", {"osoba_id": self.helka, "hlas": NA_POCITACI})
            self.assertFalse(r["ok"]); self.assertIn("zoznam hlasov nie je v nastaveniach", r["error"])
            k = hh.pre_kartu(self.conn, U, km.osoba_get(self.conn, self.helka))
            self.assertEqual((k["zoznam"], k["vybrany"]), ([], "")); self.assertIn("hlas.hlasy", k["dovod"])
        finally:
            p.stop(); self._hlasy.start()

    def test_udaje_pre_kartu(self):
        from src.api import routes_comm
        self.vyber(MIMO)
        k = routes_comm.osoba(self.conn, U, self.helka)["osoba"]["hlasy"]
        self.assertEqual((k["vybrany"], k["vybrany_chyba"], k["da_sa_ulozit"], k["telegram"], k["odstup_s"]), (MIMO, "", True, True, hh.ODSTUP_S))
        self.assertEqual([(x["kluc"], x["text_odchadza"], bool(x["veta"])) for x in k["zoznam"]], [(NA_POCITACI, False, False), (MIMO, True, True)])
        self.assertIn("dodávateľovi Vymyslený dodávateľ mimo tento počítač", k["zoznam"][1]["veta"])
        self.assertNotIn("dodavatel", k["zoznam"][0])               # na obrazovku ide len názov, príznak a veta
        self._hlasy.stop(); p = nastav([HLASY[0]])                  # hlas osoby medzitým zo zoznamu zmizol
        try:
            k = hh.pre_kartu(self.conn, U, km.osoba_get(self.conn, self.helka))
            self.assertEqual(k["vybrany"], MIMO); self.assertIn("nie je v zozname hlasov", k["vybrany_chyba"])
        finally:
            p.stop(); self._hlasy.start()


# ── výroba hlasu podľa osoby ─────────────────────────────────────────────────
class TVyroba(Zaklad):
    def test_vyrob_s_hlasom_a_bez_neho(self):
        self.assertTrue(ho.vyrob(self.conn, "Text.")["ok"]); self.assertIsNone(self.prepinac())            # predvolený = bez prepínača, ako doteraz
        self.assertTrue(ho.vyrob(self.conn, "Text.", hlas=NA_POCITACI)["ok"]); self.assertEqual(self.prepinac(), NA_POCITACI)
        n = len(self.nastroj.volania)
        for zly in ("piper:nie-je-v-zozname", "--von", ""):
            v = ho.vyrob(self.conn, "Text.", hlas=zly)
            self.assertFalse(v["ok"]); self.assertIn("nie je v zozname hlasov", v["dovod"])
        self.assertEqual(len(self.nastroj.volania), n)                                                    # nástroj sa s cudzím hlasom vôbec nevolá

    def test_sluzba_pouzije_hlas_osoby(self):
        self.vyber(MIMO)
        r = self.odpoved_sluzby()
        self.assertEqual((r["vysledok"], r["hlas"]), ("odoslane", "odoslany"), r)
        self.assertEqual(self.prepinac(), MIMO)
        a = self.hlas_audit()
        self.assertEqual(a[0][0], ho.AUDIT_ODOSLANY); self.assertIn(f"hlas={MIMO} ", a[0][2])

    def test_bez_vyberu_plati_predvoleny_hlas(self):
        r = self.odpoved_sluzby()
        self.assertEqual(r["hlas"], "odoslany"); self.assertIsNone(self.prepinac())
        self.assertIn("hlas=predvoleny ", self.hlas_audit()[0][2])

    def test_hlas_mimo_zoznamu_len_text_a_zaznam_bez_zameny(self):
        self.vyber(MIMO)
        self._hlasy.stop(); p = nastav([HLASY[0]])                  # správca hlas zo zoznamu odobral, osoba ho má stále uložený
        try:
            r = self.odpoved_sluzby()
        finally:
            p.stop(); self._hlasy.start()
        self.assertEqual((r["vysledok"], r["hlas"]), ("odoslane", "nevyrobeny"), r)
        self.assertEqual([x["text"] for x in self.fronta()], [ODPOVED])                                   # text odišiel, hlas nie
        self.assertEqual(self.nastroj.volania, [])                                                        # žiadna výroba iným hlasom
        a = self.hlas_audit()
        self.assertEqual(a[0][0], ho.AUDIT_NEVYROBENY); self.assertIn("nie je v zozname hlasov inštalácie", a[0][2]); self.assertIn(f"hlas={MIMO} ", a[0][2])

    def test_centrala_pouzije_hlas_osoby(self):
        self.vyber(NA_POCITACI)
        self.rezim("centrala")
        self.tg_dnu(); self.znamenie_auto()
        self.outputs = [tao._j("odpoved", ODPOVED)]
        d = auto_sluzba.spracuj(CID, U)
        res = self._send(d["token_navrhu"])
        self.assertTrue(res["ok"], res); self.assertTrue(res["result"]["hlas"]["treba"])
        r = self.akcia({"navrh": res["result"]["hlas"]["args"]["navrh"]})
        self.assertTrue(r["ok"], r); self.assertEqual(self.prepinac(), NA_POCITACI)
        self.assertIn(f"hlas={NA_POCITACI} ", self.hlas_audit()[-1][2])


# ── skúška hlasu z karty osoby ───────────────────────────────────────────────
class TSkuska(Zaklad):
    def skus(self, komu, hlas=MIMO, actor="ui", uid=U):
        return self.act("osoba_hlas_skuska", {"osoba_id": self.helka, "hlas": hlas, "komu": komu}, actor=actor, uid=uid)

    def test_spravcovi_posledna_hlasova_odpoved_vybranym_hlasom(self):
        self.odpoved_sluzby()
        fronta, dnes = len(self.fronta()), case_auto.count_effective(self.conn, CID, U)
        r = self.skus("spravca")
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["result"]["result"]["komu"], r["result"]["result"]["text"]), ("spravca", "posledná hlasová odpoveď osobe"))
        self.assertEqual(self.spravcovi, [(True, f"🔊 skúška hlasu Druhý hlas (Vymyslený dodávateľ, zadarmo) pre {self.meno()} – toto je test, o použití rozhoduje správca")])
        self.assertEqual((self.prepinac(), self.nastroj.volania[-1]["text"]), (MIMO, ODPOVED))            # ten istý text, nový hlas
        self.assertEqual(len(self.fronta()), fronta)                                                      # osobe nič neodišlo
        self.assertEqual(case_auto.count_effective(self.conn, CID, U), dnes)                              # a do jej limitu sa nič nepočíta
        self.assertEqual(len(self.subory()), 1)                                                           # skúšobný súbor sa po odoslaní zmazal (ostal len hlas odpovede)
        self.assertIsNone(self.hlas_v_db())                                                               # skúška výber osoby nemení
        z = self.skusky()
        self.assertEqual([(x[0], x[1]) for x in z], [("ui", 1)])
        self.assertIn("skúška hlasu „Druhý hlas (Vymyslený dodávateľ, zadarmo)“ správcovi – odoslané", z[0][2]); self.assertNotIn(ODPOVED, z[0][2])

    def test_bez_predoslej_hlasovej_odpovede_neutralna_veta(self):
        r = self.skus("spravca", hlas="")
        self.assertTrue(r["ok"], r); self.assertIn("osoba ešte hlasovú odpoveď nedostala", r["result"]["result"]["text"])
        self.assertEqual(self.nastroj.volania[-1]["text"], hh.SKUSKA_VETA); self.assertIsNone(self.prepinac())
        self.assertIn(f"🔊 skúška hlasu {hh.PREDVOLENY} pre {self.meno()} – toto je test", self.spravcovi[0][1])

    def test_osobe_cez_poistku_a_do_limitu(self):
        self.odpoved_sluzby()
        dnes = case_auto.count_effective(self.conn, CID, U)
        r = self.skus("osoba", hlas=NA_POCITACI)
        self.assertTrue(r["ok"], r)
        f = self.fronta()[-1]
        self.assertEqual((f["text"], f["media_typ"]), (hh.POPIS_OSOBE, "zvuk")); self.assertTrue(f["media_path"].endswith(".ogg"))
        self.assertEqual(self.nastroj.volania[-1]["text"], ODPOVED); self.assertEqual(self.prepinac(), NA_POCITACI)
        self.assertEqual(self.spravcovi, [])
        self.assertEqual(case_auto.count_effective(self.conn, CID, U), dnes + 1)                          # počíta sa do denného limitu osoby
        z = self.conn.execute("SELECT actor FROM audit_log WHERE action='tg_send' AND target=? ORDER BY id DESC LIMIT 1", (CID,)).fetchone()
        self.assertEqual(z["actor"], "sluzba-auto")
        self.assertTrue(self.conn.execute("SELECT 1 FROM audit_log WHERE action='comm_allow' AND actor='sluzba-auto' ORDER BY id DESC LIMIT 1").fetchone())
        self.assertIn("osobe – odoslané", self.skusky()[-1][2])

    def test_osobe_vycerpany_limit_alebo_vypnute_prilohy_neodide(self):
        self.odpoved_sluzby()
        fronta = len(self.fronta())
        km.nastav_osobu(self.conn, U, self.helka, "test", limit_den=1); self.conn.commit()               # dnešná odpoveď limit vyčerpala
        r = self.skus("osoba")
        self.assertFalse(r["ok"]); self.assertIn("skúška sa neodoslala", r["error"]); self.assertIn("limit", r["error"])
        self.assertEqual(len(self.fronta()), fronta)
        self.assertEqual(len(self.subory()), 1)                                                           # nevyužitý súbor skúšky sa zmazal
        self.assertEqual(self.skusky()[-1][1], 0); self.assertIn("neodoslané", self.skusky()[-1][2])
        hh._posledna.clear()
        km.nastav_osobu(self.conn, U, self.helka, "test", limit_den=50); self.zvuk(0)                     # typ Zvuk smerom von vypnutý
        r = self.skus("osoba")
        self.assertFalse(r["ok"], r); self.assertEqual(len(self.fronta()), fronta)

    def test_obmedzenie_opakovania(self):
        self.assertTrue(self.skus("spravca")["ok"])
        r = self.skus("spravca")
        self.assertFalse(r["ok"]); self.assertIn("najskôr o", r["error"])
        r = self.skus("osoba")                                      # obmedzenie je spoločné pre obe tlačidlá
        self.assertFalse(r["ok"]); self.assertIn("najskôr o", r["error"])
        self.assertEqual(len(self.spravcovi), 1); self.assertEqual(len(self.skusky()), 1)
        hh._posledna[self.helka] = time.time() - hh.ODSTUP_S - 1
        self.assertTrue(self.skus("spravca")["ok"])

    def test_len_spravca_z_obrazovky(self):
        for actor in ("claude", AUTO, "mcp"):
            r = self.skus("spravca", actor=actor)
            self.assertFalse(r["ok"], actor); self.assertIn("len správca z obrazovky", r["error"])
        r = self.skus("spravca", uid=H)
        self.assertFalse(r["ok"]); self.assertIn("len admin", str(r))
        r = self.skus("spravca", hlas="piper:nie-je-v-zozname")
        self.assertFalse(r["ok"]); self.assertIn("nie je v zozname hlasov", r["error"])
        self.assertEqual((self.spravcovi, self.nastroj.volania, self.skusky()), ([], [], []))

    def test_zlyhanie_nastroja_a_neodoslanie_spravcovi(self):
        self.nastroj.chyba = "hlas je vypnutý"
        r = self.skus("spravca")
        self.assertFalse(r["ok"]); self.assertIn("hlas sa nevyrobil", r["error"]); self.assertIn("hlas je vypnutý", r["error"])
        self.assertEqual(self.spravcovi, []); self.assertIn("hlas sa nevyrobil", self.skusky()[-1][2])
        self.nastroj.chyba = None; hh._posledna.clear()
        hh.ODOSLI_SPRAVCOVI_FN = lambda subor, popis: (False, "kanál upozornení správcu nie je nastavený")
        r = self.skus("spravca")
        self.assertFalse(r["ok"]); self.assertIn("kanál upozornení správcu nie je nastavený", r["error"])
        self.assertEqual(self.subory(), [])

    def test_bez_nahrady_sa_spravcovi_pri_testoch_nic_neposle(self):
        hh.ODOSLI_SPRAVCOVI_FN = None                               # skutočná cesta: pri behu testov sú upozornenia vypnuté premennou prostredia
        r = self.skus("spravca")
        self.assertFalse(r["ok"]); self.assertIn("upozornenia služby sú na tomto behu vypnuté", r["error"])

    def test_osobe_nie_pocas_cakajucej_automatickej_odpovede(self):
        self.tg_dnu(); self.znamenie_auto()                          # osoba čaká na odpoveď; skúška by znamenie uvoľnila ako „odpovedané“
        r = self.skus("osoba")
        self.assertFalse(r["ok"]); self.assertIn("práve čaká na automatickú odpoveď", r["error"])
        self.assertEqual((self.fronta(), self.nastroj.volania), ([], []))
        self.assertTrue((db.get_setting(self.conn, case_auto.PENDING_PREFIX + CID, U) or db.get_setting(self.conn, case_auto.SLUZBA_PREFIX + CID, U) or "").strip())
        self.assertTrue(self.skus("spravca")["ok"])                  # skúška správcovi čakajúcu odpoveď neovplyvní

    def test_osoba_bez_telegramu(self):
        km.odober_kanal_osobe(self.conn, U, self.helka, "test", "tg", tho.TG_HELKA); self.conn.commit()
        r = self.skus("osoba")
        self.assertFalse(r["ok"]); self.assertIn("nemá Telegram kontakt", r["error"])


# ── zamietnutie ochrannej kontroly → záznam k prípadu ────────────────────────
class TZamietnutia(Zaklad):
    PRIKAZ = "python3 -I /opt/aplikacia/scripts/claude_case.py --actor claude-auto act {akcia} '{args}'"

    def riadok(self, akcia, args, ts=None, ident="tu-1", obal=False):
        prikaz = self.PRIKAZ.format(akcia=akcia, args=json.dumps(args, ensure_ascii=False))
        vstup = json.dumps({"command": prikaz}, ensure_ascii=False) if obal else prikaz
        return {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts or time.time() + 5)), "tool_name": "Bash", "tool_input": vstup[:400],
                "permission_mode": "auto", "reason": "dôvod", "tool_use_id": ident}

    def zaznamy(self):
        return [r["detail"] for r in self.conn.execute("SELECT detail FROM audit_log WHERE action=? AND target=? ORDER BY id", (cz.AUDIT, CID))]

    def navrh(self):
        self.rezim("centrala")
        self.tg_dnu(); self.znamenie_auto()
        self.outputs = [tao._j("odpoved", ODPOVED)]
        return auto_sluzba.spracuj(CID, U)["token_navrhu"]

    def test_rozbor_prikazu(self):
        r = cz.rozbor(self.riadok("tg_send", {"case_id": CID, "text": "x"})["tool_input"])
        self.assertEqual((r["akcia"], r["akter"], r["case_id"]), ("tg_send", "claude-auto", CID))
        r = cz.rozbor(self.riadok("auto_send", {"navrh": "abc123"}, obal=True)["tool_input"])                # príkaz zabalený v JSON (úvodzovky so spätnou lomkou)
        self.assertEqual((r["akcia"], r["navrh"]), ("auto_send", "abc123"))
        r = cz.rozbor(self.riadok("send_reply", {"rowid": 42, "body": "x"})["tool_input"])
        self.assertEqual(r["rowid"], 42)
        self.assertIsNone(cz.rozbor(self.riadok("case_detail", {"case_id": CID})["tool_input"]))           # nie je to odoslanie
        self.assertIsNone(cz.rozbor("ls -la"))
        dlhy = self.riadok("tg_send", {"text": "a" * 500, "case_id": CID})["tool_input"]                   # údaj je až za useknutím
        self.assertNotIn("case_id", cz.rozbor(dlhy))
        useknuty = self.PRIKAZ.format(akcia="send_reply", args='{"rowid": 123')                            # číslo bez konca hodnoty sa neberie
        self.assertNotIn("rowid", cz.rozbor(useknuty))

    def test_zapis_raz_na_zamietnutie_a_len_pri_cakajucom_znameni(self):
        token = self.navrh()
        zam = self.riadok("auto_send", {"navrh": token})
        self.assertEqual(cz.zapis(self.conn, U, [zam]), 1); self.conn.commit()
        z = self.zaznamy()
        self.assertEqual(len(z), 1)
        self.assertTrue(z[0].startswith("odoslanie zamietla ochranná kontrola – čaká na správcu"))
        self.assertIn("akcia=auto_send akter=claude-auto", z[0])
        self.assertNotIn(token, z[0]); self.assertNotIn("claude_case", z[0]); self.assertNotIn(ODPOVED, z[0])   # bez textu príkazu a bez obsahu správy
        self.assertEqual(cz.zapis(self.conn, U, [zam]), 0)                                                  # to isté zamietnutie druhý raz nie
        dalsie = self.riadok("tg_send", {"case_id": CID, "text": "x"}, ident="tu-2")
        starsie = self.riadok("auto_send", {"navrh": token}, ident="tu-0")
        self.assertEqual(cz.zapis(self.conn, U, [dalsie, starsie, zam]), 1)                                  # nové zamietnutie = nový riadok; staršie toho istého prípadu sa preskočia
        self.assertEqual(len(self.zaznamy()), 2)
        case_auto.zrus_pending(self.conn, CID, U); self.conn.commit()
        self.assertEqual(cz.zapis(self.conn, U, [self.riadok("tg_send", {"case_id": CID, "text": "x"}, ident="tu-3")]), 0)   # znamenie už nečaká

    def test_starsie_nez_znamenie_neurcitelne_a_cudzie_sa_nezapisu(self):
        token = self.navrh()
        self.assertEqual(cz.zapis(self.conn, U, [self.riadok("auto_send", {"navrh": token}, ts=time.time() - 3600)]), 0)     # zamietnutie spred znamenia
        self.assertEqual(cz.zapis(self.conn, U, [self.riadok("auto_send", {"navrh": "neexistuje"})]), 0)
        self.assertEqual(cz.zapis(self.conn, U, [self.riadok("auto_send", {"navrh": "$TOKEN"})]), 0)                         # hodnota v premennej shellu
        self.assertEqual(cz.zapis(self.conn, U, [self.riadok("tg_send", {"text": "a" * 500, "case_id": CID})]), 0)           # useknutý záznam
        self.assertEqual(cz.zapis(self.conn, U, [self.riadok("tg_send", {"case_id": "iny-pripad@example.test", "text": "x"})]), 0)
        self.assertEqual(cz.zapis(self.conn, U, [{"ts": "nečitateľné", "tool_input": self.riadok("auto_send", {"navrh": token})["tool_input"]}]), 0)
        self.assertEqual(self.zaznamy(), [])

    def test_send_reply_podla_mailu_osoby(self):
        self.rezim("centrala")
        rowid = self.signal()
        self.assertEqual(cz.zapis(self.conn, U, [self.riadok("send_reply", {"rowid": rowid, "body": "x"})]), 1)
        self.assertEqual(cz.zapis(self.conn, U, [self.riadok("send_reply", {"rowid": rowid, "to_addr": "niekto@example.test", "body": "x"}, ident="tu-9")]), 0)

    def test_kontrola_znameni_cita_subor_a_upozornenie_ostava_na_doterajsej_ceste(self):
        token = self.navrh()
        d = tempfile.mkdtemp(dir=tho.TMP)
        subor = os.path.join(d, "zamietnutia.jsonl")
        with open(subor, "w", encoding="utf-8") as f:
            f.write("toto nie je JSON\n" + json.dumps(self.riadok("auto_send", {"navrh": token}), ensure_ascii=False) + "\n")
        poslane = []
        with mock.patch.dict(db.APP_DEFAULTS, {cz.KEY: subor, "centrala.upozornit_min": "0"}), mock.patch.object(centrala_instalacia, "ma", lambda: True):
            case_auto.tick(U, send_fn=poslane.append, upozorni_fn=poslane.append)
            case_auto.tick(U, send_fn=poslane.append, upozorni_fn=poslane.append)
        self.assertEqual(len(self.zaznamy()), 1)                    # dve kontroly, jeden riadok
        self.assertEqual(poslane, [])                               # modul sám nič neposiela
        with mock.patch.dict(db.APP_DEFAULTS, {cz.KEY: os.path.join(d, "nie-je.jsonl")}), mock.patch.object(centrala_instalacia, "ma", lambda: True):
            self.assertEqual(cz.zapis(self.conn, U), 0)             # chýbajúci súbor nič nepokazí
        from src.modules import centrala
        self.assertIn(cz.AUDIT, centrala.AUDIT_PRIPAD)              # riadok je vidno v zázname karty Centrála pri prípade


# ── obrazovka: karta osoby v programe node ───────────────────────────────────
NODE = r"""
const fs = require('fs'), vm = require('vm');
const U = JSON.parse(fs.readFileSync(0, 'utf8')), h = { click: [], change: [] }, volania = [], out = {};
const tik = () => new Promise(r => setTimeout(r, 0));
let odpovede = [], kresleni = 0, obnoveni = 0, akty = [];
const box = { console, setTimeout, esc: s => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'),
  toast: () => {}, confirm: () => true, document: { addEventListener: (t, f) => { (h[t] = h[t] || []).push(f); } },
  fetch: async (url, opt) => { volania.push([url, JSON.parse(opt.body)]); const j = odpovede.shift(); return { json: async () => j }; } };
box.window = box; Object.assign(box, { Tx, Txn, I18N });   // jazyková vrstva (krok 2b): bez slovníka = slovenčina
box.Komunikacia = { state: { sel: 'o1', detail: {} }, render: () => { kresleni++; }, refresh: () => { obnoveni++; },
  act: async (name, args) => { akty.push([name, args]); return true; } };
vm.runInNewContext(fs.readFileSync(process.env.UI + '/komunikacia_prilohy.js', 'utf8'), box, 'komunikacia_prilohy.js');
const P = box.KomPrilohy;
const klik = async znacka => { for (const f of h.click) await f({ target: { closest: s => (s === '#komHlas' || s === '[' + znacka + ']') ? {} : null } }); await tik(); await tik(); };
const zmen = v => { for (const f of h.change) f({ target: { value: v, dataset: { komHlasSel: '' }, closest: () => null } }); };
(async () => {
  out.bez_pola = P.hlasy(U.bez_pola);
  out.prazdny = P.hlasy(U.prazdny);
  out.karta = P.render(U.plny);
  out.plny = P.hlasy(U.plny);
  zmen(U.mimo); out.po_vybere = P.hlasy(U.plny);
  await klik('data-kom-hlas-uloz'); out.ulozenie = akty.slice();
  P.hlasy(U.prazdny); P.hlasy(U.plny); zmen(U.mimo);                       // karta sa po uložení načíta znova; výber ostáva na skúšku
  odpovede = [{ ok: true, proposal: { token: 't1' } }, { ok: true, result: { ok: true, result: { komu: 'spravca', hlas: 'Druhý hlas', sekundy: 4.2, text: 'posledná hlasová odpoveď osobe' } } }];
  await klik('data-kom-hlas-mne'); out.po_skuske_mne = P.hlasy(U.plny); out.volania_mne = volania.splice(0);
  await klik('data-kom-hlas-osobe'); out.potvrdenie = P.hlasy(U.plny); out.volania_pred_potvrdenim = volania.length;
  odpovede = [{ ok: true, proposal: { token: 't2' } }, { ok: false, error: 'skúška sa neodoslala: denný limit 1 vyčerpaný (1)' }];
  await klik('data-kom-hlas-ano'); out.po_skuske_osobe = P.hlasy(U.plny); out.volania_osobe = volania.splice(0);
  out.nazov_v_historii = P.nazvy.hlas; out.kresleni = kresleni; out.obnoveni = obnoveni;
  out.bez_vyroby = P.hlasy(U.bez_vyroby); out.neznamy = P.hlasy(U.neznamy);
  process.stdout.write(JSON.stringify(out));
})();
"""


class TObrazovka(unittest.TestCase):
    def test_karta_osoby_v_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je k dispozícii")
        veta = "Text odpovede sa pri výrobe hlasu posiela dodávateľovi Vymyslený dodávateľ mimo tento počítač. O použití rozhoduje správca."
        zoznam = [{"kluc": NA_POCITACI, "nazov": "Prvý hlas (zadarmo, na počítači)", "text_odchadza": False, "veta": ""},
                  {"kluc": MIMO, "nazov": "Druhý hlas (Vymyslený dodávateľ, zadarmo)", "text_odchadza": True, "veta": veta}]
        hlasy = {"zoznam": zoznam, "dovod": "", "vybrany": "", "vybrany_chyba": "", "predvoleny": hh.PREDVOLENY, "da_sa_ulozit": True, "telegram": True, "odstup_s": 30}
        zaklad = {"meno": "Skúšobná osoba", "opravnenia": {"media_odoslanie": 1, "media_prijem": 1}, "hlas_odpoved": {"pravidlo": True, "nastaveny": True, "dovod": ""},
                  "prilohy": {"von": {"zvuk": {"povolene": True, "max_mb": 5}}, "dnu": {}}}
        vstup = {"mimo": MIMO, "bez_pola": {**zaklad, "id": "o0"}, "plny": {**zaklad, "id": "o1", "hlasy": hlasy},
                 "prazdny": {**zaklad, "id": "o2", "hlasy": {**hlasy, "zoznam": [], "dovod": "zoznam hlasov nie je v nastaveniach tejto inštalácie (hlas.hlasy)"}},
                 "bez_vyroby": {**zaklad, "id": "o3", "hlasy": {**hlasy, "telegram": False}, "hlas_odpoved": {"pravidlo": True, "nastaveny": False, "dovod": "x"}},
                 "neznamy": {**zaklad, "id": "o4", "hlasy": {**hlasy, "vybrany": "piper:odobraty", "vybrany_chyba": "hlas vybraný pre osobu nie je v zozname"}}}
        for f in ("komunikacia_prilohy.js", "komunikacia.js"):
            p = subprocess.run([node, "--check", os.path.join(ROOT, "ui", f)], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
        from tests.i18n_obrazovka_node import s_vrstvou   # prevedený súbor volá Tx() – jazyková vrstva bez slovníka = slovenčina (krok 2b, 22. 11. 2026)
        p = subprocess.run([node, "-e", s_vrstvou(os.path.join(ROOT, "ui")) + NODE], input=json.dumps(vstup), capture_output=True, text=True, timeout=60, env={**os.environ, "UI": os.path.join(ROOT, "ui")})
        self.assertEqual(p.returncode, 0, p.stderr)
        o = json.loads(p.stdout)
        self.assertEqual(o["bez_pola"], "")                                                    # služba pred reštartom: karta ako doteraz
        self.assertIn("Výber hlasu tu nie je: zoznam hlasov nie je v nastaveniach tejto inštalácie (hlas.hlasy)", o["prazdny"])
        self.assertNotIn("<select", o["prazdny"]); self.assertNotIn("data-kom-hlas-mne", o["prazdny"])
        self.assertIn("🗣 Hlas odpovedí", o["karta"]); self.assertLess(o["karta"].index("Zvuk – AI smie poslať"), o["karta"].index("🗣 Hlas odpovedí"))
        for cast in (hh.PREDVOLENY, "Prvý hlas (zadarmo, na počítači)", "Druhý hlas (Vymyslený dodávateľ, zadarmo)", "Otestovať – pošli mne",
                     "Pošli osobe znova novým hlasom", "raz za 30 sekúnd", "počíta sa do jej denného limitu"):
            self.assertIn(cast, o["plny"])
        self.assertNotIn("komHlasVon", o["plny"])                                              # predvolený hlas: veta o dodávateľovi sa neukazuje
        self.assertIn(veta, o["po_vybere"]); self.assertIn("Aj pri skúške text odchádza dodávateľovi – ide o test, o použití rozhoduje správca.", o["po_vybere"])
        self.assertIn("Výber ešte nie je uložený", o["po_vybere"])
        self.assertEqual(o["ulozenie"], [["osoba_set", {"osoba_id": "o1", "hlas": MIMO}]])
        self.assertEqual(o["volania_mne"], [["/api/chat/action", {"name": "osoba_hlas_skuska", "args": {"osoba_id": "o1", "hlas": MIMO, "komu": "spravca"}}],
                                            ["/api/chat/confirm", {"token": "t1"}]])
        self.assertIn("✓ Skúška odišla tebe na Telegram – hlas Druhý hlas, 4.2 s; čítal sa text: posledná hlasová odpoveď osobe.", o["po_skuske_mne"])
        self.assertIn("Naozaj poslať skúšku hlasu osobe Skúšobná osoba na jej Telegram?", o["potvrdenie"])   # prvé ťuknutie nič neposiela
        self.assertEqual(o["volania_pred_potvrdenim"], 0)
        self.assertEqual(o["volania_osobe"][0][1]["args"]["komu"], "osoba")
        self.assertIn("⚠️ Skúška neodišla: skúška sa neodoslala: denný limit 1 vyčerpaný (1)", o["po_skuske_osobe"])
        self.assertEqual(o["nazov_v_historii"], "Hlas odpovedí")
        self.assertIn("Výroba hlasu nie je v tejto inštalácii nastavená – skúška sa nedá spustiť.", o["bez_vyroby"])
        self.assertIn("Osoba nemá Telegram kontakt", o["bez_vyroby"]); self.assertIn("data-kom-hlas-mne disabled", o["bez_vyroby"])
        self.assertIn("Uložený hlas tejto osoby už nie je v zozname hlasov", o["neznamy"]); self.assertIn("hlas, ktorý v zozname už nie je", o["neznamy"])


if __name__ == "__main__":
    unittest.main()
